"""Cryptomatte decoding: split a render into per-name coverage masks."""

from functools import lru_cache
import json
import math
import re
import struct
import zlib

import numpy as np
from . import native

from . import exr

# "ViewLayer.CryptoObject00.R" -> ("ViewLayer.CryptoObject", "00", "R")
CHANNEL_RE = re.compile(r"^(.*Crypto[A-Za-z]+?)(\d\d)\.(R|G|B|A|r|g|b|a|red|green|blue|alpha)$")
COMPONENT = {"r": 0, "red": 0, "g": 1, "green": 1, "b": 2, "blue": 2, "a": 3, "alpha": 3}
M32 = 0xFFFFFFFF


class MissingLayer(exr.ExrError):
    """The render has no Cryptomatte of the wanted kind; found lists the kinds
    it does have ("CryptoObject", ...)."""

    def __init__(self, wanted, found):
        self.wanted, self.found = wanted, found
        super().__init__("No %s layer in the render (found: %s). Enable the Cryptomatte pass "
                         "and render again." % (wanted, ", ".join(found) or "none"))


def _rotl(x, r):
    return ((x << r) | (x >> (32 - r))) & M32


def mmh3_32(data, seed=0):
    if native.lib and isinstance(data, bytes):
        return native.lib.murmur(data, len(data), seed)
    c1, c2 = 0xCC9E2D51, 0x1B873593
    h = seed
    n = len(data)
    for i in range(n // 4):
        k = int.from_bytes(data[4 * i:4 * i + 4], "little")
        k = _rotl((k * c1) & M32, 15) * c2 & M32
        h = _rotl(h ^ k, 13)
        h = (h * 5 + 0xE6546B64) & M32
    tail = data[n - n % 4:]
    k = 0
    for i in reversed(range(len(tail))):
        k = (k << 8) | tail[i]
    if tail:
        h ^= _rotl((k * c1) & M32, 15) * c2 & M32
    h ^= n
    h ^= h >> 16
    h = (h * 0x85EBCA6B) & M32
    h ^= h >> 13
    h = (h * 0xC2B2AE35) & M32
    return h ^ (h >> 16)


def name_hash(name):
    """Cryptomatte id of a name, as the uint32 bit pattern of its float."""
    h = mmh3_32(name.encode("utf-8"))
    exp = (h >> 23) & 0xFF
    if exp in (0, 255):  # keep the float finite and normal
        h ^= 1 << 23
    return h


def list_layers(header):
    """Cryptomatte layers in the file: {"ViewLayer.CryptoObject": [rank pairs]}."""
    ranks = {}
    for name, _t, _x, _y in header["channels"]:
        m = CHANNEL_RE.match(name)
        if m:
            base, rank, comp = m.groups()
            ranks.setdefault(base, {}).setdefault(int(rank), [None] * 4)[COMPONENT[comp.lower()]] = name
    layers = {}
    for base, by_rank in ranks.items():
        pairs = []
        for r in sorted(by_rank):
            ch = by_rank[r]
            if ch[0] and ch[1]:
                pairs.append((ch[0], ch[1]))
            if ch[2] and ch[3]:
                pairs.append((ch[2], ch[3]))
        layers[base] = pairs
    return layers


def manifest_for(header, layer_base):
    """{hash: name} from the EXR metadata written by Blender, if present."""
    meta = header["metadata"]
    for key, value in sorted(meta.items(),key=lambda kv:kv[1]!=layer_base):
        if key.startswith("cryptomatte/") and key.endswith("/name"):
            if value == layer_base or layer_base.endswith("."+value) or value.endswith("."+layer_base):
                raw = meta.get(key[:-len("name")] + "manifest")
                if raw:
                    try:
                        manifest={}
                        for n,code in json.loads(raw).items():
                            h=int(code,16)
                            if not 0<=h<=M32:continue
                            if ((h>>23)&255) in (0,255):h^=1<<23
                            manifest[h]=n
                        return manifest
                    except (ValueError, TypeError, AttributeError):
                        pass
    return {}


def _pick_layer(layers, suffix, view_layer):
    """Resolve an explicit view layer strictly to avoid mixing unrelated passes."""
    found = [b for b in layers if b.endswith(suffix)]
    wanted = "%s.%s" % (view_layer, suffix)
    return (wanted if wanted in found else None) if view_layer else next(iter(found), None)


def _combined_channels(header, base):
    """R, G, B, A of the render next to the layer `base`: "<view layer>.Combined.R".
    The compositor adds a "Composite." layer of its own."""
    names = {c[0] for c in header["channels"]}
    prefix = base.rsplit(".", 1)[0] + ".Combined."
    if prefix + "R" not in names:
        raise exr.ExrError("No matching Combined pass in the render")
    return [prefix + c for c in "RGBA"]


def _counted(ids):
    """Each id once and its pixels. Neighbours mostly share an id, so runs are
    collapsed first and only those get sorted, not every pixel."""
    if not ids.size:
        return ids, ids
    starts = np.flatnonzero(np.concatenate(((True,), ids[1:] != ids[:-1])))
    runs = np.diff(np.concatenate((starts, (ids.size,))))
    uniq, which = np.unique(ids[starts], return_inverse=True)
    return uniq, np.bincount(which, weights=runs).astype(np.int64)


def decode(path, layer_suffix, fallback_names=(), min_pixels=16, view_layer="",check=lambda:None,
           *, on_passes=None, rgb_passes=(), on_snapshot=None, optional_rgb_passes=(), optional_groups=()):
    """Read the EXR once and return (layer_base, width, height, masks, combined).
    masks is a list of dicts {name, hash, pixels, mask(float32 ROI), window(rows,
    cols: the slices it touches)} sorted by area, combined the render as HxWx4.
    `view_layer` says which one to take when the file has several. If all
    requested RGB groups are available, on_snapshot receives their immutable
    planes from the same decode. The optional RGB family is included only as
    a complete, aligned set. Missing light groups leave masks usable."""
    check()
    buf=exr.read_file(path, check=check)
    check()
    header = exr.read_header(buf)
    layers = list_layers(header)
    plan = None
    if rgb_passes and on_snapshot is not None:
        # Validate independent families before decoding once. A missing glass
        # channel must not discard a complete receiver or the surface lights.
        try:
            plan = exr._pass_plan(header, view_layer, rgb_passes, check)
        except exr.ExrError:
            pass
        if plan:
            for family in (optional_rgb_passes, *optional_groups):
                if not family:
                    continue
                try:
                    plan = exr._pass_plan(header, view_layer, (*plan.groups, *family), check)
                except exr.ExrError:
                    continue
    if on_passes is not None:
        # Report actual channel coverage without retaining the EXR buffer or
        # manifest. A valid pass may have no masks above the area threshold.
        names = {channel[0] for channel in header["channels"]}
        available = {base for base, pairs in layers.items() if pairs}
        if plan:
            available.update(view_layer + "." + name for name in plan.groups)
        for suffix, components in ((".Combined.", "RGBA"), (".UV.", "UV")):
            for name in names:
                if name.endswith(suffix + components[0]) and all(name[:-1] + c in names for c in components):
                    available.add(name[:-2])
        on_passes(frozenset(available))
    base = _pick_layer(layers, layer_suffix, view_layer)
    if base is None or not layers[base]:
        raise MissingLayer(layer_suffix, sorted({b.rsplit(".", 1)[-1] for b in layers}))
    pairs = layers[base]
    beauty = _combined_channels(header, base)
    wanted = {c for p in pairs for c in p} | set(beauty)
    uvnames=[base.rsplit(".",1)[0]+".UV."+axis for axis in "UV"]
    validity=base.rsplit(".",1)[0]+".UV.A"
    wanted.update((*uvnames,validity))
    if plan:
        wanted.update(plan.wanted)
    windows = {part["dataWindow"] for part in header["parts"]
               if any(exr._full_name(part, c[0]) in wanted for c in part["channels"])}
    if len(windows) != 1:
        raise exr.ExrError("Unaligned pass windows")
    ch = exr._read_validated(buf, header, wanted.__contains__, check)
    del buf

    check()
    if not all(c in ch for c in beauty):
        raise exr.ExrError("Incomplete Combined pass")
    height, width = ch[pairs[0][0]].shape
    manifest = manifest_for(header, base)
    for n in fallback_names:
        manifest.setdefault(name_hash(n), n)

    masks=native.masks(ch,pairs,manifest,min_pixels,_counted,check)
    check()
    if any(ch[k].shape!=(height,width) for k in wanted if k in ch):raise exr.ExrError("Unaligned passes")
    combined = np.stack([ch[c].astype(np.float32, copy=False) for c in beauty], axis=-1)
    for row in range(0, height, 256):
        check()
        if not np.isfinite(combined[row:row+256]).all():
            raise exr.ExrError("Non-finite Combined pass")
    if masks and all(k in ch for k in uvnames):
        masks[0]["uv_pass"]=np.stack([ch[k][::-1] for k in uvnames],axis=-1)
        if validity in ch:
            masks[0]["uv_valid"]=np.ascontiguousarray(ch[validity][::-1],dtype=np.float32)
    if plan and masks:
        on_snapshot(exr._freeze_passes(plan, ch, check))
    return base, width, height, masks, combined


def ps_luminosity(rgb):
    """Photoshop's luminosity for the Color / Luminosity blend modes, on
    display (gamma-encoded) values."""
    return 0.3 * rgb[..., 0] + 0.59 * rgb[..., 1] + 0.11 * rgb[..., 2]


def lit_color(rgba, mask):
    """What colour an object reads as on a display-referred, straight-alpha
    HxWx4 image: the coverage-weighted mean of its brighter half. Shadows
    carry little chroma and would make every surface look grey."""
    w = mask * rgba[..., 3]
    keep = w > 0.0
    if not keep.any():
        return (0.5, 0.5, 0.5)
    rgb = rgba[keep]
    lum = ps_luminosity(rgb)
    w = w[keep]
    order = np.argsort(lum)
    cum = np.cumsum(w[order])
    median = lum[order][np.searchsorted(cum, 0.5 * cum[-1]).clip(0, lum.size - 1)]
    wl = w * (lum >= median)
    return tuple(float((rgb[:, i] * wl).sum() / wl.sum()) for i in range(3))


def write_png(path, img):
    """PNG from a 0..1 float image, HxW (gray) or HxWx3/4, top row first.
    `img.dtype` decides the depth: pass uint8 or uint16 data."""
    if img.ndim == 2:
        img = img[..., None]
    h, w, c = img.shape
    depth = 16 if img.dtype == np.uint16 else 8
    color_type = {1: 0, 3: 2, 4: 6}[c]
    data = img.astype(">u2" if depth == 16 else np.uint8).reshape(h, -1).view(np.uint8)
    rows = np.zeros((h, data.shape[1] + 1), dtype=np.uint8)  # filter byte 0 per row
    rows[:, 1:] = data

    def chunk(tag, payload):
        body = tag + payload
        return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body) & M32)

    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")
        f.write(chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, depth, color_type, 0, 0, 0)))
        f.write(chunk(b"IDAT", zlib.compress(rows.tobytes(), 6)))
        f.write(chunk(b"IEND", b""))


