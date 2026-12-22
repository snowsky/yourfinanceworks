"""
Git-based plugin installer for YourFinanceWORKS.

Clones a plugin repository into api/plugins/ and optionally copies
its ui/ directory into ui/src/plugins/. A server restart and frontend
rebuild are required after installation for the plugin to become active.
"""

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# TypeScript / JSDoc comment safety helpers
# ---------------------------------------------------------------------------
_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)


def _sanitize_ts_comments(path: Path) -> bool:
    """Replace bare ``*/`` sequences inside block comments with ``* /``.

    Returns True if the file was modified.
    """
    text = path.read_text(encoding="utf-8")

    def _fix(m: re.Match) -> str:
        # Only fix occurrences that are NOT the genuine closing delimiter
        # (i.e. ``*/`` that appears in the interior of the comment body).
        body = m.group(0)
        # Replace interior */ (not the final one that closes the comment)
        fixed = re.sub(r"\*/(?!$)", "* /", body[2:-2])  # strip /* … */
        return "/*" + fixed + "*/"

    new_text = _BLOCK_COMMENT_RE.sub(_fix, text)
    if new_text != text:
        path.write_text(new_text, encoding="utf-8")
        return True
    return False


def _validate_and_sanitize_ui_plugin(dest_ui: Path) -> list[str]:
    """Scan all .ts/.tsx files under *dest_ui*, auto-fix dangerous comment
    patterns, and return a list of warning messages (empty = all OK).
    """
    warnings: list[str] = []
    for ts_file in dest_ui.rglob("*.ts*"):
        try:
            if _sanitize_ts_comments(ts_file):
                warnings.append(f"Auto-fixed block comment in {ts_file.name}")
        except Exception as exc:
            warnings.append(f"Could not sanitize {ts_file.name}: {exc}")
    return warnings

# Paths relative to this file:
# api/commercial/plugin_management/services/git_installer.py
#  ^4 parents up = api/
_API_DIR = Path(__file__).parent.parent.parent.parent
# In Dual-Path mode, new plugins go to the dynamic volumes
_API_PLUGINS_DIR = Path("/app/plugins_dynamic")
_UI_PLUGINS_DIR = Path(os.environ.get("UI_PLUGINS_DIR", "/app/src/plugins_dynamic"))

# ``file://`` is deliberately not accepted: it would let an install read any
# git repository on the API server's own disk.
_VALID_GIT_URL = re.compile(
    r"^(https?://[^\s]+|git@[^\s:]+:[^\s]+|ssh://[^\s]+)$"
)
_SCP_STYLE_URL = re.compile(r"^git@([^\s:]+):")
_GIT_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$")

# A plugin id becomes a folder name under the plugin directories, so it may only
# be a plain name: no dots, slashes or anything else that could point elsewhere.
_PLUGIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")


def normalize_plugin_id(raw: str) -> str:
    """Canonical plugin id ('My Plugin' -> 'my-plugin'); ValueError if unusable."""
    candidate = str(raw).strip().lower().replace(" ", "-")
    if not _PLUGIN_ID_RE.fullmatch(candidate):
        raise ValueError(f"Invalid plugin id: {raw!r}")
    return candidate


def _plugin_dir(base: Path, plugin_id: str) -> Path:
    """The folder for ``plugin_id`` under ``base``, never outside it."""
    folder = normalize_plugin_id(plugin_id).replace("-", "_")
    path = base / folder
    if path.resolve().parent != base.resolve():
        raise ValueError(f"Plugin folder for {plugin_id!r} is outside the plugin directory")
    return path


def is_builtin_plugin(plugin_id: str) -> bool:
    """True when a plugin of this name ships with the application itself."""
    folder = normalize_plugin_id(plugin_id).replace("-", "_")
    return (_API_DIR / "plugins" / folder).exists()


def _redact(text: Optional[str], token: Optional[str] = None) -> str:
    """Remove a clone token and any ``user:pass@`` part of URLs from log/error text."""
    out = text or ""
    if token:
        out = out.replace(token, "***")
    return re.sub(r"(?P<scheme>[a-zA-Z][a-zA-Z0-9+.-]*://)[^/@\s]+@", r"\g<scheme>***@", out)

