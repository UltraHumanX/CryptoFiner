"""Blender entry point for the regression runner. One fresh process per case."""

import ctypes as ct
import hashlib
import os
import runpy
import shutil
import sys
import time
from pathlib import Path

import bpy
import numpy as np

bpy.context.preferences.view.show_splash = False
root, scene, output = map(Path, sys.argv[-3:])
case = os.environ["CF_CASE"]
tests = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(tests / "m02"))
import blender_rapid_tabs as f

if case != "tabs":
    # The tab animation fixture instruments every draw call. Restore the
    # actual add-on controls for performance and manual interaction.
    f.p.Canvas.shape, f.p._flex = f.original_shape, f.original_flex
    f.p._pills, f.p._slider, f.p._elastic = f.original_pills, f.original_slider, f.original_elastic

mac = sys.platform == "darwin"
if mac:
    library = Path(f.p.native.lib._name)
    assert library.samefile(root / "cf310.dylib")
else:
    dll = ct.create_unicode_buffer(32768)
    ct.windll.kernel32.GetModuleFileNameW(ct.c_void_p(f.p.native.lib._handle), dll, len(dll))
    library = Path(dll.value)
    assert library.samefile(root / "cf310.dll")
assert not bpy.context.preferences.view.show_splash
prefs = bpy.context.preferences.addons["cycles"].preferences
prefs.compute_device_type = "METAL" if mac else "OPTIX"
prefs.refresh_devices()
for device in prefs.devices:
    device.use = device.type == prefs.compute_device_type and (mac or "5080" in device.name)
assert any(device.use for device in prefs.devices), f"{prefs.compute_device_type} unavailable"
# Every GUI render requests real radiance channels. Feed a non-neutral
# contribution through each editable stress scenario, including its repeats.
f.scene.render.engine = "CYCLES"
f.scene.cycles.device = "GPU"
f.settings.light_pass = True
f.scene.cycles.seed = 42
f.scene.cycles.use_animated_seed = False
if case in ("pixels", "uv", "layers"):
    # Freeze the multilayer input before decoding. Independent Cycles runs can
    # differ even at a fixed seed. Keep live compositing and exports enabled.
    shared = scene.parent / (case + "-reference.exr")
    f.scene.cycles.device = "CPU"
    f.scene.render.threads_mode = "FIXED"
    # Avoid different CPU tile schedules between the two Mac reference runs.
    f.scene.render.threads = 1 if mac and case in ("uv", "pixels") else 12
    save_render = f.ops._save_render

    def freeze_render(image, scene, path, kind, *args, **kwargs):
        result = save_render(image, scene, path, kind, *args, **kwargs)
        if kind == "EXR" and Path(path).name == "render.exr":
            if case == "uv":
                # Blender's compositor reads the live Render Result even when
                # the mask worker is given a frozen EXR. Compare this input too.
                live = f.addon.exr.PassCache(0).read(path, f.ctx.view_layer.name, ())
                destination = Path(os.environ["CF_FRAMES"]) / "inputs"
                destination.mkdir(exist_ok=True)
                np.save(destination / "combined", np.stack(live.combined, axis=-1)[::-1])
            if os.environ["CF_VARIANT"] != "repeat" and not shared.exists():
                shutil.copyfile(path, shared)
            else:
                shutil.copyfile(shared, path)
        return result

    f.ops._save_render = freeze_render
    store_masks = f.ops._store_mask_map

    def capture_input(masks, scene=None, owners=None, combined=None, display=None, *args, **kwargs):
        if masks and combined is not None and "input_sha256" not in f.result:
            f.result["input_sha256"] = hashlib.sha256(np.ascontiguousarray(combined)).hexdigest()
        return store_masks(masks, scene, owners, combined, display, *args, **kwargs)

    f.ops._store_mask_map = capture_input
f.result.update(
    renderer=f.scene.cycles.device,
    dll=hashlib.sha256(library.read_bytes()).hexdigest(),
    blender=bpy.app.version_string,
    devices=[d.name for d in prefs.devices if d.use],
    splash=False,
)


