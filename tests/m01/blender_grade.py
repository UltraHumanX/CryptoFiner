"""M01 pixel regressions, executed by Blender with --background --factory-startup."""
import importlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

import bpy
import numpy as np

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root.parent))
addon = importlib.import_module(root.name)
grade = addon.grade
addon.register()
scene = bpy.context.scene
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete(use_global=False)
scene.render.engine = 'CYCLES'
scene.cycles.samples = 1
scene.cycles.use_denoising = False
scene.render.resolution_x = 96
scene.render.resolution_y = 32
scene.render.resolution_percentage = 100
scene.render.threads_mode = 'FIXED'
scene.render.threads = 4
scene.world.color = (0, 0, 0)
bpy.ops.object.camera_add(location=(0, 0, 5))
scene.camera = bpy.context.object
scene.camera.data.type = 'ORTHO'
scene.camera.data.ortho_scale = 6
colors = np.array([[.25, .20, .15], [.60, .12, .02], [.22, .22, .22]])
for i, color in enumerate(colors):
    bpy.ops.mesh.primitive_plane_add(size=2, location=(2*(i-1), 0, 0))
    obj = bpy.context.object
    obj.name = f'patch{i}'
    mat = bpy.data.materials.new(obj.name)
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    nodes.clear()
    emission = nodes.new('ShaderNodeEmission')
    emission.inputs['Color'].default_value = (*color, 1)
    mat.node_tree.links.new(emission.outputs[0], nodes.new('ShaderNodeOutputMaterial').inputs[0])
    obj.data.materials.append(mat)
scene.view_layers[0].use_pass_cryptomatte_object = True
scene.view_settings.view_transform = 'Standard'
settings = scene.crypto_color
settings.layer = 'CryptoObject'
grade.enter(scene)
scene.render.compositor_device = 'GPU' if '--gpu' in sys.argv else 'CPU'
item = settings.items.add()
item.name = 'patch0'
item.typical = colors[0]
grade.rebuild(scene)


def pixels(tmp, label):
    bpy.ops.render.render()
    path = str(Path(tmp) / (label + '.png'))
    addon.ops._save_render(bpy.data.images['Render Result'], scene, path, 'PNG16')
    img = bpy.data.images.load(path, check_existing=False)
    try:
        data = np.empty(len(img.pixels), np.float32)
        img.pixels.foreach_get(data)
        return data.reshape(32, 96, 4)
    finally:
        bpy.data.images.remove(img)


def centers(p):
    return p[16, [16, 48, 80], :3]


def delta(a, b):
    return float(np.max(np.abs(a-b)))


