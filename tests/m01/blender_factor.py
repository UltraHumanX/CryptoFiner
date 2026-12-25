"""Compare the compact factor against actual Blender CPU/GPU compositor nodes.

Uses small synthetic top-down masks, including alpha zero, partial alpha, edges,
overlapping coverage and an off-center crop. Runs without a user scene.
"""
from pathlib import Path
import json
import os
import sys
import tempfile

import bpy
import numpy as np

root = Path(sys.argv[-1]) if os.getenv("CF_EDGE_REPORT") else Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root.parent))
addon = __import__(root.name)
gradient_mask = __import__(root.name + ".gradient_mask", fromlist=["factor"])
addon.register()
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.samples = 1
height, width = 17, 25
scene.render.resolution_y, scene.render.resolution_x = height, width
scene.render.resolution_percentage = 100
scene.render.compositor_precision = "FULL"
scene.render.image_settings.file_format = "OPEN_EXR"
scene.render.image_settings.color_depth = "32"
scene.view_settings.view_transform = "Raw"
addon.grade.enter(scene)
scene.render.compositor_device = "GPU" if "--gpu" in sys.argv else "CPU"
tree = addon.grade.tree_of(scene)
output = next(n for n in tree.nodes if n.type == "GROUP_OUTPUT")

def image_node(name, values):
    img = bpy.data.images.new(name, width=width, height=height, float_buffer=True)
    pixels = np.ones((height, width, 4), np.float32)
    pixels[:, :, :3] = values[::-1, :, None]
    img.pixels.foreach_set(pixels.ravel())
    img.update()
    node = tree.nodes.new("CompositorNodeImage")
    node.image = img
    return node

rng = np.random.default_rng(42)
alpha = rng.choice(np.array([0, .1, .5, .75, 1], np.float32), (height, width))
for window in [(slice(0, 6), slice(1, 8)), (slice(3, 10), slice(8, 15)),
               (slice(11, 17), slice(20, 25))]:
    mask = np.zeros_like(alpha)
    mask[window] = rng.random(mask[window].shape, dtype=np.float32)
    source = image_node("coverage", mask)
    source_alpha = image_node("alpha", alpha)
    divide = tree.nodes.new("ShaderNodeMath")
    divide.operation = "DIVIDE"
    divide.use_clamp = True
    tree.links.new(source.outputs["Image"], divide.inputs[0])
    tree.links.new(source_alpha.outputs["Image"], divide.inputs[1])
    blur = tree.nodes.new("CompositorNodeBlur")
    blur.inputs["Type"].default_value = "Gaussian"
    tree.links.new(divide.outputs[0], blur.inputs["Image"])
    tree.links.new(blur.outputs["Image"], output.inputs[0])
    with tempfile.TemporaryDirectory() as tmp:
        for feather in (0, .5, 1, 1.5, 2, 2.5, 4, 12):
            blur.mute = feather == 0
            blur.inputs["Size"].default_value = (feather, feather)
            bpy.ops.render.render()
            path = str(Path(tmp) / "factor.exr")
            bpy.data.images["Render Result"].save_render(path, scene=scene)
            img = bpy.data.images.load(path, check_existing=False)
            pixels = np.empty(len(img.pixels), np.float32)
            img.pixels.foreach_get(pixels)
            expected = pixels.reshape(height, width, 4)[::-1, :, 0]
            bpy.data.images.remove(img)
            crop, cropped_window = gradient_mask.factor(mask[window], window, alpha, feather)
            actual = np.zeros_like(alpha)
            actual[cropped_window] = crop
            delta = np.max(np.abs(actual - expected))
            print("FACTOR", scene.render.compositor_device, window, feather, delta, flush=True)
            np.testing.assert_allclose(actual, expected, atol=3e-6, rtol=0)
    for node in (source, source_alpha, divide, blur):
        tree.nodes.remove(node)


