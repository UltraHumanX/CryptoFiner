"""Cycles reference mixer for untransformed EXR PassSnapshot planes."""

from typing import NamedTuple

import numpy as np


_FAMILIES = ("Diffuse", "Glossy", "Transmission")
REQUIRED = tuple(f"{family} {suffix}" for family in _FAMILIES
                 for suffix in ("Direct", "Indirect", "Color")) + ("Emission",)
TRANSMISSION = ("Transmission Direct", "Transmission Indirect", "Transmission Color")
EMBEDDED = tuple(name for name in REQUIRED if name not in TRANSMISSION)
_SOURCES = {
    f"{family.lower()}_{kind.lower()}": (f"{family} {kind}", f"{family} Color")
    for family in _FAMILIES for kind in ("Direct", "Indirect")
}
_SOURCES["emission"] = ("Emission", None)
KEYS = tuple(_SOURCES)
_UNITY = (1., 1., 1.)
_TILE_PIXELS = 65536
_FULL_WEIGHT = 1. - 1e-5
_PEAK_LIMIT = 1. / 255


class PassProfile(NamedTuple):
    """Source measurements, independent of the current gain, tint or mute."""
    influence: dict
    main: frozenset
    available: frozenset

    def visible(self, item, expanded):
        if expanded or self.main == self.available:
            return self.available
        # A saved adjustment must stay reachable after the next render.
        return self.main.union(k for k in self.available - self.main
                               if getattr(item, "light_muted_" + k)
                               or getattr(item, "light_" + k) != 100.
                               or tuple(getattr(item, "light_color_" + k)) != _UNITY)


def _rgb_energy(rgba, mask):
    # Gather each RGBA32F pixel as one 16-byte record. Boolean indexing RGB
    # directly builds row/column index arrays per selection. Unpack before
    # taking abs so the float64 sum sees the same contiguous RGB order.
    pixels = rgba.view("V16")[..., 0][mask]
    rgb = pixels.view(np.float32).reshape(-1, 4)[:, :3]
    return np.abs(rgb).sum(dtype=np.float64)


