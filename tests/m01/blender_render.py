"""F12 lifecycle and real EXR -> compact masks -> displayed pixels and PNG."""
import importlib
from pathlib import Path
import sys
import tempfile
import threading
from unittest.mock import patch
import bpy
import numpy as np

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root.parent))
addon = importlib.import_module(root.name)
addon.register()
ops, grade = addon.ops, addon.grade
scene = bpy.context.scene
settings = scene.crypto_color
scene.render.engine = "CYCLES"
scene.cycles.samples = 1
scene.cycles.use_denoising = False
scene.render.resolution_x = scene.render.resolution_y = 80
scene.render.resolution_percentage = 100
layer = bpy.context.view_layer
layer.use_pass_cryptomatte_object = True
layer.update_render_passes()
scene.view_settings.view_transform = "Standard"
grade.enter(scene)
scene.render.compositor_device = "CPU"
cube = bpy.data.objects["Cube"]
starts = []
with patch.object(ops.native, "lib", None), patch.object(addon.panel, "_say") as say:
    for _ in range(5):
        addon.panel._backend_notice()
    say.assert_called_once_with("Native backend unavailable", "Using NumPy fallback.", True)
for backend in (ops.native.lib, None):
    with patch.object(ops.native, "lib", backend):
        rgba = np.ones((1,2,4),np.float32)
        rgba[0,0,3] = -1
        rgba[0,1,:3] = (.5,.25,.125)
        mask = np.ones((1,2),np.float32)
        light, neutral = ops._typical_colors(mask,rgba,rgba)
        np.testing.assert_array_equal(light,[.5,.25,.125])
        np.testing.assert_allclose(neutral,np.array(light)-.31125,atol=1e-6)
        rgba[0,0,0] = np.inf
        assert ops._typical_colors(mask,rgba,rgba) == ((0.,)*3, (0.,)*3)


def started(scene, *_):
    assert not ops.preview_masks
    starts.append((ops.rendering(), ops.owners_of(scene), ops.uv_pass))


def render():
    assert bpy.ops.render.render() == {"FINISHED"}
    assert starts[-1] == (True, None, None)
    assert not ops.rendering() and ops.owners_of(scene) is None
    assert bpy.ops.crypto_color.read_masks() == {"FINISHED"}
    ops.masks_written()
    owner = ops.owners_of(scene)
    assert owner is not None and owner.max() == 1
    item = settings.items["Cube"]
    png = ops._load_display(item.mask_file)
    assert png.shape == (80,80,4)
    assert np.array_equal(png[::-1,:,0] > .049, owner > 0)
    return owner.copy()


