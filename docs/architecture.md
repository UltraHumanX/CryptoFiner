# Architecture

CryptoFiner is a Blender extension with Python UI and compositor integration, a Rust image-processing library and a small native macOS scrolling bridge.

## Python modules

- `__init__.py` registers and unregisters the extension. `props.py` defines saved settings and `presets.py` handles presets.
- `ui.py` provides Blender panels and operators. `panel.py` implements the Image Editor interface, interaction and hit testing. `motion.py` supplies animation state and timing.
- `ops.py` coordinates render passes, mask extraction, previews and output. `crypto.py` handles Cryptomatte data and `exr.py` reads supported OpenEXR data.
- `grade.py` builds and synchronizes the CryptoFiner compositor nodes. `colorspace.py` supplies color conversions. Preview modules handle drag handoff, raw color, UV images and bloom.
- `output.py`, `clipboard_image.py` and `photoshop.py` handle output paths. `managed_files.py` tracks files owned by the extension. `updates.py` handles update checks.

## Native processing

`native.py` selects the library for the Blender process and binds the Rust exports through ctypes. `core.rs` implements image and geometry operations. The Python callers own the NumPy buffers during synchronous calls. Supported operations retain Python or NumPy fallbacks where available.

Windows uses `cf310.dll` with Vulkan previews. Apple Silicon uses `cf310.dylib` with Metal previews and `cf_scroll.dylib`, built from `mac_scroll.m`, for AppKit scrolling. See [building and testing](../PLATFORMS.md) for platform requirements.
