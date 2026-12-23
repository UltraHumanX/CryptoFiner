"""Compare preview capacities in disposable UI processes, never user preferences.

Use blender_rapid_tabs arguments with --mib 512, 768 or 1024 before the addon.
Add --buffers to inspect the warm Global textures, --sweep to compare all limits on one render, or --hold PATH for the
companion side of blender_contention.py --staged.
"""
import hashlib
from pathlib import Path
import sys
import time

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"m02"))
import blender_rapid_tabs as f

clock=time.perf_counter
d=f.p.drag_preview
mib=int(sys.argv[sys.argv.index("--mib")+1])
assert mib in {512,768,1024}
d.LIMIT=mib*1024**2
f.result.update(limit=mib,cases=[])


def hold(marker):
    """Keep one prepared exposure gesture resident, moving only on request."""
    deadline=clock()+300
    x,y=f.hit(("slider","picture","g_exposure"),.55)
    f.g.invoke(None,f.ctx,f.event(x,y))
    state=f.p.ui.drag_preview
    assert state and state.get("prepared")
    f.g.modal(None,f.ctx,f.event(x+15,y),set())
    yield .5
    assert state["shown"][-1]==state["raw_revision"]
    generation=f.grade._compositing["started"]
    for phase,next_phase in (("resident","active"),("active","rest"),("rest","stop")):
        assert marker.with_suffix("."+phase).exists()
        initial=d.draws
        marker.with_suffix("."+phase+".ready").touch(exist_ok=False)
        i=0
        while not marker.with_suffix("."+next_phase).exists():
            assert clock()<deadline and f.p.ui.drag_preview is state
            if phase=="active":
                f.g.modal(None,f.ctx,f.event(x+(i%24)*3-32,y),set())
                i+=1
                yield .012
            else:yield .05
        f.result[phase]=d.draws-initial
        assert f.grade._compositing["started"]==generation
    assert f.result["active"]>0 and not f.result["resident"] and f.result["rest"]<=1
    f.g.exit(None,f.ctx,True)
    f.result["ok"]=True


