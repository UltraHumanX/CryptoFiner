"""Color keys are derived only from source albedo inside the object."""
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np


root = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("selection_colors", root / "selection_colors.py")
colors = importlib.util.module_from_spec(spec)
spec.loader.exec_module(colors)
mix_spec = importlib.util.spec_from_file_location("selection_fixture.light_mix", root / "light_mix.py")
mix = importlib.util.module_from_spec(mix_spec)
mix_spec.loader.exec_module(mix)


class SelectionColors(unittest.TestCase):
    def test_hdr_crop_preserves_straight_keys_and_opaque_mixtures(self):
        alpha = np.ones((6, 8), np.float32)
        box = slice(1, 3), slice(2, 6)
        alpha[box][0] = (1., .75, .5, .25)
        source = np.array((2.25, .25, .0625), np.float32)
        other = np.array((.25, 1., .5), np.float32)
        coverage = np.ones((2, 4), np.float32)
        coverage[1] = (1., .75, .5, .25)
        raw = np.full((*alpha.shape, 3), 9., np.float32)
        raw[box] = alpha[box][..., None] * source
        raw[box][1] += (1. - coverage[1, :, None]) * (other - source)
        passes = dict.fromkeys(mix.REQUIRED, (alpha,) * 3)
        passes["Diffuse Color"] = tuple(raw.transpose(2, 0, 1))
        mixer = mix.Mixer(SimpleNamespace(combined=(alpha,) * 4, passes=passes))
        region = coverage, box
        with patch.dict(sys.modules, {"selection_fixture": SimpleNamespace(selection_colors=colors)}):
            self.assertEqual(mixer.palette(region), (tuple(source),))
            for x in range(2, 6):
                self.assertEqual(mixer.sample(region, x, 4), tuple(source))
            self.assertEqual(mixer.sample(region, 4, 3), tuple((source + other) / 2))
            self.assertIsNone(mixer.sample(region, 5, 3))
        film = mixer.diffuse("Diffuse Color", (slice(3, 5), box[1]))
        keys = colors.straighten(film[..., :3], film[..., 3])
        np.testing.assert_array_equal(keys[1], np.broadcast_to(source, (4, 3)))
        np.testing.assert_array_equal(keys[0], raw[box][1])
        np.testing.assert_array_equal(mixer.diffuse("Diffuse Color", (slice(3, 5), box[1]))[::-1, :, :3],
                                      raw[box])

    def test_partial_film_keys_and_raw_light_amplitude(self):
        # A mixed opaque pixel has fractional object coverage but full film alpha.
        alpha = np.array([[1., .5, .25, 1.], [0., 1.e-7, 1.e-6, 2.e-6]], np.float32)
        coverage = np.ones_like(alpha)
        coverage[0, 3] = .5
        region = coverage, (slice(0, 2), slice(0, 4))
        source = np.array([.8, .25, 0.], np.float32)
        raw = alpha[..., None] * source
        raw[0, 3] = (.25, .5, .25)
        raw[1, :3] = 1.  # Even residual color at unusable alpha cannot supply a key.
        planes = tuple(raw.transpose(2, 0, 1))
        one = np.ones_like(alpha)
        passes = dict.fromkeys(mix.REQUIRED, (one, one, one))
        passes["Diffuse Color"] = planes
        mixer = mix.Mixer(SimpleNamespace(combined=(one, one, one, alpha), passes=passes))
        package = SimpleNamespace(selection_colors=colors)
        with patch.dict(sys.modules, {"selection_fixture": package}):
            self.assertEqual(mixer.palette(region), (tuple(source),))
            for x in range(3):
                self.assertEqual(mixer.sample(region, x, 1), tuple(source))
                self.assertIsNone(mixer.sample(region, x, 0))
            self.assertEqual(mixer.sample(region, 3, 1), tuple(raw[0, 3]))
            self.assertIsNotNone(mixer.sample(region, 3, 0))
        film = mixer.diffuse("Diffuse Color", region[1])[::-1]
        np.testing.assert_array_equal(film[..., 3], alpha)
        np.testing.assert_array_equal(film[..., :3], raw)
        keys = colors.straighten(film[..., :3].copy(), film[..., 3])
        np.testing.assert_array_equal(keys[1, :3], 0.)
        np.testing.assert_array_equal(keys[0, :3], np.broadcast_to(source, (3, 3)))
        # The key is constant, while the peak used for the shift retains coverage.
        np.testing.assert_array_equal(film[0, :3, :3].max(axis=1)/source.max(), alpha[0, :3])
        np.testing.assert_array_equal(mixer.base[::-1, :, 3], alpha)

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
        self.assertIsNone(colors.active_color(rule,source))
        rule.replacement = (1., 0., 0.)
        rule.hue_shift = 120.
        np.testing.assert_allclose(colors.replacement(rule), (0., 1., 0.), atol=1e-12)
        self.assertEqual(colors.active_color(rule,source,colors.display(source)), colors.replacement(rule))
        self.assertIsNone(colors.active_color(rule,(.001,0.,0.)))
        rule.lightness = -100.
        self.assertEqual(colors.replacement(rule), (0., 0., 0.))
        self.assertEqual(colors.active_color(rule,source), (0., 0., 0.))
        rule.strength = 0.
        self.assertIsNone(colors.active_color(rule,source))
        self.assertFalse(colors.edit(SimpleNamespace(selections=[rule])))


class CroppedInfluence(unittest.TestCase):
    def test_offset_sparse_coverage_and_fallback(self):
        shape = (7, 13)
        ones = np.ones(shape, np.float32)
        value = np.arange(ones.size, dtype=np.float32).reshape(shape)
        planes = dict.fromkeys(mix.REQUIRED, (ones,)*3)
        planes["Diffuse Direct"] = (value,)*3
        mixer = mix.Mixer(SimpleNamespace(combined=(ones,)*4, passes=planes))
        mixer._rows = 2
        box = slice(1,6), slice(3,12)
        mask = np.zeros((5,9), np.float32)
        mask[0,3] = mask[4,5] = 1.
        mask[3,7] = .5
        a,b,c = mixer.influence([(mask,box), (mask*.5,box), (mask*0,box)])
        self.assertEqual(a["diffuse_direct"], value[box][mask==1].mean(dtype=np.float64))
        self.assertEqual(b["diffuse_direct"], value[box][mask>0].mean(dtype=np.float64))
        self.assertFalse(any(c.values()))
