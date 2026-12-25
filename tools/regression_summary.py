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
    rows = [load(folder / f"{key}-{case}.json") for key in ("gnu", "gnu-repeat", "msvc-lto")]
    ref = rows[0]
    if not ref.get("input_sha256") or any(
        row.get(field) != ref.get(field)
        for row in rows[1:]
        for field in ("input_sha256", "devices", "renderer", "blender")
    ):
        raise ValueError("Different source render or environment")
    if rows[1]["dll"] != builds["gnu"]["sha256"] or not rows[1]["ok"]:
        raise ValueError("Invalid GNU repeat")
    if rows[1]["delta"].keys() != rows[2]["delta"].keys():
        raise ValueError("Different frame sets")
    for key, row in zip(("gnu-repeat", "msvc-lto"), rows[1:]):
        if case == "pixels" and "gradient_trace" in ref:
            left, right = ref["gradient_trace"], row["gradient_trace"]
            if (
                len(left) != 4
                or len(right) != 4
                or any(len(t[field]) != 8 for t in left + right for field in ("replay", "controls"))
            ):
                raise ValueError("Incomplete gradient replay")
            trace = {
                "gnu_replay_vs_live": sum(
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
                trace["gnu_fixed_vs_live"] = differences(left, ref["gestures"], "samples")
                trace["fixed_vs_repeat"] = differences(
                    right, rows[1]["gradient_trace"], "fixed_under"
                )
                lines.append(
                    f"{key} vs GNU with shared Viewer and underlay: "
                    f"{trace['fixed_under_differences']}/32 different frames, "
                    f"GNU self-check {trace['gnu_fixed_vs_live']}/32"
                )
                if trace["fixed_under_differences"] or trace["gnu_fixed_vs_live"]:
                    summary["errors"][key + "-fixed-under"] = "Fixed underlay replay mismatch"
            lines.append(
                f"{key} gradient vs GNU: {trace['viewer_changed']} Viewer pixels differ, "
                f"{trace['controls_differences']}/32 controls differ, "
                f"{trace['replay_differences']}/32 frames differ with shared Viewer"
            )
            if trace["replay_differences"] or trace["controls_differences"]:
                summary["errors"][key + "-replay"] = (
                    "Gradient controls or fixed-input replay differ"
                )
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
            summary.setdefault("pixel_deltas_vs_gnu", {})[label] = stats
            lines.append(
                f"{label} vs GNU: {mismatch}/{len(samples)} frames differ, "
                f"{changed}/{count} pixels ({stats['changed_pct']:.6g}%), "
                f"MAE {stats['mean_abs']:.6g}, max {stats['max_abs']:.6g}, alpha max {stats['alpha_max']:.6g}"
            )
            if mismatch and key == "gnu-repeat":
                summary["errors"][label] = "GNU repeat is not bit-exact"


def summarize(folder):
    state = load(folder / "progress.json")
    errors = state["errors"].copy()
    warnings = []
    builds = state["builds"]
    names = ["gnu", "msvc-lto"]
    lines = [
        f"GNU -> MSVC LTO | DLL {builds['gnu']['bytes']} -> {builds['msvc-lto']['bytes']} bytes"
    ]
    summary = {
        "builds": builds,
        "cases": {},
        "warnings": warnings,
        "errors": errors,
        "git": state["git"],
        "run": folder.name,
        "selected": state["cases"],
        "core_sha256": state.get("core_sha256"),
        "baseline_zip_sha256": state.get("baseline_zip_sha256"),
        "scene": state["scene"],
    }
    peaks = {key: {"peak_rss_mb": 0, "board_mb": 0} for key in names}
    expected = ["gnu-native", "msvc-lto-native", "bench", "m03", "m04"]
    expected.extend(key + "-" + case for case in state["cases"] for key in names)
    expected.extend("gnu-repeat-" + case for case in state.get("controls", []))
    for label in expected:
        if label not in state["passed"] and label not in errors:
            errors[label] = "Missing or interrupted check"
    if "bench" in state["passed"]:
        try:
            bench = load(folder / "bench.json")
            if len(bench["ms"]) not in (9, 11) or set(bench["digests"]) != set(bench["ms"]):
                raise ValueError("Incomplete native checks")
            times = {
                k: [statistics.median(row[n]) for n in names] for k, row in bench["ms"].items()
            }
            summary["native_ms"] = times
            summary["motion_max_delta"] = bench["cpu_ui"]
            for k, (a, b) in times.items():
                if b > a * 1.10:
                    warnings.append(f"{k}: median +{(b / a - 1) * 100:.1f}%")
        except (OSError, ValueError, KeyError, TypeError, ZeroDivisionError) as exc:
            errors["bench"] = f"Cannot read performance data: {exc}"
    matched = 0
    for case in state["cases"]:
        labels = [key + "-" + case for key in names]
        if case in state.get("controls", []) and labels[0] in errors:
            lines.append(f"SKIP {case} pixel comparisons: GNU reference failed")
            summary.setdefault("skipped_comparisons", []).append(case)
        if not all(k in state["passed"] for k in labels):
            continue
        if case in state.get("controls", []) and "gnu-repeat-" + case in state["passed"]:
            try:
                compare_control(folder, case, builds, summary, lines)
            except (OSError, KeyError, ValueError, TypeError, ZeroDivisionError) as exc:
                errors[case + "-control"] = f"Cannot compare frames: {exc}"
        try:
            a, b = [load(folder / (k + ".json")) for k in labels]
        except (OSError, ValueError) as exc:
            errors[case] = f"Cannot read evidence: {exc}"
            continue
        for key, data in zip(names, (a, b)):
            if "viewer_stats" in data:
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
            if case == "edges":
                summary.setdefault("edges", {})[key] = data.get("edges")
                if not data.get("edges"):
                    errors[key + "-edges"] = "Missing edge checks"
                else:
                    lines.append(f"{key} edges: {data['edges']}")
            if (
                case not in ("adjustments", "safety", "edges")
                and data.get("dll") != builds[key]["sha256"]
            ):
                errors[key + "-" + case] = "Invalid result or DLL"
            for field in peaks[key]:
                peaks[key][field] = max(peaks[key][field], data.get(field, 0))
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
            if any(field not in row for field in fields for row in (a, b)):
                errors[case] = "Missing response data"
                continue
            summary["cases"][case] = {
                key: {field: row[field] for field in fields} for key, row in zip(names, (a, b))
            }
            for key, row in zip(names, (a, b)):
                if row["different_pixels"]:
                    errors[key + "-response"] = "Output differs from reference"
                if row["max_frame_gap_ms"] > 100:
                    warnings.append(f"{key} response gap >100ms")
        for key, data in zip(names, (a, b)):
            intervals = [v for row in metrics(data).values() for v in row["intervals_ms"]]
            if not intervals:
                if case in ("drag", "quality", "pixels", "uv", "layers"):
                    errors[key + "-" + case] = "Missing draw intervals"
                continue
            values = sorted(intervals)
            count = sum(r["draws"] for r in metrics(data).values())
            total = len(metrics(data)) * (120 if case in ("drag", "pixels", "quality") else 32)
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
        for label in left.keys() & right.keys():
            for field in ("samples", "pixels"):
                x, y = left[label].get(field, []), right[label].get(field, [])
                if x != y:
                    errors[case + "-" + label] = "Different GPU pixel hashes"
                else:
                    matched += len(x)
        if aggregates and len(aggregates) == 2:
            summary["cases"][case] = dict(zip(names, aggregates))
            x, y = aggregates
            if case != "pixels" and y["p95_ms"] > 1.15 * x["p95_ms"]:
                warnings.append(f"{case}: p95 increased >15%")
            if case != "pixels":
                lines.append(
                    f"{case}: {x['updates']}/{x['requested']} -> {y['updates']}/{y['requested']}, p95 {x['p95_ms']} -> {y['p95_ms']} ms, max {x['worst_ms']} -> {y['worst_ms']} ms"
                )
        if case in ("drag", "quality") and len(aggregates) == 2:
            for key, data in zip(names, (a, b)):
                summary["cases"][case][key]["timer"] = data["timer"]
                summary["cases"][case][key]["settle_ms"] = [r["settled"] for r in data["gestures"]]
                gaps = {k: v["worst"] for k, v in data["timer"].items() if v["over100"]}
                if gaps:
                    warnings.append(
                        f"{key} {case} UI gaps >100ms: "
                        + ", ".join(f"{p} {v}ms" for p, v in gaps.items())
                    )
    summary["matching_gpu_frames"] = matched
    summary["memory_mib"] = peaks
    if not all(d["board_mb"] for d in peaks.values()):
        warnings.append("GPU memory unavailable")
    lines.append(
        f"Identical GPU samples: {matched} | Peak process RAM / device-wide VRAM (MiB): "
        + " -> ".join(f"{v['peak_rss_mb'] or '?'} / {v['board_mb'] or '?'}" for v in peaks.values())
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
