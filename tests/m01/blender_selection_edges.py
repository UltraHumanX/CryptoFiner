"""Run in isolated factory Blender with --background --python-exit-code 1."""
import importlib
from pathlib import Path
import sys
import tempfile

import bpy
import numpy as np


def edge_samples():
    alpha = np.array([[0., 1.e-7, 1.e-6, 2.e-6, .25, .75, 1., 1.]], np.float32)
    source = (2.25, .25, .0625)
    target = (.5, 0., 1.)
    albedo = alpha[..., None] * np.array(source, np.float32)
    albedo[0, :3] = source  # Residual color below the alpha cutoff.
    albedo[0, -2, 1] = .2401  # Within tolerance, but subtracting .25 must stop at zero.
    albedo[0, -1] = (1.25, .625, .28125)  # Opaque mixture, outside tolerance.
    delta = np.zeros_like(albedo)
    delta[0, 3:7] = alpha[0, 3:7, None] * np.array(target) - albedo[0, 3:7]
    return alpha, albedo, (source, target, .02, .0001, 1.), delta


def check_cycles(scene, folder, addon):
    # The upper part of the foreground plane meets transparent film. The lower
    # part meets a second opaque diffuse surface. Both cross the same column.
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    bpy.ops.object.camera_add(location=(0, 0, 5))
    scene.camera = bpy.context.object
    scene.camera.data.type = "ORTHO"
    scene.camera.data.ortho_scale = 4
    for name, location, rgb in (("Front", (-1.97, 0., 0.), (.75, .25, 0.)),
                                ("Back", (0., -2., -1.), (0., .25, .75))):
        bpy.ops.mesh.primitive_plane_add(size=4, location=location)
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        nodes = mat.node_tree.nodes
        nodes.clear()
        bsdf = nodes.new("ShaderNodeBsdfDiffuse")
        bsdf.inputs["Color"].default_value = (*rgb, 1.)
        mat.node_tree.links.new(bsdf.outputs[0], nodes.new("ShaderNodeOutputMaterial").inputs[0])
        bpy.context.object.data.materials.append(mat)
    layer = scene.view_layers[0]
    layer.use_pass_diffuse_color = True
    layer.update_render_passes()
    fmt = scene.render.image_settings
    fmt.media_type = "MULTI_LAYER_IMAGE"
    fmt.file_format = "OPEN_EXR_MULTILAYER"
    fmt.color_depth = "32"
    bpy.ops.render.render()
    path = folder / "diffuse.exr"
    bpy.data.images["Render Result"].save_render(str(path), scene=scene)
    snapshot = importlib.import_module(addon.__name__ + ".exr").PassCache().read(
        path, layer.name, ["Diffuse Color"])
    alpha = snapshot.combined[3]
    raw = np.stack(snapshot.passes["Diffuse Color"], axis=-1)
    film = (alpha > .1) & (alpha < .9)
    film[28:] = False
    mixed = (alpha == 1.) & (raw[..., 0] > .05) & (raw[..., 2] > .05)
    mixed[:36] = False
    assert film.any() and mixed.any(), (film.sum(), mixed.sum())
    colors = importlib.import_module(addon.__name__ + ".selection_colors")
    keys = colors.straighten(raw.copy(), alpha)
    np.testing.assert_allclose(keys[film], np.broadcast_to((.75, .25, 0.), keys[film].shape),
                               atol=2.e-6, rtol=0.)
    np.testing.assert_array_equal(keys[mixed], raw[mixed])
    np.testing.assert_allclose(keys[mixed].sum(axis=1), 1., atol=2.e-6, rtol=0.)
    print("Cycles film and mixed samples", film.sum(), mixed.sum(), flush=True)


def check_compositor(scene, folder, grade):
    grade.enter(scene)
    scene.render.compositor_device = "GPU" if "--gpu" in sys.argv else "CPU"
    scene.render.compositor_precision = "FULL"
    scene.cycles.samples = 1
    fmt = scene.render.image_settings
    fmt.media_type = "IMAGE"
    fmt.file_format = "OPEN_EXR"
    fmt.color_depth = "32"
    tree = grade.tree_of(scene)
    output = next(n for n in tree.nodes if n.type == "GROUP_OUTPUT")
    root, mix = (tree.nodes.new("CompositorNodeGroup") for _ in range(2))
    root.node_tree, mix.node_tree = grade._selection_groups()
    alpha, albedo, rule, delta = edge_samples()
    for name, values in (("Alpha", alpha[..., None]), ("Albedo", albedo)):
        image = bpy.data.images.new(name, width=64, height=64, float_buffer=True)
        pixels = np.ones((64, 64, 4), np.float32)
        pixels[..., :3] = np.repeat(values, 8, axis=1)
        image.pixels.foreach_set(pixels.ravel())
        image.update()
        node = tree.nodes.new("CompositorNodeImage")
        node.image = image
        tree.links.new(node.outputs["Image"], root.inputs[name])
    for socket in root.outputs:
        tree.links.new(socket, mix.inputs[socket.name])
    source, target, tol, soft, amount = rule
    mix.inputs["Source"].default_value = np.sqrt(source)
    mix.inputs["Delta"].default_value = (np.array(target) - source) / max(source)
    mix.inputs["Range"].default_value = tol + soft
    mix.inputs["Softness"].default_value = soft
    mix.inputs["Amount"].default_value = amount
    tree.links.new(mix.outputs[0], output.inputs[0])
    bpy.ops.render.render()
    path = str(folder / "delta.exr")
    bpy.data.images["Render Result"].save_render(path, scene=scene)
    result = bpy.data.images.load(path, check_existing=False)
    actual = np.empty((64, 64, 4), np.float32)
    result.pixels.foreach_get(actual.ravel())
    np.testing.assert_allclose(actual[32, 4::8, :3], delta[0], atol=2.e-7, rtol=0.)
    print("Selection compositor edges PASS", scene.render.compositor_device, flush=True)


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root.parent))
    addon = importlib.import_module(root.name)
    addon.register()
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.render.film_transparent = True
    scene.render.resolution_x = scene.render.resolution_y = 64
    scene.render.resolution_percentage = 100
    scene.cycles.samples = 32
    scene.cycles.use_adaptive_sampling = False
    scene.cycles.use_denoising = False
    with tempfile.TemporaryDirectory() as tmp:
        check_cycles(scene, Path(tmp), addon)
        check_compositor(scene, Path(tmp), addon.grade)
    addon.unregister()
