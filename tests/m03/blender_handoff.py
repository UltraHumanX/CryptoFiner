"""Factory UI -- [--verify] <10|30|100> <isolated-addon>.

HANDOFF reports active count, repeat, gesture, fast draws, press ms, first
synchronized GPU frame ms (-1 for fallback), median GPU move ms. Run parity
separately since full-image readback disrupts interactive timings.
"""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"m01"))
import profile_live as f

d=f.addon.drag_preview
clock=f.clock
scene=f.scene
s=f.settings
grade=f.grade
cache={}


def probe(count):
    with tempfile.TemporaryDirectory() as folder:
        path=str(Path(folder)/"probe.exr")
        f.ops._save_render(f.bpy.data.images["Render Result"],scene,path,"EXR")
        *_,masks,combined=f.ops.crypto.decode(*f.ops._decode_args(scene,f.layer,path))
        assert len(masks)==100
        f.ops._store_mask_map(masks,scene,combined=combined)
    f.area.spaces.active.image=f.ops.viewer_image()
    d.clear_cache()
    path=("mask",0,"layer:0")
    layer=s.items[0].layers[0]
    ui=SimpleNamespace(hover=None,inspector=None,image_move=None,tab="picture",edit=path,wipe=None,clip=False,press=None,drag_preview=None)
    ctx=SimpleNamespace(scene=scene,space_data=f.area.spaces.active)
    assert d.warmup(ctx,ui,cache,global_only=True)
    assert "global" in d._ready,(count,len(s.items),list(d._ready))
    print("READY",count,flush=True)
    if "--tiles" in sys.argv:
        sys.path.insert(0,str(Path(__file__).resolve().parent))
        from tile_probe import compare
        compare(f, d._ready["global"][1], cache, count)
        return
    for repeat in range(2):
        if repeat:
            d.warmup(ctx,ui,cache,global_only=True)
        for _ in range(3):d.warmup(ctx,ui,cache)
        assert "layer" in d._ready
        verify="--verify" in sys.argv
        if verify:
            # Same Viewer and original prediction. The reference uses a
            # separate full-frame replay with an independently updated atlas.
            check=SimpleNamespace(wipe=None,clip=False,drag_preview=None)
            d.begin(ctx,check,None,("picture",),adjustment="warm",use_ready=False)
            raw=check.drag_preview
            assert raw and raw.get("raw_input")
            raw["current"]=raw["origin"]
            reference_cache=cache.copy()
            if hasattr(d,"_tile_index"):
                key=("drag_raw",False,raw["colorspace"])
                reference_cache[key]=d._shader(False,False,raw["colorspace"],indexed=False)
            d._render(raw,reference_cache,warm=True)
        jobs=grade._compositing["started"]
        chain=clock()
        for kind,owner,prop,base,step in (
            ("light",s,"g_exposure",.3,.02),("temp",s,"g_temperature",4.,.6),
            ("opacity",layer,"opacity",37.,2.),("gradient",layer,"angle",25.,3.),
            ("stop",layer,"pos_a",.08,.01),("back",s,"g_exposure",-.2,.015)):
            fill=owner==layer
            start=clock()
            d.begin(ctx,ui,layer if fill else None,path if fill else ("picture",),
                    adjustment=None if fill else prop,ready_only=False)
            press=clock()-start
            first=None
            frames=[]
            for j in range(8):
                t=clock()
                state=ui.drag_preview
                f.addon.props.muted=True
                setattr(owner,prop,base+j*step+repeat*step)
                f.addon.props.muted=False
                if state and (d.move(scene,ui,layer,stop=kind=="stop") if fill else d.adjust(scene,ui)):
                    d._render(state,cache,warm=True)
                    with state["fb"].bind():
                        state["fb"].read_color(0,0,1,1,4,0,"FLOAT")
                    frames.append((clock()-t)*1000)
                    if first is None:first=clock()-start
                else:
                    grade.request_fill(scene,path) if fill else grade.request(scene)
                f.area.tag_redraw()
                yield .008
            if verify:
                assert len(frames)==8,(count,kind)
                raw.update(adjustment="warm",carry=True)
                assert d.adjust(scene,check)
                i=raw["mode_slots"][layer.as_pointer()]
                ax,ay,tx,ty=map(int,raw["metadata"][4,i])
                w,h=map(int,raw["metadata"][5,i,:2])
                top=raw["size"][1]-ty
                window=slice(top-h,top),slice(tx,tx+w)
                owner0=s.items[0]
                factor,(ys,xs)=d._coverage(owner0,f.ops.preview_masks[None],{})
                mask=factor[top-h-ys.start:top-ys.start,tx-xs.start:tx+w-xs.start]
                assert mask.shape==(h,w)
                sample=d._stationary_ramp(layer,tuple(owner0.bbox),raw["size"],window,raw["half_coords"],mask)
                assert d._update_stationary_ramp(cache,raw["stationary_tex"],(ax,ay),sample)
                d._render(raw,reference_cache,warm=True)
                got=np.asarray(ui.drag_preview["output"].read(),dtype=np.float32)
                expected=np.asarray(raw["output"].read(),dtype=np.float32)
                error=float(np.max(np.abs(got-expected)))
                print("PARITY",kind,error,flush=True)
                assert error==0
                del got,expected
            d.finish(scene,ui)
            if first is None:first=-.001
            print("HANDOFF",count,repeat,kind,len(frames),round(press*1000,2),
                  round(first*1000,2),round(float(np.median(frames)),2) if frames else "-",flush=True)
            yield .012
        end=clock()
        print("CHAIN",count,repeat,round((end-chain)*1000,2),grade._compositing["started"]-jobs,flush=True)
        while grade.busy():
            assert clock()-end<45
            yield .005
        print("SETTLED",count,repeat,round((clock()-end)*1000,2),flush=True)
        if verify:
            del raw,check
            # Exact final Viewer must survive a fresh complete RNA sync.
            before=grade._compositing["finished"]
            viewer=f.ops.viewer_image()
            pixels=np.empty(len(viewer.pixels),np.float32)
            viewer.pixels.foreach_get(pixels)
            grade.sync(scene)
            grade._refresh(grade.tree_of(scene).nodes,s)
            grade._settle_later(scene)
            while grade.busy() or grade._compositing["finished"]<=before:
                assert clock()-end<45
                yield .005
            fresh=np.empty_like(pixels)
            f.ops.viewer_image().pixels.foreach_get(fresh)
            assert np.array_equal(pixels.view(np.uint32),fresh.view(np.uint32))
            print("FINAL MATCH",count,repeat,flush=True)
            del pixels,fresh
        ui.drag_preview=None
        d.clear_cache()
    f.area.spaces.active.image=f.ops.viewer_image()


f.steps=f.exercise((int(sys.argv[-2]),),after_count=probe)
