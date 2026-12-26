"""Real render job and deterministic cancellation callbacks. Use blender_rapid_tabs arguments."""
from pathlib import Path
import os
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "m02"))
import blender_rapid_tabs as f


def exercise():
    p, scene, bpy = f.p, f.scene, f.bpy
    separate = os.environ.get("CF_TEST_RENDER_WINDOW") == "1"
    f.area.spaces.active.image = None if separate else bpy.data.images["Render Result"]
    f.area.spaces.active.show_gizmo = True
    f.ctx.preferences.view.render_display_type = "WINDOW" if separate else "NONE"
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.use_adaptive_sampling = False
    scene.render.resolution_percentage = 100
    # Blender sizes the new window from the output. A 256 px render is too small for the panel.
    scene.render.resolution_x = scene.render.resolution_y = 960 if separate else 256
    scene.render.threads_mode = "FIXED"
    scene.render.threads = 4
    scene.cycles.samples = 2 if separate else 8
    p.ui.folded = False
    seen = []
    views = []
    original = p.Canvas.text

    def observe(canvas, x, y, text, *args, **kwargs):
        if not canvas.dry and text in p.notices.RENDER:
            if separate and bpy.context.window==f.window:return original(canvas,x,y,text,*args,**kwargs)
            seen.append(text)
            views.append(p.ui)
        return original(canvas, x, y, text, *args, **kwargs)

    p.Canvas.text = observe
    yield .4
    assert not seen
    assert bpy.ops.render.render("INVOKE_DEFAULT") == {"RUNNING_MODAL"}
    deadline = time.monotonic() + (35 if separate else 15)
    while not seen:
        assert time.monotonic() < deadline, ("no reminder", f.ops.rendering())
        f.area.tag_redraw()
        yield .08
    assert seen[:2] == list(p.notices.RENDER), seen
    assert f.ops.rendering() and not list(p._notices(f.ctx))
    view=views[0]
    if separate:assert view.region!=f.region.as_pointer()
    x,y,w,h=view.box
    unit=w/p.WIDTH
    for key in (("compare",),("copy_image",),("save",)):
        button=next(rect for rect in view.hits if rect[0]==key)
        # The top gutter and button height are fixed even during the resize.
        inset=(y+p.design.FOOTER_HEIGHT*unit-button[2]-button[4])/unit
        assert abs(inset-p.design.HEADER_INSET)<.1, (key,inset,view.box)
        assert abs(button[4]-p.design.ACTION_HEIGHT*unit)<.1
        assert button[2]+button[4] < y+h-(p.design.EDITOR_HEAD+p.design.INLINE_STEP)*unit
    f.result["footer_attached"]=True
    while f.ops.rendering() or f.ops.reading:
        assert time.monotonic() < deadline, "render did not finish"
        yield .1
    assert not f.ops._render_failed
    seen.clear()
    f.area.tag_redraw()
    yield .5
    assert not seen
    f.result["live_completion"] = True
    if separate:
        f.result.update(window=True,ok=True)
        return

    # Blender's simulated key events bypass the OS break flag. Drive only
    # the registered cancellation callbacks here, without claiming a real Esc.
    assert f.ops._on_render_cancel in bpy.app.handlers.render_cancel
    f.ops._on_render_start(scene)
    assert f.ops.rendering()
    f.ops._on_render_cancel(scene)
    assert f.ops._render_failed
    seen.clear()
    f.area.tag_redraw()
    yield .4
    assert not seen
    f.result["cancel_callback"] = True
    scene.cycles.samples = 1
    assert bpy.ops.render.render() == {"FINISHED"}
    assert not f.ops._render_failed
    f.area.tag_redraw()
    yield .5
    assert not seen and not f.ops.rendering()
    f.result["ok"] = True


f.steps = exercise()
