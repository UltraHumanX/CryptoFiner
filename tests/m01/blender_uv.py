"""Real UV pass and 14 Cryptomatte masks, timed graph edits and full rebuild parity."""
import importlib
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

import bpy
import numpy as np

root = Path(__file__).resolve().parents[2]
args = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
baseline = '--baseline' in args
if baseline:
    root = Path(args[args.index('--baseline') + 1])
sys.path.insert(0, str(root.parent))
addon = importlib.import_module(root.name)
addon.register()
grade = addon.grade
scene = bpy.context.scene
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete(use_global=False)
scene.render.engine = 'CYCLES'
scene.cycles.samples = 1
scene.cycles.use_denoising = False
scene.render.resolution_x = scene.render.resolution_y = 2000
scene.render.resolution_percentage = 100
scene.render.threads_mode = 'FIXED'
scene.render.threads = 8
scene.view_settings.view_transform = 'Standard'
layer = bpy.context.view_layer
layer.use_pass_cryptomatte_object = layer.use_pass_uv = True
layer.update_render_passes()
bpy.ops.object.camera_add(location=(0, 0, 10))
scene.camera = bpy.context.object
scene.camera.data.type = 'ORTHO'
scene.camera.data.ortho_scale = 8
settings = scene.crypto_color
settings.layer = 'CryptoObject'
grade.enter(scene)
scene.render.compositor_device = 'GPU' if '--gpu' in args else 'CPU'
addon.props.muted = True
for i in range(14):
    x, y = i % 4, i // 4
    bpy.ops.mesh.primitive_plane_add(size=1.8, location=(x*2-3, y*2-3, 0))
    obj = bpy.context.object
    obj.name = f'patch{i}'
    material = bpy.data.materials.new(obj.name)
    material.use_nodes = True
    nodes = material.node_tree.nodes
    nodes.clear()
    emission = nodes.new('ShaderNodeEmission')
    emission.inputs['Color'].default_value = (.17, .24, .33, 1)
    material.node_tree.links.new(emission.outputs[0], nodes.new('ShaderNodeOutputMaterial').inputs[0])
    obj.data.materials.append(material)
    item = settings.items.add()
    item.name = obj.name
    item.exposure = .2
    item.bbox = (x*.25, y*.25, (x+1)*.25, (y+1)*.25)
    g = item.layers.add()
    g.paint, g.enabled, g.mode, g.opacity = 'GRADIENT', True, 'NORMAL', 38
addon.props.muted = False
grade.rebuild(scene)
tree = grade.tree_of(scene)

def texture(name, offset):
    image = bpy.data.images.new(name, 16, 16, alpha=True)
    a = np.ones((16,16,4), np.float32)
    yy, xx = np.indices(a.shape[:2])
    a[:,:,0] = (xx+offset)/32
    a[:,:,1] = (yy+offset)/32
    a[:,:,2] = .25+offset/32
    a[:,:,3] = .8
    image.pixels.foreach_set(a.ravel())
    image.update()
    return image

first, second = texture('UV one', 2), texture('UV two', 12)
owner = settings.items[5]

def edit(label, fn, rebuild_expected=False):
    original = tree.nodes[grade.PREFIX+'Exposure'].as_pointer()
    t = time.perf_counter()
    with patch.object(grade, "rebuild", wraps=grade.rebuild) as rebuild:
        fn()
    ms = (time.perf_counter()-t)*1000
    preserved = tree.nodes[grade.PREFIX+'Exposure'].as_pointer() == original
    if not baseline:
        assert bool(rebuild.call_count) == rebuild_expected, (label, rebuild.call_count)
        if not rebuild_expected:
            assert preserved, label
    print('UV EDIT', label, round(ms,2), 'preserved', preserved, 'rebuilds', rebuild.call_count, flush=True)


def append(owner):
    addon.panel.ui.layer_base = ("picture",) if owner == settings else ("mask", 5)
    assert bpy.ops.crypto_color.choose(value="IMAGE", add=True) == {"FINISHED"}


def switch(paint, path=("mask", 5, "layer:1")):
    addon.panel.ui.target = (path, "paint")
    assert bpy.ops.crypto_color.choose(value=paint, add=False) == {"FINISHED"}
    assert addon.panel._owner(settings, path).paint == paint


