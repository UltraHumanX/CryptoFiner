"""Opt-in handoff from Install from Disk to Blender's extension manager."""
from pathlib import Path
import json
import tomllib
import sys
import time

import bpy
from .native import LIBRARY

URL = "https://ultrahumanx.github.io/CryptoFiner/index.json"
PACKAGE = "crypto_color_bridge"
# Keep the current session usable after changing the startup module.
pending = None


def managed_copy(context):
    return next((r for r in context.preferences.extensions.repos
                 if r.use_remote_url and r.remote_url == URL and
                 "bl_ext." + r.module + "." + PACKAGE in context.preferences.addons), None)


def duplicate():
    if not __package__.startswith("bl_ext."):
        return False
    for name, module in tuple(sys.modules.items()):
        if (name != __package__ and name.startswith("bl_ext.") and name.endswith("." + PACKAGE)
                and getattr(module, "__addon_enabled__", False)):
            return True
    # Prefer the managed installation on startup even if the local one loads first.
    return bool(local_preferences_repo() and managed_copy(bpy.context))


def local_preferences_repo():
    return next((r for r in bpy.context.preferences.extensions.repos
                 if not r.use_remote_url and __package__ == "bl_ext." + r.module + "." + PACKAGE), None)


def local_preferences(context):
    if pending or not __package__.startswith("bl_ext."):
        return None
    prefs = context.preferences
    addon = prefs.addons.get(__package__)
    if addon and local_preferences_repo():
        return addon.preferences
    return None


def connect(context):
    global pending
    local = local_preferences(context)
    if local is None:
        raise RuntimeError("Start setup from the local CryptoFiner installation.")
    if LIBRARY == "cf310.dylib":
        platform, minimum = "macos-arm64", (0, 8, 1)
        libraries = (LIBRARY, "cf_scroll.dylib")
    elif LIBRARY == "cf310.dll":
        platform, minimum = "windows-x64", (0, 6, 3)
        libraries = (LIBRARY,)
    else:
        raise RuntimeError("No compatible CryptoFiner package for this Blender process.")
    info = getattr(sys.modules.get(__package__), "bl_info", {})
    current = info.get("version")
    if current is None:
        manifest = Path(__file__).with_name("blender_manifest.toml")
        current = tuple(map(int, tomllib.loads(manifest.read_text(encoding="utf-8"))["version"].split(".")))
    minimum = max(minimum, tuple(current))
    if not bpy.app.online_access:
        raise RuntimeError("Enable Allow Online Access in Blender Preferences first.")
    prefs = context.preferences
    paths = (local.photoshop_path, local.presets_path)
    repos = prefs.extensions.repos
    repo = next((r for r in repos if r.remote_url == URL and r.use_remote_url), None)
    if repo is None:
        if any(r.module == "cryptofiner" for r in repos):
            raise RuntimeError("Repository name in use. Check Get Extensions first.")
        repo = repos.new(name="CryptoFiner", module="cryptofiner", remote_url=URL)
    if not repo.enabled:
        raise RuntimeError("Enable the CryptoFiner repository in Get Extensions first.")
    name = "bl_ext." + repo.module + "." + PACKAGE
    if prefs.addons.get(name):
        raise RuntimeError("The managed installation is already enabled.")
    target = Path(repo.directory) / PACKAGE
    if target.exists() and any(target.iterdir()):
        raise RuntimeError("Managed copy already present. Check Get Extensions before switching.")
    # Blender verifies the catalog hash during installation. A network error
    # may still return FINISHED, so check the installed payload before switching.
    args = dict(repo_directory=repo.directory)
    bpy.ops.extensions.repo_sync(**args)
    index = Path(repo.directory) / ".blender_ext" / "index.json"
    if not index.is_file():
        raise RuntimeError("Cannot reach the catalog. Check your connection and retry.")
    entries = json.loads(index.read_text(encoding="utf-8"))["data"]
    versions = {item["version"] for item in entries if item["id"] == PACKAGE
                and item["type"] == "add-on" and item.get("platforms") == [platform]
                and len(item["version"].split(".")) == 3
                and tuple(map(int, item["version"].split("."))) >= minimum}
    if not versions:
        raise RuntimeError(f"No compatible {platform} update. Keep the local installation.")
    bpy.ops.extensions.package_install(**args, pkg_id=PACKAGE, enable_on_install=False)
    if not all((target / f).is_file() for f in ("__init__.py", *libraries, "blender_manifest.toml")):
        raise RuntimeError("Download failed. Local copy retained. Check your connection and retry.")
    meta = tomllib.loads((target / "blender_manifest.toml").read_text(encoding="utf-8"))
    if (meta["id"] != PACKAGE or meta["type"] != "add-on" or meta["version"] not in versions
            or meta.get("platforms", ["windows-x64"]) != [platform]):
        raise RuntimeError("Catalog is not current. Remove the inactive managed copy and retry later.")
    entry = prefs.addons[__package__]
    sync = repo.use_sync_on_startup
    try:
        repo.use_sync_on_startup = True
        entry.module = name
        if "FINISHED" not in bpy.ops.wm.save_userpref():
            raise RuntimeError("Could not save Blender preferences.")
    except Exception:
        entry.module = __package__
        repo.use_sync_on_startup = sync
        raise
    pending = paths