def exercise():
    p,ctx,scene=f.p,f.ctx,f.scene
    prefs=ctx.preferences.addons["cycles"].preferences
    prefs.compute_device_type="OPTIX"
    prefs.refresh_devices()
    for dev in prefs.devices:dev.use=dev.type=="OPTIX" and "RTX 5080" in dev.name
    assert any(dev.use for dev in prefs.devices)
    scene.cycles.device="GPU"
    f.bpy.ops.render.render()
    deadline=clock()+150
    while not f.ops.read_count or f.grade.busy():
        assert clock()<deadline
        yield .05
    f.area.spaces.active.image=f.ops.viewer_image()
    f.result.update(objects=len(f.settings.items),size=list(f.ops.viewer_image().size))
    assert f.result["size"]==[2000,2000]
    ui=p.ui
    ui.tab="picture"
    ui.folded=False
    ui.open.update(light=True,gradients=False,levels=False)
    p._focus_preview(ui)
    if "--buffers" in sys.argv:
        f.area.tag_redraw()
        yield 1.5
        state=d._ready["global"][1]
        report=f.result["buffers"]={}
        for key,texture in state.items():
            if key!="output" and not key.endswith("_tex"):
                continue
            data=np.asarray(texture.read(),dtype=np.float32)
            entry=report[key]=dict(shape=list(data.shape),bytes=data.nbytes)
            entry["format"]=texture.format
            entry["storage"]=data.size*(2 if texture.format=="RGBA16F" else 4)
            if data.size>=2000**2:
                with np.errstate(over="ignore"):
                    restored=data.astype(np.float16).astype(np.float32)
                entry["half_changed"]=int(np.count_nonzero(restored.view(np.uint32)!=data.view(np.uint32)))
                entry["ones"]=int(np.count_nonzero(data==1))
                del restored
                if key=="base_tex":
                    half=d._texture(data,"RGBA16F")
                    actual=np.asarray(half.read(),dtype=np.float32)
                    entry["gpu_half_changed"]=int(np.count_nonzero(actual.view(np.uint32)!=data.view(np.uint32)))
                    del actual,half
            del data
        f.result["payload_bytes"]=sum(t["storage"] for t in report.values())
        assert report["weight_tex"]["storage"]==4
        viewer=d._viewer_pixels(scene,f.ops.viewer_image())
        upload=f.result["upload_ms"]={"before":[],"after":[]}
        for mode in ("before","after","after","before")*4:
            start=clock()
            if mode=="before":
                base=d._texture(viewer.copy())
                weight=d._texture(np.ones(viewer.shape[:2],np.float32),"R32F")
            else:
                base=d._viewer_texture(viewer)
                weight=d._texture(np.ones((1,1),np.float32),"R32F")
            # Include driver submission. Exclude readback and cleanup.
            upload[mode].append((clock()-start)*1000)
            weight.read()
            del base,weight
        original=np.asarray(state["base_tex"].read(),dtype=np.float32).reshape(viewer.shape)
        assert np.array_equal(original.view(np.uint32),viewer.view(np.uint32))
        # Verify all finite binary16 patterns, negative zero, the smallest
        # subnormals and a full precision pixel that must take the fallback.
        halves=np.arange(65536,dtype=np.uint16).view(np.float16)
        exact=halves[np.isfinite(halves)].astype(np.float32).reshape(-1,128,4)
        assert d._fits_half(exact)
        sample=d._viewer_texture(exact)
        assert np.array_equal(np.asarray(sample.read()).view(np.uint32).reshape(exact.shape),exact.view(np.uint32))
        for value in (1.00001,2**-25,65536.,np.inf,np.nan):
            exact[-1,-1,0]=value
            assert not d._fits_half(exact)
            assert d._viewer_texture(exact).format=="RGBA32F"
        f.result["ops"]=[int(k) for k in state["metadata"][0,:,0]]
        assert all(report[k]["bytes"]==2000**2*16 for k in
                   ("base_tex","under_tex","raw_previous_tex","output"))
        f.result["ok"]=True
        return
    if "--hold" in sys.argv:
        f.area.tag_redraw()
        yield 1.5
        yield from hold(Path(sys.argv[sys.argv.index("--hold")+1]))
        return
    base=len(f.settings.layers)
    exposure=f.settings.g_exposure
    sweep="--sweep" in sys.argv
    reference={}
    for count,limit in ([(n,b) for n in (4,8) for b in (512,768,1024)] if sweep
                        else [(n,mib) for n in (0,4,8)]):
        if sweep:
            # Only between settled test cases. No previous slot may qualify
            # a limit which would reject a fresh build of this replay.
            assert not f.grade.busy() and not ui.press
            d.clear_cache()
            d.LIMIT=limit*1024**2
        f.addon.props.muted=True
        try:
            f.settings.g_exposure=exposure
            while len(f.settings.layers)<base+count:
                index=len(f.settings.layers)
                layer=f.settings.layers.add()
                layer.paint="GRADIENT"
                layer.enabled=True
                layer.opacity=12
                layer.angle=index*17%180
                layer.color_a=(.2,.6,.1)
                layer.color_b=(.1,.3,.8)
        finally:
            f.addon.props.muted=False
        if count:
            f.grade.rebuild(scene)
        f.area.tag_redraw()
        yield .8
        while f.grade.busy():
            assert clock()<deadline
            yield .05
        yield 1.
        case=dict(added=count,limit=limit,slots=list(d._ready),start=time.time())
        f.result["cases"].append(case)
        x,y=f.hit(("slider","picture","g_exposure"),.55)
        generation=f.grade._compositing["started"]
        draws=d.draws
        start=clock()
        f.g.invoke(None,ctx,f.event(x,y))
        case["press_ms"]=(clock()-start)*1000
        state=ui.drag_preview
        case["fast"]=bool(state and state.get("prepared"))
        if state and case["fast"]:
            atlas=state["stationary_tex"]
            raw=state["raw_masks_tex"]
            case["estimate_mib"]=(2000**2*84+atlas.width*atlas.height*16+raw.width*raw.height*4)/1024**2
            del atlas,raw
        samples=[]
        for i in range(48):
            start=clock()
            f.g.modal(None,ctx,f.event(x+(i%24)*3-32,y),set())
            samples.append((clock()-start)*1000)
            yield .012
        case.update(move95_ms=float(np.percentile(samples,95)),draws=d.draws-draws,
                    jobs=f.grade._compositing["started"]-generation,value=f.settings.g_exposure)
        assert case["value"]!=exposure
        if case["fast"]:assert case["draws"]>0 and not case["jobs"]
        released=clock()
        f.g.exit(None,ctx,False)
        del state
        yield .02
        while f.grade.busy() or f.grade._compositing["finished"]<=generation:
            assert clock()<deadline
            yield .005
        case.update(settle_ms=(clock()-released)*1000,end=time.time())
        image=f.ops.viewer_image()
        data=np.empty(len(image.pixels),np.float32)
        image.pixels.foreach_get(data)
        assert data.size and np.isfinite(data).all()
        case["pixels"]=hashlib.sha256(data).hexdigest()
        if sweep:
            assert reference.setdefault(count,(case["value"],case["pixels"]))==(case["value"],case["pixels"]),case
        del data
        print("CASE",case,flush=True)
    f.result["ok"]=True


f.steps=exercise()
