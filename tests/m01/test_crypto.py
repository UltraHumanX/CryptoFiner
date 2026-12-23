"""Standalone Cryptomatte fixtures; no bpy needed."""
import importlib
import json
from pathlib import Path
import sys
import types
from unittest.mock import patch

import numpy as np

root = Path(__file__).resolve().parents[2]
pkg = types.ModuleType("cf_fixture")
pkg.__path__ = [str(root)]
sys.modules[pkg.__name__] = pkg
crypto = importlib.import_module("cf_fixture.crypto")
native = crypto.native
prefix = "Left.CryptoObject"
channels = {}
for suffix in "RGBA":
    channels["Left.Combined."+suffix] = np.ones((3,5), np.float32)
for rank in ("00","03"):
    for suffix in "RGBA":
        channels[prefix+rank+"."+suffix] = np.zeros((3,5),np.float32)
key = crypto.name_hash("Box")
for suffix, coverage in (("00.R",.25), ("03.B",.5)):
    channels[prefix+suffix].view(np.uint32)[1,3] = key
    channels[prefix+suffix[:-1]+("G" if suffix.endswith("R") else "A")][1,3] = coverage
header = dict(channels=[(name,2,1,1) for name in channels],
              metadata={"cryptomatte/0/name":"CryptoObject",
                        "cryptomatte/0/manifest":json.dumps({"Wrong":format(key,"08x")}),
                        "cryptomatte/1/name":prefix,
                        "cryptomatte/1/manifest":json.dumps({"Box":format(key,"08x")})})
header["parts"] = [dict(metadata={},dataWindow=(42,-2,46,0),channels=header["channels"])]
assert crypto.list_layers({"channels":[(prefix+"00.R",2,1,1)]})[prefix] == []
with patch.object(crypto.exr,"read_file",return_value=b""), \
     patch.object(crypto.exr,"read_header",return_value=header), \
     patch.object(crypto.exr,"read_channels",return_value=(header,channels)):
    for backend in (native.lib,None):
        native.lib = backend
        assert crypto.mmh3_32(b"",42) == 0x087fcd5c
        _,w,h,masks,image = crypto.decode("", "CryptoObject",min_pixels=1,view_layer="Left")
        assert (w,h) == (5,3) and len(masks)==1
        m = masks[0]
        assert m["name"]=="Box" and m["offset"]==(1,3) and m["pixels"]==2
        np.testing.assert_array_equal(m["mask"],[[.75]])
        assert crypto.lit_color(np.array([[[1,1,1,-1]]]),np.ones((1,1))) == (.5,)*3
        for wrong in ("Right","Left"):
            if wrong == "Left":
                channels["Left.Combined.R"][0,0] = np.inf
            try:
                crypto.decode("", "CryptoObject", view_layer=wrong)
            except crypto.exr.ExrError:
                pass
            else:
                raise AssertionError("Mismatched or non-finite data accepted")
            channels["Left.Combined.R"][0,0] = 1
print("M01 crypto PASS")
