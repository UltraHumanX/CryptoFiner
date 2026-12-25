# Building and testing CryptoFiner

CryptoFiner supports Windows x64 and native Apple Silicon macOS. Use Blender 5.3 or newer. The Mac build requires ARM64 Blender and does not support Rosetta. Photoshop integration on macOS remains untested.

## Requirements

Use Python 3.13, NumPy 2.3.5 and Rust 1.100.1. On Windows, use the `x86_64-pc-windows-msvc` Rust toolchain, Visual C++ x64 Build Tools and the Windows SDK. The DLL requires the x64 Visual C++ runtime (VCRUNTIME140.dll) and Universal CRT. On Apple Silicon, use the native `aarch64-apple-darwin` toolchain and Xcode command line tools. The Mac build also requires `codesign`, `lipo` and `nm`.

## Rebuild the Windows library

When changing Rust code, use a separate worktree with the MSVC toolchain active. Build the development DLL from the repository root and include the matching DLL with the source change.

```powershell
python -B tools/build_windows.py
```

The builder uses fat LTO, one codegen unit and the MSVC linker’s `/Brepro` option. For a portable installation, pass `--rustc <path-to-rustc.exe> --msvc <root>` with a matching Rust target in `sysroot`, `bin/link.exe` and MSVC and Windows SDK libraries in `lib`. Use `--output <path>` to build a separate copy.

## Build a native candidate

From a clean checkout of the same Git commit on each platform, run

```text
python -B tools/build_candidate.py
```

The Windows packager validates the checked-in MSVC `cf310.dll` and includes it byte for byte. Historical GNU packages remain verifiable. The macOS packager builds `cf310.dylib` from Rust and `cf_scroll.dylib` from Objective-C, then checks architecture, exports and signatures. The candidate builder packages twice, checks reproducibility, runs native tests and writes a JSON receipt beside the ZIP in `dist`.

The receipt records the commit, ZIP name, size and SHA-256. A direct run of `tools/package_release.py` or `tools/package_macos.py` produces a package without a candidate receipt.

## Verify the pair

Copy the two ZIPs and their matching receipts into a new directory on a checkout of the same commit. Run

```text
python -B tools/release_pair.py dist/review-SHA
```

The command verifies the packages and receipts and writes the local manifest and release notes. The optional `--channel stable` selects stable notes. Keep the original ZIPs and receipts together.

## Test in Blender

Install the exact ZIP through Blender Preferences in a separate profile. Use a private scene copy and confirm the loaded native library path and SHA-256. Exercise render-pass setup, object masks, grading, layers, Compare, saving and Undo/Redo. Check Vulkan previews and Ctrl shortcuts on Windows, and Metal previews, Command shortcuts and AppKit scrolling on Apple Silicon.

Run pure Python tests with NumPy installed where required

```text
python -B -m unittest discover -s tests/m03
```

The development branch also contains the tests/m04 suite. Run it with the same unittest discovery command when that directory is present.

Blender integration scripts require Blender's Python environment. Run the startup test from a source checkout with its SVG resources. For example, from a Windows checkout with Blender 5.3 installed

```powershell
$blender = 'C:\Program Files\Blender Foundation\Blender 5.3\blender.exe'
$source = (Get-Location).Path
$report = Join-Path $env:TEMP 'cryptofiner-startup.json'
& $blender --factory-startup --disable-autoexec --python-exit-code 1 --python tests/m02/blender_startup_panel.py -- $source $report
```

Use the test scripts' arguments and fixtures for additional checks. GPU preview behavior requires a Blender session with the relevant graphics backend. Record the Blender version, operating system, GPU and exact ZIP tested.

## Automated Windows regression

Run from the checkout with Blender 5.3's Python and NumPy, an interactive Windows desktop and OptiX on an RTX 5080. Supply a packed test scene with the existing Blender test layout, the robo-eyes material and its 6622 × 3157 texture. The runner creates disposable profiles and a scene copy beside the fixture. It needs a Rust compiler, plus a matching MSVC target sysroot, bin/link.exe and the MSVC and Windows SDK libraries in lib.

```powershell
& $python -B tools/run_regression.py --scene $scene --rust $rustToolchain --msvc $msvcRoot
```

The runner builds MSVC with fat LTO once. Eleven deterministic native buffer tests and the UI calculations use stored reference hashes. Image scenarios repeat the same DLL in fresh processes. Use `--cases drag pixels uv layers` for a subset. Native checks and Python suites still run. The console prints the report directory and verdict. Read `summary.txt` first, then the named errors. Run `tools/regression_summary.py` with the report directory to recompute the verdict offline.

FAIL returns a nonzero exit code. REVIEW flags timing or telemetry concerns for inspection. Timing runs avoid GPU readback during movement. Separate pixel runs compare exact frame hashes and decoded PNG pixels. VRAM covers the entire GPU. Screenshots are local diagnostic evidence and may contain private content.
