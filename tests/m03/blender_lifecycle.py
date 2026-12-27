"""Blender --background --factory-startup --python-exit-code 1 --python <file> -- <root>."""
import importlib
from pathlib import Path
import sys

import bpy

root = Path(sys.argv[-1]).resolve()
sys.path.insert(0, str(root.parent))
addon = importlib.import_module(root.name)
timers = bpy.app.timers
migrate = addon.ops._migrate_saved_fills

for immediate in (True, False, True):
    addon.register()
    render_keys = ("mask_texture", "mask_version", "selection_masks", "selection_coverage", "light_inputs")
    addon.panel._gpu.update(dict.fromkeys(render_keys, object()))
    try:
        assert timers.is_registered(migrate)
        if not immediate:
            # Simulate a completed one-shot timer before disabling the add-on.
            addon.panel._on_load()
            assert not set(render_keys).intersection(addon.panel._gpu)
            timers.unregister(migrate)
            gradient = bpy.context.scene.crypto_color.grad1
            gradient.fade = 25.0
            assert migrate() is None
            assert gradient.fade == 0.0 and gradient.alpha_b == 75.0
    finally:
        addon.unregister()
    assert not set(render_keys).intersection(addon.panel._gpu)
    assert not timers.is_registered(migrate)
    assert not hasattr(bpy.context.scene, "crypto_color")
print("PASS immediate disable, legacy fade migration and re-enable")
