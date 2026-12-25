"""Bounds for one shared stationary atlas and independently editable slots."""
import ast
import math
from pathlib import Path
from types import SimpleNamespace
import unittest


class PreviewBudget(unittest.TestCase):
    def setUp(self):
        tree = ast.parse((Path(__file__).resolve().parents[2] / "drag_preview.py").read_text(encoding="utf-8"))
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_fits_replay")
        self.env = dict(_ready={}, _refresh={}, _reuse=None, LIMIT=512 * 1024**2)
        exec(compile(ast.Module(body=[fn], type_ignores=[]), "<replay budget>", "exec"), self.env)
        self.fits = self.env["_fits_replay"]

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
