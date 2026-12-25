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
import shutil
import subprocess as sp
import sys
import tempfile

folder = Path.cwd()
reports = Path.home() / "Desktop/Development/CryptoFiner Reports"
with tempfile.TemporaryDirectory(prefix="CryptoFiner-") as tmp:
    work = Path(tmp) / "source"
    shutil.copytree(folder / "source", work)
    # The encoding suite enumerates indexed source paths. Keep the index private.
    sp.run(["git", "init", "-q"], cwd=work, check=True)
    sp.run(["git", "add", "-f", "."], cwd=work, check=True)
    sys.exit(sp.call([sys.executable, "-B", "tools/run_regression.py",
                      "--blender", sys.argv[1], "--scene", folder / "mts_dpd.blend",
                      "--out", reports, "--timeout", "420", *sys.argv[2:]], cwd=work))
PY
