"""Run like blender_rapid_tabs.py with a private scene and Blender profile."""
import sys
import time
from pathlib import Path
import numpy as np

sys.path.insert(0,str(Path(__file__).parent))
import blender_rapid_tabs as f

p,d=f.p,f.p.drag_preview
clock=time.perf_counter
samples=[]
images={}
draw_mode=d.draw_mode
probe=False


def measure(state,cache,frame,size,theme,mode_pass):
    start=clock()
    draw_mode(state,cache,frame,size,theme,mode_pass)
    samples.append((clock(),(clock()-start)*1000,mode_pass))
    if probe and mode_pass not in images:
        images[mode_pass]=np.array(state["output"].read(),copy=True)


def exercise():
    assert p._width("Global",14)>0 and p._percent_height(14)>0
    f.bpy.ops.render.render()
    f.area.spaces.active.image=f.bpy.data.images["Render Result"]
    deadline=clock()+60
    while not f.ops.read_count or f.grade.busy():
        assert clock()<deadline
        yield .05
    settings=f.settings
    ui=p.ui
    ui.folded=False
    item=settings.items[settings.index]
    layer=f.settings.layers.add()
    layer.paint="SOLID"
    layer.enabled=True
    layer.color_a=(.15,.42,.67)
    layer.opacity=75
    idx=len(settings.layers)-1
    settings.layer_index=idx
    path=("picture",f"layer:{idx}")
    local=item.layers.add()
    local.enabled=True
    local.paint="SOLID"
    local.opacity=80
    item.layer_index=len(item.layers)-1
    f.grade.request(f.scene)
    ui.tab="picture"
    ui.open["gradients"]=True
    p._inspect(settings,path)
    f.area.tag_redraw()
    while f.grade.busy() or not d.mode_replay(f.scene,path,layer,"MULTIPLY"):
        assert clock()<deadline,(tuple(d._ready),list(d._warm_attempt))
        yield .05
    yield .6
    key=("inspector_choice","mode",*path)
    row_key=("choice","mode",*path)
    assert f.hit(key)!=f.hit(row_key)
    f.g.test_select(None,f.ctx,f.hit(key))
    assert ui.hover==key and not p.Canvas.hovered(None,row_key)
    f.click(key)
    yield .5
    assert p._blend_menu(ui)
    options=[k for k,*_ in ui.hits if k[0]=="option" and ui.sheet[2][k[1]][0]!=layer.mode]
    assert len(options)>5
    generation=f.grade._compositing["started"]
    original=layer.mode
    global probe
    probe=True
    ui.keep_hover=deadline  # Synthetic pointer events do not set Blender gizmo highlight.
    for k in options[:2]:
        f.g.test_select(None,f.ctx,f.hit(k))
        f.area.tag_redraw()
        yield .14
        assert ui.blend_shown and ui.blend_shown[1]==ui.sheet[2][k[1]][0],(ui.hover,ui.blend_shown is not None)
    probe=False
    assert len(images)==2 and not np.array_equal(*images.values())
    images.clear()
    points=[f.hit(k) for k in options]
    samples.clear()
    for i in range(60):
        for j in range(3):
            f.g.test_select(None,f.ctx,points[(i*3+j)%len(points)])
        yield .007
        assert layer.mode==original and not f.grade.busy()
    assert f.grade._compositing["started"]==generation
    assert len(samples)>10
    f.result.update(frames=len(samples),max_submit_ms=max(t for _,t,_ in samples),
                    interval_ms=np.percentile(np.diff([t for t,_,_ in samples])*1000,[50,95,100]).tolist())
    f.g.test_select(None,f.ctx,(1,1))
    yield .12
    assert not ui.blend_shown and layer.mode==original
    assert f.bpy.ops.crypto_color.pick_cancel()=={"FINISHED"} and not ui.sheet
    yield .4
    f.click(key)
    yield .45
    target=options[0]
    value=ui.sheet[2][target[1]][0]
    f.g.test_select(None,f.ctx,f.hit(target))
    yield .12
    f.click(target)
    assert layer.mode==value and not ui.sheet
    yield .5
    deadline=clock()+25
    local_path=("mask",settings.index,f"layer:{item.layer_index}")
    local_key=("choice","mode",*local_path)
    ui.tab="layers"
    p._close_inspector()
    f.area.tag_redraw()
    while f.grade.busy() or not d.mode_replay(f.scene,local_path,local,"MULTIPLY"):
        assert clock()<deadline,list(d._ready)
        yield .05
    yield .45
    ui.keep_hover=deadline
    f.click(local_key)
    yield .4
    local_mode=local.mode
    row=next(k for k,*_ in ui.hits if k[0]=="option" and ui.sheet[2][k[1]][0]!=local_mode)
    f.g.test_select(None,f.ctx,f.hit(row))
    yield .15
    assert ui.blend_shown and ui.blend_shown[0]==local_key
    f.g.invoke(None,f.ctx,f.event(1,1))
    f.g.exit(None,f.ctx,False)
    yield .15
    assert not ui.sheet and not ui.blend_shown and local.mode==local_mode
    ui.tab="mask"
    p._close_inspector()
    vl=f.grade.view_layer(f.scene,f.ctx.view_layer)
    setattr(vl,f.ops.PASS_PROPS[settings.layer],False)
    f.area.tag_redraw()
    yield .5
    assert any(k[0]=="mask" for k,*_ in ui.hits)
    assert any(k[0]=="mark_all" for k,*_ in ui.hits)
    assert f.ops.owners_of(f.scene) is not None
    f.click(("object_tool",settings.index))
    yield .45
    assert ui.tab=="mask" and ui.inspector==local_path
    queued=[]
    old=p._later
    try:
        p._later=queued.append
        for button in ("dir_text","browse_dir"):
            p._act(f.ctx,(button,))
            assert not ui.entry
        assert len(queued)==2 and all("browse_output" in fn.__code__.co_names for fn in queued)
    finally:
        p._later=old
    f.result["ok"]=True


d.draw_mode=measure
f.steps=exercise()
