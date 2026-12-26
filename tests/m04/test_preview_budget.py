"""Bounds for one shared stationary atlas and independently editable slots."""
import ast
import math
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


class PreviewBudget(unittest.TestCase):
    def setUp(self):
        tree = ast.parse((Path(__file__).resolve().parents[2] / "drag_preview.py").read_text(encoding="utf-8"))
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_fits_replay")
        self.env = dict(_ready={}, _refresh={}, _reuse=None, LIMIT=512 * 1024**2)
        exec(compile(ast.Module(body=[fn], type_ignores=[]), "<replay budget>", "exec"), self.env)
        self.fits = self.env["_fits_replay"]

    def test_light_button_reuses_only_previous_clean_global(self):
        tree = ast.parse((Path(__file__).resolve().parents[2] / "drag_preview.py").read_text(encoding="utf-8"))
        functions = [n for n in tree.body if isinstance(n, ast.FunctionDef)
                     and n.name in {"_retain_siblings", "is_global_adjustment"}]
        scene = SimpleNamespace(session_uid=5, crypto_color=object())
        self.env.update(ops=SimpleNamespace(mask_map_version=7),
                        grade=SimpleNamespace(_compositing=dict(started=9, finished=9), light_edits=lambda _: ()))
        exec(compile(ast.Module(body=functions, type_ignores=[]), "<light reset>", "exec"), self.env)
        edit = (5, 7, ("picture",), "adjustment", False, ())
        for index, (version, opts) in enumerate(((8, {}), (7, {}), (8, dict(released=8)),
                (8, dict(light_edits=())), (8, dict(feather_tiles={1: True})),
                (8, dict(raw_input=False)), (8, dict(fixed=None)))):
            state = dict(edit_key=edit, raw_input=True, fixed=("same",), light_edits=((0, "emission", (1.,)*3),))
            state.update(opts)
            self.env["_ready"]["global"] = ((edit,version,version),state)
            self.env["_refresh"].clear()
            self.env["_retain_siblings"](scene, "test")
            if index:
                self.assertFalse(self.env["_refresh"], (version, opts))
            else:
                self.assertNotIn("global", self.env["_ready"])
                self.assertEqual(self.env["_refresh"]["global"], ((edit,9,9),state))

    def test_gradient_patch_keeps_only_the_matching_local_crop(self):
        import numpy as np
        tree = ast.parse((Path(__file__).resolve().parents[2] / "drag_preview.py").read_text(encoding="utf-8"))
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_refresh_global_gradient")
        layer = SimpleNamespace(enabled=True, opacity=73, paint="GRADIENT", as_pointer=lambda: 11)
        scene = SimpleNamespace(crypto_color=SimpleNamespace(layers=[layer]))
        global_edit = (5, 7, ("picture",), "adjustment", False, ())
        local_edit = (5, 7, ("mask", 2), "adjustment", False, ())
        atlas = object()
        edited = dict(edit_key=(5, 7, ("picture", "layer:0"), "fill"), revision=8,
                      stationary_tex=atlas, gradient_static=(11, "static"))
        old, new = ("source", "before", "images"), ("source", "after", "images")
        self.env.update(_ready_key=lambda *_: (global_edit, 9, 9), _reuse=("after", edited),
                        _signature=lambda scene, *args: "static" if args else "after",
                        _static_inputs=lambda *_: new, _stationary_ramp=Mock(), _update_stationary_ramp=Mock(return_value=True))
        exec(compile(ast.Module(body=[fn], type_ignores=[]), "<gradient crop>", "exec"), self.env)
        meta = np.zeros((6, 2, 4))
        meta[5, 1, :2] = (32, 24)
        for revision, opts in ((8, {}), (7, {}), (8, dict(released=8)), (8, dict(fixed=None)),
                               (8, dict(stationary_tex=object())), (8, dict(feather_tiles={1: True})),
                               (8, dict(raw_input=False)), (8, dict(mode_slots={}))):
            parent = dict(stationary_tex=atlas, fixed=old, metadata=meta, size=(32, 24),
                          mode_slots={11: 1}, half_coords=False, raw_input=True)
            crop = dict(parent, **opts)
            self.env["_ready"] = {"global": ((global_edit, 8, 8), parent),
                                  "local": ((local_edit, revision, revision), crop)}
            self.env["_refresh"].clear()
            self.env["_refresh_global_gradient"](scene, "space", {})
            self.assertEqual(self.env["_refresh"]["global"][0], (global_edit, 9, 9))
            if revision == 8 and not opts:
                self.assertNotIn("local", self.env["_ready"])
                self.assertEqual(self.env["_refresh"]["local"][0], (local_edit, 9, 9))
                self.assertIs(self.env["_refresh"]["local"][1], crop)
                self.assertEqual(crop["fixed"], new)
            else:
                self.assertNotIn("local", self.env["_refresh"])

    def test_ten_full_resolution_layers_fit_once(self):
        atlas = SimpleNamespace(width=6497, height=8149)
        pixels = atlas.width * atlas.height * 16
        work = 2000 * 2000 * 84
        self.assertTrue(self.fits(work, pixels))
        state = dict(workspace_bytes=work, stationary_tex=atlas)
        self.env["_ready"]["global"] = (None, state)
        self.assertFalse(self.fits(work, pixels))
        self.assertTrue(self.fits(work, 0, atlas))
        self.env["_refresh"]["local"] = (None, state.copy())
        self.env["_reuse"] = (None, state)
        self.assertTrue(self.fits(work, 0, atlas))
        self.assertFalse(self.fits(work, work))

    def test_bounds(self):
        cap = self.env["LIMIT"]
        self.assertFalse(self.fits(cap + 1, 0))
        self.assertFalse(self.fits(cap, 3 * cap + 1))
        self.assertTrue(self.fits(cap, 3 * cap))

    def test_proxy_follows_projected_bounds_and_placement(self):
        tree = ast.parse((Path(__file__).resolve().parents[2] / "uv_preview.py").read_text(encoding="utf-8"))
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_preview_size")
        env = dict(math=math)
        exec(compile(ast.Module(body=[fn], type_ignores=[]), "<proxy size>", "exec"), env)
        size = env["_preview_size"]
        frame = (2000,2000)
        box = (.151,.2545,.3535,.409)
        source = (6622,3157)
        self.assertEqual(size(source,frame,box,100), (768,366))
        self.assertEqual(size(source,frame,box,200), (1408,671))
        self.assertEqual(size(source,frame,(0,0,1,1),100), (2048,976))
        self.assertEqual(size(source[::-1],frame,(0,0,1,1),100), (976,2048))
        self.assertEqual(size((64,32),frame,box,100), (64,32))
        self.assertEqual(size((2048,1),frame,(0,0,0,0),100), (256,1))


