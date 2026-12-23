"""Run like blender_rapid_tabs.py. Compare a reused ROI with a cold GPU replay."""
from pathlib import Path
import sys
import traceback
from types import SimpleNamespace
import numpy as np
import gpu

sys.path.insert(0,str(Path(__file__).parent))
import blender_rapid_tabs as f

p=f.p
d=p.drag_preview
warm=d.warmup
reused=d._refresh_parameters
tracked=[]
difference=[]

def refresh(scene,state,adjustment):
    ok=reused(scene,state,adjustment)
    if ok and state["edit_key"][3]=="adjustment":
        tracked.append(state)
    return ok

def check_layer(context,cache,local):
    target=d._layer_warm_target(context.scene.crypto_color)
    path,fill=target[:2]
    assert fill.paint=="IMAGE"
    key=d._ready_key(context.scene,*target)
    shared=d._layer_from_parent(context.scene,key,fill,local["colorspace"])
    assert shared and shared["stationary_tex"] is local["stationary_tex"]
    assert shared["output"] is not local["output"]
    assert not np.shares_memory(shared["metadata"],local["metadata"])
    dummy=SimpleNamespace(wipe=None,clip=False)
    # Start the reference with no UV window or image texture from the fast path.
    d.uv_preview.clear_sources()
    d.begin(context,dummy,fill,path,use_ready=False)
    cold=dummy.drag_preview
    assert cold and cold["offset"]==shared["offset"]
    frames=[]
    for sample in (shared,cold):
        sample["current"]=sample["origin"]
        d._render(sample,cache,warm=True)
        before=np.array(sample["output"].read(),dtype=np.float32)
        sample["ramp"]=((0.,0.,0.,0.,.31),)
        u=list(sample["uv"])
        u[2]+=.04
        sample["uv"]=tuple(u)
        d._render(sample,cache,warm=True)
        after=np.array(sample["output"].read(),dtype=np.float32)
        assert np.max(np.abs(after-before))>0.
        frames.append((before,after))
    assert shared["fill_uv_tex"] is not cold["fill_uv_tex"]
    error=max(float(np.max(np.abs(a-b))) for a,b in zip(*frames))
    f.result["layer_max_abs"]=error
    assert error==0.,error


def compare(context,view,cache,**kw):
    result=warm(context,view,cache,**kw)
    if tracked and not difference:
        state=tracked.pop()
        viewport=gpu.state.viewport_get()
        try:
            assert state["edit_key"][2][0]=="mask"
            dummy=SimpleNamespace(wipe=None,clip=False)
            d.begin(context,dummy,None,state["path"],adjustment="exposure",use_ready=False)
            cold=dummy.drag_preview
            assert cold and cold["offset"]==state["offset"]
            outputs=[]
            for sample in (state.copy(),cold):
                # Apply the same nonzero adjustment to both copies.
                sample["current"]=sample["origin"]
                sample["raw_values"]=sample["raw_values"].copy()
                sample["raw_values"][0,0,0]*=1.25
                sample["raw_revision"]+=1
                d._render(sample,cache,warm=True)
                outputs.append(np.array(sample["output"].read(),dtype=np.float32))
            key=d._ready_key(context.scene,state["path"],None,"warm",False,())
            cropped=d._local_from_global(context.scene,key,"warm",state["colorspace"])
            assert cropped and cropped["stationary_tex"] is d._ready["global"][1]["stationary_tex"]
            cropped["current"]=cropped["origin"]
            cropped["raw_values"]=cropped["raw_values"].copy()
            cropped["raw_values"][0,0,0]*=1.25
            cropped["raw_revision"]+=1
            d._render(cropped,cache,warm=True)
            pixels=np.array(cropped["output"].read(),dtype=np.float32)
            f.result["crop_max_abs"]=float(np.max(np.abs(pixels-outputs[1])))
            assert f.result["crop_max_abs"]==0.,f.result
            check_layer(context,cache,state)
            difference.append(float(np.max(np.abs(outputs[0]-outputs[1]))))
            state.pop("shown",None)
        except Exception:
            difference.append(traceback.format_exc())
        finally:
            gpu.state.viewport_set(*viewport)
            gpu.state.blend_set("ALPHA")
    return result

def exercise():
    prefs=f.ctx.preferences.addons["cycles"].preferences
    prefs.compute_device_type="OPTIX"
    prefs.refresh_devices()
    for device in prefs.devices:
        device.use=device.type=="OPTIX" and "RTX 5080" in device.name
    assert any(d.use for d in prefs.devices)
    f.scene.cycles.device="GPU"
    f.bpy.ops.render.render()
    f.area.spaces.active.image=f.bpy.data.images["Render Result"]
    deadline=f.time.perf_counter()+40
    while "local" not in d._ready or "global" not in d._ready:
        assert f.time.perf_counter()<deadline,"initial warmup"
        yield .05
    f.click(("tab",0))
    yield .45
    q=f.hit(("slider","picture","g_exposure"),.6)
    f.g.invoke(None,f.ctx,f.event(*q))
    assert p.ui.drag_preview["prepared"]
    f.g.modal(None,f.ctx,f.event(q[0]+16,q[1]),set())
    f.area.tag_redraw()
    yield .15
    f.g.exit(None,f.ctx,False)
    while not difference:
        assert f.time.perf_counter()<deadline,"no refreshed local slot"
        yield .05
    assert difference==[0.],difference
    f.result.update(ok=True,max_abs=difference[0])

d._refresh_parameters=refresh
d.warmup=compare
f.steps=exercise()