class CCB_OT_connect_updates(bpy.types.Operator):
    bl_idname = "crypto_color.connect_updates"
    bl_label = "Enable Update Checks"
    bl_description = "Install from CryptoFiner on GitHub Pages and check for updates at startup"

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=410, confirm_text="Connect")

    def draw(self, context):
        for line in ("Install CryptoFiner from ultrahumanx.github.io?",
                     "Blender will save preferences and check at startup.",
                     "You choose when to install updates in Get Extensions.",
                     "Restart Blender after setup. Your local copy stays disabled."):
            self.layout.label(text=line)

    def execute(self, context):
        try:
            connect(context)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, "Update checks enabled. Restart Blender to finish.")
        return {"FINISHED"}

# Blender owns catalog synchronization. Read only its compatible package cache,
# outside the draw loop and only for the repository that loaded this extension.
available = ""


def _repository():
    if not __package__.startswith("bl_ext."):
        return None
    module = __package__.split(".")[1]
    return next((r for r in bpy.context.preferences.extensions.repos
                 if r.module == module and r.enabled and r.use_remote_url and r.remote_url == URL), None)


def _candidate(repo):
    from bl_pkg import repo_cache_store_ensure
    cache = repo_cache_store_ensure()
    args = dict(directory_subset={repo.directory}, error_fn=lambda exc: None)
    local = next(cache.pkg_manifest_from_local_ensure(**args), None)
    remote = next(cache.pkg_manifest_from_remote_ensure(**args), None)
    if not local or not remote or PACKAGE not in local or PACKAGE not in remote:
        return ""
    entry = remote[PACKAGE]
    if entry.block or entry.type != "add-on":
        return ""
    current = tuple(map(int, local[PACKAGE].version.split(".")))
    target = tuple(map(int, entry.version.split(".")))
    return entry.version if len(current) == len(target) == 3 and target > current else ""


def _poll():
    global available
    from . import panel, ops
    if ops.rendering() or ops.reading or any(v.press for v in panel._views.values()):
        return 2.0
    repo = _repository()
    try:
        version = _candidate(repo) if repo else ""
    except (ImportError, AttributeError, OSError, RuntimeError, ValueError, KeyError):
        version = ""
    if version != available:
        available = version
        panel._redraw()
    return 8.0


# Blender can reuse a day-old catalog on startup. Ask its asynchronous
# notifier to refresh just this repository, respecting the user's settings.
_attempts = 0
_since = 0


def _sync_enabled(repo):
    return bool(repo and repo.use_sync_on_startup and bpy.app.online_access)


def _sync_targets():
    from bl_pkg.bl_extension_ops import RepoItem
    repo = _repository()
    if _sync_enabled(repo):
        yield RepoItem(name=repo.name, directory=repo.directory, source="",
                       remote_url=repo.remote_url, module=repo.module,
                       use_cache=repo.use_cache, access_token=""), True


def _refresh():
    global _attempts, _since
    from . import ops, panel
    repo = _repository()
    if not _sync_enabled(repo):
        return 60.0
    if ops.rendering() or ops.reading or any(v.press for v in panel._views.values()):
        return 3.0
    try:
        from bl_pkg import bl_extension_notify as notify
        if notify.update_in_progress():
            return 2.0
        try:
            modified = (Path(repo.directory) / ".blender_ext" / "index.json").stat().st_mtime_ns
        except OSError:
            modified = 0
        if modified >= _since or _attempts >= 3:
            _attempts = 0
            _since = time.time_ns()
            return 3600.0
        notify.update_non_blocking(repos_fn=_sync_targets, immediate=True)
        _attempts += 1
        return (12.0, 30.0, 60.0)[_attempts-1]
    except (ImportError, AttributeError, RuntimeError, TypeError):
        # Keep the ordinary Blender refresh and cached notices on other versions.
        return None


def start_checks():
    global _attempts, _since
    if not bpy.app.background and _repository() and not bpy.app.timers.is_registered(_poll):
        _attempts = 0
        _since = time.time_ns()
        bpy.app.timers.register(_refresh, first_interval=2.0, persistent=True)
        bpy.app.timers.register(_poll, first_interval=1.0, persistent=True)


def stop_checks():
    global available
    if bpy.app.timers.is_registered(_refresh):
        bpy.app.timers.unregister(_refresh)
    if bpy.app.timers.is_registered(_poll):
        bpy.app.timers.unregister(_poll)
    available = ""


def offer(context):
    addon = context.preferences.addons.get(__package__) if available else None
    return available if addon and addon.preferences.dismissed_version != available else ""


def install(version):
    from . import ops
    repo = _repository()
    if not bpy.app.online_access:
        raise RuntimeError("Enable Allow Online Access in Preferences.")
    if ops.rendering() or ops.reading:
        raise RuntimeError("Wait for rendering and mask extraction to finish.")
    if not repo or _candidate(repo) != version:
        raise RuntimeError("Catalog changed. Refresh Get Extensions.")
    # Install only CryptoFiner. Blender handles verification and re-enabling.
    return bpy.ops.extensions.package_install("INVOKE_DEFAULT", repo_directory=repo.directory,
                                              pkg_id=PACKAGE, enable_on_install=True)
