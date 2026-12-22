"""Nightly off-server backup of the databases, files and secrets."""

import fcntl
import json
import os
import posixpath
import shutil
import subprocess
import sys
import time as clock
import urllib.request
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import Callable, Mapping, Optional

Runner = Callable[[list, dict], subprocess.CompletedProcess]

SOURCE = Path("/source")
STATE = Path("/state")
MAX_AGE = timedelta(hours=36)
CHECK_PREFIX = "restore_check_"


class BackupError(Exception):
    """A problem that must fail the run."""


@dataclass(frozen=True)
class Settings:
    repository: str
    password: str
    ping_url: str
    time: time
    env: Mapping[str, str]


def load_settings(env: Mapping[str, str]) -> Optional[Settings]:
    """None when backup is off (no repository or password)."""
    repository, password = env.get("BACKUP_REPOSITORY"), env.get("BACKUP_PASSWORD")
    if not repository or not password:
        # A typo in one name must not look like "off".
        if any(env.get(f"BACKUP_{n}") for n in ("REPOSITORY", "PASSWORD", "PING_URL",
                                                "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY")):
            raise BackupError("set both BACKUP_REPOSITORY and BACKUP_PASSWORD, or no BACKUP_ setting")
        return None
    ping_url = env.get("BACKUP_PING_URL")
    if not ping_url:
        raise BackupError("BACKUP_PING_URL is required when backup is on")
    value = env.get("BACKUP_TIME") or "02:00"
    try:
        hour, minute = value.split(":")
        at = time(int(hour), int(minute))
    except ValueError:
        raise BackupError(f"BACKUP_TIME must be HH:MM, got {value!r}") from None
    return Settings(repository, password, ping_url, at, env)


def host_path(source: Path, value: str) -> Path:
    """Where a path, as the app sees it (relative or under /app), is mounted here."""
    path = posixpath.normpath(posixpath.join("/app", value))
    if path != "/app" and not path.startswith("/app/"):
        raise BackupError(f"{value!r} is outside the project, so it cannot be backed up")
    return source / "project" / "api" / path[len("/app/"):]


# (setting that moves the folder, default as the app sees it)
_APP_FOLDERS = (
    ("STORAGE_PATH", "data"),
    ("REPORT_STORAGE_ROOT", "reports"),
    ("UPLOAD_PATH", "attachments"),
    ("LOCAL_STORAGE_PATH", "attachments"),
    ("BATCH_FILES_DIR", "api/batch_files"),
    (None, "static/logos"),
    (None, "core/static/logos"),
    (None, "core/keys"),
    (None, "plugins_dynamic"),
    ("UI_PLUGINS_DIR", "src/plugins_dynamic"),
)


def collect_sources(env: Mapping[str, str], source: Path) -> tuple[list[Path], list[str]]:
    """Paths to copy, and the names of optional ones that don't exist."""
    project = source / "project"
    paths: list[Path] = []
    missing: list[str] = []

    def add(path: Path, required: str = "") -> None:
        if path.is_symlink():  # restic would store the link, not what it points at
            raise BackupError(f"{path} is a symlink; point the setting at the real folder")
        if path.exists():
            if path not in paths:
                paths.append(path)
        elif required:
            raise BackupError(f"{required} not found at {path}")
        else:
            name = path.relative_to(source).as_posix().removeprefix("project/")
            if name not in missing:
                missing.append(name)

    add(project / "api" / "attachments", required="attachments folder")
    for setting, default in _APP_FOLDERS:
        value = env.get(setting) if setting else None
        if setting == "UI_PLUGINS_DIR" and value == "/ui_plugins_dynamic":
            value = None  # that path is a Compose volume, copied below
        try:
            add(host_path(source, value or default))
        except BackupError as error:
            raise BackupError(f"{setting}: {error}") from None
    add(source / "plugins_dynamic")
    add(source / "ui_plugins_dynamic")
    add(project / ".env")
    add(project / "api" / ".env", required="api/.env")
    if not env.get("MASTER_KEY"):
        add(host_path(source, env.get("MASTER_KEY_PATH") or "/app/keys/master.key"),
            required="encryption master key")
    return paths, missing


