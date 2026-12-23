"""Run in factory Blender, optionally passing -- <baseline package path>."""
import ctypes as ct
import importlib
import sys
import time
from pathlib import Path
import bpy
import numpy as np

root = Path(sys.argv[-1]) if "--" in sys.argv else Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root.parent))
addon = importlib.import_module(root.name)
addon.register()
grade, ops = addon.grade, addon.ops
scene = bpy.context.scene
scene.render.resolution_x = scene.render.resolution_y = 2000
scene.render.resolution_percentage = 100
layer = bpy.context.view_layer
layer.use_pass_cryptomatte_object = layer.use_pass_uv = True
layer.update_render_passes()
texture = bpy.data.images.new("Fixture", 32, 32)
settings = scene.crypto_color
grade.enter(scene)


def memory():
    counters = (ct.c_size_t * 9)()
    assert ct.windll.psapi.GetProcessMemoryInfo(ct.c_void_p(-1), ct.byref(counters), ct.sizeof(counters))
    return [round(x / 2**20) for x in counters[1:3]]


for count in (1, 9, 10, 25, 50, 100):
    ids = np.zeros((2000, 2000), np.uint32)
    addon.props.muted = True
    settings.items.clear()
    names = {}
    for i in range(count):
        obj = settings.items.add()
        obj.name = "Cube" if i == 0 else "Patch%03d" % i
        key = ops.crypto.name_hash(obj.name)
        names[key] = obj.name
        y, x = divmod(i, 10)
        ids[y*200:y*200+180, x*200:x*200+180] = key
        obj.exposure = .2
        g = obj.layers.add()
        g.enabled = True
        if i % 5 == 4:
            g.paint, g.image = "IMAGE", texture
    addon.props.muted = False
    channels = {"i": ids.view(np.float32), "a": (ids != 0).astype(np.float32)}
    times = []
    for _ in range(4):
        t = time.perf_counter()
        masks = ops.native.masks(channels, [("i","a")], names, 1, ops.crypto._counted)
        assert len(masks) == count and all(m["mask"].shape == (180,180) for m in masks)
        times.append(round((time.perf_counter()-t)*1000, 2))
        del masks
    t = time.perf_counter()
    grade.rebuild(scene)
    build = time.perf_counter()-t
    g = settings.items[0].layers[0]
    edits = []
    cpu = time.process_time()
    writes = grade._writes
    for j in range(40):
        t = time.perf_counter()
        g.angle = j
        edits.append((time.perf_counter()-t)*1000)
    assert grade._writes > writes
    synced = grade._writes
    grade.sync(scene)
    assert grade._writes == synced, "Unstable sockets after full sync"
    print("PROFILE", count, "ROI ms", times, "build s", round(build,3),
          "edit-to-sync ms", np.round(np.percentile(edits,[50,95,99]),3),
          "CPU s",round(time.process_time()-cpu,3),"writes",grade._writes-writes,
          "peak/current MiB",memory(),flush=True)
addon.unregister()
