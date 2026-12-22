"""Plugin install/uninstall safety and the per-organization plugin gate."""
import asyncio
import json
import subprocess
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import APIRouter, FastAPI, HTTPException
from fastapi.testclient import TestClient

from commercial.plugin_management.services import git_installer as gi
from core.models.database import clear_tenant_context, set_tenant_context
from core.models.models import TenantPluginSettings
from core.utils import plugin_access_guard as guard


# ---------------------------------------------------------------------------
# Plugin ids and folders
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ("My Plugin", "my-plugin"),
    ("statement-tools", "statement-tools"),
    ("  Time_Tracking ", "time_tracking"),
    ("a1", "a1"),
])
def test_normalize_plugin_id_accepts_plain_names(raw, expected):
    assert gi.normalize_plugin_id(raw) == expected


@pytest.mark.parametrize("raw", [
    "", " ", "..", "../x", "a/b", "a\\b", ".hidden", "-lead", "a.b", "x" * 64, "na\nme", "%2e%2e",
])
def test_normalize_plugin_id_rejects_anything_that_could_leave_the_folder(raw):
    with pytest.raises(ValueError):
        gi.normalize_plugin_id(raw)


def test_plugin_dir_stays_inside_base(tmp_path):
    base = tmp_path / "dyn"
    base.mkdir()
    assert gi._plugin_dir(base, "demo-plugin") == base / "demo_plugin"
    outside = tmp_path / "outside"
    outside.mkdir()
    (base / "evil").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError):
        gi._plugin_dir(base, "evil")


def test_uninstall_refuses_traversal_builtin_and_unknown(tmp_path, monkeypatch):
    api_dir = tmp_path / "api"
    (api_dir / "plugins" / "investments").mkdir(parents=True)
    dyn = tmp_path / "dyn"
    dyn.mkdir()
    ui = tmp_path / "ui"
    ui.mkdir()
    keep = tmp_path / "keep.txt"
    keep.write_text("x")
    (dyn / "investments").mkdir()  # same name as a built-in: still not removable here
    monkeypatch.setattr(gi, "_API_DIR", api_dir)
    monkeypatch.setattr(gi, "_API_PLUGINS_DIR", dyn)
    monkeypatch.setattr(gi, "_UI_PLUGINS_DIR", ui)

    for bad in ("..", "../keep.txt", "%2e%2e", "a/b"):
        with pytest.raises(ValueError):
            gi.uninstall_plugin(bad)
    with pytest.raises(ValueError):
        gi.uninstall_plugin("investments")
    assert (dyn / "investments").exists()
    with pytest.raises(FileNotFoundError):
        gi.uninstall_plugin("never-installed")
    assert keep.exists() and dyn.exists()

    (dyn / "demo_plugin").mkdir()
    (ui / "demo_plugin").mkdir()
    gi.uninstall_plugin("demo-plugin")
    assert not (dyn / "demo_plugin").exists() and not (ui / "demo_plugin").exists()


# ---------------------------------------------------------------------------
# Git URL / ref validation, redaction
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("url", [
    "file:///etc",
    "file:///var/lib/repo",
    "https://user:secret@8.8.8.8/org/repo",
    "ssh://git:pw@8.8.8.8/org/repo",
    "https://127.0.0.1/org/repo",
    "https://169.254.169.254/latest",
    "https://localhost/org/repo",
    "git@127.0.0.1:org/repo.git",
    "https://8.8.8.8/a b",
    "https://8.8.8.8/a;rm -rf /",
])
def test_git_url_refuses_local_internal_and_credentialed_urls(url, monkeypatch):
    monkeypatch.delenv("OUTBOUND_WEBHOOKS_ALLOW_PRIVATE", raising=False)
    with pytest.raises(ValueError):
        gi._validate_git_url(url)


@pytest.mark.parametrize("url", ["https://8.8.8.8/org/repo", "git@8.8.8.8:org/repo.git", "ssh://git@8.8.8.8/org/repo"])
def test_git_url_accepts_public_hosts(url, monkeypatch):
    monkeypatch.delenv("OUTBOUND_WEBHOOKS_ALLOW_PRIVATE", raising=False)
    gi._validate_git_url(url)


def test_private_git_host_allowed_only_with_the_opt_in(monkeypatch):
    monkeypatch.setenv("OUTBOUND_WEBHOOKS_ALLOW_PRIVATE", "true")
    gi._validate_git_url("https://10.1.2.3/org/repo")


