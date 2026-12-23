"""Check the GPU replay index against ordered ROI intersections without Blender."""
import ast
from pathlib import Path
import unittest

import numpy as np


class TileFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[2] / "drag_preview.py"
        tree = ast.parse(path.read_text(encoding="utf8"))
        tree.body = [n for n in tree.body if
                     isinstance(n, ast.FunctionDef) and n.name in {"_tile_index", "_operation_texture"}
                     or isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") in {"_TILE", "_TILE_BYTES"}]
        cls.env = dict(np=np, _use_tiles=lambda: True, _texture=lambda data: data)
        exec(compile(tree, str(path), "exec"), cls.env)


class TileIndex(TileFixture):
    def setUp(self):
        self.meta = np.zeros((6, 18, 4), np.float32)
        self.params = np.zeros((10, 9, 4), np.float32)
        self.size = (129, 97)

    def index(self):
        return self.env["_tile_index"](self.meta, self.params, *self.size)

    def test_order_and_clipping(self):
        rng = np.random.default_rng(82)
        for rect, extent in ((self.meta[4,:,2:], self.meta[5,:,:2]),
                             (self.params[8,1:,2:], self.params[9,1:,:2])):
            rect[:] = rng.integers(-32, 129, rect.shape)
            extent[:] = rng.integers(0, 38, extent.shape)
        rows = self.index().ravel().astype(int)
        for k in range(20):
            x, y = k%5*32, k//5*32
            for j, data in enumerate((self.meta, self.params)):
                expected = []
                for i in range(j, data.shape[1]):
                    a, b = data[4+4*j,i,2:]
                    w, h = data[5+4*j,i,:2]
                    if max(a,x)<min(a+w,x+32) and max(b,y)<min(b+h,y+32):
                        expected.append(i)
                offset, count = rows[k*4+2*j:k*4+2*j+2]
                self.assertEqual(rows[offset:offset+count].tolist(), expected)

    def test_group_and_live_inputs(self):
        m = self.meta
        m[0,0] = (2,-1,0,1)
        m[0,2] = (3,-1,0,1)
        m[5,1,:2] = (32,32)
        m[0,3,0] = 1
        m[0,4,2] = -1
        m[5,5,2] = m[5,6,3] = 1
        def at(k):
            r = self.index().ravel().astype(int)
            offset, count = r[4*k:4*k+2]
            return r[offset:offset+count].tolist()
        self.assertEqual(at(0), list(range(7)))
        self.assertEqual(at(1), [3,4,5,6])
        m[0,2,3] = .4
        self.assertEqual(at(1), [0,2,3,4,5,6])
        m[0,2,1] = 1
        self.assertIsNone(self.index())
        m[0,2,0] = 0
        self.assertIsNone(self.index())

    def test_full_scan_limits(self):
        self.meta[5,:,:2] = self.size
        self.assertIsNone(self.index())
        self.meta[:] = 0
        self.size = (16384,16384)
        self.assertIsNone(self.index())
        self.size = (32,32)
        self.assertIsNone(self.index())

    def test_reuse_and_upload_failure(self):
        state = {}
        def upload():
            return self.env["_operation_texture"](state, self.meta, self.params, self.size)
        self.assertGreater(upload().shape[0], 6)
        first = state["tile_rows"]
        self.meta[0,1,1] = 3
        upload()
        self.assertIs(state["tile_rows"], first)
        self.params[8,1,2] = 17
        upload()
        self.assertIsNot(state["tile_rows"], first)
        def fail(data):
            if len(data)>6:
                raise RuntimeError("texture allocation failed")
            return data
        original = self.env["_texture"]
        try:
            self.env["_texture"] = fail
            self.assertIs(upload(), self.meta)
        finally:
            self.env["_texture"] = original


class MetalTileIndex(TileFixture):
    def setUp(self):
        self.data = np.zeros((6, 24, 4), np.float32)
        self.data[5, :, :2] = 1
        self.data[4, :, 2:] = 80
        self.empty = np.zeros((10, 1, 4), np.float32)

    def entries(self, tile, masks=(), channel=0):
        params = np.zeros((10, len(masks)+1, 4), np.float32)
        for i, (_, rect, extent) in enumerate(masks, 1):
            params[8, i] = rect
            params[9, i, :2] = extent
        table = self.env["_tile_index"](self.data, params, 97, 98)
        start, count = table.reshape(-1, 4)[tile, channel:channel+2].astype(int)
        return table.ravel()[start:start+count].tolist()

    def test_intersections_and_group_order(self):
        self.data[0, [1, 4], 0] = [2, 3]
        self.data[4, 2, 2:] = 31, -1
        self.data[5, 2, :2] = 2, 33
        self.data[4, 5, 2:] = 32, 0
        self.data[0, 5, 0] = 4
        self.assertEqual(self.entries(0), [1, 2, 4])
        self.assertEqual(self.entries(1), [1, 2, 4, 5])
        self.assertEqual(self.entries(4), [])

    def test_keep_live_dynamic_and_uniform(self):
        self.data[0, 3, 0] = 1
        self.data[5, 9, 2] = 1
        self.data[5, 10, 3] = 1
        self.data[0, 12, 2] = -1
        self.assertEqual(self.entries(15), [3, 9, 10, 12])

    def test_mask_slots_are_one_based_and_unbounded_by_hit_pair(self):
        masks = [(str(i), (0, 0, x, 0), (1, 1)) for i, x in enumerate([-1, 0, 31, 32, 2, 98])]
        self.assertEqual(self.entries(0, masks, 2), [2, 3, 5])
        self.assertEqual(self.entries(1, masks, 2), [4])

    def test_fallback(self):
        self.assertIsNone(self.env["_tile_index"](self.data, self.empty, 32768, 32768))
        self.data[0, 0, 0] = 2
        self.assertIsNone(self.env["_tile_index"](self.data, self.empty, 97, 98))
        self.data[0, :, 0] = 1
        self.assertIsNone(self.env["_tile_index"](self.data, self.empty, 97, 98))
