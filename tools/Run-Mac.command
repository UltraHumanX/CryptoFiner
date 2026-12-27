#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export PATH="$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
app="${BLENDER_APP:-/Applications/Blender.app}"
blender="$app/Contents/MacOS/Blender"
[[ "$(uname -m)" == arm64 ]] || { echo "Apple Silicon required. Disable Rosetta."; exit 1; }
[[ -x "$blender" ]] || { echo "Set BLENDER_APP to your Blender.app path."; exit 1; }
python=""
for candidate in "$app"/Contents/Resources/*/python/bin/python3.*; do
    if [[ -x "$candidate" && "$candidate" != *-config ]]; then python="$candidate"; break; fi
done
[[ -n "$python" ]] || { echo "Bundled Blender Python missing."; exit 1; }
rustc --version
xcrun --find clang
export PYTHONNOUSERSITE=1
"$python" -B - "$blender" "$@" <<'PY'
from pathlib import Path
import os
import shutil
import subprocess as sp
import sys
import tempfile
import time

folder = Path.cwd()
reports = Path.home() / "Desktop/Development/CryptoFiner Reports"
sys.path.insert(0, str(folder / "source/tools"))
from run_regression import new_folder
scratch = Path(tempfile.gettempdir()).resolve() / "CryptoFiner"
scratch.mkdir(exist_ok=True)
tmp = new_folder(scratch.resolve(), time.strftime("Mac build %Y-%m-%d %H.%M.%S"))
created = tmp.stat()
try:
    work = tmp / "source"
    shutil.copytree(folder / "source", work)
    if sys.argv[2:] == ["--build-addon"]:
        sp.run([sys.executable, "-B", "tools/package_macos.py"], cwd=work, check=True)
        sp.run([sys.executable, "-B", "tests/m01/test_native.py", "--deferred"],
               cwd=work, check=True)
        archive, = (work / "dist").glob("CryptoFiner-*-macOS-arm64.zip")
        target = folder / archive.name
        data = archive.read_bytes()
        if not target.exists() or target.read_bytes() != data:
            with target.open("xb") as output:
                output.write(data)
        print("Install from Disk in Blender:", target)
        sys.exit(0)
    # The encoding suite enumerates indexed source paths. Keep the index private.
    sp.run(["git", "init", "-q"], cwd=work, check=True)
    sp.run(["git", "add", "-f", "."], cwd=work, check=True)
    sys.exit(sp.call([sys.executable, "-B", "tools/run_regression.py",
                      "--blender", sys.argv[1], "--scene", folder / "mts_dpd.blend",
                      "--out", reports, "--timeout", "420", "--keep-reports", "2", *sys.argv[2:]], cwd=work))
finally:
    if tmp.resolve() == tmp and os.path.samestat(created, tmp.stat()):
        shutil.rmtree(tmp)
PY
