import fcntl
import json
import subprocess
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


class FakeRunner:
    """Stands in for psql, pg_dump and restic."""

    def __init__(self, fail=None):
        self.calls, self.envs, self.fail = [], [], fail or {}

    def __call__(self, argv, env):
        self.calls.append(argv)
        self.envs.append(env)
        for prefix, stderr in self.fail.items():
            if " ".join(argv).startswith(prefix) or (prefix.startswith("*") and prefix[1:] in argv):
                return subprocess.CompletedProcess(argv, 1, "", stderr)
        out = ""
        if argv[0] == "psql":
            out = "15.6\n" if "server_version" in argv[-1] else "invoice_master\ntenant_1\n"
        if argv[0] in ("pg_dump", "pg_dumpall"):
            Path(argv[argv.index("-f") + 1]).write_text("dump")
        return subprocess.CompletedProcess(argv, 0, out, "")

    def index(self, *prefix):
        return next(i for i, c in enumerate(self.calls) if c[: len(prefix)] == list(prefix))

    def called(self, *prefix):
        return any(c[: len(prefix)] == list(prefix) for c in self.calls)


def backup(tmp_path, run, env=None):
    tree(tmp_path / "src")
    pings = []
    settings = b.load_settings({**ON, **(env or {})})
    state = tmp_path / "state"
    error = manifest = None
    try:
        manifest = b.run_backup(settings, tmp_path / "src", state, run, pings.append)
    except b.BackupError as e:
        error = e
    status = json.loads((state / "status.json").read_text()) if (state / "status.json").exists() else None
    return manifest, status, pings, error


def test_every_database_is_dumped_before_restic(tmp_path):
    run = FakeRunner()
    manifest, status, pings, error = backup(tmp_path, run, {"SIDECAR_PLUGINS": "socialhub", "CLOUD_STORAGE_ENABLED": "true"})
    assert error is None
    assert [c[-1] for c in run.calls if c[0] == "pg_dump"] == ["invoice_master", "tenant_1"]
    assert run.index("pg_dump") < run.index("restic", "backup") < run.index("restic", "forget")
    assert status["ok"] is True and pings == ["https://ping.example"]
    assert [d["name"] for d in manifest["databases"]] == ["invoice_master", "tenant_1"]
    assert manifest["postgres_version"] == "15.6"
    assert manifest["not_covered"] == ["socialhub", "cloud attachment bucket"]
    forget = run.calls[run.index("restic", "forget")]
    assert [forget[forget.index(f"--keep-{k}") + 1] for k in ("daily", "weekly", "monthly")] == ["7", "4", "6"]
    assert not (tmp_path / "state" / "staging").exists()


def test_backup_uses_its_own_cloud_credentials_only(tmp_path):
    run = FakeRunner()
    backup(tmp_path, run, {"AWS_ACCESS_KEY_ID": "app-key", "BACKUP_AWS_ACCESS_KEY_ID": "backup-key"})
    assert run.envs[-1]["AWS_ACCESS_KEY_ID"] == "backup-key"
    assert run.envs[-1]["RESTIC_REPOSITORY"] == "s3:x/y"


def test_failed_dump_makes_no_snapshot(tmp_path):
    run = FakeRunner({"*tenant_1": "No space left on device"})
    _, status, pings, error = backup(tmp_path, run)
    assert "No space left" in str(error)
    assert not run.called("restic", "backup") and pings == [] and status["ok"] is False
    assert not (tmp_path / "state" / "staging").exists()


def test_wrong_password_never_initialises(tmp_path):
    run = FakeRunner({"restic cat config": "Fatal: wrong password or no key found"})
    _, status, _, error = backup(tmp_path, run)
    assert error and not run.called("restic", "init") and not run.called("restic", "backup")


def test_missing_repository_is_initialised_once(tmp_path):
    run = FakeRunner({"restic cat config": "Fatal: unable to open config file\nIs there a repository at the following location?"})
    _, _, _, error = backup(tmp_path, run)
    assert error is None and [c for c in run.calls if c[:2] == ["restic", "init"]] == [["restic", "init"]]


def test_second_run_is_refused_while_locked(tmp_path):
    run = FakeRunner()
    (tmp_path / "state").mkdir()
    with open(tmp_path / "state" / "lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        _, status, _, error = backup(tmp_path, run)
    assert "already running" in str(error) and run.calls == [] and status is None


def test_failure_keeps_last_success_and_hides_secrets(tmp_path):
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "status.json").write_text(json.dumps({"last_success_at": "2027-01-01T02:00:00+00:00"}))
    run = FakeRunner({"restic backup": "denied for p4ssw0rd and s3cr3t-key"})
    _, status, _, error = backup(tmp_path, run, {"BACKUP_AWS_SECRET_ACCESS_KEY": "s3cr3t-key"})
    assert status["last_success_at"] == "2027-01-01T02:00:00+00:00"
    said = str(error) + json.dumps(status)
    assert "p4ssw0rd" not in said and "s3cr3t-key" not in said and "denied" in said
