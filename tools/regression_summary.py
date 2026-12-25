"""Summarize a finished run offline. No Blender startup or GPU readback."""

import json
import statistics
import sys
from pathlib import Path


def load(path):
    return json.loads(path.read_text(encoding="utf8"))


def metrics(data):
    rows = {}
    for g in data.get("gestures", []):
        key = f"drag-{len(rows) + 1}-{g['key']}"
        rows[key] = g
    for row in data.get("layers", []):
        rows[f"{row['paint']}-{row['count']}"] = row
    return rows


def compare_control(folder, case, builds, summary, lines):
    backend = next(iter(builds))
    ref, row = [load(folder / f"{key}-{case}.json") for key in (backend, "repeat")]
    if not ref.get("input_sha256") or any(
        ref.get(field) != row.get(field)
        for field in ("input_sha256", "devices", "renderer", "blender")
    ):
        raise ValueError("Different source render or environment")
    if row["dll"] != builds[backend]["sha256"] or not row["ok"]:
        raise ValueError("Invalid repeat")
    if len(row["delta"]) != {"pixels": 32, "uv": 6, "layers": 10}[case]:
        raise ValueError("Missing frames")
    key = "repeat"
    if case == "pixels" and "gradient_trace" in ref:
        left, right = ref["gradient_trace"], row["gradient_trace"]
        if (
            len(left) != 4
            or len(right) != 4
            or any(len(t[field]) != 8 for t in left + right for field in ("replay", "controls"))
        ):
            raise ValueError("Incomplete gradient replay")
        trace = {
            "initial_replay_vs_live": sum(
                x != y
                for t, g in zip(left, ref["gestures"])
                for x, y in zip(t["replay"], g["samples"])
            ),
            "viewer_changed": sum(t["viewer_changed"] for t in right),
            "viewer_max": max(t["viewer_max"] for t in right),
            "under_differences": sum(a["under"] != b["under"] for a, b in zip(left, right)),
            "operation_differences": sum(
                a["operations"] != b["operations"] for a, b in zip(left, right)
            ),
        }
        for field in ("controls", "replay"):
            trace[field + "_differences"] = sum(
                x != y for a, b in zip(left, right) for x, y in zip(a[field], b[field])
            )
        summary.setdefault("gradient_trace", {})[key] = trace
        if "fixed_under" in left[0]:
            if any(len(t["fixed_under"]) != 8 for t in left + right):
                raise ValueError("Incomplete fixed underlay replay")

            def differences(a, b, field):
                return sum(
                    x != y
                    for first, second in zip(a, b)
                    for x, y in zip(first["fixed_under"], second[field])
                )

            trace["fixed_under_differences"] = differences(left, right, "fixed_under")
            trace["initial_fixed_vs_live"] = differences(left, ref["gestures"], "samples")
            lines.append(
                f"{key} vs initial run with shared Viewer and underlay: "
                f"{trace['fixed_under_differences']}/32 different frames, "
                f"initial run self-check {trace['initial_fixed_vs_live']}/32"
            )
            if trace["fixed_under_differences"] or trace["initial_fixed_vs_live"]:
                summary["errors"][key + "-fixed-under"] = "Fixed underlay replay mismatch"
        lines.append(
            f"{key} gradient vs initial run: {trace['viewer_changed']} Viewer pixels differ, "
            f"{trace['controls_differences']}/32 controls differ, "
            f"{trace['replay_differences']}/32 frames differ with shared Viewer"
        )
        if trace["replay_differences"] or trace["controls_differences"]:
            summary["errors"][key + "-replay"] = "Gradient controls or fixed-input replay differ"
    if case == "uv" and "live_input" in row:
        summary["live_input"] = row["live_input"]
        lines.append(f"Live Combined changed at {row['live_input']['changed']} pixels, "
                     f"export differences outside those pixels {row['live_input']['outside']}")
    for export in [False, True] if case == "uv" else [False]:
        label = key + "-" + ("export" if export else case)
        samples = [v for k, v in row["delta"].items() if k.startswith("export-") == export]
        count = sum(v["pixels"] for v in samples)
        changed = sum(v["changed"] for v in samples)
        mismatch = sum(not v["identical"] for v in samples)
        stats = dict(
            frames=len(samples),
            different_frames=mismatch,
            pixels=count,
            changed=changed,
            changed_pct=100 * changed / count,
            over_8bit=sum(v["over_8bit"] for v in samples),
            mean_abs=sum(v["mean_abs"] * v["pixels"] for v in samples) / count,
            max_abs=max(v["max_abs"] for v in samples),
            alpha_max=max(v["alpha_max"] for v in samples),
        )
        summary.setdefault("pixel_deltas_vs_initial", {})[label] = stats
        lines.append(
            f"{label} vs initial run: {mismatch}/{len(samples)} frames differ, "
            f"{changed}/{count} pixels ({stats['changed_pct']:.6g}%), "
            f"MAE {stats['mean_abs']:.6g}, max {stats['max_abs']:.6g}, alpha max {stats['alpha_max']:.6g}"
        )
        if mismatch:
            summary["errors"][label] = "initial run repeat is not bit-exact"


