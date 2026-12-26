"""Run with isolated GUI Blender --factory-startup --python-exit-code 1 --python this_file."""
import importlib
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

import bpy
import numpy as np

bpy.context.preferences.view.show_splash = False
root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root.parent))
preview = importlib.import_module(root.name + ".light_preview")
drag = importlib.import_module(root.name + ".drag_preview")
light = importlib.import_module(root.name + ".light_mix")


def check_edges():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from blender_selection_edges import edge_samples
    alpha, albedo, rule, delta = edge_samples()
    one = np.ones_like(alpha)
    passes = dict.fromkeys(light.REQUIRED, (one,) * 3)
    passes["Diffuse Color"] = tuple(albedo.transpose(2, 0, 1))
    mixer = light.Mixer(SimpleNamespace(combined=(one, one, one, alpha), passes=passes))
    mask = one.copy()
    mask[0, -1] = .5
    session = SimpleNamespace(mixer=mixer, masks=[(mask, (slice(0, 1), slice(0, 8)))])
    state = dict(light_base_tex=drag._texture(mixer.base.copy()), size=(8, 1), offset=(0, 0))
    edit = (0, "selection", ((1.,) * 3, (0.,) * 3, (rule,)))
    result = preview.mix(state, {}, session, (edit,))
    pixels = np.array(result.read(), dtype=np.float32).reshape(mixer.base.shape)
    expected = mixer.base.copy()
    expected[..., :3] += delta
    np.testing.assert_array_equal(pixels[..., 3], alpha)
    np.testing.assert_allclose(pixels, expected, atol=2.e-7, rtol=0.)


def check():
    check_edges()
    # Build top-down EXR inputs with varying coverage, illumination and alpha.
    y, x = np.indices((7, 9), dtype=np.float32)
    one = np.ones_like(x)
    alpha = (x+y)/16
    alpha[3, 5:8] = (0., 1.e-7, 1.)
    straight = np.stack((x*.08, y*.04, 0.*one), axis=-1)
    a = straight*alpha[..., None]
    # Exercise invalid-alpha suppression even with nonzero residual albedo.
    a[3, 5:7] = (.32, .12, 0.)
    albedo = tuple(a.transpose(2, 0, 1))
    direct = (.5*one, x*.2, 1.5*one)
    indirect = (y*.1, .6*one, .3*one)
    passes = dict.fromkeys(light.REQUIRED, (one, one, one))
    passes.update(zip(preview.SELECTION_PLANES, (albedo, direct, indirect)))
    mixer = light.Mixer(SimpleNamespace(combined=(x*.1, y*.1, one, alpha), passes=passes))
    weight = ((x+2*y)%5)*.25
    bounds = slice(2, 6), slice(3, 8)
    session = SimpleNamespace(mixer=mixer, masks=[(weight[bounds], bounds)])
    crop = slice(2, 6), slice(2, 7)
    base = mixer.base[crop]
    state = dict(light_base_tex=drag._texture(base), size=(9, 7), offset=(2, 2))
    cache = {}
    for key in (*preview.SELECTION_PLANES, "emission"):
        preview.warm(state, cache, session, 0, key)
    assert cache["light_inputs"]["used"] == 4*3*(4*16+4)
    source = (.32, .12, 0.)
    first = (source, (.01, .3, .7), .04, .2, .8)
    second = ((.24, .12, 0.), (.6, .05, .2), .02, .25, .6)
    dg, ig = (1., .25, 2.), (.2, .5, .7)
    gain = (.03, -.05, .12)
    coverage = np.zeros_like(x)
    coverage[bounds] = weight[bounds]
    lighting = np.stack(direct, axis=-1)*dg + np.stack(indirect, axis=-1)*ig
    with patch.object(drag, "_texture", side_effect=AssertionError("unexpected upload")):
        for rules in ((first,), (first, second), (second, first)*4, (second,)):
            edits = ((0, "emission", gain), (0, "selection", (dg, ig, rules)))
            result = preview.mix(state, cache, session, edits)
            assert preview.mix(state, cache, session, edits) is result
            pixels = np.array(result.read(), dtype=np.float32).reshape(base.shape)
            delta = np.zeros_like(a, dtype=np.float64)
            for s, t, tol, soft, amount in rules:
                distance = np.linalg.norm(np.sqrt(straight)-np.sqrt(s), axis=-1)
                w = np.clip((tol+soft-distance)/soft, 0, 1)[..., None]*amount
                w[alpha <= 1.e-6] = 0.
                scale = a.max(axis=-1, keepdims=True)/max(.001, *s)
                delta += w*(np.maximum(-a, (np.array(t)-s)*scale)-delta)
            expected = base.copy()
            expected[..., :3] += ((gain+delta*lighting)*coverage[..., None])[::-1][crop]
            np.testing.assert_array_equal(pixels[..., 3], base[..., 3])
            np.testing.assert_allclose(pixels, expected, atol=2e-6, rtol=0.)
    assert preview.mix(state, cache, session, ()) is state["light_base_tex"]
    # Alternate updates, removals and changed prefixes across both ping-pong
    # targets. A cold draw must match every texel, including outside both masks.
    second_bounds = slice(1, 5), slice(1, 5)
    session.masks.append((weight[second_bounds], second_bounds))
    a = (0, "emission", gain)
    b = (1, "diffuse_direct", (-.5, .25, 3.))
    c = (0, "selection", (dg, ig, (first,)))
    d = (0, "glossy_indirect", (.25, 2., .1))
    for edits in ((a,), (d,), (b,), (a, b), (a, c), (a, d), (b, d), (b, a), (b,),
                  (b, a, c), (b, a, d), (b, c, d), (b, c, a), (d,), (c,)):
        live = preview.mix(state, cache, session, edits)
        cold = {k: state[k] for k in ("light_base_tex", "size", "offset")}
        reference = preview.mix(cold, cache, session, edits)
        assert memoryview(live.read()).tobytes() == memoryview(reference.read()).tobytes(), edits
    print("Selection GPU crop, alpha, illumination, ordered rules and cache passed", flush=True)


if __name__ == "__main__":
    check()
    bpy.ops.wm.quit_blender()
