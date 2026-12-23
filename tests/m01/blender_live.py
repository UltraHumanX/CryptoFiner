"""Run in a separate factory Blender UI. Exercises real timers, Viewer and auto-read."""
import importlib
from pathlib import Path
import sys
import tempfile
import time
import traceback
import bpy
import numpy as np

assert bpy.app.factory_startup and not bpy.app.background and not bpy.data.filepath
root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root.parent))
addon = importlib.import_module(root.name)
addon.register()
ops, grade = addon.ops, addon.grade
folder = tempfile.TemporaryDirectory()
scene = bpy.context.scene
settings = scene.crypto_color
settings.out_dir = folder.name
scene.render.engine = "CYCLES"
scene.cycles.samples = 1
scene.cycles.use_denoising = False
scene.render.resolution_x = scene.render.resolution_y = 128
scene.render.resolution_percentage = 100
layer = bpy.context.view_layer
layer.use_pass_cryptomatte_object = True
layer.update_render_passes()
scene.view_settings.view_transform = "Standard"
cube = bpy.data.objects["Cube"]
mat = bpy.data.materials.new("Sample")
mat.use_nodes = True
mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (.45,.25,.15,1)
cube.data.materials.clear()
cube.data.materials.append(mat)
grade.enter(scene)
# Compare like-for-like precision. --auto reproduces Blender's lower-precision
# Viewer deviation on both the original and the candidate with the same bound.
if "--auto" not in sys.argv:
    scene.render.compositor_precision = "FULL"
area = max(bpy.context.screen.areas, key=lambda a: a.width*a.height)
area.type = "IMAGE_EDITOR"


def settle(count):
    start = time.perf_counter()
    while (ops.read_count < count or grade.busy() or ops.viewer_image() is None
           or not ops.viewer_image().has_data or time.perf_counter()-start < .4):
        assert time.perf_counter()-start < 30, (ops.read_count, settings.status, grade._compositing)
        yield .05
    assert ops.owners_of(scene) is not None
    assert ops.graded_image() == area.spaces.active.image == ops.viewer_image()


def pixels():
    path = str(Path(folder.name)/"preview.png")
    ops._save_render(ops.graded_image(),scene,path,"PNG16")
    return ops._load_display(path)


def exercise():
    # A transient Render Result save error must not strand the auto-read.
    from unittest.mock import patch
    original_save = ops._save_render
    failed = []
    def fail_first_exr(image, scene, path, kind, packed=True):
        if kind == "EXR" and not failed:
            failed.append(path)
            raise RuntimeError("Transient Render Result error")
        return original_save(image, scene, path, kind, packed=packed)
    with patch.object(ops, "_save_render", side_effect=fail_first_exr):
        bpy.ops.render.render()
        area.spaces.active.image = bpy.data.images["Render Result"]
        yield from settle(1)
    assert len(failed) == 1
    print("AUTO READ RETRY PASS", flush=True)
    first = ops.owners_of(scene).copy()
    old = pixels()
    for key, value in [(("slider","picture","g_saturation"),60),
                       (("slider","mask",0,"saturation"),-60),
                       (("slider","picture","vignette"),-60),
                       (("slider","picture","vignette_soft"),10),
                       (("slider","picture","vignette_soft"),90)]:
        addon.panel._set_slider(settings,key,value)
        yield from settle(1)
        new = pixels()
        diff = np.max(np.abs(new-old))
        print("LIVE",key,value,diff,flush=True)
        assert diff > 1e-4
        old = new
    typical = tuple(settings.items["Cube"].typical)
    cube.location.x += 1
    bpy.ops.render.render()
    assert ops.owners_of(scene) is None
    yield from settle(2)
    assert not np.array_equal(first,ops.owners_of(scene))
    assert abs(settings.items["Cube"].saturation - .4) < 1e-6 and abs(settings.g_saturation - 1.6) < 1e-6
    measured = tuple(settings.items["Cube"].typical)
    assert measured != typical
    # Raw local saturation uses the measured typical color. The first Render
    # Result after moving geometry uses the previous typical; auto-read then
    # refreshes the Viewer with the new one. Compare at the same measurement.
    first_result = str(Path(folder.name)/"first_final.png")
    ops._save_render(bpy.data.images["Render Result"],scene,first_result,"PNG16")
    print("REMEASURE", typical, measured, np.max(np.abs(pixels()-ops._load_display(first_result))), flush=True)
    if "--saturation" in sys.argv:
        # Reproduce the original strict comparison across different measurements.
        np.testing.assert_allclose(pixels(),ops._load_display(first_result),atol=5/65535,rtol=0)
    bpy.ops.render.render()
    yield from settle(3)
    assert tuple(settings.items["Cube"].typical) == measured
    result = str(Path(folder.name)/"final.png")
    ops._save_render(bpy.data.images["Render Result"],scene,result,"PNG16")
    np.testing.assert_allclose(pixels(),ops._load_display(result),atol=5/65535,rtol=0)
    # Continuous edits while a composite is pending must converge to the last
    # value and leave no queue. Then observe the add-on animation timer at rest.
    for i in range(600):
        addon.panel._set_slider(settings, ("slider","picture","g_saturation"), i%161-80)
        assert grade._compositing["waiting"] in (None, scene.name)
        if i%10 == 0:
            yield .015
    addon.panel._set_slider(settings, ("slider","picture","g_saturation"), 60)
    yield from settle(3)
    np.testing.assert_allclose(pixels(),ops._load_display(result),atol=5/65535,rtol=0)
    assert grade._compositing["waiting"] is None
    idle = grade._compositing["started"]
    for _ in range(50):
        yield .1
        assert not bpy.app.timers.is_registered(addon.panel._animate)
    assert idle == grade._compositing["started"]
    # Simulate an engine which never delivered complete/cancel.
    ops._on_render_start(scene)
    assert ops.rendering() and ops.owners_of(scene) is None
    yield .5
    assert not ops.rendering() and not ops._can_read(scene)
    print("M01 LIVE PASS",flush=True)


steps = exercise()


def tick():
    try:
        return next(steps)
    except StopIteration:
        pass
    except Exception:
        traceback.print_exc()
        print("LIVE FAILED",flush=True)
        sys.stderr.flush()
    ops.masks_written()
    folder.cleanup()
    bpy.ops.wm.quit_blender()


bpy.app.timers.register(tick,first_interval=.5)