class Mixer:
    """Keep immutable source views and render every edit from the original.

    Inputs must be validated, aligned Cycles planes from PassCache. The caller
    owns engine selection and must disable denoising before rendering the EXR.
    """

    def __init__(self, snapshot, *, transmission=True, check=lambda: None):
        shape = snapshot.combined[0].shape
        required = REQUIRED if transmission else EMBEDDED
        for name in required:
            planes = snapshot.passes.get(name, ())
            if len(planes) != 3 or any(p.shape != shape for p in planes):
                raise ValueError(f"Missing or unaligned Cycles pass: {name}")
        if len(snapshot.combined) != 4 or any(p.shape != shape for p in snapshot.combined):
            raise ValueError("Incomplete or unaligned Combined")
        self.base = np.empty((*shape, 4), dtype=np.float32)
        for c, plane in enumerate(snapshot.combined):
            self.base[..., c] = plane[::-1]
        self.base.setflags(write=False)
        self._rows = max(1, _TILE_PIXELS // shape[1])
        # Selection needs the original illumination even in channels where
        # albedo was zero. Keep views of the decoded planes, never divide by RGB.
        self._diffuse = {name: snapshot.passes[name] for name in
                         ("Diffuse Color", "Diffuse Direct", "Diffuse Indirect")}
        self.palettes = ()
        self._planes = {}
        self.active = set()
        for key, (name, color) in _SOURCES.items():
            if name not in required:
                continue
            for c, plane in enumerate(snapshot.passes[name]):
                tint = snapshot.passes[color][c] if color else None
                # Check support without rounding tiny nonzero products to zero.
                for y in range(0, shape[0], self._rows):
                    check()
                    rows = slice(y, y + self._rows)
                    mask = plane[rows] != 0
                    if tint is not None:
                        mask &= tint[rows] != 0
                    if mask.any():
                        self.active.add(key)
                        self._planes[key, c] = (plane[::-1], None if tint is None else tint[::-1])
                        break

    def palette(self, mask):
        from . import selection_colors
        return selection_colors.palette(self._diffuse["Diffuse Color"], mask, self.base[::-1, :, 3])

    def diffuse(self, name, window):
        """Raw bottom-up pass. Diffuse Color carries film alpha for key matching."""
        result = np.zeros_like(self.base[window], order="C")
        for c, plane in enumerate(self._diffuse[name]):
            result[..., c] = plane[::-1][window]
        if name == "Diffuse Color":
            result[..., 3] = self.base[..., 3][window]
        return result

    def sample(self, mask, x, y):
        """Read a single original albedo texel in bottom-up Viewer coordinates."""
        weight, (ys, xs) = mask
        row = self.base.shape[0] - 1 - y
        if not (ys.start <= row < ys.stop and xs.start <= x < xs.stop
                and weight[row-ys.start, x-xs.start] >= .5):
            return None
        from . import selection_colors
        raw = np.array([plane[row, x] for plane in self._diffuse["Diffuse Color"]], np.float32)
        rgb = tuple(map(float, np.maximum(selection_colors.straighten(raw, self.base[y, x, 3]), 0.)))
        return rgb if max(rgb) > .001 else None

    def contribution(self, key, window):
        """Pack one bottom-up scene-linear crop for an immutable RGBA32F upload.

        Round the Color product at the same point as Cycles' Vector Math node.
        No gain, coverage, or Combined alpha is baked into this shared texture.
        """
        if key not in _SOURCES:
            raise ValueError(f"Unknown Cycles pass: {key}")
        result = np.zeros_like(self.base[window], order="C")
        for c in range(3):
            if (key, c) in self._planes:
                light, tint = self._planes[key, c]
                if tint is None:
                    result[..., c] = light[window]
                else:
                    np.multiply(light[window], tint[window], dtype=np.float32, out=result[..., c])
        return result

    def _terms(self, gains, solo):
        if solo is not None and solo not in _SOURCES:
            raise ValueError(f"Unknown solo pass: {solo}")
        for key, gain in gains.items():
            if key not in _SOURCES or np.shape(gain) != (3,) or not np.isfinite(gain).all():
                raise ValueError(f"Invalid Cycles gain: {key}")

        # Fixed summation order independent of mapping insertion or gesture history.
        terms = [[], [], []]
        for key in ((solo,) if solo else KEYS):
            for c, gain in enumerate(gains.get(key, _UNITY)):
                scale = float(gain) - (0. if solo else 1.)
                if scale and (key, c) in self._planes:
                    terms[c].append((*self._planes[key, c], scale))
        return terms

    def render(self, gains, solo=None):
        """Return bottom-up RGBA. Neutral returns the original read-only base."""
        terms = self._terms(gains, solo)
        if not solo and not any(terms):
            return self.base

        height, width = self.base.shape[:2]
        result = np.empty_like(self.base)
        # Two bounded scratch planes. Round once, after all scene-linear deltas.
        scratch = np.empty((2, min(height, self._rows), width), dtype=np.float64)
        with np.errstate(over="raise", invalid="raise"):
            for y in range(0, height, self._rows):
                rows = slice(y, y + self._rows)
                out = result[rows]
                total, term = scratch[:, :len(out)]
                out[..., 3] = self.base[rows, :, 3]
                for c, edits in enumerate(terms):
                    if not edits:
                        out[..., c] = 0 if solo else self.base[rows, :, c]
                        continue
                    if solo:
                        total.fill(0)
                    else:
                        total[:] = self.base[rows, :, c]
                    for light, tint, scale in edits:
                        if tint is None:
                            np.multiply(light[rows], scale, dtype=np.float64, out=term)
                        else:
                            np.multiply(light[rows], tint[rows], dtype=np.float64, out=term)
                            term *= scale
                        total += term
                    out[..., c] = total
        return result

    def render_objects(self, edits, masks, solo=None):
        """Apply cropped, top-down gradient_mask.factor weights to pass deltas.

        For solo=(index, key), RGB shows only that object's weighted, edited
        contribution. Alpha always comes from the original Combined.
        """
        height, width = self.base.shape[:2]
        tiles = {}
        for index in (sorted(edits) if solo is None else (solo[0],)):
            if not 0 <= index < len(masks):
                raise ValueError(f"Unknown object index: {index}")
            terms = self._terms(edits.get(index, {}), None if solo is None else solo[1])
            if not any(terms):
                continue
            weight, (ys, xs) = masks[index]
            start, end = height - ys.stop, height - ys.start
            for y in range(start // self._rows * self._rows, end, self._rows):
                lo, hi = max(start, y), min(end, y + self._rows)
                w = weight[::-1][lo-start:hi-start]
                if w.any():
                    tiles.setdefault(y, []).append((lo, hi, xs, w, terms))
        if solo is None and not tiles:
            return self.base
        result = self.base.copy()
        if solo is not None:
            result[..., :3] = 0
        # Round once after all overlapping objects. Only visit occupied tiles.
        scratch = np.empty((2, min(height, self._rows), width), dtype=np.float64)
        with np.errstate(over="raise", invalid="raise"):
            for objects in tiles.values():
                top = min(item[0] for item in objects)
                bottom = max(item[1] for item in objects)
                left = min(item[2].start for item in objects)
                right = max(item[2].stop for item in objects)
                out = result[top:bottom, left:right]
                total, term = scratch[:, :bottom-top, :right-left]
                for c in range(3):
                    total[:] = out[..., c]
                    for lo, hi, xs, weight, terms in objects:
                        if not terms[c]:
                            continue
                        region = slice(lo, hi), xs
                        target = total[lo-top:hi-top, xs.start-left:xs.stop-left]
                        delta = term[:hi-lo, :weight.shape[1]]
                        covered = weight != 0
                        for light, tint, scale in terms[c]:
                            if tint is None:
                                np.multiply(light[region], scale, dtype=np.float64, out=delta)
                            else:
                                np.multiply(light[region], tint[region], dtype=np.float64, out=delta)
                                delta *= scale
                            delta *= weight
                            np.add(target, delta, out=target, where=covered)
                    out[..., c] = total
        return result

    def influence(self, masks, *, check=lambda: None):
        """Original interior energy ratios, including faint and mixed samples."""
        return [p.influence for p in self.analyze(masks, check=check)]

    def analyze(self, masks, *, check=lambda: None):
        """Measure ratios and row visibility together, once on the read worker.

        A Cycles light plane covers the entire image. Mixed Cryptomatte pixels
        cannot identify which surface supplied that light. Prefer fully owned
        pixels even on transparent film, or the strongest coverage of a thin
        subject. Keep every nonzero masked signal accessible in the full list.
        """
        result = []
        for weight, (ys, xs) in masks:
            check()
            combined = self.base[::-1][ys, xs]
            alpha = combined[..., 3]
            interior = False
            strongest = 0.
            for y in range(0, len(weight), self._rows):
                check()
                rows = slice(y, y + self._rows)
                w, a = weight[rows], alpha[rows]
                strongest = max(strongest, float(w.max(where=a>0, initial=0.)))
                interior |= bool(((w >= .99) & (a >= .99)).any())
                if interior and strongest >= _FULL_WEIGHT:
                    break
            trusted = _FULL_WEIGHT if strongest >= _FULL_WEIGHT else strongest*.9
            sums = dict.fromkeys(KEYS, 0.)
            peaks = dict.fromkeys(KEYS, 0.)
            available = set()
            denominator = 0.
            energy = 0.
            count = 0
            for y in range(0, len(weight), self._rows):
                check()
                rows = slice(y, y + self._rows)
                w, a = weight[rows], alpha[rows]
                covered = (w > 0) & (a > 0)
                columns = np.flatnonzero(covered.any(axis=0))
                if not len(columns):
                    continue
                # Preserve the measured .99 interior ratio and reduction order.
                select = (w >= .99) & (a >= .99) if interior else covered
                rgba = combined[rows]
                subtotal = _rgb_energy(rgba, select)
                denominator += subtotal
                own = covered & (w >= trusted)
                count += np.count_nonzero(own)
                energy += subtotal if np.array_equal(own, select) else _rgb_energy(rgba, own)
                left, right = columns[0], columns[-1] + 1
                select = select[:, left:right]
                own = own[:, left:right]
                covered = covered[:, left:right]
                full = select.all()
                # Reuse compact row-major indices across channels on sparse
                # strips. Dense masks are faster with NumPy's boolean gather.
                sparse = not full and np.count_nonzero(select) < select.size // 2
                indices = np.flatnonzero(select) if sparse else None
                region = (slice(ys.start + y, min(ys.stop, ys.start + y + self._rows)),
                          slice(xs.start + left, xs.start + right))
                for (key, c), (light, tint) in self._planes.items():
                    source = light[::-1][region]
                    if tint is None:
                        values = source.astype(np.float64)
                    else:
                        values = np.multiply(source, tint[::-1][region], dtype=np.float64)
                    np.abs(values, out=values)
                    if peaks[key] <= _PEAK_LIMIT:
                        if not values.max():
                            continue
                        peak = float(values.max(where=own, initial=0.))
                        peaks[key] = max(peaks[key], peak)
                        if key not in available and (peak or values.max(where=covered, initial=0.)):
                            available.add(key)
                    if sparse:
                        sums[key] += values.ravel()[indices].sum()
                    else:
                        sums[key] += values.sum() if full else values[select].sum()
            ratios = {k: float(v / denominator) if denominator else 0. for k, v in sums.items()}
            # Use local contrast for dark subjects and cap the threshold for
            # HDR. A small highlight can matter even at a tiny energy ratio.
            floor = min(_PEAK_LIMIT, .01 * energy / max(1, 3 * count))
            main = frozenset(k for k in available if peaks[k] > floor)
            result.append(PassProfile(ratios, main, frozenset(available)))
        return result
