"""Build a reproducible Windows extension without modifying the development DLL."""
import argparse
import hashlib
import io
from pathlib import Path
import subprocess
import tempfile
import tomllib
import zipfile

if __package__:
    from .catalog import MSVC_SECTIONS, RUNTIME, catalog, runtime_sections
else:
    from catalog import MSVC_SECTIONS, RUNTIME, catalog, runtime_sections

ROOT = Path(__file__).resolve().parents[1]


def build(objcopy=None):
    source = ROOT / "cf310.dll"
    dll = source.read_bytes()
    original = runtime_sections(dll, stripped=False)
    if original.keys() != MSVC_SECTIONS:
        if objcopy is None:
            raise ValueError("Rebuild cf310.dll with MSVC or specify --objcopy for legacy GNU")
        with tempfile.TemporaryDirectory(suffix="-CryptoFiner") as temp:
            target = Path(temp) / source.name
            subprocess.run([objcopy, "--strip-all", source, target], check=True)
            dll = target.read_bytes()
    if runtime_sections(dll, stripped=True) != original:
        raise ValueError("Stripping changed runtime sections")
    files = {name: (ROOT / name).read_bytes().replace(b"\r\n", b"\n")
             for name in RUNTIME if name != source.name}
    files[source.name] = dll
    version = tomllib.loads(files["blender_manifest.toml"].decode())["version"]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in sorted(files):
            entry = zipfile.ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, files[name], zipfile.ZIP_DEFLATED, compresslevel=9)
    data = buffer.getvalue()
    digest = "sha256:" + hashlib.sha256(data).hexdigest()
    catalog(version, data, digest)
    return version, data, digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--objcopy", help="Strip a legacy GNU development DLL")
    args = parser.parse_args()
    version, data, digest = build(args.objcopy)
    out = ROOT / "dist" / f"CryptoFiner-{version}-Windows-x64.zip"
    out.parent.mkdir(exist_ok=True)
    if not out.exists() or out.read_bytes() != data:
        with out.open("xb") as stream:
            stream.write(data)
    print(out.name, len(data), digest)


if __name__ == "__main__":
    main()
