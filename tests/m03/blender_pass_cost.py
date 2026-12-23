"""Factory background Blender, -- <private-scene>. No add-on or compositing."""
import sys
import tempfile
from pathlib import Path
import time

import bpy
import numpy as np

bpy.ops.wm.open_mainfile(filepath=sys.argv[-1], load_ui=False, use_scripts=False)
scene = bpy.context.scene
scene.render.use_compositing = False
scene.render.use_sequencer = False
scene.compositing_node_group = None
scene.render.engine = "CYCLES"
scene.cycles.samples = 2
scene.cycles.use_denoising = False
prefs = bpy.context.preferences.addons["cycles"].preferences
prefs.compute_device_type = "OPTIX"
prefs.refresh_devices()
for device in prefs.devices:
    device.use = device.type == "OPTIX" and "RTX 5080" in device.name
assert any(device.use for device in prefs.devices)
scene.cycles.device = "GPU"
layer, = [layer for layer in scene.view_layers if layer.use]
print("DEPTH", layer.pass_cryptomatte_depth, "material", layer.use_pass_cryptomatte_material,
      "asset", layer.use_pass_cryptomatte_asset, flush=True)
r = scene.render
assert (r.resolution_x*r.resolution_percentage//100, r.resolution_y*r.resolution_percentage//100)==(2000,2000)
samples = {"off": [], "object": [], "all": []}
for step, enabled in enumerate(["off", "object", "all"] + ["off","object","all","all","object","off"] * 3):
    layer.use_pass_cryptomatte_object = enabled != "off"
    layer.use_pass_cryptomatte_material = layer.use_pass_cryptomatte_asset = enabled == "all"
    layer.update_render_passes()
    start = time.perf_counter()
    assert bpy.ops.render.render() == {"FINISHED"}
    elapsed = (time.perf_counter()-start)*1000
    if step < 3:
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "check.png")
            scene.render.image_settings.file_format = "PNG"
            bpy.data.images["Render Result"].save_render(path, scene=scene)
            image = bpy.data.images.load(path)
            assert tuple(image.size) == (2000, 2000)
            bpy.data.images.remove(image)
    if step >= 3:
        samples[enabled].append(elapsed)
    print("PASS_MS", enabled, round(elapsed, 2), flush=True)
for enabled, values in samples.items():
    print("MEDIAN_MS", enabled, round(float(np.median(values)), 2), flush=True)
