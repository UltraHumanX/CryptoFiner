"""Real 2K project: warm cache cost during tab motion and immediate Global edit."""
import bpy, sys, importlib, tempfile, time, json, traceback
from pathlib import Path
from types import SimpleNamespace
root,source,out=map(Path,sys.argv[-3:])
burst="--burst" in sys.argv
sys.path.insert(0,str(root.parent))
addon=importlib.import_module(root.name)
addon.register()
bpy.ops.wm.open_mainfile(filepath=str(source),load_ui=True,use_scripts=False)
# Use the project test GPU where available, keeping other test hosts supported.
prefs=bpy.context.preferences.addons["cycles"].preferences
prefs.refresh_devices()
if any(d.type=="OPTIX" and "RTX 5080" in d.name for d in prefs.devices):
    prefs.compute_device_type="OPTIX"
    for device in prefs.devices:
        device.use=device.type=="OPTIX" and "RTX 5080" in device.name
    bpy.context.scene.cycles.device="GPU"
ctx=bpy.context
scene=ctx.scene
settings=scene.crypto_color
p,grade,ops=addon.panel,addon.grade,addon.ops
folder=tempfile.TemporaryDirectory()
settings.out_dir=folder.name
scene.cycles.samples=2
scene.cycles.use_denoising=False
area=max((a for w in ctx.window_manager.windows for a in w.screen.areas if a.type=="IMAGE_EDITOR"),key=lambda a:a.width*a.height)
window=next(w for w in ctx.window_manager.windows if area in w.screen.areas[:])
region=next(r for r in area.regions if r.type=="WINDOW")
g=p.CCB_GT_panel
clock=time.perf_counter
result={"frames":[],"warms":[],"cache_events":[],"startup_warms":[],"idle_ticks":[]}
record=False
original_warm=p.drag_preview.warmup
original_draw=p._draw_panel
original_tick=p._preview_idle_tick
def tick():
    value=original_tick()
    result["idle_ticks"].append(dict(at=clock(),revision=[grade._compositing["started"],grade._compositing["finished"]],busy=grade.busy(),value=value))
    return value
p._preview_idle_tick=tick
original_clear=p.drag_preview.clear_cache
def cache_snapshot(label):
    result["cache_events"].append(dict(label=label,tab=p.ui.tab,revision=[grade._compositing["started"],grade._compositing["finished"]],
        mask_version=ops.mask_map_version,ready={slot:entry[0] for slot,entry in p.drag_preview._ready.items()}))
def clear():
    if record:cache_snapshot("clear_cache")
    return original_clear()
p.drag_preview.clear_cache=clear
def warm(*args,**kwargs):
    start=clock()
    active=record
    state=p.ui
    spring=state.anim.pills.get(("tab",))
    tab,region_id,moving=state.tab,state.region,bool(spring and spring.moving)
    gen=[grade._compositing["started"],grade._compositing["finished"]]
    captured=any(v.press or (getattr(v,"drag_preview",None) and "released" not in v.drag_preview)
                 for v in p._views.values())
    settled=state.anim.settled()
    try:return original_warm(*args,**kwargs)
    finally:
        item=dict(tab=tab,region=region_id,at=start,ms=(clock()-start)*1000,
                  moving=moving,captured=captured,settled=settled,generation=gen,ready={slot:entry[0][1:] for slot,entry in p.drag_preview._ready.items()})
        result["warms" if active else "startup_warms"].append(item)
def draw(context):
    start=clock()
    original_draw(context)
    if record and context.region.as_pointer()==region.as_pointer():
        result["frames"].append(dict(at=start,ms=(clock()-start)*1000,tab=p.ui.tab,
                                     pos=getattr(p.ui,"tab_visual",None)))
p.drag_preview.warmup=warm
p._draw_panel=draw
def event(q):
    return SimpleNamespace(mouse_region_x=q[0],mouse_region_y=q[1],shift=False,alt=False,ctrl=False,type="MOUSEMOVE",value="PRESS")
def hit(key,frac=.5):
    for k,x,y,w,h,_ in reversed(p.ui.hits):
        q=(round(x+frac*w),round(y+h/2))
        if k==key and p._find(*q)[0]==key:return q
    raise AssertionError((key,p.ui.tab))