def fixed_input(name, live):
    """Keep control inputs outside the live frame comparison directory."""
    path = scene.parent / (case + "-" + name + ".npy")
    if os.environ["CF_VARIANT"] != "repeat":
        np.save(path, live)
    reference = np.load(path, allow_pickle=False)
    assert reference.shape == live.shape and reference.dtype == live.dtype
    assert np.isfinite(reference).all() and np.isfinite(live).all()
    return reference, int(np.count_nonzero(np.any(live != reference, axis=-1)))


def replay_layer(state, paint, count, sample, inputs):
    """Recalibrate the same gesture against the first run's Viewer and lit underlay."""
    import gpu

    d = f.p.drag_preview
    rows = f.result.setdefault("layer_controls", [])
    if sample == 0:
        row = dict(paint=paint, count=count, pixels=[])
        rows.append(row)
        for key, name in (("base_tex", "viewer"), ("under_tex", "under")):
            tex = state[key]
            live = np.array(tex.read(), dtype=np.float32, copy=True).reshape(tex.height, tex.width, 4)
            fixed, row[name + "_changed"] = fixed_input(f"{paint}-{count}-{name}", live)
            inputs[key] = d._texture(fixed)
        out = state["output"]
        inputs["output"] = gpu.types.GPUTexture((out.width, out.height), format="RGBA32F")
        inputs["fb"] = gpu.types.GPUFrameBuffer(color_slots=(inputs["output"],))
    clone = dict(state, **inputs)
    # under_tex already contains the final light mix. Reapplying it would
    # replace the controlled input with a texture from the live session.
    for key in ("shown", "calibrated", "correction_tex", "raw_previous_tex", "light_edits",
                "bloom_pool", "bloom_revision", "bloom_threshold", "bloom_levels", "bloom_texture"):
        clone.pop(key, None)
    viewport, blend = gpu.state.viewport_get(), gpu.state.blend_get()
    try:
        d._render(clone, f.p._gpu, warm=True)
        pixels = np.array(clone["output"].read(), dtype=np.float32, copy=True)
        assert np.isfinite(pixels).all()
        rows[-1]["pixels"].append(hashlib.sha256(pixels).hexdigest())
    finally:
        gpu.state.viewport_set(*viewport)
        gpu.state.blend_set(blend)


if case == "layers":
    f.replay_layer = replay_layer
elif case == "uv":
    f.fixed_input = fixed_input


def replay_gradient(d, state, cache, index, sample, inputs):
    """Redraw in a separate framebuffer with the first MSVC Viewer's exact pixels."""
    import gpu

    def read(tex):
        return np.array(tex.read(), dtype=np.float32, copy=True).reshape(tex.height, tex.width, 4)

    traces = f.result.setdefault("gradient_trace", [])
    trace = traces[index] if sample else {"controls": [], "replay": [], "fixed_under": []}
    path = scene.parent / f"viewer-{index}.npy"
    under_path = scene.parent / f"under-{index}.npy"
    if sample == 0:
        traces.append(trace)
        base = read(state["base_tex"])
        under = read(state["under_tex"])
        if os.environ["CF_VARIANT"] != "repeat":
            np.save(path, base)
            np.save(under_path, under)
        reference = np.load(path, allow_pickle=False)
        assert base.shape == reference.shape
        trace["viewer_changed"] = int(np.count_nonzero(np.any(base != reference, axis=2)))
        trace["viewer_max"] = float(np.max(np.abs(base - reference)))
        trace["under"] = hashlib.sha256(under).hexdigest()
        trace["operations"] = hashlib.sha256(read(state["operations_tex"])).hexdigest()
        fixed = np.load(under_path, allow_pickle=False)
        assert fixed.shape == under.shape
        inputs["base"] = d._texture(reference)
        inputs["under"] = d._texture(fixed)
        assert hashlib.sha256(read(inputs["under"])).digest() == hashlib.sha256(fixed).digest()
        tex = state["output"]
        inputs["output"] = gpu.types.GPUTexture((tex.width, tex.height), format="RGBA32F")
        inputs["fb"] = gpu.types.GPUFrameBuffer(color_slots=(inputs["output"],))
    trace["controls"].append(
        hashlib.sha256(
            repr(
                (state["current"], state["origin"], state["ramp"], state["original_ramp"])
            ).encode()
        ).hexdigest()
    )
    for mode in ("replay", "fixed_under"):
        clone = state.copy()
        for field in ("shown", "calibrated", "correction_tex", "raw_previous_tex"):
            clone.pop(field, None)
        clone["base_tex"] = inputs["base"]
        if mode == "fixed_under":
            clone["under_tex"] = inputs["under"]
        clone["output"], clone["fb"] = inputs["output"], inputs["fb"]
        d._render(clone, cache, warm=True)
        pixels = read(clone["output"])
        assert np.isfinite(pixels).all()
        trace[mode].append(hashlib.sha256(pixels).hexdigest())