def command_env(settings: Settings) -> dict:
    """Environment for psql, pg_dump and restic."""
    env = dict(settings.env)
    env["RESTIC_REPOSITORY"] = settings.repository
    env["RESTIC_PASSWORD"] = settings.password
    # Only the backup's own cloud keys: never fall back to the app's.
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
        env.pop(name, None)
        if settings.env.get(f"BACKUP_{name}"):
            env[name] = settings.env[f"BACKUP_{name}"]
    return env


def redact(text: str, env: Mapping[str, str]) -> str:
    for name in ("RESTIC_PASSWORD", "BACKUP_PASSWORD", "AWS_SECRET_ACCESS_KEY",
                 "AWS_ACCESS_KEY_ID", "PGPASSWORD", "BACKUP_PING_URL"):
        if env.get(name):
            text = text.replace(env[name], "***")
    return text


def checked(run: Runner, argv: list, env: dict) -> str:
    result = run(argv, env)
    if result.returncode != 0:
        name = " ".join(argv[:2]) if argv[0] == "restic" else argv[0]
        raise BackupError(redact(f"{name} failed: {result.stderr.strip()[-500:]}", env))
    return result.stdout


def wait_for_database(run: Runner, env: dict) -> None:
    # A new postgres answers its healthcheck before it accepts network connections.
    for _ in range(60):
        if run(["pg_isready", "-q"], env).returncode == 0:
            return
        clock.sleep(2)
    raise BackupError("the database did not accept connections")


def list_databases(run: Runner, env: dict) -> list[str]:
    query = "select datname from pg_database where not datistemplate and datallowconn order by 1"
    names = checked(run, ["psql", "-d", "postgres", "-tAc", query], env).split()
    return [n for n in names if not n.startswith(CHECK_PREFIX)]


def ensure_repository(run: Runner, env: dict) -> None:
    probe = run(["restic", "cat", "config"], env)
    if probe.returncode == 0:
        return
    # Only when there is nothing there. `init` itself refuses to overwrite a repository.
    if "Is there a repository" in probe.stderr or "repository does not exist" in probe.stderr:
        checked(run, ["restic", "init"], env)
        return
    raise BackupError(redact(f"cannot open the repository: {probe.stderr.strip()[-500:]}", env))


def current_commit(project: Path) -> Optional[str]:
    git = project / ".git"
    try:
        head = (git / "HEAD").read_text().strip()
        if not head.startswith("ref: "):
            return head
        ref = head[5:]
        if (git / ref).exists():
            return (git / ref).read_text().strip()
        for line in (git / "packed-refs").read_text().splitlines():
            if line.endswith(" " + ref):
                return line.split()[0]
    except OSError:
        pass
    return None


