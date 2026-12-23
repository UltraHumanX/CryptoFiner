"""Run with matching Windows and macOS release ZIPs, in that order."""
import hashlib
import io
from pathlib import Path
import sys
import tomllib
from unittest import TestCase
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.catalog import asset_name, catalog, release_catalog, select


def package(data):
    return data, "sha256:" + hashlib.sha256(data).hexdigest()


def check(windows, mac):
    case = TestCase()
    with zipfile.ZipFile(mac) as archive:
        files = {k: archive.read(k) for k in archive.namelist()}
    version = tomllib.loads(files["blender_manifest.toml"].decode())["version"]
    win = {"windows-x64": package(windows.read_bytes())}
    packages = win | {"macos-arm64": package(mac.read_bytes())}
    entries = release_catalog(version, packages)["data"]
    case.assertEqual(len(entries), 2)
    for entry, (platform, (data, digest)) in zip(entries, packages.items()):
        case.assertEqual(entry["platforms"], [platform])
        case.assertEqual(entry["archive_hash"], digest)
        case.assertEqual(entry["archive_size"], len(data))
        case.assertEqual(entry["archive_url"], "./" + asset_name(version, platform))
        case.assertRaises(ValueError, catalog, version, data, "sha256:wrong", platform)
        other = next(key for key in packages if key != platform)
        case.assertRaises(ValueError, catalog, version, data, digest, other)
    if tuple(map(int, version.split("."))) < (0, 8, 3):
        case.assertEqual(release_catalog(version, win)["data"], entries[:1])
    case.assertRaisesRegex(ValueError, "release platform", release_catalog, "0.8.3", win)
    stable = dict(tag_name="v0.8.0", prerelease=False, draft=False)
    case.assertEqual(select([stable, dict(stable, tag_name="v0.8.3", prerelease=True),
                             dict(stable, tag_name="v0.8.4", draft=True)]), stable)

    core, scroll = files["cf310.dylib"], files["cf_scroll.dylib"]
    for key, value in (
        ("cf310.dll", b"extra"),
        ("cf_scroll.dylib", None),
        ("cf_scroll.dylib", core),
        ("cf310.dylib", core[:4] + b"\x07" + core[5:]),  # x86_64
        ("cf_scroll.dylib", scroll[:-1]),  # truncated signature
        ("cf310.dylib", core.replace(b"/usr/lib/", b"/tmp/lib/")),
        ("__init__.py", b"bl_info = {'version': (0,0,0)}"),
    ):
        altered = io.BytesIO()
        with zipfile.ZipFile(altered, "w") as archive:
            for name, blob in (files | {key: value}).items():
                if blob is not None:
                    archive.writestr(name, blob)
        case.assertRaises(ValueError, catalog, version, *package(altered.getvalue()), "macos-arm64")
    print("PASS paired catalog, release selection, platform and digest checks, seven malformed Mac ZIPs")


if __name__ == "__main__":
    check(*map(Path, sys.argv[1:]))
