"""Exercise BG Overlay in a private DPD scene with blender_rapid_tabs arguments."""
import math
from pathlib import Path
import sys
from time import perf_counter

import gpu
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "m02"))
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
    bg = scene.ccb_preview
    bg.enabled = False
    bg.image = next(g.image for it in f.settings.items for g in it.layers if g.paint == "IMAGE" and g.image)
    p.ui.tab = "picture"
    p.ui.open.update(background=True, light=False)
    p.ui.folded = False
    p.ui.inspector = None
    f.area.tag_redraw()
    yield 1.2
    data = np.empty((*tuple(im.size)[::-1], 4), np.float32)
    im.pixels.foreach_get(data.ravel())
    capture = []
    old = p._draw_wipe
    def probe(c, context):
        old(c, context)
        if context.region != f.region or capture:
            return
        l,b,r,t = p._frame_on_screen(context)
        x,y = int(l+.1*(r-l)), int(b+.1*(t-b))
        assert 0 < x < c.width-64 and 0 < y < c.height-64
        pix = gpu.state.active_framebuffer_get().read_color(x,y,64,64,4,0,'FLOAT')
        capture.append(np.array(pix,dtype=np.float32,copy=True))
    p._draw_wipe = probe
    jobs = f.grade._compositing['started']
    values = {}
    for paint in ("OFF", "SOLID", "GRADIENT", "IMAGE", "OFF_AGAIN"):
        if paint in ("SOLID", "OFF_AGAIN"):
            p._act(ctx, ("bg_enable",))
        if bg.enabled:
            bg.paint = paint
        capture.clear()
        f.area.tag_redraw()
        yield .2
        assert capture and np.isfinite(capture[0]).all()
        values[paint] = capture[0]
        if paint == "GRADIENT":
            assert p.ui.edit == ("bg",)
            for key in ("hend","hmiddle","hstop"):
                p.ui.press = (key,)
                frames = []
                for i in range(80):
                    wave = math.sin(.11*i)
                    if key == "hstop":
                        p._move_stop(bg, "color_a", .25+.21*wave)
                    else:
                        pos = p._to_region(ctx,(1000+600*wave,1000+450*math.cos(i*.11)))
                        p._move_handle(ctx, f.settings, key, *pos, False)
                    capture.clear()
                    f.area.tag_redraw()
                    yield .006
                    if capture:
                        frames.append(capture[0])
                    assert p.ui.box and p.ui.hits
                p.ui.press = None
                changes = sum(not np.array_equal(a,b) for a,b in zip(frames,frames[1:]))
                f.result[key] = changes
                assert changes > 0, key
    p._draw_wipe = old
    assert np.array_equal(values["OFF"],values["OFF_AGAIN"])
    for key in ("SOLID","GRADIENT","IMAGE"):
        diff = float(np.max(np.abs(values[key]-values["OFF"])))
        f.result[key] = diff
        assert diff > 0, key
    after = np.empty_like(data)
    im.pixels.foreach_get(after.ravel())
    assert np.array_equal(data,after) and f.grade._compositing["started"] == jobs
    f.result["ok"] = True


f.steps = exercise()
