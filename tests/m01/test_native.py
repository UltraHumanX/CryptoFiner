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
