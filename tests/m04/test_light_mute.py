"""Pass mute uses the same scene-linear deltas as a zero gain, without storing one."""
import ast
import importlib.util
import math
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace as NS
import unittest
from unittest.mock import patch

import numpy as np


ROOT = Path(__file__).resolve().parents[2]


def definitions(module, names, **bindings):
    source = ROOT / (module + ".py")
    tree = ast.parse(source.read_text(encoding="utf-8"))
    body = [node for node in tree.body if
            isinstance(node, ast.FunctionDef) and node.name in names or
            isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) in names]
    result = ModuleType("mute_fixture." + module)
    vars(result).update(__package__="mute_fixture", **bindings)
    exec(compile(ast.Module(body, []), str(source), "exec"), vars(result))
    return result


def load(name):
    spec = importlib.util.spec_from_file_location("mute_fixture." + name, ROOT / (name + ".py"))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


class LightMute(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.grade = definitions("grade", {"light_edits", "light_gain", "_linear", "LIGHT_FIELDS",
                                         "LIGHT_PASSES", "_bypassed_light_stack"})
        cls.ops = definitions("ops", {"MASK_VALUES", "_values", "_set_mask_values"}, grade=cls.grade)
        cls.mix = load("light_mix")
        cls.colors = load("selection_colors")

    def setUp(self):
        self.session = NS(transmission=True)
        package = NS(ops=NS(lighting_for=lambda scene: self.session), selection_colors=self.colors)
        modules = patch.dict(sys.modules, {"mute_fixture": package, "mute_fixture.grade": self.grade})
        modules.start()
        self.addCleanup(modules.stop)
        self.item = NS(enabled=True, light_enabled=True, selections=[])
        for key in self.grade.LIGHT_PASSES:
            setattr(self.item, "light_" + key, 100.)
            setattr(self.item, "light_color_" + key, (1.,)*3)
        self.settings = NS(items=[NS(**dict(vars(self.item), selections=[])), self.item], light_pass=True,
                           id_data=object())

    def edits(self):
        return self.grade.light_edits(self.settings)

    def test_all_passes_equal_zero_gain_on_only_one_object_and_restore_precisely(self):
        self.assertEqual(self.edits(), ())  # legacy objects with no mute fields
        self.assertEqual(tuple(self.grade.LIGHT_PASSES), self.mix.KEYS)
        for key in self.mix.KEYS:
            with self.subTest(key=key):
                gain, color, mute = ("light_" + key, "light_color_" + key, "light_muted_" + key)
                setattr(self.item, gain, 123.456789)
                setattr(self.item, color, (.123456, .73, .94))
                initial = self.edits()
                setattr(self.item, mute, True)
                self.assertEqual(self.edits(), ((1, key, (-1.,)*3),))
                self.assertEqual(getattr(self.item, gain), 123.456789)
                self.assertEqual(getattr(self.item, color), (.123456, .73, .94))
                setattr(self.item, mute, False)
                self.assertEqual(self.edits(), initial)
                setattr(self.item, gain, 100.)
                setattr(self.item, color, (1.,)*3)

    def test_neutral_gain_mute_bypass_and_missing_pass(self):
        self.item.light_muted_transmission_direct = True
        key = "transmission_direct"
        self.assertEqual(self.edits(), ((1, key, (-1.,)*3),))
        self.settings.compare = True  # Legacy saved value must be inert.
        self.assertEqual(self.edits(), ((1, key, (-1.,)*3),))
        for owner, attr, value in ((self.settings, "light_pass", False),
                                   (self.item, "enabled", False), (self.session, "transmission", False)):
            with patch.object(owner, attr, value):
                self.assertFalse(self.edits())
        self.item.light_enabled = False
        self.assertFalse(self.edits())
        render = NS(outputs={name: NS(enabled=True) for name in self.grade.LIGHT_PASSES[key]})
        topology = repr([(1, key)])
        self.assertEqual(self.grade._bypassed_light_stack(self.settings, render, topology),
                         "bypass:" + topology)

    def test_recolor_does_not_restore_muted_diffuse_contribution(self):
        self.item.selections.append(NS(source_color=(.4, .1, .2), replacement=(0., 1., 0.),
                                       hue_shift=0., chroma=0., lightness=0., tolerance=5.,
                                       softness=5., strength=100.))
        self.item.light_muted_diffuse_direct = True
        self.item.light_diffuse_indirect = 150.
        index, key, payload = self.edits()[-1]
        self.assertEqual((index, key), (1, "selection"))
        self.assertEqual(payload[:2], ((0.,)*3, (1.5,)*3))
        self.item.light_enabled = False
        self.assertEqual(self.edits()[-1][2][:2], ((1.,)*3, (1.,)*3))

    def test_mask_state_round_trip_and_default_flags(self):
        tree = ast.parse((ROOT / "props.py").read_text(encoding="utf-8"))
        mask = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "CCB_Mask")
        fields = {n.target.id: n.annotation for n in mask.body if isinstance(n, ast.AnnAssign)}
        for key in self.mix.KEYS:
            name = "light_muted_" + key
            self.assertIn(name, self.ops.MASK_VALUES)
            self.assertIn(name, self.grade.LIGHT_FIELDS)
            field = fields[name]
            self.assertEqual(field.func.id, "BoolProperty")
            args = {kw.arg: kw.value for kw in field.keywords}
            self.assertIs(args["default"].value, False)
            self.assertEqual(args["update"].id, "_grade_update")
            setattr(self.item, name, key == "emission")
        values = self.ops._values(self.item, self.grade.LIGHT_FIELDS)
        restored = NS()
        self.ops._set_mask_values(restored, values)
        self.assertEqual(vars(restored), values)

    def test_fractional_coverage_preserves_outside_rgb_and_alpha(self):
        one = np.ones((1, 3), dtype=np.float32)
        alpha = np.array([[.25, .75, 1.]], dtype=np.float32)
        snapshot = NS(combined=(one, one, one, alpha),
                      passes=dict.fromkeys(self.mix.REQUIRED, (one*.5,)*3))
        mixer = self.mix.Mixer(snapshot)
        mask = np.array([[0., .5, 1.]], dtype=np.float32), (slice(0, 1), slice(0, 3))
        self.item.light_muted_glossy_direct = True
        (index, key, delta), = self.edits()
        output = mixer.render_objects({index: {key: tuple(1.+d for d in delta)}}, [None, mask])
        np.testing.assert_array_equal(output[..., 3], alpha)
        np.testing.assert_array_equal(output[0, :, :3], [[1.]*3, [.875]*3, [.75]*3])

    def test_old_recipe_applies_its_gain_without_inheriting_destination_mute(self):
        fields = {"light_emission": NS(type="FLOAT", is_array=False, array_length=0,
                                        hard_min=0., hard_max=400.),
                  "light_muted_emission": NS(type="BOOLEAN")}
        props = NS(CCB_Mask=NS(bl_rna=NS(properties=fields)))
        presets = definitions("presets", {"_validate", "_validate_field"}, grade=self.grade,
                              ops=self.ops, props=props, math=math)
        for supplied in ({}, {"light_muted_emission": True}):
            recipe = dict(light_emission=120., **supplied)
            self.item.light_muted_emission = self.item.light_muted_glossy_direct = True
            presets._validate(recipe, False)
            self.ops._set_mask_values(self.item, recipe)
            self.assertEqual(self.item.light_muted_emission, bool(supplied))
            self.assertTrue(self.item.light_muted_glossy_direct)
        with self.assertRaises(ValueError):
            presets._validate({"light_emission": 120., "light_muted_emission": 1}, False)