class ViewerReuse(unittest.TestCase):
    def setUp(self):
        import numpy as np
        tree = ast.parse((Path(__file__).resolve().parents[2] / "drag_preview.py").read_text(encoding="utf-8"))
        names = {"_viewer_key", "_check_viewer", "_viewer_pixels", "_viewer_region", "clear_cache"}
        functions = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
        self.scene = SimpleNamespace(session_uid=1, crypto_color=SimpleNamespace(light_pass=True))
        self.viewer = SimpleNamespace(session_uid=2, size=(8, 6), pixels=Mock())
        self.viewer.pixels.foreach_get.side_effect = lambda data: data.fill(1.00001)
        self.env = dict(np=np, _ready={}, _refresh={}, _warm_attempt={}, _viewer_cache=None,
                        grade=SimpleNamespace(_compositing=dict(started=3, finished=3)),
                        ops=SimpleNamespace(mask_map_version=4), uv_preview=Mock(),
                        _viewer_texture=Mock(), _texture=Mock())
        exec(compile(ast.Module(body=functions, type_ignores=[]), "<viewer reuse>", "exec"), self.env)
        self.region = self.env["_viewer_region"]

    def test_only_same_generation_and_exact_crop_share(self):
        texture = SimpleNamespace(width=4, height=3)
        key = self.env["_viewer_key"](self.scene, self.viewer)
        self.env["_ready"]["local"] = None, dict(viewer_key=key, offset=(1, 2), base_tex=texture)
        args = self.scene, self.viewer, 1, 2, 4, 3
        self.assertIs(self.region(*args), texture)
        self.viewer.pixels.foreach_get.assert_not_called()
        for roi in ((0, 2, 4, 3), (1, 2, 3, 3), (1, 2, 4, 2)):
            self.assertIsNot(self.region(self.scene, self.viewer, *roi), texture)
            self.assertEqual(self.env["_viewer_texture"].call_args.args[0].shape, (roi[3], roi[2], 4))
        self.viewer.pixels.foreach_get.assert_called_once()
        for roi in ((-1, 0, 1, 1), (0, 0, 0, 4), (7, 0, 2, 2), (0, 4, 1, 3)):
            with self.assertRaises(ValueError):
                self.region(self.scene, self.viewer, *roi)
        for i in range(len(key)):
            stale = list(key)
            stale[i] = None
            self.env["_ready"]["local"][1]["viewer_key"] = tuple(stale)
            self.assertIsNot(self.region(*args), texture)

    def test_viewer_replacement_and_resize_retire_prepared_slots(self):
        read = self.env["_viewer_pixels"]
        read(self.scene, self.viewer)
        for field, value in (("session_uid", 9), ("size", (4, 6))):
            self.env["_ready"]["global"] = object()
            setattr(self.viewer, field, value)
            pixels = read(self.scene, self.viewer)
            self.assertFalse(self.env["_ready"])
            self.assertEqual(pixels.shape, (*self.viewer.size[::-1], 4))
        self.assertEqual(self.viewer.pixels.foreach_get.call_count, 3)

    def test_large_light_viewer_upload_preserves_float32(self):
        self.viewer.size = (1024, 1024)
        self.region(self.scene, self.viewer, 0, 0, 1024, 1024)
        self.env["_viewer_texture"].assert_not_called()
        pixels = self.env["_texture"].call_args.args[0]
        self.assertEqual(pixels.dtype, self.env["np"].float32)
        self.assertGreater(float(pixels[-1, -1, 3]), 1.)


