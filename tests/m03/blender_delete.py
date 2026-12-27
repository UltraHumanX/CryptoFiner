"""Exercise both Delete menus on a private project copy with blender_rapid_tabs arguments."""
from pathlib import Path
import sys,time
from types import SimpleNamespace
import gpu
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"m02"))
import blender_rapid_tabs as f


def verify_preview(ctx):
    p=f.p
    p._warm_after_layout=warm
    d=p.drag_preview
    viewport=gpu.state.viewport_get()
    try:
        dummy=SimpleNamespace(wipe=None,clip=False)
        d.begin(ctx,dummy,None,("picture",),adjustment="warm",use_ready=False)
        shared=d._ready["global"][1]
        frames=[]
        for state in (shared.copy(),dummy.drag_preview):
            state["current"]=state["origin"]
            state["raw_values"]=state["raw_values"].copy()
            state["raw_values"][0,0,0]*=1.25
            state["raw_revision"]+=1
            d._render(state,p._gpu,warm=True)
            frames.append(np.array(state["output"].read(),dtype=np.float32))
        shared.pop("shown",None)
        f.result.setdefault("max_error",[]).append(float(np.max(np.abs(frames[0]-frames[1]))))
    finally:
        gpu.state.viewport_set(*viewport)
        gpu.state.blend_set("ALPHA")


warm=f.p._warm_after_layout


def exercise():
    p,grade,s=f.p,f.grade,f.settings
    prefs=f.ctx.preferences.addons["cycles"].preferences
    prefs.compute_device_type="OPTIX"
    prefs.refresh_devices()
    for device in prefs.devices:
        device.use=device.type=="OPTIX" and "RTX 5080" in device.name
    assert any(d.use for d in prefs.devices)
    f.scene.cycles.device="GPU"
    f.bpy.ops.render.render()
    f.area.spaces.active.image=f.bpy.data.images["Render Result"]
    clock=time.perf_counter
    start=clock()
    while not f.ops.read_count or grade.busy() or clock()-start<1.:
        assert clock()-start<60
        yield .02
    ui=p.ui
    ui.folded=False
    item=max(s.items,key=lambda o:len(o.layers))
    s.index=next(i for i,g in enumerate(s.items) if g==item)
    for base,owner in ((("mask",s.index),item),(("picture",),s)):
        ui.tab="picture" if owner==s else "layers"
        ui.open.update(light=False, gradients=True)
        ui.scroll=0.
        p.props.muted=True
        try:
            while len(owner.layers)<3:
                g=owner.layers.add()
                g.paint="IMAGE"
                g.image=f.bpy.data.images["card_tex_logos"]
                g.enabled=True
        finally:p.props.muted=False
        grade.request(f.scene)
        f.area.tag_redraw()
        yield 1.5
        f.area.tag_redraw()
        yield .65
        stats=f.result[base[0]]=[]
        while owner.layers:
            n=len(owner.layers)
            i=0 if n==2 else n//2
            key=("more",)+base+(f"layer:{i}",)
            f.click(key)
            yield .3
            assert ui.sheet[2][2][0]=="delete"
            d=p.drag_preview
            atlas=d._ready.get("global",(None,{}))[1].get("stationary_tex")
            calls=[]
            old=grade.rebuild
            def measured(*args):
                t=clock()
                try:return old(*args)
                finally:calls.append(round(1000*(clock()-t),2))
            grade.rebuild=measured
            ticks=[clock()]
            f.click(("option",2))
            ticks.append(clock())
            while clock()-ticks[0]<.8:
                yield .001
                ticks.append(clock())
            grade.rebuild=old
            stats.append(dict(n=n,click=round((ticks[1]-ticks[0])*1000,2),
                gap=round(1000*max(b-a for a,b in zip(ticks,ticks[1:])),2),rebuild=calls))
            assert len(owner.layers)==n-1
            assert not calls
            tree=grade.tree_of(f.scene)
            assert tree["cf_stack"]==grade._stack_key(s,grade._base_nodes(tree)[0])
            scope="Global" if owner==s else str(s.index)
            assert (grade.PREFIX+"Stack "+scope in tree.nodes)==bool(owner.layers)
            assert grade.PREFIX+f"Layer {scope} {n-1}" not in tree.nodes
            for j,g in enumerate(owner.layers):
                name=f"Layer {scope} {j}"
                node=tree.nodes[grade.PREFIX+name]
                assert node.inputs["Image"].is_linked and node.outputs[0].is_linked
                if g.paint=="IMAGE" and g.image:
                    mapping=tree.nodes[grade.PREFIX+"Map "+name]
                    assert mapping.inputs["UV"].is_linked and node.inputs["Texture"].is_linked
            stats[-1]["reused"]=d._ready["global"][1]["stationary_tex"] is atlas
            if atlas is not None:assert stats[-1]["reused"]
            p._warm_after_layout=verify_preview
            f.area.tag_redraw()
            yield .45
    assert f.result["max_error"]==[0.]*sum(len(f.result[k]) for k in ("mask","picture"))
    assert f.bpy.ops.ed.undo()=={"FINISHED"}
    yield .45
    assert len(f.ctx.scene.crypto_color.layers)==1
    assert f.bpy.ops.ed.redo()=={"FINISHED"}
    yield .45
    assert not f.ctx.scene.crypto_color.layers
    f.result["undo_redo"]=True
    f.result["ok"]=True


f.steps=exercise()
