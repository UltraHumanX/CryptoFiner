"""Exercise the actual CryptoFiner window on the current private Cycles scene."""
import json
import os
import time

import bpy
import numpy as np
import blender_rapid_tabs as f


stress = os.environ.get("CF_TEST_LIGHT_STRESS") == "1"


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


def observe_manual(view):
    """Time real user gestures without injecting input, drawing or reading pixels."""
    clock = time.perf_counter
    log = f.output.with_suffix(".gestures.jsonl")
    preview = f.p.drag_preview
    active = None
    last = clock()

    def measure(module, name):
        original = getattr(module, name)
        def timed(*args, **kwargs):
            nonlocal active
            if name == "begin" and view.press:
                if active and ("release" in active or active["control"] != str(view.press)):
                    finish(clock())
                if not active:
                    start(view.press)
            if not active:
                return original(*args, **kwargs)
            begin = clock()
            try:
                return original(*args, **kwargs)
            finally:
                elapsed = 1000*(clock()-begin)
                peaks = active["max_ms"]
                peaks[name] = max(peaks.get(name, 0), round(elapsed, 2))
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
        nonlocal last
        now = clock()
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

    for name in ("begin", "_render", "finish", "warmup"):
        measure(preview, name)
    for name in ("_sync_lighting", "_append_fill", "rebuild", "_apply_edit", "sync"):
        measure(f.grade, name)
    bpy.app.timers.register(tick, first_interval=.008)


def exercise():
    p, ui, scene, settings = f.p, f.p.ui, f.scene, f.settings
    interactive = os.environ.get("CF_TEST_INTERACTIVE") == "1"
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 512 if interactive else (32 if stress else 2)
    scene.cycles.use_adaptive_sampling = False
    scene.cycles.use_denoising = False
    layer = f.ctx.view_layer
    layer.use_pass_uv = True
    layer.use_pass_cryptomatte_object = True
    settings.layer = "CryptoObject"
    settings.light_pass = True
    settings.light_transmission = True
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
        ui.open.update(mask_tune=False, mask_levels=True)
    f.area.tag_redraw()
    yield .45
    if ui.tab != "mask":
        f.click(("tab", 1))
        yield .55
    influence = dict(zip(session.names, session.influence))
    f.result.update(influence=influence, samples=scene.cycles.samples, masks=len(settings.items),
                    transmission=session.transmission, stress=stress)
    assert session.transmission
    targets = [it for it in settings.items if it.enabled and it.name in influence and any(influence[it.name].values())]
    assert targets, "No editable object"
    # Start on a visibly large object that has a real specular contribution.
    item = max(targets, key=lambda it: it.pixels * (1 + min(1., influence[it.name].get("glossy_direct", 0.))))
    index = settings.items.find(item.name)
    ui.list_top = max(0, index - 1)
    f.area.tag_redraw()
    yield .5
    f.click(("mask", index))
    yield .45
    target = settings.layer, item.name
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
    keys = [k for k, _ in p._LIGHT_LABELS if influence[item.name].get(k, 0.) > 0.]
    path = ("light", *target)
    for k in keys:
        f.hit(("slider", *path, "light_" + k))
        f.hit(("light_color", *target, k))
    f.result.update(target=item.name, controls=keys, ready=True)
    bpy.ops.screen.screenshot(filepath=str(f.output.with_suffix(".open.png")))
    if interactive:
        f.output.write_text(json.dumps(f.result, indent=2), encoding="utf8")
        observe_manual(ui)
        # No timer-driven editing or quit once the user owns this temporary scene.
        yield None
        return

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
    del expected, raw
    assert all(getattr(it, prop) == 100. for it in settings.items if it.name != item.name)
    changed = viewer()
    assert np.array_equal(base[:, 3], changed[:, 3]), "Changed alpha"
    difference = np.abs(changed-frames[0])
    f.result["predicted_vs_commit"] = dict(max_abs=float(difference.max()), mean=float(difference.mean()),
                                           over_8bit=int(np.count_nonzero(difference.max(axis=1)>1/255)))
    assert np.isfinite(difference).all() and np.any(frames[0] != base)
    del frames, difference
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
    f.click(("light_toggle", *target))
    yield from settle()
    assert np.array_equal(viewer(), base), "Bypass must be neutral"
    f.click(("light_toggle", *target))
    yield from settle()
    assert np.array_equal(viewer(), tinted), "Bypass return"
    f.click(("light_reset", *target))
    yield from settle()
    assert np.array_equal(viewer(), base), "Reset must be neutral"
    assert not f.grade.light_edits(settings)
    assert not any(n.name.startswith(f.grade._LIGHT) for n in f.grade.tree_of(scene).nodes)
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
    f.result.update(reset_exact=True, bypass_exact=True, tint_changed=True, ok=True)


f.steps = exercise()
