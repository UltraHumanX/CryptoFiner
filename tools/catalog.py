"""Build the Blender v1 catalog from the newest stable main release."""
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import tomllib
import zipfile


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
