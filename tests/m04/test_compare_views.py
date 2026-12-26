"""The before/after divider reuses one reference texture until Compare closes."""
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
        self.ui = NS(wipe=.36, region=4, wipe_version=7, wipe_pixels=np.ones((3,4,4), np.float32),
                     wipe_zone=(0, 0, 10, 10),
                     feedback=(("", "", False, None, "A01"), ("", "", False, None, "keep")))
        theme = NS(transparent_checker_primary=(0.,)*3, transparent_checker_secondary=(1.,)*3)
        self.context = NS(preferences=NS(themes=[NS(user_interface=theme)]))
        self.shader = Mock()
        self.cache = dict(wipe_quad=Mock())
        self.env = dict(ui=self.ui, _gpu=self.cache, gpu=Mock(), _wipe_shader=lambda: self.shader,
                        _frame_on_screen=lambda _: (1., 2., 5., 5.), drag_preview=NS(checker_size=lambda _: 8.))
        load(self.env, "panel.py", {"_clear_compare", "_draw_wipe", "_wipe_texture", "_toggle_wipe"})

    def test_drag_reuses_reference_until_refresh_and_close(self):
        canvas = NS(width=30, height=20)
        texture = self.env["gpu"].types.GPUTexture
        for position in (.36, 0., .5, 1.):
            self.ui.wipe = position
            self.env["_draw_wipe"](canvas, self.context)
            self.shader.uniform_float.assert_called_with("params", (1. + 4. * position, 8.))
            self.shader.uniform_sampler.assert_called_with("before", texture.return_value)
        self.assertEqual(texture.call_count, 1)
        self.assertEqual(texture.call_args.kwargs["format"], "RGBA16F")
        self.ui.wipe_version += 1
        self.env["_draw_wipe"](canvas, self.context)
        self.assertEqual(texture.call_count, 2)
        self.env["_toggle_wipe"](None)
        self.assertIsNone(self.ui.wipe_pixels)
        self.assertIsNone(self.ui.wipe_zone)
        self.assertIsNone(self.ui.wipe)
        self.assertEqual([row[4] for row in self.ui.feedback], ["keep"])
        self.assertEqual(set(self.cache), {"wipe_quad"})
        self.env["_draw_wipe"](canvas, self.context)
        self.assertEqual(texture.call_count, 2)
