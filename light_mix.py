"""Cycles reference mixer for untransformed EXR PassSnapshot planes."""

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
        """Per pass, sum(abs(contribution RGB)) / sum(abs(Combined RGB)).

        Select pixels with weight and alpha >= .99. If none qualify, use all
        pixels with positive weight and alpha. Each selected pixel counts once.
        Empty or black selections report zero for every key.
        """
        result = []
        for weight, (ys, xs) in masks:
            check()
            combined = self.base[::-1][ys, xs]
            alpha = combined[..., 3]
            interior = False
            for y in range(0, len(weight), self._rows):
                check()
                rows = slice(y, y + self._rows)
                if ((weight[rows] >= .99) & (alpha[rows] >= .99)).any():
                    interior = True
                    break
            sums = dict.fromkeys(KEYS, 0.)
            denominator = 0.
            for y in range(0, len(weight), self._rows):
                check()
                rows = slice(y, y + self._rows)
                w, a = weight[rows], alpha[rows]
                select = (w >= .99) & (a >= .99) if interior else (w > 0) & (a > 0)
                columns = np.flatnonzero(select.any(axis=0))
                if not len(columns):
                    continue
                denominator += np.abs(combined[rows, :, :3][select]).sum(dtype=np.float64)
                # Trim only completely empty columns at either end of this strip.
                # The selected samples and the reduction order stay identical.
                left, right = columns[0], columns[-1] + 1
                select = select[:, left:right]
                region = (slice(ys.start + y, min(ys.stop, ys.start + y + self._rows)),
                          slice(xs.start + left, xs.start + right))
                for (key, c), (light, tint) in self._planes.items():
                    values = light[::-1][region][select].astype(np.float64)
                    if tint is not None:
                        values *= tint[::-1][region][select]
                    np.abs(values, out=values)
                    sums[key] += values.sum()
            result.append({k: float(v / denominator) if denominator else 0. for k, v in sums.items()})
        return result
