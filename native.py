"""Checked NumPy buffers for CryptoFiner. CDLL releases the GIL during CPU work.

Callers own every buffer until the synchronous return, provide C-contiguous
aligned readable input and exclusive writable output of the declared length.
Do not mutate those buffers in another thread during the call. Rust can
validate arithmetic, alignment and overlapping spans; allocation capacity and
pointer provenance are guaranteed by these NumPy-backed call sites.
"""
import ctypes as ct
from pathlib import Path
import numpy as np

P, N = ct.c_void_p, ct.c_size_t
try:
    if not hasattr(ct, "WinDLL"):
        raise OSError("Windows build")
    lib = ct.CDLL(str(Path(__file__).with_name("cf310.dll").resolve()), winmode=0x800)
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
except (OSError, AttributeError, TypeError):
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
    for y,ids,cov in blocks():
        keys,counts=counted(ids[(cov>0)&np.isfinite(cov)])
        for k,n in zip(keys.tolist(),counts.tolist()):
            if k:totals[k]=totals.get(k,0)+n
    keys=np.array(sorted(k for k,n in totals.items() if n>=threshold),np.uint32)
    k=len(keys)
    if not k:return []
    boxes=np.tile(np.array([h,0,w,0],np.uintp),(k,1))
    ptrs=None
    for mode in range(2):
        for y,ids,cov in blocks():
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
    h=min(full+foot+head,top-12*u)
    room=max(3,h-foot-head)
    return h,room,min(max(0,scroll),max(0,full-room)),(360-288*t)*u,(h-foot)*(1-t)+40*u*t

def drag(value,lo,hi,width,fine=False):
    if not all(np.isfinite(v) for v in (value,lo,hi,width)) or lo>hi or width<0:
        return 0.
    if lib:return lib.cf_drag(value,lo,hi,width,int(fine))
    x=min(hi,max(lo,value))
    if fine or not lo<0<hi or abs(hi+lo)>1e-6:return x
    t=min(1.,max(0.,(abs(x)*width/(hi-lo)-2.5)/3))
    return x*t*t*(3-2*t)

def spring(t):
    if lib:return lib.cf_spring(t)
    import math
    return 1-math.exp(-5.1*t)*(math.cos(6.6*t)+(5.1/6.6)*math.sin(6.6*t))*(1-t*t)**2
