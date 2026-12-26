"""Working render retention, ownership and preview checks without a Blender process."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import managed_files as files


class WorkingFiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "CryptoFiner"
        journal = patch.object(files, "_root", Path(tmp.name) / "journal")
        journal.start()
        self.addCleanup(journal.stop)
        self.addCleanup(files.release_renders)

    def publish(self, keep=1, scene="Scene", protected=()):
        folder = files.new_render(self.root)
        stamps = {}
        for name in ("beauty.png", "render.exr"):
            path = folder / name
            path.write_bytes(b"test")
            stamps[path] = files._identity(path)
        files.publish_render(scene, folder, stamps, keep, protected)
        return folder

    def previous(self, folder):
        return self.root / "Previous" / folder.name

    def test_retention_and_active_scenes(self):
        a = self.publish()
        other = self.publish(scene="Other")
        b = self.publish()
        self.assertTrue(other.is_dir() and b.is_dir() and self.previous(a).is_dir())
        c = self.publish(keep=2)
        self.assertEqual(len(files.render_preview(self.root, (), "Scene")), 4)
        self.assertEqual(files.working_size(self.root), 32)
        d = self.publish(keep=0, protected={c})
        self.assertFalse(self.previous(a).exists() or self.previous(b).exists())
        self.assertTrue(c.is_dir() and d.is_dir() and other.is_dir())

    def test_confirmed_set_only(self):
        a = self.publish()
        b = self.publish()
        preview = files.render_preview(self.root, (), "Scene")
        self.assertEqual(len(preview), 2)
        self.assertFalse(files.render_preview(self.root, (), "Other"))
        self.assertEqual(files.clear_renders(self.root, preview, (), "Other"), 0)
        self.publish(keep=2)
        self.assertEqual(files.clear_renders(self.root, preview, {self.previous(a)}, "Scene"), 0)
        self.assertEqual(files.clear_renders(self.root, preview, (), "Scene"), 8)
        self.assertFalse(self.previous(a).exists())
        self.assertTrue(self.previous(b).is_dir())

    def test_edits_and_foreign_paths(self):
        a = self.publish()
        b = self.publish()
        preview = files.render_preview(self.root, (), "Scene")
        (self.previous(a) / "beauty.png").write_bytes(b"edited")
        self.assertEqual(files.clear_renders(self.root, preview, (), "Scene"), 0)
        (b / "artist.psd").write_bytes(b"artist")
        self.publish(keep=0)
        self.assertEqual((b / "artist.psd").read_bytes(), b"artist")
        self.assertEqual((self.previous(a) / "beauty.png").read_bytes(), b"edited")
        self.assertFalse(files.render_preview(self.root, (), "Scene"))

    def test_reopen_and_locked_owner(self):
        a = self.publish()
        with patch.object(files, "_render_leases", {}):
            b = self.publish()
            self.assertTrue(a.exists() and b.exists())
            files.release_renders()
        files.release_renders()
        self.publish(keep=2)
        self.assertTrue(self.previous(a).exists() and self.previous(b).exists())

    def test_mask_referenced_by_second_scene(self):
        scope = files.working_scope("example.blend", "Scene")
        current = files.working_folder(self.root, "Current")
        folder = files.generation(current)
        mask = folder / "000_Cube.png"
        files.write_batch(scope, folder, [(mask,)], lambda p: p.write_bytes(b"mask"))
        files.commit_masks(scope, folder, {}, protected={folder})
        self.assertEqual(mask.read_bytes(), b"mask")
        files.commit_masks(scope, folder, {})
        self.assertFalse(mask.exists())

    def test_untracked_render_and_masks_survive_cleanup(self):
        a = self.publish()
        self.publish()
        preview = files.render_preview(self.root, (), "Scene")
        foreign = self.root / "Previous" / "Render-2024-12-01-12.00.00-CryptoFiner"
        foreign.mkdir()
        unknown = foreign / "render.exr"
        unknown.write_bytes(b"artist")
        saved = self.root / "Current" / "masks" / "cf-2024-12-01-12.00.00-CryptoFiner"
        saved.mkdir(parents=True)
        mask = saved / "000_Cube.png"
        mask.write_bytes(b"mask")
        forged = preview + tuple((p, files._identity(p)) for p in (unknown, mask))
        self.assertEqual(files.clear_renders(self.root, forged, (), "Scene"), 8)
        self.assertFalse(self.previous(a).exists())
        self.assertEqual(unknown.read_bytes(), b"artist")
        self.assertEqual(mask.read_bytes(), b"mask")


if __name__ == "__main__":
    unittest.main()
