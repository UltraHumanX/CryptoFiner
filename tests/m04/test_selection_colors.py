"""Color keys are derived only from source albedo inside the object."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest

import numpy as np


root = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("selection_colors", root / "selection_colors.py")
colors = importlib.util.module_from_spec(spec)
spec.loader.exec_module(colors)


class SelectionColors(unittest.TestCase):
    def test_palette_preserves_full_precision_and_rejects_edge_mixtures(self):
        a = np.zeros((12, 16, 3), np.float32)
        a[..., 1] = 1.
        box = slice(2, 8), slice(5, 15)
        mask = np.ones((6, 10), np.float32)
        a[box][:, :6] = (.1432789, .3, .7)
        a[box][:, 6:8] = (1., 0., 0.)
        mask[:, 8:] = .2
        expected = (tuple(a[2,5]), tuple(a[2,11]))
        for _ in range(2):
            self.assertEqual(colors.palette(a.transpose(2,0,1), (mask,box)), expected)
        self.assertEqual(colors.palette(a.transpose(2,0,1), (mask*.1,box)), ())

    def test_ranking_caps_slots_and_ignores_zero_albedo(self):
        rng = np.random.default_rng(16)
        rgb = rng.random((3, 60, 90), dtype=np.float32)
        mask = np.ones((60, 90), np.float32), (slice(0,60), slice(0,90))
        rgb[:] = rgb[:, :6, :9].repeat(10,axis=1).repeat(10,axis=2)
        self.assertEqual(len(colors.palette(rgb, mask)), colors.LIMIT)
        self.assertFalse(colors.palette(rgb*0., mask))

    def test_replacement_is_neutral_until_edited(self):
        source = (.34, .15, .001)
        rule = SimpleNamespace(source_color=source, replacement=colors.display(source),
                               strength=100., hue_shift=0., chroma=0., lightness=0.)
        self.assertFalse(colors.edit(SimpleNamespace(selections=[rule])))
        rule.replacement = (1., 0., 0.)
        rule.hue_shift = 120.
        np.testing.assert_allclose(colors.replacement(rule), (0., 1., 0.), atol=1e-12)
        rule.lightness = -100.
        self.assertEqual(colors.replacement(rule), (0., 0., 0.))
        rule.strength = 0.
        self.assertFalse(colors.edit(SimpleNamespace(selections=[rule])))
