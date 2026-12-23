"""Use blender_rapid_tabs arguments and a private copy of the development scene."""
from pathlib import Path
import sys, time, traceback, gpu
import numpy as np
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "m02"))
import blender_rapid_tabs as f


def compare_replays(ctx):
    p=f.p
    d=p.drag_preview
    viewport=gpu.state.viewport_get()
    try:
        for slot in (("global","local","layer") if f.result.get("double_click") else ("global","global_layer")):
            key,state=d._ready[slot]
            assert key[1:]==(f.grade._compositing["started"],f.grade._compositing["finished"])
            path=key[0][2]
            fill=p._owner(f.settings,path) if key[0][3]=="fill" else None
            dummy=SimpleNamespace(wipe=None,clip=False)
            d.begin(ctx,dummy,fill,path,adjustment=None if fill else "warm",use_ready=False)
            frames=[]
            for sample in (state.copy(),dummy.drag_preview):
                sample["current"]=sample["origin"]
                if fill:
                    sample["ramp"]=((.25,.84,.12,*sample["ramp"][0][3:]),*sample["ramp"][1:])
                else:
                    sample["raw_values"]=sample["raw_values"].copy()
                    sample["raw_values"][0,0,0]*=1.25
                    sample["raw_revision"]+=1
                d._render(sample,p._gpu,warm=True)
                frames.append(np.array(sample["output"].read(),dtype=np.float32))
            state.pop("shown",None)
            error=float(np.max(np.abs(frames[0]-frames[1])))
            f.result[("object_" if f.result.get("double_click") else "")+slot+"_max_abs"]=error
            assert error==0.,(slot,error)
    except Exception:
        f.result["cache_error"]=traceback.format_exc()
    finally:
        gpu.state.viewport_set(*viewport)
        gpu.state.blend_set("ALPHA")
        p._warm_after_layout=original


original=f.p._warm_after_layout


