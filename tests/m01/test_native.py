"""M01 ABI negatives and cropped-mask equivalence, using an explicit DLL."""
import ctypes as ct
import importlib.util
import pathlib
import sys

import numpy as np

root = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("native", root / "native.py")
native = importlib.util.module_from_spec(spec)
spec.loader.exec_module(native)
# Bind an explicit candidate using the production declarations.
if len(sys.argv) > 1 and not sys.argv[1].startswith("--"):
    lib = ct.CDLL(sys.argv[1])
    for name in ("undo", "quant", "clip", "owner", "scatter", "murmur",
                 "typical", "panel_layout", "panel_motion", "cf_drag",
                 "cf_spring", "roi", "cf_gesture"):
        fn = getattr(lib, name)
        original = getattr(native.lib, name)
        fn.argtypes, fn.restype = original.argtypes, original.restype
    native.lib = lib
lib = native.lib
assert lib
ptr = lambda a: a.ctypes.data
huge = ct.c_size_t(-1).value

# Each unsafe export must reject nulls, invalid lengths or scalar parameters.
u = np.full(8, 77, np.uint8)
f = np.full(8, 77, np.float32)
lib.undo(None, ptr(u), 8)
lib.undo(ptr(u), ptr(u), 8)
lib.undo(ptr(u), ptr(u), huge)
lib.quant(ptr(f), ptr(u), 8, 7)
lib.quant(ptr(f)+1, ptr(u), 8, 8)
lib.quant(ptr(f), None, 8, 8)
lib.quant(ptr(f), ptr(u)+1, 3, 16)
lib.clip(None, ptr(f), 2)
lib.clip(ptr(f), ptr(f), 2)
lib.clip(ptr(f), ptr(f), huge)
lib.owner(ptr(f), ptr(f), ptr(u), 8, 1)
lib.owner(ptr(f), None, ptr(u), 8, 1)
assert (u == 77).all() and (f == 77).all()
assert lib.murmur(None, 1, 42) == 0
assert lib.murmur(b"", 0, 42) == 0x087FCD5C


def undo_reference():
    # One predictor spans both halves. Check every tail and both parities,
    # with unaligned input/output, overflow, and guards around the destination.
    rng = np.random.default_rng(854)
    for n in (*range(161), 4095, 4096, 4097, 131071):
        src = rng.integers(0, 256, n + 1, dtype=np.uint8)[1:]
        dst = np.full(n + 11, 77, np.uint8)
        for value in (None, 0, 128, 255):
            if value is not None:
                src.fill(value)
            delta = src - np.uint8(128)
            delta[:1] = src[:1]
            decoded = np.cumsum(delta, dtype=np.uint8)
            expected = np.full_like(dst, 77)
            half = (n + 1) // 2
            expected[3:3+n:2] = decoded[:half]
            expected[4:3+n:2] = decoded[half:]
            dst.fill(77)
            lib.undo(ptr(src), ptr(dst) + 3, n)
            np.testing.assert_array_equal(dst, expected)


undo_reference()

keys = np.array([3,5], np.uint32)
ids = np.array([3,3,5,5], np.uint32)
cov = np.ones(4, np.float32)
planes = np.zeros((2,4), np.float32)
pointers = np.array([ptr(p) for p in planes], np.uintp)
boxes = np.array([[0,1,0,1],[0,1,2,4]], np.uintp)
before = boxes.copy()
args = [ptr(ids),ptr(cov),4,4,ptr(keys),ptr(pointers),ptr(boxes),2]
lib.scatter(*args[:3],0,*args[4:])
lib.scatter(*args[:5],None,*args[6:])
assert not lib.roi(*args,0,2)
assert not lib.roi(*args,0,1)  # second pixel outside first ROI, no partial write
assert not lib.roi(*args,huge,0)
assert not lib.roi(*args[:4],None,*args[5:],0,0)
keys[:] = [5,3]
assert not lib.roi(*args,0,0)
np.testing.assert_equal(boxes,before)
assert not planes.any()
keys[:] = [3,5]
# A uniform 16-wide block straddling a crop must inspect edge coverage.
wide = np.full(32,3,np.uint32)
weights = np.ones(32,np.float32)
crop = np.zeros(31,np.float32)
dst = np.array([ptr(crop)],np.uintp)
box = np.array([0,1,0,31],np.uintp)
wide_args = (ptr(wide),ptr(weights),32,32,ptr(keys),ptr(dst),ptr(box),1,0,1)
assert not lib.roi(*wide_args) and not crop.any()
weights[-1] = 0
assert lib.roi(*wide_args) and np.all(crop == 1)
pointers[1] = pointers[0]
lib.scatter(*args)
assert not planes.any()


