"""Run in factory-startup background Blender with -- <add-on directory>."""
import importlib
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

import bpy

root = Path(sys.argv[-1]).resolve()
sys.path.insert(0, str(root.parent))
addon = importlib.import_module(root.name)
addon.register()
try:
    ops, presets = addon.ops, addon.presets
    assert "tint_source" not in addon.props.CCB_Gradient.bl_rna.properties
    assert "tint_source" not in ops.GRADIENT_VALUES
    for bad in (0, 1, None, "true"):
        try:
            presets._validate_gradient({"tint_source": bad})
        except ValueError:
            pass
        else:
            raise AssertionError(f"Invalid legacy flag accepted: {bad!r}")

    st = bpy.context.scene.crypto_color
    item = st.items.add()
    item.name = "Card"
    st.index = 0
    rule = st.rules.add()
    rule.keywords = "card"
    rule.target = (.25, .75, .125)
    with addon.props.mute_updates():
        layer = item.layers.add()
        layer.paint, layer.label, layer.enabled = "SOLID", "Paper", True
        layer.color_a, layer.alpha_a, layer.opacity = (.5, .25, .75), 72., 38.
        layer.stops.add().position = 42.
        item.fill = 35.
    # Simulate the remaining ID properties of a file saved with the old RNA.
    layer["tint_source"] = True
    hidden = st.stash.add().layers.add()
    hidden.label = "Material tint"
    hidden["tint_source"] = True
    st.grad1["tint_source"] = False
    for _ in range(2):
        ops._migrate_saved_fills()
        assert layer.label == "Paper" and hidden.label == ""
        assert all("tint_source" not in g for g in (layer, hidden, st.grad1))
    stack = ops.stack_values(item)
    assert not ops.migrate_fill(item)
    assert item.fill == 35. and ops.stack_values(item) == stack
    st.grade_initialized = True
    assert ops.match_rules(st) == 1
    assert item.fill == 100. and tuple(item.color) == tuple(rule.target)
    assert ops.stack_values(item) == stack

    with tempfile.TemporaryDirectory() as folder, patch.object(presets, "root", return_value=folder):
        expected = presets._plain(presets._recipe_values(item))
        old = presets._plain(presets._recipe_values(item))
        old["layers"][0]["tint_source"] = True
        for key in ("ramp", "grad1", "grad2"):
            old[key]["tint_source"] = False
        presets._write(presets.path_of("RECIPE", "Old"), old)
        item.layers.clear()
        item.fill = 0.
        assert bpy.ops.crypto_color.apply_preset(kind="RECIPE", name="Old") == {"FINISHED"}
        assert ops.stack_values(item) == stack and item.fill == 100.
        assert bpy.ops.crypto_color.save_preset(kind="RECIPE", name="New") == {"FINISHED"}
        saved = Path(presets.path_of("RECIPE", "New")).read_text(encoding="utf-8")
        assert json.loads(saved) == expected and "tint_source" not in saved

    assert bpy.ops.crypto_color.reset_colors() == {"FINISHED"}
    assert item.fill == 0. and tuple(item.color) == tuple(item.source)
    assert ops.stack_values(item) == stack
    item.fill_type = "GRADIENT"
    item.ramp.opacity = 67.
    assert ops.migrate_fill(item) and not ops.migrate_fill(item)
    assert item.fill_type == "SOLID" and item.fill == 0.
    assert len(item.layers) == 2 and item.layer_index == 1
    assert item.layers[0].paint == "GRADIENT" and item.layers[0].opacity == 67.
    assert ops.gradient_values(item.layers[1]) == stack["layers"][0]
    print("PASS legacy recipe, rule and reset under a solid layer, gradient migration")
finally:
    addon.unregister()
