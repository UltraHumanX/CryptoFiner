"""RTX 5080 test scene: toggle Bloom and immediately edit all four controls."""
import bpy, sys, importlib, tempfile, time, json, traceback
from pathlib import Path
from types import SimpleNamespace
root,source,out=map(Path,sys.argv[-3:])
sys.path.insert(0,str(root.parent))
addon=importlib.import_module(root.name)
addon.register()
bpy.ops.wm.open_mainfile(filepath=str(source),load_ui=True,use_scripts=False)
prefs=bpy.context.preferences.addons["cycles"].preferences
prefs.compute_device_type="OPTIX"
prefs.refresh_devices()
for gpu_device in prefs.devices:
    gpu_device.use=gpu_device.type=="OPTIX" and "RTX 5080" in gpu_device.name
devices=[d.name for d in prefs.devices if d.use and d.type=="OPTIX"]
assert devices, "RTX 5080 OptiX unavailable"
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
result={}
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
def exercise():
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
    p.ui.open.update(light=False,effects=True,gradients=False,levels=False)
    area.tag_redraw()
    yield .45
    def pixels():
        im=ops.viewer_image()
        import numpy as np
        a=np.empty(len(im.pixels),np.float32)
        im.pixels.foreach_get(a)
        return a
    before=pixels()
    assert not settings.glare
    nodes=grade.tree_of(scene).nodes
    anchors={k:nodes[grade.PREFIX+k].as_pointer() for k in ("Curves","Glare","Exposure")}
    def unchanged():
        assert all(nodes[grade.PREFIX+k].as_pointer()==ptr for k,ptr in anchors.items())
    unchanged()
    result["drags"]=[]
    if not settings.glare:
        t=clock()
        click(("glare",))
        result["toggle_ms"]=(clock()-t)*1000
    for _ in range(3):
        area.tag_redraw()
        yield .06
    result["devices"]=devices
    result["keys"]=[str(h[0]) for h in p.ui.hits if h[0][0] in ("glare","slider","section")]
    result["status"]=[settings.glare_strength,settings.glare_threshold,settings.glare,grade.busy(),bool(grade.tree_of(scene).nodes.get(grade.PREFIX+"Glare")),p.ui.scroll]
    import numpy as np
    result["enabled"]=settings.glare
    result["delta"]=float(np.max(np.abs(pixels()-before)))
    for prop in ("strength","threshold","size","saturation","strength"):
        q=hit(("slider","picture","glare_"+prop),.55)
        t=clock()
        g.invoke(None,ctx,event(q))
        d=dict(prop=prop,ms=(clock()-t)*1000,prepared=bool(p.ui.drag_preview and p.ui.drag_preview.get("prepared")),busy=grade.busy(),moves=[])
        result["drags"].append(d)
        last=clock()
        for i in range(24):
            t=clock()
            g.modal(None,ctx,event((q[0]+i*2-24,q[1])),set())
            d["moves"].append([round((t-last)*1000,2),round((clock()-t)*1000,2),bool(p.ui.drag_preview),p.drag_preview.draws,grade._compositing["started"]])
            last=t
            area.tag_redraw()
            yield .014
        g.exit(None,ctx,False)
        yield .06
    yield .8
    result["final_delta"]=float(np.max(np.abs(pixels()-before)))
    # Compare each newly generated pyramid to the same image on a cache hit.
    # A pass can leave its downsampled textures bound to the grading shader.
    result["pixel_checks"]=[]
    def read(tex):
        return np.array(tex.read(),dtype=np.float32).reshape(tex.height,tex.width,4)
    for prop,dx in (("glare_threshold",-16),("glare_size",-52),("exposure",16)):
        if prop=="exposure":
            click(("tab",1))
            yield .7
            key=("slider","mask",settings.index,prop)
        else:
            key=("slider","picture",prop)
        q=hit(key)
        g.invoke(None,ctx,event(q))
        g.modal(None,ctx,event((q[0]+dx,q[1])),set())
        area.tag_redraw()
        yield .12
        state=p.ui.drag_preview
        assert state and "shown" in state
        first=read(state["output"])
        base=read(state["base_tex"])
        state.pop("shown")
        area.tag_redraw()
        yield .12
        assert "shown" in state
        repeat=read(state["output"])
        delta=np.abs(first-repeat)
        check=dict(prop=prop,repeat_max=float(delta.max()),bad_pixels=int((delta.max(axis=2)>.001).sum()),
                   changed=int((np.abs(first-base).max(axis=2)>.002).sum()))
        if prop=="exposure":
            # Bloom is calculated from the original render before object grading.
            # An isolated local edit must leave the rest of the frame alone.
            item=settings.items[settings.index]
            factor,window=p.drag_preview._coverage(item,ops.preview_masks[None],{})
            outside=np.ones(base.shape[:2],dtype=bool)
            outside[window]=factor==0
            check["outside"]=int(np.count_nonzero((np.abs(first-base).max(axis=2)>.002)&outside[::-1]))
            check["outside_count"]=int(outside.sum())
        result["pixel_checks"].append(check)
        g.exit(None,ctx,True)
        yield .7
    click(("tab",0))
    yield .55
    t=clock()
    click(("glare",))
    result["off_ms"]=(clock()-t)*1000
    yield 1.
    result["off_delta"]=float(np.max(np.abs(pixels()-before)))
    unchanged()
    assert result["enabled"] and result["final_delta"]>0 and result["off_delta"]==0
    assert max(result["toggle_ms"],result["off_ms"])<80
    for d in result["drags"]:
        assert d["prepared"] and d["ms"]<8 and all(m[2] for m in d["moves"])
        assert d["moves"][-1][3]>d["moves"][0][3]
    assert {q[0] for q in p.LOCAL}=={"exposure","contrast","highlights","shadows","temperature","tint","saturation","hue"}
    assert not set(p.CONFIG_FIELDS).intersection({"g_brightness","g_offset","g_whites","g_blacks","g_hue","g_gamma"})
    settings.g_hue=.13
    settings.g_whites=7
    settings.g_offset=.04
    settings.g_gamma=1.2
    p._act(ctx,("reset","color_management"))
    assert settings.g_hue>.12 and settings.g_whites==7 and settings.g_offset>.03
    p._act(ctx,("reset","light"))
    assert settings.g_hue==settings.g_whites==0 and settings.g_offset>.03
    p._act(ctx,("reset","levels"))
    assert settings.g_offset==0 and settings.g_gamma==1
    item=settings.items[settings.index]
    item.hue=.13
    p._act(ctx,("reset","mask_tune"))
    assert item.hue==0
    local=result["pixel_checks"][-1]
    assert local["outside_count"]>0 and local["outside"]==0, local
    assert all(c["repeat_max"]<1e-5 and c["changed"] for c in result["pixel_checks"]), result["pixel_checks"]
    p.ui.open.update(effects=False,settings=True)
    area.tag_redraw()
    yield .6
    assert not any(key[0]=="mode" for key,*_ in p.ui.hits)
    hit(("tophotoshop",))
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
    print("BLOOM",result.get("error",result.get("ok")),flush=True)
    bpy.ops.wm.quit_blender()
bpy.app.timers.register(run,first_interval=1.5)
