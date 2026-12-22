"""Nightly off-server backup of the databases, files and secrets."""

import posixpath
from dataclasses import dataclass
from datetime import time
from pathlib import Path
from typing import Mapping, Optional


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
