"""Test one Windows MSVC LTO or Apple Silicon build in private Blender processes."""

import argparse
import ctypes as ct
import hashlib
import json
import os
import shutil
import subprocess as sp
import sys
import tempfile
import time
import traceback
from pathlib import Path

from catalog import RUNTIME
from build_windows import msvc_command

ROOT = Path(__file__).resolve().parents[1]
TEST = ROOT / "tests/regression"
MAC = sys.platform == "darwin"
BACKEND = "metal-arm64" if MAC else "msvc-lto"
LIBRARY = "cf310.dylib" if MAC else "cf310.dll"
FRAME_COUNTS = {"pixels": 32, "uv": 6, "layers": 10}
CASES = {
    "edges": "m01/blender_factor.py",
    "light": "m01/blender_light_passes.py",
    "shadow": "m01/blender_shadow_catcher.py",
    "advanced": "regression/advanced.py",
    "motion": "",
    "cache": "",
    "drag": "",
    "quality": "",
    "pixels": "",
    "uv": "m04/blender_stack_preview.py",
    "layers": "m04/blender_stack_preview.py",
    "hover": "m04/blender_gradient_hover.py",
    "tabs": "",
    "compare": "m02/blender_compare.py",
    "undo": "m04/blender_reorder.py",
    "response": "m04/blender_responsiveness.py",
    "render": "m04/blender_render_notice.py",
    "feedback": "m04/blender_feedback.py",
    "adjustments": "m04/blender_adjustments.py",
    "safety": "m04/blender_data_safety.py",
}
BACKGROUND = {"adjustments", "safety", "edges", "light", "shadow"}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf8")
    tmp.replace(path)


def gpu_reader():
    # NVML reports total board memory under WDDM, including other applications.
    try:
        nv = ct.CDLL("nvml.dll", winmode=0x800)
        handle = ct.c_void_p()
        if nv.nvmlInit_v2() or nv.nvmlDeviceGetHandleByIndex_v2(0, ct.byref(handle)):
            return None

        def read():
            info = (ct.c_ulonglong * 3)()
            if not nv.nvmlDeviceGetMemoryInfo(handle, ct.byref(info)):
                return info[2] // 1048576

        return read
    except (AttributeError, OSError):
        return None


class Memory(ct.Structure):
    _fields_ = [
        ("cb", ct.c_uint32),
        ("faults", ct.c_uint32),
        ("peak", ct.c_size_t),
        ("rest", ct.c_size_t * 7),
    ]


