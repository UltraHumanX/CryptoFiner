"""Rebuild the CryptoFiner atlas with resvg-py and Pillow."""
import base64
import io
from pathlib import Path
import zlib

from PIL import Image
import resvg_py

root = Path(__file__).resolve().parents[1]
source = root / "resources/icons"
module = root / "icons.py"
header = module.read_text(encoding="utf8").split("# Generated atlas")[0]
names = header.split('NAMES = """')[1].split('"""')[0].split()
atlas = bytearray()
assert set(names) == {path.stem for path in source.glob("*.svg")}
for name in names:
    svg = (source / (name + ".svg")).read_text(encoding="utf8")
    png = resvg_py.svg_to_bytes(svg_string=svg, width=96, height=96)
    mask = Image.open(io.BytesIO(png)).convert("RGBA").getchannel("A")
    assert mask.getbbox(), name
    atlas.extend(mask.transpose(Image.Transpose.FLIP_TOP_BOTTOM).tobytes())
data = base64.b85encode(zlib.compress(atlas, 9))
with module.open("w", encoding="utf8", newline="\n") as out:
    out.write(header + "# Generated atlas\nDATA = (\n")
    for start in range(0, len(data), 100):
        out.write(f"    {data[start:start+100]!r}\n")
    out.write(")\n")