def pixels(tmp, label):
    bpy.ops.render.render()
    path = str(Path(tmp)/(label+'.png'))
    addon.ops._save_render(bpy.data.images['Render Result'], scene, path, 'PNG16')
    image = bpy.data.images.load(path, check_existing=False)
    try:
        data = np.empty(len(image.pixels), np.float32)
        image.pixels.foreach_get(data)
        return data.reshape(2000,2000,4)
    finally:
        bpy.data.images.remove(image)


def parity(tmp, label):
    a = pixels(tmp, label+'incremental')
    grade.rebuild(scene)
    b = pixels(tmp, label+'full')
    delta = np.max(np.abs(a-b))
    assert delta <= 2/65535, (label, delta)
    print('UV PARITY', label, delta, flush=True)
    return a


with tempfile.TemporaryDirectory() as tmp:
    base = pixels(tmp, 'base')
    edit('append image to existing gradient', lambda: append(owner))
    g = owner.layers[-1]
    np.testing.assert_array_equal(parity(tmp,'empty'), base)
    edit('empty to solid', lambda: switch('SOLID'))
    edit('solid to gradient', lambda: switch('GRADIENT'))
    parity(tmp,'gradient')
    edit('gradient to solid', lambda: switch('SOLID'))
    solid = parity(tmp,'solid')
    edit('solid to empty UV', lambda: switch('IMAGE'))
    np.testing.assert_array_equal(pixels(tmp,'empty_again'), base)
    edit('first texture', lambda: setattr(g,'image',first))
    textured = parity(tmp,'first')
    if not baseline:
        original = g.image_x, g.opacity
        addon.panel._set_fill_value(settings, ("mask",5,"layer:1"),g,"image_x", 12)
        addon.panel._set_fill_value(settings, ("mask",5,"layer:1"),g,"opacity", 71)
        parity(tmp, "control edits")
        addon.panel._set_fill_value(settings, ("mask",5,"layer:1"),g,"image_x", original[0])
        addon.panel._set_fill_value(settings, ("mask",5,"layer:1"),g,"opacity", original[1])
        np.testing.assert_array_equal(pixels(tmp,"restored controls"), textured)
    assert np.max(np.abs(textured-base)) > .1
    edit('textured to solid', lambda: switch('SOLID'))
    assert g.image == first and grade.PREFIX+'Map Layer 5 1' not in tree.nodes
    np.testing.assert_array_equal(pixels(tmp,'solid_again'), solid)
    edit('solid to textured', lambda: switch('IMAGE'))
    np.testing.assert_array_equal(pixels(tmp,'textured_again'), textured)
    edit('replace texture', lambda: setattr(g,'image',second))
    replacement = parity(tmp,'replace')
    assert np.max(np.abs(replacement-textured)) > .1
    edit('append global empty', lambda: append(settings))
    edit('first global texture', lambda: setattr(settings.layers[-1],'image',first))
    picture = ("picture", "layer:0")
    edit('global to gradient', lambda: switch('GRADIENT',picture))
    edit('global to UV', lambda: switch('IMAGE',picture))
    parity(tmp,'global')
    edit('clear texture', lambda: setattr(g,'image',None))
    cleared = pixels(tmp, 'clear_incremental')
    edit('reselect texture', lambda: setattr(g,'image',second))
    parity(tmp,'reselect')
    edit('clear again', lambda: setattr(g,'image',None))
    grade.rebuild(scene)
    np.testing.assert_allclose(pixels(tmp, 'clear_full'), cleared, atol=2/65535, rtol=0)
    edit('reselect after rebuild', lambda: setattr(g,'image',second))
    # Stack mode changes, damaged UV chains and unavailable passes fall back.
    edit('isolated mode', lambda: setattr(owner,'stack_mode','MULTIPLY'), True)
    parity(tmp,'isolated')
    tree.nodes.remove(tree.nodes[grade.PREFIX+'UV row0 Layer 5 1'])
    edit('damaged UV chain', lambda: setattr(g,'image',first), True)
    parity(tmp,'repaired_uv')
    layer.use_pass_uv = False
    layer.update_render_passes()
    edit('UV unavailable', lambda: setattr(g,'image',second), True)
    parity(tmp,'missing_uv')
addon.unregister()
print('M01 UV PASS')
