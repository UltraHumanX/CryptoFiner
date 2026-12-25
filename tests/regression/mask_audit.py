"""Verify material coverage directly against individual EXR ranks outside Blender."""

import json
import sys
import types
from pathlib import Path

import numpy as np


def audit(crypto, path, layer, report):
    base, width, height, masks, combined = crypto.decode(
        str(path), "CryptoMaterial", min_pixels=1, view_layer=layer
    )
    assert masks, "No material coverage"
    header = crypto.exr.read_header(crypto.exr.read_file(str(path)))
    pairs = crypto.list_layers(header)[base]
    wanted = {name for pair in pairs for name in pair}
    _, channels = crypto.exr.read_channels(str(path), wanted=wanted.__contains__)
    alpha = combined[:, :, 3]
    total = np.zeros_like(alpha)
    ranks = []
    seen = set()
    for id_name, weight_name in pairs:
        ids = channels[id_name].view(np.uint32)
        weight = channels[weight_name].astype(np.float32, copy=False)
        valid = (ids != 0) & (weight > 0) & np.isfinite(weight)
        seen.update(np.unique(ids[valid]).tolist())
        ranks.append((ids, np.where(valid, weight, np.float32(0))))
    assert seen == {m["hash"] for m in masks}, "Material ID missing or added"
    records = []
    for index, m in enumerate(masks):
        expected = np.zeros_like(alpha)
        counts = []
        for ids, weight in ranks:
            hit = ids == m["hash"]
            np.add(expected, weight, out=expected, where=hit)
            counts.append(int(np.count_nonzero(hit & (weight > 0))))
        np.minimum(expected, 1, out=expected)
        actual = np.zeros_like(alpha)
        actual[m["window"]] = m["mask"]
        assert np.array_equal(expected, actual), (m["name"], "coverage differs from EXR")
        total += actual
        covered = actual > 0
        # A detached contribution can be valid (glass, depth of field, thin geometry).
        # Count it separately. Never erase source coverage to make a test pass.
        pad = np.pad(covered, 1)
        neighbors = np.zeros_like(covered)
        for dy in range(3):
            for dx in range(3):
                if (dy, dx) != (1, 1):
                    neighbors |= pad[dy : dy + height, dx : dx + width]
        isolated = covered & ~neighbors
        mixed = covered & (actual < alpha - 1e-6)
        # Highlight tiny islands shared with other materials separately from
        # lone opaque pixels, which can be legitimate fine geometry.
        shared_islands = isolated & mixed
        records.append(
            dict(
                name=m["name"],
                ranks=counts,
                isolated=int(isolated.sum()),
                shared_islands=int(shared_islands.sum()),
                isolated_peak=float(actual[isolated].max(initial=0)),
                mixed=int(mixed.sum()),
                partial_alpha=int((covered & (alpha > 0) & (alpha < 1)).sum()),
            )
        )
        if index < 12 or "lavender" in m["name"].lower():
            dest = report.with_suffix(f".{index:03d}.png")
            crypto.write_png(dest, crypto.quantize(actual, 16))
            records[-1]["file"] = dest.name
            if isolated.any():
                marked = np.repeat(crypto.quantize(actual, 8)[:, :, None], 3, axis=2)
                marked[isolated] = (255, 170, 0)
                marked[shared_islands] = (255, 0, 100)
                crypto.write_png(dest.with_suffix(".points.png"), marked)
    overflow = total - alpha
    summary = dict(
        materials=len(records),
        ranks=len(ranks),
        coverage_matches=True,
        above_alpha=int(np.count_nonzero(overflow > 1e-5)),
        max_excess=float(max(0, overflow.max())),
        isolated=sum(m["isolated"] for m in records),
        lavender=[m for m in records if "lavender" in m["name"].lower()],
    )
    report.write_text(json.dumps(dict(summary=summary, masks=records), indent=2), encoding="utf8")


if __name__ == "__main__":
    root, source, layer, dest = sys.argv[1:]
    # Load the staged runtime modules without executing Blender registration.
    package = types.ModuleType("cfprobe")
    package.__path__ = [root]
    sys.modules["cfprobe"] = package
    from cfprobe import crypto

    assert crypto.native.lib is not None
    audit(crypto, Path(source), layer, Path(dest))
