"""Build and test one native half of a candidate in a clean runner checkout."""
from hashlib import sha256
from pathlib import Path
import json
import platform
import subprocess
import sys
import tempfile
import tomllib
import zipfile

from catalog import asset_name, catalog

ROOT = Path(__file__).resolve().parents[1]


def run(*args):
    subprocess.run(args, cwd=ROOT, check=True)


def python(*args):
    run(sys.executable, "-B", *args)


def main():
    if subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT):
        raise ValueError("Native receipts require a clean tracked checkout")
    arch = (sys.platform, platform.machine().lower())
    target = {("win32", "amd64"): "windows-x64", ("darwin", "arm64"): "macos-arm64"}[arch]
    version = tomllib.loads((ROOT / "blender_manifest.toml").read_text("utf8"))["version"]
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    path = ROOT / "dist" / asset_name(version, target)
    if target == "windows-x64":
        sysroot = subprocess.check_output(["rustc", "--print", "sysroot"], text=True).strip()
        objcopy = Path(sysroot) / "lib/rustlib/x86_64-pc-windows-gnu/bin/rust-objcopy.exe"
        build = ["tools/package_release.py", "--objcopy", objcopy]
        lib = "cf310.dll"
    else:
        build = ["tools/package_macos.py"]
        lib = "cf310.dylib"
    python(*build)
    data = path.read_bytes()
    python(*build)
    if path.read_bytes() != data:
        raise ValueError("Non-reproducible package")
    digest = sha256(data).hexdigest()
    catalog(version, data, "sha256:" + digest, target)
    if target == "windows-x64":
        python("tests/test_package_release.py", path)
    python("tests/m01/test_native.py")
    with tempfile.TemporaryDirectory() as temp, zipfile.ZipFile(path) as archive:
        python("tests/m01/test_native.py", archive.extract(lib, temp))
    python("-m", "unittest", "discover", "-s", "tests/m03")
    if (subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip() != commit
            or subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT)):
        raise ValueError("Sources changed during the build")
    record = dict(commit=commit,
                  name=path.name, sha256=digest, size=len(data))
    path.with_suffix(".json").write_text(json.dumps(record, indent=2), encoding="utf8")


if __name__ == "__main__":
    main()