def measure_viewer():
    """Local contrast outliers are diagnostic candidates, not a visual verdict."""
    viewer = f.ops.viewer_image()
    w, h = viewer.size
    data = np.empty((h, w, 4), np.float32)
    viewer.pixels.foreach_get(data.ravel())
    assert np.isfinite(data).all() and (w, h) == (2000, 2000)
    alpha = data[:, :, 3]
    light = data[:, :, 0] * 0.2126 + data[:, :, 1] * 0.7152 + data[:, :, 2] * 0.0722
    nearby = np.full((h - 2, w - 2), -np.inf, np.float32)
    for y in range(3):
        for x in range(3):
            if (x, y) != (1, 1):
                np.maximum(nearby, light[y : y + h - 2, x : x + w - 2], out=nearby)
    peak = light[1:-1, 1:-1] - nearby
    partial = (alpha > 0) & (alpha < 1)
    f.result["viewer_stats"] = dict(
        samples=f.scene.cycles.samples,
        denoise=f.scene.cycles.use_denoising,
        partial=int(partial.sum()),
        isolated_bright=int((peak > 0.1).sum()),
        partial_bright=int(((peak > 0.1) & partial[1:-1, 1:-1]).sum()),
        max_peak=float(peak.max()),
    )
    f.ops._save_render(viewer, f.scene, str(output.with_suffix(".viewer.png")), "PNG16")


def controls(layer, path):
    p, ui = f.p, f.p.ui

    def slide(key, dx, dy):
        limit = time.monotonic()+15
        while f.grade.busy():
            assert time.monotonic()<limit
            yield .04
        yield .45
        pos = f.hit(key)
        f.g.test_select(None, f.ctx, pos)
        f.g.invoke(None, f.ctx, f.event(*pos))
        assert ui.press == key, (ui.press, key)
        try:
            yield from f.glide(pos, dx, dy, 84)
        finally:
            f.g.exit(None, f.ctx, False)
        yield .35

    yield from slide(("side_drag",), -110, -45)
    yield from slide(("side_drag",), 80, 35)
    start = layer.pos_a
    yield from slide(("gpoint", *path, "color_a"), 90, 0)
    assert layer.pos_a != start
    before = tuple(layer.color_a)
    f.click(("stopcolor", *path, "color_a"))
    yield from slide(("wheel_channel", 0), 95, 0)
    assert tuple(layer.color_a) != before
    yield from slide(("wheel_drag",), -70, -50)


def install_cache_check(d, scene, ctx, phase):
    from types import SimpleNamespace

    checked = f.result["cache_parity"] = []
    crops = f.result["crop_parity"] = []
    render = d._render
    seen = set()

    def compare(state, cache, *, warm=False):
        result = render(state, cache, warm=warm)
        if not warm:
            return result
        local = state["edit_key"][3] == "adjustment" and state["path"][0] == "mask"
        if not local and not d.is_global_adjustment(state):
            return result
        key = (local, state["revision"])
        if key in seen:
            return result
        seen.add(key)
        before, phase[0] = phase[0], "cold_check"
        try:
            verify(state, cache, local)
        finally:
            phase[0] = before
        return result

    def verify(state, cache, local):
        # Compare the baseline prediction as well as the calibrated output.
        # Equal outputs alone could hide a stale stationary tile.
        if local:
            key = d._ready_key(scene, state["path"], None, "warm", False, ())
            cold = d._local_from_global(scene, key, "warm", state["colorspace"])
            assert cold and cold["under_tex"] is not state["under_tex"]
        else:
            dummy = SimpleNamespace(drag_preview=None, wipe=None, clip=False)
            d.begin(ctx, dummy, None, ("picture",), adjustment="warm", use_ready=False)
            cold = dummy.drag_preview
        assert cold
        cold["current"] = cold["origin"]
        render(cold, cache, warm=True)
        for field in ("raw_previous_tex", "output"):
            a = np.array(state[field].read(), dtype=np.float32, copy=True)
            b = np.array(cold[field].read(), dtype=np.float32, copy=True)
            assert np.array_equal(a.view(np.uint32), b.view(np.uint32)), field
            del a, b
        (crops if local else checked).append(state["revision"])

    d._render = compare