# Job store — persisted to disk so jobs survive uvicorn --reload restarts
# triggered by the file watcher when new plugin files are written.
_JOBS_DIR = Path(tempfile.gettempdir()) / "yfworks_plugin_jobs"
_JOBS_DIR.mkdir(exist_ok=True)

# Tokens are kept in-memory ONLY — never written to disk.
# They are only needed during the clone step (step 1), which completes
# before uvicorn --reload is triggered by new plugin files in step 4/5.
_job_tokens: dict[str, str] = {}


def _job_path(job_id: str) -> Path:
    return _JOBS_DIR / f"{job_id}.json"


def _save_job(job: "InstallJob") -> None:
    try:
        _job_path(job.job_id).write_text(json.dumps(job.to_dict()), encoding="utf-8")
    except Exception as exc:
        logger.warning("Could not persist install job %s: %s", job.job_id, exc)


def _load_job(job_id: str) -> Optional["InstallJob"]:
    path = _job_path(job_id)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        job = InstallJob(
            job_id=data["job_id"],
            git_url=data["git_url"],
            ref=data["ref"],
            status=data["status"],
            plugin_id=data.get("plugin_id"),
            error=data.get("error"),
            restart_required=data.get("restart_required", True),
            created_at=datetime.fromisoformat(data["created_at"]),
        )
        for s in data.get("steps", []):
            step = InstallStep(label=s["label"], status=s["status"], detail=s.get("detail"))
            job.steps.append(step)
        return job
    except Exception as exc:
        logger.warning("Could not load install job %s: %s", job_id, exc)
        return None


@dataclass
class InstallStep:
    label: str
    status: str = "pending"   # pending | running | done | failed
    detail: Optional[str] = None


@dataclass
class InstallJob:
    job_id: str
    git_url: str
    ref: str
    status: str = "pending"   # pending | running | done | failed
    plugin_id: Optional[str] = None
    error: Optional[str] = None
    restart_required: bool = True
    steps: list = field(default_factory=list)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_dict(self) -> dict:
        return {
            "job_id": self.job_id,
            "git_url": self.git_url,
            "ref": self.ref,
            "status": self.status,
            "plugin_id": self.plugin_id,
            "error": self.error,
            "restart_required": self.restart_required,
            "steps": [
                {"label": s.label, "status": s.status, "detail": s.detail}
                for s in self.steps
            ],
            "created_at": self.created_at.isoformat(),
        }


def _step(job: InstallJob, label: str) -> InstallStep:
    s = InstallStep(label=label, status="running")
    job.steps.append(s)
    _save_job(job)
    return s


def _ok(step: InstallStep, job: InstallJob, detail: Optional[str] = None) -> None:
    step.status = "done"
    step.detail = detail
    _save_job(job)


def _fail(step: InstallStep, job: InstallJob, detail: str) -> None:
    step.status = "failed"
    step.detail = detail
    _save_job(job)


def _validate_git_url(url: str) -> None:
    if not _VALID_GIT_URL.match(url):
        raise ValueError(f"Invalid git URL: {url!r}")
    # Reject obviously dangerous patterns
    for bad in (";", "&&", "|", "`", "$", "\n", "\r"):
        if bad in url:
            raise ValueError("Git URL contains disallowed characters")

    scp = _SCP_STYLE_URL.match(url)
    if scp:
        host, port = scp.group(1), 22
    else:
        parts = urlsplit(url)
        if parts.password or (parts.scheme in ("http", "https") and parts.username):
            raise ValueError("Do not put credentials in the git URL; use the access token field")
        if not parts.hostname:
            raise ValueError("Invalid git URL")
        default = {"https": 443, "http": 80, "ssh": 22}.get(parts.scheme, 22)
        host, port = parts.hostname, parts.port or default

    from core.utils.outbound_url import assert_public_host

    try:
        assert_public_host(host, port)
    except ValueError:
        raise ValueError(
            "Git host must be a public address "
            "(set OUTBOUND_WEBHOOKS_ALLOW_PRIVATE=true to allow your own network)"
        )