def exercise():
    p = f.p
    prefs = f.ctx.preferences.addons["cycles"].preferences
    prefs.compute_device_type = "OPTIX"
    prefs.refresh_devices()
    for device in prefs.devices:
        device.use = device.type == "OPTIX" and "RTX 5080" in device.name
    assert any(d.use for d in prefs.devices)
    f.scene.cycles.device = "GPU"

    f.bpy.ops.render.render()
    f.area.spaces.active.image=f.bpy.data.images["Render Result"]
    start=time.perf_counter()
    while not f.ops.read_count or f.grade.busy() or time.perf_counter()-start<1.:
        assert time.perf_counter()-start<60
        yield .02
    image=f.ops.graded_image()
    scene=f.scene
    v=scene.view_settings
    f.result["view"]=[image.name,list(image.size),v.view_transform,v.look,v.exposure,v.gamma,v.use_curve_mapping,v.use_white_balance,scene.render.dither_intensity]
    times=[]
    for i in range(3):
        start=time.perf_counter()
        p._start_pick(scene,("test","test"))
        times.append(round((time.perf_counter()-start)*1000,3))
        pick=p.ui.pick
        p._stop_pick()
    f.result["ms"]=times
    assert pick["premul"]
    path=str(Path(f.folder.name)/"reference.png")
    f.ops._save_render(image,scene,path,"PNG16",packed=False)
    ref=f.ops._load_display(path)[::-1]
    raw=pick["pixels"]
    ys,xs=np.where(raw[:,:,3]>.5/65535)
    indexes=np.linspace(0,len(xs)-1,4096,dtype=int)
    coords=list(zip(xs[indexes],ys[indexes]))
    error=max(abs(a-b) for x,y in coords for a,b in zip(p._pick_rgb(pick,x,y),ref[y,x,:3]))
    f.result["error_max"]=float(error)
    assert error<1.1/65535
    ui=p.ui
    ui.tab,ui.folded="picture",False
    ui.open["gradients"]=True
    layer=f.settings.layers.add()
    layer.paint,layer.enabled="GRADIENT",True
    f.settings.layer_index=len(f.settings.layers)-1
    p._inspect(f.settings,("picture","layer:%d"%f.settings.layer_index))
    f.area.tag_redraw()
    yield .85
    for via in ("pipette","wheel_pick"):
        key=next(k for k,*_ in ui.hits if k[0]==via) if via=="pipette" else ("wheel_pick",)
        if not ui.sheet:
            f.click(next(k for k,*_ in ui.hits if k[0]=="stopcolor"))
            yield .55
        sheet,box=ui.sheet,ui.sheet_box
        start=time.perf_counter()
        f.click(key)
        ticks=[start,time.perf_counter()]
        ready=None
        while time.perf_counter()-start<.35:
            if ui.pick and ready is None:ready=time.perf_counter()
            yield .001
            ticks.append(time.perf_counter())
        f.result[via+"_ready_ms"]=round((ready-start)*1000,3) if ready else None
        f.result[via+"_activation_gap_ms"]=round(float(max(np.diff(ticks)))*1000,3)
        assert ui.sheet is sheet and ui.sheet_box==box and ui.pick,(via,box,ui.sheet_box)
        points=[]
        for x,y in coords[::8]:
            q=f.region.view2d.view_to_region((x+.5)/raw.shape[1],(y+.5)/raw.shape[0],clip=False)
            if 0<q[0]<f.region.width and 0<q[1]<f.region.height and not p._in_panel(*q) and p._picked(f.ctx,*q):
                points.append(q)
                if len(points)==32:break
        assert len(points)==32
        samples=[]
        draw=p._draw_pick
        def capture(c,ctx):
            start=time.perf_counter()
            draw(c,ctx)
            if p.ui is ui and ui.pick and ui.pick["at"]:
                samples.append((time.perf_counter()-start)*1000)
        p._draw_pick=capture
        try:
            for q in points:
                f.g.test_select(None,f.ctx,q)
                yield .016
                assert ui.sheet is sheet and ui.sheet_box==box
        finally:
            p._draw_pick=draw
        assert len(samples)>10
        f.result[via+"_draw_ms_p50_p95_max"]=np.percentile(samples,[50,95,100]).round(3).tolist()
        rgb=p._picked(f.ctx,*q)
        f.g.test_select(None,f.ctx,q)
        yield .08
        ticks=[time.perf_counter()]
        f.g.invoke(None,f.ctx,f.event(*q))
        f.g.exit(None,f.ctx,False)
        ticks.append(time.perf_counter())
        while time.perf_counter()-ticks[0]<.45:
            yield .001
            ticks.append(time.perf_counter())
        f.result[via+"_apply_gap_ms"]=round(float(max(np.diff(ticks)))*1000,3)
        assert not ui.pick and ui.sheet is sheet and ui.sheet_box==box
        assert np.allclose(sheet[3]["rgb"],rgb)
        f.result[via]=True
    p._warm_after_layout=compare_replays
    f.area.tag_redraw()
    yield .45
    assert "cache_error" not in f.result and "global_layer_max_abs" in f.result
    f.click(("dismiss",))
    yield .45
    f.click(("close_inspector",))
    yield .45
    tab=ui.tab
    for x,y in coords[::2]:
        point=f.region.view2d.view_to_region((x+.5)/raw.shape[1],(y+.5)/raw.shape[0],clip=False)
        if not (0<point[0]<f.region.width and 0<point[1]<f.region.height):continue
        index=p._mask_at(f.ctx,*point)
        if index is not None and not f.settings.items[index].layers and not p._in_panel(*point):break
    else:raise AssertionError("No visible object without effects")
    def canvas_click():
        f.g.test_select(None,f.ctx,point)
        f.g.invoke(None,f.ctx,f.event(*point))
        f.g.exit(None,f.ctx,False)
    canvas_click()
    assert ui.sheet is None and f.settings.index==index
    yield .06
    canvas_click()
    assert ui.sheet and ui.sheet[0]==("addlayer","mask",index) and ui.sheet[4][:2]==point
    yield .55
    x,y,w,h=ui.sheet_box
    assert x>=0 and y>=0 and x+w<=f.region.width and y+h<=f.region.height
    assert ui.tab==tab and all(f.hit(("option",i)) for i in range(3))
    f.click(("option",1))
    yield .75
    assert ui.inspector==("mask",index,"layer:0") and ui.tab==tab
    assert f.settings.items[index].layers[0].paint=="GRADIENT"
    f.result["double_click"]=True
    canvas_click()
    yield .06
    canvas_click()
    yield .55
    assert ui.sheet is None and ui.inspector==("mask",index,"layer:0")
    f.click(next(k for k,*_ in ui.hits if k[0]=="pipette"))
    yield .15
    assert ui.pick
    q=next(q for q in points if not p._in_panel(*q) and p._picked(f.ctx,*q))
    f.g.invoke(None,f.ctx,f.event(*q))
    f.g.exit(None,f.ctx,False)
    yield .85
    p._warm_after_layout=compare_replays
    f.area.tag_redraw()
    yield .55
    assert "cache_error" not in f.result and "object_layer_max_abs" in f.result
    f.result["ok"]=True


f.steps=exercise()
