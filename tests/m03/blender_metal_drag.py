"""Run with blender_rapid_tabs arguments and a private default cube scene."""
from pathlib import Path
import sys
import time

import gpu
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "m02"))
import blender_rapid_tabs as f


def exercise():
    assert gpu.platform.backend_type_get() == "METAL"
    scene, p = f.scene, f.p
    f.area.spaces.active.show_gizmo = True
    scene.render.resolution_x, scene.render.resolution_y = 640, 480
    scene.render.resolution_percentage = 100
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 1
    scene.cycles.use_denoising = False
    f.ops.enable_required(f.ctx)
    f.grade.enter(scene)
    f.bpy.ops.render.render()
    deadline = time.monotonic() + 30
    while not f.ops.read_count or f.grade.busy():
        assert time.monotonic() < deadline, f.settings.status
        yield .05
    f.area.spaces.active.image = f.ops.viewer_image()
    p.ui.tab = "picture"
    p.ui.folded = False
    p.ui.open.update(light=True, levels=False, gradients=False)
    p._focus_preview(p.ui)
    f.area.tag_redraw()
    yield 1.5
    for prop in ("g_exposure", "g_temperature", "g_saturation", "exposure"):
        if prop == "exposure":
            f.click(("tab", 1))
            yield .8
            key = ("slider", "mask", f.settings.index, prop)
        else:
            key = ("slider", "picture", prop)
        x, y = f.hit(key, .55)
        f.g.invoke(None, f.ctx, f.event(x, y))
        preview = p.ui.drag_preview
        assert preview and preview["raw_input"], prop
        samples = []
        for dx in (-25, 15, 40, -10):
            generation = p.ui.anim.generation
            f.g.modal(None, f.ctx, f.event(x + dx, y), set())
            yield .2
            assert p.ui.anim.generation > generation and p.ui.box and f.hit(key), prop
            assert p.ui.drag_preview is preview and preview["shown"][-1] == preview["raw_revision"]
            samples.append(np.array(preview["output"].read(), dtype=np.float32, copy=True))
        delta = float(np.abs(samples[0] - samples[1]).max())
        assert np.isfinite(delta) and delta > 0, (prop, delta)
        f.result[prop] = delta
        f.g.exit(None, f.ctx, False)
        yield 1.
    f.result["ok"] = True


f.steps = exercise()
