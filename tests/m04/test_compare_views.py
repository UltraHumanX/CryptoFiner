"""Compare diagnostics use immutable settled Viewer frames and retain the Wipe position."""
import ast
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock

import numpy as np


ROOT = Path(__file__).resolve().parents[2]


def load(env, filename, names):
    source = ROOT / filename
    body = [node for node in ast.parse(source.read_text(encoding="utf-8")).body
            if isinstance(node, ast.FunctionDef) and node.name in names]
    exec(compile(ast.Module(body=body, type_ignores=[]), str(source), "exec"), env)


class CompareViews(unittest.TestCase):
    def setUp(self):
        source = (1, "CYCLES", 3, 5, 0)
        self.ui = NS(wipe=.36, compare_view=0, region=4, wipe_version=7, wipe_read=8,
                     wipe_pixels=np.ones((3, 4, 4), np.float32), wipe_source=source,
                     press=None, wipe_zone=(0, 0, 10, 10), anim=Mock(),
                     feedback=(("", "", False, None, "A01"), ("", "", False, None, "keep")))
        self.viewer = NS(session_uid=2, size=(4, 3))
        self.scene = NS(session_uid=1)
        theme = NS(transparent_checker_primary=(0.,)*3, transparent_checker_secondary=(1.,)*3)
        self.context = NS(scene=self.scene, space_data=NS(image=self.viewer),
                          preferences=NS(themes=[NS(user_interface=theme)]))
        self.ops = NS(reading="", rendering=Mock(return_value=False), mask_map_version=5,
                      read_count=8, _pass_source=Mock(return_value=source))
        self.grade = NS(busy=Mock(return_value=False), is_on=Mock(return_value=True),
                        _compositing=dict(started=1, finished=1))
        self.shader = Mock()
        self.cache = dict(wipe_quad=Mock())
        self.env = dict(ui=self.ui, ops=self.ops, grade=self.grade, _gpu=self.cache, gpu=Mock(),
                        _raw_viewer=Mock(return_value=True), _wipe_shader=lambda: self.shader,
                        _frame_on_screen=lambda _: (1., 2., 5., 5.), _say=Mock(),
                        DRAG_KEYS={"slider", "main_drag"}, WINDOW_DRAGS={"main_drag"})
        load(self.env, "drag_preview.py", {"_viewer_key"})
        self.drag = NS(_viewer_key=self.env["_viewer_key"], _viewer_region=Mock(side_effect=lambda *a, **k: object()),
                       checker_size=lambda _: 8.)
        self.env["drag_preview"] = self.drag
        load(self.env, "panel.py", {"_set_compare_view", "_compare_texture", "_clear_compare",
                                   "_draw_wipe", "_draw_wipe_line", "_wipe_texture", "_toggle_wipe"})

    def test_draw_modes_reuse_upload_without_moving_wipe(self):
        draw = self.env["_draw_wipe"]
        canvas = NS(width=30, height=20)
        for mode in (1, 2, 1, 2):
            self.env["_set_compare_view"](self.scene, mode)
            self.assertTrue(draw(canvas, self.context))
            self.shader.uniform_float.assert_any_call("params", (2.44, 8., float(mode), 4.))
            self.assertIsNone(self.ui.wipe_zone)
            self.assertEqual(self.ui.wipe, .36)
            self.env["_draw_wipe_line"](canvas, self.context)
        self.assertEqual(self.drag._viewer_region.call_count, 1)
        self.assertEqual(self.env["gpu"].types.GPUTexture.call_count, 1)
        self.assertEqual(self.env["gpu"].types.GPUTexture.call_args.kwargs["format"], "RGBA32F")
        self.assertEqual([row[4] for row in self.ui.feedback], ["keep"])
        self.env["_set_compare_view"](self.scene, 0)
        self.assertFalse(draw(canvas, self.context))
        self.assertNotIn("compare_frame", self.cache)
        self.assertEqual(self.env["gpu"].types.GPUTexture.call_count, 1)
        self.env["_toggle_wipe"](self.scene)
        self.assertIsNone(self.ui.wipe_pixels)
        self.assertIsNone(self.ui.wipe)
        self.assertEqual(set(self.cache), {"wipe_quad"})

    def test_reject_stale_frames_and_racing_upload(self):
        self.env["_set_compare_view"](self.scene, 2)
        read = self.env["_compare_texture"]
        first = read(self.context)
        self.assertIsNotNone(first)
        self.assertIs(read(self.context), first)
        self.ui.press = ("slider", "picture", "exposure")
        self.assertIsNone(read(self.context))
        self.ui.press = None
        self.assertFalse(self.env["_draw_wipe"](None, self.context, object()))
        self.grade.busy.return_value = True
        self.assertIsNone(read(self.context))
        self.grade.busy.return_value = False
        self.grade._compositing.update(started=2, finished=2)
        second = read(self.context)
        self.assertIsNot(second, first)
        self.viewer.session_uid += 1
        self.assertIsNot(read(self.context), second)
        self.viewer.size = (3, 4)
        self.assertIsNone(read(self.context))
        self.viewer.size = (4, 3)
        self.ops.mask_map_version += 1
        def race(*args, **kwargs):
            self.grade._compositing.update(started=3, finished=3)
            return object()
        self.drag._viewer_region.side_effect = race
        self.assertIsNone(read(self.context))
        self.assertEqual(self.drag._viewer_region.call_count, 4)
        self.ops._pass_source.return_value = None
        self.assertIsNone(read(self.context))
        self.assertEqual(self.drag._viewer_region.call_count, 4)

    def test_unavailable_grade_keeps_wipe(self):
        self.grade.is_on.return_value = False
        self.env["_set_compare_view"](self.scene, 1)
        self.env["_say"].assert_called_once()
        self.assertEqual(self.ui.compare_view, 0)
        self.assertIsNotNone(self.ui.wipe_zone)