bpy.app.handlers.render_init.append(started)
with tempfile.TemporaryDirectory() as folder:
    settings.out_dir = folder
    first = render()
    # The retained coverage is fractional and independent of the owner map.
    assert "Cube" in ops.preview_masks and ops.preview_masks[None].shape == first.shape
    item = settings.items["Cube"]
    addon.props.muted = True
    try:
        g = item.layers.add()
        g.enabled, g.opacity = True, 80
        g.mode = "NORMAL"
        alpha = ops.preview_masks[None]
        preview = addon.panel.drag_preview
        coverage, win = preview._coverage(item, alpha, {})
        # Ordered replay superseded the old single-weight approximation.
        # Check actual sampled opacity, including cases it had to reject.
        def fills():
            return [op for op in preview._operations(settings,g,alpha,{},win,coverage) if "fill" in op]
        def expanded(op, shape):
            # Independently reconstruct the logical frame from the atlas rectangle.
            mask = np.zeros(shape, np.float32)
            assert mask[op["domain"]].shape == op["mask"].shape
            mask[op["domain"]] = op["mask"]
            return mask
        def weight(op):
            sample=preview._sample_ramp(op["fill"],op["box"],alpha.shape[::-1],win,False,expanded(op,coverage.shape))
            return sample[::-1,:,3]
        selected,=fills()
        assert selected["kind"]==1 and selected["fill"]==g
        np.testing.assert_allclose(weight(selected),coverage*.8,atol=1e-6)
        stop = g.stops.add()
        stop.position, stop.alpha = 37, 100
        np.testing.assert_allclose(weight(selected),coverage*.8,atol=1e-6)
        stop.alpha = 50
        np.testing.assert_allclose([point[4] for point in preview._ramp(g)],[.8,.4,.8],atol=1e-6)
        assert np.any(weight(selected)<coverage*.79)
        stop.alpha = 100
        top = item.layers.add()
        top.enabled, top.opacity = True, 30
        top.mode = "NORMAL"
        first_op,second_op=fills()
        assert first_op["fill"]==g and second_op["fill"]==top and second_op["kind"]==0
        np.testing.assert_allclose(weight(first_op)*(1-weight(second_op)),
                                   coverage*.8*(1-coverage*.3),atol=1e-6)
        top.mode = "OVERLAY"
        assert [op["fill"].mode for op in fills()]==["NORMAL","OVERLAY"]
        top.enabled = False
        g.alpha_b = 20
        np.testing.assert_allclose(preview._ramp(g)[-1][4],.16,atol=1e-6)
        assert len(fills())==1 and np.any(weight(selected)<coverage*.79)
        # Two coverage rectangles overlap, but the actual nonzero pixels
        # can be disjoint even after feathering. Only the latter is relevant.
        later = settings.items.add()
        later.name = "Synthetic overlapping rectangle"
        later.enabled = True
        later_layer = later.layers.add()
        later_layer.enabled = True
        later_layer.mode = "SOFT_LIGHT"
        window = (slice(0,2),slice(0,2))
        left = np.array([[1,0],[1,0]],np.float32)
        right = np.array([[0,1],[0,1]],np.float32)
        with patch.dict(ops.preview_masks,{later.name:(right,window)}), \
             patch.object(preview,"_coverage",side_effect=[(left,window),(right,window)]):
            ops_list=preview._operations(settings,g,alpha,{},window,left)
            only,=[op for op in ops_list if "fill" in op]
            assert only["fill"]==g
            np.testing.assert_array_equal(expanded(only,left.shape),left)
        with patch.dict(ops.preview_masks,{later.name:(left,window)}), \
             patch.object(preview,"_coverage",side_effect=[(left,window),(left,window)]):
            ops_list=preview._operations(settings,g,alpha,{},window,left)
            first_op,overlap=[op for op in ops_list if "fill" in op]
            assert first_op["fill"]==g and overlap["fill"]==later_layer
            assert overlap["fill"].mode=="SOFT_LIGHT"
            np.testing.assert_array_equal(expanded(overlap,left.shape),left)
        settings.items.remove(1)
        item.layers.clear()
    finally:
        addon.props.muted = False
    slots = bpy.data.images["Render Result"].render_slots
    old_slot = slots.active_index
    slots.active_index = old_slot + 1
    assert ops.owners_of(scene) is None
    slots.active_index = old_slot
    assert ops.owners_of(scene) is not None
    settings.g_exposure = .5
    settings.items["Cube"].saturation = .5
    saved = ops._mask_values(settings.items["Cube"])
    # Supersede a worker while its first chunk is being processed.
    turn = ops._read_turn
    ready, resume = threading.Event(), threading.Event()

    def check():
        ready.set()
        assert resume.wait(5)
        if turn != ops._read_turn:
            raise InterruptedError

    exr = Path(ops.out_dir(settings)) / "render.exr"
    thread, box = ops._aside(lambda: ops.crypto.decode(
        str(exr), settings.layer, check=check))
    assert ready.wait(5)
    ops._on_render_start(scene)
    resume.set()
    thread.join(5)
    assert not thread.is_alive() and isinstance(box.get("error"), InterruptedError)
    ops._on_render_cancel(scene)
    assert not ops.rendering() and not ops._can_read(scene)
    assert ops.owners_of(scene) is None and not ops.mask_owners
    assert ops._mask_values(settings.items["Cube"]) == saved
    cube.location.x += 1.5
    second = render()
    assert not np.array_equal(first, second)
    assert settings.g_exposure == .5 and ops._mask_values(settings.items["Cube"]) == saved
    def output():
        path = str(Path(folder)/"output.png")
        ops._save_render(bpy.data.images["Render Result"],scene,path,"PNG16")
        return ops._load_display(path)
    pixels = output()
    np.testing.assert_array_equal(render(), second)
    np.testing.assert_allclose(output(), pixels, atol=2/65535, rtol=0)
    settings.g_exposure = 0
    render()
    assert np.max(np.abs(output()-pixels)) > .01
    layer.use_pass_cryptomatte_object = False
    layer.update_render_passes()
    bpy.ops.render.render()
    try:
        bpy.ops.crypto_color.read_masks()
    except RuntimeError as err:
        assert "Crypto" in str(err) or "pass" in str(err), err
    assert ops.owners_of(scene) is None and settings.items["Cube"].saturation == .5
bpy.app.handlers.render_init.remove(started)
addon.unregister()
assert ops._on_render_start not in bpy.app.handlers.render_init
assert ops._on_render_cancel not in bpy.app.handlers.render_cancel
print("M01 render PASS", len(starts))
