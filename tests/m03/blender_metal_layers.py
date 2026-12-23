"""Private DPD scene. Factory GUI, blender_rapid_tabs arguments, RGBA reads only."""
import math
from pathlib import Path
import sys
import time

import gpu
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "m02"))
import blender_rapid_tabs as f

p, s, scene, grade = f.p, f.settings, f.scene, f.grade
clock = time.perf_counter


def settle():
    start = clock()
    while grade.busy() or not f.ops.read_count or clock() - start < .65:
        assert clock() - start < 45, (grade._compositing, s.status)
        yield .015


def viewer():
    im = f.ops.viewer_image()
    data = np.empty((im.size[1], im.size[0], 4), np.float32)
    im.pixels.foreach_get(data.ravel())
    return data


def move(path, prop, bg):
    ui = p.ui
    item = p._owner(s, path)
    scene.ccb_preview.enabled = bg != "OFF"
    if bg != "OFF":
        scene.ccb_preview.paint = bg
    ui.tab = "layers" if path[0] == "mask" else "picture"
    if path[0] == "mask":
        s.index = path[1]
    owner = p._owner(s, path[:-1])
    owner.layer_index = int(path[-1][6:])
    ui.edit = path if item.paint == "GRADIENT" else None
    ui.image_move = path if item.paint == "IMAGE" else None
    ui.inspector = None
    ui.folded = False
    p._focus_preview(ui)
    f.area.tag_redraw()
    yield from settle()
    before = viewer()
    handle = prop in ("hmiddle", "hend", "hstop")
    key = (prop,) if handle else ("slider", *path, prop)
    ui.press = key
    if handle:
        ui.press_value = (item.angle, item.scale, tuple(item.offset))
        p._begin_drag_preview(f.ctx, s, item)
    else:
        p._begin_fill_control(f.ctx, s, key)
    state = ui.drag_preview
    assert state, (path, prop, list(p.drag_preview._ready))
    prepared = state.get("prepared", False)
    old = None if handle else getattr(item, prop)
    jobs = grade._compositing["started"]
    last = p.drag_preview.draws
    ticks = []
    start = clock()
    for j in range(100):
        wave = math.sin(j * .14)
        if prop == "hstop":
            p._move_stop(item, "color_a", .28 + .24 * wave)
        elif handle:
            l, b, r, t = owner.bbox
            target = (1000*(l+r) + 700*(r-l)*wave, 1000*(b+t) + 650*(t-b)*math.cos(j*.14))
            p._move_handle(f.ctx, s, prop, *p._to_region(f.ctx, target), False)
        else:
            value = {"image_x": 18*wave, "image_y": 17*wave, "image_rotation": 70*wave,
                     "image_scale": 105+40*wave, "opacity": 50+38*wave}[prop]
            p._set_fill_value(s, path, item, prop, value)
        f.area.tag_redraw()
        yield .005
        if last != p.drag_preview.draws:
            ticks.append(clock())
            last = p.drag_preview.draws
        assert ui.drag_preview is state and ui.hits and ui.box, prop
    duration = clock()-start
    assert len(ticks) > 1 and grade._compositing["started"] == jobs, prop
    yield .08
    output = state["output"]
    image = np.array(output.read(), dtype=np.float32, copy=True).reshape(output.height, output.width, 4)
    x, y = state["offset"]
    ui.press = None
    release = clock()
    p.drag_preview.finish(scene, ui)
    yield .02
    while grade.busy():
        assert clock()-release < 30
        yield .005
    elapsed = clock()-release
    settled = viewer()
    delta = np.abs(settled[y:y+output.height, x:x+output.width] - image)
    change = float(np.abs(before-settled).max())
    assert np.isfinite(delta).all()
    record = dict(hz=round(len(ticks)/duration, 2), p95_ms=round(float(np.percentile(np.diff(ticks)*1000,95)),2),
                  prepared=bool(prepared), settle_ms=round(elapsed*1000,2), max_error=float(delta.max()),
                  mean_error=float(delta.mean()), max_change=change)
    label = f"{bg} {item.paint} {prop}"
    f.result[label] = record
    print("LAYER", label, record, flush=True)
    if not handle:
        setattr(item, prop, old)
    ui.edit = ui.image_move = None
    f.area.tag_redraw()
    yield from settle()


def exercise():
    assert gpu.platform.backend_type_get() == "METAL"
    scene.cycles.device = "CPU"
    f.bpy.ops.render.render()
    yield from settle()
    f.area.spaces.active.image = f.ops.viewer_image()
    f.area.spaces.active.show_gizmo = True
    paths = {}
    for i, item in enumerate(s.items):
        for j, layer in enumerate(item.layers):
            if item.enabled and layer.enabled and layer.opacity and (layer.paint != "IMAGE" or layer.image):
                paths.setdefault(layer.paint, ("mask", i, f"layer:{j}"))
    print("ACTIVE", paths, flush=True)
    uv, gradient = paths["IMAGE"], paths["GRADIENT"]
    bg = scene.ccb_preview
    bg.image = p._owner(s, uv).image
    for prop, overlay in (("hend","OFF"), ("hmiddle","SOLID"), ("hstop","GRADIENT"), ("opacity","IMAGE")):
        yield from move(gradient, prop, overlay)
    for prop, overlay in (("image_x","OFF"), ("image_y","SOLID"), ("image_scale","GRADIENT"),
                          ("image_rotation","IMAGE"), ("opacity","OFF")):
        yield from move(uv, prop, overlay)
    for base in (("mask", gradient[1]), ("picture",)):
        p.ui.layer_base = base
        owner = p._owner(s, base)
        n = len(owner.layers)
        assert f.bpy.ops.crypto_color.choose(value="SOLID", add=True) == {"FINISHED"}
        assert len(owner.layers)==n+1 and owner.layers[n].paint=="SOLID"
        owner.layers[n].color_a = (.18, .62, .37)
        yield from settle()
        yield from move((*base, f"layer:{n}"), "opacity", "GRADIENT" if base[0]=="mask" else "IMAGE")
    f.result["ok"] = True


f.steps = exercise()
