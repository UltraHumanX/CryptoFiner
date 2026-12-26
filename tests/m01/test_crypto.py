"""Standalone Cryptomatte fixtures; no bpy needed."""
import importlib
import ast
import json
from pathlib import Path
import struct
import sys
import tempfile
import types
from typing import NamedTuple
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
     patch.object(crypto.exr,"read_header",return_value=header) as parse, \
     patch.object(crypto.exr,"_read_validated",return_value=channels) as batch:
    for backend in (native.lib,None):
        native.lib = backend
        # Two empty blocks, then one valid sample on the last row of the rank.
        ids = np.full((513, 3), key, np.uint32).view(np.float32)
        coverage = np.zeros_like(ids)
        coverage[12] = (np.nan, np.inf, -.5)
        coverage[-1, 1] = .25
        checks = []
        sparse, = native.masks({"id": ids, "cov": coverage}, [("id", "cov")], {}, 1,
                               crypto._counted, lambda: checks.append(True))
        assert sparse["offset"] == (512, 1) and len(checks) == 3 * 3 + 1
        np.testing.assert_array_equal(sparse["mask"], [[.25]])
        assert crypto.mmh3_32(b"",42) == 0x087fcd5c
        parse.reset_mock()
        batch.reset_mock()
        _,w,h,masks,image = crypto.decode("", "CryptoObject",min_pixels=1,view_layer="Left")
        parse.assert_called_once_with(b"")
        batch.assert_called_once()
        assert batch.call_args.args[1] is header
        assert not batch.call_args.args[2]("Left.DiffDir.R")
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

