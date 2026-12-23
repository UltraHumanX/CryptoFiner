"""Exercise the actual release ZIP against the matching development binary."""
import hashlib
import io
from pathlib import Path
import sys
import zipfile

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from tools.catalog import catalog, runtime_sections


def verify(version, data):
    catalog(version, data, "sha256:" + hashlib.sha256(data).hexdigest())


def check(path):
    data = path.read_bytes()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    import tomllib
    version = tomllib.loads(files["blender_manifest.toml"].decode())["version"]
    verify(version, data)
    original = (root / "cf310.dll").read_bytes()
    assert runtime_sections(original, stripped=False) == runtime_sections(
        files["cf310.dll"], stripped=True)
    for name, blob in files.items():
        if name != "cf310.dll":
            assert blob == (root / name).read_bytes().replace(b"\r\n", b"\n")
    for name, value in (("debug.log", b"log"), ("panel.py", None),
                        ("cf310.dll", original), ("cf310.dll", files["cf310.dll"] + b"junk"),
                        ("__init__.py", b"bl_info = {'version': (0,0,0)}")):
        altered = io.BytesIO()
        with zipfile.ZipFile(altered, "w") as archive:
            for key, blob in (files | {name: value}).items():
                if blob is not None:
                    archive.writestr(key, blob)
        try:
            verify(version, altered.getvalue())
        except ValueError:
            continue
        raise AssertionError(f"Accepted invalid package: {name}")
    print("Release PASS: runtime parity and five rejected malformed packages")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
