"""Blender entry point for the Windows regression runner. One fresh process per case."""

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

dll = ct.create_unicode_buffer(32768)
ct.windll.kernel32.GetModuleFileNameW(ct.c_void_p(f.p.native.lib._handle), dll, len(dll))
assert Path(dll.value).samefile(root / "cf310.dll")
assert not bpy.context.preferences.view.show_splash
prefs = bpy.context.preferences.addons["cycles"].preferences
prefs.compute_device_type = "OPTIX"
prefs.refresh_devices()
for device in prefs.devices:
    device.use = device.type == "OPTIX" and "5080" in device.name
assert any(device.use for device in prefs.devices), "OptiX RTX 5080 unavailable"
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
            if os.environ["CF_VARIANT"] == "gnu" and not shared.exists():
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
    dll=hashlib.sha256(Path(dll.value).read_bytes()).hexdigest(),
    blender=bpy.app.version_string,
    devices=[d.name for d in prefs.devices if d.use],
    splash=False,
)


def replay_gradient(d, state, cache, index, sample):
    """Redraw in a separate framebuffer with the first GNU Viewer's exact pixels."""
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
        if os.environ["CF_VARIANT"] == "gnu":
            np.save(path, base)
            np.save(under_path, under)
        reference = np.load(path, allow_pickle=False)
        assert base.shape == reference.shape
        trace["viewer_changed"] = int(np.count_nonzero(np.any(base != reference, axis=2)))
        trace["viewer_max"] = float(np.max(np.abs(base - reference)))
        trace["under"] = hashlib.sha256(under).hexdigest()
        trace["operations"] = hashlib.sha256(read(state["operations_tex"])).hexdigest()
    else:
        reference = np.load(path, allow_pickle=False)
    trace["controls"].append(
        hashlib.sha256(
            repr(
                (state["current"], state["origin"], state["ramp"], state["original_ramp"])
            ).encode()
        ).hexdigest()
    )
    base_tex = d._texture(reference)
    for mode in ("replay", "fixed_under"):
        clone = state.copy()
        for field in ("shown", "calibrated", "correction_tex", "raw_previous_tex"):
            clone.pop(field, None)
        clone["base_tex"] = base_tex
        if mode == "fixed_under":
            fixed = np.load(under_path, allow_pickle=False)
            assert fixed.shape == (state["under_tex"].height, state["under_tex"].width, 4)
            clone["under_tex"] = d._texture(fixed)
            assert (
                hashlib.sha256(read(clone["under_tex"])).digest() == hashlib.sha256(fixed).digest()
            )
        tex = state["output"]
        clone["output"] = gpu.types.GPUTexture((tex.width, tex.height), format="RGBA32F")
        clone["fb"] = gpu.types.GPUFrameBuffer(color_slots=(clone["output"],))
        d._render(clone, cache, warm=True)
        pixels = read(clone["output"])
        assert np.isfinite(pixels).all()
        trace[mode].append(hashlib.sha256(pixels).hexdigest())


def stress():
    bpy, sc, st, p, ctx, g = f.bpy, f.scene, f.settings, f.p, f.ctx, f.g
    ui = p.ui
    d = p.drag_preview
    ctx.view_layer.use_pass_uv = True
    ctx.view_layer.update_render_passes()
    bpy.ops.render.render()
    f.area.spaces.active.image = bpy.data.images["Render Result"]
    limit = time.monotonic() + 40
    while not f.ops.read_count or f.grade.busy():
        assert time.monotonic() < limit
        yield 0.04
    f.area.spaces.active.image = f.ops.viewer_image()
    phase = ["setup"]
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
    clean = case == "drag"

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
        for i in range(120 if clean else 128):
            x = pos[0] + round(86 * np.sin((i + 1) * 0.107))
            y = pos[1] + round(55 * np.sin((i + 1) * 0.073))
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
                            replay_gradient(d, state, cache, len(results), i - 120)
                            replayed.append(True)
                        except Exception as exc:
                            replayed.append(repr(exc))
                        finally:
                            gpu.state.blend_set("ALPHA")
                    return result

                d.draw = probe
            f.area.tag_redraw()
            yield 0.007 if i < 120 else 0.06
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
            assert now() - t < 15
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


if case in ("drag", "pixels"):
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
