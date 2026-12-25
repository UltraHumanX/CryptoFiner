"""Timed Viewer operations on the private project. See blender_rapid_tabs.py."""
import sys
import time
from pathlib import Path
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"m02"))
import blender_rapid_tabs as f


def exercise():
    p, ops, st, scene = f.p, f.ops, f.settings, f.scene
    area, ui = f.area, p.ui
    area.spaces.active.show_gizmo=True
    area.spaces.active.show_region_ui=False
    area.spaces.active.image=f.bpy.data.images["Render Result"]
    ui.folded=False
    ui.tab="picture"
    f.ctx.view_layer.use_pass_cryptomatte_object=True
    f.ctx.view_layer.update_render_passes()
    yield .45
    assert f.bpy.ops.render.render()=={"FINISHED"}
    deadline=time.monotonic()+55
    while not ops.read_count or f.grade.busy() or ops.reading:
        assert time.monotonic()<deadline,st.status
        yield .08
    image=ops.viewer_image()
    area.spaces.active.image=image
    yield .65
    now=time.perf_counter
    assert p._raw_viewer(scene,image)
    f.result["resolution"]=list(image.size)
    t=now()
    baseline=ops._output_display(scene,image)[::-1]
    expected=p.native.clipping(baseline)
    del baseline
    f.result["png_ms"]=round((now()-t)*1000,1)
    original=ops._output_display
    def forbidden(*args):
        raise AssertionError("Raw Viewer must not write a PNG")
    ops._output_display=forbidden
    t=now()
    p._act(f.ctx,("clip",))
    f.result["toggle_ms"]=round((now()-t)*1000,2)
    assert ui.clip and ui.clip_codes is None
    yield .03
    for _ in range(5):
        p._act(f.ctx,("clip",))
        assert not ui.clip and ui.clip_codes is None
        p._act(f.ctx,("clip",))
    t=now()
    while ui.clip_codes is None:
        assert now()-t<4 and ui.clip
        yield .01
    f.result["mask_ms"]=round((now()-t)*1000,1)
    f.result["different_pixels"]=int(np.count_nonzero(expected!=ui.clip_codes))
    assert np.array_equal(expected,ui.clip_codes)
    p._act(f.ctx,("clip",))
    ops._output_display=original
    assert not ui.clip and ui.clip_codes is None
    yield .3

    # Use the actual Windows encoder. Intercept only OS publication.
    if sys.platform=="win32":
        import importlib
        clipboard=importlib.import_module(f.root.name+".clipboard_image")
        output=importlib.import_module(f.root.name+".output")
        assert not output.active(scene)
        published=[]
        clipboard.publish=lambda payload,seq:published.append(len(payload[0]))
        frames=[]
        shimmer=p._copy_shimmer
        def observe(stamp):
            pose=shimmer(stamp)
            if pose[1]>0.:frames.append((now(),*pose))
            return pose
        p._copy_shimmer=observe
        start_copy=p._viewer_copy
        def check_copy(*args):
            job=start_copy(*args)
            assert job is not None
            return job
        p._viewer_copy=check_copy
        t=now()
        f.click(("copy_image",))
        while not published or ui.copy_start is not None:
            assert now()-t<6, (ui.feedback,len(frames))
            yield .015
        assert len(published)==1 and published[0]>100 and len({x for _,x,a in frames})>=4
        f.result.update(copy_frames=len(frames),png_bytes=published[0],
                        max_frame_gap_ms=round(max(b[0]-a[0] for a,b in zip(frames,frames[1:]))*1000,1))
        p._viewer_copy=start_copy
        p._copy_shimmer=shimmer

    previous=st.opacity
    for paint in ("SOLID","GRADIENT"):
        layer=st.layers.add()
        layer.paint=paint
        layer.enabled=True
    f.grade.request(scene)
    yield .7
    while f.grade.busy():
        assert now()<deadline
        yield .05
    rebuilt=[]
    original=f.grade.rebuild
    def count(*args):
        rebuilt.append(True)
        return original(*args)
    f.grade.rebuild=count
    t=now()
    p._act(f.ctx,("reset","gradients"))
    f.result["reset_ms"]=round((now()-t)*1000,2)
    yield .7
    while f.grade.busy():
        assert now()<deadline
        yield .05
    f.grade.rebuild=original
    f.result["rebuilds"]=len(rebuilt)
    assert not rebuilt and not st.layers and st.opacity==previous and st.items
    f.result["ok"]=True


f.steps=exercise()
