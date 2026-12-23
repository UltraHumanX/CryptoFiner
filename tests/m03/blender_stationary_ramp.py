"""blender --factory-startup --python-exit-code 1 --python this.py -- addon_root result.json"""
import importlib
import json
from pathlib import Path
import sys
import traceback
from types import SimpleNamespace

import bpy
import gpu
import numpy as np


root,output=map(Path,sys.argv[-2:])
sys.path.insert(0,str(root.parent))
d=importlib.import_module(root.name+".drag_preview")


def check():
    cache={}
    size=(2003,1631)
    window=(slice(712,943),slice(843,1212))
    h,w=231,369
    box=(.23,.15,.78,.87)
    mask=np.linspace(0,1,h*w,dtype=np.float32).reshape(h,w)
    samples=[]
    for paint,kind in (("GRADIENT","LINEAR"),("GRADIENT","RADIAL"),("SOLID","LINEAR")):
        g=SimpleNamespace(paint=paint,kind=kind,opacity=79.,angle=34.,offset=(.02,-.01),
            scale=43.,pos_a=5.,pos_b=95.,color_a=(.13,.97,.56),color_b=(.91,.24,.14),
            alpha_a=27.,alpha_b=93.,
            stops=[SimpleNamespace(position=37.,color=(.54,.12,.87),alpha=48.)])
        for half in (False,True):
            for m in (None,mask):
                sample=d._stationary_ramp(g,box,size,window,half,m)
                samples.append((sample,(3+len(samples)%4*w,7+len(samples)//4*h)))
        g.color_a=(1.,1.,1.)
    value=np.zeros((h,w,4),np.float32)
    value[...,3]=mask[::-1]
    samples.append((value,(3,7+3*h)))
    extent=(4*w+9,4*h+13)
    viewport=gpu.state.viewport_get()
    blend=gpu.state.blend_get()
    atlas=d._stationary_atlas(samples,extent,cache)
    assert cache.get("stationary_ramp"),"GPU sampling fell back to CPU"
    assert gpu.state.viewport_get()==viewport and gpu.state.blend_get()==blend
    fallback=d._stationary_atlas(samples,extent,{"stationary_ramp":False})
    def read(texture):
        return np.asarray(texture.read(),dtype=np.float32).reshape(extent[1],extent[0],4)
    actual,reference=read(atlas),read(fallback)
    errors=[]
    for sample,(x,y) in samples:
        cpu=sample if isinstance(sample,np.ndarray) else d._sample_ramp(*sample)
        roi=np.s_[y:y+h,x:x+w]
        np.testing.assert_array_equal(reference[roi],cpu)
        error=float(np.max(np.abs(actual[roi]-cpu)))
        assert error<3e-6,error
        errors.append(error)
    # Overwriting an existing masked tile must leave all neighbors intact.
    sample,position=samples[1]
    assert d._update_stationary_ramp(cache,atlas,position,samples[5][0])
    after=read(atlas)
    x,y=position
    actual[y:y+h,x:x+w]=actual[y+h:y+2*h,x:x+w]
    np.testing.assert_array_equal(actual,after)
    return dict(ok=True,tiles=len(samples),max_abs=max(errors))


def draw():
    bpy.types.SpaceView3D.draw_handler_remove(handler,"WINDOW")
    try:
        result=check()
    except Exception:
        result=dict(ok=False,error=traceback.format_exc())
    output.write_text(json.dumps(result),encoding="utf-8")
    print(result,flush=True)
    bpy.app.timers.register(lambda: (bpy.ops.wm.quit_blender(),None)[1])


handler=bpy.types.SpaceView3D.draw_handler_add(draw,(),"WINDOW","POST_PIXEL")
for area in bpy.context.screen.areas:
    if area.type=="VIEW_3D":area.tag_redraw()