@pytest.mark.parametrize("ref", ["main", "v1.2.3", "feature/new-thing", "a" * 100])
def test_git_ref_accepts_normal_refs(ref):
    gi._validate_git_ref(ref)


@pytest.mark.parametrize("ref", ["", "-x", "--upload-pack=evil", "a..b", "a b", "a;b", "a" * 101])
def test_git_ref_refuses_options_and_odd_refs(ref):
    with pytest.raises(ValueError):
        gi._validate_git_ref(ref)


def test_redact_removes_tokens_and_url_credentials():
    assert "tok123" not in gi._redact("fatal: could not read https://tok123@host/x", "tok123")
    out = gi._redact("clone https://user:pw@host/x failed", None)
    assert "user" not in out and "pw" not in out and "https://***@host/x" in out
    assert gi._redact(None) == ""


# ---------------------------------------------------------------------------
# run_install: only what the run changed is replaced or restored
# ---------------------------------------------------------------------------

def _git(cwd, *args):
    subprocess.run(
        ["git", "-c", "user.email=ci@example.invalid", "-c", "user.name=ci", *args],
        cwd=cwd, check=True, capture_output=True,
    )


def _make_plugin_repo(path, name="Demo Plugin", extra=None):
    path.mkdir(parents=True)
    (path / "plugin.json").write_text(json.dumps({"name": name, "version": "1.0.0", "description": "d"}))
    (path / "__init__.py").write_text("")
    (path / "new_code.py").write_text("x = 1\n")
    for rel, text in (extra or {}).items():
        target = path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    _git(path, "init", "-q", "-b", "main")
    _git(path, "add", "-A")
    _git(path, "commit", "-q", "-m", "init")
    return path


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    api_dir = tmp_path / "api"
    (api_dir / "plugins" / "investments").mkdir(parents=True)
    dyn = tmp_path / "dyn"
    dyn.mkdir()
    ui = tmp_path / "ui"
    ui.mkdir()
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    monkeypatch.setattr(gi, "_API_DIR", api_dir)
    monkeypatch.setattr(gi, "_API_PLUGINS_DIR", dyn)
    monkeypatch.setattr(gi, "_UI_PLUGINS_DIR", ui)
    monkeypatch.setattr(gi, "_JOBS_DIR", jobs)
    return SimpleNamespace(dyn=dyn, ui=ui, repo_root=tmp_path / "repos")


def _run(repo):
    job = gi.InstallJob(job_id="job-" + repo.name, git_url=str(repo), ref="main")
    gi._save_job(job)
    gi.run_install(job.job_id)
    return gi.get_job(job.job_id)


def test_fresh_install_succeeds(dirs):
    repo = _make_plugin_repo(dirs.repo_root / "ok")
    job = _run(repo)
    assert job.status == "done", job.error
    assert (dirs.dyn / "demo_plugin" / "new_code.py").exists()
    assert (dirs.dyn / "demo_plugin" / ".install_meta.json").exists()


@pytest.mark.parametrize("name", ["../../evil", "../evil", "a/b", ".hidden", ""])
def test_manifest_name_cannot_point_outside_the_plugin_folder(dirs, name, tmp_path):
    repo = _make_plugin_repo(dirs.repo_root / "bad", name=name or " ")
    job = _run(repo)
    assert job.status == "failed"
    assert not (tmp_path / "evil").exists()
    assert list(dirs.dyn.iterdir()) == []


def test_manifest_cannot_take_over_a_builtin_plugin_name(dirs):
    repo = _make_plugin_repo(dirs.repo_root / "builtin", name="Investments")
    job = _run(repo)
    assert job.status == "failed"
    assert "built-in" in " ".join((s.detail or "") for s in job.steps)
    assert list(dirs.dyn.iterdir()) == []


def test_failed_reinstall_before_copy_keeps_the_working_install(dirs, monkeypatch):
    existing = dirs.dyn / "demo_plugin"
    existing.mkdir()
    (existing / "plugin.json").write_text("{}")
    (existing / "old_marker.txt").write_text("working")

    real_run = subprocess.run

    def fake_run(args, *a, **k):
        if args and args[0] == "pip":
            return subprocess.CompletedProcess(args, 1, "", "pip boom")
        return real_run(args, *a, **k)

    monkeypatch.setattr(gi.subprocess, "run", fake_run)
    repo = _make_plugin_repo(dirs.repo_root / "pipfail", extra={"requirements.txt": "nothing\n"})
    job = _run(repo)
    assert job.status == "failed"
    assert (existing / "old_marker.txt").read_text() == "working"
    assert not (existing / "new_code.py").exists()


