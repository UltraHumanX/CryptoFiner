"""V8-14 preflight using the real operators' helpers and EXR header parsing."""
import ast
from pathlib import Path
import re
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock


ROOT = Path(__file__).resolve().parents[2]


class Images(dict):
    def __iter__(self):
        return iter(self.values())


def load(env, filename, names):
    tree = ast.parse((ROOT / filename).read_text(encoding="utf8"))
    tree.body = [node for node in tree.body if
                 (isinstance(node, ast.FunctionDef) and node.name in names) or
                 (isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
                  and node.targets[0].id in names)]
    exec(compile(tree, filename, "exec"), env)


class PassStatus(unittest.TestCase):
    def setUp(self):
        self.layer = NS(name="Beauty", use=True, use_pass_combined=False, use_pass_uv=False,
                        use_pass_cryptomatte_object=False, use_pass_cryptomatte_asset=True,
                        use_pass_cryptomatte_material=False, use_pass_z=True, update_render_passes=Mock())
        self.settings = NS(layer="CryptoObject", layers=[], items=[], status="")
        self.scene = NS(crypto_color=self.settings, session_uid=4, frame_current=1,
                        render=NS(engine="CYCLES"))
        self.context = NS(scene=self.scene, view_layer=self.layer)
        self.image = NS(session_uid=8, type="RENDER_RESULT", has_data=False, render_slots=NS(active_index=0))
        self.images = Images({"Render Result": self.image})
        self.env = dict(bpy=NS(data=NS(images=self.images)), rendering=Mock(return_value=False),
                        _render_failed=False, re=re, grade=NS(view_layer=lambda scene, layer: layer))
        load(self.env, "ops.py", {"_BASE_FLAGS", "_LIGHT_FLAGS", "_TRANSMISSION_FLAGS", "_PASS_FLAGS",
                                 "lighting", "_retained_lighting", "PASS_PROPS", "_render_config", "_pass_data",
                                 "NO_RENDER", "_pass_source", "_needs_uv", "_pass_requirements",
                                 "_enable_flags", "enable_required", "missing_passes", "pass_status",
                                 "configure_lighting", "_wants_lighting", "_matching_lighting", "lighting_for"})

    def state(self):
        return self.env["pass_status"](self.context)[0]

    def enable(self, **kw):
        return self.env["enable_required"](self.context, **kw)

    def data(self, *extra):
        self.image.has_data = True
        self.env["_pass_data"] = (self.env["_pass_source"](self.scene),
                                  {"Beauty.Combined", "Beauty.CryptoObject", *extra})

    def test_minimum_and_manual_changes(self):
        self.assertEqual(self.state(), "MISSING")
        self.assertEqual(self.env["missing_passes"](self.context), ["Combined", "Object"])
        self.assertTrue(self.enable())
        self.assertTrue(self.layer.use_pass_combined and self.layer.use_pass_cryptomatte_object)
        self.assertTrue(self.layer.use_pass_z and self.layer.use_pass_cryptomatte_asset)
        self.assertFalse(self.layer.use_pass_uv or self.layer.use_pass_cryptomatte_material)
        self.assertEqual(self.state(), "UNKNOWN")
        self.enable()
        self.layer.update_render_passes.assert_called_once_with()
        self.data()
        self.assertEqual(self.state(), "READY")
        self.layer.use_pass_cryptomatte_object = False
        self.assertEqual(self.state(), "MISSING")
        self.settings.status = ""
        self.assertTrue(self.enable())
        self.assertEqual(self.state(), "READY")
        self.assertEqual(self.settings.status, "")
        self.settings.layer = "CryptoAsset"
        self.assertEqual(self.state(), "STALE")
        self.data("Beauty.CryptoAsset")
        self.assertEqual(self.state(), "READY")

    def test_lighting_requires_opt_in_and_cycles(self):
        flags = self.env["_LIGHT_FLAGS"]
        configure = self.env["configure_lighting"]
        for prop in flags.values():
            setattr(self.layer, prop, False)
        self.assertFalse(configure(self.context))
        self.settings.light_pass = True
        self.scene.render.engine = "BLENDER_EEVEE"
        self.assertFalse(configure(self.context))
        self.assertTrue(all(not getattr(self.layer, prop) for prop in flags.values()))
        self.scene.render.engine = "CYCLES"
        self.assertTrue(configure(self.context))
        self.assertTrue(all(getattr(self.layer, prop) for prop in flags.values()))
        self.assertTrue(configure(self.context))
        self.layer.update_render_passes.assert_called_once_with()
        self.assertTrue(self.enable())
        self.data()
        self.assertEqual(self.state(), "STALE")
        self.data(*("Beauty." + name for name in flags))
        self.assertEqual(self.state(), "READY")
        self.settings.light_pass = False
        self.assertFalse(configure(self.context))
        self.assertTrue(all(getattr(self.layer, prop) for prop in flags.values()))

    def test_lighting_session_checks_source_and_matte(self):
        self.settings.light_pass = True
        self.settings.layer = "CryptoMaterial"
        self.settings.items = [NS(name="Mat")]
        self.env["bpy"].context = self.context
        self.env["_can_read"] = lambda scene: True
        self.image.has_data = True
        session = NS(origin=self.env["_pass_source"](self.scene), layer="CryptoMaterial",
                     names=("Mat",), view_layer="Beauty")
        self.env["lighting"] = session
        current = self.env["lighting_for"]
        self.assertIs(current(self.scene), session)
        for obj, attr, value in ((self.settings, "layer", "CryptoObject"),
                                 (self.settings.items[0], "name", "Other"),
                                 (self.layer, "name", "Different"),
                                 (self.scene, "frame_current", 2),
                                 (self.image.render_slots, "active_index", 1),
                                 (self.scene.render, "engine", "BLENDER_EEVEE")):
            old = getattr(obj, attr)
            setattr(obj, attr, value)
            self.assertIsNone(current(self.scene))
            setattr(obj, attr, old)
        self.assertIs(current(self.scene), session)

    def test_decoded_passes_survive_render_result_buffer_eviction(self):
        self.settings.light_pass = True
        self.settings.items = [NS(name="card")]
        self.env["bpy"].context = self.context
        self.env["_can_read"] = lambda scene: True
        self.image.has_data = False
        origin = self.env["_pass_source"](self.scene)
        session = NS(origin=origin, layer=self.settings.layer, names=("card",), view_layer="Beauty")
        self.env["lighting"] = session
        current = self.env["lighting_for"]
        self.assertIsNone(current(self.scene))
        self.env["_pass_data"] = (origin, {"Beauty.Diffuse Color"})
        self.assertIs(current(self.scene), session)
        self.env["lighting"] = None
        self.env["_retained_lighting"] = session
        self.assertIs(current(self.scene), session)
        self.scene.frame_current += 1
        self.assertIsNone(current(self.scene))
        self.scene.frame_current -= 1
        self.image.render_slots.active_index += 1
        self.assertIsNone(current(self.scene))
        self.image.render_slots.active_index -= 1
        self.image.session_uid += 1
        self.assertIsNone(current(self.scene))
        self.image.session_uid -= 1
        self.env["_can_read"] = lambda scene: False
        self.assertIsNone(current(self.scene))

    def test_transmission_flags_are_separate_and_toggles_preserve_valid_data(self):
        configure = self.env["configure_lighting"]
        base = self.env["_LIGHT_FLAGS"]
        glass = self.env["_TRANSMISSION_FLAGS"]
        self.layer.use_pass_shadow_catcher = False
        for prop in (*base.values(), *glass.values()):
            setattr(self.layer, prop, False)
        self.settings.light_transmission = True
        self.assertFalse(configure(self.context))
        self.assertTrue(self.enable())
        self.assertFalse(any(getattr(self.layer, p) for p in (*base.values(), *glass.values())))
        self.settings.light_pass = True
        self.settings.light_transmission = False
        self.assertTrue(configure(self.context))
        self.assertFalse(any(getattr(self.layer, p) for p in glass.values()))
        self.settings.light_transmission = True
        self.assertEqual(self.env["missing_passes"](self.context), list(glass))
        self.assertTrue(configure(self.context))
        self.assertTrue(all(getattr(self.layer, p) for p in glass.values()))
        self.assertFalse(self.layer.use_pass_shadow_catcher)
        self.data(*("Beauty." + name for name in base))
        self.assertEqual(self.state(), "STALE")
        self.data(*("Beauty." + name for name in (*base, *glass)))
        self.assertEqual(self.state(), "READY")
        self.env["bpy"].context = self.context
        self.env["_can_read"] = lambda scene: True
        session = NS(origin=self.env["_pass_source"](self.scene), layer="CryptoObject",
                     names=(), view_layer="Beauty", transmission=True)
        self.env["lighting"] = session
        self.settings.light_pass = False
        self.assertFalse(configure(self.context))
        self.assertIsNone(self.env["lighting"])
        self.settings.light_pass = True
        self.assertTrue(configure(self.context))
        self.assertIs(self.env["lighting"], session)
        self.settings.light_pass = False
        configure(self.context)
        self.scene.frame_current += 1
        self.settings.light_pass = True
        configure(self.context)
        self.assertIsNone(self.env["lighting"])

    def test_missing_matte_offers_uv_without_requiring_it_for_other_edits(self):
        self.settings.layer = "CryptoMaterial"
        self.layer.use_pass_combined = True
        missing = self.env["missing_passes"]
        self.assertEqual(missing(self.context), ["Material"])
        self.assertEqual(missing(self.context, offer_uv=True), ["Material", "UV"])
        self.layer.use_pass_uv = True
        self.assertEqual(missing(self.context, offer_uv=True), ["Material"])
        self.layer.use_pass_uv = False
        self.assertTrue(self.enable(uv=True))
        self.assertTrue(self.layer.use_pass_uv and self.layer.use_pass_cryptomatte_material)
        self.assertFalse(self.layer.use_pass_cryptomatte_object)
        self.layer.use_pass_uv = False
        self.assertEqual(missing(self.context, offer_uv=True), [])

    def test_uv_only_for_image_edits(self):
        self.enable()
        self.data()
        self.images["Texture"] = NS(type="IMAGE")
        fill = NS(enabled=True, paint="IMAGE", image=self.images["Texture"])
        item = NS(enabled=False, layers=[fill])
        self.settings.items.append(item)
        self.assertEqual(self.state(), "READY")
        item.enabled = True
        self.assertEqual(self.env["missing_passes"](self.context), ["UV"])
        self.enable()
        self.assertEqual(self.state(), "STALE")
        self.data("Beauty.UV")
        self.assertEqual(self.state(), "READY")
        self.settings.items.clear()
        self.layer.use_pass_uv = False
        self.enable(uv=True)
        self.assertTrue(self.layer.use_pass_uv)

    def test_unsupported_and_busy_do_not_write(self):
        self.scene.render.engine = "BLENDER_WORKBENCH"
        self.assertEqual(self.state(), "UNSUPPORTED")
        self.assertFalse(self.enable())
        self.scene.render.engine = "BLENDER_EEVEE"
        self.env["rendering"].return_value = True
        self.assertFalse(self.enable())
        self.env["rendering"].return_value = False
        del self.layer.use_pass_uv
        self.assertFalse(self.enable(uv=True))
        self.layer.update_render_passes.assert_not_called()
        self.assertFalse(self.layer.use_pass_combined)
        self.assertTrue(self.enable())

    def test_draw_avoids_unnecessary_stack_scans(self):
        self.settings.items = Mock()  # deliberately non-iterable
        self.assertEqual(self.state(), "MISSING")
        self.images["Texture"] = NS(type="IMAGE")
        self.layer.use_pass_uv = True
        self.assertEqual(self.env["missing_passes"](self.context), ["Combined", "Object"])
        self.layer.use_pass_combined = self.layer.use_pass_cryptomatte_object = True
        self.data("Beauty.UV")
        self.assertEqual(self.state(), "READY")

    def test_source_layer_and_engine(self):
        self.enable()
        self.image.has_data = True
        self.assertEqual(self.state(), "UNKNOWN")
        self.env["_render_config"] = (self.env["_pass_source"](self.scene), {"Beauty.Combined"})
        self.assertEqual(self.state(), "STALE")
        self.env["_render_config"] = None
        self.data()
        other = NS(**vars(self.layer))
        other.name = "Other"
        self.context.view_layer = other
        self.assertEqual(self.state(), "STALE")
        self.env["grade"].view_layer = lambda scene, layer: self.layer
        self.assertEqual(self.state(), "UNKNOWN")
        self.assertIn("Beauty", self.env["pass_status"](self.context)[1])
        self.context.view_layer = self.layer
        for owner, attr, value in [(self.scene.render, "engine", "BLENDER_EEVEE"),
                                   (self.scene, "session_uid", 10), (self.scene, "frame_current", 2),
                                   (self.image.render_slots, "active_index", 3), (self.image, "session_uid", 9)]:
            previous = getattr(owner, attr)
            setattr(owner, attr, value)
            self.assertEqual(self.state(), "STALE", attr)
            setattr(owner, attr, previous)
            self.assertEqual(self.state(), "READY")
        self.images.clear()
        self.assertEqual(self.state(), "UNKNOWN")

    def test_exr_metadata_is_layer_specific_and_requires_complete_channels(self):
        load(self.env, "crypto.py", {"decode", "CHANNEL_RE", "COMPONENT", "list_layers", "_pick_layer"})
        names = ["Beauty.Combined." + c for c in "RGBA"] + [
            "Beauty.UV.U", "Other.UV.U", "Other.UV.V", "Other.Combined.R",
            "Beauty.CryptoObject00.R", "Other.CryptoAsset00.R", "Other.CryptoAsset00.G"]
        header = {"channels": [(name, 0, 1, 1) for name in names]}
        self.env.update(exr=NS(read_file=Mock(return_value=b""), read_header=lambda _: header),
                        MissingLayer=ValueError)
        observed = []
        with self.assertRaises(ValueError):
            self.env["decode"]("test.exr", "CryptoObject", view_layer="Beauty", on_passes=observed.append)
        self.assertEqual(observed, [{"Beauty.Combined", "Other.UV", "Other.CryptoAsset"}])
        self.env["exr"].read_file.assert_called_once()


if __name__ == "__main__":
    unittest.main()
