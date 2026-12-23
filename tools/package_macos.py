"""Build locally with arm64 rustc and Blender Python 3.13."""
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import platform
import subprocess as sp
import tomllib
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

if __package__:
    from .catalog import MAC_RUNTIME, asset_name, catalog
else:
    from catalog import MAC_RUNTIME, asset_name, catalog

ROOT = Path(__file__).resolve().parents[1]
LIB = "cf310.dylib"
MANIFEST = "blender_manifest.toml"
EXPORTS = set("undo quant clip owner scatter murmur typical panel_layout panel_motion "
              "cf_drag cf_spring roi cf_gesture".split())
SCROLL_EXPORTS = {"cf_scroll_" + name for name in
                  "clear start stop outside claimed create route sample release".split()}


def verify_library(path, exports):
    sp.run(["codesign", "--verify", "--strict", path], check=True)
    arch = sp.check_output(["lipo", "-archs", path], text=True).strip()
    symbols = sp.check_output(["nm", "-gjU", path], text=True).split()
    # The Objective-C helper also exports its AppKit classes and metaclasses.
    api = {s.removeprefix("_") for s in symbols}
    if path.name != LIB:
        api = {s for s in api if s.startswith("cf_scroll_")}
    if arch != "arm64" or api != exports:
        raise ValueError((path.name, arch, symbols))


def build():
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise RuntimeError("Use a native Apple Silicon shell")
    binary = ROOT / LIB
    sp.run(["rustc", "--edition", "2021", "--crate-type", "cdylib", "-O",
            "--target", "aarch64-apple-darwin", "-C", "link-arg=-Wl,-install_name,@rpath/" + LIB,
            "core.rs", "-o", LIB], cwd=ROOT, check=True,
           env=dict(os.environ, MACOSX_DEPLOYMENT_TARGET="13.0"))
    verify_library(binary, EXPORTS)
    scroll = ROOT / "cf_scroll.dylib"
    sp.run(["xcrun", "clang", "-fobjc-arc", "-arch", "arm64", "-mmacosx-version-min=13.0",
            "-dynamiclib", "-O2", "mac_scroll.m", "-framework", "AppKit",
            "-Wl,-install_name,@rpath/cf_scroll.dylib", "-o", scroll],
           cwd=ROOT, check=True)
    verify_library(scroll, SCROLL_EXPORTS)
    files = {name: (ROOT / name).read_bytes() for name in MAC_RUNTIME}
    for name in files:
        if name.endswith((".py", ".toml")):
            files[name] = files[name].replace(b"\r\n", b"\n")
    files[MANIFEST] = files[MANIFEST].replace(b'["windows-x64"]', b'["macos-arm64"]')
    meta = tomllib.loads(files[MANIFEST].decode())
    if (meta["platforms"] != ["macos-arm64"] or meta["type"] != "add-on"
            or meta["id"] != "crypto_color_bridge"):
        raise ValueError("Invalid Apple Silicon manifest")
    version = meta["version"]
    data = BytesIO()
    with ZipFile(data, "w") as z:
        for name in sorted(files):
            entry = ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            z.writestr(entry, files[name], ZIP_DEFLATED, compresslevel=9)
    digest = "sha256:" + sha256(data.getvalue()).hexdigest()
    catalog(version, data.getvalue(), digest, "macos-arm64")
    with ZipFile(data) as z:
        if any(z.read(path.name) != path.read_bytes() for path in (binary, scroll)):
            raise ValueError("Archive mismatch")
    out = ROOT / "dist" / asset_name(version, "macos-arm64")
    out.parent.mkdir(exist_ok=True)
    if not out.exists() or out.read_bytes() != data.getvalue():
        with out.open("xb") as f:
            f.write(data.getvalue())
    print(out, sha256(out.read_bytes()).hexdigest())


if __name__ == "__main__":
    build()
