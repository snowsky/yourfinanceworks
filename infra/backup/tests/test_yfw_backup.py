import sys
from datetime import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import yfw_backup as b

ON = {"BACKUP_REPOSITORY": "s3:x/y", "BACKUP_PASSWORD": "p4ssw0rd", "BACKUP_PING_URL": "https://ping.example"}


def tree(root: Path, *extra):
    api = root / "project" / "api"
    for d in ("attachments", "keys", *extra):
        (api / d).mkdir(parents=True, exist_ok=True)
    (api / "keys" / "master.key").write_text("k")
    (api / ".env").write_text("A=1")
    return api


def test_off_without_repository_or_password():
    assert b.load_settings({}) is None
    assert b.load_settings({"BACKUP_REPOSITORY": "s3:x/y"}) is None


def test_on_requires_ping_url():
    with pytest.raises(b.BackupError, match="BACKUP_PING_URL"):
        b.load_settings({k: v for k, v in ON.items() if k != "BACKUP_PING_URL"})


def test_default_time_and_bad_time():
    assert b.load_settings(ON).time == time(2, 0)
    assert b.load_settings({**ON, "BACKUP_TIME": "23:30"}).time == time(23, 30)
    with pytest.raises(b.BackupError, match="BACKUP_TIME"):
        b.load_settings({**ON, "BACKUP_TIME": "25:00"})


def test_sources_include_files_and_secrets(tmp_path):
    api = tree(tmp_path, "data", "reports", "core/keys")
    (tmp_path / "project" / ".env").write_text("B=2")
    paths, missing = b.collect_sources({}, tmp_path)
    for p in (api / "attachments", api / "data", api / "reports", api / "keys" / "master.key",
              api / ".env", api / "core" / "keys", tmp_path / "project" / ".env"):
        assert p in paths
    assert "api/static/logos" in missing


def test_custom_storage_path_under_app_is_followed(tmp_path):
    api = tree(tmp_path, "mail")
    paths, _ = b.collect_sources({"STORAGE_PATH": "/app/mail"}, tmp_path)
    assert api / "mail" in paths


def test_missing_key_fails_unless_key_is_in_environment(tmp_path):
    api = tree(tmp_path)
    (api / "keys" / "master.key").unlink()
    with pytest.raises(b.BackupError, match="master key"):
        b.collect_sources({}, tmp_path)
    b.collect_sources({"MASTER_KEY": "abc"}, tmp_path)


def test_missing_attachments_fails(tmp_path):
    (tree(tmp_path) / "attachments").rmdir()
    with pytest.raises(b.BackupError, match="attachments"):
        b.collect_sources({}, tmp_path)


def test_storage_path_outside_project_fails(tmp_path):
    tree(tmp_path)
    with pytest.raises(b.BackupError, match="STORAGE_PATH"):
        b.collect_sources({"STORAGE_PATH": "/mnt/files"}, tmp_path)
    with pytest.raises(b.BackupError, match="REPORT_STORAGE_ROOT"):
        b.collect_sources({"REPORT_STORAGE_ROOT": "../elsewhere"}, tmp_path)
