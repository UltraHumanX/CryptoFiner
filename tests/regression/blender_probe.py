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
f.scene.cycles.device = "GPU"
f.scene.cycles.seed = 42
f.scene.cycles.use_animated_seed = False
if case in ("pixels", "uv", "layers"):
    # Freeze the multilayer input before decoding. Independent Cycles runs can
    # differ even at a fixed seed. Keep live compositing and exports enabled.
    shared = scene.parent / (case + "-reference.exr")
    f.scene.cycles.device = "CPU"
    f.scene.render.threads_mode = "FIXED"
    f.scene.render.threads = 12
    save_render = f.ops._save_render

    def freeze_render(image, scene, path, kind, *args, **kwargs):
        result = save_render(image, scene, path, kind, *args, **kwargs)
        if kind == "EXR" and Path(path).name == "render.exr":
            if os.environ["CF_VARIANT"] != "repeat" and not shared.exists():
                shutil.copyfile(path, shared)
            else:
                shutil.copyfile(shared, path)
        return result

    f.ops._save_render = freeze_render
    store_masks = f.ops._store_mask_map

    def capture_input(masks, scene=None, owners=None, combined=None, display=None):
        if masks and combined is not None and "input_sha256" not in f.result:
            f.result["input_sha256"] = hashlib.sha256(np.ascontiguousarray(combined)).hexdigest()
        return store_masks(masks, scene, owners, combined, display)

    f.ops._store_mask_map = capture_input
f.result.update(
    renderer=f.scene.cycles.device,
    dll=hashlib.sha256(library.read_bytes()).hexdigest(),
    blender=bpy.app.version_string,
    devices=[d.name for d in prefs.devices if d.use],
    splash=False,
)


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

    def profile(name):
        original = getattr(d, name)

        def measure(*args, **kwargs):
            started = time.perf_counter()
            try:
                return original(*args, **kwargs)
            finally:
                label = phase[0] + "." + name
                maxima[label] = max(
                    maxima.get(label, 0), round(1000 * (time.perf_counter() - started), 2)
                )

        setattr(d, name, measure)

    for name in (
        "warmup",
        "_viewer_pixels",
        "_viewer_texture",
        "_stationary_atlas",
        "_upload",
        "_render",
        "finish",
    ):
        profile(name)
    heartbeat = {}
    clock = [time.perf_counter()]

    def watch():
        tick = time.perf_counter()
        heartbeat.setdefault(phase[0], []).append(1000 * (tick - clock[0]))
        clock[0] = tick
        return 0.007

    bpy.app.timers.register(watch)
    ui.tab = "picture"
    ui.open["gradients"] = True
    bpy.ops.image.view_all(fit_view=True)
    ui.folded = ui.no_active = False
    st.stack_mode = "PASS"
    st.layers.clear()
    img = next(
        n.image
        for n in bpy.data.materials["robo-eyes"].node_tree.nodes
        if n.type == "TEX_IMAGE" and n.image
    )
    assert tuple(img.size) == (6622, 3157)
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
    yield 0.8
    if case == "motion":
        try:
            yield from controls(layer, path)
            f.result["ok"] = True
        finally:
            bpy.app.timers.unregister(watch)
        return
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
            "p95": round(float(np.percentile(ticks, 95)), 3),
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
        print("DRAG", key, len(ticks), r["p95"], r["worst"], flush=True)
    bpy.app.timers.unregister(watch)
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


if case in ("drag", "pixels", "quality", "motion"):
    f.steps = stress()
elif case != "tabs":
    runpy.run_path(str(tests / os.environ["CF_SCRIPT"]))


# Capture after timed work, never inside a drag or between timed samples.
def instrument(steps):
    try:
        yield from steps
    finally:
        try:
            bpy.ops.screen.screenshot(filepath=str(output.with_suffix(".png")))
        except (OSError, RuntimeError) as exc:
            f.result["capture_error"] = str(exc)


f.steps = instrument(f.steps)