def check_light_worker():
    """Run the actual worker and parser without loading bpy or a native backend."""
    env = dict(crypto=crypto, NamedTuple=NamedTuple,
               light_mix=importlib.import_module("cf_fixture.light_mix"),
               gradient_mask=importlib.import_module("cf_fixture.gradient_mask"))
    tree = ast.parse((root / "ops.py").read_text(encoding="utf-8"))
    tree.body = [node for node in tree.body if isinstance(node, (ast.ClassDef, ast.FunctionDef))
                 and node.name in ("LightingSession", "_decode_render")]
    exec(compile(tree, "ops.py", "exec"), env)
    worker = env["_decode_render"]
    one = np.ones((1, 1), np.float32)
    full = slice(0, 1)
    for window in ((slice(None), full), (full, slice(0, None)), (full, slice(None, 1)),
                   (full,), (full, 0), (slice(-1, 1), full), (slice(0, 1, 2), full),
                   (slice(0.0, 1), full), (full, slice(0, 1, 1.0))):
        assert env["gradient_mask"].factor(one, window, one, 0.) is None, window
    factor, region = env["gradient_mask"].factor(one, (full, full), one, 0.)
    np.testing.assert_array_equal(factor, one)
    assert region == (full, full)

    def attr(name, kind, value):
        return name.encode() + b'\0' + kind.encode() + b'\0' + struct.pack('<i', len(value)) + value

    def encode(planes):
        names = sorted(planes)
        chlist = b"".join(n.encode() + b"\0" + struct.pack("<iB3xii", 2, 0, 1, 1) for n in names)
        window = struct.pack("<iiii", 0, 0, 4, 2)
        head = (struct.pack("<II", crypto.exr.MAGIC, 2) + attr("channels", "chlist", chlist + b"\0")
                + attr("dataWindow", "box2i", window) + attr("displayWindow", "box2i", window)
                + attr("compression", "compression", b"\0") + b"\0")
        blocks = [struct.pack("<ii", y, 20 * len(names)) + b"".join(planes[n][y].tobytes() for n in names)
                  for y in range(3)]
        return head + b"".join(struct.pack("<Q", len(head) + 24 + y*len(blocks[0]))
                               for y in range(3)) + b"".join(blocks)

    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "render.exr"
        args = path, "CryptoMaterial", ["Box"], 1, "Left"
        planes = {k.replace("CryptoObject", "CryptoMaterial"): v.copy() for k, v in channels.items()}
        path.write_bytes(encode(planes))
        decoded, session = worker(args, (), True, [])
        assert session is None and len(decoded[3]) == 1
        for name in env["light_mix"].EMBEDDED:
            for c in "RGB":
                planes[f"Left.{name}.{c}"] = np.full((3, 5), .5, np.float32)
        planes["Left.Combined.A"][1, 3] = .8
        path.write_bytes(encode(planes))
        with patch.object(crypto.exr, "read_file", wraps=crypto.exr.read_file) as read, \
             patch.object(crypto.exr, "read_header", wraps=crypto.exr.read_header) as parse, \
             patch.object(crypto.exr, "_read_part", wraps=crypto.exr._read_part) as batch:
            observed = []
            decoded, session = worker(args, (123,), True, observed, feathers=({}, 2.))
            read.assert_called_once()
            parse.assert_called_once()
            batch.assert_called_once()
        assert session.names == ("Box",) and session.layer == "CryptoMaterial"
        assert "Left.Emission" in observed[0] and session.origin == (123,)
        assert not session.masks[0][0].flags.writeable
        np.testing.assert_array_equal(session.masks[0][0], [[.9375]])
        feather, blurred, window = session.preview_factors["Box"]
        assert feather == 2. and not blurred.flags.writeable
        matte = decoded[3][0]
        expected, bounds = env["gradient_mask"].factor(matte["mask"], matte["window"], decoded[4][...,3], 2.)
        assert window == bounds
        np.testing.assert_array_equal(blurred, expected)
        _, crisp = worker(args, (123,), True, [], feathers=({"Box": 0.}, 2.))
        assert crisp.preview_factors["Box"][1] is crisp.masks[0][0]
        assert crisp.influence == session.influence
        check_replay_factors(session, decoded, env["gradient_mask"])
        assert session.influence[0]["diffuse_direct"] == .25
        assert session.influence[0]["emission"] == .5
        assert session.influence[0]["transmission_direct"] == 0.
        assert not session.transmission
        np.testing.assert_array_equal(session.mixer.base, decoded[4][::-1])
        assert worker(args, (), False, [])[1] is None
        for name in env["light_mix"].TRANSMISSION:
            for c in "RGB":
                planes[f"Left.{name}.{c}"] = np.full((3, 5), .25, np.float32)
        # A partial set must not combine similar names or neighboring layers.
        missing = planes.pop("Left.Transmission Color.B")
        planes["Other.Transmission Color.B"] = missing
        planes["Left.My Transmission Color.B"] = missing
        path.write_bytes(encode(planes))
        observed = []
        _, partial = worker(args, (), True, observed)
        assert not partial.transmission and partial.influence == session.influence
        assert "Left.Transmission Direct" not in observed[0]
        planes["Left.Transmission Color.B"] = missing
        path.write_bytes(encode(planes))
        observed = []
        with patch.object(crypto.exr, "_read_part", wraps=crypto.exr._read_part) as batch:
            _, glass = worker(args, (), True, observed)
            batch.assert_called_once()
        assert glass.transmission and glass.influence[0]["transmission_direct"] == .0625
        assert glass.influence[0]["transmission_indirect"] == .0625
        assert glass.influence[0]["diffuse_direct"] == .25
        assert all("Left." + name in observed[0] for name in env["light_mix"].TRANSMISSION)
        assert worker(args, (), False, [])[1] is None


