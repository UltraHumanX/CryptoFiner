"""Exercise the actual CryptoFiner window on the current private Cycles scene."""
import json
import os
import time

import bpy
import numpy as np
import blender_rapid_tabs as f


stress = os.environ.get("CF_TEST_LIGHT_STRESS") == "1"


def glass_accent(scene):
    """Instance the scene's existing sparkle and asset in the private copy only."""
    from mathutils import Matrix
    star = scene.objects.get("volume_mesher_remesh_005")
    material = bpy.data.materials.get("Glass Matt")
    if not star or not material:
        return None  # Other test scenes may already have transmissive objects.
    glass = star.copy()
    glass.name = "Glass Spark"
    scene.collection.objects.link(glass)
    glass.material_slots[0].link = 'OBJECT'
    glass.material_slots[0].material = material
    glass.matrix_world = (Matrix.Translation((.49,.82,2.15)) @ Matrix.Rotation(-.54,4,'X')
                          @ Matrix.Scale(.82,4) @ star.matrix_world.to_3x3().to_4x4())
    assert glass.data == star.data and star.material_slots[0].material != material
    return glass.name


def sweep(origin, dx, steps):
    """Travel through both ends of a light control before its final position."""
    if stress:
        for start, end in ((0, -49), (-49, 53), (53, -45), (-45, 50)):
            yield from f.glide((origin[0]+start,origin[1]), end-start, 0, 60)
        yield from f.glide((origin[0]+50,origin[1]), dx-50, 0, 60)
    else:
        yield from f.glide(origin, dx, 0, steps)


def viewer():
    image = f.ops.viewer_image()
    pixels = np.empty(len(image.pixels), np.float32)
    image.pixels.foreach_get(pixels)
    assert np.isfinite(pixels).all() and pixels.size
    return pixels.reshape(-1, 4)


def settle():
    end = time.monotonic() + 30
    yield .18
    while f.grade.busy() or bpy.app.is_job_running("COMPOSITE"):
        assert time.monotonic() < end, f.grade._compositing
        yield .03
    yield .15


def capture_preview(state, *textures, wait_for_settle=False):
    """Read GPU textures in the next draw, outside gesture timings."""
    captured = []
    def capture():
        if not captured:
            for name in textures:
                captured.append(np.array(state[name].read(), dtype=np.float32, copy=True))
    editor = bpy.types.SpaceImageEditor
    handle = editor.draw_handler_add(capture, (), "WINDOW", "POST_PIXEL")
    try:
        f.area.tag_redraw()
        if wait_for_settle:
            yield from settle()
        else:
            yield .2
    finally:
        editor.draw_handler_remove(handle, "WINDOW")
    assert len(captured)==len(textures)
    return captured


def trace_frames(steps):
    """Split slow input frames into work before yielding and Blender's event loop."""
    clock = time.perf_counter
    traces = f.result["frame_peaks"] = {}
    spans = {}

    def watch(module, name):
        original = getattr(module, name)
        def timed(*args, **kwargs):
            if name == "_curve_after_light":
                key = args[-1]
                f.result["curve_cache"] = dict(request=key, slots={
                    slot:dict(key=k, fixed=bool(s.get("fixed")), viewer=s.get("viewer_key"))
                    for slot,(k,s) in module._ready.items()})
            start = clock()
            try:
                return original(*args, **kwargs)
            finally:
                spans[name] = spans.get(name, 0.) + (clock()-start)*1000
        setattr(module, name, timed)

    for module, methods in (
        (f.p, ("_curve_tick", "_curve_retry_preview", "_draw_panel", "_warm_after_layout", "_undo_step", "_finish_curve")),
        (f.p.drag_preview, ("begin", "_render", "finish", "adjust", "_viewer_region", "_viewer_pixels",
                            "_rebase", "prime_curve_light", "_curve_after_light", "_light_input", "_upload")),
        (f.grade, ("_apply_edit", "_sync_lighting", "sync", "set_curve", "_sync_levels", "_sync_log")),
    ):
        for name in methods:
            watch(module, name)
    while True:
        spans.clear()
        prior = getattr(f.p.ui, "press", None)
        start = clock()
        try:
            wait = next(steps)
        except StopIteration:
            return
        sent = clock()
        key = f.p.ui.press
        if prior and prior[0] == "graph" and not key and "set_curve" in spans:
            traces["curve_release"] = dict(input_ms=round((sent-start)*1000, 2),
                                           spans={k:round(v, 2) for k,v in spans.items()})
        yield wait
        # A generator step that opens a control can also include a screenshot
        # or a reference readback. The press itself is measured separately.
        if not key or key[0] not in {"graph", "slider"} or wait > .02:
            continue
        label = "curve" if key[0] == "graph" else str(key[-1])
        if key!=prior:
            label+="_first_draw"
            start=sent
        elapsed = (clock()-start)*1000
        if elapsed > traces.get(label, {}).get("ms", 0):
            traces[label] = dict(ms=round(elapsed, 2), input_ms=round((sent-start)*1000, 2),
                                 wait_ms=round(wait*1000, 2), busy=f.grade.busy(),
                                 spans={k:round(v, 2) for k,v in spans.items()})


def observe_gestures(view, interactive):
    """Keep synchronous costs separate from test-only screenshots and readbacks."""
    clock = time.perf_counter
    log = f.output.with_suffix(".gestures.jsonl")
    preview = f.p.drag_preview
    active = None
    last = clock()
    last_source = None
    next_check = last
    costs = f.result["operation_ms"] = {}

    def measure(module, name):
        original = getattr(module, name)
        def timed(*args, **kwargs):
            nonlocal active
            if interactive and name == "begin" and view.press:
                if active and ("release" in active or active["control"] != str(view.press)):
                    finish(clock())
                if not active:
                    start(view.press)
            if interactive and not active:
                return original(*args, **kwargs)
            topology = args[0].get("cf_light_stack","") if name=="_sync_lighting" else None
            diagnostic = None
            if (topology is not None or name=="begin" and not kwargs.get("use_ready",True)) and os.getenv("CF_PROFILE_COLD"):
                import cProfile
                diagnostic = cProfile.Profile()
                diagnostic.enable()
            begin = clock()
            try:
                return original(*args, **kwargs)
            finally:
                elapsed = 1000*(clock()-begin)
                peaks = active["max_ms"] if interactive else costs
                label = name
                if topology is not None:
                    updated = args[0].get("cf_light_stack","")
                    label += "_changed" if updated!=topology else "_same"
                    if updated!=topology and not interactive:
                        f.result.setdefault("light_sync", []).append(dict(
                            before=topology, after=updated, ms=round(elapsed,2)))
                if diagnostic:
                    diagnostic.disable()
                    if elapsed>peaks.get(label,0.) and label!="_sync_lighting_same":
                        suffix = ".prepare.prof" if name=="begin" else ".lighting.prof"
                        diagnostic.dump_stats(str(f.output.with_suffix(suffix)))
                if name=="begin" and elapsed>peaks.get(label,0.) and not interactive:
                    f.result["slowest_begin"] = dict(path=str(args[3] if len(args)>3 else None),
                        warm=not kwargs.get("use_ready",True),bloom=f.settings.glare,
                        adjustment=kwargs.get("adjustment"))
                peaks[label] = max(peaks.get(label, 0), round(elapsed, 2))
        setattr(module, name, timed)

    def start(control):
        nonlocal active
        active = dict(control=str(control), start=clock(), initial=preview.draws,
                      max_ms={}, drag_ms=0., after_ms=0., over100=0)

    def finish(now):
        nonlocal active
        active["draws"] = preview.draws-active.pop("initial")
        active["duration_ms"] = round(1000*(active.pop("release", now)-active.pop("start")), 2)
        with log.open("a", encoding="utf8") as file:
            file.write(json.dumps(active)+"\n")
        active = None

    def tick():
        nonlocal last, last_source, next_check
        now = clock()
        if now >= next_check:
            next_check = now + .2
            scene = bpy.context.scene
            image = bpy.data.images.get("Render Result")
            source = (f.ops._pass_source(scene), bool(image and image.has_data),
                      None if f.ops.lighting_for(scene) else f.ops.lighting_unavailable(scene))
            if last_source != source:
                last_source = source
                with f.output.with_suffix(".source.jsonl").open("a", encoding="utf8") as file:
                    file.write(json.dumps(dict(time=now, source=source[0], buffer=source[1],
                                               issue=source[2], control=str(view.press)))+"\n")
        gap = round(1000*(now-last), 2)
        last = now
        if active and view.press and ("release" in active or active["control"] != str(view.press)):
            finish(now)
        if view.press and not active:
            start(view.press)
        if active:
            phase = "drag_ms" if view.press else "after_ms"
            active[phase] = max(active[phase], gap)
            active["over100"] += int(gap > 100)
            if not view.press and now-active.setdefault("release", now) > .75:
                finish(now)
        return .008

    for name in ("begin", "_render", "finish", "warmup", "_viewer_pixels", "_viewer_region", "_rebase"):
        measure(preview, name)
    for name in ("_sync_lighting", "_append_fill", "rebuild", "_apply_edit", "sync"):
        measure(f.grade, name)
    if interactive:bpy.app.timers.register(tick, first_interval=.008)


def window_drift(home, samples):
    distance = np.linalg.norm(np.asarray(samples)-home,axis=1)
    report = dict(frames=len(samples), drift_px=float(distance.max()))
    assert len(samples)>10 and report["drift_px"]<.5, report
    return report


