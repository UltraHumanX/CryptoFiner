"""Seeded native benchmarks with byte comparisons before timing."""

import ctypes as ct
import hashlib
import json
import math
import statistics
import sys
import time
from pathlib import Path

import numpy as np

D = Path(sys.argv[1])
root = D / ("metal-arm64" if sys.platform == "darwin" else "msvc-lto") / "cfprobe"
sys.path.insert(0, str(root))
import native

lib = native.lib
if sys.platform == "darwin":
    assert Path(lib._name).samefile(root / "cf310.dylib")
else:
    buf = ct.create_unicode_buffer(32768)
    ct.windll.kernel32.GetModuleFileNameW(ct.c_void_p(lib._handle), buf, len(buf))
    assert Path(buf.value).samefile(root / "cf310.dll")
expected = json.loads(Path(__file__).with_name("reference.json").read_text())
rng = np.random.default_rng(840)
W = 2048
N = W * W
f = np.float32
p = lambda a: a.ctypes.data
rgba = rng.random((N, 4), dtype=f)
rgba[:8, 0] = [np.nan, np.inf, -np.inf, 0, 0.005, 0.995, 1.0, 1.5]
dst = np.zeros(N * 4, np.uint16)
mask = rng.random(N, dtype=f)
best = np.zeros(N, f)
owner = np.zeros(N, np.uint8)
byte = rng.integers(0, 256, N * 4, np.uint8)
raw = rng.random((512**2, 4), dtype=f)
rgb = rng.random(raw.shape, dtype=f)
six = np.zeros(6, f)
keys = np.arange(1, 10, dtype=np.uint32)
planes = np.zeros((9, N), f)
ptrs = np.array([p(v) for v in planes], np.uintp)
box = np.zeros((9, 4), np.uintp)
ids = rng.integers(0, 10, (W, W // 32), np.uint32).repeat(32, axis=1)


def clear():
    planes.fill(0)
    box[:] = [W, 0, W, 0]


def own():
    best.fill(0.4)
    owner.fill(0)


def roiinit():
    planes.fill(0)
    box[:] = [0, W, 0, W]


def quantinit():
    dst.fill(0)


def same():
    pass


args = (p(ids), p(mask), N, W, p(keys), p(ptrs), p(box), 9)
noise = rng.integers(0, 10, N, np.uint32)
empty = np.zeros(N, f)
noisy_args = (p(noise), p(mask), *args[2:])
empty_args = (p(noise), p(empty), *args[2:])
tests = [
    ("undo", quantinit, lambda l: l.undo(p(byte), p(dst), 4 * N), [dst]),
    ("quant8", quantinit, lambda l: l.quant(p(rgba), p(dst), 4 * N, 8), [dst]),
    ("quant16", quantinit, lambda l: l.quant(p(rgba), p(dst), 4 * N, 16), [dst]),
    ("clip", lambda: best.fill(-1), lambda l: l.clip(p(rgba), p(best), N), [best]),
    ("owner", own, lambda l: l.owner(p(mask), p(best), p(owner), N, 8), [best, owner]),
    (
        "typical512",
        lambda: six.fill(-1),
        lambda l: l.typical(p(mask), p(raw), p(rgb), len(raw), p(six)),
        [six],
    ),
    ("roi_bounds", clear, lambda l: l.roi(*args, 0, 0), [box]),
    ("roi_fill", roiinit, lambda l: l.roi(*args, 0, 1), [planes]),
    ("scatter", clear, lambda l: l.scatter(*args), [planes, box]),
    ("scatter_noise", clear, lambda l: l.scatter(*noisy_args), [planes, box]),
    ("scatter_empty", clear, lambda l: l.scatter(*empty_args), [planes, box]),
]
result = {"ms": {}, "cpu_ui": {}, "digests": {}}
for label, init, call, arrays in tests:
    times = []
    init()
    assert call(lib) in (1, None)
    digests = [hashlib.sha256(a).hexdigest() for a in arrays]
    assert digests == expected[label], label
    result["digests"][label] = digests
    for i in range(17):
        init()
        t = time.perf_counter_ns()
        call(lib)
        if i >= 2:
            times.append((time.perf_counter_ns() - t) / 1e6)
    result["ms"][label] = times
    print(label, statistics.median(times), flush=True)


def ui(l):
    a = np.empty((4096, 5), np.float32)
    b = np.zeros((4096, 3), np.float64)
    state = np.zeros(56, np.float64)
    trace = np.empty((4096, 56), np.float64)
    hashes = np.empty(4096, np.uint32)
    for j in range(4096):
        t = j / 4095
        l.panel_layout(p(a[j]), 0.85, 300 + t * 240, 600, 60, 75, 25, t)
        b[j] = l.cf_spring(t), l.cf_drag(t - 0.5, -1, 1, 250, 0), l.panel_motion(t)
        assert l.cf_gesture(p(state), 56, j / 120, (j % 100) * 0.8, -j % 94, 1 if j % 22 else 2)
        trace[j] = state
        s = ("mask" + str(j)).encode()
        hashes[j] = l.murmur(s, len(s), j)
    return (a, b, trace, hashes)


layout, motion, trace, hashes = ui(lib)
result["cpu_ui"] = [hashlib.sha256(a).hexdigest() for a in (layout, motion, trace, hashes)]
assert set(result["digests"]) == set(expected) - {"cpu_ui"}
(D / "bench.json").write_text(json.dumps(result, indent=2))
if sys.platform == "darwin":
    # Darwin and MSVC libm differ at the last bit of the damped spring.
    # Check every sample against the transfer functions, retaining exact
    # layout, gesture trace, Murmur and pixel comparisons.
    for i in (0, 2, 3):
        assert result["cpu_ui"][i] == expected["cpu_ui"][i], i
    def reference_motion(t):
        x = t - .5
        k = min(1., max(0., (abs(x)*125 - 4.)/5.))
        u = 6.6*t
        spring = 1 - math.exp(-5.1*t)*(math.cos(u) + 5.1/6.6*math.sin(u))*(1-t*t)**2
        return spring, x*k*k*(3-2*k), 1-(1-t)**4*(1+4*t)
    reference = [reference_motion(i/4095) for i in range(4096)]
    np.testing.assert_allclose(motion, reference, atol=4*np.finfo(np.float64).eps,
                               rtol=0, equal_nan=False)
else:
    assert result["cpu_ui"] == expected["cpu_ui"], "Motion or hash output changed"