def run(args, log, env=None, monitor=None, timeout=180):
    stats = {}
    with (
        log.open("wb") as out,
        sp.Popen(args, cwd=ROOT, env=env, stdout=out, stderr=sp.STDOUT) as process,
    ):
        limit = time.monotonic() + timeout
        try:
            while process.poll() is None:
                if time.monotonic() > limit:
                    raise TimeoutError(f"{log.stem} exceeded {timeout}s")
                if monitor and MAC:
                    rss = sp.run(["ps", "-o", "rss=", "-p", str(process.pid)],
                                 capture_output=True, text=True).stdout.strip()
                    if rss.isdigit():
                        stats["peak_rss_mb"] = max(stats.get("peak_rss_mb", 0), int(rss)//1024)
                elif monitor:
                    mem = Memory()
                    if ct.windll.psapi.GetProcessMemoryInfo(
                        ct.c_void_p(process._handle), ct.byref(mem), ct.sizeof(mem)
                    ):
                        stats["peak_rss_mb"] = max(stats.get("peak_rss_mb", 0), mem.peak // 1048576)
                    if monitor[0]:
                        v = monitor[0]()
                        if v is not None:
                            stats["board_mb"] = max(stats.get("board_mb", 0), v)
                try:
                    process.wait(timeout=0.2)
                except sp.TimeoutExpired:
                    pass
        finally:
            if process.poll() is None:
                process.kill()
    if process.returncode:
        raise RuntimeError(f"{log.stem} exit {process.returncode}, see {log.name}")
    return stats


def build(args, work, out):
    if MAC:
        import tomllib
        import zipfile
        from catalog import MAC_RUNTIME, asset_name

        root = work / BACKEND / "cfprobe"
        root.mkdir(parents=True)
        run([sys.executable, "-B", ROOT / "tools/package_macos.py"], out / "metal-build.log")
        version = tomllib.loads((ROOT / "blender_manifest.toml").read_text())["version"]
        with zipfile.ZipFile(ROOT / "dist" / asset_name(version, "macos-arm64")) as archive:
            if set(archive.namelist()) != MAC_RUNTIME:
                raise ValueError("Unexpected macOS runtime files")
            archive.extractall(root)
        lib = root / LIBRARY
        return {BACKEND: {"bytes": lib.stat().st_size, "sha256": digest(lib),
                          "files": {n: digest(root / n) for n in sorted(MAC_RUNTIME)}}}
    rust = args.rust / "bin/rustc.exe"
    tool = args.msvc
    root = work / BACKEND / "cfprobe"
    root.mkdir(parents=True)
    dll = root / "cf310.dll"
    for name in RUNTIME - {"cf310.dll"}:
        shutil.copyfile(ROOT / name, root / name)
    run(msvc_command(rust, dll, tool), out / "msvc-lto-build.log")
    return {
        BACKEND: {
            "bytes": dll.stat().st_size,
            "sha256": digest(dll),
            "files": {n: digest(root / n) for n in sorted(RUNTIME)},
        }
    }


def pixel_delta(reference, candidate):
    import numpy as np

    a, b = (np.load(path, allow_pickle=False) for path in (reference, candidate))
    if a.shape != b.shape or not a.size or a.size % 4:
        raise ValueError(f"Incompatible RGBA shapes {a.shape} and {b.shape}")
    delta = np.abs(np.subtract(a, b, dtype=np.float64)).reshape(-1, 4)
    if not np.isfinite(delta).all():
        raise ValueError(f"Nonfinite pixels in {candidate.name}")
    peak = delta.max(axis=1)
    return dict(
        pixels=len(peak),
        changed=int(np.count_nonzero(peak)),
        over_8bit=int(np.count_nonzero(peak > 1 / 255)),
        max_abs=float(peak.max()),
        mean_abs=float(delta.mean()),
        alpha_max=float(delta[:, 3].max()),
        identical=a.tobytes() == b.tobytes(),
    )


def compare_frames(work, case, key):
    ref = work / f"{BACKEND}-{case}"
    other = work / f"{key}-{case}"
    names = {path.name for path in ref.glob("*.npy")}
    if len(names) != FRAME_COUNTS[case] or names != {path.name for path in other.glob("*.npy")}:
        raise ValueError(f"Missing or mismatched {case} frames")
    return {name: pixel_delta(ref / name, other / name) for name in sorted(names)}


def blender_case(args, work, out, env, monitor, key, case):
    dst = out / f"{key}-{case}.json"
    addon = work / BACKEND / "cfprobe"
    env = dict(
        env,
        CF_CASE=case,
        CF_VARIANT=key,
        CF_SCRIPT=CASES[case],
        CF_TEST_LARGE_UV=str(int(case == "uv")),
        CF_TEST_LOCAL=str(int(case == "uv")),
        CF_TEST_UV="1",
    )
    bg = case in BACKGROUND
    if case in ("drag", "quality"):
        env["CF_MASK_EXR"] = str(work / (case + ".exr"))
    if case == "edges":
        env["CF_EDGE_REPORT"] = str(dst)
    if case == "light":
        env["CF_LIGHT_REPORT"] = str(dst)
    if case == "shadow":
        env["CF_SHADOW_REPORT"] = str(dst)
    if case in FRAME_COUNTS:
        frames = work / dst.stem
        frames.mkdir()
        env["CF_FRAMES"] = str(frames)
    cmd = [
        args.blender,
        *(["-b", "--factory-startup"] if bg else []),
        "--disable-autoexec",
        "--offline-mode",
        "--python-exit-code",
        "1",
        "-P",
        ROOT / "tests" / CASES[case] if bg else TEST / "blender_probe.py",
        "--",
        addon,
    ]
    if not bg:
        cmd.extend([work / "scene.blend", dst])
    stats = run(cmd, dst.with_suffix(".log"), env, monitor, args.timeout)
    if bg:
        extra = json.loads(dst.read_text("utf8")) if case in ("edges", "light", "shadow") else {}
        save(dst, {"ok": True, **stats, **extra})
        return
    data = json.loads(dst.read_text("utf8"))
    if data.get("error") or not data.get("ok"):
        raise RuntimeError(" ".join(data.get("error", "No success flag").strip().splitlines()[-3:]))
    if data["dll"] != digest(addon / LIBRARY) or data["splash"]:
        raise RuntimeError("Unexpected DLL or splash")
    if not dst.with_suffix(".png").is_file():
        raise RuntimeError(data.get("capture_error", "Missing screenshot"))
    data.update(stats)
    if case in ("drag", "quality"):
        mask_report = dst.with_suffix(".masks.json")
        run(
            [
                sys.executable,
                "-B",
                TEST / "mask_audit.py",
                addon,
                env["CF_MASK_EXR"],
                data["view_layer"],
                mask_report,
            ],
            dst.with_suffix(".masks.log"),
            env,
            timeout=args.timeout,
        )
        data["mask_audit"] = json.loads(mask_report.read_text("utf8"))["summary"]
    if key == "repeat":
        data["delta"] = compare_frames(work, case, key)
        if case == "uv":
            import numpy as np
            first, second = work / f"{BACKEND}-uv", work / "repeat-uv"
            def changed(name):
                a, b = (np.load(folder / name, mmap_mode="r") for folder in (first, second))
                return np.any(a != b, axis=-1)
            raw = changed("inputs/combined.npy")
            outside = {name: int(np.count_nonzero(changed(name) & ~raw))
                       for name in data["delta"] if name.startswith("export-")}
            data["live_input"] = dict(changed=int(raw.sum()), outside=outside)
    save(dst, data)
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scene", type=Path, required=True)
    parser.add_argument(
        "--blender",
        type=Path,
        default=Path("/Applications/Blender.app/Contents/MacOS/Blender" if MAC else
                     "C:/Program Files/Blender Foundation/Blender 5.3/blender.exe"),
    )
    parser.add_argument(
        "--msvc", type=Path, required=not MAC, help="Portable bin, lib and sysroot directory"
    )
    parser.add_argument("--rust", type=Path, required=not MAC, help="Rust toolchain directory")
    parser.add_argument("--out", type=Path, default=ROOT / "dist/regression")
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--cases", nargs="+", choices=list(CASES), default=list(CASES))
    parser.add_argument("--light-stress", action="store_true",
                        help="Exercise just the Cycles light controls with long smooth gestures")
    parser.add_argument("--advanced-ui", action="store_true",
                        help="Open the private Advanced Edit scene for manual use until Blender closes")
    args = parser.parse_args()
    if args.advanced_ui or args.light_stress:
        args.cases = ["advanced"]
    if len(set(args.cases)) != len(args.cases) or args.timeout <= 0:
        parser.error("Cases must be unique and timeout positive")
    if sys.platform not in ("win32", "darwin") or not __debug__:
        parser.error("Use Windows x64 or Apple Silicon Python with assertions enabled")
    if not MAC:
        args.rust = args.rust.resolve()
        args.msvc = args.msvc.resolve()
    args.scene = args.scene.resolve(strict=True)
    args.out.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=args.out.resolve()))
    print("Report:", out, flush=True)
    try:
        return execute(args, out)
    except Exception as exc:
        details = traceback.format_exc()
        save(
            out / "summary.json",
            {"status": "FAIL", "errors": {"runner": str(exc)}, "trace": details},
        )
        (out / "summary.txt").write_text("FAIL\n" + details, encoding="utf8")
        print("FAIL", exc, flush=True)
        return 1


