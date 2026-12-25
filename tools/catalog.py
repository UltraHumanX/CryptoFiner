"""Build the Blender v1 catalog from the newest stable main release."""
import ast
import hashlib
import io
import json
from pathlib import Path
import re
import struct
import subprocess
import tomllib
import zipfile


RUNTIME = frozenset("""
__init__.py bloom_preview.py clipboard_image.py colorspace.py crypto.py
drag_preview.py exr.py foundations.py grade.py gradient_mask.py icons.py light_mix.py light_preview.py managed_files.py
motion.py native.py notices.py ops.py output.py panel.py photoshop.py presets.py props.py
raw_preview.py selection_colors.py tokens.py ui.py updates.py uv_preview.py
blender_manifest.toml cf310.dll
""".split())


MAC_RUNTIME = (RUNTIME - {"cf310.dll"}) | {"cf310.dylib", "cf_scroll.dylib"}
PLATFORMS = {"windows-x64": "Windows-x64", "macos-arm64": "macOS-arm64"}


def asset_name(version, platform):
    if platform not in PLATFORMS or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("Invalid platform or version")
    return f"CryptoFiner-{version}-{PLATFORMS[platform]}.zip"


def check_macho(data, name):
    """Inspect thin ARM64 dylibs on the catalog host. Native builds also run codesign."""
    if len(data) < 32 or struct.unpack_from("<4I", data) != (0xfeedfacf, 0x0100000c, 0, 6):
        raise ValueError(f"Expected Apple Silicon dylib: {name}")
    count, size = struct.unpack_from("<II", data, 16)
    pos, end = 32, 32 + size
    if end > len(data):
        raise ValueError("Truncated Mach-O load commands")
    identifiers, dependencies, signatures = [], set(), []
    for _ in range(count):
        if pos + 8 > end:
            raise ValueError("Missing Mach-O load command")
        cmd, length = struct.unpack_from("<II", data, pos)
        if length < 8 or length % 8 or pos + length > end:
            raise ValueError("Invalid Mach-O load command")
        # LC_ID_DYLIB and every dylib load variant, including weak and re-export.
        if cmd in (0xd, 0xc, 0x80000018, 0x8000001f, 0x20, 0x80000023):
            if length < 24 or struct.unpack_from("<I", data, pos+8)[0] != 24:
                raise ValueError("Invalid dylib command")
            path, nul, _ = data[pos+24:pos+length].partition(b"\0")
            if not nul or b".." in path.split(b"/"):
                raise ValueError("Invalid dylib path")
            if cmd == 0xd:
                identifiers.append(path)
            else:
                dependencies.add(path)
        elif cmd == 0x1d:  # LC_CODE_SIGNATURE
            if length != 16:
                raise ValueError("Invalid code signature command")
            start, size = struct.unpack_from("<II", data, pos+8)
            if start < end or size < 12 or start + size != len(data):
                raise ValueError("Invalid code signature range")
            magic, used, slots = struct.unpack_from(">III", data, start)
            if magic != 0xfade0cc0 or not slots or not 12 + slots * 8 <= used <= size:
                raise ValueError("Invalid embedded signature")
            signatures.append(start)
        pos += length
    system = b"/usr/lib/libSystem.B.dylib"
    if (pos != end or identifiers != [b"@rpath/" + name.encode()] or len(signatures) != 1
            or system not in dependencies
            or any(not path.startswith((b"/usr/lib/", b"/System/Library/Frameworks/"))
                   for path in dependencies)
            or (name == "cf310.dylib" and dependencies != {system})
            or (name == "cf_scroll.dylib" and not any(
                path.startswith(b"/System/Library/Frameworks/AppKit.framework/") for path in dependencies))):
        raise ValueError(f"Unexpected dylib identity, signature or dependencies: {name}")


MSVC_SECTIONS = frozenset(b".text .rdata .data .pdata .reloc".split())
GNU_SECTIONS = MSVC_SECTIONS | {b".buildid", b".tls"}


def runtime_sections(data, *, stripped):
    """Compare the Windows x64 runtime by section name, RVA, flags and bytes."""
    pe = int.from_bytes(data[60:64], "little")
    if (pe < 64 or pe + 24 > len(data) or data[:2] != b"MZ"
            or data[pe:pe+6] != b"PE\0\0\x64\x86"):
        raise ValueError("Expected Windows x64 PE")
    count, _, symbols, entries, optional, flags = struct.unpack_from("<HIIIHH", data, pe+6)
    headers = pe + 24 + optional + count * 40
    if optional != 240 or data[pe+24:pe+26] != b"\x0b\x02" or headers > len(data):
        raise ValueError("Invalid PE32+ header")
    if not flags & 0x2000 or (stripped and (symbols or entries)):
        raise ValueError("Expected stripped DLL")
    sections = {}
    end = 0
    for i in range(count):
        pos = pe + 24 + optional + i * 40
        name, size, rva, length, start = struct.unpack_from("<8sIIII", data, pos)
        name = name.rstrip(b"\0")
        if not stripped and name.startswith((b"/", b".debug")):
            continue
        if name in sections or start < headers or not length or start + length > len(data):
            raise ValueError("Invalid PE section")
        sections[name] = (size, rva, data[pos+36:pos+40], data[start:start+length])
        end = max(end, start + length)
    if sections.keys() == MSVC_SECTIONS:
        if symbols or entries or count != len(MSVC_SECTIONS) or end != len(data):
            raise ValueError("Unexpected MSVC symbols or trailing data")
    elif sections.keys() != GNU_SECTIONS or (stripped and end != len(data)):
        raise ValueError("Unexpected DLL sections or trailing data")
    return sections