def _validate_git_ref(ref: str) -> None:
    if not _GIT_REF_RE.match(ref or "") or ".." in ref:
        raise ValueError("Invalid git ref")


def _authenticated_url(git_url: str, token: str) -> str:
    """Embed a token into an HTTPS git URL for authenticated cloning."""
    # Works for GitHub, GitHub Enterprise, Gitea, GitLab, etc.
    # https://github.com/org/repo  →  https://<token>@github.com/org/repo
    if git_url.startswith("https://"):
        return git_url.replace("https://", f"https://{token}@", 1)
    # For http:// (uncommon but valid)
    if git_url.startswith("http://"):
        return git_url.replace("http://", f"http://{token}@", 1)
    return git_url  # SSH / file:// — token has no effect


def run_install(job_id: str) -> None:
    """
    Blocking install routine — intended to be called from a background thread
    via FastAPI BackgroundTasks.
    Job state is written to disk after every step so it survives a uvicorn
    --reload triggered by new files appearing in api/plugins/.
    """
    job = _load_job(job_id)
    if not job:
        return

    # Retrieve token from in-memory store (not persisted to disk)
    token = _job_tokens.pop(job_id, None)

    job.status = "running"
    _save_job(job)

    try:
        # ── 1. Clone ─────────────────────────────────────────────────────────
        step = _step(job, "Cloning repository")
        with tempfile.TemporaryDirectory(prefix="yfworks_plugin_") as td:
            tmp_dir = Path(td) / "repo"
            clone_url = _authenticated_url(job.git_url, token) if token else job.git_url
            result = subprocess.run(
                ["git", "clone", "--depth", "1", "--branch", job.ref, "--", clone_url, str(tmp_dir)],
                capture_output=True,
                text=True,
                timeout=120,
            )
            if result.returncode != 0:
                _fail(step, job, _redact(result.stderr.strip(), token))
                raise RuntimeError("git clone failed")
            _ok(step, job, f"Cloned from {job.git_url}@{job.ref}")

            # ── 2. Validate manifest ─────────────────────────────────────────
            step = _step(job, "Validating plugin manifest")
            manifest_path = tmp_dir / "plugin.json"
            if not manifest_path.exists():
                _fail(step, job, "plugin.json not found in repository root")
                raise RuntimeError("Missing plugin.json")

            with manifest_path.open() as fh:
                manifest = json.load(fh)

            missing = [f for f in ("name", "version", "description") if not manifest.get(f)]
            if missing:
                _fail(step, job, f"plugin.json missing required fields: {missing}")
                raise RuntimeError("Invalid manifest")

            raw_name = str(manifest["name"])
            try:
                plugin_id = normalize_plugin_id(raw_name)
            except ValueError:
                _fail(step, job, "plugin.json 'name' may only use letters, digits, spaces, '-' and '_'")
                raise RuntimeError("Invalid plugin name")
            folder_name = plugin_id.replace("-", "_")
            if is_builtin_plugin(plugin_id):
                _fail(step, job, f"'{plugin_id}' is the name of a built-in plugin and cannot be installed")
                raise RuntimeError("Plugin name conflicts with a built-in plugin")
            job.plugin_id = plugin_id
            _ok(step, job, f"Plugin: {raw_name} v{manifest['version']}")

            dest_api = _plugin_dir(_API_PLUGINS_DIR, plugin_id)

            # ── 3. Install Python dependencies ───────────────────────────────
            req_file = tmp_dir / "requirements.txt"
            if req_file.exists():
                step = _step(job, "Installing Python dependencies")
                result = subprocess.run(
                    ["pip", "install", "-r", str(req_file)],
                    capture_output=True,
                    text=True,
                    timeout=300,
                )
                if result.returncode != 0:
                    _fail(step, job, result.stderr.strip()[:4000])
                    raise RuntimeError("pip install failed")
                _ok(step, job, "Dependencies installed")

            # ── 4-6. Replace the installed files (with rollback) ─────────────
            # Everything below changes what is installed.  If a later step
            # fails, exactly what this run changed is put back; a failure
            # before this point (clone, manifest, pip) leaves an existing
            # working install untouched.  Python packages installed in step 3
            # are not removed.
            backups = Path(td) / "backups"
            undo: list = []

            def _roll_back() -> None:
                for action in reversed(undo):
                    try:
                        action()
                    except Exception:
                        logger.exception("Plugin install rollback step failed")

            try:
                # ── 4. Copy backend plugin files ─────────────────────────────────
                step = _step(job, "Installing plugin files")
                # Standard layout (recommended): copy the whole repo root so that
                # both plugin/ and shared/ land in dest_api together.  The root
                # __init__.py adds dest_api to sys.path at startup so both packages
                # are importable.
                # Legacy layout: if the repo already mirrors the installed path
                # (api/plugins/<name>/), copy just that subtree.
                legacy_src = tmp_dir / "api" / "plugins" / folder_name
                source_api = legacy_src if legacy_src.exists() else tmp_dir

                if dest_api.exists():
                    backup_api = backups / "api"
                    shutil.copytree(str(dest_api), str(backup_api))
                    undo.append(lambda: (
                        shutil.rmtree(str(dest_api), ignore_errors=True),
                        shutil.copytree(str(backup_api), str(dest_api)),
                    ))
                    shutil.rmtree(str(dest_api))
                else:
                    undo.append(lambda: shutil.rmtree(str(dest_api), ignore_errors=True))
                shutil.copytree(
                    str(source_api),
                    str(dest_api),
                    ignore=shutil.ignore_patterns(
                        "ui",                       # frontend — installed separately
                        ".git", "__pycache__", "*.pyc", ".ruff_cache",
                        "standalone",               # standalone deployment artefacts
                        "docs",
                        ".env", ".env.*",
                        "docker-compose.yml", "tsconfig.json",
                    ),
                )

                # Ensure plugin.json lands in dest_api so the plugin loader can discover it.
                # For plugins whose layout puts plugin.json at the repo root rather than
                # inside the api/ sub-directory, copy it explicitly.
                dest_manifest = dest_api / "plugin.json"
                if not dest_manifest.exists():
                    for candidate in (
                        tmp_dir / "plugin.json",
                        tmp_dir / "plugin" / "plugin.json",
                    ):
                        if candidate.exists():
                            shutil.copy2(str(candidate), str(dest_manifest))
                            break

                # Write install metadata so reinstall can re-use the same URL/ref
                meta = {"git_url": job.git_url, "ref": job.ref, "installed_at": datetime.now(timezone.utc).isoformat()}
                (dest_api / ".install_meta.json").write_text(json.dumps(meta), encoding="utf-8")

                _ok(step, job, f"Backend installed to plugins/{folder_name}/")

                # ── 5. Copy frontend plugin files (if present) ───────────────────
                # Detect UI presence by checking either:
                #   • legacy layout: ui/ dir at repo root
                #   • standard layout: plugin/ui/ dir (e.g. yfw-surveys, yfw-plugin-template)
                has_ui = (tmp_dir / "ui").exists() or (tmp_dir / "plugin" / "ui").exists()
                if has_ui and _UI_PLUGINS_DIR.exists():
                    step = _step(job, "Installing frontend plugin files")
                    dest_ui = _plugin_dir(_UI_PLUGINS_DIR, plugin_id)
                    overwritten = dest_ui.exists()
                    if overwritten:
                        backup_ui = backups / "ui"
                        shutil.copytree(str(dest_ui), str(backup_ui))
                        undo.append(lambda: (
                            shutil.rmtree(str(dest_ui), ignore_errors=True),
                            shutil.copytree(str(backup_ui), str(dest_ui)),
                        ))
                        shutil.rmtree(str(dest_ui))
                    else:
                        undo.append(lambda: shutil.rmtree(str(dest_ui), ignore_errors=True))
                
                    # Copy entire repo to preserve relative paths like ui/ -> ../shared/
                    shutil.copytree(
                        str(tmp_dir),
                        str(dest_ui),
                        ignore=shutil.ignore_patterns(
                            ".git", "__pycache__", "*.pyc", ".ruff_cache",
                            "standalone", "docs", ".env", ".env.*",
                            "docker-compose.yml", "tsconfig.json", "requirements.txt",
                            "plugin.json", "__init__.py",
                            # Note: "plugin/" is intentionally NOT excluded here.
                            # plugin/ui/index.ts is the frontend entry point discovered
                            # by the host app via import.meta.glob("../plugins_dynamic/*/plugin/ui/index.ts").
                        )
                    )
                
                    san_warnings = _validate_and_sanitize_ui_plugin(dest_ui)
                    suffix = " (overwritten)" if overwritten else ""
                    msg = f"Frontend (mirrored) installed to ui/src/plugins/{folder_name}/{suffix}"
                    if san_warnings:
                        msg += "; auto-fixed: " + ", ".join(san_warnings)
                    _ok(step, job, msg)
                else:
                    step = _step(job, "Frontend files")
                    _ok(step, job, "No frontend files found (backend-only plugin)")

                # ── 6. Reset plugin loader cache ─────────────────────────────────
                step = _step(job, "Registering plugin")
                try:
                    from plugins.loader import plugin_loader
                    plugin_loader._discovery_done = False
                    plugin_loader._discovered = []
                    plugin_loader._table_registry = {}
                    _ok(step, job, "Plugin loader cache reset — restart required to activate")
                except Exception as exc:
                    _ok(step, job, f"Cache reset skipped: {exc}")

            except BaseException:
                _roll_back()
                raise

        job.status = "done"
        _save_job(job)
        logger.info("Plugin '%s' installed successfully from %s", plugin_id, job.git_url)

    except Exception as exc:
        job.status = "failed"
        job.error = _redact(str(exc), token)
        logger.error("Plugin install failed (job %s): %s", job_id, job.error)
        for s in job.steps:
            if s.status == "running":
                s.status = "failed"
        _save_job(job)


