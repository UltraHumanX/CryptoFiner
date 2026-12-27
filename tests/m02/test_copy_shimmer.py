"""Run with Blender Python. No system clipboard writes."""
import ast
from pathlib import Path
import struct
import sys
from types import SimpleNamespace
import zlib

import numpy as np

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root))
from clipboard_image import encode
import motion

source = np.array([[[0., 0., 0., 0.], [.5, 0., 0., .5]],
                   [[0., 1., 0., 1.], [0., 0., .25, .25]]], dtype=np.float32)
original = source.copy()
for masks, alpha in (([], 255), ([(np.array([[.25]]), (slice(0,1), slice(0,1)))], 64)):
    png, dib = encode(source, masks)
    assert struct.unpack_from("<IiiHH", dib) == (124, 2, -2, 1, 32)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    pos = png.index(b"IDAT")
    size, = struct.unpack_from(">I", png, pos-4)
    scan = np.frombuffer(zlib.decompress(png[pos+4:pos+4+size]), dtype=np.uint8).reshape(2, 9)
    rgba = scan[:,1:].reshape(2,2,4)
    assert tuple(rgba[0,0]) == (0,255,0,alpha)
    assert tuple(rgba[1,1]) == ((255,0,0,128) if not masks else (0,0,0,0))
    assert np.array_equal(rgba[:,:,[2,1,0,3]], np.frombuffer(dib[124:],np.uint8).reshape(2,2,4))
    assert np.array_equal(source, original)

module = ast.parse((root/"panel.py").read_text(encoding="utf-8"))
fn = next(node for node in module.body if isinstance(node, ast.FunctionDef) and node.name=="_copy_shimmer")
ui = SimpleNamespace(copy_start=1.,copy_end=None,anim=SimpleNamespace(now=lambda:1.))
env = {"motion":motion,"ui":ui,"_wake_region":lambda end:None}
exec(compile(ast.Module(body=[fn],type_ignores=[]),"shimmer","exec"),env)
sample = env["_copy_shimmer"]
assert sample(1.)[1]==0. and sample(1.11)[1]==1. and sample(3.)[1]==1.
ui.copy_end=3.
fade=[sample(3.+i/100)[1] for i in range(26)]
assert fade==sorted(fade,reverse=True) and fade[0]==1. and fade[-1]==0.
print("PASS PNG, DIBV5, alpha, selection, source isolation and fade")