def stress():
    bpy, sc, st, p, ctx, g = f.bpy, f.scene, f.settings, f.p, f.ctx, f.g
    ui = p.ui
    d = p.drag_preview
    if case in ("drag", "quality"):
        sc.cycles.samples = 32 if case == "quality" else 2
        sc.cycles.use_adaptive_sampling = False
        ctx.view_layer.use_pass_cryptomatte_material = True
        f.result["view_layer"] = ctx.view_layer.name
        save = f.ops._save_render

        def capture_exr(image, scene, path, kind, *args, **kwargs):
            result = save(image, scene, path, kind, *args, **kwargs)
            if kind == "EXR" and Path(path).name == "render.exr":
                shutil.copyfile(path, os.environ["CF_MASK_EXR"])
            return result

        f.ops._save_render = capture_exr
    ctx.view_layer.use_pass_uv = True
    ctx.view_layer.update_render_passes()
    bpy.ops.render.render()
    f.area.spaces.active.image = bpy.data.images["Render Result"]
    limit = time.monotonic() + 40
    while not f.ops.read_count or f.grade.busy():
        assert time.monotonic() < limit
        yield 0.04
    f.area.spaces.active.image = f.ops.viewer_image()
    if case in ("drag", "quality"):
        yield 0.25
        measure_viewer()
    phase = ["setup"]
    maxima = f.result["stage_max_ms"] = {}

    counters = f.result["stage_calls"] = {}

    def profile(name, module=d):
        original = getattr(module, name)

        def measure(*args, **kwargs):
            started = time.perf_counter()
            try:
                return original(*args, **kwargs)
            finally:
                label = phase[0] + "." + name
                counters[label] = counters.get(label, 0) + 1
                maxima[label] = max(
                    maxima.get(label, 0), round(1000 * (time.perf_counter() - started), 2)
                )

        setattr(module, name, measure)

    for name in (
        "warmup",
        "begin",
        "_local_from_global",
        "_refresh_parameters",
        "_viewer_region",
        "_viewer_pixels",
        "_viewer_texture",
        "_stationary_atlas",
        "_upload",
        "_render",
        "finish",
    ):
        profile(name)
    profile("rebuild", f.grade)
    profile("_append_fill", f.grade)
    profile("sync", f.grade)
    profile("prime_window", d.uv_preview)
    heartbeat = {}
    clock = [time.perf_counter()]

    def watch():
        tick = time.perf_counter()
        heartbeat.setdefault(phase[0], []).append(1000 * (tick - clock[0]))
        clock[0] = tick
        return 0.007

    bpy.app.timers.register(watch)
    setup_start = time.perf_counter()
    ui.tab = "picture"
    ui.open["gradients"] = True
    bpy.ops.image.view_all(fit_view=True)
    ui.folded = ui.no_active = False
    img = next(
        n.image
        for n in bpy.data.materials["robo-eyes"].node_tree.nodes
        if n.type == "TEX_IMAGE" and n.image
    )
    # Exercise selection while the real picker is still loading. Keep cache
    # and pixel fixtures on the direct, cold RNA path as a separate control.
    if case in ("drag", "quality"):
        requested = set()
        start = time.perf_counter()
        while p._wait_image_preview(img, requested):
            assert time.perf_counter() - start < 15, img.name
            yield 0.01
        maxima["setup.picker_elapsed"] = round(1000 * (time.perf_counter() - start), 2)
    st.stack_mode = "PASS"
    st.layers.clear()
    start = time.perf_counter()
    assert tuple(img.size) == (6622, 3157)
    maxima["setup.image_size"] = round(1000 * (time.perf_counter() - start), 2)
    for i in range(10):
        layer = st.layers.add()
        layer.enabled = True
        layer.paint = ("IMAGE", "SOLID", "GRADIENT")[i % 3] if i < 9 else "GRADIENT"
        if layer.paint == "IMAGE":
            layer.image = img
            layer.image_x = i * 3
        layer.color_a = (0.95, 0.2, 0.05)
        layer.color_b = (0.05, 0.25, 0.97)
        layer.opacity = 30 if i < 9 else 85
        layer.angle = 30 + i * 3
        layer.scale = 46
    st.layer_index = 9
    layer.offset = (-0.13, 0.0)
    layer.angle = 75
    path = ("picture", "layer:9")
    p._inspect(st, path)
    f.grade.request(sc)
    f.area.tag_redraw()
    maxima["setup.request_elapsed"] = round(1000 * (time.perf_counter() - setup_start), 2)
    yield 0.8
    # The floating inspector can cover the upper gradient handle on Retina.
    # Move the test window without altering image coordinates or measured input.
    if mac and ui.side_box and case != "motion":
        _, bottom, width, height = ui.side_box
        p._place_window(("side_drag",), 8*ui.overlay_scale, bottom, width, height, ui.overlay_scale)
        f.area.tag_redraw()
        yield .45
    if case == "motion":
        try:
            yield from controls(layer, path)
            f.result["ok"] = True
        finally:
            bpy.app.timers.unregister(watch)
        return
    if case == "cache":
        # Run expensive readbacks separately from timed drags.
        install_cache_check(d, sc, ctx, phase)
    clean = case != "pixels"

    results = []
    f.result["gestures"] = results
    now = time.perf_counter
    for key in ["hmiddle", "hend", "hmiddle", "hstart"]:
        start = now()
        while f.grade.busy() or "global_layer" not in d._ready:
            assert now() - start < 15, (key, list(d._ready))
            yield 0.05
        yield 0.35
        pos = f.hit((key,))
        phase[0] = "drag"
        g.test_select(None, ctx, pos)
        prior = (layer.angle, layer.scale, tuple(layer.offset))
        t = now()
        g.invoke(None, ctx, f.event(*pos))
        press = (now() - t) * 1000
        assert ui.press == (key,) and ui.drag_preview, (key, ui.press)
        generation = f.grade._compositing["started"]
        calls = []
        ticks = []
        last = now()
        samples = []
        inputs = {}
        for i in range(120 if clean else 128):
            # Ease in and out, keeping eight independent readback positions.
            t = (i+1)/120
            phase_t = (0.6*t + 0.4*f.ease(t))*120 if i < 120 else i+1
            x = pos[0] + round(86 * np.sin(phase_t * 0.055))
            y = pos[1] + round(55 * np.sin(phase_t * 0.039))
            before = d.draws
            t = now()
            g.modal(None, ctx, f.event(x, y), set())
            calls.append((now() - t) * 1000)
            if i == 120:
                phase[0] = "readback"
            if i >= 120:
                # The draw callback owns the GPU context. Leave the live state untouched.
                original_draw = d.draw
                replayed = []

                def probe(state, cache, *args, **kwargs):
                    import gpu

                    result = original_draw(state, cache, *args, **kwargs)
                    if state is ui.drag_preview and not replayed:
                        try:
                            replay_gradient(d, state, cache, len(results), i - 120, inputs)
                            if i == 127:
                                inputs.clear()
                            replayed.append(True)
                        except Exception as exc:
                            replayed.append(repr(exc))
                        finally:
                            gpu.state.blend_set("ALPHA")
                    return result

                d.draw = probe
            f.area.tag_redraw()
            yield 1/60 if i < 120 else 0.06
            if i >= 120:
                d.draw = original_draw
                assert replayed == [True], replayed
            if d.draws != before and i < 120:
                ticks.append((now() - last) * 1000)
                last = now()
            assert ui.drag_preview
            if i >= 120:
                data = np.array(ui.drag_preview["output"].read(), dtype=np.float32, copy=True)
                assert np.isfinite(data).all()
                np.save(
                    Path(os.environ["CF_FRAMES"]) / f"drag-{len(results)}-{key}-{i - 120}", data
                )
                samples.append(hashlib.sha256(data).hexdigest())
                del data
        assert f.grade._compositing["started"] == generation
        assert (layer.angle, layer.scale, tuple(layer.offset)) != prior
        if not clean:
            assert len(set(samples)) > 3, (key, samples)
        t = now()
        phase[0] = "settling"
        g.exit(None, ctx, False)
        release = 1000 * (now() - t)
        yield 0.04
        while f.grade.busy() or ui.drag_preview:
            assert now() - t < 15, (
                key,
                f.grade._compositing,
                f.grade._settle,
                bool(ui.drag_preview),
                bpy.app.is_job_running("COMPOSITE"),
            )
            yield 0.02
        assert ticks, "No live preview updates"
        r = {
            "key": key,
            "intervals_ms": ticks,
            "draws": len(ticks),
            "worst": round(max(ticks), 3),
            "over33": sum(t > 33 for t in ticks),
            "press": round(press, 3),
            "slowest_input": round(max(calls), 3),
            "release": round(release, 3),
            "settled": round(1000 * (now() - t)),
            "samples": samples,
        }
        results.append(r)
        phase[0] = "between"
    bpy.app.timers.unregister(watch)
    # NumPy's first percentile call can load modules on Blender's UI thread.
    # Report the same samples after all gestures, including the cost of analysis.
    start = now()
    for r in results:
        r["p95"] = round(float(np.percentile(r["intervals_ms"], 95)), 3)
        print("DRAG", r["key"], r["draws"], r["p95"], r["worst"], flush=True)
    maxima["report.statistics"] = round(1000 * (now() - start), 2)
    if case == "cache":
        assert len(f.result["cache_parity"]) >= 3, f.result["cache_parity"]
        assert len(f.result["crop_parity"]) >= 3, f.result["crop_parity"]
        assert not counters.get("between._local_from_global"), counters
        assert not counters.get("between._stationary_atlas"), counters
        assert not counters.get("setup.rebuild"), counters
    f.result["timer"] = {
        k: {
            "n": len(v),
            "worst": round(max(v), 2),
            "over33": sum(t > 33 for t in v),
            "over100": sum(t > 100 for t in v),
        }
        for k, v in heartbeat.items()
    }
    f.result["ok"] = True


