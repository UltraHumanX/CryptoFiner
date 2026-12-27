"""Checked NumPy buffers for CryptoFiner. CDLL releases the GIL during CPU work.

Callers own every buffer until the synchronous return, provide C-contiguous
aligned readable input and exclusive writable output of the declared length.
Do not mutate those buffers in another thread during the call. Rust can
validate arithmetic, alignment and overlapping spans; allocation capacity and
pointer provenance are guaranteed by these NumPy-backed call sites.
"""
import ctypes as ct
import platform
import sys
from pathlib import Path
import numpy as np

P, N = ct.c_void_p, ct.c_size_t
LIBRARY = {
    ("darwin", "arm64"): "cf310.dylib",
    ("win32", "amd64"): "cf310.dll",
}.get((sys.platform, platform.machine().lower()))
try:
    if not LIBRARY or ct.sizeof(P) != 8:
        raise OSError(f"Unsupported Blender process {sys.platform}/{platform.machine()}. "
                      "On Apple Silicon launch ARM64 Blender without Rosetta.")
    path = Path(__file__).with_name(LIBRARY).resolve()
    lib = ct.CDLL(str(path), **({"winmode": 0x800} if sys.platform == "win32" else {}))
    lib.cf_gesture.argtypes=[P,N,ct.c_double,ct.c_double,ct.c_double,ct.c_uint8]
    lib.cf_gesture.restype=ct.c_uint8
    lib.roi.argtypes=[P,P,N,N,P,P,P,N,N,ct.c_uint8]
    lib.roi.restype=ct.c_uint8
    lib.cf_drag.argtypes=[ct.c_double]*4+[ct.c_uint8]
    lib.cf_drag.restype=ct.c_double
    lib.cf_spring.argtypes=[ct.c_double]
    lib.cf_spring.restype=ct.c_double
    lib.panel_motion.argtypes=[ct.c_double]
    lib.panel_motion.restype=ct.c_double
    lib.panel_layout.argtypes=[P]+[ct.c_float]*7
    lib.panel_layout.restype=None
    for symbol, args in {
        "undo": [P,P,N], "clip": [P,P,N], "quant": [P,P,N,N],
        "owner": [P,P,P,N,ct.c_uint8], "scatter": [P,P,N,N,P,P,P,N],
        "typical": [P,P,P,N,P],
        "murmur": [ct.c_char_p,N,ct.c_uint32],
    }.items():
        fn = getattr(lib, symbol)
        fn.argtypes = args
        fn.restype = ct.c_uint32 if symbol == "murmur" else (ct.c_uint8 if symbol == "typical" else None)
    if lib.murmur(b"foo", 3, 0) != 0xf6a5c420 or lib.panel_motion(1.) != 1.:
        raise OSError(f"Native ABI self-test failed for {path}")
except (OSError, AttributeError, TypeError) as exc:
    print(f"CryptoFiner using NumPy fallback. Check the installed platform package. {exc}")
    lib = None


def array(a, dtype=np.float32):
    return np.require(a, dtype=dtype, requirements=["C", "A"])


