"""Check the held pass, immutable GPU inputs and mask orientation without Blender."""
import ast
from collections import OrderedDict
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import weakref

import numpy as np


ROOT = Path(__file__).resolve().parents[2]


def definitions(filename, names, **env):
    source = ROOT / filename
    body = [node for node in ast.parse(source.read_text(encoding="utf-8")).body
            if isinstance(node, ast.FunctionDef) and node.name in names]
    exec(compile(ast.Module(body=body, type_ignores=[]), str(source), "exec"), env)
    return env


class LightSolo(unittest.TestCase):
    def setUp(self):
        self.item = SimpleNamespace(enabled=True, light_enabled=True, light_glossy_direct=200.,
                                    light_color_glossy_direct=(1., .5, 0.))
        target = ("CryptoObject", "card")
        self.session = SimpleNamespace(names=("glass", "card"), layer=target[0],
                                       influence=[{}, {"glossy_direct": 1.}])
        self.ui = SimpleNamespace(advanced=target, press=("light_solo", *target, "glossy_direct"),
                                  press_data=(3, id(self.session)))
        self.ops = SimpleNamespace(mask_map_version=3, reading="")
        grade = SimpleNamespace(_linear=definitions("grade.py", {"_linear"})["_linear"],
                                LIGHT_PASSES={"glossy_direct": ("Glossy Direct", "Glossy Color")})
        self.panel = definitions("panel.py", {"_solo_pass", "_light_tip"}, ui=self.ui, ops=self.ops,
                                 grade=grade, _owner=lambda *_: self.item)

    def test_gain_bypass_and_release_do_not_change_settings(self):
        held = self.panel["_solo_pass"]
        before = vars(self.item).copy()
        index, key, gain = held(None, self.session)
        self.assertEqual((index, key), (1, "glossy_direct"))
        np.testing.assert_allclose(gain, (2., .42808228, 0.))
        self.ui.press = None
        self.assertIsNone(held(None, self.session))
        self.assertEqual(vars(self.item), before)
        self.ui.press = ("light_solo", *self.ui.advanced, key)
        self.item.light_enabled = False
        self.assertEqual(held(None, self.session)[2], (1.,)*3)
        self.assertFalse(self.item.light_enabled)

    def test_stale_press_and_absent_contribution(self):
        held = self.panel["_solo_pass"]
        self.assertIsNone(held(None, None))
        self.assertIsNone(held(None, SimpleNamespace(**vars(self.session))))
        self.ops.mask_map_version += 1
        self.assertIsNone(held(None, self.session))
        self.ops.mask_map_version -= 1
        self.ui.advanced = ("CryptoObject", "glass")
        self.assertIsNone(held(None, self.session))
        self.ui.advanced = self.ui.press[1:3]
        self.session.influence[1].clear()
        self.assertIsNone(held(None, self.session))

    def test_tip_names_real_pass_and_multiplier(self):
        tip = self.panel["_light_tip"]
        self.assertIn("Hold", tip(self.ui.press))
        for kind in ("slider", "slider_number"):
            help_text = tip((kind, "light", *self.ui.advanced, "light_glossy_direct"))
            self.assertIn("Glossy Direct × Glossy Color", help_text)
            self.assertIn("100% original", help_text)
        self.assertIsNone(tip(("slider", "picture", "contrast")))

    def test_preparing_status_tracks_pending_resident_planes(self):
        box = (0, 0, 2, 2)
        inputs = OrderedDict()
        cache = {}
        def warm(state, cache, session, index, key):
            inputs[index, box] = inputs[key, box] = True
        step = definitions("light_preview.py", {"warm_next"}, _INPUT_BYTES=144,
                           _resources=lambda *_: (dict(inputs=inputs), dict(targets=[True])),
                           _crop=lambda *_: box, warm=warm)["warm_next"]
        keys = ("glossy_direct", "emission", "diffuse_direct")
        self.assertTrue(step({}, cache, self.session, 1, keys))
        self.assertEqual(cache["light_warming"], (id(self.session), 1))
        self.assertTrue(step({}, cache, self.session, 1, keys))
        self.assertNotIn("light_warming", cache)
        self.assertFalse(step({}, cache, self.session, 1, keys))

    def test_shared_upload_matches_solo_reference_and_preserves_combined(self):
        mix = {}
        exec((ROOT / "light_mix.py").read_text(encoding="utf-8"), mix)
        plane = np.arange(20, dtype=np.float32).reshape(4, 5)
        snapshot = SimpleNamespace(combined=(plane, plane, plane, plane/20),
                                   passes=dict.fromkeys(mix["REQUIRED"], (plane, plane, plane)))
        mixer = mix["Mixer"](snapshot)
        before = mixer.base.tobytes()
        mask = np.array([[.5, 1.], [0., .25]], np.float32)
        self.session.mixer = mixer
        self.session.masks = [None, (mask, (slice(0, 2), slice(1, 3)))]
        shader, quad = Mock(), Mock()
        env = definitions("light_preview.py", {"_input_pool", "_inputs", "draw_solo"},
                          _INPUT_BYTES=80, SELECTION_PLANES=(), OrderedDict=OrderedDict,
                          weakref=weakref, _solo_program=lambda *_: (shader, quad, {}),
                          __package__="solo_fixture")
        upload = Mock(side_effect=lambda data, *args: data.copy())
        package = SimpleNamespace(drag_preview=SimpleNamespace(_texture=upload),
                                  raw_preview=SimpleNamespace(key=lambda _: "test"))
        scene = SimpleNamespace(crypto_color=SimpleNamespace(scene_exposure=0., scene_gamma=1.))
        cache = {}
        index, key, gain = self.panel["_solo_pass"](None, self.session)
        with patch.dict("sys.modules", solo_fixture=package, **{"solo_fixture.drag_preview": package.drag_preview}):
            for _ in range(2):
                env["draw_solo"](cache, self.session, 3, index, key, gain, scene, (0, 0, 5, 4), (5, 4))
        self.assertEqual(upload.call_count, 2)
        self.assertEqual(quad.draw.call_count, 2)
        shader.uniform_float.assert_any_call("mapping", (1.5, 2.5, 1., 1.))
        textures = dict(call.args for call in shader.uniform_sampler.call_args_list)
        rgba = textures["passMap"]
        expected = mixer.render_objects({index: {key: gain}}, self.session.masks, solo=(index, key))[2:, 1:3]
        np.testing.assert_array_equal(rgba[..., 3], expected[..., 3])
        np.testing.assert_allclose(rgba[..., :3]*gain*textures["coverageMap"][..., None], expected[..., :3])
        self.assertEqual(before, mixer.base.tobytes())
        old = cache["light_inputs"]
        self.assertIsNot(old, env["_input_pool"](cache, self.session, 4))
