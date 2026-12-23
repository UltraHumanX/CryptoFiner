"""Render the private development scene, then verify that selection is display-only."""
from pathlib import Path
import hashlib
import sys
import time
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"m02"))
import blender_rapid_tabs as f
from CryptoFiner.clipboard_image import encode


def exercise():
    p,ops=f.p,f.ops
    prefs=f.ctx.preferences.addons["cycles"].preferences
    prefs.compute_device_type="OPTIX"
    prefs.refresh_devices()
    for d in prefs.devices:d.use=d.type=="OPTIX" and "RTX 5080" in d.name
    assert any(d.use for d in prefs.devices)
    f.scene.cycles.device="GPU"
    f.bpy.ops.render.render()
    f.area.spaces.active.image=f.bpy.data.images["Render Result"]
    start=time.perf_counter()
    while not ops.read_count or f.grade.busy() or time.perf_counter()-start<1.:
        assert time.perf_counter()-start<90
        yield .05
    assert len(f.settings.items)>=3
    def snapshot():
        viewer=ops.viewer_image()
        pixels=np.empty((viewer.size[1],viewer.size[0],4),np.float32)
        assert pixels.size
        viewer.pixels.foreach_get(pixels.ravel())
        return [hashlib.sha256(data).hexdigest() for data in
                (ops.mask_map.tobytes(),pixels.tobytes(),*encode(pixels,[]))]
    before=snapshot()
    frames=[]
    paint=p._paint_mask
    def trace(c,context,settings,shown,fade,pose=None):
        result=paint(c,context,settings,shown,fade,pose)
        if pose and pose[2]>0:frames.append((shown[0],pose[2]))
        return result
    p._paint_mask=trace
    try:
        for i,delay in ((0,.23),(1,.05),(2,.25)):
            p._select_mask(f.settings,i)
            f.area.tag_redraw()
            yield delay
        assert frames and max(a for _,a in frames)>.08,frames
        assert snapshot()==before
        yield .65
        assert not p.ui.sweeps
        assert snapshot()==before
        f.result.update(ok=True,objects=len(f.settings.items),samples=len(frames),
                        coverage=len(ops.preview_masks),unchanged=["owners","viewer","PNG","DIBV5"])
    finally:p._paint_mask=paint


f.steps=exercise()
