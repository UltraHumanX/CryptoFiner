"""Compact, top-down equivalent of the compositor's normalized object mask."""
import math

import numpy as np


def factor(mask, window, alpha, feather):
    """Return a float32 factor and its image window, or None for unsupported inputs.

    Blender divides Cryptomatte coverage by the render alpha (safe divide, clamp)
    before applying a separable Gaussian with image-edge extension.
    """
    if not math.isfinite(feather) or not 0 <= feather <= 12:
        return None
    if mask.ndim != 2 or alpha.ndim != 2 or mask.dtype != np.float32 or alpha.dtype != np.float32:
        return None
    if not isinstance(window, tuple) or len(window) != 2:
        return None
    for axis, extent, size in zip(window, alpha.shape, mask.shape):
        if not isinstance(axis, slice):
            return None
        if not isinstance(axis.start, (int, np.integer)) or not isinstance(axis.stop, (int, np.integer)):
            return None
        if axis.step is not None and (not isinstance(axis.step, (int, np.integer)) or axis.step != 1):
            return None
        if not 0 <= axis.start < axis.stop <= extent or size != axis.stop - axis.start:
            return None
    a = alpha[window]
    if not np.isfinite(mask).all() or not np.isfinite(a).all():
        return None
    normalized = np.zeros_like(mask)
    np.divide(mask, a, out=normalized, where=a != 0)
    np.clip(normalized, 0, 1, out=normalized)
    return blur_normalized(normalized, window, alpha.shape, feather)


def blur_normalized(normalized, window, shape, feather):
    """Feather an already validated factor without modifying the light mask."""
    if not math.isfinite(feather) or not 0 <= feather <= 12:
        return None
    radius = math.ceil(feather)
    if not radius:
        return normalized, window
    y, x = window
    height, width = shape
    top, bottom = max(0, y.start - radius), min(height, y.stop + radius)
    left, right = max(0, x.start - radius), min(width, x.stop + radius)
    crop = np.zeros((bottom - top, right - left), np.float32)
    crop[y.start - top:y.stop - top, x.start - left:x.stop - left] = normalized
    offsets = np.arange(-radius, radius + 1, dtype=np.float64)
    weights = np.exp(-4.5 * (offsets / feather) ** 2)
    weights = (weights / weights.sum()).astype(np.float32)
    # The expanded crop has zero edges wherever it doesn't touch the full image.
    # Edge extension therefore works both at the real image boundary and within ROI.
    # Keep one strip in cache. Each pixel retains the original float32
    # multiply, rounding and addition order in both passes.
    rows = min(len(crop), max(1, 65536 // crop.shape[1]))
    scratch = np.empty((rows, crop.shape[1]), np.float32)
    for axis in (1, 0):
        pad = ((radius, radius), (0, 0)) if axis == 0 else ((0, 0), (radius, radius))
        padded = np.pad(crop, pad, mode="edge")
        result = np.zeros_like(crop)
        for start in range(0, len(crop), rows):
            out = result[start:start + rows]
            tmp = scratch[:len(out)]
            for i, weight in enumerate(weights):
                if axis == 0:
                    samples = padded[start + i:start + i + len(out)]
                else:
                    samples = padded[start:start + rows, i:i + crop.shape[1]]
                np.multiply(samples, weight, out=tmp)
                np.add(out, tmp, out=out)
        crop = result
    return crop, (slice(top, bottom), slice(left, right))