def quantize(img, depth):
    if depth not in (8,16):raise ValueError("Expected 8 or 16 bits")
    if native.lib and img.dtype == np.float32:
        src = native.array(img)
        out = np.empty(src.shape, np.uint16 if depth == 16 else np.uint8)
        native.lib.quant(src.ctypes.data, out.ctypes.data, src.size, 16 if depth == 16 else 8)
        return out
    top = 65535.0 if depth == 16 else 255.0
    return (np.clip(img, 0.0, 1.0) * top + 0.5).astype(np.uint16 if depth == 16 else np.uint8)


# --- colour matching ------------------------------------------------------------

def oklab(linear_rgb):
    r, g, b = linear_rgb
    l = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    m = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    return (0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s,
            1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s,
            0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s)


def srgb_to_linear(c):
    return [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c]


@lru_cache(maxsize=256, typed=True)
def _display_lab(r, g, b):
    # A rule is compared with many masks. Cache only the three scalar values,
    # never Blender properties, and keep NumPy and Python scalar precision distinct.
    return oklab(srgb_to_linear([min(max(x, 0.0), 1.0) for x in (r, g, b)]))


def oklch(display_rgb):
    L, a, b = _display_lab(*display_rgb)
    return L, (a * a + b * b) ** 0.5, math.atan2(b, a)


