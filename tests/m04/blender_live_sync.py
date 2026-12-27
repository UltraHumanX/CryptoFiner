"""Factory-startup Blender -- <add-on directory>. No Photoshop or output files."""
import importlib
from pathlib import Path
import sys
from unittest.mock import patch

import bpy


root = Path(sys.argv[-1]).resolve()
sys.path.insert(0, str(root.parent))
cf = importlib.import_module(root.name)
cf.register()
props, ops = cf.props, cf.ops


def pending(scene):
    callback = props._live_updates[scene.session_uid][1]
    assert bpy.app.timers.is_registered(callback)
    return callback


def fire(callback):
    # Execute synchronously on the main thread, before Blender's event loop.
    bpy.app.timers.unregister(callback)
    assert callback() is None


def check():
    a = bpy.data.scenes.new("Owner")
    b = bpy.context.scene
    for scene, path in ((a, "A.psd"), (b, "B.psd")):
        settings = scene.crypto_color
        settings.psd_path = path
        settings.live = scene == a
        settings.items.add().name = "same mask"
    first, second = a.crypto_color, b.crypto_color
    with bpy.context.temp_override(scene=a):
        first.items[0].enabled = False
    assert bpy.context.scene == b
    original = pending(a)
    first.items[0].enabled = True
    assert pending(a) is original and len(props._live_updates) == 1
    fire(original)
    assert scripts.call_args.args[1]["psd"] == "A.psd"
    assert scripts.call_args.args[1]["items"][0]["enabled"] is True
    assert bpy.ops.crypto_color.update_photoshop() == {"FINISHED"}
    assert scripts.call_args.args[1]["psd"] == "B.psd" and not second.live
    second.live = True
    first.items[0].enabled = False
    second.items[0].enabled = False
    assert len(props._live_updates) == 2
    fire(pending(a))
    fire(pending(b))
    calls = [call.args for call in scripts.call_args_list[-2:]]
    assert [data["psd"] for _,data in calls] == ["A.psd","B.psd"]
    assert calls[0][0] != calls[1][0]
    count = scripts.call_count
    first.items[0].enabled = True
    stale = pending(a)
    first.psd_path = "other.psd"
    first.psd_path = "A.psd"
    assert not bpy.app.timers.is_registered(stale)
    first.items[0].enabled = False
    active = pending(a)
    stale()
    assert pending(a) is active
    first.live = False
    first.live = True
    assert not bpy.app.timers.is_registered(active)
    active()
    first.items[0].enabled = True
    removed = pending(a)
    name = a.name
    bpy.data.scenes.remove(a)
    replacement = bpy.data.scenes.new(name)
    replacement.crypto_color.psd_path = "A.psd"
    replacement.crypto_color.live = True
    fire(removed)
    assert not props._live_updates
    second.items[0].enabled = True
    stale = pending(b)
    assert props._clear_live_updates in bpy.app.handlers.load_pre
    props._clear_live_updates("next.blend")
    assert not bpy.app.timers.is_registered(stale)
    stale()
    assert scripts.call_count == count and not props._live_updates
    second.items[0].enabled = False
    return pending(b)


with patch.object(cf.grade, "request"), patch.object(ops, "_photoshop_dir", return_value="unused"), \
        patch.object(ops.photoshop, "update_script") as scripts, patch.object(ops, "run_in_photoshop"):
    try:
        last = check()
    finally:
        cf.unregister()
    assert props._clear_live_updates not in bpy.app.handlers.load_pre
    assert not props._live_updates and not bpy.app.timers.is_registered(last)
    last()
    print("PASS Live Sync owner, coalescing, separate scripts, target invalidation, load, unregister")