def test_failure_after_copy_restores_the_previous_backend_and_ui(dirs, monkeypatch):
    old_api = dirs.dyn / "demo_plugin"
    old_api.mkdir()
    (old_api / "old_marker.txt").write_text("api-old")
    old_ui = dirs.ui / "demo_plugin"
    old_ui.mkdir()
    (old_ui / "old_ui.txt").write_text("ui-old")

    def boom(_dest):
        raise RuntimeError("frontend step exploded")

    monkeypatch.setattr(gi, "_validate_and_sanitize_ui_plugin", boom)
    repo = _make_plugin_repo(dirs.repo_root / "late", extra={"ui/index.ts": "export {}\n"})
    job = _run(repo)
    assert job.status == "failed"
    assert (old_api / "old_marker.txt").read_text() == "api-old"
    assert not (old_api / "new_code.py").exists()
    assert (old_ui / "old_ui.txt").read_text() == "ui-old"
    assert sorted(p.name for p in dirs.ui.iterdir()) == ["demo_plugin"]


def test_failure_after_copy_removes_a_fresh_install(dirs, monkeypatch):
    def boom(_dest):
        raise RuntimeError("frontend step exploded")

    monkeypatch.setattr(gi, "_validate_and_sanitize_ui_plugin", boom)
    repo = _make_plugin_repo(dirs.repo_root / "fresh", extra={"ui/index.ts": "export {}\n"})
    job = _run(repo)
    assert job.status == "failed"
    assert list(dirs.dyn.iterdir()) == []
    assert list(dirs.ui.iterdir()) == []


# ---------------------------------------------------------------------------
# The per-organization gate
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _reset_context():
    guard.invalidate_enabled_plugins_cache()
    yield
    clear_tenant_context()
    guard.invalidate_enabled_plugins_cache()


def _enabled(monkeypatch, *ids):
    monkeypatch.setattr(guard, "_enabled_plugins_for_tenant", lambda tenant_id: frozenset(ids))


def test_gate_allows_enabled_and_refuses_others(monkeypatch):
    _enabled(monkeypatch, "time-tracking")
    set_tenant_context(1)
    guard.require_plugin_enabled("time_tracking")()  # spelling does not matter
    with pytest.raises(HTTPException) as exc:
        guard.require_plugin_enabled("investments")()
    assert exc.value.status_code == 403
    assert isinstance(exc.value.detail, str) and "Tenant context required" not in exc.value.detail


def test_gate_leaves_requests_with_no_organization_to_route_auth(monkeypatch):
    _enabled(monkeypatch)
    clear_tenant_context()
    guard.require_plugin_enabled("investments")()


def test_gate_cache_is_used_and_can_be_cleared(monkeypatch):
    calls = []

    class FakeSession:
        def query(self, *_):
            return self

        def filter(self, *_):
            return self

        def first(self):
            calls.append(1)
            return (["investments"],)

        def close(self):
            pass

    import core.models.database as dbmod
    monkeypatch.setattr(dbmod, "SessionLocal", lambda: FakeSession())
    assert guard.is_plugin_enabled_for_tenant(5, "investments")
    assert guard.is_plugin_enabled_for_tenant(5, "investments")
    assert len(calls) == 1
    guard.invalidate_enabled_plugins_cache(5)
    assert guard.is_plugin_enabled_for_tenant(5, "investments")
    assert len(calls) == 2


def test_loader_gates_every_route_a_plugin_adds(monkeypatch):
    from plugins.loader import PluginLoader

    app = FastAPI()

    @app.middleware("http")
    async def _tenant(request, call_next):
        set_tenant_context(1)
        return await call_next(request)

    @app.get("/already-there")
    def already():
        return {"ok": True}

    before = {id(r) for r in app.routes}
    router = APIRouter()

    @router.get("/api/v1/demo/{n}")
    def get_demo(n: int):
        return {"n": n}

    @router.post("/api/v1/demo")
    def post_demo():
        return {"created": True}

    app.include_router(router)
    PluginLoader._gate_new_routes(app, "demo", before)

    client = TestClient(app)
    _enabled(monkeypatch)  # nothing enabled
    assert client.get("/api/v1/demo/3").status_code == 403
    assert client.post("/api/v1/demo").status_code == 403
    assert client.get("/already-there").status_code == 200  # not a plugin route
    _enabled(monkeypatch, "demo")
    assert client.get("/api/v1/demo/3").json() == {"n": 3}
    assert client.post("/api/v1/demo").status_code == 200
    assert client.get("/api/v1/demo/abc").status_code == 422  # normal validation still runs


