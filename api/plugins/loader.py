"""
Plugin Auto-Discovery Loader for YourFinanceWORKS
===================================================

Scans the ``api/plugins/`` directory at startup, validates every
``plugin.json`` manifest it finds, imports each plugin's models so
SQLAlchemy registers their tables, and then registers each plugin's
FastAPI router with the application.

Usage (in main.py)
------------------
::

    from plugins.loader import plugin_loader

    # 1. Import models BEFORE init_db() so tables are created
    plugin_loader.import_models()
    init_db()

    # 2. Register routers AFTER the FastAPI app and middleware exist
    plugin_loader.register_all(app)

Public helpers
--------------
- ``plugin_loader.get_valid_plugin_ids()``  → set of discovered plugin IDs
- ``plugin_loader.get_registry()``          → list of manifest dicts for the API
"""

import importlib
import json
import logging
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

# Absolute path to the directory that contains plugin sub-folders
_PLUGINS_DIR = Path(__file__).parent
_DYNAMIC_PLUGINS_DIR = Path("/app/plugins_dynamic")


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class DiscoveredPlugin:
    """Holds the parsed plugin.json manifest plus the resolved Python package path."""

    plugin_id: str          # e.g. "investments"
    package: str            # e.g. "plugins.investments"
    manifest: dict          # full plugin.json content
    plugin_dir: Path        # absolute path to the plugin folder
    is_sidecar: bool = False  # True when plugin runs as a separate Docker service


# ---------------------------------------------------------------------------
# Loader
# ---------------------------------------------------------------------------