def check_replay_factors(session, decoded, gradient):
    item = types.SimpleNamespace(name="Box", feather=2.)
    scene = types.SimpleNamespace(session_uid=123, crypto_color=types.SimpleNamespace(light_pass=True, items=[item]))
    matte = decoded[3][0]
    alpha = decoded[4][..., 3]
    current = session._replace(mask_version=7)
    ops = types.SimpleNamespace(mask_map_version=7, lighting_for=lambda _: current,
                                preview_masks={"Box": (matte["mask"], matte["window"])})
    env = dict(ops=ops, gradient_mask=gradient)
    tree = ast.parse((root / "drag_preview.py").read_text(encoding="utf-8"))
    tree.body = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                 and node.name in ("_replay_factors", "_coverage")]
    exec(compile(tree, "drag_preview.py", "exec"), env)
    prepare, coverage = env["_replay_factors"], env["_coverage"]
    native = np.zeros_like(alpha)
    prefix = ((123,), decoded[4], {"Box": (2., native, (slice(None), slice(None)))})
    with patch.object(gradient, "factor", wraps=gradient.factor) as factor:
        assert coverage(item, alpha, prepare(scene, alpha, prefix))[0] is native
        assert coverage(item, alpha, prepare(scene, alpha, None))[0] is session.preview_factors["Box"][1]
        factor.assert_not_called()
        assert not prepare(scene, alpha[:1], prefix)
        ops.mask_map_version += 1
        assert not prepare(scene, alpha, None)
        ops.mask_map_version -= 1
        item.feather = 3.
        local = prepare(scene, alpha, prefix)
        first = coverage(item, alpha, local)
        assert coverage(item, alpha, local)[0] is first[0]
        factor.assert_called_once()
        assert session.preview_factors["Box"][0] == 2. and prefix[2]["Box"][0] == 2.


def check_feather():
    """Compare strip filtering to a whole-image Gaussian including real image boundaries."""
    gradient = importlib.import_module("cf_fixture.gradient_mask")
    rng = np.random.default_rng(855)
    alpha = rng.random((277, 517), dtype=np.float32)[::-1]
    alpha[::9, ::3] = 0.
    for window in (np.s_[0:277, 0:517], np.s_[9:277, 17:505], np.s_[2:3, 516:517]):
        mask = rng.random(alpha[window].shape, dtype=np.float32)
        factor, bounds = gradient.factor(mask, window, alpha, 0.)
        factor.setflags(write=False)
        base = np.zeros_like(alpha)
        np.divide(mask, alpha[window], where=alpha[window] != 0, out=base[window])
        np.clip(base, 0, 1, out=base)
        for feather in (0., .125, 1., 1.25, 2., 6., 12.):
            image = base
            radius = int(np.ceil(feather))
            if radius:
                weights = np.exp(-4.5 * (np.arange(-radius, radius+1) / feather)**2)
                weights = (weights / weights.sum()).astype(np.float32)
                for axis in (1, 0):
                    padded = np.pad(image, [(radius, radius) if i == axis else (0, 0)
                                            for i in range(2)], mode="edge")
                    image = np.zeros_like(base)
                    for i, weight in enumerate(weights):
                        samples = padded[i:i+277, :] if axis == 0 else padded[:, i:i+517]
                        image += weight * samples
            actual = np.zeros_like(base)
            blurred, region = gradient.blur_normalized(factor, bounds, alpha.shape, feather)
            actual[region] = blurred
            assert actual.tobytes() == image.tobytes(), (window, feather)
        assert factor.tobytes() == base[window].tobytes()
        for invalid in (-1., 12.1, np.inf, np.nan):
            assert gradient.blur_normalized(factor, bounds, alpha.shape, invalid) is None


def check_rule_colours():
    # Equal-valued Blender floats and NumPy scalars can round differently.
    # The cache must also track edits to a mutable source and evict old colours.
    colour = [.125, .375, .75]
    for dtype in (float, np.float32, np.float64, float):
        for i in range(300):
            colour[0] = dtype(i / 256)
            colour[1:] = [dtype(.375), dtype(.75)]
            reference = crypto.oklab(crypto.srgb_to_linear([min(max(x, 0.), 1.) for x in colour]))
            assert crypto._display_lab(*colour) == reference
            assert crypto.oklab_distance(colour, tuple(colour)) == 0.
    assert crypto._display_lab.cache_info().currsize <= 256


check_rule_colours()
check_feather()
check_light_worker()
print("M01 crypto PASS")