def header_point(key):
    # Tabs can cover the middle of the main window's drag surface.
    for k,x,y,w,h,_ in reversed(f.p.ui.hits):
        if k != key:
            continue
        for fx,fy in ((.15,.5),(.05,.87),(.35,.94),(.5,.96),(.02,.5)):
            q = (round(x+w*fx), round(y+h*fy))
            if f.p._find(*q)[0] == key:
                return q
    raise AssertionError(("No exposed header",key))


def drag_windows():
    """Track all four live headers during overlap, escape and a manual drop."""
    p, ui = f.p, f.p.ui
    def origins():
        return np.array([b[:2] for b in (ui.box, ui.side_box, ui.advanced_box, ui.sheet_box)])

    result = f.result["window_drag"] = {}
    for i, name in enumerate(("main_drag", "side_drag", "advanced_drag", "wheel_drag")):
        key = (name,)
        grip = header_point(key)
        start = origins()
        dx = 160 if start[i,0] < np.median(start[:,0]) else -160
        f.g.invoke(None, f.ctx, f.event(*grip))
        assert ui.press == key and p._wheel_active(ui), (key,ui.press)
        samples = [start]
        for delay in f.glide(grip, dx, -18, 16):
            yield delay
            samples.append(origins())
        yield .12
        samples.append(origins())
        held = np.array(samples)[:,i]
        # Escape restores the first three tools. Drop the picker across its
        # neighbour and keep the custom position until explicitly dismissed.
        cancel = name != "wheel_drag"
        f.g.exit(None, f.ctx, cancel)
        for _ in range(12):
            yield .045
            samples.append(origins())
        trace = np.array(samples)
        others = np.arange(4) != i
        drift = float(np.max(np.linalg.norm(trace[:,others]-start[others],axis=2)))
        step = float(np.max(np.linalg.norm(np.diff(held,axis=0),axis=1)))
        distance = float(np.linalg.norm(held[-1]-start[i]))
        result[name] = dict(neighbor_px=drift, max_step_px=step, travel_px=distance)
        assert drift < 1 and step < 60 and distance > 100, (name,result[name],trace[:,i])
        np.testing.assert_allclose(trace[-1,i],start[i] if cancel else held[-1],atol=1.)


def pinned_windows(path, target):
    """Track already placed windows through every redraw of another tool."""
    p, ui, st = f.p, f.p.ui, f.settings
    fields = ("main_position", "side_position", "advanced_position", "color_position")
    saved = {k:getattr(ui,k,None) for k in fields}
    original = p._window_pose
    fixed, samples = {}, {}

    def anchor(box):
        return np.array((box[0],box[1]+box[3]))

    def record(c,key,*args,**kw):
        result = original(c,key,*args,**kw)
        if key in fixed:
            samples[key].append(float(np.linalg.norm(anchor(result[0])-fixed[key])))
        return result

    def place(name, field, dx):
        key = (name,)
        start = anchor(getattr(ui,field))
        grip = header_point(key)
        f.g.invoke(None,f.ctx,f.event(*grip))
        assert ui.press == key
        yield from f.glide(grip,dx,-16,16)
        yield .12
        f.g.exit(None,f.ctx,False)
        yield .45
        end = anchor(getattr(ui,field))
        assert np.linalg.norm(end-start)>20 and p._window_position(key) is not None, (key,start,end)
        return end

    p._window_pose = record
    try:
        p._inspect(st,path)
        f.area.tag_redraw()
        yield .6
        for name,field,dx in (("main_drag","box",-40),("side_drag","side_box",-72),
                              ("advanced_drag","advanced_box",-148)):
            fixed[(name,)] = yield from place(name,field,dx)
            samples[(name,)] = []
        f.click(("gpick",*path))
        yield .6
        assert ui.sheet[1]=="Add Color"
        keys = ("wheel_add","wheel_pick","wheel_fold","dismiss")
        row = [next(hit[1:5] for hit in ui.hits if hit[0]==(name,)) for name in keys]
        for (x,y,w,h), other in zip(row,row[1:]):
            assert abs(other[0]-x-w-(p.design.TOOL_ACTION_STEP-p.design.ACTION_HEIGHT)*ui.overlay_scale)<.1
            assert abs(y-other[1])<.1 and abs(h-other[3])<.1
        bpy.ops.screen.screenshot(filepath=str(f.output.with_suffix(".add-color.png")))
        original_colors = p._colors(st)
        custom = st.id_data.ccb_palette.custom
        rgb = (.21,.51,.93)
        p._wheel_write(st,ui.sheet[3],rgb)
        f.click(("wheel_add",))
        yield .3
        assert p._wheel_active(ui) and len(p._colors(st))==len(original_colors)+1
        assert p._hex(p._colors(st)[-1])==p._hex(rgb)
        if custom:p._edit_palette(st,"remove",len(original_colors))
        else:p._edit_palette(st,"restore")
        assert p._colors(st)==original_colors
        # Deliberately drop the picker over another window, then reopen it.
        dx = round(ui.advanced_box[0]+54-ui.sheet_box[0])
        picker = yield from place("wheel_drag","sheet_box",dx)
        f.click(("dismiss",))
        yield .6
        for control in (("stopcolor",*path,"color_a"), ("gpick",*path)):
            f.click(control)
            yield .6
            np.testing.assert_allclose(anchor(ui.sheet_box),picker,atol=.5)
            f.click(("dismiss",))
            yield .6
        for name,close,field in (("side_drag","close_inspector","side_box"),
                                 ("advanced_drag","close_advanced","advanced_box")):
            # Only neighbours must stay still during a tool's own animation.
            point = fixed.pop((name,))
            f.click((close,))
            yield .55
            if name=="side_drag":p._inspect(st,path)
            else:f.click(("advanced",*target))
            f.area.tag_redraw()
            yield .6
            np.testing.assert_allclose(anchor(getattr(ui,field)),point,atol=.5)
            fixed[(name,)] = point
        report = f.result["pinned_windows"] = {
            key[0]:dict(frames=len(trace), drift_px=max(trace)) for key,trace in samples.items()}
        assert all(m["frames"]>10 and m["drift_px"]<.5 for m in report.values()),report
        f.click(("close_inspector",))
        yield .55
    finally:
        p._window_pose = original
        for k,v in saved.items():setattr(ui,k,v)
        f.area.tag_redraw()


def resize_check(channel, label, change):
    """Measure live inspector geometry and clipped targets during a content change."""
    p, ui = f.p, f.p.ui
    prefix = "advanced" if channel=="advanced" else "side"
    box = getattr(ui, prefix+"_box")
    heights = [box[3]]
    original = p._tool_window
    def trace(c, rect, x, rest, title, drag, *args):
        if drag==(prefix+"_drag",):
            heights.append(rect[3])
        return original(c, rect, x, rest, title, drag, *args)
    p._tool_window = trace
    try:
        change()
        f.area.tag_redraw()
        end = time.monotonic()+.55
        while time.monotonic()<end:
            yield .015
            left,bottom,w,h = getattr(ui, prefix+"_box")
            first,last = getattr(ui, prefix+"_hits")
            for key,x,y,width,height,_ in ui.hits[first:last]:
                assert y>=bottom-.5 and y+height<=bottom+h+.5,(label,key,y,height,bottom,h)
    finally:
        p._tool_window = original
    delta = heights[-1]-heights[0]
    if abs(delta)<.5:return  # Identical visible counts or both capped by the viewport.
    fractions = (np.array(heights)-heights[0])/delta
    middle = int(np.count_nonzero((fractions>.01)&(fractions<.99)))
    assert middle, (label,heights)
    f.result.setdefault("inspector_resize",[]).append(dict(
        name=label, delta_px=round(delta,2), moving_frames=middle,
        rebound_px=round(float(max(fractions)-1)*abs(delta),2)))


