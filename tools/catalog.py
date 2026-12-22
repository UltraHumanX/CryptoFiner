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
drag_preview.py exr.py foundations.py grade.py gradient_mask.py icons.py managed_files.py
motion.py native.py ops.py panel.py photoshop.py presets.py props.py
raw_preview.py tokens.py ui.py updates.py uv_preview.py
blender_manifest.toml cf310.dll
""".split())


MAC_RUNTIME = (RUNTIME - {"cf310.dll"}) | {"cf310.dylib", "cf_scroll.dylib"}


def runtime_sections(data, *, stripped):
    """Compare the Windows x64 runtime by section name, RVA, flags and bytes."""
    pe = struct.unpack_from("<I", data, 60)[0]
    if data[:2] != b"MZ" or data[pe:pe+6] != b"PE\0\0\x64\x86":
        raise ValueError("Expected Windows x64 PE")
    count, _, symbols, entries, optional, flags = struct.unpack_from("<HIIIHH", data, pe+6)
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
        if name in sections or start + length > len(data):
            raise ValueError("Invalid PE section")
        sections[name] = (size, rva, data[pos+36:pos+40], data[start:start+length])
        end = max(end, start + length)
    expected = set(b".text .rdata .buildid .data .pdata .tls .reloc".split())
    if sections.keys() != expected or (stripped and end != len(data)):
        raise ValueError("Unexpected DLL sections or trailing data")
    return sections


# Only the already published package predates the shared foundations module.
STABLE_076 = "sha256:110e719a134322129bf510db62551f82389e63b33405823adf532019c19018f3"

def check_runtime(archive, version, digest):
    expected = RUNTIME - {"foundations.py"} if version == "0.7.6" and digest == STABLE_076 else RUNTIME
    if set(archive.namelist()) != expected:
        raise ValueError(f"Unexpected or missing files: {expected ^ set(archive.namelist())}")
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


def catalog(version, data, digest):
    if digest != "sha256:" + hashlib.sha256(data).hexdigest():
        raise ValueError("Unexpected release digest")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if archive.testzip() or len(set(archive.namelist())) != len(archive.namelist()):
            raise ValueError("Invalid ZIP")
        manifest = tomllib.loads(archive.read("blender_manifest.toml").decode())
        if (manifest["id"] != "crypto_color_bridge" or manifest["version"] != version
                or manifest["type"] != "add-on" or "cf310.dll" not in archive.namelist()
                or manifest.get("platforms", ["windows-x64"]) != ["windows-x64"]):
            raise ValueError("Wrong extension, version or platform")
        if tuple(map(int, version.split("."))) >= (0, 7, 6):
            check_runtime(archive, version, digest)
    name = f"CryptoFiner-{version}-Windows-x64.zip"
    manifest.pop("build", None)
    manifest.update(platforms=["windows-x64"], archive_url="./" + name,
                    archive_size=len(data), archive_hash=digest)
    return {"version": "v1", "blocklist": [], "assetlib_auth_method": "PER_LIBRARY",
            "data": [manifest]}


def main():
    pages = json.loads(run("gh", "api", "--paginate", "--slurp",
                           "repos/{owner}/{repo}/releases?per_page=100"))
    release = select([item for page in pages for item in page])
    tag = release["tag_name"]
    run("git", "merge-base", "--is-ancestor", "refs/tags/" + tag, "origin/main")
    name = f"CryptoFiner-{tag[1:]}-Windows-x64.zip"
    asset, = [a for a in release["assets"] if a["name"] == name and a["state"] == "uploaded"]
    data = run("gh", "api", "-H", "Accept: application/octet-stream",
               "repos/{owner}/{repo}/releases/assets/" + str(asset["id"]))
    index = catalog(tag[1:], data, asset["digest"])
    out = Path("site")
    out.mkdir()
    (out / name).write_bytes(data)
    (out / "index.json").write_text(json.dumps(index, indent=2), encoding="utf-8")
    print(name, asset["digest"])


if __name__ == "__main__":
    main()
