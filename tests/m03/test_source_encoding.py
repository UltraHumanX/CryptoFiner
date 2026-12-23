"""Check tracked source files for common UTF-8 decoding damage."""

import pathlib
import subprocess
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[2]
SUFFIXES = {".py", ".rs", ".toml", ".js", ".jsx", ".ts", ".ps1", ".sh", ".css", ".html"}
# Encode signatures as escapes so this test itself remains valid source text.
SIGNATURES = (
    "\u00c3", "\u00c2", "\u00e2\u20ac", "\u00f0\u0178",
    "\u0412\u00b0", "\u0412\u00b7", "\u0412\u00ab",
    "\u0432\u0402", "\u0432\u20ac", "\ufffd",
)


class SourceEncodingTests(unittest.TestCase):
    def test_tracked_source_is_utf8_without_mojibake(self):
        names = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT)
        for name in names.decode("utf-8").split("\0"):
            path = ROOT / name
            if not name or path.suffix.lower() not in SUFFIXES:
                continue
            with self.subTest(path=name):
                source = path.read_text(encoding="utf-8")
                for signature in SIGNATURES:
                    self.assertNotIn(signature, source)


if __name__ == "__main__":
    unittest.main()