def inspector_motion(index):
    """Observe the actual header geometry on the private render, including a reversal."""
    p, ui, settings = f.p, f.p.ui, f.settings
    item = settings.items[index]
    target = settings.layer, item.name
    f.click(("tab", 1))
    ui.scroll = 0.
    yield .55
    original = p._tool_window
    frames = {}
    positions = []
    dragging_headers = False
    travel = f.result["inspector_travel"] = {}
    def observe(c, box, x, rest, title, drag, close, fold=0., opening=1.):
        if drag[0] in ("side_drag","advanced_drag"):
            frames.setdefault(title, []).append((opening, fold, box[3]))
        if drag==("advanced_drag",) and not dragging_headers:
            positions.append((box[0],box[1]+box[3]))
        return original(c, box, x, rest, title, drag, close, fold, opening)
    p._tool_window = observe
    muted = p.props.muted
    old_index, added = item.layer_index, len(item.layers)
    pos = ui.advanced_position
    color_pos = getattr(ui,"color_position",None)
    ui.advanced_position = None
    ui.color_position = None
    try:
        p.props.muted = True
        layer = item.layers.add()
        layer.enabled = True
        path = ("mask",index,"layer:%d"%(len(item.layers)-1))
        f.click(("advanced", *target))
        yield .6
        f.hit(("close_advanced",))
        home = np.array(positions[-1])
        for kind in ("SOLID", "IMAGE", "GRADIENT"):
            layer.paint = kind
            start = len(positions)-1
            p._inspect(settings, path)
            f.area.tag_redraw()
            yield .55
            assert ui.side_box and ui.advanced_box
            f.hit(("close_advanced",))
            if kind=="SOLID":
                for paint in ("IMAGE","GRADIENT","SOLID"):
                    yield from resize_check("inspector",paint,lambda: setattr(layer,"paint",paint))
            if kind=="GRADIENT":
                before = np.array(positions[-1])
                wheel_start = len(positions)-1
                f.click(("stopcolor", *path, "color_a"))
                yield .6
                assert p._wheel_active(ui) and ui.sheet_box
                f.hit(("wheel_channel",1))
                f.hit(("close_advanced",))
                boxes = (ui.box,ui.side_box,ui.advanced_box,ui.sheet_box)
                bpy.ops.screen.screenshot(filepath=str(f.output.with_suffix(".picker.png")))
                for i,(x,y,w,h) in enumerate(boxes):
                    for l,b,width,height in boxes[:i]:
                        assert (x+w<=l or l+width<=x or y+h<=b or b+height<=y), boxes
                f.click(("dismiss",))
                yield .6
                assert not ui.sheet and not ui.sheet_hits and ui.advanced_position is None
                report = window_drift(before,positions[wheel_start:])
                f.result["picker_travel"] = dict(report, boxes=boxes)
                # Re-grabbing another header must not move any neighbour.
                f.click(("stopcolor", *path, "color_a"))
                yield .065
                # drag_windows checks each moving header and every stationary
                # neighbour separately. Exclude intentional travel from drift.
                dragging_headers = True
                grip = f.hit(("advanced_drag",), .2)
                grabbed = ui.advanced_box
                f.g.invoke(None, f.ctx, f.event(*grip))
                yield .12
                assert p._wheel_active(ui) and np.allclose(grabbed,ui.advanced_box,atol=.5)
                yield from f.glide(grip,-25,-18,8)
                f.g.exit(None,f.ctx,True)
                yield .55
                assert ui.advanced_position is None and np.allclose(boxes[2],ui.advanced_box,atol=.5)
                yield from drag_windows()
                dragging_headers = False
                f.click(("dismiss",))
                yield .55
                assert np.linalg.norm(positions[-1]-before)<.5
                f.result["picker_travel"]["regrab"] = True
                # Reopen over the main panel, drag again and release. A saved
                # picker has priority at every point of the overlap.
                row = np.array((ui.box,ui.side_box,ui.advanced_box))
                manual = ui.color_position = (ui.box[0],ui.box[1]+ui.box[3]-boxes[3][3])
                f.click(("stopcolor", *path, "color_a"))
                yield .6
                initial = np.asarray((ui.box,ui.side_box,ui.advanced_box))
                np.testing.assert_allclose(initial,row,atol=.5)
                np.testing.assert_allclose(ui.sheet_box[:2],manual,atol=.5)
                bpy.ops.screen.screenshot(filepath=str(f.output.with_suffix(".overlay.png")))
                grip = header_point(("wheel_drag",))
                assert p._inside(ui.box,*grip)
                assert p._find(*grip)[0] == ("wheel_drag",)
                f.g.invoke(None,f.ctx,f.event(*grip))
                deltas = []
                for delay in f.glide(grip,-130,-48,24):
                    yield delay
                    deltas.append(np.asarray((ui.box,ui.side_box,ui.advanced_box))-row)
                yield .12
                f.g.exit(None,f.ctx,False)
                yield .6
                assert ui.color_position != manual
                deltas.append(np.asarray((ui.box,ui.side_box,ui.advanced_box))-row)
                moves = np.max(np.linalg.norm(np.asarray(deltas)[:,:,:2],axis=2),axis=0)
                assert np.all(moves<.5),moves
                f.click(("dismiss",))
                yield .6
                np.testing.assert_allclose((ui.box,ui.side_box,ui.advanced_box),row,atol=.5)
                f.result["picker_travel"]["row_distance"] = moves.round(2).tolist()
                ui.color_position = None
            f.click(("close_inspector",))
            yield .5
            assert ui.closing_side is None and ui.advanced == target
            assert not ui.side_hits
            travel[kind] = window_drift(home, positions[start:])
        yield from pinned_windows(path, target)
        yield .55
        f.click(("close_advanced",))
        assert ui.advanced is None and ui.closing_advanced == target
        assert ui.advanced_box is None and not any(hit[0]==("close_advanced",) for hit in ui.hits)
        spring = ui.anim.channels["advanced"]
        yield .06
        assert ui.closing_advanced == target and not ui.advanced_hits
        f.click(("advanced", *target))
        assert ui.anim.channels["advanced"] is spring and not ui.closing_advanced
        yield .55
        f.click(("close_advanced",))
        yield .55
        assert not ui.advanced_box and not ui.closing_advanced and not ui.advanced_hits
        assert len(frames) == 4, list(frames)
        for title, samples in frames.items():
            height = max(h for _,_,h in samples)
            assert any(.08 < fold < .95 and h < height for _,fold,h in samples), title
            settled = next(i for i, (phase,_,_) in enumerate(samples) if phase >= .99)
            assert any(.05 < phase < .95 and fold > 0. for phase,fold,_ in samples[settled:]), title
        f.result["inspector_frames"] = {key: len(rows) for key,rows in frames.items()}
    finally:
        p._tool_window = original
        ui.advanced_position = pos
        ui.color_position = color_pos
        p.props.muted = muted
        if len(item.layers)>added:item.layers.remove(added)
        item.layer_index = old_index


