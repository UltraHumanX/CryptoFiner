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
    y, x = window
    if not (y.step in (None, 1) and x.step in (None, 1)
            and 0 <= y.start < y.stop <= alpha.shape[0]
            and 0 <= x.start < x.stop <= alpha.shape[1]
            and mask.shape == (y.stop - y.start, x.stop - x.start)):
        return None
    a = alpha[window]
    if not np.isfinite(mask).all() or not np.isfinite(a).all():
        return None
    radius = math.ceil(feather)
    normalized = np.zeros_like(mask)
    np.divide(mask, a, out=normalized, where=a != 0)
    np.clip(normalized, 0, 1, out=normalized)
    if radius == 0:
        return normalized, window

    height, width = alpha.shape
    top, bottom = max(0, y.start - radius), min(height, y.stop + radius)
    left, right = max(0, x.start - radius), min(width, x.stop + radius)
    crop = np.zeros((bottom - top, right - left), np.float32)
    crop[y.start - top:y.stop - top, x.start - left:x.stop - left] = normalized
    offsets = np.arange(-radius, radius + 1, dtype=np.float64)
    weights = np.exp(-4.5 * (offsets / feather) ** 2)
    weights = (weights / weights.sum()).astype(np.float32)
    # The expanded crop has zero edges wherever it doesn't touch the full image.
    # Edge extension therefore works both at the real image boundary and within ROI.
    for axis in (1, 0):
        pad = ((radius, radius), (0, 0)) if axis == 0 else ((0, 0), (radius, radius))
        padded = np.pad(crop, pad, mode="edge")
        result = np.zeros_like(crop)
        for i, weight in enumerate(weights):
            samples = padded[i:i + crop.shape[0], :] if axis == 0 else padded[:, i:i + crop.shape[1]]
            result += weight * samples
        crop = result
    return crop, (slice(top, bottom), slice(left, right))
