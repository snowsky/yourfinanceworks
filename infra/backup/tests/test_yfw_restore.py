import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import yfw_restore as r

ON = {"BACKUP_REPOSITORY": "s3:x/y", "BACKUP_PASSWORD": "l0ng-t3st-pass", "BACKUP_PING_URL": "https://ping.example", "PGUSER": "postgres"}
SOURCE, STATE = Path("/source"), Path("/state")


class Server:
    """Stands in for restic and the postgres tools; `cp` really copies."""

    def __init__(self, databases=("invoice_master",), psql_errors="", plugins=False, not_ready=0, broken_restore=False):
        self.not_ready, self.broken_restore = not_ready, broken_restore
        self.databases, self.psql_errors, self.plugins, self.calls, self.applied = databases, psql_errors, plugins, [], []

    def __call__(self, argv, env):
        self.calls.append(argv)
        out = err = ""
        if argv[0] == "pg_isready":
            self.not_ready -= 1
            return subprocess.CompletedProcess(argv, 1 if self.not_ready >= 0 else 0, "", "")
        if argv[0] == "pg_restore" and self.broken_restore:
            return subprocess.CompletedProcess(argv, 1, "", "bad dump")
        if argv[0] == "cp":
            return subprocess.run(argv, capture_output=True, text=True)
        if argv[0] == "psql" and "-tAc" in argv:
            out = "\n".join(self.databases)
        elif argv[0] == "psql":
            self.applied.append(Path(argv[-1]).read_text())
            err = self.psql_errors
        if argv[:2] == ["restic", "restore"]:
            root = Path(argv[argv.index("--target") + 1])
            api = root / "source" / "project" / "api"
            (api / "keys").mkdir(parents=True)
            (api / "keys" / "master.key").write_text("k")
            (api / ".env").write_text("OLD=1")
            (api.parent / ".env").write_text("POSTGRES_PASSWORD=old")
            if self.plugins:
                (root / "source" / "plugins_dynamic" / "p").mkdir(parents=True)
                (root / "source" / "plugins_dynamic" / "p" / "plugin.json").write_text("{}")
            staging = root / "state" / "staging"
            (staging / "db").mkdir(parents=True)
            (staging / "globals.sql").write_text("CREATE ROLE postgres;\nALTER ROLE postgres WITH PASSWORD 'old';\nCREATE ROLE other;\n")
            for name in ("invoice_master", "tenant_1"):
                (staging / "db" / f"{name}.dump").write_text("dump")
            (staging / "manifest.json").write_text(json.dumps({"databases": [{"name": "invoice_master"}, {"name": "tenant_1"}]}))
        return subprocess.CompletedProcess(argv, 0, out, err)

    def restored(self):
        return [Path(c[-1]).stem for c in self.calls if c[0] == "pg_restore"]


def restore(tmp_path, server, **kwargs):
    return r.run_restore(r.load_settings(ON), tmp_path / "target", server, source=SOURCE, state=tmp_path / "state", snapshot_state=STATE,
                         plugins_target=tmp_path / "plugins", **kwargs)


def test_refuses_when_organization_databases_exist(tmp_path):
    server = Server(databases=("invoice_master", "tenant_1"))
    with pytest.raises(r.BackupError, match="--overwrite"):
        restore(tmp_path, server)
    assert not any(c[:2] == ["restic", "restore"] or c[0] == "dropdb" for c in server.calls)


def test_fresh_server_restores_files_and_every_database(tmp_path):
    server = Server()
    restore(tmp_path, server)
    assert (tmp_path / "target" / "api" / "keys" / "master.key").read_text() == "k"
    assert server.restored() == ["invoice_master", "tenant_1"]
    assert ["createdb", "tenant_1"] in server.calls


def test_overwrite_replaces_existing_databases(tmp_path):
    server = Server(databases=("invoice_master", "tenant_1"))
    restore(tmp_path, server, overwrite=True)
    assert ["dropdb", "--if-exists", "--force", "tenant_1"] in server.calls