class ObjectCurveReplay(unittest.TestCase):
    def setUp(self):
        import numpy as np
        root = Path(__file__).resolve().parents[2]
        functions = []
        for filename in ("raw_preview.py", "drag_preview.py"):
            tree = ast.parse((root / filename).read_text(encoding="utf-8"))
            functions.extend(n for n in tree.body if isinstance(n, ast.FunctionDef)
                             and n.name in {"_curve_target", "curve_table", "parameters"})
        self.grade = Mock(LIFT=.1)
        self.grade._log_space.return_value = ("test", 1., 0.)
        self.grade._tones_in_use.return_value = True
        self.grade.curve_is_flat.side_effect = lambda node: node.flat
        self.env = dict(np=np, bpy=Mock(), grade=self.grade, _IDENTITY_CURVE=np.ones((8, 4), np.float32),
                        _curve_row=lambda node, **kw: np.full((8, 4), node.value, np.float32),
                        _white_balance=lambda *args: np.eye(3), _raw_gain=lambda *args: (1.,)*3,
                        bloom_values=lambda _: None)
        exec(compile(ast.Module(body=functions, type_ignores=[]), "<object curves>", "exec"), self.env)
        items = [SimpleNamespace(name=name, enabled=True, curves="", exposure=0, contrast=0,
                                 highlights=0, shadows=0, temperature=0, tint=0,
                                 level_black=0., level_white=100., level_middle=1.) for name in "ABCD"]
        settings = SimpleNamespace(items=items, scene_exposure=0, g_exposure=0, g_hue=0, g_saturation=1,
                                   g_highlights=0, g_shadows=0, g_whites=0, g_blacks=0, g_temperature=0,
                                   g_tint=0, g_brightness=0, g_contrast=0, g_gamma=1, g_offset=0, grain=0,
                                   level_black=0, level_white=100, level_middle=1, vignette=0,
                                   vignette_enabled=False, vignette_size=0, vignette_soft=1)
        self.scene = SimpleNamespace(crypto_color=settings)
        self.state = dict(colorspace=(), raw_masks=[(it.name, (2, 1, 0, 0), (3, 4)) for it in items])

    def test_vignette_switch_preserves_raw_parameters(self):
        s = self.scene.crypto_color
        s.vignette, s.vignette_size, s.vignette_soft = -50., 75., 25.
        self.state.update(curve_rows={})
        def vignette():
            return tuple(self.env["parameters"](self.scene, self.state)[7, 0, :3])
        self.assertEqual(vignette()[0], 0.)
        s.vignette_enabled = True
        self.assertEqual(vignette(), (-.5, .75, 4.))
        s.vignette_enabled = False
        self.assertEqual(vignette()[0], 0.)
        self.assertEqual((s.vignette, s.vignette_size, s.vignette_soft), (-50., 75., 25.))

    def test_ordered_levels_skip_neutral_and_disabled_masks(self):
        a, b, c, d = self.scene.crypto_color.items
        a.level_black, a.level_white, a.level_middle = 25., 75., 2.
        c.enabled = False
        self.state.update(curve_rows={"C": 1, "D": 2})
        p = self.env["parameters"](self.scene, self.state)
        self.assertEqual(tuple(p[8, 0]), (1., 0., 2., 0.))
        self.assertEqual(tuple(p[6, 1:, 0]), (1, 4, 0, 0))
        self.assertEqual(tuple(p[5, 1]), (2., -.5, .5, 0.))
        self.assertEqual(tuple(p[5, 4]), (1., 0., 1., 2.))
        self.assertFalse(p[5, 2:4].any())

    def test_local_override_on_carried_global_preserves_other_rows(self):
        np = self.env["np"]
        settings = self.scene.crypto_color
        settings.items[1].curves = settings.items[3].curves = "active"
        self.grade.curve_node.side_effect = lambda _, i=None: SimpleNamespace(flat=False, value=9 if i is None else i)
        state = self.state
        state.update(path=("picture",), adjustment="curves")
        original = state["curve_values"] = self.env["curve_table"](self.scene, state)
        rows = state["curve_rows"]
        self.env["_curve_target"](state, settings, ("mask", 1))
        self.assertEqual((state["curve_target"], state["curve_index"]), ("B", 1))
        groups = self.env["bpy"].data.node_groups
        groups.new.return_value.users = 0
        node = groups.new.return_value.nodes.new.return_value
        node.mapping.curves = range(4)
        node.mapping.evaluate.side_effect = lambda _, x: x
        node.flat, node.value = False, 7
        state["curve_override"] = "move"
        state["curve_values"] = self.env["curve_table"](self.scene, state)
        np.testing.assert_array_equal(state["curve_values"][:, 0, 0], [9, 7, 3])
        self.assertEqual(len(state["curve_draw"][0]), 65)
        node.flat, state["curve_override"] = True, ""
        reset = self.env["curve_table"](self.scene, state)
        np.testing.assert_array_equal(reset[:, 0, 0], [9, 3])
        self.assertEqual(state["curve_rows"], {None: 0, "D": 1})
        self.assertEqual(rows, {None: 0, "B": 1, "D": 2})
        np.testing.assert_array_equal(original[:, 0, 0], [9, 1, 3])
        self.assertEqual(groups.remove.call_count, 2)
        groups.remove.assert_called_with(groups.new.return_value, do_unlink=False)
        self.env["_curve_target"](state, settings, ("picture",))
        self.assertIsNone(state["curve_target"])
        self.assertNotIn("curve_override", state)
        self.assertNotIn("curve_draw", state)