def size_of(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


def is_check_day(now: datetime) -> bool:
    return now.weekday() == 6


def _snapshot(settings: Settings, source: Path, staging: Path, run: Runner, env: dict) -> dict:
    sources, missing = collect_sources(settings.env, source)
    wait_for_database(run, env)
    (staging / "db").mkdir(parents=True)
    checked(run, ["pg_dumpall", "--globals-only", "-f", str(staging / "globals.sql")], env)
    databases = []
    for name in list_databases(run, env):
        dump = staging / "db" / f"{name}.dump"
        checked(run, ["pg_dump", "-Fc", "-f", str(dump), name], env)
        databases.append({"name": name, "bytes": dump.stat().st_size})
    not_covered = [p for p in settings.env.get("SIDECAR_PLUGINS", "").replace(",", " ").split()]
    if settings.env.get("CLOUD_STORAGE_ENABLED", "").lower() == "true":
        not_covered.append("cloud attachment bucket")
    version = checked(run, ["psql", "-d", "postgres", "-tAc", "show server_version"], env).strip()
    manifest = {
        "time": datetime.now(timezone.utc).isoformat(),
        "commit": current_commit(source / "project"),
        "postgres_version": version,
        "databases": databases,
        "files": [{"path": p.relative_to(source).as_posix(), "bytes": size_of(p)} for p in sources],
        "missing": missing,
        "not_covered": not_covered,
    }
    (staging / "manifest.json").write_text(json.dumps(manifest, indent=2))

    ensure_repository(run, env)
    checked(run, ["restic", "unlock"], env)  # stale locks only, e.g. left by a reboot
    checked(run, ["restic", "backup", "--host", "yfw", "--tag", "nightly",
                  str(staging), *map(str, sources)], env)
    checked(run, ["restic", "forget", "--host", "yfw", "--group-by", "host", "--keep-daily", "7",
                  "--keep-weekly", "4", "--keep-monthly", "6", "--prune"], env)
    if is_check_day(datetime.now(timezone.utc)):
        checked(run, ["restic", "check"], env)
    return manifest


def read_status(state: Path) -> Optional[dict]:
    try:
        return json.loads((state / "status.json").read_text())
    except (OSError, ValueError):
        return None


def _write_status(state: Path, error: Optional[str]) -> None:
    now = datetime.now(timezone.utc).isoformat()
    previous = read_status(state) or {}
    status = {
        "ok": error is None,
        "finished_at": now,
        "last_success_at": now if error is None else previous.get("last_success_at"),
        "error": error,
    }
    temp = state / "status.json.tmp"
    temp.write_text(json.dumps(status))
    temp.replace(state / "status.json")


def _lock(state: Path):
    """The open lock file; only one backup or verify at a time."""
    state.mkdir(parents=True, exist_ok=True)
    lock = open(state / "lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        raise BackupError("a backup is already running") from None
    return lock


PAUSED = "paused"
PAUSED_MESSAGE = ("backup is paused after a restore, so a copy cannot write over the original's history. "
                  "If this server is now the real one: python3 /opt/yfw/yfw_backup.py resume")


def run_backup(settings: Settings, source: Path, state: Path, run: Runner,
               ping: Callable[[str], None]) -> dict:
    env = command_env(settings)
    with _lock(state):
        if (state / PAUSED).exists():
            raise BackupError(PAUSED_MESSAGE)
        staging = state / "staging"
        shutil.rmtree(staging, ignore_errors=True)
        try:
            manifest = _snapshot(settings, source, staging, run, env)
        except Exception as error:
            message = redact(str(error), env)
            _write_status(state, message)
            raise BackupError(message) from None
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        _write_status(state, None)
    try:
        ping(settings.ping_url)
    except Exception as error:  # the copy is safe; the outside monitor will notice the silence
        print(f"warning: ping failed ({type(error).__name__})", flush=True)
    return manifest


def is_healthy(settings: Optional[Settings], status: Optional[dict], now: datetime,
               started_at: datetime) -> bool:
    if settings is None:
        return True
    last = (status or {}).get("last_success_at")
    return now - (datetime.fromisoformat(last) if last else started_at) <= MAX_AGE


def is_overdue(status: Optional[dict], now: datetime) -> bool:
    last = (status or {}).get("last_success_at")
    return not last or now - datetime.fromisoformat(last) > timedelta(hours=24)


def next_run(now: datetime, at: time) -> datetime:
    target = now.replace(hour=at.hour, minute=at.minute, second=0, microsecond=0)
    return target if target > now else target + timedelta(days=1)


def verify(settings: Settings, state: Path, run: Runner) -> list[str]:
    """Load the latest dumps into temporary databases. Returns the problems found."""
    env = command_env(settings)
    with _lock(state):
        work = state / "verify"
        staging = state / "staging"
        shutil.rmtree(work, ignore_errors=True)
        try:
            wait_for_database(run, env)
            checked(run, ["restic", "restore", "latest", "--host", "yfw", "--target", str(work),
                          "--include", str(staging)], env)
            restored = work / str(staging.resolve()).lstrip("/")
            if not (restored / "manifest.json").exists():
                restored = work / str(staging).lstrip("/")
            manifest = json.loads((restored / "manifest.json").read_text())
            problems = []
            for entry in manifest["databases"]:
                name = entry["name"]
                dump = restored / "db" / f"{name}.dump"
                if not dump.exists():
                    problems.append(f"{name}: no dump in the snapshot")
                    continue
                scratch = CHECK_PREFIX + name
                checked(run, ["dropdb", "--if-exists", scratch], env)
                try:
                    checked(run, ["createdb", scratch], env)
                    checked(run, ["pg_restore", "--exit-on-error", "-d", scratch, str(dump)], env)
                except BackupError as error:
                    problems.append(f"{name}: {error}")
                finally:
                    checked(run, ["dropdb", "--if-exists", scratch], env)
            return problems
        finally:
            shutil.rmtree(work, ignore_errors=True)


def run_command(argv: list, env: dict) -> subprocess.CompletedProcess:
    return subprocess.run(argv, env=env, capture_output=True, text=True)


def send_ping(url: str) -> None:
    with urllib.request.urlopen(url, timeout=30):
        pass


def log(message: str) -> None:
    print(f"{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ} {message}", flush=True)


def _run_once(settings: Settings) -> bool:
    log("backup started")
    try:
        manifest = run_backup(settings, SOURCE, STATE, run_command, send_ping)
    except BackupError as error:
        log(f"backup FAILED: {error}")
        return False
    log(f"backup done: {len(manifest['databases'])} databases; "
        f"absent: {manifest['missing'] or 'none'}; NOT covered: {manifest['not_covered'] or 'none'}")
    return True


def _started_at() -> datetime:
    """When backup was first seen switched on; survives restarts."""
    marker = STATE / "started"
    if not marker.exists():
        STATE.mkdir(parents=True, exist_ok=True)
        marker.write_text(datetime.now(timezone.utc).isoformat())
    return datetime.fromisoformat(marker.read_text())


def schedule(settings: Optional[Settings]) -> None:
    if settings is None:
        log("backup is off: set BACKUP_REPOSITORY, BACKUP_PASSWORD and BACKUP_PING_URL")
        while True:
            clock.sleep(3600)
    _started_at()
    if is_overdue(read_status(STATE), datetime.now(timezone.utc)):
        _run_once(settings)
    while True:
        target = next_run(datetime.now(timezone.utc), settings.time)
        log(f"next backup at {target:%Y-%m-%d %H:%M} UTC")
        while datetime.now(timezone.utc) < target:
            clock.sleep(min(60, max(1, (target - datetime.now(timezone.utc)).total_seconds())))
        _run_once(settings)


def main(argv: list) -> int:
    command = argv[0] if argv else "schedule"
    if command not in ("run", "verify", "health", "schedule", "resume"):
        print("usage: yfw_backup.py run|verify|health|schedule|resume")
        return 2
    if command == "resume":
        (STATE / PAUSED).unlink(missing_ok=True)
        log("backup resumed")
        return 0
    try:
        settings = load_settings(os.environ)
        if command == "schedule":
            schedule(settings)
        if command == "health":
            now = datetime.now(timezone.utc)
            if settings is None:
                return 0
            healthy = not (STATE / PAUSED).exists() and is_healthy(settings, read_status(STATE), now, _started_at())
            return 0 if healthy else 1
        if settings is None:
            log("backup is off")
            return 1
        if command == "run":
            return 0 if _run_once(settings) else 1
        problems = verify(settings, STATE, run_command)
        for problem in problems:
            log(f"verify FAILED: {problem}")
        if not problems:
            log("verify OK")
        return 1 if problems else 0
    except BackupError as error:
        log(f"FAILED: {error}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