def selection_edge_probe(mixer, region, tolerance, feather):
    """Compare partial film pixels to nearby opaque samples of the same object.

    Diagnostic only. Neighbours can also straddle a texture or material seam.
    """
    mask,(ys,xs) = region
    alpha = mixer.base[::-1][ys,xs,3]
    rows,cols = np.nonzero((mask>=.5) & (alpha>=.2) & (alpha<=.8))
    result = dict(candidates=len(rows), paired=0, raw_misses=0, normalized_misses=0,
                  sampled=0, sample_max_error=0.)
    if not len(rows):return result
    # Read a sparse set of original texels, without allocating full-frame passes.
    height = len(mixer.base)
    def samples(r,c):
        coords = (height-1-ys.start-r, xs.start+c)
        return np.maximum(mixer.diffuse("Diffuse Color",coords)[...,:3],0.)
    # Neighbour differences are not a correctness oracle. Verify the actual
    # eyedropper against the same EXR texel, including bottom-up addressing.
    stride = max(1, (len(rows)+4095)//4096)
    rr,cc = rows[::stride],cols[::stride]
    reference = samples(rr,cc)/alpha[rr,cc,None]
    for r,c,rgb in zip(rr,cc,reference):
        picked = mixer.sample(region, int(xs.start+c), int(height-1-ys.start-r))
        if max(rgb)<=.001:
            assert picked is None, (picked, rgb)
        else:
            assert picked is not None, (r, c, rgb)
            error = float(np.max(np.abs(rgb-picked)))
            result["sample_max_error"] = max(result["sample_max_error"], error)
            assert error==0., (r, c, picked, rgb)
        result["sampled"] += 1
    for radius in (1,2,3):
        for dy,dx in ((-radius,0),(radius,0),(0,-radius),(0,radius)):
            r = np.clip(rows+dy,0,mask.shape[0]-1)
            c = np.clip(cols+dx,0,mask.shape[1]-1)
            valid = (mask[r,c]>.8) & (alpha[r,c]>.999)
            if not valid.any():continue
            ref = np.sqrt(samples(r[valid],c[valid])/alpha[r[valid],c[valid],None])
            raw = samples(rows[valid],cols[valid])
            straight = raw/alpha[rows[valid],cols[valid],None]
            coords = (height-1-ys.start-rows[valid], xs.start+cols[valid])
            np.testing.assert_array_equal(mixer.diffuse("Diffuse Color",coords)[...,3],
                                          alpha[rows[valid],cols[valid]])
            result["paired"] += len(ref)
            for name,rgb in (("raw",raw),("normalized",straight)):
                distance = np.linalg.norm(np.sqrt(rgb)-ref,axis=-1)
                result[name+"_misses"] += int(np.count_nonzero(distance>=tolerance+feather))
            rows,cols = rows[~valid],cols[~valid]
            if not len(rows):return result
    return result


def check_pass_rows(target, expected):
    p, ui = f.p, f.p.ui
    labels = [k for k, _ in p._LIGHT_LABELS if k in expected]
    for kind in ("light_solo", "light_color"):
        actual = [key[-1] for key,*_ in ui.hits if key[:-1] == (kind, *target)]
        assert actual == labels, (target, kind, actual, labels)
    for k in labels:
        f.hit(("slider", "light", *target, "light_" + k))
    return labels


def pass_list_check(session, index):
    """Compare every object with the unmodified read, including mixed edges."""
    p, ui, settings = f.p, f.p.ui, f.settings
    baseline = f.grade.light_edits(settings)
    image = viewer()
    checked = {}
    for name, profile in zip(session.names, session.profiles):
        i = settings.items.find(name)
        if i < 0 or not settings.items[i].enabled:
            continue
        target = settings.layer, name
        p._select_mask(settings, i)
        f.area.tag_redraw()
        yield .45
        assert ui.advanced == target
        main = check_pass_rows(target, profile.visible(settings.items[i], False))
        diffuse = not profile.main.isdisjoint(("diffuse_direct","diffuse_indirect"))
        f.hit(("section","mask_selection" if diffuse else "mask_tune"))
        if not diffuse:
            assert not any(key==("section","mask_selection") for key,*_ in ui.hits),target
        checked[name] = dict(main=main, additional=sorted(profile.available-set(main)),
                             selection_colors=diffuse)
        if profile.main != profile.available:
            def toggle():
                f.click(("light_list", *target))
            yield from resize_check("advanced","Show all",toggle)
            check_pass_rows(target, profile.available)
            yield from resize_check("advanced","Show main",toggle)
            check_pass_rows(target, main)
    p._select_mask(settings, index)
    f.area.tag_redraw()
    yield .45
    assert baseline == f.grade.light_edits(settings) and np.array_equal(image, viewer())
    f.result["pass_rows"] = checked


def neutral_crossing(item, key):
    ui=f.p.ui
    prop="light_"+key
    slider=("slider","light",*ui.advanced,prop)
    reset=("light_reset",*ui.advanced)
    x,y=f.hit(slider)
    assert getattr(item,prop)==100. and all(k!=reset for k,*_ in ui.hits)
    f.g.invoke(None,f.ctx,f.event(x,y))
    values=[]
    try:
        for offset in (-22,0,22,0):
            f.g.modal(None,f.ctx,f.event(x+offset,y),set())
            yield .12
            values.append(getattr(item,prop))
            f.hit(reset)
    finally:
        f.g.exit(None,f.ctx,False)
    yield from settle()
    assert values[0]<100.<values[2] and values[1]==values[3]==100.,values
    assert all(k!=reset for k,*_ in ui.hits)
    f.result["reset_while_dragging"]=values


def solo_check(item, keys):
    """Click, hold and scrub real pass buttons before installing timing probes."""
    ui, settings = f.p.ui, f.settings
    key=keys[0]
    button = ("light_solo", *ui.advanced, key)
    tint = f.hit(("light_color", *ui.advanced, key))
    number = f.hit(("slider_number", "light", *ui.advanced, "light_"+key))
    solo = f.hit(button)
    assert tint[0]<number[0]<solo[0] and abs(solo[1]-tint[1])<=1
    def snapshot():
        return (settings.index, ui.wipe, settings.light_pass, item.enabled,
                tuple(tuple(getattr(item, name)) if name.startswith("light_color_")
                      else getattr(item, name) for name in f.grade.LIGHT_FIELDS),
                f.grade.light_edits(settings))

    before, base = snapshot(), viewer()
    q=f.hit(button)
    f.g.test_select(None,f.ctx,q)
    ui.keep_hover=time.perf_counter()+1.5
    yield .85
    assert ui.last_tip and "Click to mute" in ui.last_tip[1] and "Hold to solo" in ui.last_tip[1],getattr(ui,"last_tip",None)
    bpy.ops.screen.screenshot(filepath=str(f.output.with_suffix(".hint.png")))
    f.g.invoke(None, f.ctx, f.event(*f.hit(button)))
    try:
        yield f.p.motion.HOLD_DELAY+.2
        assert ui.press == button
        assert ui.solo_status == dict(f.p._LIGHT_LABELS)[key] + "  ·  Solo", ui.solo_status
        assert snapshot() == before and np.array_equal(base, viewer()), "Solo changed the grade"
        bpy.ops.screen.screenshot(filepath=str(f.output.with_suffix(".solo.png")))
        steps=[]
        for k in (*keys[1:],*reversed(keys[:-1])):
            pos=f.hit(("light_solo",*ui.advanced,k))
            yield from f.glide(q,pos[0]-q[0],pos[1]-q[1],4)
            yield .06
            assert ui.solo_status==dict(f.p._LIGHT_LABELS)[k]+"  ·  Solo", (k,ui.solo_status)
            assert snapshot()==before
            steps.append(k)
            q=pos
    finally:
        f.g.exit(None, f.ctx, False)
    yield .25
    assert ui.press is None and not ui.solo_status
    assert snapshot() == before and np.array_equal(base, viewer()), "Solo release changed the grade"
    f.result["solo"] = dict(key=key, viewer_exact=True, settings_exact=True, scrub=steps)
    # Crossing a row is Solo even before the long-press timer. Returning
    # to the start, cancelling or releasing must never cause a stray Mute.
    assert len(keys)>1
    f.g.invoke(None,f.ctx,f.event(*f.hit(button)))
    for k in (keys[-1],key):
        f.g.modal(None,f.ctx,f.event(*f.hit(("light_solo",*ui.advanced,k))),set())
        assert ui.pass_gesture.solo and ui.press[-1]==k
    f.g.exit(None,f.ctx,False)
    assert snapshot()==before
    f.g.invoke(None,f.ctx,f.event(*f.hit(button)))
    cancel=f.event(*f.hit(button))
    cancel.type="ESC"
    assert f.g.modal(None,f.ctx,cancel,set())=={"CANCELLED"}
    f.g.exit(None,f.ctx,True)
    assert not ui.pass_gesture and snapshot()==before

    field="light_muted_"+key
    gain,tint=getattr(item,"light_"+key),tuple(getattr(item,"light_color_"+key))
    assert not getattr(item,field)
    f.click(button)
    yield from settle()
    assert getattr(item,field) and getattr(item,"light_"+key)==gain
    assert tuple(getattr(item,"light_color_"+key))==tint
    assert not any(getattr(it,"light_muted_"+k) for it in settings.items for k in f.grade.LIGHT_PASSES
                   if it.name!=item.name or k!=key)
    assert (settings.index,key,(-1.,-1.,-1.)) in f.grade.light_edits(settings)
    muted=viewer()
    assert np.array_equal(muted[:,3],base[:,3]) and np.any(muted!=base)
    bpy.ops.screen.screenshot(filepath=str(f.output.with_suffix(".mute.png")))
    f.g.invoke(None,f.ctx,f.event(*f.hit(button)))
    yield f.p.motion.HOLD_DELAY+.18
    assert ui.solo_status and getattr(item,field)
    f.g.exit(None,f.ctx,False)
    yield .18
    assert getattr(item,field) and np.array_equal(muted,viewer())
    f.click(button)
    yield from settle()
    assert snapshot()==before and np.array_equal(base,viewer()),"Mute did not restore the original grade"
    f.result["mute"]=dict(key=key,changed=int(np.any(muted!=base,axis=1).sum()),
                          alpha_exact=True,restored=True,solo_preserves_mute=True)


def selection_hold(path, latched):
    button = ("selection_show", *path)
    mask = ("selection", *path)
    before = mask if latched else None
    assert getattr(f.p.ui, "selection_mask", None) == f.p._selection_mask_path() == before
    f.g.invoke(None, f.ctx, f.event(*f.hit(button)))
    try:
        yield .45
        assert f.p.ui.press == button
        assert f.p._selection_mask_path() == (None if latched else mask)
        assert getattr(f.p.ui, "selection_mask", None) == before
        if not latched and os.environ.get("CF_TEST_INTERACTIVE")!="1":
            bpy.ops.screen.screenshot(filepath=str(f.output.with_suffix(".mask.png")))
    finally:
        f.g.exit(None, f.ctx, False)
    yield .2
    assert getattr(f.p.ui, "selection_mask", None) == f.p._selection_mask_path() == before


def selection_check(session, index):
    p, ui, scene, settings = f.p, f.p.ui, f.scene, f.settings
    available = [i for i, palette in enumerate(session.mixer.palettes) if palette
                 and settings.items[i].enabled and not session.profiles[i].main.isdisjoint(
                     ("diffuse_direct", "diffuse_indirect"))]
    assert available, "No diffuse swatches"
    chosen = max(available, key=lambda i: settings.items[i].pixels*len(session.mixer.palettes[i]))
    item = settings.items[chosen]
    target = settings.layer, item.name
    report = f.result["selection"] = dict(target=item.name, colors=len(session.mixer.palettes[chosen]))
    p._select_mask(settings, chosen)
    ui.open.update(mask_tune=False,mask_selection=False,mask_levels=False)
    ui.scroll = 0.
    f.area.tag_redraw()
    yield .45
    bpy.ops.screen.screenshot(filepath=str(f.output.with_suffix(".sections.png")))
    f.click(("section", "mask_selection"))
    yield .55
    bpy.ops.screen.screenshot(filepath=str(f.output.with_suffix(".palette.png")))
    base = viewer()
    source = session.mixer.palettes[chosen][0]
    f.click(("selection_pick", *target))
    yield .15
    assert ui.pick and "sample" in ui.pick
    mask, (ys, xs) = session.masks[chosen]
    x0,y0,x1,y1=p._frame_on_screen(f.ctx)
    h,w=session.mixer.base.shape[:2]
    sample = None
    for row,col in np.argwhere(mask[::15,::15]>.99):
        x=round(x0+(xs.start+col*15+.5)*(x1-x0)/w)
        y=round(y1-(ys.start+row*15+.5)*(y1-y0)/h)
        if p._in_panel(x,y) or not (0<x<f.region.width and 0<y<f.region.height):continue
        point=p._pick_pixel(f.ctx,x,y)
        if point is None:continue
        sample=session.mixer.sample(session.masks[chosen],*point)
        if sample:break
    assert sample
    ui.pick["at"]=(x,y)
    f.area.tag_redraw()
    yield .2
    f.g.invoke(None,f.ctx,f.event(x,y))
    f.g.exit(None,f.ctx,False)
    yield .55
    assert tuple(item.selections[0].source_color)==sample and not f.grade.light_edits(settings)
    f.click(("selection_remove", *target, 0, sample))
    yield from settle()
    report["pick_exact"] = True
    swatch = ("selection_swatch", *target, source)
    grip = p._grip_box
    diameters = []
    def trace(c,key,*args,**kwargs):
        box = grip(c,key,*args,**kwargs)
        if key==swatch and not c.dry:
            diameters.append(sum(box[2:])/(2*c.u))
        return box
    p._grip_box = trace
    try:
        for action in ("tap","retap"):
            diameters.clear()
            f.click(swatch)
            yield .75
            assert diameters and max(diameters)-diameters[-1]>1.,(action,diameters)
            report[action+"_expansion"] = round(max(diameters)-diameters[-1],2)
    finally:
        p._grip_box = grip
    assert len(item.selections) == 1 and not f.grade.light_edits(settings)
    assert np.array_equal(base, viewer())
    path = (*target, 0, source)
    yield from selection_hold(path, False)
    f.click(("selection_show", *path))
    yield .25
    assert "selection_mask_shader" in p._gpu
    assert np.array_equal(base, viewer()), "Mask leaked into the Viewer"
    yield from selection_hold(path, True)
    ui.inspecting=True
    try:
        f.area.tag_redraw()
        yield .5
        assert not ui.hits and p._selection_mask_path()==("selection", *path)
        assert session.names[settings.index]==item.name
        assert p._gpu["selection_coverage"][0][1:3]==(settings.index,item.name)
        bpy.ops.screen.screenshot(filepath=str(f.output.with_suffix(".mask-only.png")))
    finally:
        ui.inspecting=False
        f.area.tag_redraw()
    yield .5
    f.click(("selection_show", *path))
    yield .2
    assert ui.selection_mask is None and p._selection_mask_path() is None
    assert np.array_equal(base, viewer()), "Mask hold leaked into the Viewer"
    report["hold_restored"] = report["click_latched"] = True
    f.click(("selection_color", *path))
    yield .45
    assert p._wheel_active(ui)
    p._wheel_write(settings, ui.sheet[3], (.08, .9, .53))
    yield from settle()
    f.click(("dismiss",))
    yield .5
    assert f.grade.light_edits(settings)[-1][1] == "selection"
    recolored = viewer()
    mask, (ys, xs) = session.masks[chosen]
    outside = np.ones(session.mixer.base.shape[:2], dtype=bool)
    outside[ys, xs] = mask == 0
    outside = outside[::-1].reshape(-1)
    assert np.array_equal(base[:,3], recolored[:,3])
    assert np.array_equal(base[outside], recolored[outside])
    report["changed"] = int(np.count_nonzero(np.any(recolored!=base, axis=1)))
    assert report["changed"] > 0
    bpy.ops.screen.screenshot(filepath=str(f.output.with_suffix(".selection.png")))
    if ui.scroll_max:
        revealed = ui.scroll
        ui.scroll = ui.scroll_max
        f.area.tag_redraw()
        yield .45
        for section in ("mask_tune","mask_levels"):
            assert f.hit(("section",section))[1]>f.hit(("copy_adj",))[1]
        for action in ("selection_show","selection_remove"):
            f.check_divider_gap((action,*path),"mask_tune")
        bpy.ops.screen.screenshot(filepath=str(f.output.with_suffix(".selection-actions.png")))
        ui.scroll = revealed
        f.area.tag_redraw()
        yield .45
    preview = p.drag_preview
    q = f.hit(("slider", "selection", *path, "hue_shift"))
    generation = f.grade._compositing["started"]
    before = preview.draws
    f.g.invoke(None, f.ctx, f.event(*q))
    state = ui.drag_preview
    assert state and state.get("adjustment") == "light"
    yield from f.glide(q, 45, 0, 60)
    report["draws"] = preview.draws-before
    assert report["draws"] >= 20
    assert f.grade._compositing["started"] == generation
    assert state["light_uploaded"] == f.grade.light_edits(settings)
    # Fetch the last preview only outside the timed interval in a draw context.
    captured, raw = yield from capture_preview(state, "output", "under_tex")
    captured = captured.reshape(-1,4)
    last = time.perf_counter()
    f.g.exit(None, f.ctx, False)
    release = [1000*(time.perf_counter()-last)]
    deadline = last+.65
    while time.perf_counter()<deadline:
        yield .008
        now = time.perf_counter()
        release.append(1000*(now-last))
        last = now
    report["release_ms"] = round(release[0],2)
    report["after_max_ms"] = round(max(release),2)
    yield from settle()
    shifted = viewer()
    difference = np.abs(shifted-captured)
    report["preview"] = dict(max_abs=float(difference.max()), mean=float(difference.mean()),
                             over_8bit=int(np.count_nonzero(difference.max(axis=1)>1/255)))
    assert np.isfinite(difference).all() and np.any(captured != base)
    report["precision"] = scene.render.compositor_precision
    report["device"] = scene.render.compositor_device
    # Compare against a separate float64 calculation before display conversion.
    # Avoid loading full-frame copies of every radiance pass at once.
    direct, indirect, (rule,) = state["light_uploaded"][-1][2]
    source_rgb, dest, tol, feather, strength = rule
    original = session.mixer.base
    live = raw.reshape(original.shape)
    np.testing.assert_array_equal(live[..., 3], original[..., 3])
    np.testing.assert_array_equal(live.reshape(-1,4)[outside], original.reshape(-1,4)[outside])
    report["raw_max"] = 0.
    for row in range(0,len(mask),64):
        end = min(row+64,len(mask))
        window = slice(h-ys.start-end,h-ys.start-row),xs
        a = session.mixer.diffuse("Diffuse Color",window)[...,:3].astype(np.float64)
        alpha = original[window][...,3,None]
        valid = alpha > np.float32(1.e-6)
        straight = np.divide(np.maximum(a,0.),alpha,out=np.zeros_like(a),where=valid)
        distance = np.linalg.norm(np.sqrt(straight)-np.sqrt(source_rgb),axis=-1)
        weight = np.clip((tol+feather-distance)/feather,0.,1.)*strength*mask[row:end][::-1]
        weight *= valid[...,0]
        peak = np.maximum(0.,a.max(axis=-1,keepdims=True))/max(.001,*source_rgb)
        shift = np.maximum(-a,(np.array(dest)-source_rgb)*peak)
        light = (session.mixer.diffuse("Diffuse Direct",window)[...,:3]*direct+
                 session.mixer.diffuse("Diffuse Indirect",window)[...,:3]*indirect)
        expected = original[window][...,:3]+weight[...,None]*shift*light
        measured = live[window][...,:3]
        report["raw_max"] = max(report["raw_max"],float(np.max(np.abs(expected-measured))))
        np.testing.assert_allclose(measured,expected,rtol=3e-6,atol=2e-6)
    del raw, live, captured, difference
    report["edge_probe"] = selection_edge_probe(session.mixer,session.masks[chosen],tol,feather)
    assert np.any(shifted != recolored) and np.array_equal(base[outside], shifted[outside])
    assert np.array_equal(base[:,3], shifted[:,3])
    assert not any(it.selections for it in settings.items if it.name!=item.name)
    # Exercise Blender's Render Result cache loss on the private scene only.
    image=bpy.data.images["Render Result"]
    image.buffers_free()
    f.area.tag_redraw()
    yield .4
    report["buffer_resident"] = image.has_data
    assert f.ops.lighting_for(scene) is session
    f.hit(("slider", "light", *target, "light_diffuse_direct"))
    f.hit(("slider", "selection", *path, "hue_shift"))
    f.click(("selection_remove", *path))
    yield from settle()
    assert not item.selections and np.array_equal(base, viewer())
    report["reset_exact"] = True
    ui.open["mask_selection"] = False
    ui.scroll = 0.
    p._select_mask(settings, index)
    f.area.tag_redraw()
    yield .6


def wait_for_clipping():
    ui = f.p.ui
    limit = time.monotonic()+8
    while True:
        assert ui.clip and time.monotonic()<limit, ("Clipping failed to refresh",ui.clip_seen)
        stamp = f.scene.session_uid,f.ops.mask_map_version,f.grade._compositing["finished"]
        if ui.clip_seen==stamp and f.p._gpu.get("clip_version") is ui.clip_version:
            assert ui.clip_codes is not None and np.isfinite(ui.clip_codes).all()
            return
        yield .025


def rapid_glass(target, available):
    """Alternate passes without readbacks, screenshots or a settle between gestures."""
    p, ui = f.p, f.p.ui
    stats = []
    for key in available*2:
        grip = f.hit(("slider","light",*target,"light_"+key))
        start = time.perf_counter()
        f.g.invoke(None,f.ctx,f.event(*grip))
        pressed = time.perf_counter()
        assert ui.drag_preview and ui.drag_preview.get("bloom") and ui.clip
        initial = p.drag_preview.draws
        yield from f.glide(grip,34,0,45)
        yield from f.glide((grip[0]+34,grip[1]),-52,0,60)
        draws = p.drag_preview.draws-initial
        assert draws>=40, (key,draws)
        start_exit = time.perf_counter()
        f.g.exit(None,f.ctx,False)
        released = last = time.perf_counter()
        gaps = []
        while time.perf_counter()-released<.09:
            yield .008
            now = time.perf_counter()
            gaps.append(1000*(now-last))
            last = now
        stats.append(dict(key=key,draws=draws,press_ms=round(1000*(pressed-start),2),
                          release_ms=round(1000*(released-start_exit),2),after_ms=round(max(gaps),2)))
    yield from settle()
    yield from wait_for_clipping()
    return stats


def effects_check(session, glass, available, original_index):
    """Run the actual transmission controls through Bloom and Show Clipping."""
    p, ui, settings = f.p, f.p.ui, f.settings
    index = settings.items.find(glass)
    target = settings.layer,glass
    assert index>=0 and not settings.glare and not ui.clip
    p._select_mask(settings,index)
    f.area.tag_redraw()
    yield .45
    assert ui.advanced==target
    profile = session.profiles[session.names.index(glass)]
    if not set(available) <= profile.main:
        f.click(("light_list", *target))
        yield .25
        check_pass_rows(target, profile.available)
    plain = viewer()
    p._act(f.ctx,("glare",))
    yield from settle()
    bloom = viewer()
    assert settings.glare and np.any(plain!=bloom), "Bloom must contribute to the Viewer"
    p._act(f.ctx,("clip",))
    yield from wait_for_clipping()
    assert np.array_equal(bloom,viewer()), "Clipping modified the Viewer"
    bpy.ops.screen.screenshot(filepath=str(f.output.with_suffix(".glass.png")))
    result = f.result["effects"] = dict(bloom=True, clipping=True, gestures=[])
    preview = p.drag_preview
    gains = {}
    for key in available:
        prop = "light_"+key
        grip = f.hit(("slider","light",*target,prop))
        generation = f.grade._compositing["started"]
        stamp = ui.clip_version
        start = time.perf_counter()
        f.g.invoke(None,f.ctx,f.event(*grip))
        press = 1000*(time.perf_counter()-start)
        state = ui.drag_preview
        assert state and state.get("bloom") and state.get("raw_input"), (key,"Missing live Bloom preview")
        previous = preview.draws
        times = []
        pending = None
        latency = []
        last_value = getattr(settings.items[index],prop)
        captures = []
        render = preview._render
        def watch(s,cache,*,warm=False):
            nonlocal pending
            before = preview.draws
            render(s,cache,warm=warm)
            if s is state and not warm and preview.draws>before:
                times.append(time.perf_counter())
                if pending is not None:
                    latency.append(1000*(times[-1]-pending))
                    pending = None
                if captures and captures[0] is None:
                    captures[0] = np.array(s["under_tex"].read(),dtype=np.float32,copy=True)
        preview._render = watch
        try:
            for delay in sweep(grip,-45,60):
                value = getattr(settings.items[index],prop)
                if value!=last_value and pending is None:
                    pending = time.perf_counter()
                last_value = value
                yield delay
            assert latency and pending is None, (key, len(latency), pending)
            gaps = np.diff(times)*1000
            assert len(gaps)>=20 and max(gaps)<100, (key,len(gaps),max(gaps,default=0))
            captures.append(None)
            x,y = ui.mouse
            f.g.modal(None,f.ctx,f.event(x-3,y),set())
            f.area.tag_redraw()
            yield .18
            assert captures[0] is not None and ui.clip and settings.glare
            assert generation==f.grade._compositing["started"] and ui.clip_version is stamp
        finally:
            preview._render = render
        start = time.perf_counter()
        f.g.exit(None,f.ctx,False)
        release = 1000*(time.perf_counter()-start)
        last = time.perf_counter()
        after = []
        while time.perf_counter()-start<.65:
            yield .008
            now = time.perf_counter()
            after.append(1000*(now-last))
            last = now
        yield from settle()
        yield from wait_for_clipping()
        assert ui.clip_version is not stamp
        gains[key] = (getattr(settings.items[index],prop)/100.,)*3
        expected = session.mixer.render_objects({index:gains},session.masks)
        raw = captures[0].reshape(expected.shape)
        np.testing.assert_array_equal(raw[...,3],session.mixer.base[...,3])
        np.testing.assert_allclose(raw,expected,rtol=2e-6,atol=1e-6)
        changed = viewer()
        assert np.any(changed!=bloom) and np.any(raw!=session.mixer.base), key
        result["gestures"].append(dict(key=key,draws=preview.draws-previous,press_ms=round(press,2),
            changes=len(latency),change_to_draw_ms=round(max(latency),2),
            p95_ms=round(float(np.percentile(gaps,95)),2),worst_ms=round(float(max(gaps)),2),
            release_ms=round(release,2),after_ms=round(max(after,default=0.),2),
            raw_max=float(np.max(np.abs(raw-expected)))))
        captures.clear()
        del raw,expected,changed
    if stress:
        result["rapid"] = yield from rapid_glass(target,available)
    f.click(("light_reset",*target))
    yield from settle()
    yield from wait_for_clipping()
    assert np.array_equal(viewer(),bloom), "Glass reset differs with Bloom"
    p._act(f.ctx,("clip",))
    p._act(f.ctx,("glare",))
    yield from settle()
    assert not ui.clip and not settings.glare and np.array_equal(viewer(),plain)
    result["reset_exact"] = True
    p._select_mask(settings,original_index)
    f.area.tag_redraw()
    yield .5


def curves_after_light(index):
    """Grab a point before a new lighting commit finishes, then remove it through the panel."""
    p, ui, scene = f.p, f.p.ui, f.scene
    item = f.settings.items[index]
    original = item.curves, item.light_glossy_direct
    layout, scroll = ui.open.copy(), ui.scroll
    ui.open.update(mask_tune=False, mask_selection=False, mask_levels=True)
    f.area.tag_redraw()
    yield .7
    ui.scroll = ui.scroll_max
    f.area.tag_redraw()
    yield .45
    x, y, w, h, channel, owner, _ = next(d for k,*_,d in ui.hits if k == ("graph",))
    assert owner == index
    q = round(x+.42*w), round(y+.57*h)
    assert p._find(*q)[0] == ("graph",)
    before = viewer()
    groups = len(bpy.data.node_groups)
    warmed = {id(state["stationary_tex"]) for _,state in p.drag_preview._ready.values()}
    item.light_glossy_direct = 215
    p.grade.sync(scene)
    busy = p.grade.busy()
    f.g.invoke(None, f.ctx, f.event(*q))
    timings, gpu_frames = [], 0
    for step in range(1, 61):
        start = time.perf_counter()
        angle = step/60*2*np.pi
        point = round(q[0]+.10*w*np.sin(angle)), round(q[1]+.20*h*np.sin(2*angle))
        f.g.modal(None, f.ctx, f.event(*point), set())
        f.area.tag_redraw()
        yield .016
        gpu_frames += int(bool(ui.drag_preview and ui.drag_preview.get("curve_draw")))
        timings.append((time.perf_counter()-start)*1000)
    fallback = ui.curve_fallback
    state = ui.drag_preview
    reused = bool(state and id(state.get("stationary_tex")) in warmed)
    expected = json.dumps(ui.curve_data)
    start = time.perf_counter()
    f.g.exit(None, f.ctx, False)
    release = (time.perf_counter()-start)*1000
    report = f.result["curves_after_light"] = dict(busy=busy, gpu_frames=gpu_frames, fallback=fallback,
        reused_atlas=reused, worst_ms=round(max(timings), 2), release_ms=round(release, 2))
    assert gpu_frames and not fallback and item.curves == expected, report
    # Read the settled GPU underlay outside the timed gesture. A local
    # replay has bottom-up offsets within the full-frame CPU reference.
    captured, = yield from capture_preview(state, "under_tex", wait_for_settle=True)
    report["p95_ms"] = round(float(np.percentile(timings, 95)), 2)
    session = f.ops.lighting_for(scene)
    gain = item.light_glossy_direct/100.
    raw = session.mixer.render_objects({index: {"glossy_direct": (gain,)*3}}, session.masks)
    x0,y0 = state["offset"]
    tex = state["under_tex"]
    crop = raw[y0:y0+tex.height,x0:x0+tex.width]
    actual = captured.reshape(crop.shape)
    np.testing.assert_array_equal(actual[...,3],crop[...,3])
    np.testing.assert_allclose(actual,crop,rtol=2e-6,atol=1e-6)
    report["raw_max"] = float(np.max(np.abs(actual-crop)))
    del state, raw, crop, actual, tex, captured
    assert len(bpy.data.node_groups) == groups, "Temporary curve leaked"
    assert not np.array_equal(before, viewer())
    ui.scroll = ui.scroll_max
    f.area.tag_redraw()
    yield .4
    assert ui.curve_selection[2] == channel
    f.right_click_point(index,ui.curve_selection[3])
    yield from settle()
    assert ui.curve_selection is None and p.grade.curve_is_flat(p.grade.curve_node(scene, index))
    item.light_glossy_direct = original[1]
    p.grade.set_curve(scene, original[0], index=index)
    yield from settle()
    assert np.array_equal(before, viewer()), "Curve and light restore changed the Viewer"
    ui.open, ui.scroll = layout, scroll
    f.area.tag_redraw()
    yield .6


def open_settings(p, ui):
    p._act(f.ctx, ("close_advanced",))
    p._act(f.ctx, ("tab", 0))
    ui.open.update(light=False, levels=False, gradients=False, effects=True, background=False)
    f.area.tag_redraw()
    yield .65
    main = ui.box
    width = next((w/ui.overlay_scale for k,x,y,w,*_ in ui.hits if k==("open_settings",)), 0)
    p._act(f.ctx, ("open_settings",))
    f.area.tag_redraw()
    yield .55
    info = f.result["settings_window"] = dict(button_width=round(width,2), open=bool(ui.settings_box))
    if ui.settings_box:
        info["closed_sections_height"] = round(ui.settings_box[3]/ui.overlay_scale,2)
        p._act(f.ctx, ("settings_fold",))
        f.area.tag_redraw()
        yield .55
        info["folded_height"] = round(ui.settings_box[3]/ui.overlay_scale,2)
        p._act(f.ctx, ("settings_fold",))
        f.area.tag_redraw()
        yield .55
    previous = None
    visits = f.result["settings"] = {}
    for key, control in (("color_management", "view"), ("storage", "dir_text"),
                         ("render_passes", "mask_size"), ("preferences", "animation_speed")):
        if previous:
            p._set_section_open(previous, False)
        p._set_section_open(key, True)
        f.area.tag_redraw()
        yield .55
        visits[key] = any(k == (control,) for k, *_ in ui.hits)
        if key == "preferences":
            info["interface_scale"] = any(k == ("interface_scale",) for k, *_ in ui.hits)
            info["speed"] = ui.anim.speed
        bpy.ops.screen.screenshot(filepath=str(f.output.with_suffix(f".settings-{key}.png")))
        previous = key
    info["main_stationary"] = bool(np.allclose(main,ui.box,atol=.5))


def exercise():
    p, ui, scene, settings = f.p, f.p.ui, f.scene, f.settings
    interactive = os.environ.get("CF_TEST_INTERACTIVE") == "1"
    if interactive and os.environ.get("CF_TEST_EXPORT"):
        # Manual scenes live in scratch. Save user images beside the original project.
        exports = f.Path(os.environ["CF_TEST_EXPORT"])
        exports.mkdir(exist_ok=True)
        settings.export_dir = str(exports)
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 512
    if os.environ.get("CF_SELECTION_PRECISION") == "FULL":
        scene.render.compositor_precision = "FULL"
    scene.cycles.use_adaptive_sampling = False
    scene.cycles.use_denoising = False
    layer = f.ctx.view_layer
    layer.use_pass_uv = True
    layer.use_pass_cryptomatte_object = True
    settings.layer = "CryptoObject"
    settings.light_pass = True
    glass = glass_accent(scene)
    layer.update_render_passes()
    bpy.ops.render.render()
    f.area.spaces.active.image = bpy.data.images["Render Result"]
    limit = time.monotonic() + (300 if interactive else 90)
    while not f.ops.read_count or f.grade.busy():
        assert time.monotonic() < limit, "No completed mask read"
        yield .05
    session = f.ops.lighting_for(scene)
    assert session is not None, "Missing matching Cycles data"
    f.area.spaces.active.image = f.ops.viewer_image()
    bpy.ops.image.view_all(fit_view=True)
    ui.folded = False
    if interactive:
        ui.open.update(mask_tune=False, mask_selection=True, mask_levels=False)
        p._act(f.ctx, ("tab", 1))
    else:
        f.area.tag_redraw()
        yield .45
        if ui.tab != "mask":
            f.click(("tab", 1))
            yield .55
    influence = dict(zip(session.names, session.influence))
    f.result.update(influence=influence, samples=scene.cycles.samples, masks=len(settings.items),
                    transmission=session.transmission, stress=stress)
    assert session.transmission
    transmission = ("transmission_direct","transmission_indirect")
    fixture = bool(glass)
    if not glass and influence:
        glass = max(influence,key=lambda name:sum(influence[name].get(k,0.) for k in transmission))
    profiles = dict(zip(session.names, session.profiles))
    available = [k for k in transmission if glass in profiles and k in profiles[glass].available]
    if fixture or stress:
        assert tuple(available)==transmission, ("Missing glass contribution",glass,influence.get(glass))
    if available:
        f.result["glass"] = dict(name=glass, passes=available)
    else:
        f.result["glass_skipped"] = "No transmissive object in this scene"
    targets = [it for it in settings.items if it.enabled and it.name in profiles and profiles[it.name].main]
    assert targets, "No editable object"
    # Start on a visibly large object that has a real specular contribution.
    item = max(targets, key=lambda it: it.pixels * (1 + min(1., influence[it.name].get("glossy_direct", 0.))))
    if interactive and available:item = settings.items[glass]
    index = settings.items.find(item.name)
    ui.list_top = max(0, index - 1)
    target = settings.layer, item.name
    profile = profiles[item.name]
    path = ("light", *target)
    if interactive:
        # Manual launch must not depend on the row being visible, uncovered
        # or painted before a fixed timer expires. Use the same click actions.
        p._act(f.ctx, ("mask", index))
        p._act(f.ctx, ("advanced", *target))
        deadline = time.monotonic()+30
        while not ui.advanced_box or not ui.advanced_hits:
            assert time.monotonic()<deadline, "Edit Lighting has not drawn yet"
            f.area.tag_redraw()
            yield .05
        keys = [k for k,_ in p._LIGHT_LABELS if k in profile.visible(item, False)]
    else:
        f.area.tag_redraw()
        yield .5
        f.click(("mask", index))
        yield .45
        if stress:
            yield from curves_after_light(index)
        buttons = [h for h in ui.hits if h[0][0] == "advanced"]
        assert len(buttons) == 1 and buttons[0][0] == ("advanced", *target), buttons
        button = buttons[0]
        feather = next(h for h in ui.hits if h[0][-1] == "feather" and h[0][0] == "slider")
        assert button[2] > feather[2] and button[3] >= (p.WIDTH-2*p.design.HEADER_INSET-1)*ui.overlay_scale
        f.click(("advanced", *target))
        yield .6
        assert ui.advanced == target and ui.advanced_box
        assert not any(h[0] == ("side_fold",) for h in ui.hits)
        f.hit(("close_advanced",))
        keys = check_pass_rows(target, profile.visible(item, False))
        for k in keys:
            f.hit(("slider", *path, "light_" + k))
            f.hit(("light_color", *target, k))
    f.result.update(target=item.name, controls=keys, ready=True)
    if interactive and os.environ.get("CF_TEST_SETTINGS") == "1":
        yield from open_settings(p, ui)
    bpy.ops.screen.screenshot(filepath=str(f.output.with_suffix(".open.png")))
    if not interactive:
        before=ui.advanced_box
        f.hit(("light_toggle", *target))
        f.click(("advanced_fold",))
        yield .65
        assert ui.advanced_folded and ui.advanced_box[2]<before[2]
        assert abs(ui.advanced_box[3]-p.design.HEADER_HEIGHT*ui.overlay_scale)<1
        assert not any(key[0] in {"light_solo","light_color","light_list"} for key,*_ in ui.hits)
        f.hit(("light_toggle", *target))
        bpy.ops.screen.screenshot(filepath=str(f.output.with_suffix(".folded.png")))
        f.click(("advanced_fold",))
        yield .65
        assert not ui.advanced_folded and np.allclose(before,ui.advanced_box,atol=.5)
        check_pass_rows(target,profile.visible(item,False))
        f.result["lighting_fold"]=True
        yield from pass_list_check(session, index)
        if profile.main != profile.available:
            f.click(("light_list", *target))
            yield .3
            keys = check_pass_rows(target, profile.available)
        yield from solo_check(item, keys)
        yield from neutral_crossing(item,keys[0])
    observe_gestures(ui,interactive)
    if interactive:
        # Snapshot only the render created before the artist takes control.
        # Saving a scene can make even unchanged masks permanent dependencies.
        output = f.Path(f.folder.name)
        f.result["initial_render"] = {
            file.relative_to(output).as_posix(): [file.stat().st_size, file.stat().st_mtime_ns]
            for file in output.rglob("*") if file.is_file()
        }
        def preserve_output(*_):
            (output / "Scene saved.txt").touch()
        bpy.app.handlers.save_pre.append(preserve_output)
        f.output.write_text(json.dumps(f.result, indent=2), encoding="utf8")
        # No timer-driven editing or quit once the user owns this temporary scene.
        yield None
        return

    yield from selection_check(session, index)
    base = viewer()
    chosen = max(keys, key=lambda k: influence[item.name][k])
    prop = "light_" + chosen
    slider = ("slider", *path, prop)
    q = f.hit(slider)
    preview = p.drag_preview
    generation = f.grade._compositing["started"]
    f.g.invoke(None, f.ctx, f.event(*q))
    state = ui.drag_preview
    assert state and state.get("raw_input"), "No advanced replay"
    times = []
    frames = []
    raw = []
    render = preview._render
    def track(s, cache, *, warm=False):
        before = preview.draws
        render(s, cache, warm=warm)
        if s is state and not warm and preview.draws > before:
            times.append(time.monotonic())
            if frames and frames[0] is None:
                frames[0] = np.array(s["output"].read(), dtype=np.float32, copy=True).reshape(-1,4)
                raw.append(np.array(s["under_tex"].read(), dtype=np.float32, copy=True))
    preview._render = track
    try:
        old = getattr(item, prop)
        changes = 0
        for wait in sweep(q, -50, 60):
            new = getattr(item, prop)
            changes += new != old
            old = new
            yield wait
        draws = len(times)
        intervals = np.diff(times)*1000
        assert draws and len(intervals), "The slider moved without fresh frames"
        f.result["light_motion"] = dict(draws=draws, samples=300 if stress else 60, distinct=changes,
                                        prepared=state.get("prepared", False),
                                        p95_ms=float(np.percentile(intervals, 95)), worst_ms=float(max(intervals)))
        # Read back only after timing the live frames.
        frames.append(None)
        x, y = ui.mouse
        f.g.modal(None, f.ctx, f.event(x-3, y), set())
        f.area.tag_redraw()
        yield .2
        assert frames[0] is not None
        assert f.grade._compositing["started"] == generation, "Compositor ran during drag"
    finally:
        preview._render = render
    f.g.exit(None, f.ctx, False)
    yield from settle()
    assert getattr(item, prop) < 70.
    assert draws >= .9*changes and max(intervals)<100, f.result["light_motion"]
    expected = session.mixer.render_objects({index: {chosen: (getattr(item, prop)/100.,)*3}}, session.masks)
    raw = raw[0].reshape(expected.shape)
    f.result["raw_max"] = float(np.max(np.abs(raw-expected)))
    assert np.array_equal(raw[...,3],expected[...,3])
    np.testing.assert_allclose(raw, expected, rtol=2e-6, atol=1e-6)
    del expected
    raw = None
    assert all(getattr(it, prop) == 100. for it in settings.items if it.name != item.name)
    changed = viewer()
    assert np.array_equal(base[:, 3], changed[:, 3]), "Changed alpha"
    difference = np.abs(changed-frames[0])
    f.result["predicted_vs_commit"] = dict(max_abs=float(difference.max()), mean=float(difference.mean()),
                                           over_8bit=int(np.count_nonzero(difference.max(axis=1)>1/255)))
    assert np.isfinite(difference).all() and np.any(frames[0] != base)
    frames.clear()
    del difference
    delta = np.max(np.abs(changed-base), axis=1)
    assert delta.max() > 1e-4, (chosen, delta.max())
    mask, (ys, xs) = session.masks[session.names.index(item.name)]
    outside = np.ones(session.mixer.base.shape[:2], dtype=bool)
    outside[ys, xs] = mask == 0
    outside = outside[::-1].reshape(-1)
    f.result.update(changed=int(np.count_nonzero(delta)), max_delta=float(delta.max()),
                    outside_max=float(np.max(delta[outside], initial=0.)), alpha_exact=True)
    assert f.result["outside_max"] == 0., f.result["outside_max"]
    f.click(("light_color", *target, chosen))
    yield .5
    assert p._wheel_active(ui)
    wheel = ui.sheet[3]
    original_box = ui.sheet_box
    for channel in (chosen,chosen,*keys,chosen):
        key = ("light_color", *target, channel)
        previous = ui.sheet
        f.g.invoke(None,f.ctx,f.event(*f.hit(key)))
        assert ui.sheet is previous, "Swatch press closed the picker"
        f.g.exit(None,f.ctx,False)
        if previous[0][1:]==key:
            assert ui.sheet is previous, "Same swatch reopened the picker"
        assert ui.sheet[3] is wheel and wheel["target"]==(path,"light_color_"+channel)
        assert tuple(wheel["rgb"])==tuple(getattr(item,"light_color_"+channel))
        yield .04
        assert np.allclose(ui.sheet_box,original_box,atol=.5) and not ui.fading_sheet
    f.result["picker_retarget"]=True
    wheel_generation = f.grade._compositing["started"]
    wheel_draws = preview.draws
    w = f.hit(("wheel_channel", 1), .15)
    f.g.invoke(None, f.ctx, f.event(*w))
    assert ui.drag_preview and ui.drag_preview.get("adjustment") == "light"
    if stress:
        yield from f.glide(w, 110, 0, 95)
        yield from f.glide((w[0]+110,w[1]), -95, 0, 90)
        yield from f.glide((w[0]+15,w[1]), 69, 0, 75)
    else:
        yield from f.glide(w, 84, 0, 36)
    assert f.grade._compositing["started"] == wheel_generation
    f.result["wheel_draws"] = preview.draws - wheel_draws
    assert f.result["wheel_draws"] >= 20
    f.g.exit(None, f.ctx, False)
    yield from settle()
    assert tuple(wheel["rgb"]) != (1.,1.,1.)
    tinted = viewer()
    assert np.array_equal(base[:, 3], tinted[:, 3])
    assert np.any(tinted != changed), "Tint failed"
    # The picker resets one tint. Edit Lighting resets the whole object light mix.
    reset=f.hit(("wheel_reset",))
    assert reset[0]<f.hit(("wheel_pick",))[0] and p._field_open(("light_color",*target,chosen))
    bpy.ops.screen.screenshot(filepath=str(f.output.with_suffix(".tint.png")))
    rgb=wheel["rgb"]
    gain=getattr(item,prop)
    f.click(("wheel_reset",))
    yield from settle()
    assert p._wheel_active(ui) and ui.sheet[3] is wheel
    assert tuple(wheel["rgb"])==tuple(getattr(item,"light_color_"+chosen))==(1.,1.,1.)
    assert getattr(item,prop)==gain
    assert np.array_equal(viewer(),changed), "Reset modified more than the active tint"
    f.result["tint_reset_exact"]=True
    p._wheel_write(settings,wheel,rgb)
    yield from settle()
    assert np.array_equal(viewer(),tinted), "Picker failed to reapply tint"
    f.click(("dismiss",))
    yield .5
    assert ui.advanced == target
    chain = f.result["pass_drags"] = []
    for k in keys:
        if k == chosen:continue
        row = ("slider", *path, "light_" + k)
        q = f.hit(row)
        before = preview.draws
        f.g.invoke(None, f.ctx, f.event(*q))
        assert ui.drag_preview is not None, k
        start = time.monotonic()
        yield from sweep(q, 45, 30)
        submitted = preview.draws - before
        chain.append(dict(key=k, draws=submitted, elapsed_ms=1000*(time.monotonic()-start)))
        assert submitted >= 20 and getattr(item, "light_" + k) > 110., (k, submitted)
        f.g.exit(None, f.ctx, False)
        yield .08
    yield from settle()
    if chain:
        multi = viewer()
        assert np.any(multi != tinted) and np.array_equal(base[:,3], multi[:,3])
        assert np.array_equal(multi[outside],base[outside])
        tinted = multi
    switch = f.result["switch_ms"] = {}
    def toggle(action, label):
        started = time.perf_counter()
        f.click((action, *target))
        switch[label] = round(1000*(time.perf_counter()-started),2)

    blink=[]
    icon=p._icon
    def eye(c,name,*args,**kwargs):
        if name in ("eye","eye_closed"):
            blink.append((name,kwargs.get("squash",0.)))
        return icon(c,name,*args,**kwargs)
    p._icon=eye
    try:
        toggle("light_toggle", "bypass")
        yield from settle()
    finally:
        p._icon=icon
    assert {name for name,_ in blink}=={"eye","eye_closed"} and max(v for _,v in blink)>.1,blink
    f.result["eye_blink"]=dict(samples=len(blink),peak=max(v for _,v in blink))
    assert np.array_equal(viewer(), base), "Bypass must be neutral"
    assert not any(key[0] in {"light_color","light_solo"} or key[:2]==("slider","light")
                   for key,*_ in ui.hits), "Bypassed lighting still captures input"
    bpy.ops.screen.screenshot(filepath=str(f.output.with_suffix(".bypass.png")))
    toggle("light_toggle", "restore")
    yield from settle()
    assert np.array_equal(viewer(), tinted), "Bypass return"
    toggle("light_reset", "reset")
    yield from settle()
    assert np.array_equal(viewer(), base), "Reset must be neutral"
    assert not f.grade.light_edits(settings)
    assert not any(n.name.startswith(f.grade._LIGHT) for n in f.grade.tree_of(scene).nodes)
    if available:
        yield from effects_check(session, glass, available, index)
    # Route a canvas pick through the actual click dispatcher, then select
    # the original object from the list. Neither should reopen the editor.
    other = next(i for i, it in enumerate(settings.items) if i != index and it.enabled)
    position = ui.advanced_position
    ui.canvas_click = None, 0., 0, 0
    p._act(f.ctx, ("pick", other))
    yield .4
    other_target = settings.layer, settings.items[other].name
    assert ui.advanced == other_target and ui.advanced_box and ui.advanced_position == position
    assert not any(key[1:4] == path for key, *_ in ui.hits)
    ui.list_top = max(0, index-1)
    f.area.tag_redraw()
    yield .3
    f.click(("mask", index))
    yield .4
    assert ui.advanced == target and ui.advanced_box and ui.advanced_position == position
    f.hit(slider)
    f.result["follows_selection"] = True
    q = f.hit(("advanced_drag",), .3)
    f.g.invoke(None, f.ctx, f.event(*q))
    yield from f.glide(q, -58, -51, 24)
    f.g.exit(None, f.ctx, False)
    yield .55
    p._dismiss_empty_tool(f.ctx, 5, 5)
    f.click(("tab", 0))
    yield .55
    assert ui.advanced == target and ui.advanced_box
    f.click(("close_advanced",))
    yield .35
    assert ui.advanced is None and ui.advanced_box is None
    bg=scene.ccb_preview
    bg.enabled=True
    f.area.tag_redraw()
    yield .35
    assert "bg_shader" in p._gpu, "BG Override shader did not compile"
    bg.enabled=False
    f.area.tag_redraw()
    yield .2
    yield from inspector_motion(index)
    f.result.update(reset_exact=True, bypass_exact=True, tint_changed=True, ok=True)


f.steps = trace_frames(exercise()) if stress else exercise()