def summarize(folder):
    state = load(folder / "progress.json")
    errors = state["errors"].copy()
    warnings = []
    builds = state["builds"]
    backend = state["backend"]
    lines = [f"{backend} | native library {builds[backend]['bytes']} bytes"]
    summary = dict(
        builds=builds,
        cases={},
        warnings=warnings,
        errors=errors,
        git=state["git"],
        run=folder.name,
        selected=state["cases"],
        scene=state["scene"],
        core_sha256=state["core_sha256"],
        skipped=state["skipped"],
    )
    peaks = {"peak_rss_mb": 0, "board_mb": 0}
    expected = (
        [backend + "-native", "bench", "m03", "m04"]
        + [backend + "-" + c for c in state["cases"]]
        + ["repeat-" + c for c in state["controls"]]
    )
    for label in expected:
        if label not in state["passed"] and label not in errors and label not in state["skipped"]:
            errors[label] = "Missing or interrupted check"
    for label in state["skipped"]:
        lines.append(f"SKIP {label} because the reference failed")
    if "bench" in state["passed"]:
        bench = load(folder / "bench.json")
        if len(bench["ms"]) != 11 or set(bench["ms"]) != set(bench["digests"]):
            errors["bench"] = "Incomplete native checks"
        summary["native_ms"] = {k: round(statistics.median(v), 4) for k, v in bench["ms"].items()}
        lines.append(f"Native medians (ms): {summary['native_ms']}")
    matched = 0
    for case in state["cases"]:
        labels = [backend + "-" + case]
        if labels[0] not in state["passed"]:
            continue
        if case in state["controls"] and "repeat-" + case in state["passed"]:
            labels.append("repeat-" + case)
            try:
                compare_control(folder, case, builds, summary, lines)
            except (OSError, ValueError, TypeError, KeyError, ZeroDivisionError) as exc:
                errors[case + "-control"] = str(exc)
        names = [backend, "repeat"][: len(labels)]
        try:
            results = [load(folder / (k + ".json")) for k in labels]
        except (OSError, ValueError) as exc:
            errors[case] = f"Cannot read evidence: {exc}"
            continue
        for key, data in zip(names, results):
            lit = data.get("light_stack", {})
            if case in state.get("lit_cases", []) and not (
                lit.get("active") and lit.get("changed", 0) > 0 and lit.get("draws", 0) >= 90
                and lit.get("gain", 100.) != 100.
            ):
                errors[key + "-" + case + "-light"] = "Missing active light pass evidence"
            if lit:
                summary.setdefault("lit_cases", {})[key + "-" + case] = lit
                lines.append(f"{key} {case} / {lit['target']} / {lit['key']} {lit['gain']:.1f}%, "
                             f"{lit['draws']} light frames, {lit['previews']} lit replays")
            if data.get("motion"):
                summary.setdefault("motion", {})[key + "-" + case] = data["motion"]
                for move in data["motion"]:
                    if move["over100"]:
                        errors[key + "-" + case + "-motion"] = "Input gap over 100 ms"
                    elif move["over33"]:
                        warnings.append(f"{case} {move['control']} gap {move['worst_ms']} ms")
            if "viewer_stats" in data:
                mask = data["mask_audit"]
                summary.setdefault("mask_audit", {})[case] = mask
                lines.append(
                    f"{case} EXR: {mask['materials']} material masks matched, {mask['isolated']} isolated pixels, {mask['above_alpha']} above alpha"
                )
                if mask["above_alpha"]:
                    warnings.append(
                        f"{case} coverage exceeds alpha at {mask['above_alpha']} pixels"
                    )
                v = data["viewer_stats"]
                summary.setdefault("viewer_stats", {})[key + "-" + case] = v
                lines.append(
                    f"{key} {v['samples']} spp: {v['isolated_bright']} isolated bright pixels, {v['partial_bright']} on partial alpha"
                )
            if case == "pixels" and "readback" in data.get("timer", {}):
                summary.setdefault("diagnostic_readback_ms", {})[key] = data["timer"]["readback"][
                    "worst"
                ]
                lines.append(
                    f"{key} diagnostic readback max gap {data['timer']['readback']['worst']} ms"
                )
            if case in ("uv", "layers"):
                hover = [ms for row in data.get("layers", []) for ms in row.get("hover_ms", [])]
                if hover:
                    summary.setdefault("hover_max_ms", {})[key + "-" + case] = max(hover)
                    if max(hover) > 180:
                        warnings.append(f"{key} {case} blend hover {max(hover)} ms")
            if not data.get("ok") or data.get("error"):
                errors[key + "-" + case] = "Invalid result"
            if case == "advanced":
                fields = ("target", "controls", "changed", "outside_max", "alpha_exact", "reset_exact",
                          "bypass_exact", "tint_changed", "wheel_draws", "light_motion", "predicted_vs_commit")
                summary["advanced"] = {name: data.get(name) for name in fields}
                if (not data.get("changed") or data.get("outside_max") != 0.
                        or not all(data.get(field) for field in fields[4:])):
                    errors[key + "-advanced"] = "Missing object lighting checks"
                motion = data.get("light_motion", {})
                summary["advanced"].update(pass_drags=data.get("pass_drags"), raw_max=data.get("raw_max"))
                if motion:
                    lines.append(f"Light preview {motion['draws']} draws / {motion['samples']} events, "
                                 f"{motion['distinct']} value changes, "
                                 f"p95 {motion['p95_ms']:.2f} ms, worst {motion['worst_ms']:.2f} ms")
                lines.append(f"Advanced Edit on {data.get('target')}, changed {data.get('changed')} pixels, "
                             f"max outside mask {data.get('outside_max')}")
                selection = data.get("selection")
                if selection:
                    summary["advanced"]["selection"] = selection
                    lines.append(f"Selection Colors on {selection.get('target')}, "
                                 f"{selection.get('colors')} colors, {selection.get('draws')} draws, "
                                 f"after release {selection.get('after_max_ms')} ms, "
                                 f"raw max {selection.get('raw_max')}")
                    difference = selection.get("preview", {}).get("over_8bit")
                    if difference:
                        warnings.append(f"Selection preview differs from commit by more than 1/255 "
                                        f"on {difference} pixels")
                    if selection.get("after_max_ms", 0) > 100:
                        warnings.append("Selection release exceeded 100 ms")
            if case == "shadow":
                if not data.get("shadow_catcher"):
                    errors[key + "-shadow"] = "Missing Shadow Catcher evidence"
                else:
                    summary["shadow_catcher"] = data["shadow_catcher"]
            if case == "light":
                light = data.get("light", {})
                if light.get("engine") != "CYCLES" or not light.get("groups"):
                    errors[key + "-light"] = "Missing Cycles pass checks"
                else:
                    summary["light"] = light
                    lines.append(f"Cycles RGB passes: {len(light['groups'])}, cold {light['cold_ms']} ms, cached {light['hit_ms']} ms")
            if case == "cache":
                checked = data.get("cache_parity", [])
                summary["cache_parity"] = checked
                if len(set(checked)) < 3:
                    errors[key + "-cache"] = "Missing independent cache comparisons"
                lines.append(f"Full replay matches: {len(checked)} revisions")
            if case == "edges":
                summary.setdefault("edges", {})[key] = data.get("edges")
                if not data.get("edges"):
                    errors[key + "-edges"] = "Missing edge checks"
                else:
                    lines.append(f"{key} edges: {data['edges']}")
            if (
                case not in ("adjustments", "safety", "edges", "light", "shadow")
                and data.get("dll") != builds[backend]["sha256"]
            ):
                errors[key + "-" + case] = "Invalid result or DLL"
            for field in peaks:
                peaks[field] = max(peaks[field], data.get(field, 0))
        a, b = results[0], results[-1]
        for field in (
            "renderer",
            "input_sha256",
            "devices",
            "blender",
            "output_pixels",
            "frame",
            "proxy",
            "resolution",
            "undo_redo",
        ):
            if a.get(field) != b.get(field):
                errors[case + "-" + field] = f"Different {field}"
        left, right = metrics(a), metrics(b)
        if left.keys() != right.keys():
            errors[case] = "Different layer or gesture cases"
        if case in ("drag", "pixels", "quality") and len(left) != 4:
            errors[case] = "Missing gestures"
        if case in ("uv", "layers") and len(left) != (2 if case == "uv" else 5):
            errors[case] = "Missing layer tests"
        if case == "uv" and any(len(row.get("output_pixels", [])) != 2 for row in (a, b)):
            errors[case] = "Missing full-resolution images"
        if case in ("uv", "layers", "pixels"):
            if not (a.get("input_sha256") and b.get("input_sha256")):
                errors[case + "-input"] = "Missing source render digest"
            summary.setdefault("source_renders", {})[case] = [
                row.get("input_sha256") for row in (a, b)
            ]
            field, samples = ("samples", 8) if case == "pixels" else ("pixels", 2)
            if any(len(row.get(field, [])) != samples for row in [*left.values(), *right.values()]):
                errors[case] = "Missing GPU samples"
        aggregates = []
        if case == "response":
            fields = (
                "png_ms",
                "toggle_ms",
                "mask_ms",
                "max_frame_gap_ms",
                "reset_ms",
                "different_pixels",
            )
            if backend == "metal-arm64":
                fields = tuple(field for field in fields if field != "max_frame_gap_ms")
            if any(field not in row for field in fields for row in (a, b)):
                errors[case] = "Missing response data"
                continue
            summary["cases"][case] = {
                key: {field: row[field] for field in fields} for key, row in zip(names, results)
            }
            for key, row in zip(names, results):
                if row["different_pixels"]:
                    errors[key + "-response"] = "Output differs from reference"
                if row.get("max_frame_gap_ms", 0) > 100:
                    warnings.append(f"{key} response gap >100ms")
        for key, data in zip(names, results):
            intervals = [v for row in metrics(data).values() for v in row["intervals_ms"]]
            if not intervals:
                if case in ("drag", "quality", "pixels", "uv", "layers"):
                    errors[key + "-" + case] = "Missing draw intervals"
                continue
            values = sorted(intervals)
            count = sum(r["draws"] for r in metrics(data).values())
            total = sum(r.get("requested", 120 if "key" in r else 32) for r in metrics(data).values())
            item = {
                "updates": count,
                "requested": total,
                "updates_per_second": round(1000 / statistics.mean(values), 1),
                "p95_ms": round(values[(95 * len(values) - 1) // 100], 2),
                "worst_ms": round(max(values), 2),
                "over33": sum(x > 33 for x in values),
                "over100": sum(x > 100 for x in values),
            }
            if count < total:
                warnings.append(f"{key} {case}: {count}/{total} updates")
            if item["over100"] or count < total * 0.90:
                errors[key + "-" + case] = "Severe preview stall or missed draws"
            elif item["over33"]:
                warnings.append(f"{key} {case}: {item['over33']} gaps >33ms")
            aggregates.append(item)
        for label in left.keys() & right.keys() if len(results) == 2 else []:
            for field in ("samples", "pixels"):
                x, y = left[label].get(field, []), right[label].get(field, [])
                if x != y:
                    errors[case + "-" + label] = "Different GPU pixel hashes"
                else:
                    matched += len(x)
        if aggregates:
            summary["cases"][case] = dict(zip(names, aggregates))
            for key, x in zip(names, aggregates):
                lines.append(
                    f"{key} {case}: {x['updates']}/{x['requested']} updates, p95 {x['p95_ms']} ms, max {x['worst_ms']} ms"
                )
        if case in ("drag", "quality") and aggregates:
            item = aggregates[0]
            item["timer"] = a["timer"]
            item["settle_ms"] = [r["settled"] for r in a["gestures"]]
            item["stage_max_ms"] = a.get("stage_max_ms", {})
            item["stage_calls"] = a.get("stage_calls", {})
            gaps = {k: v["worst"] for k, v in a["timer"].items() if v["over100"]}
            if gaps:
                warnings.append(f"{case} UI gaps >100ms: {gaps}")
    summary["matching_gpu_frames"] = matched
    summary["memory_mib"] = peaks
    if not peaks["board_mb"]:
        warnings.append("GPU memory unavailable")
    lines.append(
        f"Identical GPU samples: {matched} | Peak process RAM / device-wide VRAM (MiB): {peaks['peak_rss_mb']} / {peaks['board_mb']}"
    )
    summary["passed"] = len(state["passed"])
    status = "FAIL" if errors else ("REVIEW" if warnings else "PASS")
    summary["status"] = status
    lines.insert(
        0,
        f"{status} | {len(state['passed'])}/{len(expected)} checks ran successfully, {len(errors)} errors, {len(warnings)} warnings",
    )
    lines.extend("WARN " + w for w in warnings)
    lines.extend(f"FAIL {k}: {v}" for k, v in errors.items())
    (folder / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf8")
    text = "\n".join(lines)
    (folder / "summary.txt").write_text(text + "\n", encoding="utf8")
    print(text)
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(summarize(Path(sys.argv[1])))
