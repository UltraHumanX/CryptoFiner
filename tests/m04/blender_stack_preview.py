"""Private Blender UI regression. Use the blender_rapid_tabs arguments."""
import os
import hashlib
import sys
import tempfile
import time
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "m02"))
import blender_rapid_tabs as f


def check_outputs(scene, image, item):
    """Compare output pixels, intercepting only the external handoffs."""
    bpy, ops, p = f.bpy, f.ops, f.p
    from importlib import import_module
    clip = import_module(f.addon.__name__+".clipboard_image")
    folder = Path(ops.working_root(f.settings))
    tree = f.grade.tree_of(scene)
    links = [n for n in tree.nodes if n.type=="IMAGE" and n.image==image]
    assert len(links)>=len(item.layers), len(links)
    assert all(g.image==image for g in item.layers) and tuple(image.size)==(6622,3157)
    def digest(path, *, live=True):
        source=bpy.data.images.load(str(path),check_existing=False)
        try:
            assert tuple(source.size)==(2000,2000)
            pixels=np.empty(len(source.pixels),np.float32)
            source.pixels.foreach_get(pixels)
            if live and os.getenv("CF_FRAMES"):
                target=Path(os.environ["CF_FRAMES"])/("export-"+Path(path).stem+".npy")
                if not target.exists():
                    np.save(target,pixels.reshape(2000,2000,4))
            return hashlib.sha256(pixels).hexdigest()
        finally:
            bpy.data.images.remove(source)
    if hasattr(f, "fixed_input"):
        viewer = ops.graded_image()
        pixels = np.empty((2000, 2000, 4), np.float32)
        viewer.pixels.foreach_get(pixels.ravel())
        fixed, changed = f.fixed_input("export-viewer", pixels)
        del pixels
    saved=folder/"test-save.png"
    assert bpy.ops.crypto_color.save_graded(filepath=str(saved))=={"FINISHED"}
    sent=[]
    original=ops.run_in_photoshop
    try:
        ops.run_in_photoshop=lambda ctx,path,kind:sent.append(Path(path))
        assert bpy.ops.crypto_color.send_graded()=={"FINISHED"}
    finally:
        ops.run_in_photoshop=original
    assert len(sent)==1 and sent[0].is_file()
    captured=[digest(saved),digest(sent[0].parent/"graded.png")]
    if sys.platform=="win32":
        viewer=ops.graded_image()
        assert p._raw_viewer(scene,viewer) and not f.addon.output.active(scene)
        thread,box,_,_=p._viewer_copy(scene,viewer,())
        thread.join(10)
        assert not thread.is_alive()
        copied=ops._waited(box)
    # Force Blender to regenerate the original stack without any preview caches.
    p._warm_after_layout=lambda context:None
    p.drag_preview.clear_cache()
    last=item.layers[-1]
    opacity=last.opacity
    for value in (0.,opacity):
        last.opacity=value
        f.grade.request(scene)
        yield .2
        deadline=time.monotonic()+15
        while f.grade.busy():
            assert time.monotonic()<deadline
            yield .05
    viewer=ops.graded_image()
    for path,fast in ((saved,True),(sent[0].parent/"graded.png",False)):
        ops._save_render(viewer,scene,str(path),"PNG16",fast=fast)
    assert captured==[digest(saved),digest(sent[0].parent/"graded.png")]
    if sys.platform=="win32":
        pixels=np.empty(len(viewer.pixels),np.float32)
        viewer.pixels.foreach_get(pixels)
        assert copied==clip.encode(pixels.reshape(2000,2000,4),[])
        f.result["copy_original"]=True
    f.result["output_pixels"] = captured
    f.result.update(save_original=True,photoshop_payload=True)
    if hasattr(f, "fixed_input"):
        control = f.result["export_control"] = dict(viewer_changed=changed, pixels=[])
        proxy = bpy.data.images.new("Export control", width=2000, height=2000,
                                    alpha=True, float_buffer=True)
        try:
            proxy.alpha_mode = "PREMUL"
            proxy.pixels.foreach_set(fixed.ravel())
            proxy.update()
            check = np.empty_like(fixed)
            proxy.pixels.foreach_get(check.ravel())
            np.testing.assert_array_equal(check, fixed)
            with tempfile.TemporaryDirectory() as temp:
                for fast in (True, False):
                    path = Path(temp) / ("save.png" if fast else "send.png")
                    ops._save_render(proxy, scene, str(path), "PNG16", fast=fast)
                    control["pixels"].append(digest(path, live=False))
        finally:
            bpy.data.images.remove(proxy)


