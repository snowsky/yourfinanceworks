"""Restore a backup onto a fresh checkout. Stop the app first."""

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from yfw_backup import (PAUSED, SOURCE, STATE, BackupError, Runner, Settings, checked, command_env,
                        list_databases, load_settings, log, redact, run_command,
                        wait_for_database)

PLUGIN_FOLDERS = ("plugins_dynamic", "ui_plugins_dynamic")
# The same folders inside the checkout, used when no volume covers them.
PROJECT_PLUGIN_FOLDERS = ("api/plugins_dynamic", "api/src/plugins_dynamic")


def _apply_sql(run: Runner, env: dict, path: Path, lines: list) -> None:
    path.write_text("".join(lines))
    result = run(["psql", "-d", "postgres", "-f", str(path)], env)
    errors = [line for line in result.stderr.splitlines() if "ERROR:" in line and "already exists" not in line]
    if result.returncode != 0 or errors:
        raise BackupError(redact(f"restoring roles failed: {(errors or [result.stderr.strip()])[0]}", env))


def _copy(run: Runner, env: dict, source: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    checked(run, ["cp", "-a", f"{source}/.", str(target)], env)


def _empty(folder: Path) -> None:
    """Remove what is in a folder, but not the folder itself (it may be a mount point)."""
    for item in folder.iterdir() if folder.is_dir() else ():
        if item.is_dir() and not item.is_symlink():
            shutil.rmtree(item)
        else:
            item.unlink()


def run_restore(settings: Settings, target: Path, run: Runner, *, overwrite: bool = False,
                snapshot: str = "latest", source: Path = SOURCE, state: Path = STATE,
                snapshot_state: Path = STATE, plugins_target: Path = Path("/target_plugins")) -> dict:
    env = command_env(settings)
    wait_for_database(run, env)
    prefix = settings.env.get("TENANT_DATABASE_PREFIX") or "tenant_"
    existing = [n for n in list_databases(run, env) if n.startswith(prefix)]
    if existing and not overwrite:
        raise BackupError(f"this server already has organization databases ({', '.join(existing[:3])}); "
                          "pass --overwrite to replace them")

    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        checked(run, ["restic", "unlock"], env)
        checked(run, ["restic", "restore", snapshot, "--host", "yfw", "--target", str(work)], env)
        files = work / str(source).lstrip("/")
        staging = work / str(snapshot_state / "staging").lstrip("/")
        manifest = json.loads((staging / "manifest.json").read_text())
        dumps = [(e["name"], staging / "db" / f"{e['name']}.dump") for e in manifest["databases"]]
        absent = [name for name, dump in dumps if not dump.exists()]
        if absent:
            raise BackupError(f"the snapshot has no dump for {', '.join(absent)}")
        for folder in PLUGIN_FOLDERS:
            if (files / folder).exists() and not (plugins_target / folder).is_dir():
                raise BackupError(f"mount the {folder} volume at {plugins_target / folder}")

        # From here on this server holds real data and settings: don't let it back up by itself.
        state.mkdir(parents=True, exist_ok=True)
        (state / PAUSED).write_text("restored")

        # The .env files go in last. They change the database password, which would
        # stop a rerun after a failure from connecting.
        held = []
        for number, name in enumerate((".env", "api/.env")):
            if (files / "project" / name).exists():
                (files / "project" / name).rename(work / f"env-{number}")
                held.append((work / f"env-{number}", target / name))
        for folder in PROJECT_PLUGIN_FOLDERS:
            if (files / "project" / folder).exists():
                _empty(target / folder)
        _copy(run, env, files / "project", target)
        for folder in PLUGIN_FOLDERS:
            if (files / folder).exists():
                _empty(plugins_target / folder)
                _copy(run, env, files / folder, plugins_target / folder)

        # Our own role's password changes last, or we would lock ourselves out half way.
        roles = (staging / "globals.sql").read_text().splitlines(keepends=True)
        own = f"ALTER ROLE {env.get('PGUSER') or 'postgres'} "
        _apply_sql(run, env, staging / "roles.sql", [line for line in roles if not line.startswith(own)])
        for name, dump in dumps:
            if name == "postgres":
                checked(run, ["pg_restore", "--clean", "--if-exists", "--exit-on-error", "-d", name, str(dump)], env)
                continue
            checked(run, ["dropdb", "--if-exists", "--force", name], env)
            checked(run, ["createdb", name], env)
            checked(run, ["pg_restore", "--exit-on-error", "-d", name, str(dump)], env)
        # --overwrite only: organizations created after the backup would be orphans,
        # and block new ones from taking their id.
        for name in sorted(set(existing) - {name for name, _ in dumps}):
            log(f"removing {name}: it is not in this backup")
            checked(run, ["dropdb", "--if-exists", "--force", name], env)
        _apply_sql(run, env, staging / "own-role.sql", [line for line in roles if line.startswith(own)])
        for kept, destination in held:
            destination.parent.mkdir(parents=True, exist_ok=True)
            checked(run, ["cp", "-a", str(kept), str(destination)], env)
    return manifest


def main(argv: list) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=Path, default=Path("/target"), help="the project checkout")
    parser.add_argument("--snapshot", default="latest")
    parser.add_argument("--overwrite", action="store_true", help="replace existing organization databases")
    args = parser.parse_args(argv)
    try:
        settings = load_settings(os.environ)
        if settings is None:
            raise BackupError("set BACKUP_REPOSITORY, BACKUP_PASSWORD and BACKUP_PING_URL")
        manifest = run_restore(settings, args.target, run_command, overwrite=args.overwrite, snapshot=args.snapshot)
    except BackupError as error:
        log(f"restore FAILED: {error}")
        return 1
    log(f"restored the backup of {manifest.get('time')} (app commit {manifest.get('commit')})")
    if manifest.get("not_covered"):
        log(f"NOT in the backup: {manifest['not_covered']}")
    log("next: docker compose up -d")
    log("backup is paused on this server; see 'Restore' in infra/backup/README.md")
    log("then: docker compose exec api python scripts/reindex_search_data.py")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
