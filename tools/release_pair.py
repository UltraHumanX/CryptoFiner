"""Verify two native build receipts, then prepare a single reviewable release."""
import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import subprocess
import tomllib
from zipfile import ZipFile

if __package__:
    from . import catalog, release_docs
else:
    import catalog
    import release_docs

ROOT = Path(__file__).resolve().parents[1]
DOCS = ("README.md", "CHANGELOG.md")


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT).decode("utf8").strip()


def verify(folder, commit, root=ROOT):
    manifest = (root / "blender_manifest.toml").read_bytes().replace(b"\r\n", b"\n")
    version = tomllib.loads(manifest.decode())["version"]
    names = {catalog.asset_name(version, p) for p in catalog.PLATFORMS}
    if {p.name for p in folder.glob("*.zip")} != names:
        raise ValueError("Expected exactly the Windows and Apple Silicon ZIPs")
    assets, packages = [], {}
    for platform in catalog.PLATFORMS:
        name = catalog.asset_name(version, platform)
        path = folder / name
        data = path.read_bytes()
        receipt = json.loads(path.with_suffix(".json").read_text(encoding="utf8"))
        asset = dict(name=name, sha256=sha256(data).hexdigest(), size=len(data))
        if receipt != dict(asset, commit=commit):
            raise ValueError(f"Build receipt mismatch for {name}")
        packages[platform] = data, "sha256:" + asset["sha256"]
        assets.append(asset)
    catalog.release_catalog(version, packages)
    for platform, (data, _) in packages.items():
        with ZipFile(BytesIO(data)) as archive:
            for name in sorted(catalog.RUNTIME - {"cf310.dll"}):
                source = (root / name).read_bytes().replace(b"\r\n", b"\n")
                if name == "blender_manifest.toml":
                    source = source.replace(b'["windows-x64"]', json.dumps([platform]).encode())
                if archive.read(name).replace(b"\r\n", b"\n") != source:
                    raise ValueError(f"Stale {platform} source: {name}")
            if platform == "windows-x64":
                source = (root / "cf310.dll").read_bytes()
                raw = catalog.runtime_sections(source, stripped=False)
                dll = archive.read("cf310.dll")
                if (catalog.runtime_sections(dll, stripped=True) != raw
                        or (raw.keys() == catalog.MSVC_SECTIONS and dll != source)):
                    raise ValueError("Windows binary differs from the checked-in development DLL")
    return dict(version=version, commit=commit, assets=assets)


def prepare(folder, channel):
    if git("status", "--porcelain", "--untracked-files=no"):
        raise ValueError("Use a clean checkout of the exact candidate")
    manifest = dict(verify(folder, git("rev-parse", "HEAD")), channel=channel)
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf8")
    readme, log = [(ROOT / p).read_text(encoding="utf8") for p in DOCS]
    _, _, notes = release_docs.render(readme, log, manifest, log, readme)
    (folder / "notes.md").write_text(notes, encoding="utf8", newline="\n")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--channel", choices=["prerelease", "stable"], default="prerelease")
    parser.add_argument("--run", type=int, help="Download a completed paired workflow artifact here first")
    args = parser.parse_args()
    if args.run is not None:
        if args.run < 1:
            parser.error("Expected a positive run ID")
        if args.folder.exists() and any(args.folder.iterdir()):
            parser.error("Use a new folder for downloads")
        sha = git("rev-parse", "HEAD")
        subprocess.run(["gh", "run", "download", str(args.run), "--name", "pair-" + sha,
                        "--dir", str(args.folder.resolve())], check=True, cwd=ROOT)
    print(json.dumps(prepare(args.folder, args.channel), indent=2))


if __name__ == "__main__":
    main()
