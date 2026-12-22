"""Colour pipeline for Photoshop.

Photoshop has no OCIO, so for the ACES workflow we hand it the render encoded
in ACEScct (log, AP1 primaries, 16 bit) and put a Color Lookup layer on top
whose LUT is baked by Blender itself from the scene's view settings (view
transform, look, exposure, gamma, curves). Grading happens under the LUT, the
screen shows exactly what Blender shows."""

import os

import bpy
import numpy as np
from mathutils import Color

# ACES2065-1 (AP0) -> ACEScg (AP1)
AP0_TO_AP1 = np.array([[1.4514393161, -0.2365107469, -0.2149285693],
                       [-0.0765537734, 1.1762296998, -0.0996759264],
                       [0.0083161484, -0.0060324498, 0.9977163014]])

ICC_FOR_DISPLAY = {"sRGB": "sRGB IEC61966-2.1", "Display P3": "Display P3"}


def working_to_acescg():
    """3x3 matrix from Blender's scene-linear working space to ACEScg."""
    to_ap0 = np.array([tuple(Color(e).from_scene_linear_to_aces())
                       for e in ((1, 0, 0), (0, 1, 0), (0, 0, 1))]).T
    return AP0_TO_AP1 @ to_ap0


def acescct_encode(lin):
    lin = np.asarray(lin, dtype=np.float64)
    safe = np.maximum(lin, 2.0 ** -16)
    return np.where(lin <= 0.0078125,
                    10.5402377416545 * lin + 0.0729055341958355,
                    (np.log2(safe) + 9.72) / 17.52)


def to_acescct(working_rgb):
    """Scene-linear working-space colour(s) (..., 3) -> ACEScct values."""
    return acescct_encode(np.asarray(working_rgb) @ working_to_acescg().T)


def icc_profile(scene):
    return ICC_FOR_DISPLAY.get(scene.display_settings.display_device, ICC_FOR_DISPLAY["sRGB"])


def view_label(scene):
    v = scene.view_settings
    label = v.view_transform
    if v.look not in ("None", ""):
        label += " · " + v.look.split(" - ")[-1]
    return "%s → %s" % (label, scene.display_settings.display_device)


def bake_view_lut(scene, cube_path, save_render, size=65):
    """Write a .cube LUT: ACEScct in, the scene's display image out.
    `save_render(image, scene, path, kind)` writes with the scene's view."""
    axis = np.linspace(0.0, 1.0, size)
    b, g, r = np.meshgrid(axis, axis, axis, indexing="ij")  # .cube: red changes fastest
    grid = np.stack([r.ravel(), g.ravel(), b.ravel(), np.ones(size ** 3)], axis=-1)

    from . import managed_files
    with managed_files.Scratch("lut") as directory:
        tmp = os.path.join(directory, "bake.png")
        src = bpy.data.images.new("ccb_lut_src", size * size, size, float_buffer=True, alpha=True)
        try:
            src.colorspace_settings.name = "ACEScct"
            src.pixels.foreach_set(grid.astype(np.float32).ravel())
            save_render(src, scene, tmp, "PNG16")
        finally:
            bpy.data.images.remove(src)

        out = bpy.data.images.load(tmp, check_existing=False)
        try:
            out.colorspace_settings.name = "Non-Color"  # read stored display values as is
            buf = np.empty(size ** 3 * 4, dtype=np.float32)
            out.pixels.foreach_get(buf)
        finally:
            bpy.data.images.remove(out)
    rgb = buf.reshape(-1, 4)[:, :3]

    title = "ACEScct to %s" % view_label(scene).replace("→", "->")
    with open(cube_path, "w", encoding="ascii", newline="\n") as f:
        f.write('TITLE "%s"\n' % title.encode("ascii", "replace").decode())
        f.write("LUT_3D_SIZE %d\nDOMAIN_MIN 0 0 0\nDOMAIN_MAX 1 1 1\n" % size)
        f.write("\n".join("%.6f %.6f %.6f" % tuple(p) for p in rgb))
        f.write("\n")
    lut = rgb.reshape(size, size, size, 3)  # [b, g, r]
    write_devicelink(os.path.splitext(cube_path)[0] + ".icc", lut, title)
    return lut


def write_devicelink(path, lut, description):
    """ICC v2 RGB->RGB device link holding the LUT (lut16Type A2B0).
    Photoshop's Color Lookup layer renders from this compiled profile, the
    .cube text alone is only kept for re-export."""
    import struct
    import time

    n = lut.shape[0]
    clut = lut.transpose(2, 1, 0, 3)  # ICC grid: first input (red) varies slowest
    clut = (np.clip(clut, 0.0, 1.0) * 65535.0 + 0.5).astype(">u2").tobytes()
    ramp = struct.pack(">HH", 0, 65535)  # 2-entry identity curves
    identity = struct.pack(">9i", 65536, 0, 0, 0, 65536, 0, 0, 0, 65536)
    a2b0 = (b"mft2" + b"\0" * 4 + struct.pack(">BBBx", 3, 3, n) + identity
            + struct.pack(">HH", 2, 2) + ramp * 3 + clut + ramp * 3)
    text = description.encode("ascii", "replace")[:200]
    desc = (b"desc" + b"\0" * 4 + struct.pack(">I", len(text) + 1) + text + b"\0"
            + struct.pack(">II", 0, 0) + struct.pack(">HB", 0, 0) + b"\0" * 67)
    cprt = b"text" + b"\0" * 4 + b"Crypto Color Bridge\0"
    pseq = b"pseq" + b"\0" * 4 + struct.pack(">I", 0)
    tags = [(b"desc", desc), (b"cprt", cprt), (b"pseq", pseq), (b"A2B0", a2b0)]

    offset = 128 + 4 + 12 * len(tags)
    table, body = b"", b""
    for sig, data in tags:
        data += b"\0" * (-len(data) % 4)
        table += sig + struct.pack(">II", offset + len(body), len(data))
        body += data
    size = offset + len(body)
    t = time.gmtime()
    header = (struct.pack(">I", size) + b"\0" * 4 + struct.pack(">I", 0x02100000)
              + b"link" + b"RGB " + b"RGB "
              + struct.pack(">6H", t.tm_year, t.tm_mon, t.tm_mday, t.tm_hour, t.tm_min, t.tm_sec)
              + b"acsp" + b"MSFT" + b"\0" * 4 + b"\0" * 8 + b"\0" * 8 + struct.pack(">I", 0)
              + struct.pack(">3i", 63190, 65536, 54061)  # D50 illuminant
              + b"\0" * 4 + b"\0" * 16 + b"\0" * 28)
    assert len(header) == 128
    with open(path, "wb") as f:
        f.write(header + struct.pack(">I", len(tags)) + table + body)


def apply_lut(lut, img):
    """Trilinear lookup of an (..., 3) 0..1 image through lut[b, g, r]."""
    n = lut.shape[0]
    x = np.clip(img, 0.0, 1.0) * (n - 1)
    i0 = np.minimum(np.floor(x).astype(int), n - 2)
    f = x - i0
    r0, g0, b0 = i0[..., 0], i0[..., 1], i0[..., 2]
    fr, fg, fb = f[..., 0:1], f[..., 1:2], f[..., 2:3]
    out = 0.0
    for db, wb in ((0, 1 - fb), (1, fb)):
        for dg, wg in ((0, 1 - fg), (1, fg)):
            for dr, wr in ((0, 1 - fr), (1, fr)):
                out = out + lut[b0 + db, g0 + dg, r0 + dr] * (wb * wg * wr)
    return out
