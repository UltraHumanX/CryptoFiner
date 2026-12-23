"""Disposable UI Blender process, -- <addon> <private-scene> <output.json>.

Measure warm full-frame redraws including a one-pixel synchronization read.
Only the experimental shader changes. No edits to the installed add-on.
"""
import hashlib
from pathlib import Path
import sys
import time

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "m02"))
import blender_rapid_tabs as f

d = f.p.drag_preview


def baseline(source):
    """Reconstruct the ordered two-scan shader from 245fe26."""
    start=source.index("    // Keep the first two contributions")
    loop=source.index("    for(int i=1;i<count;++i){",start)
    save=source.index("        if(hits<2)",loop)
    grade=source.index("        c*=mix(1.",save)
    second=source.index("#ifdef CF_TILE_SCAN",grade)
    skip=source.index("            if(m==0.)continue;",second)
    return (source[:start]+source[loop:save].replace("#endif\n","")+source[grade:second]+
            "        for(int i=1;i<count;++i){\n            float m=rawMask(pixel,i);\n"+
            source[skip:])


def split_tiles(values):
    """Split existing mask rectangles in X, preserving every source sample."""
    columns=[values[:,0].copy()]
    for i in range(1,values.shape[1]):
        original=values[:,i]
        width=int(original[9,0])
        n=100//(values.shape[1]-1)+int(i<=100%(values.shape[1]-1))
        for j in range(n):
            column=original.copy()
            start,end=width*j//n,width*(j+1)//n
            column[8,[0,2]]+=start
            column[9,0]=end-start
            columns.append(column)
    assert len(columns)==101
    return np.stack(columns,axis=1)


def programs(state):
    raw = f.addon.raw_preview
    original = raw.SOURCE
    key = ("drag_raw", False, state["colorspace"])
    result = {}
    try:
        for name, source in (("current", baseline(original)), ("reuse", original)):
            raw.SOURCE = source
            result[name] = {key: d._shader(False, False, state["colorspace"], indexed=False)}
    finally:
        raw.SOURCE = original
    return result


def redraw(state, cache, repeats):
    start = time.perf_counter()
    for _ in range(repeats):
        state.pop("shown", None)
        d._render(state, cache, warm=True)
    with state["fb"].bind():
        state["fb"].read_color(0, 0, 1, 1, 4, 0, "FLOAT")
    return (time.perf_counter() - start) * 1000 / repeats


def compare(state, caches, case):
    reference = None
    for name, cache in caches.items():
        redraw(state, cache, 1)
        pixels = np.array(state["output"].read(), dtype=np.float32, copy=True)
        assert pixels.size == 2000**2 * 4 and np.isfinite(pixels).all()
        bits = pixels.view(np.uint32)
        case[name + "_sha256"] = hashlib.sha256(bits.tobytes()).hexdigest()
        if reference is None:
            reference = bits
        else:
            case["changed_channels"] = int(np.count_nonzero(reference != bits))
            assert case["changed_channels"] == 0, case


def exercise():
    prefs = f.ctx.preferences.addons["cycles"].preferences
    prefs.compute_device_type = "OPTIX"
    prefs.refresh_devices()
    for device in prefs.devices:
        device.use = device.type == "OPTIX" and "RTX 5080" in device.name
    assert any(device.use for device in prefs.devices)
    f.scene.cycles.device = "GPU"
    assert f.bpy.ops.render.render() == {"FINISHED"}
    deadline = time.perf_counter() + 150
    while not f.ops.read_count or f.grade.busy():
        assert time.perf_counter() < deadline
        yield .05
    f.area.spaces.active.image = f.ops.viewer_image()
    ui = f.p.ui
    ui.tab = "picture"
    ui.folded = False
    ui.open.update(light=True, gradients=False, levels=False)
    f.p._focus_preview(ui)
    f.area.tag_redraw()
    yield 1.5
    state = d._ready["global"][1].copy()
    assert "uv" not in state and "raw_previous_tex" in state
    assert (state["output"].width, state["output"].height) == (2000, 2000)
    state["current"] = state["origin"]
    d._allocate_replay(state)
    caches = programs(state)
    viewer=d._viewer_pixels(f.scene,f.ops.viewer_image())
    wide=dict(state,base_tex=d._texture(viewer),
              weight_tex=d._texture(np.ones(viewer.shape[:2],np.float32),"R32F"))
    values = state["raw_values"].copy()
    count = values.shape[1] - 1
    assert count >= 3
    f.result.update(objects=count, cases=[], draws_per_batch=8)
    values[0, 0, 0] *= 1.125
    values[0, 1:, 0] *= np.linspace(.9, 1.2, count)
    values[0, 1:, 1] = np.linspace(.8, 1.3, count)
    values[0, 1:, 2:] = (12., -7.)
    for mode in ("linear", "tone", "two_hits", "overflow", "split100"):
        params = values.copy()
        params[0, 0, 3] = float(mode != "linear")
        if mode == "split100":
            params=split_tiles(params)
        if mode in ("two_hits", "overflow"):
            # Duplicate a populated tile without changing the actual atlas.
            n = 2 if mode == "two_hits" else 3
            rects = params[8:10, 1:]
            largest = np.argmax(np.prod(rects[1, :, :2], axis=1))
            assert np.prod(rects[1, largest, :2]) > 0
            rects[:, :n] = rects[:, largest:largest+1].copy()
            rects[1, n:, :2] = 0
        state["raw_values"] = params
        state["raw_revision"] += 1
        case = dict(mode=mode, ms={name: [] for name in caches})
        f.result["cases"].append(case)
        compare(state, caches, case)
        wide.update(raw_revision=state["raw_revision"],raw_values=params)
        redraw(wide,caches["current"],1)
        full=np.asarray(wide["output"].read(),dtype=np.float32)
        case["full_sha256"]=hashlib.sha256(full.tobytes()).hexdigest()
        assert case["full_sha256"]==case["current_sha256"]
        del full
        for name in caches:
            redraw(state, caches[name], 8)
        for name in ("current", "reuse", "reuse", "current") * 5:
            case["ms"][name].append(redraw(state, caches[name], 8))
        case["median_ms"] = {k: float(np.median(v)) for k, v in case["ms"].items()}
        print(mode, case["median_ms"], flush=True)
    assert f.result["cases"][0]["current_sha256"] != f.result["cases"][1]["current_sha256"]
    assert f.result["cases"][1]["current_sha256"]==f.result["cases"][-1]["current_sha256"]
    f.result["ok"] = True


f.steps = exercise()