def execute(args, out):
    state = {
        "controls": [case for case in args.cases if case in FRAME_COUNTS],
        "lit_cases": [case for case in args.cases if case not in BACKGROUND and case != "advanced"],
        "core_sha256": digest(ROOT / "core.rs"),
        "backend": BACKEND,
        "skipped": [],
        "git": (ROOT / "revision.txt").read_text().strip() if MAC and (ROOT / "revision.txt").exists() else sp.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "scene": digest(args.scene),
        "errors": {},
        "passed": [],
        "cases": args.cases,
    }

    def check(label, func):
        try:
            func()
            state["passed"].append(label)
        except (OSError, RuntimeError, ValueError, KeyError, sp.SubprocessError) as exc:
            state["errors"][label] = str(exc)
            (out / (label + ".error.txt")).write_text(traceback.format_exc(), encoding="utf8")
            print("FAIL", label, str(exc), flush=True)
        save(out / "progress.json", state)

    with tempfile.TemporaryDirectory(prefix="CF-regression-", dir=args.scene.parent) as tmp:
        work = Path(tmp)
        # Distinguish side-by-side manual sessions without touching an older window.
        source = work / (time.strftime("CryptoFiner-Manual-%H%M%S.blend") if args.advanced_ui else "scene.blend")
        shutil.copyfile(args.scene, source)
        env = {
            k: v for k, v in os.environ.items() if not k.startswith(("BLENDER_USER_", "CF_TEST_"))
        }
        for k in [
            "TEMP",
            "TMP",
            "BLENDER_USER_RESOURCES",
            "BLENDER_USER_CONFIG",
            "BLENDER_USER_EXTENSIONS",
            "BLENDER_USER_SCRIPTS",
            "BLENDER_USER_DATAFILES",
        ]:
            path = work / k
            path.mkdir()
            env[k] = str(path)
        env["PYTHONNOUSERSITE"] = "1"
        if args.light_stress:
            env["CF_TEST_LIGHT_STRESS"] = "1"
        env["TMPDIR"] = env["TEMP"]
        state["builds"] = build(args, work, out)
        save(out / "progress.json", state)
        key = BACKEND
        if args.advanced_ui:
            env.update(CF_CASE="advanced", CF_SCRIPT=CASES["advanced"], CF_TEST_INTERACTIVE="1")
            with (out / "advanced.log").open("wb") as log:
                options = dict(env=env, stdout=log, stderr=sp.STDOUT, check=True)
                base = ["--disable-autoexec", "--offline-mode", "--python-exit-code", "1"]
                sp.run([args.blender, "-b", "--factory-startup", *base, "--python-expr",
                        "import bpy; bpy.context.preferences.view.show_splash=False; bpy.ops.wm.save_userpref()"],
                       timeout=60, **options)
                sp.run([args.blender, *base, "-P", TEST / "blender_probe.py", "--", work / key / "cfprobe",
                        source, out / "advanced.json"], **options)
            if not (out / "advanced.json").exists() or not json.loads((out / "advanced.json").read_text("utf8")).get("ready"):
                raise RuntimeError("Advanced Edit did not open. See advanced.log and advanced.json")
            return 0
        check(
            key + "-native",
            lambda key=key: run(
                [
                    sys.executable,
                    "-B",
                    "tests/m01/test_native.py",
                    work / key / "cfprobe" / LIBRARY,
                    "--deferred",
                ],
                out / (key + "-native.log"),
                env,
            ),
        )
        check(
            "bench",
            lambda: run(
                [sys.executable, "-B", TEST / "bench_native.py", work], out / "bench.log", env
            ),
        )
        if (work / "bench.json").exists():
            shutil.copyfile(work / "bench.json", out / "bench.json")
        run(
            [
                args.blender,
                "-b",
                "--factory-startup",
                "--disable-autoexec",
                "--offline-mode",
                "--python-exit-code",
                "1",
                "--python-expr",
                "import bpy; bpy.context.preferences.view.show_splash=False; bpy.ops.wm.save_userpref()",
            ],
            out / "profile.log",
            env,
        )
        monitor = (None if MAC else gpu_reader(),)
        for case in args.cases:
            check(
                BACKEND + "-" + case,
                lambda: blender_case(args, work, out, env, monitor, BACKEND, case),
            )
            if case in FRAME_COUNTS:
                if BACKEND + "-" + case in state["errors"]:
                    state["skipped"].append("repeat-" + case)
                    save(out / "progress.json", state)
                    continue
                check(
                    "repeat-" + case,
                    lambda: blender_case(args, work, out, env, monitor, "repeat", case),
                )
        for suite in ("m03", "m04"):
            check(
                suite,
                lambda suite=suite: run(
                    [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests/" + suite],
                    out / (suite + ".log"),
                    env,
                ),
            )
    if digest(args.scene) != state["scene"]:
        raise RuntimeError("Original scene changed")
    from regression_summary import summarize

    return summarize(out)


if __name__ == "__main__":
    sys.exit(main())
