# Nightly Off-server Backup Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Status:** Tasks 1–5 done and merged (#620); review fixes there go beyond this
plan. Task 6 needs the operator.

**Goal:** A nightly encrypted off-server copy of databases, files and secrets, with a tested full-server restore.

**Architecture:** The Compose `backup` service becomes a long-running container that dumps every database, then runs restic over the dumps and the app's files, mounted read-only. A second script in the same image restores onto a fresh checkout.

**Tech Stack:** Python 3 standard library only, restic, PostgreSQL 15 client tools, image based on `postgres:15`.

**Spec:** `docs/superpowers/specs/2026-12-22-nightly-offsite-backup-design.md`

## Global Constraints
- Retention: 7 daily, 4 weekly, 6 monthly.
- Unhealthy when the last success is older than 36 hours.
- Backup is off unless `BACKUP_REPOSITORY` and `BACKUP_PASSWORD` are set; when on, `BACKUP_PING_URL` is required.
- Settings (project-root `.env`): `BACKUP_REPOSITORY`, `BACKUP_PASSWORD`, `BACKUP_AWS_ACCESS_KEY_ID`, `BACKUP_AWS_SECRET_ACCESS_KEY`, `BACKUP_PING_URL`, `BACKUP_TIME` (UTC `HH:MM`, default `02:00`).
- Database list comes from the server, never a fixed list.
- Any failed step fails the whole run. No secret value is ever logged.
- The repository is public: no host names, addresses or real keys in code, tests or docs.
- Stage files by explicit path only.

## Review Focus
- A run started while another is running: the second exits with an error, nothing is touched.
- Wrong restic password on an existing repository: the run fails and does **not** initialise a new one.
- An optional folder that was never created (`api/data`): skipped and named in the manifest; a missing `api/attachments` or encryption key fails the run.
- A dump that fails half way (disk full, database dropped mid-run): no snapshot is made and staging is cleared.
- A storage setting pointing outside the project (`STORAGE_PATH=/mnt/files`): the run fails naming it, never silently omits it.

## Files
- `infra/backup/yfw_backup.py` — settings, source list, backup, verify, health, scheduler
- `infra/backup/yfw_restore.py` — restore onto a fresh checkout
- `infra/backup/Dockerfile`, `infra/backup/README.md`
- `infra/backup/tests/test_yfw_backup.py`, `test_yfw_restore.py`, `end_to_end.sh`
- Modify: `docker-compose.yml`, `docker-compose-quay.yml`, `docs/technical-notes/DATABASE_MIGRATION_GUIDE_Multitenants.md` (§5.3)

Unit tests run with: `/usr/local/bin/python -m pytest infra/backup/tests --noconftest -q -p no:cacheprovider`

---

### Task 1: Settings and the list of things to back up

**Files:** Create `infra/backup/yfw_backup.py`, `infra/backup/tests/test_yfw_backup.py`

**Interfaces — Produces:**
- `class BackupError(Exception)`
- `load_settings(env: Mapping[str, str]) -> Settings | None` (`None` = off). Fields: `repository, password, ping_url, time: datetime.time, env`.
- `host_path(source: Path, value: str) -> Path` — maps a path as the app sees it (relative, or under `/app`) to `source/project/api/...`.
- `collect_sources(env, source: Path) -> tuple[list[Path], list[str]]` — paths to copy, and names of absent optional ones.

- [ ] **Step 1: Write the failing tests**

```python
import sys
from datetime import time
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import yfw_backup as b

ON = {"BACKUP_REPOSITORY": "s3:x/y", "BACKUP_PASSWORD": "p", "BACKUP_PING_URL": "https://ping.example"}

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
```

- [ ] **Step 2: Run tests; expect failure** (`ModuleNotFoundError: yfw_backup`).
- [ ] **Step 3: Implement.** Folder list: `api/attachments` (required), then optional `api/data` (`STORAGE_PATH`), `api/reports` (`REPORT_STORAGE_ROOT`), `UPLOAD_PATH`, `LOCAL_STORAGE_PATH`, `api/api/batch_files`, `api/static/logos`, `api/core/static/logos`, `api/core/keys`, `source/plugins_dynamic`, `source/ui_plugins_dynamic`, `project/.env`; required `api/.env`; key file at `MASTER_KEY_PATH` (default `/app/keys/master.key`) unless `MASTER_KEY` is set. De-duplicate paths.
- [ ] **Step 4: Run tests; expect all pass.**
- [ ] **Step 5: Commit** `feat: backup settings and source list` (the two files).

### Task 2: One backup run

**Files:** Modify `yfw_backup.py`, `test_yfw_backup.py`

**Interfaces — Produces:**
- `Runner = Callable[[list[str], dict], subprocess.CompletedProcess]`
- `list_databases(run, env) -> list[str]` — `psql -tAc "select datname from pg_database where not datistemplate and datallowconn order by 1"`.
- `run_backup(settings, source: Path, state: Path, run: Runner, ping: Callable[[str], None]) -> dict` — returns and writes the manifest; writes `state/status.json` `{"ok", "finished_at", "last_success_at", "error"}`.