# Exercise the exact Render Layers / Cryptomatte / DIVIDE / Feather path with
# genuine film transparency and compact masks decoded from Blender's EXR.
scene.render.film_transparent = True
scene.render.resolution_y, scene.render.resolution_x = 64, 80
scene.cycles.samples = 8
scene.cycles.use_denoising = False
layer = bpy.context.view_layer
layer.use_pass_cryptomatte_object = True
layer.update_render_passes()
settings = scene.crypto_color
settings.layer = "CryptoObject"
item = settings.items.add()
item.name = "Cube"
addon.grade.rebuild(scene)
tree = addon.grade.tree_of(scene)
output = next(n for n in tree.nodes if n.type == "GROUP_OUTPUT")
blur = tree.nodes[addon.grade.PREFIX + "Feather 0"]
assert item.feather == 2 and not blur.mute
assert tuple(blur.inputs["Size"].default_value)[:2] == (2, 2)
edges = {"default_feather": item.feather}
tree.links.new(blur.outputs["Image"], output.inputs[0])
with tempfile.TemporaryDirectory() as tmp:
    for feather in (0, 2):
        item.feather = feather
        addon.grade.sync(scene)
        assert blur.mute == (feather == 0)
        bpy.ops.render.render()
        path = str(Path(tmp) / "render.exr")
        addon.ops._save_render(bpy.data.images["Render Result"],scene,path,"EXR")
        _, width, height, masks, combined = addon.crypto.decode(path, "CryptoObject")
        mask = next(m for m in masks if m["name"] == "Cube")
        # Confirm a real partially covered edge, rather than only clear and opaque pixels.
        alpha = combined[:, :, 3]
        assert np.any((alpha > 0) & (alpha < 1))
        assert np.any(alpha == 0)
        scene.render.image_settings.file_format = "OPEN_EXR"
        scene.render.image_settings.color_depth = "32"
        path = str(Path(tmp) / "factor.exr")
        bpy.data.images["Render Result"].save_render(path, scene=scene)
        img = bpy.data.images.load(path, check_existing=False)
        pixels = np.empty(len(img.pixels), np.float32)
        img.pixels.foreach_get(pixels)
        expected = pixels.reshape(height, width, 4)[::-1, :, 0]
        bpy.data.images.remove(img)
        crop, window = gradient_mask.factor(mask["mask"], mask["window"], alpha, feather)
        actual = np.zeros_like(alpha)
        actual[window] = crop
        delta = np.max(np.abs(actual - expected))
        print("FILM FACTOR", scene.render.compositor_device, feather, delta, flush=True)
        np.testing.assert_allclose(actual, expected, atol=3e-6, rtol=0)
        if feather == 0:
            edges["film_max_error"] = float(delta)
            edges["partial_pixels"] = int(np.count_nonzero((alpha > 0) & (alpha < 1)))

    # Feed the production factor nodes known coverage, independent of Cycles noise.
    # Upper half: an object against transparent film. Lower half: an opaque seam.
    item.feather = 0
    addon.grade.sync(scene)
    assert blur.mute
    ramp = np.zeros((height, width), np.float32)
    ramp[:, :width//2] = 1
    ramp[:, width//2:width//2+3] = [.75, .5, .25]
    film = np.ones_like(ramp)
    film[:height//2] = ramp[:height//2]
    factor = tree.nodes[addon.grade.PREFIX + "Factor 0"]
    for socket, values in enumerate((ramp, film)):
        tree.links.new(image_node("edge input", values).outputs["Image"], factor.inputs[socket])
    blur.mute = item.feather == 0
    bpy.ops.render.render()
    path = str(Path(tmp) / "edge.exr")
    bpy.data.images["Render Result"].save_render(path, scene=scene)
    img = bpy.data.images.load(path, check_existing=False)
    data = np.empty(len(img.pixels), np.float32)
    img.pixels.foreach_get(data)
    blender_factor = data.reshape(height, width, 4)[::-1, :, 0]
    bpy.data.images.remove(img)
    full = (slice(0, height), slice(0, width))
    preview, _ = gradient_mask.factor(ramp, full, film, item.feather)
    target = np.divide(ramp, film, out=np.zeros_like(ramp), where=film>0)
    for name, result in (("preview", preview), ("compositor", blender_factor)):
        edges[name+"_max_error"] = float(np.max(np.abs(result-target)))
        np.testing.assert_allclose(result, target, atol=3e-6, rtol=0)
    # Positive control: the 2 px default must actually produce spill.
    soft, _ = gradient_mask.factor(ramp, full, film, 2.)
    edges["default_spill"] = float(soft[-1,width//2+3])
    assert edges["default_spill"] > 0 and soft[0,width//2+2] < 1
if os.getenv("CF_EDGE_REPORT"):
    Path(os.environ["CF_EDGE_REPORT"]).write_text(json.dumps({"edges":edges}), encoding="utf8")
print("M01 FACTOR PASS", flush=True)