CHROMA_SPLIT = 0.08  # rule colours: OKLab chroma below it reads as grey (palette greys ≤ 0.051)
SATURATION_SPLIT = 0.15  # render colours: chroma relative to lightness, survives shading


def oklab_distance(display_a, display_b):
    """Plain perceptual distance (ΔE in OKLab) between two display colours."""
    a = _display_lab(*display_a)
    b = _display_lab(*display_b)
    return sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5


def is_colour(rgb, render):
    """Coloured or grey. A render colour is judged by chroma relative to its
    lightness, so a shaded red still counts as red."""
    L, C, _ = oklch(rgb)
    return C / max(L, 0.2) >= SATURATION_SPLIT if render else C >= CHROMA_SPLIT


def lightness_range(colours):
    """(lo, hi) lightness of a set of greys, or None if they don't spread."""
    values = [oklch(c)[0] for c in colours]
    if len(values) < 2 or max(values) - min(values) < 0.05:
        return None
    return min(values), max(values)


def match_distance(render_rgb, rule_rgb, render_range=None, rule_range=None):
    """How far a mask's colour in the render is from a rule's colour (both
    display sRGB). Coloured surfaces match by hue: shading and averaging
    change lightness and wash chroma out, not the hue. A grey never matches
    a colour. Greys match by lightness, relative within their sets when both
    ranges are given: the darkest grey object gets the darkest grey colour,
    the lightest the lightest, so the frame keeps its dark/light rhythm even
    when every object rendered about equally light."""
    La, Ca, ha = oklch(render_rgb)
    Lb, Cb, hb = oklch(rule_rgb)
    a_colour = is_colour(render_rgb, render=True)
    b_colour = Cb >= CHROMA_SPLIT
    if a_colour != b_colour:
        return 1.0 + abs(Ca - Cb)
    if a_colour:
        dh = abs(math.atan2(math.sin(ha - hb), math.cos(ha - hb))) / math.pi
        return dh + 0.2 * abs(La - Lb)
    if render_range and rule_range:
        La = (La - render_range[0]) / (render_range[1] - render_range[0])
        Lb = (Lb - rule_range[0]) / (rule_range[1] - rule_range[0])
        return abs(La - Lb)
    return abs(La - Lb) + abs(Ca - Cb)
