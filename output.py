"""BG Override on straight, display-referred RGBA, top row first.

Blender applies the scene view (including HDR tone mapping) once, before this
step. Paint is display RGB. Match the preview shader's 2.2 display transfer
for blending, keeping the resulting PNG and clipboard pixels straight.
"""
import numpy as np


def active(scene):
    bg = getattr(scene, "ccb_preview", None)
    return bool(bg and bg.enabled and getattr(bg, "include_output", False))


def _gradient(bg, line, points, x, y):
    cx, cy, c, s, length, _ = line
    dx, dy = x - cx, y - cy
    u = (dx * c + dy * s) / length
    v = (dy * c - dx * s) / length
    if bg.kind == "RADIAL":
        t = 2 * np.hypot(u, v)
    elif bg.kind == "ANGULAR":
        t = (np.arctan2(v, u) / (2 * np.pi)) % 1
    elif bg.kind == "DIAMOND":
        t = 2 * (np.abs(u) + np.abs(v))
    else:
        t = .5 + u
    positions = [p[1] for p in points]
    paint = np.empty((*t.shape, 4), np.float32)
    for i, channel in enumerate(zip(*[(*p[2], p[3]) for p in points])):
        paint[..., i] = np.interp(t, positions, channel)
    paint[..., :3] **= 2.2
    paint[..., :3] *= paint[..., 3:]
    return paint


def _image(image):
    if image is None or not all(image.size):
        raise ValueError("Choose a valid background image")
    w, h = image.size
    data = np.empty((h, w, 4), np.float32)
    image.pixels.foreach_get(data.ravel())
    rgb, alpha = data[..., :3], data[..., 3:]
    if image.alpha_mode == "NONE":
        alpha.fill(1)
    np.clip(alpha, 0, 1, out=alpha)
    # Blender's float buffers are scene-linear and associated. Byte buffers
    # expose straight, encoded samples. Filter associated light at soft edges.
    if not image.is_float:
        if image.colorspace_settings.name == "sRGB":
            rgb[:] = np.where(rgb <= .04045, rgb / 12.92, ((rgb + .055) / 1.055) ** 2.4)
        rgb *= alpha
    elif image.alpha_mode == "CHANNEL_PACKED" or image.colorspace_settings.is_data:
        rgb *= alpha
    return data


def _sample(data, x, y, w, h):
    ih, iw = data.shape[:2]
    scale = min(iw / w, ih / h)
    def axis(p, size, source):
        coord = np.clip((p - size / 2) * scale + (source - 1) / 2, 0, source - 1)
        lo = coord.astype(np.intp)
        return lo, np.minimum(lo + 1, source - 1), (coord - lo).astype(np.float32)[..., None]
    x0, x1, fx = axis(x, w, iw)
    y0, y1, fy = axis(y, h, ih)
    def row(index):
        return data[index, x0] * (1 - fx) + data[index, x1] * fx
    return row(y0) * (1 - fy) + row(y1) * fy


def shadow_factor(bg, width, height):
    """Only use a supplied receiver pass on its own background, never on Combined."""
    if not getattr(bg, "shadow_strength", 0.):
        return None
    from . import ops
    session = ops.lighting_for(bg.id_data)
    if session and session.shadow and session.shadow[0].shape == (height, width):
        return session.shadow
    return None


def composite(rgba, bg):
    """Modify only a private display buffer. Selection coverage is already applied."""
    h, w = rgba.shape[:2]
    shadow = shadow_factor(bg, w, h)
    if bg.paint == "GRADIENT":
        from . import grade
        line = grade.gradient_line(bg, (0., 0., 1., 1.), (w, h))
        points = grade.gradient_points(bg)
    elif bg.paint == "IMAGE":
        data = _image(bg.image)
    else:
        paint = np.array((*bg.color_a, 1.), np.float32) ** 2.2
    x = np.arange(w, dtype=np.float32)[None, :] + .5
    for start in range(0, h, 128):
        block = rgba[start:start + 128]
        alpha = block[..., 3:]
        if np.all(alpha == 1):
            continue
        y = h - .5 - np.arange(start, start + len(block), dtype=np.float32)[:, None]
        if bg.paint == "GRADIENT":
            paint = _gradient(bg, line, points, x, y)
        elif bg.paint == "IMAGE":
            paint = _sample(data, x, y, w, h)
        rgb = block[..., :3]
        behind = 1 - alpha
        background = paint[..., :3]
        if shadow:
            factor = np.stack([channel[start:start+len(block)] for channel in shadow], axis=2)
            background = background * (1. + bg.shadow_strength * .01 * (factor - 1.))
        light = rgb ** 2.2 * alpha + background * behind
        alpha += paint[..., 3:] * behind
        np.divide(light, alpha, out=light, where=alpha > 0)
        np.clip(light, 0, 1, out=light)
        np.power(light, 1 / 2.2, out=rgb, where=behind > 0)
