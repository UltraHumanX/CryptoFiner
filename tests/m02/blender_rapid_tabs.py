import bpy, sys, importlib, os, tempfile, time, json, traceback
from pathlib import Path
from types import SimpleNamespace
root, source, output=map(Path,sys.argv[-3:])
sys.path.insert(0,str(root.parent))
addon=importlib.import_module(root.name); addon.register()
bpy.ops.wm.open_mainfile(filepath=str(source),load_ui=True,use_scripts=False)
scene=bpy.context.scene
settings=scene.crypto_color
p,grade,ops=addon.panel,addon.grade,addon.ops
if output_dir:=os.environ.get("CF_TEST_OUTPUT"):
    Path(output_dir).mkdir(parents=True,exist_ok=False)
    folder=SimpleNamespace(name=output_dir)
else:
    folder=tempfile.TemporaryDirectory()
settings.out_dir=folder.name
scene.cycles.samples=2
scene.cycles.use_denoising=False
area=max((a for w in bpy.context.window_manager.windows for a in w.screen.areas if a.type=="IMAGE_EDITOR"),key=lambda a:a.width*a.height)
window=next(w for w in bpy.context.window_manager.windows if area in w.screen.areas[:])
region=next(r for r in area.regions if r.type=="WINDOW")
ctx=bpy.context
g=p.CCB_GT_panel
result={}
rects={}
original_flex=p._flex
original_shape=p.Canvas.shape
original_pills=p._pills
original_slider=p._slider
original_elastic=p._elastic
painting=None
def capture_shape(c,x,y,w,h,fill,*args,**kwargs):
    if painting=="tab" and fill is p.PILL_ON:
        rects["pill"]=(x,y,w,h)
    elif painting=="slider":
        if fill is p.TEXT:rects["white"]=(x,y,w,h)
        elif fill[:3]==p.FILLED[:3] and 0<fill[3]<.20:
            rects["halo"]=(x,y,w,h)
    elif painting=="button":
        rects["button"]=(x,y,w,h)
    return original_shape(c,x,y,w,h,fill,*args,**kwargs)
def capture_flex(c,key,x,y,w,h,*args,**kwargs):
    result=original_flex(c,key,x,y,w,h,*args,**kwargs)
    if key and (key[0]=="tab" or key==("slider","picture","g_exposure")):
        rects[key[0]+"_flex"]=((x,y,w,h),result)
    return result
def capture_pills(c,key,*args,**kwargs):
    global painting
    painting="tab" if key==("tab",) and not c.dry else None
    try:return original_pills(c,key,*args,**kwargs)
    finally:painting=None
def capture_slider(c,path,spec):
    global painting
    painting="slider" if path==("picture",) and spec[0]=="g_exposure" and not c.dry else None
    try:return original_slider(c,path,spec)
    finally:painting=None
def capture_elastic(c,key,*args,**kwargs):
    global painting
    painting="button" if key==("compare",) and not c.dry else None
    try:return original_elastic(c,key,*args,**kwargs)
    finally:painting=None
p.Canvas.shape=capture_shape
p._flex=capture_flex
p._pills=capture_pills
p._slider=capture_slider
p._elastic=capture_elastic
def event(x,y):
    return SimpleNamespace(mouse_region_x=x,mouse_region_y=y,shift=False,alt=False,ctrl=False,type="MOUSEMOVE",value="PRESS")
def hit(key,frac=.5):
    for k,x,y,w,h,d in reversed(p.ui.hits):
        if k==key:
            q=(round(x+w*frac),round(y+h/2))
            if p._find(*q)[0]==key:return q
    raise AssertionError((key,p.ui.tab))
def click(key):
    q=hit(key)
    g.invoke(None,ctx,event(*q))
    g.exit(None,ctx,False)


def check_divider_gap(key, section, inset=0):
    """Measure from the resting paint to the near edge of the next divider."""
    u=p.ui.overlay_scale
    _,_,bottom,*_=next(h for h in p.ui.hits if h[0]==key)
    _,_,y,_,height,_=next(h for h in p.ui.hits if h[0]==("section",section))
    gap=(bottom-y-height)/u+inset-2
    assert abs(gap-16)<.1,(key,gap)
    result.setdefault("divider_gaps",{})[key[0]]=round(gap,2)


def right_click_point(index, point):
    """Use the current graph bounds after a reveal, edit or scroll."""
    x,y,w,h,channel,owner,_=next(d for k,*_,d in p.ui.hits if k==("graph",))
    assert owner==index
    a,b=grade.curve_node(scene,index).mapping.curves[channel].points[point].location
    q=round(x+w*a),round(y+h*b)
    assert p._find(*q)[0]==("graph",),q
    e=event(*q)
    e.type="RIGHTMOUSE"
    assert p.CCB_OT_swatch_menu.invoke(None,ctx,e)=={"FINISHED"}


def ease(t):
    return t*t*(3-2*t)