def test_own_password_changes_only_after_the_databases(tmp_path):
    server = Server()
    restore(tmp_path, server)
    assert "ALTER ROLE postgres" not in server.applied[0] and "CREATE ROLE other" in server.applied[0]
    assert "ALTER ROLE postgres" in server.applied[-1]
    order = [c[0] for c in server.calls]
    assert order.index("pg_restore") < len(order) - 1 - order[::-1].index("psql")


def test_role_already_exists_is_tolerated_other_errors_are_not(tmp_path):
    restore(tmp_path, Server(psql_errors='psql:g:1: ERROR:  role "postgres" already exists'))
    with pytest.raises(r.BackupError, match="permission denied"):
        restore(tmp_path / "b", Server(psql_errors="psql:g:1: ERROR:  permission denied"))


def test_plugin_files_need_their_volume(tmp_path):
    with pytest.raises(r.BackupError, match="plugins_dynamic"):
        restore(tmp_path, Server(plugins=True))
    (tmp_path / "b" / "plugins" / "plugins_dynamic").mkdir(parents=True)
    restore(tmp_path / "b", Server(plugins=True))
    assert (tmp_path / "b" / "plugins" / "plugins_dynamic" / "p" / "plugin.json").exists()


def test_backup_is_paused_from_the_moment_restore_writes(tmp_path):
    with pytest.raises(r.BackupError):
        restore(tmp_path, Server(broken_restore=True))
    assert (tmp_path / "state" / "paused").exists()


def test_failed_restore_leaves_the_env_files_alone_so_it_can_be_rerun(tmp_path):
    (tmp_path / "target" / "api").mkdir(parents=True)
    (tmp_path / "target" / ".env").write_text("POSTGRES_PASSWORD=temporary")
    with pytest.raises(r.BackupError):
        restore(tmp_path, Server(broken_restore=True))
    assert (tmp_path / "target" / ".env").read_text() == "POSTGRES_PASSWORD=temporary"
    restore(tmp_path, Server())
    assert (tmp_path / "target" / ".env").read_text() == "POSTGRES_PASSWORD=old"
    assert (tmp_path / "target" / "api" / ".env").read_text() == "OLD=1"


def test_waits_for_the_database_to_accept_connections(tmp_path, monkeypatch):
    monkeypatch.setattr("yfw_backup.clock.sleep", lambda seconds: None)
    server = Server(not_ready=3)
    restore(tmp_path, server)
    assert [c[0] for c in server.calls[:4]] == ["pg_isready"] * 4


def test_plugins_are_replaced_and_other_files_are_kept(tmp_path):
    class WithProjectPlugins(Server):
        def __call__(self, argv, env):
            result = super().__call__(argv, env)
            if argv[:2] == ["restic", "restore"]:
                root = Path(argv[argv.index("--target") + 1]) / "source" / "project" / "api"
                (root / "plugins_dynamic").mkdir()
            return result

    volume = tmp_path / "plugins" / "plugins_dynamic"
    newer = [volume / "added-later" / "plugin.json",
             tmp_path / "target" / "api" / "plugins_dynamic" / "added-later" / "plugin.json",
             tmp_path / "target" / "api" / "attachments" / "newer.txt"]
    for path in newer:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")

    restore(tmp_path, WithProjectPlugins(plugins=True, databases=("tenant_1",)), overwrite=True)

    assert (volume / "p" / "plugin.json").exists()
    assert not newer[0].parent.exists() and not newer[1].parent.exists()
    assert newer[2].exists()


def test_overwrite_removes_organizations_created_after_the_backup(tmp_path):
    server = Server(databases=("analytics", "invoice_master", "tenant_1", "tenant_2"))
    restore(tmp_path, server, overwrite=True)
    dropped = [c[-1] for c in server.calls if c[0] == "dropdb"]
    assert "tenant_2" in dropped and "analytics" not in dropped


def test_newer_organizations_survive_a_restore_that_fails(tmp_path):
    server = Server(databases=("tenant_2",), broken_restore=True)
    with pytest.raises(r.BackupError):
        restore(tmp_path, server, overwrite=True)
    assert ["dropdb", "--if-exists", "--force", "tenant_2"] not in server.calls