def scatter_reference():
    # Duplicate keys use the last plane. Runs cross rows and have holes on both edges.
    rng = np.random.default_rng(841)
    keys = np.array([7, 3, 7, 0xFFFFFFFF], np.uint32)
    for w in (1, 7, 31, 64, 257):
        n = w * 13
        ids = rng.choice(np.array([0, 3, 7, 8, 0xFFFFFFFF], np.uint32), n)
        ids[w-1:4*w] = 7
        cov = rng.random(n, dtype=np.float32)
        cov[::5] = np.resize(np.array([0, -1, np.inf, -np.inf, np.nan], np.float32), len(cov[::5]))
        cov[w-1] = 0
        planes = rng.random((len(keys), n), dtype=np.float32)
        boxes = np.tile(np.array([13, 0, w, 0], np.uintp), (len(keys), 1))
        pointers = np.array([ptr(p) for p in planes], np.uintp)
        expected, bounds = planes.copy(), boxes.copy()
        slots = {key: i for i, key in enumerate(keys)}
        for _ in range(2):
            for pos, (key, value) in enumerate(zip(ids, cov)):
                if key not in slots or not np.isfinite(value) or value <= 0:
                    continue
                i = slots[key]
                expected[i, pos] += value
                y, x = divmod(pos, w)
                a, b, l, r = bounds[i]
                bounds[i] = min(a, y), max(b, y+1), min(l, x), max(r, x+1)
            lib.scatter(ptr(ids), ptr(cov), n, w, ptr(keys), ptr(pointers), ptr(boxes), len(keys))
            assert planes.tobytes() == expected.tobytes()
            assert boxes.tobytes() == bounds.tobytes()


scatter_reference()

raw = np.ones((2,4),np.float32)
raw[:,:3] = np.finfo(np.float32).max
display = np.ones_like(raw)
mask = np.ones(2,np.float32)
out = np.full(6,77.,np.float32)
assert lib.typical(ptr(mask),ptr(raw),ptr(display),2,ptr(out))
assert np.isfinite(out).all()
assert out[0] == raw[0,0]
out[:] = 77
# Invalid pixels outside the selected subset and display alpha also fail atomically.
mask[0] = 0
for array, index in ((raw,(0,1)), (display,(1,3)), (mask,0)):
    old = array[index]
    array[index] = np.inf
    assert not lib.typical(ptr(mask),ptr(raw),ptr(display),2,ptr(out))
    array[index] = old
mask[0] = 1
display[0,2] = np.nan
assert not lib.typical(ptr(mask),ptr(raw),ptr(display),2,ptr(out))
assert not lib.typical(ptr(mask),ptr(raw),None,2,ptr(out))
assert (out==77).all()
lib.panel_layout(None,1,500,300,30,60,10,0)
lib.panel_layout(ptr(f),np.nan,500,300,30,60,10,0)
assert (f == 77).all()
assert lib.cf_drag(1,2,1,100,0) == 0
assert lib.cf_drag(1,float("nan"),1,100,0) == 0
state = np.zeros(56,np.float64)
assert not lib.cf_gesture(None,56,1,2,3,0)
assert not lib.cf_gesture(ptr(state),55,1,2,3,0)
assert not lib.cf_gesture(ptr(state),56,1,2,3,3)
state[8] = np.nan
assert not lib.cf_gesture(ptr(state),56,1,2,3,0)
assert np.isnan(state[8]) and not state[:8].any()

# Two ranks, disjoint offsets, NaN and Inf coverage, threshold filtering,
# multiple bands and noncontiguous input.
rng = np.random.default_rng(42)
shape = (513, 25)
ids = np.zeros(shape,np.uint32)
ids[250:300,4:7] = 3
ids[500:513,22:25] = 5
ids[5,5] = 6
cov = rng.random(shape,dtype=np.float32)
cov[251,4] = np.nan
cov[252,4] = np.inf
ids2 = np.zeros(shape,np.uint32)
ids2[256:260,5:7] = 3
cov2 = np.full(shape,.6,np.float32)
ch = {"i":ids[:,::-1].view(np.float32), "a":cov[:,::-1],
      "j":ids2[:,::-1].view(np.float32),"b":cov2[:,::-1]}
