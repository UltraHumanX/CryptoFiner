"""2K slider callbacks to preview submission, not monitor presentation.

Use the isolated scene arguments of blender_rapid_tabs.py. Read back GPU
pixels only in separate probes, never in the measured drag.
"""
from pathlib import Path
import sys
from time import perf_counter as clock

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"m02"))
import blender_rapid_tabs as f


def stats(values):
    assert len(values)
    return dict(zip(("p50","p95","p99","max"),np.round(np.percentile(values,[50,95,99,100]),4).tolist()))


def exercise():
    p,g,ctx,grade=f.p,f.g,f.ctx,f.grade
    prefs=ctx.preferences.addons["cycles"].preferences
    prefs.compute_device_type="OPTIX"
    prefs.refresh_devices()
    for dev in prefs.devices:dev.use=dev.type=="OPTIX" and "RTX 5080" in dev.name
    assert any(dev.use for dev in prefs.devices)
    f.scene.cycles.device="GPU"
    f.bpy.ops.render.render()
    deadline=clock()+90
    while not f.ops.read_count or grade.busy():
        assert clock()<deadline
        yield .05
    f.area.spaces.active.image=f.ops.viewer_image()
    ui=p.ui
    split="--compare" in sys.argv
    if split:
        p.drag_preview.clear_cache()
        p._toggle_wipe(f.scene)
        assert ui.wipe is not None
    f.result["split"]=split
    ui.tab="picture"
    ui.folded=False
    ui.open.update(light=True,levels=False,gradients=False)
    p._focus_preview(ui)
    f.area.tag_redraw()
    yield 1.
    f.result.update(objects=len(f.settings.items),size=list(f.ops.viewer_image().size),
                    device=f.scene.render.compositor_device,units="ms")
    assert f.result["size"]==[2000,2000] and f.result["objects"]>=9
    if split:
        assert ui.wipe==.5 and ui.wipe_pixels is not None
        original=ui.wipe_pixels
    draw=p.drag_preview.draw
    panel=p._draw_panel
    pending=None
    active=False
    def trace(state,*args,**kwargs):
        nonlocal pending
        draw(state,*args,**kwargs)
        now=clock()
        if pending and state is preview and state["shown"][-1]==pending[1]:
            submits.append(now)
            delays.append((now-pending[0])*1000)
            pending=None
    def frame(context):
        start=clock()
        panel(context)
        if active and context.region==f.region:
            costs.append((clock()-start)*1000)
            frames.append(start)
    p.drag_preview.draw=trace
    p._draw_panel=frame
    for prop in ("g_exposure","g_temperature","g_saturation","exposure"):
        if prop=="exposure":
            f.click(("tab",1))
            yield .7
            key=("slider","mask",f.settings.index,prop)
        else:key=("slider","picture",prop)
        x,y=f.hit(key,.55)
        generation=grade._compositing["started"]
        start=clock()
        g.invoke(None,ctx,f.event(x,y))
        press=(clock()-start)*1000
        preview=ui.drag_preview
        assert preview and preview.get("prepared"),(prop,list(p.drag_preview._ready))
        probe=[]
        for delta in (-24,24):
            g.modal(None,ctx,f.event(x+delta,y),set())
            yield .12
            assert preview["shown"][-1]==preview["raw_revision"]
            probe.append(np.array(preview["output"].read(),dtype=np.float32,copy=True))
        change=float(np.max(np.abs(probe[0]-probe[1])))
        assert np.isfinite(change) and change>0,(prop,change)
        del probe
        yield .1
        frames,costs,submits,delays,moves=[],[],[],[],[]
        active=True
        coalesced=unchanged=0
        for i in range(120):
            event=f.event(x+2*((i%40)-20),y)
            revision=preview["raw_revision"]
            old=p._get_slider(f.settings,key)
            start=clock()
            g.modal(None,ctx,event,set())
            moves.append((clock()-start)*1000)
            assert ui.drag_preview is preview,(prop,i)
            if preview["raw_revision"]==revision:
                assert p._get_slider(f.settings,key)==old,(prop,i,old)
                unchanged+=1
            else:
                coalesced+=int(pending is not None)
                pending=(start,preview["raw_revision"])
            yield .008
        while pending:
            assert clock()-pending[0]<2,prop
            yield .001
        active=False
        assert grade._compositing["started"]==generation and not grade.busy()
        assert len(delays)+coalesced+unchanged==len(moves) and len(delays)>1
        if split:
            assert ui.wipe==.5 and ui.wipe_pixels is original
        texture=preview["output"]
        predicted=np.array(texture.read(),dtype=np.float32,copy=True).reshape(texture.height,texture.width,4)
        left,bottom=preview["offset"]
        release=clock()
        g.exit(None,ctx,False)
        yield .01
        while grade.busy() or grade._compositing["finished"]<=generation:
            assert clock()-release<20,prop
            yield .005
        settled=(clock()-release)*1000
        viewer=f.ops.viewer_image()
        pixels=np.empty((viewer.size[1],viewer.size[0],4),np.float32)
        viewer.pixels.foreach_get(pixels.ravel())
        delta=np.abs(pixels[bottom:bottom+texture.height,left:left+texture.width]-predicted)
        assert np.isfinite(delta).all()
        f.result[prop]=dict(press=press,callback=stats(moves),event_to_submit=stats(delays),
                            submit_interval=stats(np.diff(submits)*1000),panel=stats(costs),
                            frame_interval=stats(np.diff(frames)*1000),submitted=len(submits),
                            coalesced=coalesced,unchanged=unchanged,probe_delta=change,settle=settled,
                            max_abs_delta=float(delta.max()),mean_abs_delta=float(delta.mean()),
                            composites=grade._compositing["finished"]-generation)
        del pixels,predicted,delta,texture,preview
        yield 1.
    f.result["ok"]=True


f.steps=exercise()