if case in ("drag", "pixels", "quality", "motion", "cache"):
    f.steps = stress()
elif case != "tabs":
    runpy.run_path(str(tests / os.environ["CF_SCRIPT"]))


def settled():
    timeout = time.monotonic() + 30
    yield .18
    while f.grade.busy() or f.ops.reading:
        assert time.monotonic() < timeout, "Lighting commit timed out"
        yield .025


def light_gesture():
    """Drive the same Edit Lighting control before layers, transforms and UV."""
    yield from settled()
    p, ui, scene, settings = f.p, f.p.ui, f.scene, f.settings
    session = f.ops.lighting_for(scene)
    assert session is not None, (case, "No Cycles light passes", settings.status)
    f.area.spaces.active.image = f.ops.viewer_image()
    saved = ui.tab, settings.index, ui.list_top, ui.no_active
    ui.folded = ui.no_active = False
    f.area.tag_redraw()
    yield .45
    if ui.tab != "mask":
        f.click(("tab", 1))
        yield .45
    index = max((i for i, it in enumerate(settings.items) if it.enabled),
                key=lambda i: settings.items[i].pixels * max(session.influence[i].values()))
    item = settings.items[index]
    importance = session.influence[index]
    key = max(importance, key=importance.get)
    assert importance[key] > 0., importance
    target = settings.layer, item.name
    # The outer card can still be scrolled to a section after the render.
    # Position both scroll views before targeting an actual object row.
    ui.reveal = None
    ui.scroll = 0.
    ui.list_top = max(0, index-1)
    f.area.tag_redraw()
    yield .45
    f.click(("mask", index))
    yield .4
    f.click(("advanced", *target))
    yield .65
    slider = ("slider", "light", *target, "light_" + key)
    q = f.hit(slider)
    source = f.ops.viewer_image()
    before = np.empty(len(source.pixels), np.float32)
    source.pixels.foreach_get(before)
    generation = f.grade._compositing["started"]
    draws = p.drag_preview.draws
    f.g.invoke(None, f.ctx, f.event(*q))
    assert ui.drag_preview and ui.drag_preview.get("adjustment") == "light"
    # Finish away from neutral and keep this edit during the entire case.
    yield from f.glide(q, 45, 0, 60)
    yield from f.glide((q[0]+45, q[1]), -81, 0, 90)
    frames = p.drag_preview.draws-draws
    assert frames >= 90 and generation == f.grade._compositing["started"], (frames, generation)
    f.g.exit(None, f.ctx, False)
    yield from settled()
    edits = f.grade.light_edits(settings)
    assert edits and any(i == index and k == key for i, k, _ in edits)
    after = np.empty_like(before)
    f.ops.viewer_image().pixels.foreach_get(after)
    assert np.array_equal(before[3::4], after[3::4])
    affected = np.any(before.reshape(-1,4) != after.reshape(-1,4), axis=1)
    changed = int(affected.sum())
    assert changed, "Light control did not change the Viewer"
    mask, (ys, xs) = session.masks[index]
    # Blender pixels are bottom up. Check both the crop and holes in the mask.
    inside = affected.reshape(session.mixer.base.shape[:2])[::-1][ys, xs]
    outside = changed - int(np.count_nonzero(inside & (mask > 0)))
    assert not outside, (case, "Lighting escaped the mask", outside)
    del before, after, affected, inside
    f.result["light_stack"] = dict(target=item.name, key=key, draws=frames, changed=changed,
                                    gain=getattr(item,"light_"+key), active=True, previews=0,
                                    outside=outside, alpha_exact=True)
    print("LIGHT ACTIVE", case, f.result["light_stack"], flush=True)
    f.click(("close_advanced",))
    yield .25
    ui.tab, settings.index, ui.list_top, ui.no_active = saved
    ui.scroll = 0.
    f.area.tag_redraw()
    yield .45
    return edits


