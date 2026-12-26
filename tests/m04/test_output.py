"""BG Override array tests. Also run this file with Blender -b --factory-startup -P."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import sys
import tempfile
import unittest

import numpy as np

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root))
import output


class Output(unittest.TestCase):
    def test_opt_in(self):
        bg = SimpleNamespace(enabled=True)
        scene = SimpleNamespace(ccb_preview=bg)
        self.assertFalse(output.active(scene))
        for enabled in (False, True):
            for include in (False, True):
                bg.enabled, bg.include_output = enabled, include
                self.assertEqual(output.active(scene), enabled and include)

    def test_solid_edges_and_opaque_identity(self):
        rgba = np.array([[[1, 0, 0, .25], [0, 0, 0, 0], [.1, .2, .5, 1]]], np.float32)
        opaque = rgba[0, 2].copy()
        output.composite(rgba, SimpleNamespace(paint="SOLID", color_a=(0, 0, 1)))
        np.testing.assert_allclose(rgba[0, 0], [.25**(1/2.2), 0, .75**(1/2.2), 1], atol=1e-6)
        np.testing.assert_array_equal(rgba[0, 1], [0, 0, 1, 1])
        np.testing.assert_array_equal(rgba[0, 2], opaque)

    def test_gradient_coordinates_and_stop_alpha(self):
        points = [(0, 0, (0, 0, 0), 0), (1, .5, (1, 0, 0), .25), (2, 1, (0, 1, 0), 1)]
        for kind, x, y in (("LINEAR", 0, 0), ("RADIAL", 0, 1),
                           ("ANGULAR", -1, 0), ("DIAMOND", .25, .75)):
            paint = output._gradient(SimpleNamespace(kind=kind), (0, 0, 1, 0, 4, 4),
                                     points, np.array([[x]]), np.array([[y]]))
            np.testing.assert_allclose(paint[0, 0], [.25, 0, 0, .25], atol=1e-6)

    def test_image_center_crop_and_alpha(self):
        data = np.zeros((2, 4, 4), np.float32)
        data[1, 1] = [.5, 0, 0, .5]
        data[0, 2] = [0, 0, 1, 1]
        image = SimpleNamespace(size=(4, 2), is_float=True, alpha_mode="PREMUL",
                                colorspace_settings=SimpleNamespace(is_data=False),
                                pixels=SimpleNamespace(foreach_get=lambda buf: np.copyto(buf, data.ravel())))
        rgba = np.zeros((2, 2, 4), np.float32)
        rgba[0, 0] = [0, 1, 0, .5]
        output.composite(rgba, SimpleNamespace(paint="IMAGE", image=image))
        np.testing.assert_allclose(rgba[0, 0], [(1/3)**(1/2.2), (2/3)**(1/2.2), 0, .75], atol=1e-6)
        np.testing.assert_array_equal(rgba[1, 1], [0, 0, 1, 1])
        np.testing.assert_array_equal(rgba[0, 1], [0, 0, 0, 0])
        with self.assertRaises(ValueError):
            output.composite(rgba, SimpleNamespace(paint="IMAGE", image=None))


def blender_checks():
    import bpy
    import importlib
    sys.path.insert(0, str(root.parent))
    addon = importlib.import_module(root.name)
    addon.register()
    scene = bpy.context.scene
    bg = scene.ccb_preview
    assert not bg.include_output
    source = bpy.data.images.new("HDR source", width=3, height=1, alpha=True, float_buffer=True)
    source.alpha_mode = "PREMUL"
    source.pixels[:] = [2, .25, 0, 1, .5, .25, 0, .5, 0, 0, 0, 0]
    original = source.pixels[:]
    ops = addon.ops
    with tempfile.TemporaryDirectory() as folder:
        path = str(Path(folder) / "output.png")
        mask = str(Path(folder) / "mask.png")
        ops.crypto.write_png(mask, np.array([[0, 255, 0]], np.uint8))
        for transform in ("Raw", "AgX"):
            scene.view_settings.view_transform = transform
            bg.enabled, bg.include_output = True, False
            baseline = ops._output_display(scene, source)
            ops._save_output(scene, source, path)
            np.testing.assert_array_equal(ops._load_display(path), baseline)
            bg.enabled, bg.include_output = False, True
            ops._save_output(scene, source, path)
            np.testing.assert_array_equal(ops._load_display(path), baseline)
            bg.enabled = True
            bg.color_a = (0, 0, 1)
            bg.alpha_a, bg.alpha_b = 25, 75
            bg.image = source
            for kind in ("SOLID", "IMAGE", "LINEAR", "RADIAL", "ANGULAR", "DIAMOND"):
                bg.paint = kind if kind in {"SOLID", "IMAGE"} else "GRADIENT"
                if bg.paint == "GRADIENT":
                    bg.kind = kind
                ops._save_output(scene, source, path)
                saved = ops._load_display(path)
                np.testing.assert_array_equal(saved[0, 0], baseline[0, 0])
                assert saved[0, 1, 3] > baseline[0, 1, 3]
                for selection in ((), (("test", mask),)):
                    temp = addon.panel._selection_image(scene, source, selection)
                    copied = np.array(temp.pixels[:]).reshape(1, 3, 4)
                    bpy.data.images.remove(temp)
                    np.testing.assert_allclose(copied[:, int(bool(selection)):],
                                               saved[:, int(bool(selection)):], atol=1/255)
                    if selection and kind == "SOLID":
                        np.testing.assert_array_equal(copied[0, 0], [0, 0, 1, 1])
            assert source.pixels[:] == original
        # Use the same operator as the file browser. A format change must
        # neither leave a doubled suffix nor modify the scene's render output.
        config = scene.render.image_settings
        keys = ("file_format", "color_depth", "color_mode", "compression", "quality",
                "tiff_codec", "exr_codec", "color_management")
        previous = tuple(getattr(config, k) for k in keys)
        bg.paint = "SOLID"
        bg.image = None
        with patch.object(ops, "graded_image", return_value=source):
            for kind, suffix in ops.EXPORT_EXTENSIONS.items():
                bg.include_output = kind not in ops.LINEAR_FORMATS
                dest = Path(folder) / (kind + ".png")
                path = dest.with_suffix(suffix)
                assert bpy.ops.crypto_color.save_as(filepath=str(dest),file_format=kind)=={"FINISHED"}, (kind,addon.panel.ui.feedback)
                assert Path(ops.last_saved)==path and path.is_file(), (kind,ops.last_saved)
                assert path == dest or not dest.exists()
                assert tuple(getattr(config, k) for k in keys)==previous
                assert source.pixels[:]==original
                saved = ops._load_display(str(path))
                assert saved.shape == (1, 3, 4)
                if kind=="OPEN_EXR":
                    np.testing.assert_array_equal(saved[0,0], [2, .25, 0, 1])
                if kind in {"PNG","TIFF"}:
                    np.testing.assert_allclose(saved[0,2],[0,0,1,1],atol=2/65535)
                    np.testing.assert_allclose(saved[0,0],baseline[0,0],atol=2/65535)
            assert not any(image.name.startswith("CryptoFiner Export") for image in bpy.data.images)
            assert ops.export_path("frame.jpg","OPEN_EXR")=="frame.exr"
            assert ops.export_path("frame.v03","JPEG")=="frame.v03.jpg"
        bpy.data.images.remove(source)
        blend = str(Path(folder) / "output.blend")
        for enabled in (True, False):
            bg = bpy.context.scene.ccb_preview
            if not enabled:
                # Old scenes have no stored RNA value for this switch.
                bg.property_unset("include_output")
            assert bpy.ops.wm.save_as_mainfile(filepath=blend) == {"FINISHED"}
            assert bpy.ops.wm.open_mainfile(filepath=blend) == {"FINISHED"}
            assert bpy.context.scene.ccb_preview.include_output == enabled
    addon.unregister()
    print("BG OUTPUT BLENDER PASS")


if __name__ == "__main__":
    if "bpy" in sys.modules:
        blender_checks()
    else:
        unittest.main()
