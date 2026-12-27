"""Exercise PNG generations, Photoshop paths and selection coverage in Blender."""
import importlib
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

import bpy
import numpy as np

root = Path(sys.argv[-1])
sys.path.insert(0, str(root.parent))
addon = importlib.import_module(root.name)
addon.register()
ops = addon.ops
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
addon.grade.enter(scene)
scene.render.compositor_device = "CPU"
with tempfile.TemporaryDirectory() as folder:
    ops.managed_files._root = Path(folder) / "scratch"
    settings.out_dir = str(Path(folder) / "custom working data")
    assert bpy.ops.wm.save_as_mainfile(filepath=str(Path(folder) / "scene.blend")) == {"FINISHED"}
    directory = Path(folder) / "masks"
    directory.mkdir()
    foreign = directory / "000_Cube.png"
    foreign.write_bytes(b"artist")
    last = None
    for i in range(3):
        scene.objects["Cube"].location.x = i * 0.1
        assert bpy.ops.render.render() == {"FINISHED"}
        assert bpy.ops.crypto_color.read_masks() == {"FINISHED"}
        item = settings.items["Cube"]
        path = Path(ops.script_items(settings)[0]["mask"])
        assert path == Path(item.mask_file) and path.is_file()
        assert path.parent.parent == Path(settings.out_dir) / "Current" / "masks"
        assert foreign.read_bytes() == b"artist"
        if last:
            assert not last.exists() and not last.parent.exists()
            assert item.saturation == .5
        item.saturation = .5
        last = path
        pixels = ops._load_display(str(path))
        assert np.array_equal(pixels[::-1,:,0] > .049, ops.owners_of(scene) > 0)
        selected = addon.panel._selection_image(scene, bpy.data.images["Render Result"], [("Cube", str(path))])
        assert tuple(selected.size) == (80,80)
        cached = np.array(selected.pixels[:])
        bpy.data.images.remove(selected)
        assert ops.preview_source is not None and "Cube" in ops.preview_masks
        assert addon.panel._load_wipe(scene)
        assert np.shares_memory(addon.panel.ui.wipe_pixels, ops.preview_source[1])
        preview = ops.preview_masks
        ops.preview_masks = {}
        try:
            fallback = addon.panel._selection_image(scene, bpy.data.images["Render Result"], [("Cube", str(path))])
            assert np.array_equal(cached, np.array(fallback.pixels[:]))
            bpy.data.images.remove(fallback)
        finally:
            ops.preview_masks = preview
    scene.render.filepath = str(Path(folder) / "output")
    compression = scene.render.image_settings.compression
    assert bpy.ops.crypto_color.save_graded() == {"FINISHED"}
    assert Path(ops.last_saved).parent == Path(folder) / "Exports"
    assert Path(settings.export_dir) == Path(ops.last_saved).parent
    assert scene.render.image_settings.compression == compression
    normal = str(Path(folder) / "normal.png")
    ops._save_render(ops.graded_image(), scene, normal, "PNG16")
    assert np.array_equal(ops._load_display(normal), ops._load_display(ops.last_saved))
    assert ops.managed_files.diagnostics()["masks_removed"] == 2
    # Exercise Send to Photoshop through PNG, mask and JSX generation.
    # Stop at the external process boundary, without opening a desktop app.
    launched = []
    launch = ops.run_in_photoshop
    try:
        ops.run_in_photoshop = lambda ctx, path, what: launched.append(Path(path))
        assert bpy.ops.crypto_color.send_graded() == {"FINISHED"}
    finally:
        ops.run_in_photoshop = launch
    assert len(launched) == 1 and launched[0].name == "graded.jsx"
    assert launched[0].parent.parent == Path(settings.out_dir) / "Photoshop"
    assert last.name in launched[0].read_text(encoding="utf-8-sig")
    assert (launched[0].parent / ("000-" + last.name)).read_bytes() == last.read_bytes()
    assert ops._png_size(str(launched[0].parent / "graded.png")) == (80, 80)
    assert addon.grade.is_on(scene)
    old = Path(folder) / "view_bake.png"
    old.write_bytes(b"untouched")
    ops.colorspace.bake_view_lut(scene, str(Path(folder)/"view.cube"), ops._save_render, size=5)
    assert old.read_bytes() == b"untouched"
    assert (Path(folder)/"view.cube").is_file()
    # A worker or journal failure must not publish the new paths into RNA.
    before = [(item.name, item.mask_file, item.saturation) for item in settings.items]
    saved = last.read_bytes()
    def partial(path, *_):
        Path(path).write_bytes(b"partial")
        raise OSError("forced PNG failure")
    for fault in (patch.object(ops.crypto, "write_png", partial),
                  patch.object(ops.managed_files, "_publish", side_effect=OSError("forced journal failure"))):
        with fault:
            try:
                bpy.ops.crypto_color.read_masks()
                raise AssertionError("An incomplete batch was accepted")
            except RuntimeError as exc:
                assert "Could not write masks" in str(exc), exc
        assert before == [(it.name, it.mask_file, it.saturation) for it in settings.items]
        assert last.read_bytes() == saved and foreign.read_bytes() == b"artist"
    assert bpy.ops.crypto_color.read_masks() == {"FINISHED"}
    assert not settings.status and not last.exists()
    for lease in ops.managed_files._leases.values():
        lease.close()
    ops.managed_files.release_renders()
addon.unregister()
print("PASS repeated Blender reads, mask identity, Copy, Photoshop paths, LUT")
