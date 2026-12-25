"""Real 2K Curves drag, GPU readback and final node. Use blender_rapid_tabs arguments."""
from pathlib import Path
import json
import sys
import time
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"m02"))
import blender_rapid_tabs as f
from CryptoFiner import raw_preview


def exercise():
    p,ctx,g,scene=f.p,f.ctx,f.g,f.scene
    prefs=ctx.preferences.addons["cycles"].preferences
    prefs.compute_device_type="OPTIX"
    prefs.refresh_devices()
    for d in prefs.devices:d.use=d.type=="OPTIX" and "RTX 5080" in d.name
    assert any(d.use for d in prefs.devices)
    scene.cycles.device="GPU"
    f.bpy.ops.render.render()
    start=time.perf_counter()
    while not f.ops.read_count or f.grade.busy():
        assert time.perf_counter()-start<90
        yield .05
    f.area.spaces.active.image=f.ops.viewer_image()
    p.ui.tab="picture"
    p.ui.folded=False
    p.ui.open.update(light=False,levels=True,gradients=False)
    p._focus_preview(p.ui)
    f.area.tag_redraw()
    yield 1.
    key=("graph",)
    x,y=f.hit(key,.53)
    node=f.grade.curve_node(scene)
    assert node
    initial=f.grade._curve_points(node)
    original=raw_preview.curve_table
    calls=[]
    def measured(sc,state):
        t=time.perf_counter()
        data=original(sc,state)
        if state.get("curve_override"):calls.append((time.perf_counter()-t)*1000)
        return data
    raw_preview.curve_table=measured
    before=f.grade._compositing["started"]
    g.invoke(None,ctx,f.event(x,y))
    assert p.ui.press==key
    state=p.ui.drag_preview
    assert state and state.get("prepared"),(list(p.drag_preview._ready),f.grade.busy())
    yield .15
    saved=[]
    timings=[]
    for j in range(12):
        start=time.perf_counter()
        for k in range(8):
            ev=f.event(x+k,y+(-20 if j%2 else 20)+k)
            g.modal(None,ctx,ev,set())
        timings.append((time.perf_counter()-start)*1000)
        yield .04
        assert p.ui.drag_preview is state
        assert state["shown"][-1]==state["raw_revision"]
        assert json.loads(state["curve_override"])==p.ui.curve_data
        assert f.grade._curve_points(node)==initial
        if j in (2,3):
            saved.append(np.array(state["output"].read(),dtype=np.float32).copy())
    delta=float(np.max(np.abs(saved[1]-saved[0])))
    assert np.isfinite(delta) and delta>.01,delta
    assert f.grade._compositing["started"]==before
    f.result.update(objects=len(f.settings.items),size=list(f.ops.viewer_image().size),
                    bursts=len(timings),moves=96,table_calls=len(calls),
                    burst_median_ms=round(float(np.median(timings)),3),
                    burst_max_ms=round(max(timings),3),table_ms=round(sum(calls),3),
                    live_pixel_delta=delta)
    assert len(calls)==1+len(timings),len(calls)
    # No intervening redraw between these moves and release.
    for k in range(6):g.modal(None,ctx,f.event(x+k,y+15+k),set())
    final=json.loads(json.dumps(p.ui.curve_data))
    g.exit(None,ctx,False)
    assert json.loads(state["curve_override"])==final
    assert p.ui.curve_scene is None
    table=state["curve_values"].copy()
    start=time.perf_counter()
    while f.grade.busy():
        assert time.perf_counter()-start<30
        yield .025
    yield .45
    assert json.loads(f.settings.curves)==final
    for curve,points in zip(f.grade.curve_node(scene).mapping.curves,final):
        assert len(curve.points)==len(points)
        for point,(a,b,handle) in zip(curve.points,points):
            assert max(abs(point.location[0]-a),abs(point.location[1]-b))<1.e-6
            assert point.handle_type==handle
    assert not any(t.name.startswith("CF temporary curve") for t in f.bpy.data.node_groups)
    f.result["commit"]=True
    def reference():
        # Independent evaluator using the unoptimized nested master/channel path.
        m=f.grade.curve_node(scene).mapping
        t=np.linspace(-2.,3.,2048,dtype=np.float32)
        return np.array([[m.evaluate(m.curves[k],m.evaluate(m.curves[3],float(v)))
                          for k in range(3)] for v in t],dtype=np.float32)
    np.testing.assert_array_equal(table[0,:,:3],reference())
    p._toggle_clip(scene)
    yield .55
    assert p.ui.clip and p.ui.clip_codes is not None
    for channel in ("Red","Green","Blue"):
        p.ui.channel=channel
        f.area.tag_redraw()
        yield .35
        x,y=f.hit(key,.43)
        stored=f.settings.curves
        g.invoke(None,ctx,f.event(x,y))
        g.modal(None,ctx,f.event(x+9,y+23),set())
        yield .09
        current=p.ui.drag_preview
        assert current and current["curve_draw"]
        values=current["curve_values"].copy()
        if channel=="Red":
            g.exit(None,ctx,False)
            np.testing.assert_array_equal(values[0,:,:3],reference())
            yield .65
        else:
            g.modal(None,ctx,f.event(x-12,y-8),set())
            g.exit(None,ctx,True)
            yield .12
            assert f.settings.curves==stored and p.ui.curve_scene is None
    f.result["channels"]=True
    # RGB edits must retain replay with clipping. Also keep the cancellation
    # check for an unavailable GPU path, independent of the overlay.
    f.result["clipped_gpu"]=True
    p._toggle_clip(scene)
    stored=f.settings.curves
    old=reference()
    from unittest.mock import patch
    with patch.object(p.drag_preview,"begin",side_effect=RuntimeError("test unavailable preview")):
        g.invoke(None,ctx,f.event(x,y))
    assert p.ui.drag_preview is None
    g.modal(None,ctx,f.event(x+4,y-14),set())
    yield .35
    assert f.settings.curves!=stored and p.ui.curve_fallback
    g.modal(None,ctx,f.event(x+12,y+10),set())
    g.exit(None,ctx,True)
    yield .45
    assert f.settings.curves==stored and p.ui.curve_scene is None
    np.testing.assert_array_equal(old,reference())
    f.result["fallback_cancel"]=True
    p.ui.clip=False
    f.bpy.ops.ed.undo_push(message="Curves baseline")
    g.invoke(None,ctx,f.event(x,y))
    g.modal(None,ctx,f.event(x+7,y-23),set())
    g.exit(None,ctx,False)
    yield .55
    committed=ctx.scene.crypto_color.curves
    assert committed!=stored
    assert "FINISHED" in f.bpy.ops.ed.undo()
    yield .3
    assert ctx.scene.crypto_color.curves==stored
    assert "FINISHED" in f.bpy.ops.ed.redo()
    yield .3
    assert ctx.scene.crypto_color.curves==committed
    assert not p.ui.curve_scene
    f.result["undo_redo"]=True
    f.result["ok"]=True


f.steps=exercise()