def check_light_splice():
    # Exercise the actual Blender sockets independently of EXR/session setup.
    # Use Combined for both factors and reuse the fixture's single matte.
    tree = grade.tree_of(scene)
    render, _ = grade._base_nodes(tree)
    first = (0, "diffuse_direct", (.25, .5, .75))
    second = (1, "diffuse_direct", (-.5, 0., .5))
    label = grade._LIGHT + "1 diffuse_direct "

    def apply(*edits):
        nodes = {n.name: n for n in tree.nodes}
        nodes[grade.PREFIX + "Factor 1"] = nodes[grade.PREFIX + "Factor 0"]
        with patch.object(grade, "light_edits", return_value=edits):
            grade._sync_lighting(tree, nodes, render, settings)

    with patch.object(addon.ops, "lighting_for", return_value=object()), \
            patch.dict(grade.LIGHT_PASSES, diffuse_direct=("Image", "Image")):
        with patch.object(grade, "light_edits", return_value=(first,)), \
                patch.object(grade, "sync", side_effect=AssertionError("full sync on light release")):
            grade._apply_edit(scene, ("light",))
            assert grade._LIGHT + "0 diffuse_direct weight" in tree.nodes
        grade._apply_edit(scene, ("light",))
        assert not any(n.name.startswith(grade._LIGHT) for n in tree.nodes)
        # A complete object bypass retains the chain but no pixel passes
        # through it. Resolve sockets anew, as after restoring a saved graph.
        item = SimpleNamespace(enabled=True, light_enabled=True, selections=[])
        for key in grade.LIGHT_PASSES:
            setattr(item, "light_" + key, 100.)
            setattr(item, "light_color_" + key, (1.,) * 3)
        item.light_diffuse_direct = 125.
        single = SimpleNamespace(id_data=scene, light_pass=True, glare=False, items=[item])
        prefix = grade._LIGHT + "0 diffuse_direct "

        def update():
            grade._sync_lighting(tree, {n.name: n for n in tree.nodes}, render, single)
            return tree.nodes[grade.PREFIX + "Straight"].inputs[0].links[0].from_socket

        update()
        tree.nodes[prefix + "add"]["kept"] = True
        item.light_enabled = False
        assert update() == grade._source(tree, render)
        assert tree.nodes[grade.PREFIX + "Glare"].inputs["Image"].links[0].from_socket == grade._source(tree, render)
        assert tree.nodes[prefix + "add"].get("kept")
        item.light_diffuse_direct = 150.
        item.light_enabled = True
        assert update() == grade._mix_sockets(tree.nodes[prefix + "add"])[2]
        assert tree.nodes[prefix + "add"].get("kept")
        assert tuple(tree.nodes[prefix + "weight"].inputs[1].default_value) == (.5,) * 3
        item.light_enabled = False
        assert update() == grade._source(tree, render)
        item.light_diffuse_direct = 100.
        assert update() == grade._source(tree, render)
        assert not tree.get("cf_light_stack") and not any(n.name.startswith(grade._LIGHT) for n in tree.nodes)
        item.light_enabled = True
        item.light_diffuse_direct = 125.
        update()
        tree.pop("cf_light_stack", None)
        item.light_diffuse_direct = 100.
        assert update() == grade._source(tree, render)
        assert not any(n.name.startswith(grade._LIGHT) for n in tree.nodes)
        apply(second)
        tree.nodes[label + "add"]["kept"] = True
        apply(first, second)
        assert tree.nodes[label + "add"].get("kept")
        weight = tree.nodes[label + "weight"]
        assert weight.inputs[0].links[0].from_node.name == grade._LIGHT + "0 diffuse_direct color"
        assert label + "color" not in tree.nodes
        apply(second)
        assert tree.nodes[label + "add"].get("kept")
        assert weight.inputs[0].links[0].from_node == tree.nodes[label + "color"]
        assert grade._mix_sockets(tree.nodes[label + "add"])[0].links[0].from_socket == grade._source(tree, render)
        rule = SimpleNamespace(source_color=tuple(colors[0]), replacement=(.9, .8, .2),
                               tolerance=5, softness=10, strength=100,
                               hue_shift=0, chroma=0, lightness=0)
        obj = SimpleNamespace(enabled=True, light_enabled=False, selections=[rule])
        masks = SimpleNamespace(light_pass=True, items=[obj, obj])
        both = grade.light_edits(masks)
        assert [(i, key) for i, key, _ in both] == [(0, "selection"), (1, "selection")]
        masks.compare = True
        assert grade.light_edits(masks) == both
        with patch.dict(grade.LIGHT_PASSES, diffuse_indirect=("Image", "Image")):
            apply(*both, second)
            root = tree.nodes[grade._LIGHT + "selection root"]
            root["shared"] = True
            apply(both[1], second)
            assert tree.nodes[grade._LIGHT + "selection root"].get("shared")
            assert tree.nodes[label + "add"].get("kept")
            assert grade._LIGHT + "0 selection add" not in tree.nodes
        apply()
        assert not any(n.name.startswith(grade._LIGHT) for n in tree.nodes)
        assert tree.nodes[grade.PREFIX + "Straight"].inputs[0].links[0].from_socket == grade._source(tree, render)


