"""Object-local albedo swatches. Palette extraction runs on the EXR reader."""

import colorsys
import math

import numpy as np


LIMIT = 8
MIN_ALPHA = 1.e-6
FIELDS = ("source_color", "replacement", "tolerance", "softness", "strength",
          "hue_shift", "chroma", "lightness")


def straighten(rgb, alpha):
    """Unassociate a writable float32 key buffer, never the light contribution."""
    valid = np.asarray(alpha, dtype=np.float32) > MIN_ALPHA
    rgb[~valid] = 0.
    np.divide(rgb, np.asarray(alpha)[..., None], out=rgb, where=valid[..., None])
    return rgb


def palette(planes, mask, alpha=None):
    """Return real diffuse samples, not averages of unrelated surface colors.

    Bound the sample grid even for large EXRs. Avoid edge mixtures, empty
    coverage, zero diffuse response and the long tail of almost identical
    shades. Plane and mask windows here are both top-down.
    """
    coverage, region = mask
    steps = tuple(slice(None, None, max(1, math.ceil(size / 128))) for size in coverage.shape)
    weights = coverage[steps]
    if alpha is not None:
        opacity = alpha[region][steps]
        weights = np.where(opacity > MIN_ALPHA, weights, 0.)
    solid = weights >= .95
    if not solid.any():
        solid = weights >= .5
    if not solid.any():
        return ()
    rgb = np.stack([plane[region][steps][solid] for plane in planes], axis=1).astype(np.float32)
    if alpha is not None:
        straighten(rgb, opacity[solid])
    rgb = rgb[(rgb.max(axis=1) > .001) & np.isfinite(rgb).all(axis=1)]
    if not len(rgb):
        return ()
    np.maximum(rgb, 0., out=rgb)
    # Quantize only for ranking. Keep full precision in the actual key.
    roots = np.sqrt(rgb)
    bins = np.minimum(roots * 24., 31.).astype(np.int32)
    ids = (bins[:, 0]*32 + bins[:, 1])*32 + bins[:, 2]
    values, counts = np.unique(ids, return_counts=True)
    selected = []
    for k in np.argsort(-counts, kind="stable")[:96]:
        if counts[k] < len(rgb) * .001:
            break
        indices = np.flatnonzero(ids == values[k])
        samples = roots[indices]
        center = samples.mean(axis=0)
        if any(np.sum((center - roots[j])**2) < .105**2 for j in selected):
            continue
        selected.append(indices[np.argmin(np.sum((samples - center)**2, axis=1))])
        if len(selected) == LIMIT:
            break
    return tuple(tuple(map(float, rgb[i])) for i in selected)


def display(source):
    # Match the COLOR_GAMMA property storage so picking a swatch is neutral.
    return tuple(float(np.float32(12.92*v if v <= .0031308 else
                                 1.055*min(v, 1.)**(1./2.4)-.055)) for v in source)


def replacement(rule):
    rgb = tuple(rule.replacement)
    if not (rule.hue_shift or rule.chroma or rule.lightness):
        return rgb
    hue, light, saturation = colorsys.rgb_to_hls(*rgb)
    def adjust(value, amount):
        return value + (1.-value if amount > 0 else value)*amount*.01
    return colorsys.hls_to_rgb((hue + rule.hue_shift/360.) % 1.,
                              adjust(light, rule.lightness), adjust(saturation, rule.chroma))


def bounds(rule):
    return rule.tolerance*.01, max(.0001, rule.softness*.01)


def active_color(rule, source, original=None):
    """Share the exact neutral-rule test between the mixer and the palette."""
    if not rule.strength or max(source) <= .001:
        return None
    rgb = replacement(rule)
    if original is None:
        original = display(source)
    return rgb if rgb != original else None


def edit(item):
    """Immutable GPU and compositor parameters. A neutral object costs no pass."""
    rules = []
    for rule in getattr(item, "selections", ()):
        source = tuple(rule.source_color)
        rgb = active_color(rule, source)
        if rgb is None:
            continue
        from .grade import _linear, light_gain
        target = tuple(_linear(v) for v in rgb)
        rules.append((source, target, *bounds(rule), rule.strength*.01))
        if len(rules) == LIMIT:
            break
    if rules:
        def gains(key):
            if not item.light_enabled:
                return (1., 1., 1.)
            gain = light_gain(item, "diffuse_" + key)*.01
            return tuple(_linear(v)*gain for v in getattr(item, "light_color_diffuse_" + key))
        return gains("direct"), gains("indirect"), tuple(rules)
    return ()