class RawMaskTiles(unittest.TestCase):
    def test_one_exact_tile_per_object_for_display_and_raw(self):
        import numpy as np
        tree = ast.parse((Path(__file__).resolve().parents[2] / "drag_preview.py").read_text(encoding="utf-8"))
        names = {"_intersection", "_raw_tile", "_tile_window", "_operations", "_tile_pixels"}
        functions = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
        source = np.zeros((8, 10), np.float32)
        source[1:5, 2:8] = .25
        source[6, 9] = np.finfo(np.float32).tiny
        source.flags.writeable = False
        area = slice(5, 13), slice(1, 11)
        screen = (slice(3, 25), slice(0, 27))
        active = np.ones((22, 27), np.float32)
        coverage = Mock(return_value=(source, area))
        env = dict(np=np, _coverage=coverage)
        exec(compile(ast.Module(body=functions, type_ignores=[]), "<display tiles>", "exec"), env)
        off = SimpleNamespace(opacity=0)
        layer = SimpleNamespace(enabled=True, paint="SOLID", opacity=80)
        owner = SimpleNamespace(name="A", enabled=True, mix_mode="RAW", bbox=(0,0,1,1),
                                fill_type="SOLID", grad1=off, grad2=off, stack_mode="PASS",
                                stack_opacity=100, layers=[layer, layer])
        settings = SimpleNamespace(grad1=off, grad2=off, items=[owner], layers=[])
        tiles = {}
        ops = env["_operations"](settings, None, active, {}, screen, active, tiles)
        coverage.assert_called_once()
        compact, bounds = tiles["A"]
        self.assertEqual(bounds, (slice(3,9),slice(3,11)))
        self.assertTrue(np.shares_memory(compact, source))
        for op in ops[1:3]:
            self.assertIs(op["mask"], compact)
            self.assertEqual(op["domain"], bounds)
        full = np.zeros_like(active)
        full[2:10,1:11] = source
        for dest in ((slice(0,22),slice(0,27)), (slice(2,7),slice(5,15)),
                     (slice(10,12),slice(0,4)), bounds):
            image = env["_tile_pixels"](tiles["A"], dest)
            np.testing.assert_array_equal(image.view(np.uint32), full[dest].view(np.uint32))
        self.assertIs(env["_tile_pixels"](tiles["A"], bounds), compact)
        self.assertIs(env["_tile_pixels"](False, bounds), False)
        self.assertIsNone(env["_tile_pixels"](None, bounds))

    def test_compact_tiles_match_full_masks_for_offset_windows(self):
        import numpy as np
        tree = ast.parse((Path(__file__).resolve().parents[2] / "drag_preview.py").read_text(encoding="utf-8"))
        names = {"_intersection", "_raw_tile", "_tile_window"}
        functions = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
        env = dict(np=np)
        exec(compile(ast.Module(body=functions, type_ignores=[]), "<compact tiles>", "exec"), env)
        pack = env["_raw_tile"]
        rng = np.random.default_rng(815)
        for i in range(120):
            def window():
                y, x = rng.integers(0, 20, 2)
                h, w = rng.integers(1, 25, 2)
                return slice(y, y+h), slice(x, x+w)

            roi, source = window(), window()
            full = np.zeros((44, 44), np.float32)
            values = rng.random(full[source].shape, dtype=np.float32)
            values[values < .6] = 0
            full[source] = values
            active = (rng.random(full[roi].shape) > .5).astype(np.float32)
            expected = full[roi]
            result = pack((values,source),roi,active)
            if not np.any(expected * active):
                self.assertIs(result, False)
                continue
            tile, bounds = result
            self.assertTrue(np.shares_memory(tile, values))
            ys, xs = np.nonzero(expected)
            self.assertEqual(bounds,(slice(ys.min(),ys.max()+1),slice(xs.min(),xs.max()+1)))
            actual = np.zeros_like(expected)
            actual[bounds] = tile
            np.testing.assert_array_equal(actual.view(np.uint32),expected.view(np.uint32))
        self.assertIsNone(pack(None, roi, active))
