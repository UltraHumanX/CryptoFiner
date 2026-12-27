"""Cycles catcher factors over a known plate, with no indirect light or denoising."""
import importlib
import json
import math
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

import bpy
import numpy as np

root = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
sys.path.insert(0, str(root.parent))
exr = importlib.import_module(root.name + ".exr")

bpy.ops.wm.read_factory_settings(use_empty=True)
crypto = importlib.import_module(root.name + ".crypto")
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = 8
scene.cycles.seed = 7
scene.cycles.use_adaptive_sampling = False
scene.cycles.use_denoising = False
scene.cycles.max_bounces = 0
scene.render.resolution_x = 96
scene.render.resolution_y = 64
scene.render.resolution_percentage = 100
scene.render.film_transparent = True
fmt = scene.render.image_settings
fmt.media_type = "MULTI_LAYER_IMAGE"
fmt.file_format = "OPEN_EXR_MULTILAYER"
fmt.color_depth = "32"
fmt.exr_codec = "ZIP"
layer = bpy.context.view_layer
layer.name = "Plate"
layer.use_pass_cryptomatte_object = True
layer.pass_cryptomatte_depth = 4
ops = importlib.import_module(root.name + ".ops")
output = importlib.import_module(root.name + ".output")
for prop in ops._LIGHT_FLAGS.values():
    setattr(layer, prop, True)

bpy.ops.object.camera_add(location=(0, 0, 6))
scene.camera = bpy.context.object
scene.camera.data.type = "ORTHO"
scene.camera.data.ortho_scale = 6
bpy.ops.object.light_add(type="SUN", rotation=(0, -math.pi / 4, 0))
sun = bpy.context.object.data
sun.angle = 0
sun.energy = 4
bpy.ops.mesh.primitive_plane_add(size=3.8)
bpy.context.object.name = "Receiver"
bpy.context.object.is_shadow_catcher = True
bpy.ops.mesh.primitive_cube_add(size=1, location=(-.6, 0, .5))


def render(path, enabled):
    layer.cycles.use_pass_shadow_catcher = enabled
    layer.update_render_passes()
    assert bpy.ops.render.render() == {"FINISHED"}
    bpy.data.images["Render Result"].save_render(str(path), scene=scene)
    header, channels = exr.read_channels(path)
    assert all(dtype == 2 for _, dtype, _, _ in header["channels"])
    return header, channels


def planes(channels, name, components):
    return np.stack([channels[f"Plate.{name}.{c}"] for c in components], axis=-1)


with tempfile.TemporaryDirectory() as folder:
    header, on = render(Path(folder) / "on.exr", True)
    args = Path(folder) / "on.exr", "CryptoObject", [], 1, layer.name
    _, session = ops._decode_render(args, (), True, [])
    assert session and session.shadow and not session.transmission
    _, off = render(Path(folder) / "off.exr", False)
    _, disabled = ops._decode_render((Path(folder) / "off.exr", *args[1:]), (), True, [])
    assert disabled is not None and disabled.shadow is None

catcher = {f"Plate.Shadow Catcher.{c}" for c in "RGB"}
assert on.keys() - off.keys() == catcher and not catcher.intersection(off)
factor = planes(on, "Shadow Catcher", "RGB")
combined = planes(on, "Combined", "RGBA")
approx = planes(off, "Combined", "RGBA")
alpha = combined[..., 3]
shadow = (alpha == 0) & (factor.max(axis=-1) < .1)
assert shadow.sum() > 100 and np.any((alpha > 0) & (alpha < 1))
assert np.all(factor[:, :8] == 1)  # Outside the finite receiver.
assert np.all(combined[shadow] == 0) and np.all(approx[shadow, 3] > .89)
assert np.all(approx[..., :3] == combined[..., :3])

# The receiver owns these camera-visible pixels, not the object casting the shadow.
manifest = crypto.manifest_for(header, "Plate.CryptoObject")
ids = np.unique(on["Plate.CryptoObject00.r"][shadow].view(np.uint32))
assert [manifest[int(i)] for i in ids] == ["Receiver"]
assert np.all(on["Plate.CryptoObject00.g"][shadow] == 1)

# Cycles' disabled-pass approximation uses an achromatic shadow in alpha.
# It agrees with multiplication here because the lighting is neutral. This
# does not establish equivalence for colored bounce light or denoised passes.
plate = np.array([.125, .5, 2], dtype=np.float32)
over = combined[..., :3] + (1 - alpha[..., None]) * (plate * factor)
reference = approx[..., :3] + (1 - approx[..., 3:]) * plate
np.testing.assert_allclose(over, reference, rtol=0, atol=1e-6)
# The existing BG Override composites display RGB on a linearised plate.
# Use the actual Cycles factor at three strengths, leaving foreground intact.
bg = SimpleNamespace(id_data=scene, paint="SOLID", color_a=(.35,.65,.85))
for strength in (0., 50., 100.):
    bg.shadow_strength = strength
    rgba = combined.copy()
    rgba[..., :3] = .25
    with patch.object(ops, "lighting_for", return_value=session):
        output.composite(rgba, bg)
    weight = 1. + (factor - 1.) * (strength * .01)
    painted = np.asarray(bg.color_a, np.float32)**2.2 * weight
    expected = (.25**2.2 * alpha[...,None] + painted * (1.-alpha[...,None]))**(1/2.2)
    np.testing.assert_allclose(rgba[..., :3], expected, atol=1e-6, rtol=0.)
    assert np.all(rgba[...,3] == 1.)
report = dict(blender=bpy.app.version_string, channels=sorted(catcher),
              shadow_pixels=int(shadow.sum()), factor_min=float(factor.min()),
              factor_max=float(factor.max()), shadow_owner=manifest[int(ids[0])],
              max_plate_error=float(np.max(np.abs(over - reference))))
print("PASS", report, flush=True)
if os.getenv("CF_SHADOW_REPORT"):
    Path(os.environ["CF_SHADOW_REPORT"]).write_text(
        json.dumps({"shadow_catcher": report}), encoding="utf-8")