pairs = [("i","a"),("j","b")]
counted = lambda a: np.unique(a,return_counts=True)
native_result = native.masks(ch,pairs,{},2,counted)
native.lib = None
fallback_result = native.masks(ch,pairs,{},2,counted)
assert len(native_result) == len(fallback_result) == 2
for actual, fallback in zip(native_result,fallback_result):
    key = actual["hash"]
    expected = np.where((ids==key)&np.isfinite(cov),cov,0)
    expected += np.where(ids2==key,cov2,0)
    expected = np.minimum(expected,1)[:,::-1]
    y,x = np.nonzero(expected)
    assert actual["offset"] == (y.min(),x.min())
    assert actual["frame_shape"] == shape
    assert actual["mask"].size < expected.size
    np.testing.assert_array_equal(actual["mask"],expected[actual["window"]])
    np.testing.assert_array_equal(actual["mask"],fallback["mask"])
    assert actual["window"] == fallback["window"]
assert native.drag(1,2,1,100) == 0
for backend in (None,lib):
    native.lib = backend
    for sign in (-1.,1.):
        samples=[]
        for quarter in range(249):
            distance=quarter*.25
            x=sign*distance/62.
            value=native.drag(x,-1.,1.,124.)
            assert value==lib.cf_drag(x,-1.,1.,124.,0)
            assert native.drag(x,-1.,1.,124.,True)==x
            if distance<=4.:assert value==0.
            elif distance<9.:assert 0.<abs(value)<abs(x)
            else:assert value==x
            samples.append(abs(value))
        assert samples==sorted(samples)
    try:
        native.masks({"i":np.zeros(1,np.float32),"a":np.zeros(1,np.float32)},
                     [("i","a")],{},1,counted)
    except ValueError:
        pass
    else:
        raise AssertionError("Invalid rank accepted")
print("M01 native PASS: unsafe export negatives, atomic ROI/typical, compact parity")
# Reproduce deferred findings separately, without treating them as passing M01 criteria.
if "--deferred" in sys.argv:
    state = np.zeros(56,np.float64)
    for t,x,action in ((1.,0.,1),(1.02,20.,1),(1.5,20.,2)):
        assert lib.cf_gesture(ptr(state),56,t,x,0.,action)
    h = native.layout(1,8,300,30,60,0,0)[0]
    print("MOT.044 release vx",state[2],"UI.01 height",h)
    assert abs(state[2]) < .001 and h >= 0, "Deferred gesture/layout defects"

    # A stalled frame, pointer sample or release must keep the shown position.
    # Exactly 250 ms still advances the oscillator, as does a released tail.
    for action in (0,1,2):
        state = np.zeros(56,np.float64)
        for t,x in ((1.,0.),(1.015625,20.),(1.03125,40.)):
            assert lib.cf_gesture(ptr(state),56,t,x,-x,1)
        shown = state[:2].copy()
        assert np.all(shown != 0.)
        edge = state.copy()
        assert lib.cf_gesture(ptr(edge),56,t+.25,40.,-40.,2)
        assert np.all(edge[2:4] != 0.)
        assert lib.cf_gesture(ptr(edge),56,t+.75,0.,0.,0)
        assert np.max(np.abs(edge[:4])) < .001
        assert lib.cf_gesture(ptr(state),56,t+.251,70.,-70.,action)
        np.testing.assert_array_equal(state[:2],shown)
        assert not state[2:6].any() and state[7] == int(action == 1)
        if action == 1:
            np.testing.assert_array_equal(state[8:11],[t+.251,70.,-70.])
            assert lib.cf_gesture(ptr(state),56,t+.27,80.,-80.,2)
            assert state[2] > 0. and state[3] < 0.

    sys.path.insert(0,str(root))
    import motion
    from types import SimpleNamespace
    for backend in (native,SimpleNamespace(lib=None)):
        clock = SimpleNamespace(t=1.)
        grip = motion.Gesture(SimpleNamespace(now=lambda:clock.t,request=lambda end:None),backend)
        key = ("slider","test")
        grip.grab(key,0.,0.,1.,())
        for i in range(1,4):
            clock.t += .02
            grip.sample(key,20.*i,-20.*i)
            grip.update()
        shown = grip.x,grip.y
        assert shown[0] > 0. and shown[1] < 0.
        clock.t += .5
        grip.sample(key,100.,-100.,release=True)
        grip.update()
        np.testing.assert_allclose((grip.x,grip.y),shown,atol=1e-12)
        assert (tuple(grip.state[2:6]) if grip.state is not None else
                (grip.vx,grip.vy,grip.tx,grip.ty)) == (0.,)*4

    for top in (-1,8,12,25,500):
        for fold in (0.,.5,1.):
            args = (1,top,300,30,60,10,fold)
            actual = native.layout(*args)
            assert min(actual) >= 0. and actual[0] == max(0,min(390,top-12))
            try:
                native.lib = None
                np.testing.assert_allclose(actual,native.layout(*args))
            finally:
                native.lib = lib
    print("MOT.044 and UI.01 PASS: capture stalls, autonomous tail, native/fallback layout")
