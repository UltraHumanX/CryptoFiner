"""Use blender_rapid_tabs arguments and a private copy of the development scene."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "m02"))
import blender_rapid_tabs as f


def exercise():
    p = f.p
    prefs = f.ctx.preferences.addons["cycles"].preferences
    prefs.compute_device_type = "OPTIX"
    prefs.refresh_devices()
    for device in prefs.devices:
        device.use = device.type == "OPTIX" and "RTX 5080" in device.name
    assert any(d.use for d in prefs.devices)
    f.scene.cycles.device = "GPU"
    f.area.tag_redraw()
    yield .45
    ui = p.ui
    ui.tab, ui.folded = "picture", False
    ui.open["gradients"] = True
    layer = f.settings.layers.add()
    layer.paint, layer.enabled = "GRADIENT", True
    f.settings.layer_index = len(f.settings.layers)-1
    path = ("picture", "layer:%d" % (len(f.settings.layers)-1))
    p._inspect(f.settings, path)
    messages = [("Press F12 to render", "", False, "render_now", None),
                ("Update available", "Test", False, "install_update", "test")]
    p._notices = lambda context: messages
    f.area.tag_redraw()
    yield 1.2
    assert ui is p.ui
    start = ui.side_box
    assert start and len(ui.notice_boxes) == 2, (start,ui.notice_boxes,ui.inspector,ui.feedback,ui.tab)
    boxes = ui.notice_boxes
    key = ("side_drag",)
    x,y = f.hit(key)
    f.g.invoke(None, f.ctx, f.event(x,y))
    assert ui.press == key
    for i in range(1,13):
        f.g.modal(None, f.ctx, f.event(x-9*i,y-4*i),set())
        yield .012
    assert 0 < ui.side_box[0] - (start[0]-108) < 30, (start,ui.side_box)
    yield .10  # Holding still before release must suppress the throw.
    f.g.exit(None, f.ctx, False)
    yield .45
    end = ui.side_box
    assert abs(end[0]-start[0]+108)<1 and abs(end[1]-start[1]+48)<1, (start,end)
    assert end[2:] == start[2:]
    assert f.hit(("close_inspector",)) and ui.inspector == path
    x,y = f.hit(key)
    f.g.invoke(None, f.ctx, f.event(x,y))
    f.g.modal(None, f.ctx, f.event(-900,-900),set())
    yield .15
    assert min(ui.side_box[:2]) >= 0
    f.g.exit(None, f.ctx, True)
    yield .45
    assert ui.side_box == end, (ui.side_box,end,ui.side_position)
    for folded in (True,False):
        f.click(("fold",))
        yield .8
        assert ui.folded == folded
        assert ui.notice_boxes == boxes
        for action in (("render_now",),("install_update","test"),("dismiss_version","test")):
            assert f.hit(action)
        assert ui.side_box == end and ui.inspector == path
        assert f.hit(key)
    messages.pop()
    f.area.tag_redraw()
    yield .12
    assert not any(hit[0][0] in {"install_update","dismiss_version"} for hit in ui.hits)
    yield .7
    assert len(ui.notice_boxes) == 1
    for folded in (True,False):
        f.click(("side_fold",))
        yield .55
        assert ui.side_folded == folded
        assert abs(ui.side_box[3] - (72*ui.overlay_scale if folded else end[3]))<.01
        assert abs(ui.side_box[0]+ui.side_box[2]-end[0]-end[2])<.01
        assert (ui.side_box[2]<end[2]-50) == folded
        assert f.hit(key) and f.hit(("close_inspector",))
        assert any(k[0]=="stopcolor" for k,*_ in ui.hits) != folded
        if folded:
            compact_box=ui.side_box
            for compact in (True,False):
                f.click(("fold",))
                yield .65
                assert ui.folded==compact and ui.side_folded and ui.side_box==compact_box
    x,y=f.hit(key)
    start=ui.side_box
    f.g.invoke(None,f.ctx,f.event(x,y))
    # Leave room for the entire 800 px coast before the editor edge.
    for i in range(1,4):
        f.g.modal(None,f.ctx,f.event(x-70*i,y),set())
        yield .013
    f.g.exit(None,f.ctx,False)
    yield .12
    early=start[0]-ui.side_box[0]-210
    yield .48
    tail=start[0]-ui.side_box[0]-210
    assert early<tail<790, (early,tail)
    f.result["tail_px"]=round(800-tail,1)
    yield .93
    travel=start[0]-ui.side_box[0]
    assert 300<early<800,early
    assert abs(travel-1010)<1,(start,ui.side_box,travel)
    f.result["early_px"]=round(early,1)
    f.result["throw_px"]=round(travel-210,1)
    x,y=f.hit(key)
    f.g.invoke(None,f.ctx,f.event(x,y))
    for i in range(1,6):
        f.g.modal(None,f.ctx,f.event(x+40*i,y),set())
        yield .012
    f.g.exit(None,f.ctx,False)
    yield .04
    visible=ui.side_box
    x,y=f.hit(key)
    f.g.invoke(None,f.ctx,f.event(x,y))
    f.area.tag_redraw()
    yield .08
    assert abs(ui.side_box[0]-visible[0])<1
    f.g.modal(None,f.ctx,f.event(x+3,y),set())
    yield .1
    assert abs(ui.side_box[0]-visible[0]-3)<2
    f.g.exit(None,f.ctx,False)
    yield .4
    f.click(next(k for k,*_ in ui.hits if k[0]=="stopcolor"))
    yield .6
    assert p._wheel_active(ui)
    color=ui.sheet[3]["rgb"]
    wheel=ui.sheet_box
    for folded in (True,False):
        f.click(("wheel_fold",))
        yield .6
        assert abs(ui.sheet_box[3] - (72 if folded else 504)*min(ui.overlay_scale,f.region.width/376,f.region.height/520))<.01
        assert (ui.sheet_box[2]<wheel[2]-50) == folded
        assert abs(ui.sheet_box[0]+ui.sheet_box[2]-wheel[0]-wheel[2])<.01
        assert any(k[0]=="wheel" for k,*_ in ui.hits) != folded
        assert ui.sheet[3]["rgb"]==color
        a,b,d=[f.hit((name,)) for name in ("wheel_pick","wheel_fold","dismiss")]
        assert abs((b[0]-a[0])-(d[0]-b[0]))<=1 and a[1]==b[1]==d[1]
        previous=(ui.sheet_box,ui.side_box)
        assert not p._in_panel(1,1) and p._mask_at(f.ctx,1,1) is None
        for compact in (True,False):
            f.click(("fold",))
            yield .7
            assert ui.folded==compact and p._wheel_active(ui)
            assert ui.sheet[3]["folded"]==folded and (ui.sheet_box,ui.side_box)==previous
            assert f.hit(("wheel_fold",))
    f.click(("dismiss",))
    yield .3
    assert not p._wheel_active(ui)
    ui.color_position=(8*ui.overlay_scale,f.region.height-512*ui.overlay_scale)
    order=[]
    def trace(fn):
        def capture(*args,**kwargs):
            order.append((ui.anim.generation,fn.__name__))
            return fn(*args,**kwargs)
        return capture
    paint=p._notice_card,p._main_frame,p._tool_shell
    p._notice_card,p._main_frame,p._tool_shell=map(trace,paint)
    f.click(next(k for k,*_ in ui.hits if k[0]=="stopcolor"))
    yield .55
    for compact in (False,True):
        if compact:
            f.click(("wheel_fold",))
            yield .55
        assert f.hit(("wheel_drag",),.16)
        assert p._notice_opacity(boxes[0],ui.overlay_scale)<1.
        assert not ui.notice_boxes and not any(k==("render_now",) for k,*_ in ui.hits)
        assert p._inside(boxes[0],*f.hit(("wheel_drag",),.16))
        frame=[name for generation,name in order if generation==order[-1][0]]
        assert frame==["_notice_card","_main_frame","_tool_shell","_tool_shell"],frame
        assert ui.anim.channels[("notice_alpha","render_now")].x<.3
    p._notice_card,p._main_frame,p._tool_shell=paint
    f.click(("wheel_fold",))
    yield .55
    assert f.hit(("wheel_pick",)) and ui.sheet_box[3]>200*ui.overlay_scale
    stop=next(k for k,*_ in ui.hits if k[0]=="gpoint" and k[-1]=="color_a")
    # Put the picker beside the stop, so the press tests an exposed control.
    sx=next(x+w/2 for k,x,y,w,h,_ in ui.hits if k==stop)
    ui.sheet[3]["position"]=(sx+40*ui.overlay_scale,ui.sheet_box[1])
    f.area.tag_redraw()
    yield .15
    x,y=f.hit(stop)
    assert f.g.test_select(None,f.ctx,(x,y))==0 and ui.hover==stop
    f.g.invoke(None,f.ctx,f.event(x,y))
    assert ui.press==stop
    initial=layer.pos_a
    f.g.modal(None,f.ctx,f.event(x+22,y),set())
    assert layer.pos_a>initial
    f.g.exit(None,f.ctx,False)
    yield .5
    f.result["first_press_stop"]=True
    f.click(next(k for k,*_ in ui.hits if k[0]=="stopcolor"))
    yield .5
    assert p._wheel_active(ui)
    assert p.CCB_OT_pick_cancel.execute(None,f.ctx)=={"FINISHED"}
    assert not p._wheel_active(ui)
    for compact in (True,False):
        if not ui.inspector:
            p._inspect(f.settings,path)
            f.area.tag_redraw()
            yield .55
        f.click(next(k for k,*_ in ui.hits if k[0]=="stopcolor"))
        yield .5
        if compact:
            f.click(("wheel_fold",))
            yield .55
        assert p._wheel_active(ui)
        f.g.invoke(None,f.ctx,f.event(1,1))
        f.g.exit(None,f.ctx,False)
        yield .55
        assert not p._wheel_active(ui) and not ui.inspector
    def fold_in_place():
        left,width=ui.box[0],ui.box[2]
        samples=[]
        header=p._header
        def capture(c,settings,compact=False):
            samples.append((ui.box[0],ui.box[2],ui.box[3]))
            return header(c,settings,compact)
        p._header=capture
        try:
            f.click(("fold",))
            yield .65
        finally:
            p._header=header
        assert len({h for _,_,h in samples})>3
        drift=max(max(abs(x-left),abs(x+w-left-width)) for x,w,_ in samples)
        assert drift<.1,drift
        f.result.setdefault("main_drift_px",[]).append(drift)

    for compact in (False,True):
        if compact:
            yield from fold_in_place()
        start=ui.box
        x,y=f.hit(("main_drag",),.02)
        f.g.invoke(None,f.ctx,f.event(x,y))
        for i in range(1,5):
            f.g.modal(None,f.ctx,f.event(x-16*i,y),set())
            yield .014
        yield .12
        f.g.exit(None,f.ctx,False)
        yield .3
        assert abs(ui.box[0]-start[0]+64)<1,(start,ui.box)
        assert f.hit(("fold",)) and f.hit(("tab",0))
    yield from fold_in_place()
    assert not ui.folded and abs(ui.box[0]-start[0]+64)<1
    messages.clear()
    start=ui.box
    x,y=f.hit(("main_drag",),.02)
    f.g.invoke(None,f.ctx,f.event(x,y))
    for i in range(1,4):
        f.g.modal(None,f.ctx,f.event(x-70*i,y),set())
        yield .013
    f.g.exit(None,f.ctx,False)
    yield .6
    remaining=ui.box[0]-(start[0]-1010)
    assert 10<remaining<150,remaining
    yield .95
    assert abs(start[0]-ui.box[0]-1010)<1,(start,ui.box)
    f.result["main_throw_px"]=round(start[0]-ui.box[0]-210,1)
    f.click(("tab",1))
    yield .5
    assert ui.tab=="mask" and f.hit(("fold",))
    u=ui.overlay_scale
    right=f.region.width-ui.box[2]-8*u
    ui.main_position=(right,f.region.height-8*u)
    f.area.tag_redraw()
    yield .45
    resting=ui.box
    f.click(("fold",))
    yield .55
    frames=[]
    footer=p._footer
    def trace_footer(c,settings):
        footer(c,settings)
        if not c.dry and not c.squeeze:
            frames.append((ui.box,c.y))
    p._footer=trace_footer
    try:
        f.click(("fold",))
        yield .65
    finally:
        p._footer=footer
    assert frames and all(abs(box[0]-right)<.1 and abs(box[1]-bottom)<.1 for box,bottom in frames),frames[:3]
    rebound=resting[1]-min(bottom for _,bottom in frames)
    assert rebound>1.,(resting,frames[:3])
    f.result["footer_rebound_px"]=round(rebound,1)
    assert abs(resting[1]-ui.box[1])<.1
    f.result["ok"] = True


f.steps = exercise()