# ---------------------------------------------------------------------------
# Router behaviour
# ---------------------------------------------------------------------------

from commercial.plugin_management import router as pm  # noqa: E402


def _run_async(coro):
    return asyncio.run(coro)


def _user(role="admin", superuser=False, tenant_id=1):
    return SimpleNamespace(role=role, is_superuser=superuser, tenant_id=tenant_id, id=7, email="a@example.invalid")


def test_mask_and_restore_round_trip():
    stored = {"api_key": "sk-live-123", "enable_ai_import": True, "max_tokens": 4000,
              "nested": {"client_secret": "shh", "label": "x"}, "empty_token": ""}
    shown = pm._mask_secrets(stored)
    assert shown["api_key"] == pm._SECRET_MASK
    assert shown["nested"]["client_secret"] == pm._SECRET_MASK
    assert shown["enable_ai_import"] is True and shown["max_tokens"] == 4000
    assert shown["empty_token"] == ""
    assert "sk-live-123" not in json.dumps(shown) and "shh" not in json.dumps(shown)
    assert pm._restore_masked(shown, stored) == stored
    edited = dict(shown, api_key="sk-new-999")
    assert pm._restore_masked(edited, stored)["api_key"] == "sk-new-999"
    assert "api_key" not in pm._restore_masked({"api_key": pm._SECRET_MASK}, {})


def test_masked_secrets_inside_lists_survive_an_unchanged_round_trip():
    stored = {"accounts": [{"name": "a", "api_key": "live-1"}, {"name": "b", "api_key": "live-2"}]}
    shown = pm._mask_secrets(stored)
    assert shown["accounts"][0]["api_key"] == pm._SECRET_MASK
    assert pm._restore_masked(shown, stored) == stored
    # A new entry has nothing stored behind its mask, so the mask is not kept.
    shown["accounts"].append({"name": "c", "api_key": pm._SECRET_MASK})
    restored = pm._restore_masked(shown, stored)
    assert restored["accounts"][:2] == stored["accounts"]
    assert restored["accounts"][2] == {"name": "c"}


def test_config_read_is_admin_only_masked_and_hides_public_access(monkeypatch):
    monkeypatch.setattr(pm, "_valid_plugins", lambda: {"investments"})
    settings = SimpleNamespace(plugin_config={"investments": {
        "api_key": "sk-live-123", "enable_ai_import": True,
        pm._PUBLIC_ACCESS_KEY: {"stripe_price_id": "price_x", "service_user_email": "svc@example.invalid"},
    }})
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = settings

    with pytest.raises(HTTPException) as exc:
        _run_async(pm.get_plugin_config("investments", db=db, current_user=_user(role="user")))
    assert exc.value.status_code == 403

    out = _run_async(pm.get_plugin_config("investments", db=db, current_user=_user()))
    assert out["config"] == {"api_key": pm._SECRET_MASK, "enable_ai_import": True}


def _settings():
    return TenantPluginSettings(
        tenant_id=1, enabled_plugins=["investments"],
        plugin_config={"investments": {"api_key": "sk-live-123", "keep": 1,
                                       pm._PUBLIC_ACCESS_KEY: {"enabled": False}}},
    )


def _db_with(settings):
    db = MagicMock()
    db.query.return_value.filter.return_value.with_for_update.return_value.first.return_value = settings
    return db


def test_config_write_needs_a_grant(monkeypatch):
    monkeypatch.setattr(pm, "_valid_plugins", lambda: {"investments"})
    monkeypatch.setattr(pm, "_get_allowed_plugin_ids_for_tenant", lambda db, tid: set())
    db = _db_with(_settings())
    with pytest.raises(HTTPException) as exc:
        _run_async(pm.update_plugin_config("investments", {"config": {"a": 1}}, db=db, current_user=_user()))
    assert exc.value.status_code == 403
    db.commit.assert_not_called()


