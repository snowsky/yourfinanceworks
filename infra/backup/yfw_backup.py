"""Nightly off-server backup of the databases, files and secrets."""

import fcntl
import json
import posixpath
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime, time, timezone
from pathlib import Path
from typing import Callable, Mapping, Optional

Runner = Callable[[list, dict], subprocess.CompletedProcess]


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
    (None, "api/batch_files"),
    (None, "static/logos"),
    (None, "core/static/logos"),
    (None, "core/keys"),
)


def collect_sources(env: Mapping[str, str], source: Path) -> tuple[list[Path], list[str]]:
    """Paths to copy, and the names of optional ones that don't exist."""
    project = source / "project"
    paths: list[Path] = []
    missing: list[str] = []

    def add(path: Path, required: str = "") -> None:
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


def list_databases(run: Runner, env: dict) -> list[str]:
    query = "select datname from pg_database where not datistemplate and datallowconn order by 1"
    return checked(run, ["psql", "-d", "postgres", "-tAc", query], env).split()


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


def _snapshot(settings: Settings, source: Path, staging: Path, run: Runner, env: dict) -> dict:
    sources, missing = collect_sources(settings.env, source)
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
    checked(run, ["restic", "backup", "--host", "yfw", "--tag", "nightly",
                  str(staging), *map(str, sources)], env)
    checked(run, ["restic", "forget", "--host", "yfw", "--group-by", "host", "--keep-daily", "7",
                  "--keep-weekly", "4", "--keep-monthly", "6", "--prune"], env)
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


def run_backup(settings: Settings, source: Path, state: Path, run: Runner,
               ping: Callable[[str], None]) -> dict:
    state.mkdir(parents=True, exist_ok=True)
    env = command_env(settings)
    with open(state / "lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BackupError("a backup is already running") from None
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