# Only the already published package predates the shared foundations module.
STABLE_076 = "sha256:110e719a134322129bf510db62551f82389e63b33405823adf532019c19018f3"

def check_runtime(archive, version, digest, platform="windows-x64"):
    expected = MAC_RUNTIME if platform == "macos-arm64" else RUNTIME
    if version == "0.7.6" and digest == STABLE_076:
        expected = expected - {"foundations.py"}
    if set(archive.namelist()) != expected:
        raise ValueError(f"Unexpected or missing files: {expected ^ set(archive.namelist())}")
    if platform == "macos-arm64":
        for name in ("cf310.dylib", "cf_scroll.dylib"):
            check_macho(archive.read(name), name)
    else:
        runtime_sections(archive.read("cf310.dll"), stripped=True)
    check_python(archive, version, expected)


def check_python(archive, version, expected):
    for name in expected:
        if name.endswith(".py"):
            source = archive.read(name)
            compile(source, name, "exec")
            if name == "__init__.py":
                info, = (ast.literal_eval(node.value) for node in ast.parse(source).body
                         if isinstance(node, ast.Assign) and
                         any(isinstance(t, ast.Name) and t.id == "bl_info" for t in node.targets))
                if info["version"] != tuple(map(int, version.split("."))):
                    raise ValueError("bl_info version mismatch")


def run(*args):
    return subprocess.check_output(args)


def select(releases):
    stable = [r for r in releases if not r["draft"] and not r["prerelease"]
              and re.fullmatch(r"v\d+\.\d+\.\d+", r["tag_name"])]
    return max(stable, key=lambda r: tuple(map(int, r["tag_name"][1:].split("."))))


def catalog(version, data, digest, platform="windows-x64"):
    name = asset_name(version, platform)
    number = tuple(map(int, version.split(".")))
    if digest != "sha256:" + hashlib.sha256(data).hexdigest():
        raise ValueError("Unexpected release digest")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if archive.testzip() or len(set(archive.namelist())) != len(archive.namelist()):
            raise ValueError("Invalid ZIP")
        manifest = tomllib.loads(archive.read("blender_manifest.toml").decode())
        if (manifest["id"] != "crypto_color_bridge" or manifest["version"] != version
                or manifest["type"] != "add-on"
                or manifest.get("platforms", ["windows-x64"] if number < (0, 8, 3) else []) != [platform]
                or (platform == "windows-x64" and "cf310.dll" not in archive.namelist())
                or (platform == "macos-arm64" and number < (0, 8, 1))):
            raise ValueError("Wrong extension, version or platform")
        if number >= (0, 7, 6):
            check_runtime(archive, version, digest, platform)
    manifest.pop("build", None)
    manifest.update(platforms=[platform], archive_url="./" + name,
                    archive_size=len(data), archive_hash=digest)
    return {"version": "v1", "blocklist": [], "assetlib_auth_method": "PER_LIBRARY",
            "data": [manifest]}


def release_catalog(version, packages):
    """Blender filters same-ID entries by platform before installing a package."""
    if ("windows-x64" not in packages or packages.keys() - PLATFORMS.keys()
            or (tuple(map(int, version.split("."))) >= (0, 8, 3) and packages.keys() != PLATFORMS.keys())):
        raise ValueError("Missing or unexpected release platform")
    result = catalog(version, *packages["windows-x64"])
    if "macos-arm64" in packages:
        result["data"].extend(catalog(version, *packages["macos-arm64"], "macos-arm64")["data"])
    return result


def main():
    pages = json.loads(run("gh", "api", "--paginate", "--slurp",
                           "repos/{owner}/{repo}/releases?per_page=100"))
    release = select([item for page in pages for item in page])
    tag = release["tag_name"]
    run("git", "merge-base", "--is-ancestor", "refs/tags/" + tag, "origin/main")
    version = tag[1:]
    packages = {}
    for platform in PLATFORMS:
        name = asset_name(version, platform)
        matches = [a for a in release["assets"] if a["name"] == name]
        if not matches:
            continue
        asset, = matches
        if asset["state"] != "uploaded":
            raise ValueError(f"Incomplete upload: {name}")
        data = run("gh", "api", "-H", "Accept: application/octet-stream",
                   "repos/{owner}/{repo}/releases/assets/" + str(asset["id"]))
        packages[platform] = data, asset["digest"]
    index = release_catalog(version, packages)
    out = Path("site")
    out.mkdir()
    for platform, (data, digest) in packages.items():
        name = asset_name(version, platform)
        (out / name).write_bytes(data)
        print(name, digest)
    (out / "index.json").write_text(json.dumps(index, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
