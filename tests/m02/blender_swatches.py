"""Run with the same arguments as blender_rapid_tabs.py."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import blender_rapid_tabs as f


def exercise():
    p, settings = f.p, f.settings
    def type_key(key,ch=""):
        op=f.SimpleNamespace(state=p.ui,edit=p.ui.entry,scene_id=f.scene.as_pointer(),area_id=f.area.as_pointer())
        op.cancel=lambda ctx:p.CCB_OT_edit_field.cancel(op,ctx)
        event=f.event(0,0)
        event.type,event.unicode,event.oskey=key,ch,False
        return p.CCB_OT_edit_field.modal(op,f.ctx,event)
    p.ui.folded = False
    p.ui.tab = "picture"
    index = len(settings.layers)
    layer = settings.layers.add()
    layer.paint = "GRADIENT"
    layer.enabled = True
    layer.color_a = (.13, .37, .69)
    settings.layer_index = index
    path = ("picture", f"layer:{index}")
    p.ui.open["gradients"] = True
    p._inspect(settings, path)
    f.area.tag_redraw()
    yield .8
    def palette():return [p._hex(c) for c in p._colors(settings)]
    row = ("selectlayer", *path)
    previous = p.ui.hover
    try:
        p.ui.hover=("open_dir","footer")
        assert f.hit(p.ui.hover) and not p.Canvas.hovered(None,("open_dir",))
        for prefix in [("selectlayer",), ("visible",), ("amount",), ("more",), ("choice", "mode")]:
            p.ui.hover = (*prefix, *path)
            assert p.Canvas.hovered(None, row)
            assert not p.Canvas.hovered(None, ("selectlayer", "picture", "layer:999"))
    finally:
        p.ui.hover = previous
    original = palette()
    color = tuple(layer.color_a)
    later=p._later
    try:
        p._later=lambda callback:None
        for prop in ("alpha_a","alpha_b"):
            assert f.hit(("number",*path,prop))
            assert not any(h[0]==("slider",*path,prop) for h in p.ui.hits)
        key=("slider_number",*path,"angle")
        hit=next(h for h in p.ui.hits if h[0]==key)
        track=next(h for h in p.ui.hits if h[0]==("slider",*path,"angle"))
        assert hit[1]-track[1]-track[3]>10*p.ui.overlay_scale
        # A synthetic hit does not set Blender's native gizmo highlight.
        p.ui.keep_hover=f.time.perf_counter()+.25
        f.g.test_select(None,f.ctx,f.hit(key))
        f.area.tag_redraw()
        yield .06
        assert ("hover",key) in p.ui.anim.bubbles
        assert next(h[1:5] for h in p.ui.hits if h[0]==key)==hit[1:5]
        assert not p.Canvas.hovered(None,("number",*path,"angle"))
        f.click(key)
        assert ("input",key) in p.ui.anim.bubbles
        yield .25
        assert p.ui.entry["field"]==hit[1:5]
        assert type_key("ESC")=={"CANCELLED"}
        pos=("number",*path,"pos_a")
        previous_pos=layer.pos_a
        draw_percent=p._scrub_cell
        labels=[]
        def capture(canvas,token,box,fraction,label,*args,**kwargs):
            if token==pos:labels.append((label,fraction))
            draw_percent(canvas,token,box,fraction,label,*args,**kwargs)
        try:
            p._scrub_cell=capture
            layer.pos_a=11.3
            f.area.tag_redraw()
            yield .2
            assert labels and all(text=="11%" and abs(fill-.113)<1e-6 for text,fill in labels),labels
            f.click(pos)
            assert p.ui.entry["text"]=="11.3"
            assert type_key("ESC")=={"CANCELLED"}
            assert abs(layer.pos_a-11.3)<.001
        finally:
            p._scrub_cell=draw_percent
            layer.pos_a=previous_pos
    finally:p._later=later
    for stop in ("color_b","color_a"):
        key=("stoprow",*path,stop)
        f.click(key)
        yield .3
        assert p.ui.stop==stop and not p.ui.entry
        assert p.ui.anim.states[(p.ui.region,"checked",key)][1]==1.
    f.click(("stopcolor", *path, "color_a"))
    yield .4
    assert p.ui.target==(path,"color_a") and not p.ui.entry and p._wheel_active(p.ui)
    state=p.ui.sheet[3]
    # Check the actual GPU input, including a reversal through black.
    original_shape=p.Canvas.shape
    fills={}
    def capture(canvas,*args,**kwargs):
        if kwargs.get("dash") in (-6.,-7.):
            fills[kwargs["dash"]]=args[4][:3]
        return original_shape(canvas,*args,**kwargs)
    h,s,initial=state["hsv"]
    p.Canvas.shape=capture
    try:
        for value in (1.,.5,0.,initial):
            fills.clear()
            p._wheel_write(settings,state,p.colorsys.hsv_to_rgb(h,s,value),(h,s,value))
            f.area.tag_redraw()
            yield .12
            assert fills[-6.]==(value,)*3, (value,fills)
            assert fills[-7.]==p.colorsys.hsv_to_rgb(h,s,1.)
            assert state["hsv"]==(h,s,value)
    finally:
        p.Canvas.shape=original_shape
    assert p._find(1,1)[0]==("outside_sheet",)
    left=p.ui.sheet_box[0]
    x,y=f.hit(("wheel_drag",))
    f.g.invoke(None,f.ctx,f.event(x,y))
    f.g.modal(None,f.ctx,f.event(x+36,y-20),set())
    f.g.exit(None,f.ctx,False)
    yield .3
    assert abs(p.ui.sheet_box[0]-left-36)<2
    saved_position=p.ui.sheet_box[:2]
    # Moving between the grip and its own track keeps the same hit key.
    redraws=[]
    area=f.SimpleNamespace(regions=f.area.regions,tag_redraw=lambda:redraws.append(True))
    ctx=f.SimpleNamespace(area=area,region=f.region,scene=f.scene)
    for part in ("hs","v"):
        key=("wheel",part)
        cx,cy,r,px,py,radius,_=next(h[-1] for h in p.ui.hits if h[0]==key)
        away=(round(px),round(cy+(-.6 if py>=cy else .6)*r))
        center=(round(px),round(py))
        assert p._find(*away)[0]==p._find(*center)[0]==key
        p.ui.keep_hover=f.time.perf_counter()+1.5
        for point,hot in ((away,False),(center,True),(away,False),(center,True)):
            redraws.clear()
            f.g.test_select(None,ctx,point)
            assert redraws,(key,point,hot)
            f.area.tag_redraw()
            yield .11
            assert (key in p.ui.anim.hovered)==hot
        redraws.clear()
        f.g.test_select(None,ctx,(center[0]+1,center[1]))
        assert not redraws
    assert tuple(layer.color_a)==color
    probe=[]
    def check_loupe():
        if probe:return
        before=p.ui.pick
        try:
            canvas=p.Canvas(f.region,1.)
            canvas.dry=False
            p.ui.pick={"pixels":p.np.ones((9,9,4),p.np.float32),"premul":False}
            for px in (0,4,8):p._loupe(canvas,px,px,10,10,8)
            for scale in (.75,1.,1.5,2.):
                canvas.u=scale
                for w,h,size in ((46,26,13),(60,24,11),(68,38,14),(170,38,14)):
                    box=(10,10,w*scale,h*scale)
                    for anchor in (0,20):
                        shapes=[]
                        canvas.shape=lambda *args,**kw:shapes.append(args)
                        entry=dict(text="9"*20,pos=20,anchor=anchor,all=False,error="")
                        p._draw_input(canvas,entry,box,size)
                        assert len(shapes)==2
                        x,y,width,height=shapes[-1][:4]
                        radius=h*scale/2
                        for xx in (x,x+width):
                            edge=max(0.,radius-min(xx-10,10+w*scale-xx))
                            assert p.math.hypot(edge,height/2)<=radius-2*scale
                        assert abs(y+height/2-10-radius)<.001
            probe.append(True)
        except Exception as exc:probe.append(repr(exc))
        finally:p.ui.pick=before
    editor=f.bpy.types.SpaceImageEditor
    token=editor.draw_handler_add(check_loupe,(),"WINDOW","POST_PIXEL")
    try:
        f.area.tag_redraw()
        yield .35
    finally:editor.draw_handler_remove(token,"WINDOW")
    assert probe==[True],probe
    later=p._later
    try:
        p._later=lambda callback:None
        for value in ("75","100"):
            f.click(("wheel_channel",3))
            yield .15
            assert p.ui.entry["field"][2]<100*p.ui.overlay_scale
            for ch in value:type_key("TEXTINPUT",ch)
            assert type_key("RET")=={"FINISHED"}
            assert layer.alpha_a==int(value)
        f.click(("wheel_channel",0))
        type_key("TEXTINPUT","999")
        assert type_key("RET")=={"RUNNING_MODAL"} and p.ui.entry["error"]
        assert type_key("ESC")=={"CANCELLED"} and tuple(layer.color_a)==color
    finally:p._later=later
    assert not any(key[0]=="wheel_done" for key,*_ in p.ui.hits)
    for mode in ("RGB","HSL","HSV"):
        f.click(("wheel_mode",))
        yield .3
        f.click(("wheel_type",mode))
        yield .3
        assert state["mode"]==mode and tuple(layer.color_a)==color
    for i in range(4):
        x,y=f.hit(("wheel_channel",i))
        f.g.invoke(None,f.ctx,f.event(x,y))
        f.g.modal(None,f.ctx,f.event(x-25,y),set())
        if i==3:assert 0<layer.alpha_a<100
        else:assert tuple(layer.color_a)!=color
        f.g.exit(None,f.ctx,True)
        assert tuple(layer.color_a)==color and layer.alpha_a==100
    x,y=f.hit(("wheel","hs"))
    f.g.invoke(None,f.ctx,f.event(x+36,y))
    f.g.modal(None,f.ctx,f.event(x,y+48),set())
    assert tuple(layer.color_a)!=color
    f.g.modal(None,f.ctx,f.event(x+200,y+200),set())
    assert state["hsv"][1]==1.
    yield .15
    cx,cy,r,px,py,*_=next(h[-1] for h in p.ui.hits if h[0]==("wheel","hs"))
    assert abs(px-cx-r)<.01 and abs(py-cy-r)<.01
    f.g.exit(None,f.ctx,True)
    assert tuple(layer.color_a)==color
    f.click(("dismiss",))
    yield .4
    pending = []
    later = p._later
    try:
        p._later = pending.append
        f.click(("stophex", *path, "color_a"))
        assert p.ui.entry["target"] == (path, "color_a") and len(pending) == 1
        assert p.ui.entry["text"] == p._hex(color)
        yield .5
        assert p.ui.entry["field"]==next(h[1:5] for h in p.ui.hits if h[0]==("stophex",*path,"color_a"))
        assert "OK" not in p.ui.entry
        type_key("TEXTINPUT","12345678901234567890")
        yield .2
        assert p.ui.entry["offset"]>0
        assert type_key("ESC")=={"CANCELLED"}
        # A destructive preset replacement still uses the animated confirmation.
        p._entry("example","preset","LOOK",("looks",))
        p.ui.entry.update(confirm="example",error="This preset already exists")
        p.ui.anim.visibility("entry_popup",True,p.motion.MENU,restart=True)
        f.area.tag_redraw()
        yield .5
        assert p.ui.entry.get("OK") and p.ui.entry.get("Cancel")
        assert type_key("ESC")=={"CANCELLED"}
        yield .5
        assert not p.ui.exiting
    finally:
        p._later = later
    plus = ("gpick", *path)
    alphas=[]
    header=p._tool_shell
    painter=p._action_atom
    def observe_shell(c,*args,**kw):
        if not c.dry and args[3]=="Add Color":alphas.append(0.)
        return header(c,*args,**kw)
    def observe_add(c,key,*args,**kw):
        if key==("wheel_add",) and not c.dry:alphas[-1]=c.alpha
        return painter(c,key,*args,**kw)
    p._tool_shell=observe_shell
    p._action_atom=observe_add
    try:
        f.click(plus)
        yield .55
    finally:
        p._tool_shell=header
        p._action_atom=painter
    assert alphas and max(alphas)>.99
    visible=next(i for i,a in enumerate(alphas) if a>.95)
    assert min(alphas[visible:])>.9,alphas
    f.result["palette_frames"]=len(alphas)
    assert p._wheel_active(p.ui) and palette()==original
    assert all(abs(a-b)<1. for a,b in zip(saved_position,p.ui.sheet_box))
    f.click(("wheel","v"))
    assert tuple(layer.color_a)==color
    p.CCB_OT_pick_cancel.execute(None,f.ctx)
    yield .4
    assert palette()==original
    chosen = (.21, .51, .93)
    add = f.bpy.ops.crypto_color.add_swatch
    assert add(color=chosen) == {"FINISHED"}
    assert palette() == original + [p._hex(chosen)] and tuple(layer.color_a) == color
    assert add(color=chosen) == {"CANCELLED"}
    f.area.tag_redraw()
    yield .3
    for key in [("gcolor", *path, 0), plus]:
        event = f.event(*f.hit(key))
        event.type = "RIGHTMOUSE"
        assert p.CCB_OT_swatch_menu.invoke(None, f.ctx, event) == {"FINISHED"}
        yield .35
        f.click(("option", 0))
        yield .35
        if key != plus:
            assert palette() == original[1:] + [p._hex(chosen)]
    assert palette() == original and tuple(layer.color_a) == color
    for i in range(22):
        assert p._edit_palette(settings, "add", rgb=((i+1)/255., .3, .7))
    f.area.tag_redraw()
    yield .45
    cells = [f.hit(("gcolor", *path, i)) for i in range(len(palette()))] + [f.hit(plus)]
    assert len(set(y for x, y in cells)) >= 3
    assert len(set(cells)) == len(cells)
    rows = {}
    for x,y in cells:
        rows.setdefault(y, []).append(x)
    columns = next(iter(rows.values()))
    assert all(xs == columns[:len(xs)] for xs in rows.values())
    pick_x, pick_y = f.hit(("pipette", *path))
    assert all(x < pick_x for x,y in cells if y == pick_y)
    assert p._edit_palette(settings, "restore")
    f.click(plus)
    yield .4
    f.click(("wheel","hs"))
    expected=p._hex(p.ui.sheet[3]["rgb"])
    f.click(("wheel_add",))
    yield .3
    assert p._wheel_active(p.ui) and palette()==original+[expected]
    p._wheel_write(settings,p.ui.sheet[3],(.32,.54,.79))
    f.click(("wheel_add",))
    yield .3
    assert p._wheel_active(p.ui) and palette()==original+[expected,p._hex((.32,.54,.79))]
    p._wheel_write(settings,p.ui.sheet[3],(.18,.37,.67))
    f.click(("dismiss",))
    yield .4
    assert palette()==original+[expected,p._hex((.32,.54,.79))] and tuple(layer.color_a)==color
    assert p._edit_palette(settings,"restore")
    f.click(("gswap",*path))
    yield .5
    assert tuple(layer.color_b)==color
    assert p._ease((p.ui.region,"swap_turn",path),1.,.25)==1.
    f.click(("gbar",*path))
    assert len(layer.stops)==1 and 0 in p.ui.stop_changes
    yield .45
    assert not p.ui.stop_changes
    row=next(h for h in p.ui.hits if h[0]==("stoprow",*path,0))
    assert abs(row[4]-32*p.ui.overlay_scale)<.01
    for suffix,owner,delta in [(("pos_a",),layer,32),(("pos_b",),layer,-32),
                               (("stop",0,"position"),layer.stops[0],32)]:
        key=("number",*path,*suffix)
        original_position=getattr(owner,key[-1])
        for fine in (False,True):
            x,y=f.hit(key)
            f.g.invoke(None,f.ctx,f.event(x,y))
            event=f.event(x+delta,y)
            event.shift=fine
            f.g.modal(None,f.ctx,event,set())
            expected=original_position+delta/(124*p.ui.overlay_scale)*(10 if fine else 100)
            assert abs(getattr(owner,key[-1])-expected)<.01 and not p.ui.entry
            f.g.exit(None,f.ctx,True)
            assert getattr(owner,key[-1])==original_position
    f.click(("stopdel",*path,0))
    assert not layer.stops and -1 in p.ui.stop_changes
    yield .05
    assert not any(h[0][0]=="stopdel" for h in p.ui.hits)
    # Reuse the deleted index before the previous row has finished retiring.
    f.click(("gbar",*path))
    assert 0 in p.ui.stop_changes and len(layer.stops)==1
    yield .1
    p._remove_stop(f.scene,layer,0)
    f.area.tag_redraw()
    yield .45
    assert not p.ui.stop_changes
    layer.paint="SOLID"
    p.ui.stop="color_b"
    f.area.tag_redraw()
    yield .35
    for fraction in (.25,.90):
        key=("solidpick",*path)
        point=f.hit(key,fraction)
        f.g.invoke(None,f.ctx,f.event(*point))
        f.g.exit(None,f.ctx,False)
        yield .4
        assert p._wheel_active(p.ui) and not p.ui.entry
        assert not any(h[0][0] in {"sv","huebar","hexedit"} for h in p.ui.hits)
        state=p.ui.sheet[3]
        assert state["target"]==(path,"color_a") and state["alpha_prop"]=="opacity"
        assert f.hit(("wheel_hex",)) and f.hit(("wheel_channel",3))
        old_alpha=layer.opacity
        p._wheel_channel(settings,state,3,.37)
        assert layer.opacity==37 and layer.alpha_a==100
        p._wheel_channel(settings,state,3,old_alpha/100)
        f.click(("dismiss",))
        yield .35
    assert f.hit(("pipette",*path))
    f.click(("gcolor",*path,0))
    assert p._hex(layer.color_a)==palette()[0] and tuple(layer.color_b)==color
    f.click(plus)
    yield .4
    assert p._wheel_active(p.ui) and p.ui.sheet[3]["alpha"]==layer.opacity
    p.CCB_OT_pick_cancel.execute(None,f.ctx)
    assert palette()==original
    bg=f.scene.ccb_preview
    bg.paint="SOLID"
    p._act(f.ctx,("solidpick","bg",0))
    assert p._wheel_active(p.ui) and p.ui.sheet[3]["alpha"] is None
    assert p.ui.sheet[3]["target"]==(("bg",0),"color_a")
    p.CCB_OT_pick_cancel.execute(None,f.ctx)
    f.result["ok"] = True


f.steps = exercise()