def glide(origin, dx, dy, frames=60):
    # Never skip a sample to catch up after a stall. Measure actual event cadence.
    gaps, calls = [], []
    for i in range(1, frames+1):
        t = ease(i/frames)
        start = time.perf_counter()
        g.modal(None, ctx, event(round(origin[0]+dx*t), round(origin[1]+dy*t)), set())
        calls.append(1000*(time.perf_counter()-start))
        area.tag_redraw()
        yield max(.001, 1/60-(time.perf_counter()-start))
        gaps.append(1000*(time.perf_counter()-start))
    result.setdefault("motion", []).append(dict(control=str(p.ui.press), samples=frames,
        p95_ms=round(sorted(gaps)[int(.95*(frames-1))],2), worst_ms=round(max(gaps),2),
        over33=sum(v>33 for v in gaps), over100=sum(v>100 for v in gaps)))
    return max(calls)


def exercise():
    bpy.ops.render.render()
    area.spaces.active.image=bpy.data.images["Render Result"]
    started=time.perf_counter()
    while not ops.read_count or grade.busy() or time.perf_counter()-started<.8:
        assert time.perf_counter()-started<90
        yield .02
    p.ui.folded=False
    area.tag_redraw()
    yield .2
    for i in [0,2,1,0,1,0,1,0,1,0]:
        click(("tab",i))
        yield .015
    assert p.ui.tab=="picture"
    key=("slider","picture","g_exposure")
    q=hit(key,.7)
    old=settings.g_exposure
    start=time.perf_counter()
    g.invoke(None,ctx,event(*q))
    press_ms=(time.perf_counter()-start)*1000
    preview=p.ui.drag_preview
    assert preview and preview.get("prepared"),str(preview)[:300]
    move_ms=yield from glide(q,14,0,18)
    assert settings.g_exposure!=old
    g.exit(None,ctx,False)
    result.update(objects=len(settings.items),size=list(ops.viewer_image().size),press_ms=press_ms,move_ms=move_ms,prepared=True,old=old,new=settings.g_exposure)
    yield .45
    # Exercise directional overgrip with a true captured tab at each end.
    tabs=[]
    for index,direction in ((0,-1),(2,1)):
        click(("tab",index))
        yield .40
        rest=rects["pill"]
        q=hit(("tab",index))
        g.test_select(None,ctx,q)
        g.invoke(None,ctx,event(*q))
        yield from glide(q,direction*160,24,36)
        yield .07
        base,shape=rects["tab_flex"]
        dy=shape[1]+shape[3]/2-base[1]-base[3]/2
        yield .17
        base,shape=rects["tab_flex"]
        displacement=(shape[0]-base[0]) if direction<0 else (shape[0]+shape[2]-base[0]-base[2])
        assert direction*displacement>2.,(index,base,shape)
        assert abs(dy)<.001,(index,dy)
        g.exit(None,ctx,False)
        yield .40
        landed=rects["pill"]
        assert max(abs(a-b) for a,b in zip(rest,landed))<.75,(rest,landed)
        tabs.append(dict(direction=direction,outward_px=displacement,vertical_px=dy,rest=rest,released=landed))
    result["tab_overgrip"]=tabs
    click(("tab",0))
    yield .40
    slider=hit(key)
    g.invoke(None,ctx,event(*slider))
    yield from glide(slider,350,20,78)
    yield .07
    yield .15
    base,shape=rects["slider_flex"]
    dy=shape[1]+shape[3]/2-base[1]-base[3]/2
    assert shape[0]+shape[2]>base[0]+base[2]+2.,(base,shape)
    assert abs(dy)<.001,dy
    white,halo=rects["white"],rects["halo"]
    assert abs(halo[2]-white[2]-(halo[3]-white[3]))<.001,(white,halo)
    assert abs(halo[0]+halo[2]/2-white[0]-white[2]/2)<.001
    assert abs(halo[1]+halo[3]/2-white[1]-white[3]/2)<.001
    g.exit(None,ctx,False)
    yield .4
    result.update(slider_overgrip=dict(outward_px=shape[0]+shape[2]-base[0]-base[2],vertical_px=dy,white=white,halo=halo))
    button=hit(("compare",))
    p.ui.hover=None
    area.tag_redraw()
    yield .35
    rest=rects["button"]
    p.ui.keep_hover=time.perf_counter()+.5
    g.test_select(None,ctx,button)
    yield .10
    swollen=rects["button"]
    assert swollen[2]>rest[2]+2. and swollen[3]>rest[3]+2.,(rest,swollen)
    g.test_select(None,ctx,(10,10))
    yield .4
    released=rects["button"]
    assert max(abs(a-b) for a,b in zip(rest,released))<.75,(rest,released)
    result["button"]=dict(rest=rest,swollen=swollen,released=released)
    result["ok"]=True
steps=exercise()
def run():
    try:
        with ctx.temp_override(window=window,area=area,region=region):
            p._here(ctx)
            return next(steps)
    except StopIteration:pass
    except Exception:result["error"]=traceback.format_exc()
    output.write_text(json.dumps(result,indent=2),encoding="utf-8")
    print(result,flush=True)
    # A setup error must never close an artist's interactive Blender session.
    if os.environ.get("CF_TEST_INTERACTIVE")!="1":
        bpy.ops.wm.quit_blender()
bpy.app.timers.register(run,first_interval=1.5)