def check_selection_colors(tmp, base):
    # Substitute the known emission patches for all three diffuse inputs.
    # A half-strength second rule must blend from the first rule's delta.
    tree = grade.tree_of(scene)
    render, _ = grade._base_nodes(tree)
    label = grade._LIGHT + "0 selection "
    direct, indirect = (.5, .25, 1.), (.25, .75, .5)
    a = colors[0]
    source = (.36, .20, .15)
    first = (source, (.18, .38, .06), .05, .1, .8)
    second = (tuple(a), (.5, .1, .3), .05, .1, .5)

    def apply(*rules):
        edits = ((0, "selection", (direct, indirect, rules)),) if rules else ()
        with patch.object(grade, "light_edits", return_value=edits):
            grade._sync_lighting(tree, {n.name: n for n in tree.nodes}, render, settings)

    with patch.object(addon.ops, "lighting_for", return_value=object()), \
            patch.dict(grade.LIGHT_PASSES, diffuse_direct=("Image", "Image"),
                       diffuse_indirect=("Image", "Image")):
        apply(first)
        tree.nodes[label + "0 mix"]["kept"] = True
        apply(first, second)
        assert tree.nodes[label + "0 mix"].get("kept")
        expected = colors.copy()
        # sqrt(.36)-sqrt(.25) = .1, halfway through the feather.
        delta1 = (np.array(first[1]) - source) * (.25 / .36) * .4
        expected[0] += .5 * (delta1 + second[1] - a) * a * np.add(direct, indirect)
        measured = pixels(tmp, "selection")
        np.testing.assert_allclose(centers(measured), expected, atol=4e-5)
        np.testing.assert_array_equal(measured[:, :, 3], base[:, :, 3])
        writes = grade._writes
        apply(first, second)
        assert grade._writes == writes
        apply(first, (*second[:-1], 0.))
        assert grade._writes == writes + 1
        expected[0] = a + delta1 * a * np.add(direct, indirect)
        np.testing.assert_allclose(centers(pixels(tmp, "selection_update")), expected, atol=4e-5)
        apply(first)
        assert label + "1 mix" not in tree.nodes
        apply()
        assert not any(n.name.startswith(grade._LIGHT) for n in tree.nodes)
        np.testing.assert_array_equal(pixels(tmp, "selection_reset"), base)


