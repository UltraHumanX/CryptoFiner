"""Numerical checks for the standalone Cycles reference mixer."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest

import numpy as np


path = Path(__file__).resolve().parents[2] / "light_mix.py"
spec = importlib.util.spec_from_file_location("light_mix", path)
mix = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mix)


def fixture():
    def planes(values, dtype=np.float32):
        return tuple(np.full((3, 2), v, dtype) for v in values)

    combined = planes((-2, 8, 0.125, 1))
    combined[0][0, 0] = -0.
    combined[2][1, 0] = np.nextafter(np.float32(1), np.float32(2))
    combined[3][:, 0] = (1, .25, -0.)
    passes = {name: planes((0, 0, 0)) for name in mix.REQUIRED}
    for i, family in enumerate(("Diffuse", "Glossy", "Transmission"), 1):
        passes[family + " Color"] = planes((.25, .5, 2), np.float16)
        passes[family + " Direct"] = planes((i, 2*i, -i))
        passes[family + " Indirect"] = planes((4*i, 8*i, 3*i))
    passes["Emission"] = planes((8, -4, 1))
    passes["Emission"][0][2, 0] = 16
    return SimpleNamespace(combined=combined, passes=passes)


class MixerTests(unittest.TestCase):
    def setUp(self):
        self.source = fixture()
        self.mixer = mix.Mixer(self.source)
        self.original = np.stack(self.source.combined, axis=-1)[::-1].copy()

    def check_frame(self, frame):
        self.assertTrue(frame.flags.c_contiguous)
        self.assertEqual(frame.dtype, np.float32)
        self.assertEqual(frame[..., 3].tobytes(), self.original[..., 3].tobytes())

    def test_neutral_reset_and_history(self):
        m = self.mixer
        self.assertFalse(m.base.flags.writeable)
        self.assertEqual(m.active, set(mix.KEYS))
        gains = {key: (i+.125, 1.01, .01) for i, key in enumerate(mix.KEYS)}
        first = m.render(gains)
        self.check_frame(first)
        before = first.tobytes()
        m.render({"emission": (2, 3, 4)}, solo="emission")
        for neutral in ({}, dict.fromkeys(mix.KEYS, (1., 1., 1.))):
            reset = m.render(neutral)
            self.check_frame(reset)
            self.assertEqual(reset.tobytes(), self.original.tobytes())
        self.assertEqual(first.tobytes(), before)
        self.assertEqual(m.render(dict(reversed(gains.items()))).tobytes(), before)

    def test_delta_preserves_residual_hdr_and_alpha(self):
        # R, G and B use different controls. Color is applied once to light only.
        gains = {"diffuse_direct": (3, 1, 1), "glossy_indirect": (1, 0, 1),
                 "transmission_direct": (1, 1, 2), "emission": (2, 1, 1)}
        frame = self.mixer.render(gains)
        self.check_frame(frame)
        expected = self.original.astype(np.float64)
        expected[..., :3] += (.5, -8, -6)
        expected[..., 0] += self.source.passes["Emission"][0][::-1]
        np.testing.assert_array_equal(frame, expected.astype(np.float32))
        self.assertEqual(frame[0, 0, 0], -2 + .5 + 16)

    def test_solo_is_edited_contribution_only(self):
        for i, family in enumerate(("diffuse", "glossy", "transmission"), 1):
            for kind, rgb in (("direct", (.25, 1, -2)), ("indirect", (1, 4, 6))):
                key = family + "_" + kind
                frame = self.mixer.render({key: (2, .5, 1), "emission": (7, 7, 7)}, solo=key)
                self.check_frame(frame)
                expected = np.array(rgb) * i * (2, .5, 1)
                np.testing.assert_array_equal(frame[..., :3], np.broadcast_to(expected, (3, 2, 3)))
        emission = self.mixer.render({}, solo="emission")
        self.check_frame(emission)
        np.testing.assert_array_equal(emission[..., :3], np.stack(self.source.passes["Emission"], -1)[::-1])

    def test_inactive_and_validation(self):
        for plane in self.source.passes["Diffuse Color"]:
            plane.fill(0)
        m = mix.Mixer(self.source)
        self.assertEqual(m.active, set(mix.KEYS) - {"diffuse_direct", "diffuse_indirect"})
        self.assertIs(m.render({"diffuse_direct": (9, 9, 9)}), m.base)
        self.assertFalse(m.render({}, solo="diffuse_indirect")[..., :3].any())
        for gains in ({"other": (1, 1, 1)}, {"emission": (1, 1)}, {"emission": (1, np.nan, 1)}):
            with self.assertRaises(ValueError):
                m.render(gains)
        with self.assertRaises(ValueError):
            m.render({}, solo="other")
        del self.source.passes["Glossy Direct"]
        with self.assertRaises(ValueError):
            mix.Mixer(self.source)

    def test_float64_intermediate_and_tile_boundary(self):
        # A FLOAT intermediate would lose the entire original signal here.
        for name in ("Diffuse Direct", "Diffuse Indirect"):
            self.source.passes[name][0].fill(2**30)
        m = mix.Mixer(self.source)
        m._rows = 2
        frame = m.render({"diffuse_direct": (2, 1, 1), "diffuse_indirect": (0, 1, 1)})
        np.testing.assert_array_equal(frame, self.original)

    def test_cropped_objects_overlap_and_signed_zero(self):
        m = self.mixer
        m._rows = 2
        weights = np.array([[0, .25], [.5, 1]], np.float32)
        masks = [(weights, (slice(0, 2), slice(0, 2))),
                 (np.ones((2, 1), np.float32), (slice(1, 3), slice(1, 2)))]
        edits = {1: {"diffuse_direct": (5, 1, 1)}, 0: {"emission": (2, 2, 1)}}
        frame = m.render_objects(edits, masks)
        self.check_frame(frame)
        expected = self.original.copy()
        expected[1:, :, 0] += weights[::-1] * 8
        expected[1:, :, 1] -= weights[::-1] * 4
        expected[:2, 1, 0] += 1
        np.testing.assert_array_equal(frame, expected)
        self.assertTrue(np.signbit(frame[2, 0, 0]))
        self.assertEqual(frame.tobytes(), m.render_objects(dict(reversed(edits.items())), masks).tobytes())
        self.assertIs(m.render_objects({}, masks), m.base)
        self.assertEqual(m.base.tobytes(), self.original.tobytes())
        np.testing.assert_array_equal(weights, [[0, .25], [.5, 1]])
        solo = m.render_objects(edits, masks, solo=(0, "emission"))
        self.check_frame(solo)
        rgb = np.zeros_like(solo[..., :3])
        rgb[1:] = weights[::-1, :, None] * (16, -8, 1)
        np.testing.assert_array_equal(solo[..., :3], rgb)
        self.assertEqual(m.render_objects({}, masks, solo=(1, "emission"))[0, 1, 0], 8)

    def test_object_deltas_round_once(self):
        weight = np.ones((1, 1), np.float32) * .5
        masks = [(weight, (slice(0, 1), slice(1, 2)))] * 2
        edits = {0: {"emission": (1 + 2**30, 1, 1)}, 1: {"emission": (1 - 2**30, 1, 1)}}
        self.assertEqual(self.mixer.render_objects(edits, masks).tobytes(), self.original.tobytes())

    def test_pass_visibility_is_local_to_the_mask_not_the_combined_frame(self):
        shape = (5, 8192)
        def rgb(value):
            return tuple(np.full(shape, value, np.float32) for _ in range(3))

        passes = {key: rgb(0.) for key in mix.REQUIRED}
        passes["Transmission Color"] = rgb(1.)
        direct = passes["Transmission Direct"][0]
        direct[1, 2:6] = 4.  # Bright neighbour in mixed pixels only.
        direct[2, 20] = .25  # A single highlight in a large, dim pass.
        passes["Transmission Indirect"] = rgb(.6)
        passes["Emission"][0][1:3, 10] = .00001
        passes["Glossy Direct"] = rgb(30.)  # No color product.
        combined = (*rgb(1.), np.ones(shape, np.float32))
        combined[3][2, 20] = .2  # Pure ownership on a transparent silhouette.
        source = SimpleNamespace(combined=combined, passes=passes)
        mixer = mix.Mixer(source)
        w = np.ones((1,shape[1]-2), np.float32)
        w[0,:5] = .995
        masks = [(w, np.s_[y:y+1, 1:-1]) for y in (1,2)]
        masks.append((w*0., masks[0][1]))
        for rows in (1, 32):
            mixer._rows = rows
            a,b,empty = mixer.analyze(masks)
            self.assertGreater(a.influence["transmission_direct"], 0.)
            self.assertEqual(b.influence["transmission_direct"], 0.)
            self.assertEqual(a.main, {"transmission_indirect"})
            self.assertEqual(b.main, {"transmission_direct","transmission_indirect"})
            self.assertEqual(a.available, b.available)
            self.assertEqual(a.available, b.main | {"emission"})
            self.assertFalse(empty.available or empty.main)
        self.assertEqual(direct[1,2], 4.)

    def test_weak_pass_can_be_reached_and_existing_edits_stay_visible(self):
        main = frozenset({"glossy_direct"})
        both = main | {"emission"}
        profile = mix.PassProfile({}, main, both)
        neutral = dict(light_emission=100., light_color_emission=(1.,)*3, light_muted_emission=False)
        item = SimpleNamespace(**neutral)
        self.assertEqual(profile.visible(item, False), main)
        self.assertEqual(profile.visible(item, True), both)
        for field, value in zip(neutral, (0., (1.,.1,.2), True)):
            edited = SimpleNamespace(**{**neutral, field:value})
            self.assertEqual(profile.visible(edited, False), both)

    def test_thin_masks_black_combined_and_negative_light(self):
        source = fixture()
        for plane in source.combined[:3]:
            plane.fill(0.)
        for planes in source.passes.values():
            for plane in planes:
                plane.fill(0.)
        source.passes["Emission"][0][1,0] = -.02
        source.passes["Emission"][0][2,0] = 20.  # Film alpha is zero.
        mixer = mix.Mixer(source)
        for rows in (1, 8):
            mixer._rows = rows
            weights = np.array([[0.], [.12], [1.]], np.float32)
            profile, = mixer.analyze([(weights, np.s_[0:3,0:1])])
            self.assertEqual(profile.influence["emission"], 0.)
            self.assertEqual(profile.main, {"emission"})
            self.assertEqual(profile.available, profile.main)
            weights[1,0] = 0.
            self.assertFalse(mixer.analyze([(weights, np.s_[0:3,0:1])])[0].available)

    def test_influence_matches_uncropped_strips(self):
        rng = np.random.default_rng(854)
        shape = (51, 173)
        def planes(dtype):
            return tuple((rng.normal(size=shape) * 32).astype(dtype) for _ in range(3))

        source = SimpleNamespace(combined=(*planes(np.float32), np.ones(shape, np.float32)),
                                 passes={k: planes(np.float16 if "Color" in k else np.float32)
                                         for k in mix.REQUIRED})
        mixer = mix.Mixer(source)
        mixer._rows = 7
        region = np.s_[3:49, 11:167]
        weight = np.zeros((46, 156), np.float32)
        weight[7:, 31:105:3] = 1.
        weight[-1, -1] = 1.
        selected = weight > 0
        sums = dict.fromkeys(mix.KEYS, 0.)
        denominator = 0.
        for y in range(0, len(weight), mixer._rows):
            rows = slice(y, y + mixer._rows)
            mask = selected[rows]
            denominator += np.abs(mixer.base[::-1][region][rows, :, :3][mask]).sum(dtype=np.float64)
            for (key, channel), (light, tint) in mixer._planes.items():
                values = light[::-1][region][rows][mask].astype(np.float64)
                if tint is not None:
                    values *= tint[::-1][region][rows][mask]
                sums[key] += np.abs(values).sum()
        reference = {key: value / denominator for key, value in sums.items()}
        for strength in (1., .5):
            self.assertEqual(mixer.influence([(weight * strength, region)]), [reference])

    def test_influence_interior_fallback_and_empty(self):
        self.mixer._rows = 1
        window = slice(0, 3), slice(0, 1)
        masks = [(np.array(weights, np.float32)[:, None], window)
                 for weights in ((.99, 1, 1), (.5, .25, 1), (0, 0, 1))]
        interior, fallback, empty = self.mixer.influence(masks)
        self.assertEqual(set(interior), set(mix.KEYS))
        self.assertAlmostEqual(interior["emission"], 13 / 8.125)
        self.assertAlmostEqual(interior["diffuse_direct"], 3.25 / 8.125)
        self.assertAlmostEqual(fallback["emission"], 26 / (8.125 + 10 + self.original[1, 0, 2].item()))
        self.assertEqual(empty, dict.fromkeys(mix.KEYS, 0.))


if __name__ == "__main__":
    unittest.main()
