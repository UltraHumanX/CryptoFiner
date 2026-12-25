"""Exercise the actual scissor and footer fade through both fold directions."""
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "m02"))
import blender_rapid_tabs as f


def exercise():
    p, ui, scene, bpy = f.p, f.p.ui, f.scene, f.bpy
    scene.render.resolution_percentage = 45
    bpy.ops.render.render()
    f.area.spaces.active.image = bpy.data.images["Render Result"]
    deadline = time.monotonic() + 30
    while not f.ops.read_count or f.grade.busy():
        assert time.monotonic() < deadline
        yield .05
    f.area.spaces.active.image = f.ops.viewer_image()
    f.area.spaces.active.show_region_ui = False
    f.settings.index = 0
    ui.tab = "mask"
    ui.folded = ui.no_active = False
    ui.open["mask_tune"] = True
    samples = []
    original = p.Canvas.shape
    def observe(c,x,y,w,h,fill,*args,**kwargs):
        if not c.dry and kwargs.get("dash")==-3:
            samples.append((c.fold,c.alpha,y,h,c.u,ui.box[1]))
        return original(c,x,y,w,h,fill,*args,**kwargs)
    p.Canvas.shape = observe
    f.area.tag_redraw()
    yield .85
    assert samples and f.hit(("copy_adj",))
    for folded in (True,False):
        samples.clear()
        f.click(("fold",))
        yield .7
        assert ui.folded == folded
        assert any(0 < fold < .65 for fold,*_ in samples)
        for fold,alpha,y,h,u,bottom in samples:
            assert abs(alpha - p._body_visibility(fold))<.001
            assert 0 < h <= 40*u+.01
            # Two pixels of overlap below the scissor hide fractional edges.
            assert abs(y-bottom-(112+56-2)*u)<.1
    assert f.hit(("copy_adj",))
    p.Canvas.shape = original
    f.result.update(footer_fade=True, ok=True)


f.steps = exercise()