check_light_splice()
with tempfile.TemporaryDirectory() as tmp:
    base = pixels(tmp, 'base')
    np.testing.assert_allclose(centers(base), colors, atol=3e-5)
    print('BASE', centers(base), flush=True)
    check_selection_colors(tmp, base)
    # Append two batches to an empty and then populated stack. Compare each
    # incremental graph to a complete rebuild without losing the user nodes.
    for owner in (settings, item):
        for batch in range(2):
            anchor = grade.tree_of(scene).nodes[grade.PREFIX + "Curves"].as_pointer()
            for paint in ("SOLID", "GRADIENT"):
                g = owner.layers.add()
                g.paint, g.enabled, g.opacity = paint, True, 43
                g.color_a, g.color_b = (.1,.9,.3), (.85,.24,.68)
                g.angle = 40 + batch*75
            grade.sync(scene)
            assert grade.tree_of(scene).nodes[grade.PREFIX + "Curves"].as_pointer() == anchor
            fast = pixels(tmp, "append")
            assert delta(fast, base) > .01
            grade.rebuild(scene)
            np.testing.assert_array_equal(fast, pixels(tmp, "rebuild"))
        owner.layers.clear()
        grade.rebuild(scene)
    np.testing.assert_array_equal(base, pixels(tmp, "reset_stack"))
    assert not settings.vignette_enabled
    settings.vignette = -60
    assert settings.vignette_enabled  # Legacy scene without a stored switch.
    settings.vignette_size = 30
    hard_soft = (10, 90)
    frames = []
    yy, xx = np.indices(base.shape[:2])
    edge = 2*np.hypot((xx+.5)/96-.5, (yy+.5)/32-.5)
    for softness in hard_soft:
        settings.vignette_soft = softness
        result = pixels(tmp, f'feather{softness}')
        t = np.clip((edge-.30)/(.01*softness), 0, 1)
        expected = base[:, :, :3]*(1-.6*(t*t*(3-2*t)))[:, :, None]
        # Avoid noisy geometry seams between the three patches.
        np.testing.assert_allclose(result[16, [16,48,80], :3],
                                   expected[16, [16,48,80]], atol=2e-2)
        frames.append(result)
    print('FEATHER', delta(*frames), flush=True)
    assert delta(*frames) > .1
    with patch.object(grade, "rebuild", wraps=grade.rebuild) as rebuild:
        settings.vignette_enabled = False
        assert not addon.presets._look_values(settings)["vignette_enabled"]
        np.testing.assert_array_equal(base, pixels(tmp, "vignette_off"))
        assert (settings.vignette, settings.vignette_size, settings.vignette_soft) == (-60, 30, 90)
        settings.vignette_enabled = True
        np.testing.assert_array_equal(frames[-1], pixels(tmp, "vignette_on"))
        rebuild.assert_not_called()
    settings.vignette_enabled = False
    with patch.object(addon.presets, "path_of", return_value=str(Path(tmp) / "vignette.json")) as path_of:
        for values, expected in (({"vignette": -60}, True),
                                 ({"vignette": -60, "vignette_enabled": False}, False)):
            addon.presets._write(path_of.return_value, values)
            assert bpy.ops.crypto_color.apply_preset(kind="LOOK", name="vignette") == {"FINISHED"}
            assert settings.vignette_enabled == expected
    print("VIGNETTE SWITCH PASS", flush=True)
    settings.vignette = 0
    # Legacy values are preserved but never update the graph. Old look and recipe
    # fields are accepted without being emitted in newly saved presets.
    settings.g_vibrance = 80
    item.vibrance = -80
    assert 'g_vibrance' not in addon.presets._look_values(settings)
    assert 'vibrance' not in addon.presets._recipe_values(item)
    for kind, values in (("LOOK", {"g_vibrance": -20, "g_exposure": .5}),
                         ("RECIPE", {"vibrance": 20, "exposure": .25})):
        path = str(Path(tmp) / (kind + '.json'))
        addon.presets._write(path, values)
        original = addon.presets.path_of
        addon.presets.path_of = lambda *_: path
        try:
            assert bpy.ops.crypto_color.apply_preset(kind=kind, name='legacy') == {'FINISHED'}
        finally:
            addon.presets.path_of = original
    assert settings.g_vibrance == 80 and item.vibrance == -80
    assert settings.g_exposure == .5 and item.exposure == .25
    settings.g_exposure = item.exposure = 0
    assert delta(base, pixels(tmp, 'legacy_values')) < 4e-5

    # Simulate the old connected global/object compositor chain and reload
    # the project to exercise the actual load handler migration.
    tree = grade.tree_of(scene)
    hue = tree.nodes[grade.PREFIX + 'Hue'].outputs[0]
    vignette = tree.nodes[grade.PREFIX + 'Vignette'].inputs['Image']
    previous = hue
    for name in ('Vibrance', 'Vibrance 0'):
        old = tree.nodes.new('CompositorNodeExposure')
        old.name = grade.PREFIX + name
        old.inputs['Exposure'].default_value = .5
        tree.links.new(previous, old.inputs['Image'])
        previous = old.outputs[0]
    tree.links.new(previous, vignette)
    assert delta(base, pixels(tmp, 'legacy_connected')) > .05
    settings.vignette = -60
    old_file = str(Path(tmp) / 'legacy.blend')
    bpy.ops.wm.save_as_mainfile(filepath=old_file)
    bpy.ops.wm.open_mainfile(filepath=old_file)
    scene = bpy.context.scene
    settings = scene.crypto_color
    item = settings.items['patch0']
    assert not settings.vignette_enabled and settings.vignette == -60
    assert settings.g_vibrance == 80 and item.vibrance == -80
    assert not any(n.name.startswith(grade.PREFIX + 'Vibrance') for n in grade.tree_of(scene).nodes)
    assert delta(base, pixels(tmp, 'legacy_migrated')) < 4e-5
    print('LEGACY VIBRANCE BYPASS PASS', flush=True)
    settings.vignette = 0
    settings.vignette_enabled = True
    controls = {
        'g_exposure': 0.5, 'g_contrast': 35, 'g_brightness': 35,
        'g_gamma': 1.4, 'g_offset': .06, 'g_highlights': 35,
        'g_shadows': 35, 'g_whites': 35, 'g_blacks': 35,
        'g_temperature': 40, 'g_tint': 40, 'g_hue': .15,
        'g_saturation': .4, 'level_black': 12, 'level_white': 85,
        'level_middle': 1.4, 'grain': 40, 'vignette': -50,
    }
    controls_local = {'exposure': .5, 'highlights': 35, 'shadows': 35,
                      'hue': .15, 'saturation': .4, 'contrast': 35,
                      'temperature': 40, 'tint': 40, 'level_black': 12,
                      'level_white': 85, 'level_middle': 1.4}
    for owner, values in ((settings, controls), (item, controls_local)):
        for key, value in values.items():
            default = owner.bl_rna.properties[key].default
            setattr(owner, key, value)
            result = pixels(tmp, key)
            change = delta(base, result)
            print('CONTROL', key, change, centers(result), flush=True)
            assert change > 1e-4, key
            setattr(owner, key, default)
            restored = pixels(tmp, key+'_neutral')
            assert delta(base, restored) < 4e-5, key
    # Local curves are editable at neutral. Check the same log transform as
    # Global at full coverage and one feathered mix of the complete adjustment.
    local = grade.curve_node(scene, 0)
    assert local.mute and grade.curve_is_flat(local) and not grade._tones_in_use(settings)
    points = grade._curve_points(local)
    points[3].insert(1, (.5, .62, "AUTO"))
    stored = json.dumps(points)
    assert grade._tones_in_use(settings, curve_override=stored, index=0)
    with patch.object(grade, "sync", wraps=grade.sync) as full:
        grade.set_curve(scene, stored, index=0)
        full.assert_not_called()
    edited = pixels(tmp, "object_curve_only")
    grade.sync(scene)
    np.testing.assert_array_equal(edited, pixels(tmp, "object_curve_full_sync"))
    assert delta(base, edited) > .001
    grade.set_curve(scene, "", index=0)
    assert local.mute and not grade._tones_in_use(settings)
    np.testing.assert_array_equal(base, pixels(tmp, "object_curve_removed"))
    grade.set_curve(scene, stored, index=0)
    assert not grade._tones_in_use(settings, curve_override="", index=0)
    assert grade.curve_is_flat(grade.curve_node(scene))
    item.feather = 0
    item.level_middle = 1.15
    sharp = pixels(tmp, "object_levels")
    assert delta(centers(sharp)[0], colors[0]) > .01
    np.testing.assert_allclose(centers(sharp)[1:], colors[1:], atol=4e-5)
    item.feather = 8
    assert delta(sharp, pixels(tmp, "object_levels_feather")) > .001
    item.feather = 0
    grade.rebuild(scene)
    assert item.curves == stored and grade._curve_points(grade.curve_node(scene, 0)) == points
    np.testing.assert_array_equal(sharp, pixels(tmp, "object_levels_rebuilt"))
    # Revision 16 could be saved showing Original. Recover the edits on load
    # without removing an unrelated artist node in the same compositor.
    tree = grade.tree_of(scene)
    artist = tree.nodes.new("ShaderNodeValue")
    artist.name = "Artist value"
    artist.outputs[0].default_value = .375
    gamma = tree.nodes[grade.PREFIX + "Scene Gamma"]
    exposure = tree.nodes[grade.PREFIX + "Scene Exposure"]
    before = grade._view_node(tree, "Before", settings, exposure.outputs[0])
    mix, a, b, out = grade._mix(tree)
    mix.name = grade.PREFIX + "Compare"
    mix.parent = before.parent = tree.nodes[grade.FRAME]
    mix.inputs[0].default_value = 1.
    tree.links.new(gamma.inputs[0].links[0].from_socket, a)
    tree.links.new(before.outputs[0], b)
    tree.links.new(out, gamma.inputs[0])
    tree["cf_graph_revision"] = 16
    np.testing.assert_allclose(base, pixels(tmp, "object_levels_compare"), atol=4e-5)
    preview_file = str(Path(tmp) / 'legacy_preview.blend')
    bpy.ops.wm.save_as_mainfile(filepath=preview_file)
    bpy.ops.wm.open_mainfile(filepath=preview_file)
    scene = bpy.context.scene
    settings = scene.crypto_color
    item = settings.items['patch0']
    tree = grade.tree_of(scene)
    assert tree["cf_graph_revision"] == grade.GRAPH_REVISION
    assert tree.nodes["Artist value"].outputs[0].default_value == .375
    assert all(grade.PREFIX + name not in tree.nodes for name in ("Before", "Compare"))
    np.testing.assert_array_equal(sharp, pixels(tmp, "object_levels_restored"))
    item.enabled = False
    assert not grade._tones_in_use(settings)
    np.testing.assert_allclose(base, pixels(tmp, "object_levels_disabled"), atol=4e-5)
    settings.level_middle = 1.15
    grade.set_curve(scene, stored)
    np.testing.assert_allclose(centers(sharp)[0], centers(pixels(tmp, "global_levels"))[0], atol=4e-5)
    grade.set_curve(scene, "")
    settings.level_middle = item.level_middle = 1.
    item.curves = ""
    grade.sync(scene)
    assert grade.curve_is_flat(grade.curve_node(scene, 0))
    item.enabled = True
    assert not grade._tones_in_use(settings)
    np.testing.assert_array_equal(base, pixels(tmp, "object_levels_reset"))
    item.feather = item.bl_rna.properties['feather'].default
    # Local Feather changes the width of the masked adjustment boundary.
    item.exposure = .5
    item.feather = 0
    sharp = pixels(tmp, 'mask_sharp')
    item.feather = 10
    blurred = pixels(tmp, 'mask_blurred')
    print('MASK FEATHER', delta(sharp, blurred), flush=True)
    assert delta(sharp, blurred) > 1e-3
    item.exposure = 0
    item.feather = item.bl_rna.properties['feather'].default
    settings.glare = True
    settings.glare_threshold = .05
    settings.glare_strength = 0
    no_glare = pixels(tmp, 'no_glare')
    np.testing.assert_allclose(no_glare, base, atol=4e-5)
    settings.glare_strength = 70
    glow = pixels(tmp, 'glare')
    print('GLARE STRENGTH', delta(no_glare, glow), flush=True)
    assert delta(no_glare, glow) > 1e-3
    for key, value in (('glare_threshold', .5), ('glare_size', 0), ('glare_saturation', 0),
                       ('glare_tint', (.5, .8, 1.))):
        previous = getattr(settings, key)
        if key == 'glare_tint':
            previous = tuple(previous)
        setattr(settings, key, value)
        changed = pixels(tmp, key)
        print('GLARE', key, delta(glow, changed), flush=True)
        assert delta(glow, changed) > 1e-4, key
        setattr(settings, key, previous)
    settings.glare = False
    settings.g_exposure = .5
    settings.vignette = -60
    addon.panel._reset(scene, settings, ('g_exposure', 'vignette_enabled', 'vignette', 'vignette_size', 'vignette_soft'))
    assert not settings.vignette_enabled
    assert delta(base, pixels(tmp, 'reset')) < 4e-5
    print('RESET PASS', flush=True)

    # The export helper chooses Viewer when Blender provides it, Render Result
    # otherwise. Verify its saved pixels against the committed render result.
    settings.g_exposure = .5
    result = pixels(tmp, 'preview_reference')
    preview = addon.ops.graded_image()
    print('PREVIEW SOURCE', preview.name, preview.type, preview.has_data, flush=True)
    preview_path = str(Path(tmp) / 'preview_export.png')
    addon.ops._save_render(preview, scene, preview_path, 'PNG16')
    preview_file = bpy.data.images.load(preview_path, check_existing=False)
    try:
        data = np.empty(len(preview_file.pixels), np.float32)
        preview_file.pixels.foreach_get(data)
        np.testing.assert_allclose(data.reshape(result.shape), result, atol=4e-5)
    finally:
        bpy.data.images.remove(preview_file)
    settings.g_exposure = 0
    # Direct property edits use Blender's global undo stack. Push the exact
    # state before and after the edit, as the panel's scheduled undo callback does.
    bpy.context.preferences.edit.use_global_undo = True
    bpy.ops.ed.undo_push(message='M01 neutral')
    settings.g_exposure = .5
    bpy.ops.ed.undo_push(message='M01 exposure')
    assert bpy.ops.ed.undo.poll()
    bpy.ops.ed.undo()
    scene = bpy.context.scene
    settings = scene.crypto_color
    assert settings.g_exposure == 0
    np.testing.assert_allclose(pixels(tmp, 'undo'), base, atol=4e-5)
    assert bpy.ops.ed.redo.poll()
    bpy.ops.ed.redo()
    scene = bpy.context.scene
    settings = scene.crypto_color
    assert settings.g_exposure == .5
    np.testing.assert_allclose(pixels(tmp, 'redo'), result, atol=4e-5)
    settings.g_exposure = 0
    print('UNDO/REDO PASS', flush=True)
    # Transparent antialiased boundary: changing straight color must preserve
    # alpha and yield the same graded color as the opaque interior.
    scene.render.film_transparent = True
    scene.cycles.samples = 32
    patch = bpy.data.objects['patch0']
    patch.scale.x = .86
    transparent = pixels(tmp, 'transparent')
    settings.g_exposure = .5
    transparent_graded = pixels(tmp, 'transparent_graded')
    np.testing.assert_allclose(transparent_graded[:, :, 3], transparent[:, :, 3], atol=4e-5)
    partial = (transparent[:, :32, 3] > .1) & (transparent[:, :32, 3] < .9)
    assert np.any(partial)
    # PNG reload exposes premultiplied RGB, so compare partial-coverage
    # samples to analytic straight color after dividing by coverage.
    expected = transparent[:, :32, :3][partial] / transparent[:, :32, 3][partial, None] * 2**.5
    actual = transparent_graded[:, :32, :3][partial] / transparent_graded[:, :32, 3][partial, None]
    print('ALPHA', partial.sum(), 'partial pixels', actual[:4], flush=True)
    np.testing.assert_allclose(actual, expected, atol=.003)
    settings.g_exposure = 0
    patch.scale.x = 1
    scene.render.film_transparent = False
    scene.cycles.samples = 1
    # Nonseparable blend modes use Photoshop's luminosity and saturation, with
    # chroma scaled to fit the gamut. Inputs here are display-space RGB.
    tree = grade.tree_of(scene)
    output = next(n for n in tree.nodes if n.bl_idname == 'NodeGroupOutput')
    weights = np.array([.3, .59, .11])
    def nonseparable(kind, base_rgb, top_rgb):
        hue = top_rgb if kind == 'HUE' else base_rgb
        sat = np.ptp(base_rgb if kind == 'HUE' else top_rgb)
        spread = np.ptp(hue)
        chroma = (hue-hue.min()) * sat/spread if spread > 0 else np.zeros(3)
        lum = base_rgb @ weights
        value = chroma - chroma @ weights + lum
        low, high = value.min(), value.max()
        if low < 0:
            value = lum + (value-lum)*lum/(lum-low)
        if high > 1:
            value = lum + (value-lum)*(1-lum)/(high-lum)
        return value

    for kind in ('HUE', 'SATURATION'):
        for j, (a, b) in enumerate(((colors[0], colors[1]), (colors[1], colors[0]),
                                     (colors[2], colors[1]), (colors[1], colors[2]),
                                     (np.array([.9,.9,.1]), np.array([0.,0.,1.])))):
            x, y = [tree.nodes.new('CompositorNodeRGB') for _ in range(2)]
            x.outputs[0].default_value = (*a, 1)
            y.outputs[0].default_value = (*b, 1)
            blend = grade._blend(tree, kind, x.outputs[0], y.outputs[0])
            tree.links.new(blend, output.inputs[0])
            # Raw view stores display values in PNG, whose image loader decodes
            # to linear. Undo that decode here to compare the blend in its space.
            measured = centers(pixels(tmp, f'{kind}{j}'))[0]
            measured = np.where(measured <= .0031308, 12.92*measured, 1.055*measured**(1/2.4)-.055)
            expected = nonseparable(kind, a, b)
            print('BLEND', kind, j, measured, expected, flush=True)
            np.testing.assert_allclose(measured, expected, atol=4e-5)

addon.unregister()
print('M01 GRADE PASS', scene.render.compositor_device, flush=True)
