"""Verify real Cycles radiance and transmission from a small multilayer render."""
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

import bpy
import numpy as np

root = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
sys.path.insert(0, str(root.parent))
exr = importlib.import_module(root.name + ".exr")
scene = bpy.context.scene
scene.render.engine = 'CYCLES'
scene.render.resolution_x = 128
scene.render.resolution_y = 96
scene.render.resolution_percentage = 100
scene.render.film_transparent = True
scene.cycles.samples = 4
scene.cycles.use_denoising = False
layer = bpy.context.view_layer
layer.name = "CF.Beauty"
fmt = scene.render.image_settings
fmt.media_type = "MULTI_LAYER_IMAGE"
fmt.file_format = "OPEN_EXR_MULTILAYER"
fmt.color_depth = "32"
fmt.exr_codec = "ZIP"
bpy.ops.mesh.primitive_uv_sphere_add(radius=.6, location=(1.8, 0, .35))
mat = bpy.data.materials.new("Emitter")
mat.use_nodes = True
nodes = mat.node_tree.nodes
nodes.clear()
emit = nodes.new("ShaderNodeEmission")
emit.inputs["Color"].default_value = (.25, .6, 1, 1)
emit.inputs["Strength"].default_value = 5
mat.node_tree.links.new(emit.outputs[0], nodes.new("ShaderNodeOutputMaterial").inputs[0])
bpy.context.object.data.materials.append(mat)

# A single glass plane sees the world directly and the lit cube through it.
bpy.ops.mesh.primitive_plane_add(size=3, location=(-.25, -1.6, 1.))
pane = bpy.context.object
pane.rotation_euler = (scene.camera.location-pane.location).to_track_quat("Z", "Y").to_euler()
glass = bpy.data.materials.new("Glass")
glass.use_nodes = True
nodes = glass.node_tree.nodes
nodes.clear()
bsdf = nodes.new("ShaderNodeBsdfGlass")
bsdf.inputs["Color"].default_value = (.86, .94, .98, 1.)
bsdf.inputs["Roughness"].default_value = .1
glass.node_tree.links.new(bsdf.outputs[0], nodes.new("ShaderNodeOutputMaterial").inputs[0])
pane.data.materials.append(glass)


def inspect(path):
    header, reference = exr.read_channels(path)
    prefix = layer.name + "."
    names = {name[len(prefix):].rsplit(".", 1)[0] for name in reference if name.startswith(prefix)}
    groups = sorted(name for name in names if name != "Combined" and
                    all(prefix + name + "." + c in reference for c in "RGB"))
    print("CHANNELS", scene.render.engine, groups, flush=True)
    assert scene.render.engine == "CYCLES"
    assert "Emission" in groups and "Glossy Indirect" in groups
    cache = exr.PassCache()
    start = time.perf_counter()
    snapshot = cache.read(path, layer.name, groups)
    cold = time.perf_counter()-start
    with patch.object(exr, "read_file", side_effect=AssertionError("Cache miss")):
        start = time.perf_counter()
        for _ in range(50):
            assert cache.read(path, layer.name, reversed(groups)) is snapshot
        warm = (time.perf_counter()-start)/50
    assert snapshot.data_window == snapshot.display_window == (0,0,127,95)
    assert max(map(np.max, snapshot.passes["Emission"])) > 1
    assert np.min(snapshot.combined[3]) == 0
    assert np.max(snapshot.combined[3]) == 1
    for name, planes in [("Combined", snapshot.combined), *snapshot.passes.items()]:
        for c, plane in zip("RGBA" if name == "Combined" else "RGB", planes, strict=True):
            expected = reference[prefix + name + "." + c]
            assert not plane.flags.writeable and plane.dtype == expected.dtype
            assert np.array_equal(plane.view(np.uint32), expected.view(np.uint32))
    mixer = importlib.import_module(root.name + ".light_mix").Mixer(snapshot)
    transmission = {}
    for kind in ("Direct", "Indirect"):
        key = "transmission_" + kind.lower()
        light = np.stack(snapshot.passes["Transmission " + kind], axis=2)[::-1]
        color = np.stack(snapshot.passes["Transmission Color"], axis=2)[::-1]
        term = light.astype(np.float64) * color
        transmission[key] = int(np.count_nonzero(term.any(axis=2)))
        assert transmission[key], (kind, transmission)
        mixed = mixer.render({key: (.5, 1., 1.25)})
        expected = mixer.base[..., :3].astype(np.float64) + term * (-.5, 0., .25)
        np.testing.assert_array_equal(mixed[..., :3], expected.astype(np.float32))
        assert np.array_equal(mixed[...,3], mixer.base[...,3])
    return dict(groups=groups, transmission=transmission, cold_ms=round(1000*cold, 4), hit_ms=round(1000*warm, 4),
                window=snapshot.data_window, multipart=header["multipart"])


for key in ("diffuse_direct", "diffuse_indirect", "diffuse_color", "glossy_direct",
            "glossy_indirect", "glossy_color", "transmission_direct", "transmission_indirect",
            "transmission_color", "emit", "environment", "ambient_occlusion"):
    setattr(layer, "use_pass_" + key, True)
layer.update_render_passes()
with tempfile.TemporaryDirectory() as folder:
    path = Path(folder) / "cycles.exr"
    assert bpy.ops.render.render() == {"FINISHED"}
    bpy.data.images["Render Result"].save_render(str(path), scene=scene)
    report = inspect(path)
report.update(engine=scene.render.engine, blender=bpy.app.version_string)
print("PASS", report, flush=True)
if os.getenv("CF_LIGHT_REPORT"):
    Path(os.environ["CF_LIGHT_REPORT"]).write_text(json.dumps({"light": report}), encoding="utf-8")
