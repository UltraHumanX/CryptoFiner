"""Opt-in handoff from Install from Disk to Blender's extension manager."""
from pathlib import Path
import json
import tomllib

import bpy

URL = "https://ultrahumanx.github.io/CryptoFiner/index.json"
PACKAGE = "crypto_color_bridge"
# Keep the current session usable after changing the startup module.
pending = None


def local_preferences(context):
    if pending or not __package__.startswith("bl_ext."):
        return None
    prefs = context.preferences
    addon = prefs.addons.get(__package__)
    if addon and any(r.module == __package__.split(".")[1] and not r.use_remote_url
                     for r in prefs.extensions.repos):
        return addon.preferences
    return None


def connect(context):
    global pending
    local = local_preferences(context)
    if local is None:
        raise RuntimeError("Start setup from the local CryptoFiner installation.")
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
    if not any(item["id"] == PACKAGE and tuple(map(int, item["version"].split("."))) >= (0, 6, 3)
               for item in entries):
        raise RuntimeError("Catalog is not current. Retry in a few minutes.")
    bpy.ops.extensions.package_install(**args, pkg_id=PACKAGE, enable_on_install=False)
    if not all((target / f).is_file() for f in ("__init__.py", "cf310.dll", "blender_manifest.toml")):
        raise RuntimeError("Download failed. Local copy retained. Check your connection and retry.")
    meta = tomllib.loads((target / "blender_manifest.toml").read_text(encoding="utf-8"))
    if meta["id"] != PACKAGE or tuple(map(int, meta["version"].split("."))) < (0, 6, 3):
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
