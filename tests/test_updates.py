"""Check update handoff without a network connection or a Blender installation."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as Namespace
import unittest
from unittest.mock import Mock, patch


class UpdateHandoff(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        root = Path(self.folder.name)
        source = Path(__file__).resolve().parents[1] / "updates.py"
        spec = importlib.util.spec_from_file_location("bl_ext.local.crypto_color_bridge.updates", source)
        self.module = module = importlib.util.module_from_spec(spec)
        extensions = Mock()
        bpy = Namespace(types=Namespace(Operator=object), app=Namespace(online_access=True),
                        ops=Namespace(extensions=extensions, wm=Mock()))
        with patch.dict(sys.modules, {"bpy": bpy, module.__package__ + ".native": Namespace(LIBRARY=None)}):
            spec.loader.exec_module(module)
        self.addon = Namespace(bl_info={"version": (0, 8, 3)})
        modules = patch.dict(sys.modules, {module.__package__: self.addon})
        modules.start()
        self.addCleanup(modules.stop)
        self.repo = Namespace(remote_url=module.URL, module="managed", use_remote_url=True,
                              directory=str(root), enabled=True, use_sync_on_startup=False)
        self.local = Namespace(module=module.__package__, preferences=Namespace(
            photoshop_path="sample", presets_path="presets"))
        local_repo = Namespace(module="local", use_remote_url=False, remote_url="")
        prefs = Namespace(extensions=Namespace(repos=[local_repo, self.repo]),
                          addons={module.__package__: self.local})
        bpy.context = Namespace(preferences=prefs)
        bpy.ops.wm.save_userpref.return_value = {"FINISHED"}
        self.index = root / ".blender_ext" / "index.json"
        self.index.parent.mkdir()
        self.target = root / module.PACKAGE
        self.install = extensions.package_install

    def connect(self, platform, *, helper=True, installed=None):
        module = self.module
        entry = dict(id=module.PACKAGE, type="add-on", platforms=[platform], version="0.8.3")
        self.index.write_text(json.dumps({"data": [entry]}))

        def install(**kwargs):
            self.target.mkdir()
            for name in ("__init__.py", module.LIBRARY):
                (self.target / name).touch()
            if helper:
                (self.target / "cf_scroll.dylib").touch()
            (self.target / "blender_manifest.toml").write_text(
                f'id="{module.PACKAGE}"\ntype="add-on"\nversion="0.8.3"\nplatforms=["{installed or platform}"]')

        self.install.side_effect = install
        module.connect(module.bpy.context)

    def test_other_platform_only(self):
        for library, wrong in (("cf310.dll", "macos-arm64"), ("cf310.dylib", "windows-x64")):
            self.module.LIBRARY = library
            with self.assertRaisesRegex(RuntimeError, "No compatible"):
                self.connect(wrong)
            self.install.assert_not_called()

    def test_missing_scroll(self):
        self.module.LIBRARY = "cf310.dylib"
        with self.assertRaisesRegex(RuntimeError, "Download failed"):
            self.connect("macos-arm64", helper=False)
        self.assertEqual(self.local.module, self.module.__package__)
        self.assertFalse(self.repo.use_sync_on_startup)

    def test_mismatched_install(self):
        self.module.LIBRARY = "cf310.dll"
        with self.assertRaisesRegex(RuntimeError, "Catalog is not current"):
            self.connect("windows-x64", installed="macos-arm64")
        self.assertIsNone(self.module.pending)

    def test_success(self):
        self.module.LIBRARY = "cf310.dylib"
        self.connect("macos-arm64")
        self.assertEqual(self.local.module, "bl_ext.managed.crypto_color_bridge")
        self.assertEqual(self.module.pending, ("sample", "presets"))

    def test_never_downgrade_on_connect(self):
        self.addon.bl_info["version"] = (0, 8, 4)
        for library, platform in (("cf310.dll", "windows-x64"), ("cf310.dylib", "macos-arm64")):
            self.module.LIBRARY = library
            with self.assertRaisesRegex(RuntimeError, "No compatible"):
                self.connect(platform)
            self.install.assert_not_called()
            self.module.bpy.ops.wm.save_userpref.assert_not_called()
            self.assertEqual(self.local.module, self.module.__package__)


if __name__ == "__main__":
    unittest.main()