def start_install(git_url: str, ref: str = "main", github_token: Optional[str] = None) -> InstallJob:
    """Validate inputs, create an InstallJob, persist it to disk, and return it.

    If *github_token* is provided it is stored in-memory only and used during
    the clone step. It is never written to disk.
    """
    _validate_git_url(git_url)
    _validate_git_ref(ref)
    job = InstallJob(job_id=str(uuid.uuid4()), git_url=git_url, ref=ref)
    _save_job(job)
    if github_token:
        _job_tokens[job.job_id] = github_token
    return job


def get_job(job_id: str) -> Optional[InstallJob]:
    """Load job state from disk — survives process restarts."""
    return _load_job(job_id)


def get_install_meta(plugin_id: str) -> Optional[dict]:
    """Return the install metadata written during installation, or None if not found."""
    try:
        meta_file = _plugin_dir(_API_PLUGINS_DIR, plugin_id) / ".install_meta.json"
    except ValueError:
        return None
    if not meta_file.exists():
        return None
    try:
        return json.loads(meta_file.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("Could not read install meta for %s: %s", plugin_id, exc)
        return None


def uninstall_plugin(plugin_id: str) -> None:
    """
    Remove plugin files from disk and reset the loader cache.

    Raises ValueError for an id that is not a plain plugin name or that names a
    built-in plugin, and FileNotFoundError if no installed plugin has this id.
    """
    api_dir = _plugin_dir(_API_PLUGINS_DIR, plugin_id)
    if is_builtin_plugin(plugin_id):
        raise ValueError(f"'{plugin_id}' is a built-in plugin and cannot be uninstalled")
    if not api_dir.exists():
        raise FileNotFoundError(f"Plugin folder not found: {api_dir}")

    shutil.rmtree(api_dir)
    logger.info("Removed backend plugin folder: %s", api_dir)

    ui_dir = _plugin_dir(_UI_PLUGINS_DIR, plugin_id)
    if ui_dir.exists():
        shutil.rmtree(ui_dir)
        logger.info("Removed frontend plugin folder: %s", ui_dir)

    # Reset loader cache
    try:
        from plugins.loader import plugin_loader
        plugin_loader._discovery_done = False
        plugin_loader._discovered = []
        plugin_loader._table_registry = {}
    except Exception as exc:
        logger.warning("Could not reset plugin loader cache: %s", exc)
