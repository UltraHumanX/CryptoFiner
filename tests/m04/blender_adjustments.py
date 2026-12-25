"""Run in a factory-startup background Blender with -- <add-on directory>."""
import importlib
from pathlib import Path
import sys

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
    print("PASS adjustment snapshot, group and single paste, legacy operator and mixed values")
finally:
    addon.unregister()
