"""Check Viewer, live preview and Compare transparency in a private DPD scene with blender_rapid_tabs arguments."""
from pathlib import Path
import sys
from time import perf_counter

import gpu
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"m02"))
import blender_rapid_tabs as f


def exercise():
    scene, p, ctx = f.scene, f.p, f.ctx
    scene.cycles.device = "CPU"
    scene.render.film_transparent = True
    f.bpy.ops.render.render()
    deadline = perf_counter() + 60
    while not f.ops.read_count or f.grade.busy():
        assert perf_counter() < deadline
        yield .05
    im = f.ops.viewer_image()
    f.area.spaces.active.image = im
    f.area.spaces.active.show_gizmo = True
    f.bpy.ops.image.view_all(fit_view=True)
    scene.ccb_preview.enabled = False
    p.ui.tab = "picture"
    p.ui.open.update(background=True, light=False)
    p.ui.folded = False
    p.ui.inspector = None
    f.area.tag_redraw()
    yield 1.2
    data = np.empty((*tuple(im.size)[::-1], 4), np.float32)
    im.pixels.foreach_get(data.ravel())
    p._toggle_wipe(scene)
    assert p.ui.wipe == .5
    old = p._draw_wipe
    d = p.drag_preview
    state = d._ready["global"][1].copy()
    state["current"] = state["origin"]
    state["raw_values"] = state["raw_values"].copy()
    state["raw_values"][0, 0, 0] *= 1.37
    state["raw_revision"] += 1
    samples = []

    def probe(c, context):
        if context.region != f.region or samples:
            return
        frame = p._frame_on_screen(context)
        l, b, r, t = frame
        x, y = int(l+.05*(r-l)), int(b+.05*(t-b))
        # Sample a transparent corner of DPD, entirely left of the wipe.
        side = 192
        assert x >= 0 and y >= 0 and x+side < (l+r)/2 and y+side < c.height

        def sample():
            buf = gpu.state.active_framebuffer_get().read_color(x, y, side, side, 4, 0, "FLOAT")
            return np.array(buf, dtype=np.float32, copy=True).reshape(side, side, 4)

        theme = context.preferences.themes[0].user_interface
        viewer = sample()
        d.draw(state, p._gpu, frame, (c.width, c.height), theme)
        drag = sample()
        old(c, context)
        samples.append((viewer, drag, sample()))

    original = p._scale_percent(ctx)
    try:
        p._draw_wipe = probe
        for scale in (85, 70, 100):
            p._set_scale(ctx, scale)
            samples.clear()
            f.area.tag_redraw()
            yield .4
            viewer, drag, compare = samples[0]
            # These display passes intentionally write opaque pixels over
            # the previous screen image. Test source alpha separately.
            assert np.unique(viewer[..., 0]).size == 2
            for displayed in (drag, compare):
                np.testing.assert_array_equal(displayed[..., :3], viewer[..., :3])
            edges = np.flatnonzero(np.diff(viewer[0, :, 0]))
            assert edges.size >= 2
            f.result[str(scale)] = int(edges[1]-edges[0])
    finally:
        p._draw_wipe = old
        p._set_scale(ctx, original)
    out = np.array(state["output"].read(), np.float32, copy=True).reshape(data.shape)
    assert np.max(abs(data[..., :3]-out[..., :3])) > 0
    np.testing.assert_array_equal(data[..., 3], out[..., 3])
    after = np.empty_like(data)
    im.pixels.foreach_get(after.ravel())
    np.testing.assert_array_equal(data, after)
    f.result["ok"] = True


f.steps = exercise()
