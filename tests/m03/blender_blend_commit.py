"""Run with blender_rapid_tabs arguments in an isolated Blender profile."""
import hashlib
from pathlib import Path
import sys
import time
from types import SimpleNamespace

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"m02"))
import blender_rapid_tabs as f


def exported():
    path=Path(f.folder.name)/"blend.png"
    f.ops._save_render(f.ops.graded_image(),f.ctx.scene,str(path),"PNG16",fast=True)
    image=f.bpy.data.images.load(str(path),check_existing=False)
    try:
        pixels=np.empty(len(image.pixels),dtype=np.float32)
        assert pixels.size
        image.pixels.foreach_get(pixels)
        return hashlib.sha256(pixels).hexdigest()
    finally:
        f.bpy.data.images.remove(image)


def check_full_tiles(p,pixels,mode_pass):
    """Replay the exact same render with full-sized constant textures."""
    d=p.drag_preview
    original,limit=d._operations,d.LIMIT
    def expanded(*args):
        ops=original(*args)
        for op in ops:
            if op["kind"]==0 and op["fill"].paint=="SOLID" and op["domain"] is None:
                op["domain"]=args[-1]
        return ops
    dummy=SimpleNamespace(clip=False)
    try:
        d._operations=expanded
        d.LIMIT=768*1024**2
        d.begin(f.ctx,dummy,None,("picture",),adjustment="warm",use_ready=False)
    finally:
        d._operations,d.LIMIT=original,limit
    state=dummy.drag_preview
    state["current"]=state["origin"]
    d._render(state,p._gpu,warm=True)
    i,mode=mode_pass
    table=state["metadata"].copy()
    assert not table[5,i,3]
    table[0,i,1]=mode
    state["operations_now_tex"]=d._texture(table)
    state.pop("shown",None)
    d._render(state,p._gpu,warm=True)
    atlas=state["stationary_tex"]
    f.result["reference_size"]=[atlas.width,atlas.height]
    reference=np.array(state["output"].read(),dtype=np.float32,copy=True)
    f.result["max_error"]=float(np.abs(reference-pixels).max())
    assert np.array_equal(reference,pixels),f.result["max_error"]


def exercise():
    p,ui=f.p,f.p.ui
    f.bpy.ops.render.render()
    f.area.spaces.active.image=f.bpy.data.images["Render Result"]
    deadline=time.monotonic()+90
    while not f.ops.read_count or f.grade.busy():
        assert time.monotonic()<deadline
        yield .05
    f.area.spaces.active.image=f.ops.viewer_image()
    if "--stack" in sys.argv:
        for paint in ("GRADIENT","SOLID"):
            base=f.settings.layers.add()
            base.paint=paint
            base.enabled=True
            base.color_a=(.67,.2,.1)
            base.opacity=35
    layer=f.settings.layers.add()
    layer.paint="SOLID"
    layer.enabled=True
    layer.opacity=75
    layer.color_a=(.15,.42,.67)
    index=len(f.settings.layers)-1
    f.settings.layer_index=index
    path=("picture",f"layer:{index}")
    key=("inspector_choice","mode",*path)
    split="--compare" in sys.argv
    if split:
        p.drag_preview.clear_cache()
        p._toggle_wipe(f.scene)
        assert ui.wipe is not None
    f.result["split"]=split
    ui.tab="picture"
    ui.folded=False
    ui.open["gradients"]=True
    p._inspect(f.settings,path)
    f.grade.request(f.scene)
    f.area.tag_redraw()
    while f.grade.busy() or not p.drag_preview.mode_replay(f.scene,path,layer,"MULTIPLY"):
        assert time.monotonic()<deadline,(list(p.drag_preview._ready),list(p.drag_preview._warm_attempt))
        yield .05
    f.result["layers"]=len(f.settings.layers)
    yield .5
    original=layer.mode
    before=exported()
    f.bpy.ops.ed.undo_push(message="Blend baseline")
    pushes=[]
    undo=p._undo_step
    def count():
        pushes.append(layer.mode)
        undo()
    p._undo_step=count
    ui.keep_hover=deadline
    for action in ("escape","outside","commit"):
        f.g.test_select(None,f.ctx,f.hit(key))
        f.click(key)
        f.area.tag_redraw()
        yield .1
        while ui.menu_progress<.999 or not any(k[0]=="option" for k,*_ in ui.hits):
            assert ui.sheet and time.monotonic()<deadline,action
            f.area.tag_redraw()
            yield .04
        target=next(k for k,*_ in ui.hits if k[0]=="option" and ui.sheet[2][k[1]][0]!=original)
        mode=ui.sheet[2][target[1]][0]
        xy=f.hit(target)
        f.g.test_select(None,f.ctx,xy)
        yield .15
        assert ui.blend_shown and ui.blend_shown[:2]==(key,mode)
        if action=="escape":
            state=ui.blend_shown[2]
            pixels=np.array(state["output"].read(),dtype=np.float32,copy=True)
            assert np.isfinite(pixels).all()
            f.result["hover_sha"]=hashlib.sha256(pixels).hexdigest()
            atlas=state["stationary_tex"]
            f.result["atlas_size"]=[atlas.width,atlas.height]
            if "--stack" in sys.argv:
                assert state["metadata"][5,ui.blend_shown[3][0],3]==1
                check_full_tiles(p,pixels,ui.blend_shown[3])
            del state,pixels,atlas
        assert layer.mode==original and not pushes
        if action=="escape":
            assert exported()==before
            assert f.bpy.ops.crypto_color.pick_cancel()=={"FINISHED"}
        elif action=="outside":
            x,y,w,h=next(hit[1:5] for hit in ui.hits if hit[0]==key)
            f.g.invoke(None,f.ctx,f.event(round(x+w/2),round(y+h/2)))
            f.g.exit(None,f.ctx,False)
        else:
            f.click(target)
        assert not ui.sheet and not ui.blend_shown,action
        assert p._find(*xy)[0]!=target,action
        yield .45
        if action!="commit":
            assert layer.mode==original and not pushes and not ui.blend_shown
    p._undo_step=undo
    assert pushes==[mode] and layer.mode==mode
    while f.grade.busy():
        assert time.monotonic()<deadline
        yield .05
    after=exported()
    assert after!=before
    assert "FINISHED" in f.bpy.ops.ed.undo()
    yield .3
    assert f.ctx.scene.crypto_color.layers[index].mode==original
    assert "FINISHED" in f.bpy.ops.ed.redo()
    yield .3
    assert f.ctx.scene.crypto_color.layers[index].mode==mode
    f.result.update(ok=True,original=original,commit=mode,undo_steps=len(pushes),
                    committed_png=before,changed_png=after)


f.steps=exercise()
