"""Run with Blender Python in separate processes for each package under comparison."""
import ctypes as ct
import importlib
from pathlib import Path
import sys
import time
import types
import numpy as np

root = Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parents[2]
pkg = types.ModuleType("cf_perf")
pkg.__path__ = [str(root)]
sys.modules[pkg.__name__] = pkg
crypto = importlib.import_module("cf_perf.crypto")
assert crypto.native.lib
for side,count in [(2000,n) for n in (1,9,10,25,50,100)] + [(4096,100),(8192,100)]:
    ids = np.zeros((side,side),np.uint32)
    for i in range(count):
        y,x = divmod(i,10)
        ids[y*200:y*200+180,x*200:x*200+180] = i+1
    channels = {"i":ids.view(np.float32),"a":(ids!=0).astype(np.float32)}
    samples = []
    for _ in range(10 if side==2000 else 3):
        start = time.perf_counter()
        masks = crypto.native.masks(channels,[("i","a")],{},1,crypto._counted)
        samples.append(1000*(time.perf_counter()-start))
        assert len(masks)==count and all(m["mask"].shape==(180,180) for m in masks)
        assert sum(m["mask"].nbytes for m in masks)==count*180**2*4
        del masks
    info = (ct.c_size_t*9)()
    assert ct.windll.psapi.GetProcessMemoryInfo(ct.c_void_p(-1),ct.byref(info),ct.sizeof(info))
    print(side,count,"cold/median ms",round(samples[0],2),round(np.median(samples[1:]),2),
          "peak/current MiB",*[round(v/2**20) for v in info[1:3]],flush=True)
    del channels,ids