# Capture after timed work, never inside a drag or between timed samples.
def instrument(steps):
    edits = None
    last_state = None
    try:
        for pause in steps:
            yield pause
            # Advanced performs its own multi-pass sweep. The render case
            # intentionally invalidates the first result before recovering.
            if case in {"advanced", "render"}:
                continue
            if edits is None:
                if f.ops.read_count:
                    edits = yield from light_gesture()
                continue
            state = getattr(f.p.ui, "drag_preview", None)
            if not state or "released" in state:
                last_state = None
                continue
            if state.get("raw_input"):
                assert state.get("light_edits") == edits, (case, "Stale replay lighting")
                if state.get("shown") is not None:
                    assert state.get("light_uploaded") == edits, (case, "Unlit GPU input")
            elif id(state) != last_state:
                prefix = f.ops.display_prefix
                assert prefix and prefix[0] == f.ops._prefix_signature(f.ctx.scene), "Unlit display input"
            if id(state) != last_state:
                f.result["light_stack"]["previews"] += 1
                last_state = id(state)
        if case == "render":
            # Use only the successful render following the cancel callback.
            edits = yield from light_gesture()
        if case == "feedback":
            assert edits and f.result["reset"] and not f.grade.light_edits(f.ctx.scene.crypto_color)
            f.result["light_stack"]["reset_exact"] = True
        elif case != "advanced":
            # Undo/redo can replace the original scene RNA object.
            scene = f.ctx.scene
            assert edits and f.grade.light_edits(scene.crypto_color) == edits, (case, "Light edit lost")
            assert f.grade.tree_of(scene).get("cf_light_stack"), (case, "Missing compositor light branch")
            if case in {"drag", "quality", "pixels", "cache", "uv", "layers"}:
                assert f.result["light_stack"]["previews"], (case, "No lit replay checked")
    finally:
        try:
            bpy.ops.screen.screenshot(filepath=str(output.with_suffix(".png")))
        except (OSError, RuntimeError) as exc:
            f.result["capture_error"] = str(exc)


if os.environ.get("CF_TEST_INTERACTIVE") != "1":
    f.steps = instrument(f.steps)
