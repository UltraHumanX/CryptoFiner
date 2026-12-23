"""Factory GUI -- <30|100> <addon-folder>. Require METAL TILE PASS and LIVE PROFILE PASS."""
from pathlib import Path
import sys
import tempfile

import gpu
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "m01"))
import profile_live as f


def probe(count):
    assert gpu.platform.backend_type_get() == "METAL"
    scene, d = f.scene, f.addon.drag_preview
    with tempfile.TemporaryDirectory() as folder:
        path=str(Path(folder)/"probe.exr")
        f.ops._save_render(f.bpy.data.images["Render Result"],scene,path,"EXR")
        *_,masks,combined=f.ops.crypto.decode(*f.ops._decode_args(scene,f.layer,path))
        assert len(masks)==100
        png=str(Path(folder)/"beauty.png")
        f.ops._save_render(f.bpy.data.images["Render Result"],scene,png,"PNG16",fast=True)
        f.ops._store_mask_map(masks,scene,combined=combined,display=f.ops._load_display(png))
    area=f.area
    area.spaces.active.image=f.ops.viewer_image()
    area.spaces.active.show_gizmo=True
    region=next(r for r in area.regions if r.type=="WINDOW")
    p=f.addon.panel
    ctx=f.bpy.context
    with ctx.temp_override(area=area,region=region):
        p._here(ctx)
        ui=p.ui
        ui.folded=False
        ui.tab="picture"
        ui.open.update(light=True,levels=False,gradients=False)
        p._focus_preview(ui)
        f.bpy.ops.image.view_all(fit_view=True)
    f.settings.index = 0
    d.clear_cache()
    area.tag_redraw()
    yield 1.2
    state = d._ready["global"][1].copy()
    state["current"] = state["origin"]
    state["raw_values"] = state["raw_values"].copy()
    state["raw_values"][0, 0, 0] *= 1.37
    state["raw_revision"] += 1
    original = p._draw_wipe
    passed = []

    def compare(c, context):
        original(c, context)
        if context.region != region or passed:
            return
        cache = p._gpu.copy()
        d._render(state, cache, warm=True)
        indexed = state["operations_now_tex"]
        assert indexed.height > 6
        for texture in (d._texture(state["metadata"]), indexed):
            state["operations_now_tex"] = texture
            state.pop("shown", None)
            d._render(state, cache, warm=True)
            pixels = np.array(state["output"].read(), dtype=np.float32, copy=True)
            assert pixels.size == 2000 * 2000 * 4 and np.isfinite(pixels).all()
            if texture is not indexed:
                reference = pixels
            else:
                assert np.ptp(pixels) > 0 and np.array_equal(reference, pixels)
                passed.append(True)

    p._draw_wipe = compare
    try:
        area.tag_redraw()
        yield .5
    finally:
        p._draw_wipe = original
    assert passed
    print("METAL TILE PASS", count, flush=True)


f.steps = f.exercise((int(sys.argv[-2]),), after_count=probe)
