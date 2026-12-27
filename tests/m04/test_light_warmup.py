"""Exercise idle cache decisions without a GPU or a live Blender graph."""
import ast
from collections import OrderedDict
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


def functions(filename, names, **env):
    source = Path(__file__).resolve().parents[2] / filename
    body = [node for node in ast.parse(source.read_text(encoding="utf-8")).body
            if isinstance(node, ast.FunctionDef) and node.name in names]
    exec(compile(ast.Module(body=body, type_ignores=[]), str(source), "exec"), env)
    return env


class LightWarmup(unittest.TestCase):
    def test_split_warm_uploads_the_mask_once_and_preserves_every_channel(self):
        import numpy as np
        box = (0, 0, 3, 2)
        mask = np.arange(6, dtype=np.float32).reshape(2, 3)/7.
        pixels = np.arange(24, dtype=np.float32).reshape(2, 3, 4)/9.
        mixer = SimpleNamespace(base=pixels, contribution=Mock(return_value=pixels.copy()))
        session = SimpleNamespace(mixer=mixer, masks=[(mask, (slice(0, 2), slice(0, 3)))])
        pool = dict(inputs=OrderedDict(), used=0)
        upload = Mock(side_effect=lambda data, *args: data.copy())
        warm = functions("light_preview.py", {"warm", "_inputs"}, _INPUT_BYTES=120,
                         _resources=lambda *_: (pool, {}), _crop=lambda *_: box, SELECTION_PLANES=(),
                         _program=Mock(), _targets=Mock(), __package__="warm_fixture")["warm"]
        with patch.dict("sys.modules", {"warm_fixture.drag_preview": SimpleNamespace(_texture=upload)}):
            self.assertTrue(warm({}, {}, session, 0, "transmission_indirect", split=True))
            self.assertEqual(pool["used"], mask.nbytes)
            mixer.contribution.assert_not_called()
            np.testing.assert_array_equal(pool["inputs"][0, box][1], mask[::-1])
            for _ in range(2):
                self.assertFalse(warm({}, {}, session, 0, "transmission_indirect", split=True))
        self.assertEqual(upload.call_count, 2)
        self.assertEqual(pool["used"], pixels.nbytes+mask.nbytes)
        np.testing.assert_array_equal(pool["inputs"]["transmission_indirect", box][1], pixels)

    def test_waiting_curve_primes_one_changed_contribution_without_applying_it(self):
        scene = SimpleNamespace(session_uid=12, crypto_color=object())
        session = object()
        ops = SimpleNamespace(mask_map_version=4, lighting_for=lambda _: session)
        old = (1, "glossy_direct", (.5,)*3)
        new = (1, "transmission_indirect", (1.5,)*3)
        grade = SimpleNamespace(light_edits=lambda _: (old, new, (2, "emission", (.25,)*3)))
        key = ((12, 4, ("mask", 1), "adjustment", False, ()), 8, 8)
        state = dict(fixed="atlas", raw_input=True, light_edits=(old,), under_tex=object())
        warm = Mock()
        prime = functions("drag_preview.py", {"prime_curve_light"}, ops=ops, grade=grade,
                          _ready={"local": (key, state)}, __package__="warm_fixture")["prime_curve_light"]
        package = SimpleNamespace(light_preview=SimpleNamespace(warm=warm))
        with patch.dict("sys.modules", warm_fixture=package):
            prime(scene, 2, {})
            ops.mask_map_version = 5
            prime(scene, 1, {})
            warm.assert_not_called()
            ops.mask_map_version = 4
            prime(scene, 1, {})
        warm.assert_called_once_with(state, {}, session, 1, "transmission_indirect", split=True)
        self.assertEqual(state["light_edits"], (old,))
        self.assertIs(state["light_base_tex"], state["under_tex"])

    def test_curve_reuses_only_an_unchanged_light_commit_at_full_precision(self):
        import numpy as np
        scene = SimpleNamespace(crypto_color=object())
        viewer = SimpleNamespace(has_data=True, session_uid=7, size=(4, 3))
        edit = (12, 4, ("mask", 2), "adjustment", False, ())
        key = (edit, 9, 9)
        prior = (edit, 8, 8)
        old = dict(raw_input=True, fixed="atlas", edit_key=edit, grade_prefix=("grade",),
                   viewer_key=(12, 4, 8, 8, 7, (4, 3)), offset=(1, 1), grain=0.,
                   output=SimpleNamespace(width=2, height=2), light_edits=("old",),
                   raw_previous_tex=object(), shown=1)
        ops = SimpleNamespace(raw_preview_source=True, lighting_for=Mock(return_value=object()))
        rgba = np.arange(48, dtype=np.float32).reshape(3, 4, 4) / 7
        read = Mock(return_value=rgba)
        ready = {}
        env = functions("drag_preview.py", {"_curve_after_light", "_ready_slot", "is_global_adjustment"},
                        _signature=lambda _: (("grade", ("new",)), 0.), _static_inputs=lambda *_: "atlas",
                        _ready=ready, _viewer_pixels=read, _viewer_key=lambda *_: key,
                        ops=ops, __package__="warm_fixture")
        resume = env["_curve_after_light"]
        package = SimpleNamespace(raw_preview=SimpleNamespace(key=lambda _: "test"))
        with patch.dict("sys.modules", warm_fixture=package):
            for change in (dict(fixed=None), dict(fixed="different"), dict(grade_prefix=("other",)),
                           dict(feather_tiles={"a": 1}), dict(viewer_key=(12, 4, 8, 8, 5, (4, 3))),
                           dict(light_edits=("new",)), dict(grain=.1), dict(released=8)):
                ready["local"] = (prior, dict(old, **change))
                self.assertIsNone(resume(scene, viewer, key), change)
            ready["local"] = (prior, old)
            for invalid in ((edit, 11, 11), (edit, 10, 9), ((12, 5, *edit[2:]), 9, 9),
                            ((12, 4, ("mask", 1), *edit[3:]), 9, 9)):
                self.assertIsNone(resume(scene, viewer, invalid))
            read.assert_not_called()
            # A second compositor settle callback must reuse the same inputs.
            ready["local"] = (prior, old.copy())
            self.assertIsNotNone(resume(scene, viewer, (edit, 10, 10)))
            ready["local"] = (prior, old)
            state = resume(scene, viewer, key)
        self.assertIs(state, old)
        self.assertFalse(ready)
        self.assertNotIn("raw_previous_tex", state)
        self.assertNotIn("shown", state)
        self.assertEqual(state["light_start"], ("new",))
        self.assertEqual(state["light_edits"], state["light_start"])
        self.assertEqual(state["revision"], 9)
        np.testing.assert_array_equal(state["base"], rgba[1:, 1:3])

    def test_idle_priority_fits_budget_and_retries_missing_inputs(self):
        inputs = OrderedDict()
        box = (0, 0, 1, 1)
        work = dict(targets=[object()])
        def upload(state, cache, session, index, key):
            for tag in ((index, box), (key, box)):
                inputs[tag] = True
                inputs.move_to_end(tag)
            while len(inputs) > 3:
                inputs.popitem(last=False)

        warm = Mock(side_effect=upload)
        prime = functions("light_preview.py", {"warm_next"}, _INPUT_BYTES=36,
                          _crop=lambda *_: box, warm=warm,
                          _resources=lambda *_: (dict(inputs=inputs), work))["warm_next"]
        def step(keys="abc"):
            return prime({}, {}, None, 1, keys)
        self.assertTrue(step())
        self.assertTrue(step())
        self.assertFalse(step())
        self.assertTrue(step("cab"))
        self.assertFalse(step("cab"))
        self.assertEqual(set(inputs), {(1, box), ("c", box), ("a", box)})
        del inputs[1, box]
        warm.side_effect = MemoryError
        with self.assertRaises(MemoryError):
            step("cab")
        warm.side_effect = upload
        self.assertTrue(step("cab"))
        self.assertFalse(step("cab"))
        inputs.clear()
        self.assertTrue(step())
        self.assertEqual(warm.call_count, 6)

    def test_rebase_and_refresh_prime_viewer_before_consuming_slots(self):
        viewer = SimpleNamespace(has_data=True, size=(1024, 1024))
        scene = SimpleNamespace(crypto_color=SimpleNamespace(light_pass=True, glare=False))
        context = SimpleNamespace(scene=scene, space_data=SimpleNamespace(image=viewer))
        source = SimpleNamespace(nbytes=16 << 20, shape=(1024, 1024, 4))
        read = Mock()
        ops = SimpleNamespace(raw_preview_source=source, rendering=lambda: False, viewer_image=lambda: viewer)
        env = functions("drag_preview.py", {"_prime_viewer", "warmup"}, _viewer_pixels=read,
                        _viewer_key=lambda *_: 9, ops=ops, grade=SimpleNamespace(busy=lambda: False),
                        _check_viewer=Mock(), _picked_fill=None, _deleted_fill=None,
                        _retain_siblings=Mock(), _refresh_global_gradient=Mock(), _prune_ready=Mock(),
                        _ready={}, _ready_key=Mock(return_value=9), _ready_slot=Mock(return_value="global"),
                        _needs_warm=Mock(return_value=True), _warm_attempt={}, __package__="warm_fixture")
        package = SimpleNamespace(raw_preview=SimpleNamespace(key=lambda _: "test"))
        with patch.dict("sys.modules", warm_fixture=package):
            for reuse, refresh in ((None, {}), ((None, {}), {}), (None, {"global": object()})):
                env.update(_reuse=reuse, _refresh=refresh, _viewer_cache=(8, None))
                self.assertTrue(env["warmup"](context, SimpleNamespace(press=None),
                                             {("drag_raw", False, "test"): True}, global_only=True))
                self.assertFalse(env["_warm_attempt"])
                self.assertIs(env["_reuse"], reuse)
                self.assertIs(env["_refresh"], refresh)
                env["_viewer_cache"] = (9, None)
                self.assertFalse(env["_prime_viewer"](scene, viewer))
        self.assertEqual(read.call_count, 3)

    def test_light_socket_uses_exact_single_precision(self):
        import numpy as np
        write = functions("grade.py", {"_set_light_weight"}, _writes=0)["_set_light_weight"]
        weight = SimpleNamespace(default_value=tuple(map(float, np.float32((.1, .2, .3)))))
        initial = weight.default_value
        write(weight, (.1, .2, .3))
        self.assertIs(weight.default_value, initial)
        next_value = float(np.nextafter(np.float32(.1), np.float32(1)))
        write(weight, (next_value, .2, .3))
        self.assertEqual(weight.default_value[0], next_value)

    def test_background_editor_does_not_upload_competing_light_planes(self):
        viewer = object()
        settings = SimpleNamespace(glare=False)
        ctx = SimpleNamespace(scene=SimpleNamespace(crypto_color=settings),
                              space_data=SimpleNamespace(image=viewer))
        ui = SimpleNamespace(press=None, tab="mask", advanced=("CryptoObject", "card"))
        warm = Mock(return_value=True)
        key = object()
        env = functions("drag_preview.py", {"warmup"}, __package__="warm_fixture",
                        grade=SimpleNamespace(busy=lambda: False),
                        ops=SimpleNamespace(raw_preview_source=True, rendering=lambda: False,
                                            viewer_image=lambda: viewer),
                        _check_viewer=Mock(), _reuse=None, _picked_fill=None, _deleted_fill=None,
                        _retain_siblings=Mock(), _refresh_global_gradient=Mock(), _prune_ready=Mock(),
                        _ready={"global": (key, {})}, _ready_key=Mock(return_value=key),
                        _ready_slot=Mock(return_value="global"), _needs_warm=Mock(return_value=False),
                        _warm_target=Mock(return_value=None), _object_warm_target=Mock(),
                        _layer_warm_target=Mock(), _global_layer_warm_target=Mock(), _warm_lighting=warm)
        package = SimpleNamespace(raw_preview=SimpleNamespace(key=lambda _: "test"))
        cache = {("drag_raw", False, "test"): True}
        with patch.dict("sys.modules", warm_fixture=package):
            env["warmup"](ctx, ui, cache, global_only=True)
            env["warmup"](ctx, ui, cache, blend_path=("picture",))
            warm.assert_not_called()
            self.assertTrue(env["warmup"](ctx, ui, cache))
            warm.assert_called_once()

    def test_focus_returns_when_previous_viewer_closes(self):
        viewer = object()
        view = SimpleNamespace(region=42, anim=SimpleNamespace(settled=lambda: True))
        region = SimpleNamespace(type="WINDOW", as_pointer=lambda: 42)
        area = SimpleNamespace(type="IMAGE_EDITOR", regions=[region],
                               spaces=SimpleNamespace(active=SimpleNamespace(image=viewer)))
        window = SimpleNamespace(screen=SimpleNamespace(areas=[area]))
        ctx = SimpleNamespace(space_data=area.spaces.active,
                              window_manager=SimpleNamespace(windows=[window]))
        env = functions("panel.py", {"_preview_can_warm"}, ops=SimpleNamespace(viewer_image=lambda: viewer),
                        _views={}, _active_regions=set(), _preview_focus_region=99,
                        _tab_motion_active=lambda _: False)
        self.assertTrue(env["_preview_can_warm"](ctx, view))
        self.assertEqual(env["_preview_focus_region"], 42)