def test_config_write_keeps_secrets_and_ignores_public_access(monkeypatch):
    monkeypatch.setattr(pm, "_valid_plugins", lambda: {"investments"})
    monkeypatch.setattr(pm, "_get_allowed_plugin_ids_for_tenant", lambda db, tid: {"investments"})
    settings = _settings()
    db = _db_with(settings)
    payload = {"config": {
        "api_key": pm._SECRET_MASK, "keep": 2,
        pm._PUBLIC_ACCESS_KEY: {"enabled": True, "service_user_email": "x@example.invalid"},
    }}
    out = _run_async(pm.update_plugin_config("investments", payload, db=db, current_user=_user()))
    saved = settings.plugin_config["investments"]
    assert saved["api_key"] == "sk-live-123"
    assert saved["keep"] == 2
    assert saved[pm._PUBLIC_ACCESS_KEY] == {"enabled": False}
    assert out["config"]["api_key"] == pm._SECRET_MASK
    db.commit.assert_called_once()


def test_config_write_size_is_capped(monkeypatch):
    monkeypatch.setattr(pm, "_valid_plugins", lambda: {"investments"})
    monkeypatch.setattr(pm, "_get_allowed_plugin_ids_for_tenant", lambda db, tid: {"investments"})
    db = _db_with(_settings())
    big = {"config": {"blob": "x" * (pm._MAX_PLUGIN_CONFIG_BYTES + 10)}}
    with pytest.raises(HTTPException) as exc:
        _run_async(pm.update_plugin_config("investments", big, db=db, current_user=_user()))
    assert exc.value.status_code == 413
    db.commit.assert_not_called()


def test_full_registry_is_admin_only_others_get_the_public_list(monkeypatch):
    monkeypatch.setattr(pm.plugin_loader, "get_registry", lambda: [{"name": "p", "git_source": {"git_url": "https://private"}}])
    monkeypatch.setattr(pm.plugin_loader, "get_public_registry", lambda: [{"name": "p"}])
    assert "git_source" in _run_async(pm.get_plugin_registry_full(current_user=_user()))["plugins"][0]
    assert "git_source" in _run_async(pm.get_plugin_registry_full(current_user=_user(role="user", superuser=True)))["plugins"][0]
    assert _run_async(pm.get_plugin_registry_full(current_user=_user(role="user")))["plugins"] == [{"name": "p"}]


def test_sidecar_token_requires_the_plugin_to_be_enabled(monkeypatch):
    monkeypatch.setattr(pm, "_valid_plugins", lambda: {"socialhub"})
    monkeypatch.setattr(pm, "is_plugin_enabled_for_tenant", lambda tid, pid: False)
    with pytest.raises(HTTPException) as exc:
        _run_async(pm.generate_plugin_sidecar_token("socialhub", db=MagicMock(), current_user=_user(role="user")))
    assert exc.value.status_code == 403


def test_uninstall_unknown_or_builtin_touches_no_organization_data(monkeypatch):
    db = MagicMock()
    for raised, code in ((FileNotFoundError("nope"), 404), (ValueError("built-in"), 400)):
        def fake(_pid, raised=raised):
            raise raised

        monkeypatch.setattr(pm, "uninstall_plugin", fake)
        with pytest.raises(HTTPException) as exc:
            _run_async(pm.uninstall_plugin_endpoint("investments", db=db, current_user=_user(superuser=True)))
        assert exc.value.status_code == code
    db.query.assert_not_called()
    db.commit.assert_not_called()


def test_uninstall_success_clears_grants_and_enablement_after_files(monkeypatch):
    order = []
    monkeypatch.setattr(pm, "uninstall_plugin", lambda pid: order.append("files"))
    ts = SimpleNamespace(enabled_plugins=["demo", "other"], updated_at=None)
    db = MagicMock()
    db.query.return_value.all.return_value = [ts]
    db.commit.side_effect = lambda: order.append("commit")
    cleared = []
    monkeypatch.setattr(pm, "invalidate_enabled_plugins_cache", lambda *a: cleared.append(a))
    out = _run_async(pm.uninstall_plugin_endpoint("demo", db=db, current_user=_user(superuser=True)))
    assert order == ["files", "commit"]
    assert ts.enabled_plugins == ["other"]
    assert cleared and "uninstalled" in out["message"]


def test_uninstall_requires_super_admin():
    with pytest.raises(HTTPException) as exc:
        _run_async(pm.uninstall_plugin_endpoint("demo", db=MagicMock(), current_user=_user()))
    assert exc.value.status_code == 403


def test_disable_uses_the_same_spelling_as_enable(monkeypatch):
    ts = SimpleNamespace(enabled_plugins=["time-tracking"], updated_at=None)
    db = _db_with(ts)
    monkeypatch.setattr(pm, "invalidate_enabled_plugins_cache", lambda *a: None)
    out = _run_async(pm.disable_plugin("time_tracking", db=db, current_user=_user()))
    assert out["enabled_plugins"] == []
