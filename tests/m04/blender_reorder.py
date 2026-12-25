"""Private Blender UI test. Use the blender_rapid_tabs arguments."""
import sys
import time
from pathlib import Path
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"m02"))
import blender_rapid_tabs as f


def exercise():
    p,scene,s,ctx,ui=f.p,f.scene,f.settings,f.ctx,f.p.ui
    bpy,grade,ops,clock=f.bpy,f.grade,f.ops,time.perf_counter
    f.area.spaces.active.image=bpy.data.images["Render Result"]
    f.area.spaces.active.show_gizmo=True
    f.area.spaces.active.show_region_ui=False
    layer=ctx.view_layer
    layer.use_pass_uv=layer.use_pass_cryptomatte_object=True
    layer.update_render_passes()
    s.layer="CryptoObject"
    scene.cycles.device="GPU"
    prefs=ctx.preferences.addons["cycles"].preferences
    prefs.compute_device_type="METAL" if sys.platform=="darwin" else "OPTIX"
    prefs.refresh_devices()
    for device in prefs.devices:
        device.use=device.type==prefs.compute_device_type and (sys.platform=="darwin" or "5080" in device.name)
    assert any(d.use for d in prefs.devices)
    assert bpy.ops.render.render()=={"FINISHED"}
    deadline=clock()+75
    def wait():
        yield .12
        while not ops.read_count or grade.busy() or ops.reading:
            assert clock()<deadline,s.status
            yield .02
    yield from wait()
    f.area.spaces.active.image=ops.viewer_image()
    s.index=max(range(len(s.items)),key=lambda i:s.items[i].pixels)
    ui.tab="layers"
    ui.folded=ui.no_active=False
    item=s.items[s.index]
    p.props.muted=True
    try:
        item.layers.clear()
        for i,paint in enumerate(("IMAGE","IMAGE","IMAGE","GRADIENT")):
            g=item.layers.add()
            g.paint=paint
            g.label=f"Test {i}"
            g.enabled=True
            g.opacity=(48,0,75,100)[i]
            if paint=="IMAGE":g.image=bpy.data.images["card_tex_logos"]
        item.layer_index=1
    finally:
        p.props.muted=False
    grade.request(scene)
    f.area.tag_redraw()
    yield from wait()
    yield .85
    samples=[]
    draw=p._draw_panel
    def observe(context):
        draw(context)
        if p.ui is ui:
            samples.append((clock(),*ui.box[1::2],ui.anim.resizing))
    p._draw_panel=observe
    f.result["tabs"]=[]
    for i in [0,2,1,2]:
        samples.clear()
        f.click(("tab",i))
        yield .55
        assert samples and ui.tab==("picture","mask","layers")[i]
        trace=[(round((t-samples[0][0])*1000,1),round(h,1),b) for t,y,h,b in samples]
        # A long tab should spring back from its overshoot continuously. r3
        # stayed pinned at the ceiling and snapped to the final size at rest.
        if i!=2:
            end=trace[-1][1]
            peak_index=max(range(len(trace)),key=lambda j:trace[j][1])
            peak=trace[peak_index][1]
            if peak>end+3:
                assert any(end+.4<h<peak-.4 for t,h,_ in trace[peak_index+1:])
        f.result["tabs"].append(dict(tab=i,trace=trace))
    p._draw_panel=draw
    calls=[]
    original=grade.rebuild
    def watch(*a,**kw):
        t=clock()
        try:return original(*a,**kw)
        finally:calls.append(round((clock()-t)*1000,2))
    grade.rebuild=watch
    f.result["moves"]=[]
    def viewer():
        image=ops.viewer_image()
        pixels=np.empty(image.size[0]*image.size[1]*4,dtype=np.float32)
        image.pixels.foreach_get(pixels)
        return pixels
    def order():
        return [g.label for g in f.ctx.scene.crypto_color.items[s.index].layers]
    bpy.ops.ed.undo_push(message="Reorder baseline")
    reference=viewer()
    for src,dst in [(3,0),(0,3),(0,2)]:
        key=("selectlayer","mask",s.index,"layer:"+str(src))
        pos=f.hit(key,.045)
        expected=[g.label for g in item.layers]
        expected.insert(dst,expected.pop(src))
        value=item.layers[item.layer_index].label
        t=clock()
        f.g.invoke(None,ctx,f.event(*pos))
        assert ui.press==key,ui.press
        times=[t,clock()]
        for n in range(1,37):
            f.g.modal(None,ctx,f.event(pos[0],round(pos[1]+(dst-src)*52*ui.overlay_scale*f.ease(n/36))),set())
            yield 1/60
            times.append(clock())
        assert ui.drag_target==dst,(src,dst,ui.drag_target)
        t=clock()
        f.g.exit(None,ctx,False)
        drop=1000*(clock()-t)
        yield from wait()
        yield .35
        assert [g.label for g in item.layers]==expected and item.layers[item.layer_index].label==value
        tree=grade.tree_of(scene)
        assert tree["cf_stack"]==grade._stack_key(s,grade._base_nodes(tree)[0])
        last=tree.nodes[grade.PREFIX+f"grad2 {s.index}"]
        for j,g in enumerate(item.layers):
            node=tree.nodes[grade.PREFIX+f"Layer {s.index} {j}"]
            assert node.inputs["Image"].links[0].from_node==last
            assert node.inputs["Texture"].is_linked==(g.paint=="IMAGE")
            last=node
        if src==0 and dst==3:
            delta=float(np.max(np.abs(viewer()-reference)))
            f.result["roundtrip_error"]=delta
            assert delta<1e-6,delta
        f.result["moves"].append(dict(drop=round(drop,2),gap=round(1000*max(b-a for a,b in zip(times,times[1:])),2)))
    grade.rebuild=original
    f.result["rebuilds"]=calls
    assert not calls,calls
    index=s.index
    after=order()
    before=after.copy()
    before.insert(src,before.pop(dst))
    assert bpy.ops.ed.undo()=={"FINISHED"}
    yield .55
    assert [g.label for g in ctx.scene.crypto_color.items[index].layers]==before
    assert bpy.ops.ed.redo()=={"FINISHED"}
    yield .55
    assert [g.label for g in ctx.scene.crypto_color.items[index].layers]==after
    f.result["undo_redo"]=True
    f.result["ok"]=True


f.steps=exercise()