def exercise():
    p, ui, scene = f.p, f.p.ui, f.scene
    bpy, st, d = f.bpy, f.settings, p.drag_preview
    f.ctx.view_layer.use_pass_uv = True
    f.ctx.view_layer.update_render_passes()
    bpy.ops.render.render()
    f.area.spaces.active.image = bpy.data.images["Render Result"]
    deadline = time.monotonic() + 35
    while not f.ops.read_count or f.grade.busy():
        assert time.monotonic() < deadline
        yield .05
    f.area.spaces.active.image = f.ops.viewer_image()
    large = os.getenv("CF_TEST_LARGE_UV") == "1"
    st.index = st.items.find("robo-eyes") if large else 0
    assert 0 <= st.index < len(st.items)
    if large:
        original_image = next(n.image for n in bpy.data.materials[st.items[st.index].name].node_tree.nodes
                              if n.type == "TEX_IMAGE" and n.image)
        assert tuple(original_image.size) == (6622,3157)
    local = os.getenv("CF_TEST_LOCAL") == "1"
    item = st.items[st.index] if local else st
    ui.tab = "layers" if local else "picture"
    ui.folded = ui.no_active = False
    ui.open["gradients"] = True
    item.stack_mode = "PASS"
    if local:
        item.enabled = True
    item.layers.clear()
    base = ("mask", st.index) if local else ("picture",)
    slot = "layer" if local else "global_layer"
    results = []
    cases = ((4,"IMAGE"), (5,"IMAGE"), (10,"IMAGE"), (10,"GRADIENT"), (10,"SOLID"))
    if os.getenv("CF_TEST_PAINT_STACK") == "1":
        cases = ((5,"GRADIENT"), (10,"GRADIENT"), (5,"SOLID"), (10,"SOLID"))
    if large:
        cases = ((1,"IMAGE"), (10,"IMAGE"))
    for count, paint in cases:
        if count < len(item.layers):
            item.layers.clear()
        while len(item.layers) < count:
            layer = item.layers.add()
            layer.paint = paint
            if large:
                layer.image = original_image
                layer.image_x = len(item.layers)-1
            elif paint == "IMAGE":
                image = bpy.data.images.new("UV", width=256, height=256)
                image.pixels[:] = [.8, .15, .25, 1.] * 65536
                layer.image = image
            layer.opacity = 75
            layer.enabled = True
        item.layer_index = count-1
        layer = item.layers[count-1]
        layer.paint = paint
        layer.color_a = (.25,.9,.13)
        layer.color_b = (.82,.33,.2)
        layer.mode = "NORMAL"
        path = (*base, f"layer:{count-1}")
        p._inspect(st,path)
        started = time.monotonic()
        f.grade.request(scene)
        f.area.tag_redraw()
        yield .08
        while (f.grade.busy() or slot not in d._ready or d._ready[slot][0][0][2] != path
               or not d.mode_replay(scene,path,layer,"MULTIPLY")):
            assert time.monotonic()-started < 10, (count,paint,list(d._ready))
            yield .04
        atlas = d._ready["global"][1]["stationary_tex"]
        assert d._ready[slot][1]["stationary_tex"] is atlas
        if large:
            state = d._ready[slot][1]
            proxy = state["fill_image_tex"]
            assert tuple(state["fill_proxy"]) == (proxy.width,proxy.height)
            assert max(proxy.width,proxy.height)<=2048
            assert proxy.width == (768 if local else 2048), (state["box"],proxy.width)
            assert any(tex is proxy for tex,_ in d.uv_preview._sources.values())
            assert all(g.image == original_image for g in item.layers)
            f.result.update(source=list(original_image.size),proxy=[proxy.width,proxy.height],
                            box=list(state["box"]),frame=list(state["size"]))
            print("PROXY",f.result,flush=True)
            del state,proxy
        ready_ms = round(1000*(time.monotonic()-started))
        key = ("inspector_choice","mode",*path)
        ui.keep_hover = time.monotonic()+15
        f.g.test_select(None, f.ctx, f.hit(key))
        f.click(key)
        yield .35
        generation = f.grade._compositing["started"]
        images = []
        hover_ms = []
        for mode in ("MULTIPLY","SCREEN"):
            option = next(k for k,*_ in ui.hits if k[0]=="option" and ui.sheet[2][k[1]][0]==mode)
            begin = time.monotonic()
            ui.keep_hover = time.perf_counter()+2
            while not (ui.blend_shown and ui.blend_shown[:2]==(key,mode)):
                assert time.monotonic()-begin < 1, (count,paint,mode,ui.hover,
                    getattr(ui,"blend_failed",False),f.grade.busy(),list(d._ready))
                if ui.hover != option:
                    f.g.test_select(None,f.ctx,f.hit(option))
                f.area.tag_redraw()
                yield .01
            hover_ms.append(round(1000*(time.monotonic()-begin),2))
            replay = ui.blend_shown[2]
            assert replay["stationary_tex"] is atlas
            images.append(np.array(replay["output"].read(),dtype=np.float32,copy=True))
        assert np.isfinite(images).all() and not np.array_equal(*images), (count,paint)
        del images, replay
        assert bpy.ops.crypto_color.pick_cancel() == {"FINISHED"}
        assert layer.mode == "NORMAL" and generation == f.grade._compositing["started"]
        ui.press = ("amount",*path)
        start = time.perf_counter()
        p._begin_fill_control(f.ctx,st,ui.press)
        press_ms = round((time.perf_counter()-start)*1000,3)
        assert ui.drag_preview and ui.drag_preview["stationary_tex"] is atlas
        original = layer.opacity
        frames = []
        inputs = {}
        intervals = []
        requested = 0
        try:
            x0, y0 = layer.image_x, layer.image_y
            for index, opacity in enumerate((20,85,original)):
                begin = layer.opacity
                steps = (72, 84, 24)[index]
                requested += steps
                previous = time.perf_counter()
                for i in range(1,steps+1):
                    last = d.draws
                    t = f.ease(i/steps)
                    p._set_fill_value(st,path,layer,"opacity",begin+(opacity-begin)*t)
                    if paint=="IMAGE":
                        angle = np.pi*(index+t) if index<2 else 2*np.pi
                        p._set_fill_value(st,path,layer,"image_x",x0+14*np.sin(angle))
                        p._set_fill_value(st,path,layer,"image_y",y0+6*(1-np.cos(angle)))
                    f.area.tag_redraw()
                    yield 1/60
                    if d.draws != last:
                        now = time.perf_counter()
                        intervals.append(1000*(now-previous))
                        previous = now
                    assert ui.drag_preview and ui.drag_preview["stationary_tex"] is atlas
                if index == 2:
                    break
                assert len(intervals)>5, len(intervals)
                f.area.tag_redraw()
                yield .08
                assert ui.drag_preview and ui.drag_preview["stationary_tex"] is atlas
                frames.append(np.array(ui.drag_preview["output"].read(), dtype=np.float32, copy=True))
                if hasattr(f, "replay_layer"):
                    f.replay_layer(ui.drag_preview, paint, count, index, inputs)
            inputs.clear()
            assert not np.array_equal(*frames[:2]), (count,paint)
            assert all(np.isfinite(frame).all() for frame in frames)
            hashes = [hashlib.sha256(frame).hexdigest() for frame in frames]
            if os.getenv("CF_FRAMES"):
                for index,frame in enumerate(frames):
                    np.save(Path(os.environ["CF_FRAMES"])/f"stack-{paint}-{count}-{index}",frame)
            assert generation == f.grade._compositing["started"]
        finally:
            p._set_fill_value(st,path,layer,"opacity",original)
            ui.press = None
            d.finish(scene,ui)
        del frames
        results.append(dict(count=count,paint=paint,ready_ms=ready_ms,press_ms=press_ms,
                            pixels=hashes, hover_ms=hover_ms, intervals_ms=intervals, requested=requested,
                            draws=len(intervals),p95_ms=round(float(np.percentile(intervals,95)),2)))
        del atlas
        yield .15
        while f.grade.busy():
            assert time.monotonic()-started < 25
            yield .04
    if large:
        yield from check_outputs(scene,original_image,item)
    f.result.update(local=local, layers=results, ok=True)


f.steps = exercise()