def masks(ch,pairs,manifest,threshold,counted,check=lambda:None):
    if not pairs:return []
    if any(i not in ch or c not in ch for i,c in pairs):raise ValueError("Missing channel")
    first=ch[pairs[0][0]]
    if first.ndim!=2:raise ValueError("Invalid Cryptomatte rank")
    h,w=first.shape
    for i,c in pairs:
        if (ch[i].shape!=(h,w) or ch[c].shape!=(h,w)
                or ch[i].dtype!=np.float32 or ch[c].dtype.kind!='f'):
            raise ValueError("Invalid Cryptomatte rank")
    if not h or not w:return []
    def blocks():
        for i,c in pairs:
            for y in range(0,h,256):
                check()
                yield y,array(ch[i][y:y+256]).view(np.uint32),array(ch[c][y:y+256])
    totals={}
    occupied=[]
    for y,ids,cov in blocks():
        keys,counts=counted(ids[(cov>0)&np.isfinite(cov)])
        occupied.append(bool(len(keys)))
        for k,n in zip(keys.tolist(),counts.tolist()):
            if k:totals[k]=totals.get(k,0)+n
    keys=np.array(sorted(k for k,n in totals.items() if n>=threshold),np.uint32)
    k=len(keys)
    if not k:return []
    boxes=np.tile(np.array([h,0,w,0],np.uintp),(k,1))
    ptrs=None
    for mode in range(2):
        # Both ROI passes use the same coverage predicate as the count above.
        # Still visit every block so cancellation remains responsive.
        for active,(y,ids,cov) in zip(occupied,blocks()):
            if not active:continue
            if lib:
                if not lib.roi(ids.ctypes.data,cov.ctypes.data,ids.size,w,keys.ctypes.data,
                     ptrs,boxes.ctypes.data,k,y,mode):raise ValueError("Invalid mask bounds")
                continue
            row,col=np.nonzero((cov>0)&np.isfinite(cov))
            if not row.size:continue
            val=ids[row,col]
            ix=np.searchsorted(keys,val).clip(0,k-1)
            keep=keys[ix]==val
            row,col,ix=row[keep],col[keep],ix[keep]
            if not mode:
                for j,v in enumerate((row+y,row+y+1,col,col+1)):
                    (np.maximum if j%2 else np.minimum).at(boxes[:,j],ix,v.astype(np.uintp))
            else:
                a,z,l,r=boxes[ix].astype(np.intp).T
                flat[offset[ix]+(row+y-a)*(r-l)+col-l]+=cov[row,col]
        if not mode:
            bounds=boxes.tolist()
            sizes=[(z-a)*(r-l) for a,z,l,r in bounds]
            total=sum(sizes)
            if (min(sizes)<=0 or total>min(2**32,np.iinfo(np.intp).max//4)
                    or any(not (0<=a<z<=h and 0<=l<r<=w) for a,z,l,r in bounds)):
                raise ValueError("Invalid or oversized mask set")
            offset=np.cumsum([0]+sizes[:-1],dtype=np.intp)
            flat=np.zeros(total,np.float32)
            pointers=np.array([flat[o:o+n].ctypes.data for o,n in zip(offset,sizes)],np.uintp)
            ptrs=pointers.ctypes.data
    result=[]
    for j,(key,(a,z,l,r)) in enumerate(zip(keys.tolist(),bounds)):
        check()
        plane=flat[offset[j]:offset[j]+sizes[j]].reshape(z-a,r-l)
        np.minimum(plane,1,out=plane)
        result.append(dict(name=manifest.get(key,"id_%08x"%key),hash=key,pixels=totals[key],
                           mask=plane,window=(slice(a,z),slice(l,r)),offset=(a,l),frame_shape=(h,w)))
    return sorted(result,key=lambda m:-m["pixels"])


def clipping(pixels):
    if lib and pixels.ndim == 3 and pixels.shape[-1] == 4 and pixels.dtype == np.float32:
        src = array(pixels)
        out = np.empty(src.shape[:2], np.float32)
        lib.clip(src.ctypes.data, out.ctypes.data, out.size)
        return out
    peak = pixels[..., :3].max(axis=-1)
    solid = pixels[..., 3] > 0.5
    out = np.zeros(peak.shape, np.float32)
    out[solid & (peak >= 0.995)] = 1
    out[solid & (peak <= 0.005)] = 2
    return out

def motion(t):
    return lib.panel_motion(t) if lib else 1-(1-t)**4*(1+4*t)

def layout(u,top,full,foot,head,scroll,t):
    if lib:
        out=(ct.c_float*5)()
        lib.panel_layout(out,u,top,full,foot,head,scroll,t)
        return tuple(out)
    h=max(0.,min(full+foot+head,top-12*u))
    room=max(3,h-foot-head)
    return h,room,min(max(0,scroll),max(0,full-room)),(360-288*t)*u,max(0.,(h-foot)*(1-t)+40*u*t)

def drag(value,lo,hi,width,fine=False):
    if not all(np.isfinite(v) for v in (value,lo,hi,width)) or lo>hi or width<0:
        return 0.
    if lib:return lib.cf_drag(value,lo,hi,width,int(fine))
    x=min(hi,max(lo,value))
    if fine or not lo<0<hi or abs(hi+lo)>1e-6:return x
    t=min(1.,max(0.,(abs(x)*width/(hi-lo)-4.)/5.))
    return x*t*t*(3-2*t)

def spring(t):
    if lib:return lib.cf_spring(t)
    import math
    return 1-math.exp(-5.1*t)*(math.cos(6.6*t)+(5.1/6.6)*math.sin(6.6*t))*(1-t*t)**2


class ScrollView:
    """One native clip view for the region currently receiving a gesture."""
    api = None

    @classmethod
    def start(cls):
        if cls.api is not None:
            return
        try:
            api = ct.PyDLL(str(Path(__file__).with_name("cf_scroll.dylib")))
            for name, args, result in (
                ("cf_scroll_start", [], ct.c_int),
                ("cf_scroll_stop", [], None),
                ("cf_scroll_clear", [], None),
                ("cf_scroll_claimed", [], ct.c_int),
                ("cf_scroll_outside", [], None),
                ("cf_scroll_create", [ct.c_double]*3, P),
                ("cf_scroll_route", [P], ct.c_int),
                ("cf_scroll_sample", [P, ct.POINTER(ct.c_double)], ct.c_int),
                ("cf_scroll_release", [P], None),
            ):
                fn = getattr(api, name)
                fn.argtypes, fn.restype = args, result
            if not api.cf_scroll_start():
                raise RuntimeError("No AppKit scroll monitor")
            cls.api = api
        except (OSError, AttributeError, RuntimeError) as exc:
            print("CryptoFiner AppKit scroll unavailable:", exc)

    @classmethod
    def stop(cls):
        if cls.api is not None:
            cls.api.cf_scroll_stop()
            cls.api = None

    def __init__(self, key, current, limit, row, height):
        self.key, self.target, self.limit, self.row = key, current, limit, row
        self.bridge = self.api
        self.ptr = self.bridge.cf_scroll_create(current*row, limit*row, height)
        self.offset = current
        self.moving = False

    def route(self):
        if self.ptr and self.bridge.cf_scroll_route(self.ptr):
            self.moving = True
            return True
        return False

    def sample(self):
        pixels = ct.c_double()
        self.moving = bool(self.bridge.cf_scroll_sample(self.ptr, ct.byref(pixels)))
        self.offset = pixels.value / self.row
        self.target = min(self.limit, max(0., self.offset))
        return self.offset

    def __del__(self):
        if getattr(self, "ptr", None):
            self.bridge.cf_scroll_release(self.ptr)