Order: lock `state/lock` (`fcntl`, non-blocking) → empty `state/staging` → `pg_dumpall --globals-only` → `pg_dump -Fc -f staging/db/<name>.dump <name>` per database → `manifest.json` → ensure repository (`restic cat config`; initialise **only** when stderr says the repository does not exist) → `restic backup --host yfw --tag nightly <staging> <sources>` → `restic forget --host yfw --group-by host --keep-daily 7 --keep-weekly 4 --keep-monthly 6 --prune` → status → ping. Staging is cleared afterwards whether it worked or not. `restic` gets `RESTIC_REPOSITORY`, `RESTIC_PASSWORD` and the two `BACKUP_AWS_*` keys as `AWS_*`.

Manifest: `time`, `commit` (read from `source/project/.git`, or `None`), `postgres_version`, `databases` (name, bytes), `files` (path, bytes), `missing`, `not_covered` (names from `SIDECAR_PLUGINS`; plus `"cloud attachment bucket"` when `CLOUD_STORAGE_ENABLED` is true).

- [ ] **Step 1: Write the failing tests**, using a `FakeRunner` that records argv, creates the `-f` target of `pg_dump`, answers `psql` with `"invoice_master\ntenant_1\n"`, and can be told to fail a named command with a given stderr.

```python
def test_every_database_is_dumped_before_restic(tmp_path):
    ...
    assert [c[-1] for c in run.calls if c[0] == "pg_dump"] == ["invoice_master", "tenant_1"]
    assert run.index("pg_dump") < run.index("restic", "backup")
    assert status["ok"] is True and pings == ["https://ping.example"]

def test_failed_dump_makes_no_snapshot(tmp_path):
    ...  # fail pg_dump of tenant_1
    assert not run.called("restic", "backup") and pings == [] and status["ok"] is False
    assert not (state / "staging" / "db").exists()

def test_wrong_password_never_initialises(tmp_path):
    ...  # fail "restic cat config" with "wrong password or no key found"
    assert not run.called("restic", "init")

def test_missing_repository_is_initialised_once(tmp_path):
    ...  # stderr "repository does not exist"
    assert run.called("restic", "init")

def test_second_run_is_refused_while_locked(tmp_path):
    ...  # hold the lock, call run_backup
    assert run.calls == []   # raises BackupError("already running")

def test_failure_keeps_last_success_and_hides_secrets(tmp_path, capsys):
    ...
    assert status["last_success_at"] == previous
    assert "p4ssw0rd" not in capsys.readouterr().out + json.dumps(status)
```

- [ ] **Step 2: Run; expect failure.** - [ ] **Step 3: Implement.** - [ ] **Step 4: Run; all pass.**
- [ ] **Step 5: Commit** `feat: nightly backup run`.

### Task 3: Health, verify, scheduler, command line

**Files:** Modify `yfw_backup.py`, `test_yfw_backup.py`

**Interfaces — Produces:** `is_healthy(settings, status: dict | None, now, started_at) -> bool`; `next_run(now, at: time) -> datetime`; `verify(settings, state, run) -> list[str]` (problems, empty = good); `main(argv) -> int` with `run | verify | health | schedule`.

- `verify`: `restic restore latest --include <staging> --target state/verify`; for each dumped database `createdb restore_check_<name>`, `pg_restore --exit-on-error -d` it, then `dropdb` (also on failure); report any database in the manifest without a dump.
- `schedule`: off → log once and sleep; on → run at once if no success in 24 h, then at `BACKUP_TIME`; a failed run is logged and the loop continues; `restic check` on Sundays.

- [ ] **Step 1: Failing tests**

```python
def test_health():
    now = datetime(2027, 1, 3, 12, tzinfo=timezone.utc)
    ok = lambda h: {"last_success_at": (now - timedelta(hours=h)).isoformat()}
    assert b.is_healthy(None, None, now, now)                      # backup off
    assert b.is_healthy(s, ok(35), now, now)
    assert not b.is_healthy(s, ok(37), now, now)
    assert b.is_healthy(s, None, now, now - timedelta(hours=1))    # first run pending
    assert not b.is_healthy(s, None, now, now - timedelta(hours=37))

def test_next_run_is_today_or_tomorrow():
    at = time(2, 0)
    assert b.next_run(datetime(2027,1,3,1,0,tzinfo=timezone.utc), at).day == 3
    assert b.next_run(datetime(2027,1,3,2,0,tzinfo=timezone.utc), at).day == 4

def test_verify_drops_temporary_database_even_when_restore_fails(tmp_path):
    ...  # fail pg_restore
    assert problems and run.called("dropdb", "restore_check_tenant_1")
```

