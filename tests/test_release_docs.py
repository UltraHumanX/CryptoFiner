import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools import release_docs as docs


def manifest(channel="prerelease"):
    return {"version": "0.8.3", "channel": channel, "commit": "a" * 40,
            "assets": [{"name": f"CryptoFiner-0.8.3-{p}.zip", "sha256": str(i) * 64, "size": 100 + i}
                       for i, p in enumerate(docs.PLATFORMS, 1)]}


def readme():
    return f"""# CryptoFiner

## Download

| Platform | Stable · [0.8.0]({docs.REPO}/releases/tag/v0.8.0) | Pre-release · [0.8.2]({docs.REPO}/releases/tag/v0.8.2) |
| :--- | :--- | :--- |
| **Windows x64** | [Download ZIP](old) | [Download ZIP](new) |
| **macOS · Apple Silicon** | — | [Download ZIP](new) |

[Windows x64 source]({docs.REPO}/tree/{'b' * 40}) · [Apple Silicon source]({docs.REPO}/tree/{'c' * 40})

<details>
| Release | Platform | SHA-256 |
| --- | --- | --- |
| 0.8.0 | Windows x64 | `{'d' * 64}` |
| 0.8.2 prerelease | Windows x64 | `{'e' * 64}` |
| 0.8.2 prerelease | macOS Apple Silicon | `{'f' * 64}` |
| 0.8.1 prerelease | Windows x64 | `{'0' * 64}` |
</details>

## Quick start

Keep this section.

## Release highlights

### [0.8.2](old) · Preview

- Earlier highlight.

## Updates

Keep updates.
"""


SOURCE = """# CryptoFiner Changes

## 0.8.3 - Windows x64 and macOS on Apple Silicon (pre-release, in development)

### Unified platform build

- Improved previews.

## 0.8.2 - Windows x64

- Previous release.
"""


class ReleaseDocsTests(unittest.TestCase):
    def test_render_and_repeat(self):
        r, c, n = docs.render(readme(), SOURCE, manifest(), SOURCE)
        self.assertIn("Stable · [0.8.0]", r)
        self.assertIn("Pre-release · [0.8.3]", r)
        self.assertIn("0.8.1 prerelease", r)
        self.assertIn("0.8.2 prerelease", r)
        self.assertIn("Keep this section.", r)
        self.assertIn("Keep updates.", r)
        self.assertIn("Previous release.", c)
        self.assertIn("Improved previews.", n)
        self.assertTrue(n.startswith("[Release]("))
        self.assertNotIn("# CryptoFiner", n)
        self.assertNotIn("Unified platform build", n)
        self.assertIn("### Unified platform build", c)
        self.assertIn("a" * 40, c)
        self.assertEqual((r, c, n), docs.render(r, c, manifest(), SOURCE))
        self.assertEqual((r, c, n), docs.render(r, c, manifest(), c))

    def test_release_title(self):
        title, notes = docs.release_copy("### Faster previews\n\n- GPU", "0.8.3")
        self.assertEqual(title, "CryptoFiner 0.8.3 — Faster previews")
        self.assertEqual(notes, "- GPU")
        for heading in ("", "### ", "### CryptoFiner 0.8.3", "### Faster previews\n# CryptoFiner 0.8.3"):
            with self.subTest(heading=heading), self.assertRaises(ValueError):
                docs.release_copy(heading + "\n- GPU", "0.8.3")

    def test_promotion_and_replacement(self):
        r, c, _ = docs.render(readme(), SOURCE, manifest(), SOURCE)
        r, c, n = docs.render(r, c, manifest("stable"), SOURCE)
        self.assertIn("Stable · [0.8.3]", r)
        self.assertIn("Pre-release · [0.8.2]", r)
        self.assertEqual(c.count("## 0.8.3 -"), 1)
        self.assertIn("(stable)", c)
        changed = manifest("stable")
        changed["assets"][0]["sha256"] = "9" * 64
        new, _, _ = docs.render(r, c, changed, SOURCE)
        self.assertIn("9" * 64, new)
        self.assertNotIn("1" * 64, new)

    def test_initialize_old_readme(self):
        old = "# CryptoFiner\n\nOld intro.\n\n## What’s new\n\nOld text.\n"
        r, _, _ = docs.render(old, SOURCE, manifest(), SOURCE, readme())
        self.assertIn("Old text.", r)
        self.assertIn("## Download", r)
        self.assertIn("## Release highlights", r)

    def test_invalid_manifest(self):
        for key, value in (("version", "../x"), ("channel", "beta"), ("commit", "abc"), ("assets", [])):
            data = manifest()
            data[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                docs.validate(data)
        for key, value in (("name", "../x.zip"), ("sha256", "0"), ("size", True), ("size", 0)):
            data = copy.deepcopy(manifest())
            data["assets"][0][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                docs.validate(data)
        data = manifest()
        data["assets"][1] = data["assets"][0]
        with self.assertRaises(ValueError):
            docs.validate(data)

    def test_cli_check_never_writes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "README.md").write_text(readme(), encoding="utf-8")
            (root / "CHANGELOG.md").write_text(SOURCE, encoding="utf-8")
            m = root / "manifest.json"
            m.write_text(json.dumps(manifest()), encoding="utf-8")
            notes = root / "notes.md"
            cmd = [sys.executable, "-B", str(docs.SOURCE.parent / "tools/release_docs.py"),
                   "--root", str(root), "--manifest", str(m), "--notes", str(notes)]
            before = (root / "README.md").read_bytes()
            result = subprocess.run(cmd + ["--check"], capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(notes.exists())
            self.assertEqual(before, (root / "README.md").read_bytes())
            subprocess.run(cmd, check=True, capture_output=True)
            subprocess.run(cmd + ["--check"], check=True, capture_output=True)


if __name__ == "__main__":
    unittest.main()
