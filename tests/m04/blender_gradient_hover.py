"""Private Blender UI regression. Use the blender_rapid_tabs arguments."""
import os
import sys
import time
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "m02"))
import blender_rapid_tabs as f


def exercise():
    p, ui, scene = f.p, f.p.ui, f.scene
    bpy, st, d = f.bpy, f.settings, p.drag_preview
    use_uv = os.environ.get("CF_TEST_UV") == "1"
    f.ctx.view_layer.use_pass_uv = use_uv
    f.ctx.view_layer.update_render_passes()
    bpy.ops.render.render()
    f.area.spaces.active.image = bpy.data.images["Render Result"]
    deadline = time.monotonic() + 35
    while not f.ops.read_count or f.grade.busy():
        assert time.monotonic() < deadline
        yield .05
    f.area.spaces.active.image = f.ops.viewer_image()
    assert st.items
    st.index = min(4,len(st.items)-1)
    item = st.items[st.index]
    ui.tab = "layers"
    ui.folded = ui.no_active = False
    item.enabled = True
    item.stack_mode = "PASS"
    image = item.layers.add()
    image.enabled = True
    image.paint = "IMAGE"
    image.image = bpy.data.images.new("Live UV", width=16, height=16)
    image.image.pixels[:] = [.8, .2, .4, 1.] * 256
    image.opacity = 45
    image.mode = "SOFT_LIGHT"
    layer = item.layers.add()
    layer.paint = "GRADIENT"
    layer.enabled = True
    layer.opacity = 100
    layer.color_a = (.85, 1., .35)
    layer.color_b = (.14, .32, .03)
    layer.mode = "NORMAL"
    item.layer_index = len(item.layers) - 1
    path = ("mask", st.index, f"layer:{item.layer_index}")
    key = ("inspector_choice", "mode", *path)
    p._inspect(st, path)
    f.grade.request(scene)
    f.area.tag_redraw()
    yield 1.5
    ui.keep_hover = deadline
    assert (f.ops.uv_pass is not None) == use_uv
    node = f.grade.tree_of(scene).nodes[f.grade.PREFIX + f"Layer {st.index} {item.layer_index-1}"]
    assert node.inputs["Texture"].is_linked == use_uv
    f.g.test_select(None, f.ctx, f.hit(key))
    f.click(key)
    yield .7
    assert p._blend_menu(ui)
    # Simulate cache eviction while the menu is open. The next pointer
    # move alone must be enough, without waiting for all springs to settle.
    d.clear_cache()
    before = layer.mode
    results = []
    for mode in ("MULTIPLY", "SOFT_LIGHT"):
        option = next(k for k,*_ in ui.hits if k[0]=="option" and ui.sheet[2][k[1]][0]==mode)
        f.g.test_select(None, f.ctx, f.hit(option))
        f.area.tag_redraw()
        yield .2
        assert ui.blend_shown and ui.blend_shown[:2]==(key,mode)
        if results:
            assert ui.blend_shown[2] is replay
        replay = ui.blend_shown[2]
        results.append(np.array(ui.blend_shown[2]["output"].read(), dtype=np.float32, copy=True))
        assert layer.mode == before and not f.grade.busy()
    assert np.isfinite(results).all() and not np.array_equal(*results)
    assert bpy.ops.crypto_color.pick_cancel() == {"FINISHED"}
    assert not ui.blend_shown and layer.mode == before
    f.result.update(gradient=True, uv=use_uv, distinct_pixels=True, ok=True)


f.steps = exercise()
