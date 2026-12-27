"""Run in a factory-startup background Blender with -- <add-on directory>."""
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
    p, ctx = addon.panel, bpy.context
    st = ctx.scene.crypto_color
    for name in ("Source", "Left", "Right"):
        st.items.add().name = name
    st.index = 0
    source, left, right = st.items
    source.exposure = 1.25
    source.feather = 5.
    source.layers.add().label = "Source fill"
    left.layers.add().label = "Keep this fill"
    left.marked = right.marked = True
    p._act(ctx, ("copy_adj",))
    source.exposure = .5
    p._act(ctx, ("paste_adj",))
    assert left.exposure == right.exposure == 1.25 and source.exposure == .5
    assert left.feather == right.feather == 5.
    assert left.layers[0].label == "Keep this fill" and not right.layers
    apply = bpy.ops.crypto_color.apply_to_marked
    right.exposure = -.25
    assert apply() == {"CANCELLED"}
    assert (left.exposure, right.exposure) == (1.25, -.25)
    right.exposure = left.exposure
    assert apply() == {"FINISHED"}
    assert left.exposure == right.exposure == .5
    left.marked = right.marked = False
    assert apply() == {"CANCELLED"}
    p._act(ctx, ("paste_adj",))
    assert source.exposure == 1.25 and left.exposure == right.exposure == .5
    assert not addon.props.muted
    grade = addon.grade
    grade._composite_started()
    assert grade.busy()
    completed = grade._compositing["finished"]
    grade._compositing["since"] -= grade.STUCK + 1
    assert not bpy.app.is_job_running("COMPOSITE")
    assert not grade.busy() and not grade.busy()
    assert grade._compositing["finished"] == completed + 1
    source.feather = 0
    p._reset_mask(ctx.scene, source)
    assert source.feather == 2
    with addon.props.mute_updates():
        p._reset(ctx.scene, source, ("exposure",))
        assert addon.props.muted
        try:
            p._reset(ctx.scene, source, ("missing_property",))
        except KeyError:
            assert addon.props.muted
        else:
            raise AssertionError("Expected the invalid property to propagate")
    assert not addon.props.muted
    presets = addon.presets
    save, apply = bpy.ops.crypto_color.save_preset, bpy.ops.crypto_color.apply_preset
    with tempfile.TemporaryDirectory() as folder, patch.object(presets, "root", return_value=folder):
        source.layers.add().stops.add().position = 28.5
        source.light_muted_glossy_direct = True
        for count in (0, 1, 8):
            source.selections.clear()
            for i in range(count):
                rule = source.selections.add()
                rule.source_color = (i+.125, .5, .25)
                rule.replacement = (.625, .75, i/8)
                rule.strength = 70+i
                rule.hue_shift = -50+i
                rule.chroma = -33+i
                rule.lightness = 35-i
                rule.softness = 12+i
                rule.tolerance = 19+i
            source.selection_index = max(0, count-1)
            expected = presets._recipe_values(source)
            assert save(kind="RECIPE",name="Selection")=={"FINISHED"}
            path = Path(presets.path_of("RECIPE","Selection"))
            stored = json.loads(path.read_text(encoding="utf-8"))
            assert stored == presets._plain(expected)
            source.layers.clear()
            source.selection_index = 0
            source.selections.clear()
            source.light_muted_glossy_direct = False
            left.marked = True
            assert apply(kind="RECIPE",name="Selection")=={"FINISHED"}
            assert all(presets._recipe_values(it)==expected for it in (source,left)), count
            assert not addon.props.muted and not left.marked
        assert save(kind="LOOK",name="Global")=={"FINISHED"}
        assert apply(kind="LOOK",name="Global")=={"FINISHED"}
    print("PASS nested reset, exception, look and grouped recipes with 0, 1 and 8 selections")
    print("PASS adjustment snapshot, group and single paste, legacy operator and mixed values")
finally:
    addon.unregister()
