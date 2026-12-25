"""Exercise presented editor geometry using blender_rapid_tabs arguments."""
from pathlib import Path
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"m02"))
import blender_rapid_tabs as f


def blank(inside=None):
    p=f.p
    for x in range(24,f.region.width-24,72):
        for y in range(24,f.region.height-24,72):
            if not p._in_panel(x,y) and not p._find(x,y)[0] and p._mask_at(f.ctx,x,y) is None:
                u,v=f.region.view2d.region_to_view(x,y)
                if inside is None or inside==(0<=u<1 and 0<=v<1):
                    return x,y
    raise AssertionError("No empty canvas")


def dismiss(point=None):
    p,g,ctx=f.p,f.g,f.ctx
    if point is None:point=blank()
    index=f.settings.index
    assert g.test_select(None,ctx,point)==0
    assert g.invoke(None,ctx,f.event(*point))=={"RUNNING_MODAL"}
    g.exit(None,ctx,False)
    assert f.settings.index==index and not p.ui.press
    assert not p.ui.inspector and not p.ui.image_move and not p.ui.edit
    assert not p.ui.line and p.ui.uv_hit is None
    assert not any(k[0] in {"close_inspector","side_drag","uvscale","uvrotate",
                            "hstart","hend","hmiddle","hstop"} for k,*_ in p.ui.hits)
    assert g.test_select(None,ctx,point)==-1


def exercise():
    p,ui=f.p,f.p.ui
    f.ctx.view_layer.use_pass_uv=True
    f.ctx.view_layer.update_render_passes()
    f.bpy.ops.render.render()
    f.area.spaces.active.image=f.bpy.data.images["Render Result"]
    deadline=time.monotonic()+90
    while not f.ops.read_count or f.grade.busy():
        assert time.monotonic()<deadline
        yield .05
    f.area.spaces.active.image=f.ops.viewer_image()
    ui.tab="picture"
    ui.folded=False
    ui.open.update(light=False,levels=False,effects=False,gradients=False,background=True)
    bg=f.scene.ccb_preview
    bg.paint="GRADIENT"
    bg.enabled=True
    bg.angle=31
    f.area.tag_redraw()
    yield .7
    assert ui.edit==("bg",) and ui.line
    f.bpy.ops.image.view_all(fit_view=True)
    yield .3
    background=blank(True)
    outside=blank(False)
    index=f.settings.index
    for nested in (False,True):
        if nested:
            f.click(("looks",))
            yield .45
            assert ui.sheet and not p._in_panel(*background)
        assert f.g.test_select(None,f.ctx,background)==0
        assert f.g.invoke(None,f.ctx,f.event(*background))=={"RUNNING_MODAL"}
        f.g.exit(None,f.ctx,False)
        yield .15
        assert not ui.sheet and ui.edit==("bg",) and ui.open["background"] and ui.line
        assert bg.enabled and bg.angle==31 and f.settings.index==index
        assert f.hit(("hstart",))
    f.result["inside_background"]=True
    dismiss(outside)
    yield .45
    assert bg.enabled and bg.angle==31 and not ui.line and not ui.open["background"]
    f.click(("section","background"))
    yield .5
    assert ui.edit==("bg",) and ui.line and bg.enabled and bg.angle==31
    dismiss(blank(False))
    f.result["background"]=True
    ui.open["gradients"]=True
    layer=f.settings.layers.add()
    layer.enabled=True
    layer.angle=23
    layer.image=f.bpy.data.images.new("Dismiss fixture",64,64)
    layer.image_scale=47
    layer.image_rotation=15
    image=layer.image
    f.settings.layer_index=len(f.settings.layers)-1
    path=("picture",f"layer:{f.settings.layer_index}")
    for paint in ("GRADIENT","IMAGE"):
        layer.paint=paint
        p._inspect(f.settings,path)
        f.area.tag_redraw()
        yield .65
        close=f.hit(("close_inspector",))
        handle=("hstart",) if paint=="GRADIENT" else ("uvscale",)+path
        point=f.hit(handle)
        f.g.invoke(None,f.ctx,f.event(*point))
        assert ui.press==handle and ui.inspector==path
        f.g.modal(None,f.ctx,f.event(*blank()),set())
        f.g.exit(None,f.ctx,False)
        yield .25
        assert ui.inspector==path
        saved=(layer.angle,layer.image_scale,layer.image_rotation,layer.image_x,layer.image_y)
        dismiss()
        assert p._find(*point)[0]!=handle and p._find(*close)[0]!=("close_inspector",)
        yield .03
        p._inspect(f.settings,path)
        f.area.tag_redraw()
        yield .55
        assert ui.inspector==path and ui.side_box and f.hit(handle)
        assert layer.image==image and layer.enabled and layer.paint==paint
        assert saved==(layer.angle,layer.image_scale,layer.image_rotation,layer.image_x,layer.image_y)
        menu=("inspector_choice","mode",*path)
        f.click(menu)
        yield .45
        assert ui.sheet and ui.inspector==path
        assert f.bpy.ops.crypto_color.pick_cancel()=={"FINISHED"}
        assert not ui.sheet and ui.inspector==path and f.hit(handle)
        yield .35
        outside=blank()
        f.click(menu)
        yield .45
        assert ui.sheet and ui.inspector==path
        assert p._find(*outside)[0]==("outside_sheet",)
        dismiss(outside)
        assert not ui.sheet and not any(k[0]=="option" for k,*_ in ui.hits)
        yield .4
        assert not ui.side_box and not ui.line and ui.uv_hit is None
        f.result[paint]=True
    f.result["ok"]=True


f.steps=exercise()
