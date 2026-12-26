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
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in names]
    exec(compile(ast.Module(body=body, type_ignores=[]), str(source), "exec"), env)
    return env


class PassGesture(unittest.TestCase):
    def setUp(self):
        self.item = SimpleNamespace(light_muted_emission=False, as_pointer=lambda: 17)
        self.scene = SimpleNamespace(crypto_color=object(), session_uid=88, is_editable=True)
        self.context = SimpleNamespace(scene=self.scene)
        self.key = ("light_solo", "CryptoObject", "card", "emission")
        self.other = (*self.key[:-1], "diffuse_indirect")
        self.session = object()
        data = (3, id(self.session))
        self.view = SimpleNamespace(advanced=self.key[1:3], press=self.key, press_data=data,
                                    press_version=3, size_hidden=False, mouse=(15,20),
                                    hits=[(self.key, 5,10,20,20,data), (self.other, 5,70,20,20,data),
                                          (("light_color", *self.key[1:]), 5,40,20,20,data)])
        self.clock = Mock(return_value=10.)
        self.ops = SimpleNamespace(rendering=lambda:False, reading="", mask_map_version=3,
                                   lighting_for=lambda _:self.session)
        self.env = definitions("panel.py", {"_PassGesture", "_pass_hold_tick"}, ui=self.view,
                               _views={1:self.view}, ops=self.ops, _owner=lambda *_:self.item,
                               time=SimpleNamespace(perf_counter=self.clock), motion=SimpleNamespace(HOLD_DELAY=.28),
                               _kick_bubble=Mock(), _undo_step=Mock(), _redraw=Mock(),
                               _find=Mock(return_value=(self.key,data)))
        self.gesture = self.view.pass_gesture = self.env["_PassGesture"](self.view,self.scene,self.key)

    def test_short_click_is_one_undoable_change(self):
        self.gesture.release(self.context,self.key,False)
        self.assertTrue(self.item.light_muted_emission)
        self.env["_undo_step"].assert_called_once_with()
        self.env["_kick_bubble"].assert_called_once_with(self.key)

    def test_stationary_hold_and_delayed_timer_never_mute(self):
        tick = self.env["_pass_hold_tick"]
        self.assertAlmostEqual(tick(),.28)
        self.assertFalse(self.gesture.solo)
        self.clock.return_value = 10.29
        self.gesture.release(self.context,self.key,False)
        self.assertIsNone(tick())
        self.assertTrue(self.gesture.solo)
        self.assertIsNone(tick())
        self.env["_redraw"].assert_called_once_with()
        self.env["_undo_step"].assert_not_called()
        self.assertFalse(self.item.light_muted_emission)

    def test_scrub_latches_on_crossing_and_skips_unrelated_controls(self):
        for y,key in ((25,self.key),(52,self.other),(300,self.other),(-50,self.key)):
            self.gesture.move(self.view,y)
            self.assertEqual(self.view.press,key)
        self.assertTrue(self.gesture.solo)
        self.gesture.release(self.context,self.key,False)
        self.env["_undo_step"].assert_not_called()

    def test_cancel_stale_or_outside_release_cannot_edit(self):
        self.gesture.release(self.context,self.key,True)
        with patch.object(self.env["_find"],"return_value",(None,None)):
            self.gesture.release(self.context,self.key,False)
        for owner,field,value in ((self.view,"advanced",("CryptoObject","glass")),
                                  (self.scene,"session_uid",89), (self.scene,"is_editable",False),
                                  (self.ops,"reading","updating"), (self.ops,"mask_map_version",4),
                                  (self.ops,"rendering",lambda:True), (self.item,"as_pointer",lambda:18),
                                  (self,"session",object())):
            with self.subTest(field=field), patch.object(owner,field,value):
                self.gesture.release(self.context,self.key,False)
                self.assertFalse(self.item.light_muted_emission)
        self.env["_undo_step"].assert_not_called()


class LightSolo(unittest.TestCase):
    def setUp(self):
        self.item = SimpleNamespace(enabled=True, light_enabled=True, light_glossy_direct=200.,
                                    light_color_glossy_direct=(1., .5, 0.))
        target = ("CryptoObject", "card")
        self.session = SimpleNamespace(names=("glass", "card"), layer=target[0],
                                       profiles=[None, SimpleNamespace(available={"glossy_direct"})])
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
        self.session.profiles[1].available.clear()
        self.assertIsNone(held(None, self.session))

    def test_tip_names_real_pass_and_multiplier(self):
        tip = self.panel["_light_tip"]
        self.assertIn("Hold", tip(self.ui.press))
        for kind in ("slider", "slider_number"):
            help_text = tip((kind, "light", *self.ui.advanced, "light_glossy_direct"))
            self.assertIn("Glossy Direct × Glossy Color", help_text)
            self.assertIn("100% original", help_text)
        self.assertIsNone(tip(("slider", "picture", "contrast")))

    def test_warm_next_primes_one_resident_plane_per_step(self):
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
        self.assertIn((keys[0], box), inputs)
        self.assertNotIn((keys[1], box), inputs)
        self.assertTrue(step({}, cache, self.session, 1, keys))
        self.assertIn((keys[1], box), inputs)
        self.assertNotIn((keys[2], box), inputs)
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