class PluginLoader:
    """
    Discovers, imports, and registers plugins found under ``api/plugins/``.

    The instance is intentionally a module-level singleton so that both
    ``main.py`` (which calls ``register_all``) and the plugin management
    router (which needs ``get_valid_plugin_ids`` / ``get_registry``) share
    the same discovery results without running the filesystem scan twice.
    """

    def __init__(self) -> None:
        self._discovered: list[DiscoveredPlugin] = []
        self._discovery_done = False
        self._table_registry: dict[str, str] = {}
        self._permissions_registry: dict[str, set[str]] = {}
        self._load_errors: dict[str, str] = {}  # plugin_id → human-readable error
        self._plugin_route_map: dict[str, str] = {}  # route_prefix → plugin_id
        self._plugin_dir_cache: dict[str, Path] = {}  # plugin_id → plugin_dir
        # Serializes mutations to ``_discovered`` / ``_plugin_dir_cache`` /
        # ``_permissions_registry`` against ``_retry_sidecar_plugins`` running
        # in a daemon thread. Reads on the main thread also acquire the lock
        # to take a stable snapshot — without this guard, a ``.append`` from
        # the retry thread mid-iteration of ``self._discovered`` raises
        # ``RuntimeError: list changed size during iteration``. Re-entrant
        # so helpers that re-acquire the lock (e.g. discover() → get_registry)
        # don't deadlock.
        import threading as _threading
        self._mutation_lock = _threading.RLock()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def discover(self) -> list[DiscoveredPlugin]:
        """
        Walk all plugin directories and return validated plugin objects.

        Safe to call multiple times — runs the filesystem scan only once.
        """
        if self._discovery_done:
            return self._discovered

        self._discovered = []

        # Scan both root plugin directories
        scan_configs = [
            {"dir": _PLUGINS_DIR, "prefix": "plugins"},
            {"dir": _DYNAMIC_PLUGINS_DIR, "prefix": None}  # Direct import
        ]

        for config in scan_configs:
            scan_dir = config["dir"]
            logger.info("Scanning directory: %s (exists=%s)", scan_dir, scan_dir.exists())
            if not scan_dir.exists():
                continue

            # Add dynamic directory to sys.path if not present
            if config["prefix"] is None and str(scan_dir) not in sys.path:
                sys.path.append(str(scan_dir))

            for manifest_path in sorted(scan_dir.glob("*/plugin.json")):
                plugin_dir = manifest_path.parent
                plugin_id = plugin_dir.name.replace("_", "-")

                # Folders starting with "_" are private/scratch space.  Check the
                # folder name: the id above has already turned "_" into "-".
                if plugin_dir.name.startswith("_"):
                    continue

                try:
                    manifest = self._load_manifest(manifest_path)
                except Exception as exc:
                    logger.error("Plugin '%s': failed to load plugin.json — %s", plugin_id, exc)
                    continue

                if not self._validate_manifest(plugin_id, manifest):
                    continue

                # Resolve Python package path
                pkg_name = plugin_dir.name.replace("-", "_")
                package = f"{config['prefix']}.{pkg_name}" if config["prefix"] else pkg_name

                self._discovered.append(
                    DiscoveredPlugin(
                        plugin_id=plugin_id,
                        package=package,
                        manifest=manifest,
                        plugin_dir=plugin_dir,
                    )
                )
                logger.info(
                    "Plugin discovered: %s v%s (Package: %s, Path: %s)",
                    plugin_id,
                    manifest.get("version", "?"),
                    package,
                    plugin_dir
                )

        # Discover sidecar plugins declared via SIDECAR_PLUGINS env var
        self._discovered.extend(self._discover_sidecar_plugins())

        self._discovery_done = True
        self._plugin_dir_cache = {p.plugin_id: p.plugin_dir for p in self._discovered}
        self._permissions_registry = {}
        for p in self._discovered:
            permitted = set(p.manifest.get("permitted_core_tables", []))
            self._permissions_registry[p.plugin_id] = permitted

            # Also allow access by the 'name' field in manifest for backward compatibility
            # and to handle folder prefixes like 'yfw-' correctly.
            manifest_name = p.manifest.get("name")
            if manifest_name and manifest_name != p.plugin_id:
                # Normalize manifest name just in case
                manifest_name_normalized = manifest_name.lower().replace("_", "-")
                self._permissions_registry[manifest_name_normalized] = permitted
        logger.info(
            "Plugin discovery complete — found %d plugin(s): %s",
            len(self._discovered),
            [p.plugin_id for p in self._discovered],
        )
        return self._discovered

    def import_models(self) -> None:
        """
        Import models from each discovered plugin so SQLAlchemy registers
        them with ``TenantBase.metadata`` **before** ``init_db()`` is called.

        Plugins that have no ``models.py`` are silently skipped.
        """
        for plugin in self.discover():
            if plugin.is_sidecar:
                continue  # Sidecar plugins manage their own DB; nothing to import in-process
            models_module = f"{plugin.package}.models"
            try:
                importlib.import_module(models_module)
                logger.info("Plugin '%s': models imported.", plugin.plugin_id)
            except ModuleNotFoundError:
                logger.debug(
                    "Plugin '%s': no models.py found, skipping model import.",
                    plugin.plugin_id,
                )
            except Exception as exc:
                logger.warning(
                    "Plugin '%s': error importing models — %s", plugin.plugin_id, exc
                )
                self._load_errors[plugin.plugin_id] = f"Model import failed: {exc}"

    def register_all(self, app: Any, mcp_registry: Any = None) -> None:
        """
        Dynamically import each plugin's ``__init__.py`` and call its
        registration function with the FastAPI *app*.

        Discovery convention (tried in order):
        1. ``register_plugin(app)``                — preferred standardised name
        2. ``register_<folder_name>_plugin(app)``  — legacy name used by the
           existing ``investments`` and ``time_tracking`` plugins
        """
        for plugin in self.discover():
            if plugin.is_sidecar:
                logger.info(
                    "Sidecar plugin '%s': routed via nginx, no in-process registration needed.",
                    plugin.plugin_id,
                )
                continue
            logger.info("Attempting to register plugin: %s (package: %s)", plugin.plugin_id, plugin.package)
            try:
                mod = importlib.import_module(plugin.package)
                logger.info("Plugin '%s': package imported successfully.", plugin.plugin_id)
            except Exception as exc:
                logger.error(
                    "Plugin '%s': CRITICAL - cannot import package '%s'. Search path: %s. Error: %s",
                    plugin.plugin_id,
                    plugin.package,
                    sys.path,
                    exc,
                )
                self._load_errors[plugin.plugin_id] = f"Import failed: {exc}"
                continue

            register_fn = self._resolve_register_fn(mod, plugin)
            if register_fn is None:
                logger.warning(
                    "Plugin '%s': no register function found, skipping.",
                    plugin.plugin_id,
                )
                self._load_errors[plugin.plugin_id] = "No register function found in plugin package"
                continue

            try:
                # Call ``register_fn`` with only the keyword arguments it
                # actually declares. Earlier code passed all three (``app``,
                # ``mcp_registry``, ``feature_gate``) unconditionally, so
                # plugins defining ``register_plugin(app)`` failed with
                # ``TypeError: unexpected keyword argument 'mcp_registry'``
                # at startup. ``inspect.signature`` lets us be permissive
                # without paying the cost of every plugin author having to
                # declare a wide signature.
                import inspect as _inspect
                candidate_kwargs = {
                    "app": app,
                    "mcp_registry": mcp_registry or None,
                    "feature_gate": None,
                }
                try:
                    sig = _inspect.signature(register_fn)
                    accepts_kwargs = any(
                        p.kind == _inspect.Parameter.VAR_KEYWORD
                        for p in sig.parameters.values()
                    )
                    if accepts_kwargs:
                        filtered_kwargs = candidate_kwargs
                    else:
                        filtered_kwargs = {
                            k: v for k, v in candidate_kwargs.items() if k in sig.parameters
                        }
                except (TypeError, ValueError):
                    # Some C-implemented callables don't expose a signature.
                    # Fall through to passing the full set; if the call fails
                    # it's caught by the outer try/except below.
                    filtered_kwargs = candidate_kwargs

                routes_before = {id(r) for r in app.routes}
                plugin_info = register_fn(**filtered_kwargs)
                self._gate_new_routes(app, plugin.plugin_id, routes_before)
                if plugin_info and "routes" in plugin_info:
                    for route in plugin_info["routes"]:
                        self._plugin_route_map[route] = plugin.plugin_id

                logger.info(
                    "Plugin '%s' registered — routes: %s",
                    plugin.plugin_id,
                    (plugin_info or {}).get("routes", []),
                )
            except Exception as exc:
                logger.error(
                    "Plugin '%s': registration failed — %s", plugin.plugin_id, exc
                )
                self._load_errors[plugin.plugin_id] = f"Registration failed: {exc}"

            # Auto-mount plugin Tools API router if present (api/plugins/<name>/tools/router.py)
            #
            # A bare ``app.include_router(tools_mod.router)`` exposes every route
            # the plugin author declared regardless of whether they remembered
            # to add an authentication dependency. We inject ``get_current_user``
            # as a router-level dependency so the auto-mount convention is
            # safe-by-default: if the plugin author already required auth on
            # their routes, the dependency just runs the same check twice (no
            # behavior change); if they forgot, the router-level dependency
            # catches it. Plugins that genuinely need unauthenticated routes
            # should register them through ``register_plugin`` directly rather
            # than the auto-mount path.
            try:
                tools_mod = importlib.import_module(f"{plugin.package}.tools.router")
                if hasattr(tools_mod, "router"):
                    from fastapi import Depends
                    from core.routers.auth import get_current_user

                    tools_routes_before = {id(r) for r in app.routes}
                    app.include_router(
                        tools_mod.router,
                        dependencies=[Depends(get_current_user)],
                    )
                    self._gate_new_routes(app, plugin.plugin_id, tools_routes_before)
                    logger.info(
                        "Plugin '%s': tools router registered (auth required by default).",
                        plugin.plugin_id,
                    )
            except ModuleNotFoundError:
                pass  # No tools/router.py — optional, not an error
            except Exception as exc:
                logger.warning(
                    "Plugin '%s': tools router failed to register — %s", plugin.plugin_id, exc
                )

    @staticmethod
    def _gate_new_routes(app: Any, plugin_id: str, routes_before: set[int]) -> None:
        """
        Make every route a plugin just added refuse organizations that do not
        have that plugin enabled.

        Done here, once, for all plugins (built in, installed from git, and the
        auto-mounted tools routers) so a plugin author cannot forget it.  Routes
        are found by comparing the app's route list before and after the
        plugin registered itself.
        """
        from fastapi import Depends
        from fastapi.dependencies.utils import get_parameterless_sub_dependant
        from fastapi.routing import APIRoute

        from core.utils.plugin_access_guard import require_plugin_enabled

        dep = Depends(require_plugin_enabled(plugin_id))
        for route in app.routes:
            if id(route) in routes_before or not isinstance(route, APIRoute):
                continue
            route.dependencies.insert(0, dep)
            route.dependant.dependencies.insert(
                0, get_parameterless_sub_dependant(depends=dep, path=route.path_format)
            )

    def get_valid_plugin_ids(self) -> set[str]:
        """Return the set of IDs of all discovered plugins (for API validation)."""
        return {p.plugin_id for p in self.discover()}

    def get_plugin_dir(self, plugin_id: str) -> Optional[Path]:
        """Return the physical directory of a discovered plugin."""
        self.discover()  # ensure cache is populated
        with self._mutation_lock:
            return self._plugin_dir_cache.get(plugin_id)

    def get_permitted_core_tables(self, plugin_id: str) -> set[str]:
        """Return the set of core tables a plugin is explicitly permitted to access."""
        self.discover()  # ensure registry is populated
        with self._mutation_lock:
            return self._permissions_registry.get(plugin_id, set())

    def is_dynamic_plugin(self, plugin_id: str) -> bool:
        """Return True if the plugin was loaded from the dynamic plugins directory."""
        p_dir = self.get_plugin_dir(plugin_id)
        return p_dir is not None and p_dir.is_relative_to(_DYNAMIC_PLUGINS_DIR)

    def get_plugin_route_map(self) -> dict[str, str]:
        """Return the mapping of URL prefixes to plugin IDs."""
        return self._plugin_route_map

    def is_sidecar_plugin(self, plugin_id: str) -> bool:
        """Return True if the plugin runs as a sidecar Docker service."""
        self.discover()
        with self._mutation_lock:
            snapshot = list(self._discovered)
        return any(p.plugin_id == plugin_id and p.is_sidecar for p in snapshot)

    def get_registry(self) -> list[dict]:
        """Return a list of manifest dicts suitable for admin consumers.

        Plugins that failed to load are included with a ``load_error`` field so the
        frontend can show an error state on the plugin card instead of hiding them.
        Dynamic (externally installed) plugins also expose ``is_external`` and
        ``git_source`` fields so the frontend can show a reinstall button.
        Sidecar plugins expose ``is_sidecar`` so the frontend knows they are external services.

        This payload includes sensitive metadata (private git URLs, raw
        ``load_error`` strings, ``permitted_core_tables`` capability lists).
        It must only be served to authenticated admins — see
        :meth:`get_public_registry` for the public-facing variant.
        """
        self.discover()
        # Snapshot under the lock so the retry thread can't grow ``_discovered``
        # mid-iteration and trip ``RuntimeError: list changed size...``.
        with self._mutation_lock:
            snapshot = list(self._discovered)
            load_errors_snapshot = dict(self._load_errors)
        result = []
        for p in snapshot:
            entry = dict(p.manifest)
            if p.plugin_id in load_errors_snapshot:
                entry["load_error"] = load_errors_snapshot[p.plugin_id]
            if p.is_sidecar:
                entry["is_sidecar"] = True
            elif self.is_dynamic_plugin(p.plugin_id):
                entry["is_external"] = True
                meta_file = p.plugin_dir / ".install_meta.json"
                if meta_file.exists():
                    try:
                        meta = json.loads(meta_file.read_text(encoding="utf-8"))
                        entry["git_source"] = {"git_url": meta.get("git_url"), "ref": meta.get("ref")}
                    except Exception:
                        pass
            result.append(entry)
        return result

    # Fields that must be stripped from the public registry response.
    # ``git_source`` reveals private install URLs; ``load_error`` strings may
    # contain stack frames or filesystem paths; ``permitted_core_tables`` is a
    # capability map an attacker can use to plan tenant-isolation bypass.
    _SENSITIVE_REGISTRY_FIELDS = (
        "git_source",
        "load_error",
        "permitted_core_tables",
    )

    def get_public_registry(self) -> list[dict]:
        """Return the registry stripped of sensitive metadata.

        The /plugins/registry endpoint is exempt from auth (the UI needs to
        bootstrap the plugin sidebar before login completes), so the response
        must not carry anything that helps an unauthenticated caller map the
        installed-plugin surface for further attack. Replaces the full
        ``load_error`` string with a boolean ``has_load_error`` so the UI can
        still render a generic failure state without leaking error detail.
        """
        self.discover()
        with self._mutation_lock:
            snapshot = list(self._discovered)
            load_errors_snapshot = dict(self._load_errors)
        result = []
        for p in snapshot:
            entry = {
                k: v
                for k, v in p.manifest.items()
                if k not in self._SENSITIVE_REGISTRY_FIELDS
            }
            entry["has_load_error"] = p.plugin_id in load_errors_snapshot
            if p.is_sidecar:
                entry["is_sidecar"] = True
            elif self.is_dynamic_plugin(p.plugin_id):
                entry["is_external"] = True
            result.append(entry)
        return result

    def get_table_ownership_registry(self) -> dict[str, str]:
        """
        Returns a mapping of table names to their owners ('core' or plugin_id).
        Used by the database isolation interceptor.
        """
        if self._table_registry:
            return self._table_registry

        # Ensure models are imported first
        self.import_models()

        # Import TenantBase to inspect registered tables
        from core.models.models_per_tenant import Base as TenantBase

        registry = {}
        for table_name, table in TenantBase.metadata.tables.items():
            # Determine ownership based on the model's module path
            model_class = table.info.get("model")
            module_name = model_class.__module__ if model_class and hasattr(model_class, "__module__") else ""

            owner = "core"
            for plugin in self.discover():
                # 1. Check explicit table list in manifest
                explicit_tables = plugin.manifest.get("database_tables", [])
                if table_name in explicit_tables:
                    owner = plugin.plugin_id
                    break

                # Normalize IDs for comparison
                pid = plugin.plugin_id.lower()
                pid_underscore = pid.replace("-", "_")
                pid_hyphen = pid.replace("_", "-")

                # 2. Check if the table name starts with the plugin ID (various formats)
                if table_name.startswith(f"{pid_underscore}_") or \
                   table_name.startswith(f"{pid_hyphen}_") or \
                   table_name == pid_underscore or \
                   table_name == pid_hyphen:
                    owner = plugin.plugin_id
                    break

                # 3. Check if the module name contains the plugin package
                if module_name and (module_name.startswith(plugin.package) or \
                                    f".plugins.{pid_underscore}." in module_name or \
                                    f".plugins.{pid_hyphen}." in module_name):
                    owner = plugin.plugin_id
                    break

            registry[table_name] = owner
            if owner != "core":
                logger.info("Table '%s' correctly mapped to plugin '%s'", table_name, owner)
            else:
                logger.debug("Table '%s' owned by 'core' (module: %s)", table_name, module_name)

        self._table_registry = registry
        return registry

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _discover_sidecar_plugins(self) -> list[DiscoveredPlugin]:
        """
        Identify sidecar plugins.

        This scan covers:
        1. Explicitly declared names in SIDECAR_PLUGINS env var.
        2. Automatic discovery of sibling directories starting with 'yfw-'
           that contain a plugin.json file.

        Each plugin must expose ``GET /plugin.json`` on port 8000 at the Docker service
        hostname ``plugin_<name>`` within the shared ``invoice_app_network``.

        Plugins that are not reachable at startup are retried in a background thread
        (up to ``_SIDECAR_RETRY_ATTEMPTS`` times with ``_SIDECAR_RETRY_DELAY`` seconds
        between attempts) so that slow-starting containers are eventually registered
        without requiring an API restart.
        """
        declared = [n.strip() for n in os.getenv("SIDECAR_PLUGINS", "").split(",") if n.strip()]

        # Filesystem discovery for siblings (e.g. yfw-statement-tools)
        # We look in the parent directory of 'api' (the project root)
        project_root = _PLUGINS_DIR.parent.parent
        fs_discovered = []
        try:
            # We look for folders outside the 'api' directory that have a plugin.json
            for item in project_root.glob("yfw-*/plugin.json"):
                # Normalize ID: yfw-statement-tools -> statement-tools
                p_dir_name = item.parent.name
                plugin_id = p_dir_name.replace("yfw-", "").replace("_", "-")
                if plugin_id not in declared:
                    fs_discovered.append(plugin_id)
                    logger.debug("Auto-discovered sibling sidecar plugin: %s", plugin_id)
        except Exception as e:
            logger.warning("Failed to scan for sibling sidecar plugins: %s", e)

        all_names = sorted(list(set(declared + fs_discovered)))
        if not all_names:
            return []

        try:
            import httpx
        except ImportError:
            logger.warning("httpx not available — sidecar plugin discovery skipped")
            return []

        found: list[DiscoveredPlugin] = []
        pending: list[str] = []

        for name in all_names:
            plugin = self._probe_sidecar(name, httpx)
            if plugin:
                found.append(plugin)
            else:
                pending.append(name)

        if pending:
            import threading
            threading.Thread(
                target=self._retry_sidecar_plugins,
                args=(pending, httpx),
                daemon=True,
                name="sidecar-plugin-retry",
            ).start()

        return found

    _SIDECAR_RETRY_ATTEMPTS = 10
    _SIDECAR_RETRY_DELAY = 5  # seconds between attempts

    def _probe_sidecar(self, name: str, httpx: Any) -> Optional[DiscoveredPlugin]:
        service_name = f"plugin_{name.replace('-', '_')}"
        url = f"http://{service_name}:8000/plugin.json"
        try:
            resp = httpx.get(url, timeout=2.0)
            resp.raise_for_status()
            manifest = resp.json()
        except Exception as exc:
            logger.debug("Sidecar plugin '%s' not reachable at %s: %s", name, url, exc)
            return None

        if not self._validate_manifest(name, manifest):
            return None

        plugin = DiscoveredPlugin(
            plugin_id=name,
            package="",
            manifest=manifest,
            plugin_dir=Path(f"/sidecar/{name}"),
            is_sidecar=True,
        )
        logger.info("Sidecar plugin discovered: %s at %s", name, url)
        return plugin

    def _retry_sidecar_plugins(self, names: list[str], httpx: Any) -> None:
        import time
        remaining = list(names)
        for attempt in range(1, self._SIDECAR_RETRY_ATTEMPTS + 1):
            time.sleep(self._SIDECAR_RETRY_DELAY)
            still_pending = []
            for name in remaining:
                plugin = self._probe_sidecar(name, httpx)
                if plugin:
                    # Mutate the three shared collections under the lock so the
                    # main thread can iterate ``_discovered`` (and friends) on
                    # ``get_registry`` / ``get_public_registry`` without ever
                    # observing a partial state or a mid-iteration resize.
                    with self._mutation_lock:
                        self._discovered.append(plugin)
                        self._plugin_dir_cache[plugin.plugin_id] = plugin.plugin_dir
                        permitted = set(plugin.manifest.get("permitted_core_tables", []))
                        self._permissions_registry[plugin.plugin_id] = permitted
                    logger.info(
                        "Sidecar plugin '%s' registered after %d retry attempt(s).",
                        name, attempt,
                    )
                else:
                    still_pending.append(name)
            remaining = still_pending
            if not remaining:
                break

        for name in remaining:
            logger.warning(
                "Sidecar plugin '%s' never became reachable after %d attempts — giving up.",
                name, self._SIDECAR_RETRY_ATTEMPTS,
            )

    @staticmethod
    def _load_manifest(path: Path) -> dict:
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            raise ValueError("plugin.json must be a JSON object")
        return data

    @staticmethod
    def _validate_manifest(plugin_id: str, manifest: dict) -> bool:
        """Log and return False if required fields are missing."""
        required = ("name", "version", "description")
        missing = [f for f in required if not manifest.get(f)]
        if missing:
            logger.error(
                "Plugin '%s': plugin.json is missing required fields: %s",
                plugin_id,
                missing,
            )
            return False
        return True

    @staticmethod
    def _resolve_register_fn(mod: Any, plugin: DiscoveredPlugin):
        """
        Try to find a callable registration function on *mod*.

        Checks:
        - ``register_plugin``
        - ``register_<underscore_id>_plugin``  (e.g. ``register_investments_plugin``)
        """
        # Preferred standardised name
        if callable(getattr(mod, "register_plugin", None)):
            return mod.register_plugin

        # Legacy convention: register_<folder_name>_plugin
        legacy_name = f"register_{plugin.plugin_id.replace('-', '_')}_plugin"
        if callable(getattr(mod, legacy_name, None)):
            return getattr(mod, legacy_name)

        return None


# ---------------------------------------------------------------------------
# Module-level singleton
# ---------------------------------------------------------------------------

plugin_loader = PluginLoader()
