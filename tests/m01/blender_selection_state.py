"""Object selection state, recipe validation and .blend round trip in Blender."""
import importlib
import json
from pathlib import Path
import sys
import tempfile

import bpy


root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root.parent))
addon = importlib.import_module(root.name)
addon.register()
ops, presets, colors = addon.ops, addon.presets, addon.panel.selection_colors
scene = bpy.context.scene
settings = scene.crypto_color
addon.props.muted = True
try:
    for name in ("card", "logo"):
        settings.items.add().name = name
    card, logo = settings.items
    for source in ((.1, .2, .5), (1., 0., 0.)):
        rule = card.selections.add()
        rule.source_color = source
        rule.replacement = colors.display(rule.source_color)
    assert not colors.edit(card)
    rule.replacement = (0., .5, 1.)
    rule.hue_shift, rule.chroma, rule.lightness = -20., 4., -12.
    card.selection_index = 1
    card.light_diffuse_direct = 150.
    expected = colors.edit(card)
    assert expected[0] == (1.5,)*3 and len(expected[2]) == 1
    assert not colors.edit(logo)
    recipe = json.loads(json.dumps(presets._recipe_values(card)))
    presets._validate(recipe, False)
    for broken in ([{}], recipe["selections"]*5, [dict(recipe["selections"][0], strength=-1)]):
        try:
            presets._validate({"selections": broken}, False)
        except ValueError:
            continue
        raise AssertionError("Invalid rule accepted")
    saved = ops._mask_values(card)
    settings.items.clear()
    settings.items.add().name = "logo"
    card = settings.items.add()
    card.name = "card"
    ops._set_mask_values(card, saved)
    assert colors.edit(card) == expected and not settings.items["logo"].selections
finally:
    addon.props.muted = False

with tempfile.TemporaryDirectory() as tmp:
    path = str(Path(tmp) / "selection.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path, use_scripts=False)
    items = bpy.context.scene.crypto_color.items
    assert items["card"].selection_index == 1 and colors.edit(items["card"]) == expected
    assert not items["logo"].selections
addon.unregister()
print("Selection recipe, reordered masks and .blend state PASS")