- [ ] **Step 2: fail.** - [ ] **Step 3: implement.** - [ ] **Step 4: pass.**
- [ ] **Step 5: Commit** `feat: backup health, verify and schedule`.

### Task 4: Restore

**Files:** Create `infra/backup/yfw_restore.py`, `infra/backup/tests/test_yfw_restore.py`

**Interfaces — Consumes:** `load_settings`, `list_databases`, `Runner`, `BackupError`. **Produces:** `run_restore(settings, target: Path, run, *, overwrite=False, snapshot="latest") -> dict` (the manifest).

Order: refuse if any database starts with `TENANT_DATABASE_PREFIX` (default `tenant_`) and not `overwrite` → `restic restore` into a temporary directory → read manifest → copy `source/project/...` into `target/...` and the two plugin volumes into theirs (keep file modes) → apply `globals.sql`, tolerating only `already exists` errors → per database: `dropdb --if-exists --force` and `createdb` (not for `postgres`, which uses `pg_restore --clean --if-exists`), then `pg_restore --exit-on-error`. Ends by printing the next commands: start the stack, then `docker compose exec api python scripts/reindex_search_data.py`.

- [ ] **Step 1: Failing tests**

```python
def test_refuses_when_organization_databases_exist(tmp_path):
    with pytest.raises(r.BackupError, match="--overwrite"):
        r.run_restore(s, tmp_path, run_listing(["invoice_master", "tenant_1"]))
    assert not run.called("restic", "restore") and not run.called("dropdb")

def test_fresh_server_restores_files_and_every_database(tmp_path): ...
    assert (target / "api" / "keys" / "master.key").read_text() == "k"
    assert restored_databases(run) == ["invoice_master", "tenant_1"]

def test_role_already_exists_is_tolerated_other_errors_are_not(tmp_path): ...
```

- [ ] **Step 2: fail.** - [ ] **Step 3: implement.** - [ ] **Step 4: pass.**
- [ ] **Step 5: Commit** `feat: full-server restore`.

### Task 5: Packaging, documentation and an end-to-end run

**Files:** Create `infra/backup/Dockerfile`, `README.md`, `tests/end_to_end.sh`; modify both Compose files and the migration guide §5.3.

- `Dockerfile`: `FROM postgres:15`, install `python3 restic ca-certificates`, copy both scripts, `ENTRYPOINT ["python3", "/opt/yfw/yfw_backup.py"]`, `CMD ["schedule"]`.
- Compose service: `build: ./infra/backup`, no `profiles`, `restart: unless-stopped`, `env_file: ./api/.env`, `PGHOST/PGUSER/PGPASSWORD`, the six `BACKUP_*` values as `${NAME:-}`, the same `MASTER_KEY`, `MASTER_KEY_PATH`, `SIDECAR_PLUGINS`, `TENANT_DATABASE_PREFIX` the api service receives; volumes `.:/source/project:ro`, `api_plugins_dynamic_data:/source/plugins_dynamic:ro`, `ui_plugins_dynamic_data:/source/ui_plugins_dynamic:ro`, `backup_state:/state`; `healthcheck` = `health`.
- `README.md`: bucket setup (versioning on; policy without `s3:DeleteObjectVersion`; old versions expire after 30 days); keep password and keys off the server; turn on versioning for the attachment bucket; enable with `docker compose up -d --build backup`; `run`, `verify`; fresh-machine restore (check out the manifest's commit, put the settings in `.env`, start only `postgres-master`, then `docker compose run --rm -v ./:/target --entrypoint python3 backup /opt/yfw/yfw_restore.py --target /target`, adding the plugin volumes writable).
- `end_to_end.sh`: own throwaway Docker network, `postgres:15`, a local restic repository in a temp directory, fake project tree; `run` → `verify` → restore into an empty second postgres → assert a known row and a known file; remove everything it created, by name.

- [ ] **Step 1:** Write `end_to_end.sh`. - [ ] **Step 2:** Run it on a machine with Docker; expect failure at image build.
- [ ] **Step 3:** Write Dockerfile, Compose changes and docs. - [ ] **Step 4:** `docker compose config -q` for both files, then `end_to_end.sh` prints `END TO END: OK`.
- [ ] **Step 5: Commit** `feat: backup service in compose, restore guide`.

### Task 6: First real run (needs the operator)

- [ ] Operator creates the bucket, credentials and ping URL, stores the password off the server, and adds the `BACKUP_*` lines to the server's `.env`.
- [ ] `docker compose up -d --build backup`, then `run`; expect `status.json` `ok: true` and the ping received.
- [ ] `verify` reports no problems.
- [ ] Restore onto an empty stack on separate containers and volumes (never the live ones): log in, read an encrypted field, open an attachment.
- [ ] Set a wrong password temporarily; expect a failed run, no new repository, and unhealthy after 36 h (check by editing the copy of `status.json`); restore the setting.