def click(key):
    q=hit(key)
    g.invoke(None,ctx,event(q))
    g.exit(None,ctx,False)
    if record:cache_snapshot("click "+str(key))
def exercise():
    global record
    bpy.ops.render.render()
    area.spaces.active.image=bpy.data.images["Render Result"]
    started=clock()
    while not ops.read_count or grade.busy() or clock()-started<1.:
        assert clock()-started<90
        yield .02
    p.ui.folded=False
    area.tag_redraw()
    yield .45
    p._focus_preview(p.ui)
    result["initial_ready"]=list(p.drag_preview._ready)
    result["initial_views"]=[dict(region=v.region,tab=v.tab,active=p._tab_motion_active(v),
        press=v.press,visual=getattr(v,"tab_visual",None),
        spring=repr([(k,s.x,s.v,s.target) for k,s in v.anim.pills.items()])) for v in p._views.values()]
    result["initial_active_regions"]=list(p._active_regions)
    result["initial_image"]=[area.spaces.active.image.name,ops.viewer_image().name]
    result["initial_focus"]=p._preview_focus_region
    result["initial_generation"]=[grade._compositing["started"],grade._compositing["finished"]]
    record=True
    for i in [1,0,2,0,1,0]:
        click(("tab",i))
        yield .42
    # Return from a different target and grab the Global control before
    # its tab transition settles.
    click(("tab",1))
    yield .42
    click(("tab",0))
    yield .025
    key=("slider","picture","g_exposure")
    q=hit(key,.7)
    cache_snapshot("before slider")
    old=settings.g_exposure
    start=clock()
    g.invoke(None,ctx,event(q))
    press_ms=(clock()-start)*1000
    preview=p.ui.drag_preview
    prepared=bool(preview and preview.get("prepared"))
    start=clock()
    g.modal(None,ctx,event((q[0]+14,q[1])),set())
    move_ms=(clock()-start)*1000
    result["drag_start"]=clock()
    result["drag_updates"]=[]
    last=clock()
    for i in range(48):
        start=clock()
        g.modal(None,ctx,event((q[0]+(i%24)-12,q[1])),set())
        result["drag_updates"].append(dict(at=start,interval=(start-last)*1000,ms=(clock()-start)*1000,preview=bool(p.ui.drag_preview),draws=p.drag_preview.draws,busy=grade.busy()))
        last=start
        area.tag_redraw()
        yield .012
    result["drag_end"]=clock()
    new=settings.g_exposure
    assert new!=old
    release=clock()
    g.exit(None,ctx,False)
    result["rapid"]=[]
    controls=("g_temperature","g_saturation","g_exposure")
    for j,prop in enumerate(controls*(4 if burst else 1)):
        yield .001 if burst else .06
        q=hit(("slider","picture",prop),.55)
        start=clock()
        g.invoke(None,ctx,event(q))
        entry=dict(press=(clock()-start)*1000,prepared=bool(p.ui.drag_preview and p.ui.drag_preview.get("prepared")),busy=grade.busy(),updates=[])
        entry["handoff_ms"]=(start-release)*1000
        last=clock()
        for i in range(12 if burst else 24):
            start=clock()
            g.modal(None,ctx,event((q[0]+i,q[1])),set())
            entry["updates"].append(dict(interval=(start-last)*1000,ms=(clock()-start)*1000,preview=bool(p.ui.drag_preview),draws=p.drag_preview.draws,busy=grade.busy()))
            last=start
            area.tag_redraw()
            yield .014
        release=clock()
        g.exit(None,ctx,False)
        result["rapid"].append(entry)
    if burst:
        result.update(prepared=prepared,press_ms=press_ms,move_ms=move_ms)
        assert prepared and press_ms<5.
        for item in result["rapid"]:
            assert item["prepared"] and item["press"]<5.,item
            assert all(sample["preview"] for sample in item["updates"]),item
            assert max(sample["interval"] for sample in item["updates"])<50.,item
        assert all(not w["captured"] and not w["moving"] for w in result["warms"])
        result["ok"]=True
        return
    p.ui.open["light"]=False
    p.ui.open["levels"]=True
    area.tag_redraw()
    yield .45
    q=hit(("graph",),.53)
    result["curve"]=[]
    for j in range(2):
        start=clock()
        g.invoke(None,ctx,event(q))
        entry=dict(press=(clock()-start)*1000,prepared=bool(p.ui.drag_preview and p.ui.drag_preview.get("prepared")),busy=grade.busy(),updates=[])
        last=clock()
        for i in range(20):
            start=clock()
            g.modal(None,ctx,event((q[0]+i%6,q[1]+(i%10)-5)),set())
            entry["updates"].append(dict(interval=(start-last)*1000,ms=(clock()-start)*1000,preview=bool(p.ui.drag_preview),draws=p.drag_preview.draws,busy=grade.busy()))
            last=start
            area.tag_redraw()
            yield .014
        g.exit(None,ctx,False)
        result["curve"].append(entry)
        yield .06
    p.ui.open["levels"]=False
    p.ui.open["light"]=True
    area.tag_redraw()
    yield .45
    record=False
    result.update(objects=len(settings.items),size=list(ops.viewer_image().size),press_ms=press_ms,move_ms=move_ms,prepared=prepared,old=old,new=new)
    assert prepared,"Global first edit was not prepared"
    assert press_ms<5.,press_ms
    assert not any(w["moving"] and w["ms"]>8. for w in result["warms"])
    # The next compositor generation must rebuild its ready state during
    # the idle time after a real edit, then preserve it across navigation.
    deadline=clock()+20.
    while grade.busy():
        assert clock()<deadline
        yield .025
    yield .9
    first_cache=p.drag_preview._ready.get("global")
    assert first_cache and first_cache[0][1:]==(grade._compositing["started"],grade._compositing["finished"])
    click(("tab",1))
    yield .55
    local=hit(("slider","mask",settings.index,"exposure"),.6)
    start=clock()
    g.invoke(None,ctx,event(local))
    local_press_ms=(clock()-start)*1000
    local_prepared=bool(p.ui.drag_preview and p.ui.drag_preview.get("prepared"))
    g.exit(None,ctx,True)
    click(("tab",0))
    yield .025
    q=hit(key)
    start=clock()
    g.invoke(None,ctx,event(q))
    second_press_ms=(clock()-start)*1000
    second_prepared=bool(p.ui.drag_preview and p.ui.drag_preview.get("prepared"))
    g.exit(None,ctx,True)
    result.update(local_prepared=local_prepared,local_press_ms=local_press_ms,
                  second_prepared=second_prepared,second_press_ms=second_press_ms)
    assert local_prepared and local_press_ms<5.,result
    assert second_prepared and second_press_ms<5.,result
    for entry in result["rapid"]+result["curve"]:
        assert entry["prepared"] and all(item["preview"] for item in entry["updates"]),entry
        assert max(item["interval"] for item in entry["updates"])<50,entry
    # Add a real selected effect on this private scene and warm every tab.
    item=settings.items[settings.index]
    idx=len(item.layers)
    layer=item.layers.add()
    layer.paint="SOLID"
    layer.enabled=True
    item.layer_index=idx
    global_index=len(settings.layers)
    global_layer=settings.layers.add()
    global_layer.paint="SOLID"
    global_layer.enabled=True
    settings.layer_index=global_index
    grade.request(scene)
    deadline=clock()+20.
    while grade.busy():
        assert clock()<deadline
        yield .025
    yield 1.1
    result["all_tab_slots"]=list(p.drag_preview._ready)
    assert {"global","local","layer","global_layer"}<=set(result["all_tab_slots"]),result["all_tab_slots"]
    result["immediate_tabs"]=[]
    for tab,key in ((2,("amount","mask",settings.index,f"layer:{idx}")),
                    (1,("slider","mask",settings.index,"exposure")),
                    (0,("slider","picture","g_exposure"))):
        click(("tab",tab))
        yield .012
        q=hit(key)
        start=clock()
        g.invoke(None,ctx,event(q))
        entry=dict(tab=tab,press=(clock()-start)*1000,prepared=bool(p.ui.drag_preview and p.ui.drag_preview.get("prepared")))
        if tab!=2:
            start=clock()
            g.modal(None,ctx,event((q[0]+10,q[1])),set())
            entry["move"]=(clock()-start)*1000
            entry["active"]=bool(p.ui.drag_preview)
            area.tag_redraw()
            yield .016
        g.exit(None,ctx,tab==2)
        result["immediate_tabs"].append(entry)
        assert entry["prepared"] and entry["press"]<8.,entry
    # Dragging a switch changes state only once when released and allows
    # reversing, releasing outside, and cancelling.
    p.ui.open["background"]=True
    p.ui.open["light"]=False
    scene.ccb_preview.enabled=False
    area.tag_redraw()
    yield .45
    key=("bg_enable",)
    result["switch"]=[]
    for dx,cancel,expected in ((35,False,True),(-35,True,True),(-35,False,False),(0,False,True)):
        q=hit(key,.96)
        g.invoke(None,ctx,event(q))
        assert p.ui.gesture.key==key and p.ui.gesture.held
        g.modal(None,ctx,event((q[0]+dx,q[1])),set())
        pull=p.ui.gesture.pull_x
        if dx:assert pull*dx>0
        g.exit(None,ctx,cancel)
        assert not p.ui.gesture.held and p.ui.anim.bubbles[key].moving
        result["switch"].append(dict(dx=dx,cancel=cancel,state=bool(scene.ccb_preview.enabled),pull=pull,impulse=True))
        assert scene.ccb_preview.enabled==expected,result["switch"]
        yield .12
    # The header grows from a point. Rows enter at native scale as it unfolds.
    global_layer.paint="GRADIENT"
    p.ui.open["gradients"]=True
    p.ui.open["background"]=False
    path=("picture",f"layer:{global_index}")
    p._inspect(settings,path)
    area.tag_redraw()
    result["inspector"]=[]
    reveal=[]
    for i in range(52):
        yield .012
        box=p.ui.side_box
        if not box:continue
        close=next((h for h in p.ui.hits if h[0]==("close_inspector",)),None)
        slider=next((h for h in p.ui.hits if h[0]==("slider",)+path+("angle",)),None)
        assert close
        progress=p.ui.anim.channels["inspector"].x
        reveal.append((progress,box,slider is not None))
        if not slider:
            continue
        assert abs(slider[5][1]/close[3]-124/40)<.001
        result["inspector"].append(dict(box=box,progress=p.ui.anim.channels["inspector"].x,close=close[1:5],slider=slider[1:5],track_width=slider[5][1]))
    assert len(result["inspector"])>20
    # The angle track is near the bottom and cannot accept input before
    # the growing surface reaches it.
    bottom=result["inspector"][-1]["slider"][1]
    assert all(visible or box[1]>=bottom-.1 for _,box,visible in reveal),reveal
    assert min(box[3] for _,box,_ in reveal)<reveal[-1][1][3]*.6
    assert 1.02<max(f["progress"] for f in result["inspector"])<1.06
    widths=[f["box"][2] for f in result["inspector"]]
    assert max(widths)>min(widths)*1.01
    heights=[box[3] for _,box,_ in reveal]
    assert max(heights)>min(heights)*1.1
    for values in ([f["close"][2] for f in result["inspector"]],
                   [f["track_width"] for f in result["inspector"]],
                   [f["box"][0]+f["box"][2] for f in result["inspector"]]):
        assert max(values)-min(values)<.01,values
    p._close_inspector()
    area.tag_redraw()
    yield .06
    assert not any(h[0]==("close_inspector",) for h in p.ui.hits)
    p._inspect(settings,path)
    area.tag_redraw()
    started=clock()
    while p.ui.anim.channels["inspector"].moving:
        assert clock()-started<1.2
        yield .02
    assert p.ui.side_box and p.ui.inspector==path
    assert p.ui.anim.channels["inspector"].x==1.
    # Blank Image Editor clicks must be selectable by the gizmo even when
    # no mask is under the pointer. The gradient handles still take priority.
    def empty_point():
        for x in range(24,region.width-24,72):
            for y in range(24,region.height-24,72):
                if not p._in_panel(x,y) and p._find(x,y)[0] is None and p._mask_at(ctx,x,y) is None:
                    return x,y
        raise AssertionError("No blank editor point")
    handle=next((h for h in p.ui.hits if h[0]==("hstart",)
                 and not p._in_panel(h[1]+h[3]/2,h[2]+h[4]/2)),None)
    assert handle is not None
    q=hit(handle[0])
    assert g.test_select(None,ctx,q)==0
    g.invoke(None,ctx,event(q))
    assert p.ui.inspector==path
    g.exit(None,ctx,True)
    result["blank_dismiss"]=[]
    for paint in ("GRADIENT","SOLID","IMAGE"):
        global_layer.paint=paint
        p._inspect(settings,path)
        area.tag_redraw()
        yield .14
        q=empty_point()
        if paint=="IMAGE":
            click(("choice","paint")+path)
            yield .12
            assert p.ui.sheet is not None
        assert g.test_select(None,ctx,q)==0
        g.invoke(None,ctx,event(q))
        assert p.ui.inspector is None and p.ui.sheet is None and p.ui.edit is None
        assert p.ui.closing_side is not None
        g.exit(None,ctx,False)
        assert g.test_select(None,ctx,q)==-1
        result["blank_dismiss"].append(dict(paint=paint,point=q,closed=True))
        yield .12
    # Local gradient handles: repeated real pointer motion while the previous
    # compositor generation may still be pending.
    item=settings.items[settings.index]
    layer.paint="GRADIENT"
    layer.enabled=True
    item.layer_index=idx
    grade.request(scene)
    p.ui.tab="layers"
    local_path=("mask",settings.index,f"layer:{idx}")
    p._inspect(settings,local_path)
    area.tag_redraw()
    deadline=clock()+20.
    while grade.busy():
        assert clock()<deadline
        yield .025
    yield .9
    result["gradient_drags"]=[]
    for j,key in enumerate((("hstart",),("hend",),("hmiddle",),("hstart",),("gpoint",)+local_path+("color_a",))):
        q=hit(key)
        start=clock()
        g.invoke(None,ctx,event(q))
        entry=dict(key=key,press_ms=(clock()-start)*1000,
            prepared=bool(p.ui.drag_preview and p.ui.drag_preview.get("prepared")),
            active=bool(p.ui.drag_preview),busy=grade.busy(),updates=[])
        entry["handoff_ms"]=(start-release)*1000
        last=clock()
        for i in range(12 if burst else 24):
            start=clock()
            g.modal(None,ctx,event((q[0]+i*2,q[1]+i)),set())
            entry["updates"].append(dict(interval=(start-last)*1000,ms=(clock()-start)*1000,
                preview=bool(p.ui.drag_preview),draws=p.drag_preview.draws,busy=grade.busy()))
            last=start
            area.tag_redraw()
            yield .014
        g.exit(None,ctx,False)
        result["gradient_drags"].append(entry)
        assert entry["prepared"] and entry["press_ms"]<8.,entry
        assert all(m["preview"] for m in entry["updates"]),entry
        assert entry["updates"][-1]["draws"]>entry["updates"][0]["draws"],entry
        assert max(m["interval"] for m in entry["updates"])<50.,entry
        yield .06
    deadline=clock()+20.
    while grade.busy():
        assert clock()<deadline
        yield .025
    yield .45
    # Confirm the last carried geometry and stop reach the actual compositor.
    node=grade.tree_of(scene).nodes[grade.PREFIX+f"Layer {settings.index} {idx}"]
    size=scene.render.resolution_x,scene.render.resolution_y
    x,y,_,_,_,_=grade.gradient_line(layer,item.bbox,size)
    center=tuple(node.inputs["Center"].default_value)
    assert max(abs(a-b) for a,b in zip(center,(x/size[0],y/size[1],0.)))<1.e-5
    points=grade.gradient_points(layer)
    slope=1./max(points[1][1]-points[0][1],1.e-4)
    assert abs(node.inputs["Slope 0"].default_value-slope)<1.e-4
    assert abs(node.inputs["Shift 0"].default_value+points[0][1]*slope)<1.e-4
    result["gradient_commit"]=dict(center=center,stop=points[0][1],generation=grade._compositing["finished"])
    assert all(not w["captured"] and not w["moving"] and w["settled"]
               for w in result["warms"]),result["warms"]
    result["ok"]=True
steps=exercise()
def run():
    try:
        with ctx.temp_override(window=window,area=area,region=region):
            p._here(ctx)
            return next(steps)
    except StopIteration:pass
    except Exception:result["error"]=traceback.format_exc()
    out.write_text(json.dumps(result,indent=2),encoding="utf-8")
    print("WARM", {k:v for k,v in result.items() if k not in ("frames","warms","startup_warms","idle_ticks","cache_events","rapid","curve","drag_updates","inspector","gradient_drags")},flush=True)
    bpy.ops.wm.quit_blender()
bpy.app.timers.register(run,first_interval=1.5)
