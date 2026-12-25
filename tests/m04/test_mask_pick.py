"""Check owner generation, orientation and lookup without a Blender session."""
import ast
import math
from pathlib import Path
from types import SimpleNamespace as NS
import unittest

import numpy as np


ROOT = Path(__file__).resolve().parents[2]


class MaskPick(unittest.TestCase):
    def setUp(self):
        self.scene = NS(name="Scene")
        self.env = dict(np=np, math=math, preview_masks={}, mask_map_version=0,
                        _source_key=lambda scene: scene.name, _can_read=lambda scene: True)
        for file, names in (("ops.py", {"_owner_map", "_store_mask_map", "owners_of"}),
                            ("panel.py", {"_mask_at", "_mask_texture", "_select_mask", "_wheel_active", "_close_selection_wheel",
                                          "_retire_sheet", "_clear_sheet_hits"})):
            tree = ast.parse((ROOT / file).read_text(encoding="utf-8"))
            tree.body = [node for node in tree.body
                         if isinstance(node, ast.FunctionDef) and node.name in names]
            exec(compile(tree, file, "exec"), self.env)

    def test_advanced_follows_canvas_and_list_without_opening_itself(self):
        items = [NS(name=name, layers=[], fill_type="SOLID", light_glossy_direct=gain)
                 for name, gain in (("card", 120.), ("plane_001", 400.))]
        settings = NS(items=items, layer="CryptoObject", index=0)
        ui = NS(advanced=("CryptoObject", "card"), advanced_position=(123, 350),
                sheet=(("colorwheel", "light_color", "CryptoObject", "card", "glossy_direct"),),
                sheet_hits=None, list_top=0, tab="mask", anim=NS(sweep=lambda: 0.))
        self.env.update(ui=ui, _close_inspector=lambda: None, time=NS(time=lambda: 0.),
                        motion=NS(selection_start=lambda *a: ()), ops=NS(mask_map_version=5),
                        MASK_ROWS=6, _schedule=lambda *a: None, _fade_tick=None, FLASH=1.)
        select = self.env["_select_mask"]
        select(settings, 1, resume=True)
        self.assertEqual(ui.advanced, ("CryptoObject", "plane_001"))
        self.assertIsNone(ui.sheet)
        select(settings, 0)
        self.assertEqual(ui.advanced, ("CryptoObject", "card"))
        self.assertEqual(ui.advanced_position, (123, 350))
        self.assertEqual([it.light_glossy_direct for it in items], [120., 400.])
        ui.advanced = None
        ui.sheet = (("colorwheel", "selection_color", "CryptoObject", "card"),)
        ui.selection_mask = ("selection", "CryptoObject", "card", 0, (1., 0., 0.))
        select(settings, 1, resume=True)
        self.assertIsNone(ui.sheet)
        self.assertIsNone(ui.selection_mask)
        self.assertIsNone(ui.advanced)

    def test_texture_keeps_adjacent_ids_above_float_precision(self):
        types = NS(Buffer=lambda kind, size, data: data.reshape(size),
                   GPUTexture=lambda size, **kwargs: NS(size=size, **kwargs))
        self.env.update(gpu=NS(types=types), _gpu={})
        for version, dtype in enumerate((np.uint8, np.uint16, np.uint32)):
            end = min(np.iinfo(dtype).max, 2**24+1)
            ids = np.array([[0, 1, end-1, end]], dtype)
            self.env["ops"] = NS(mask_map=ids, mask_map_version=version)
            texture = self.env["_mask_texture"]()
            self.assertIs(texture, self.env["_mask_texture"]())
            self.assertEqual(texture.size, (4, 1))
            self.assertEqual(texture.data.dtype, np.float32)
            if dtype == np.uint32:
                self.assertEqual(texture.format, "RG32F")
                lo, hi = texture.data.reshape(-1, 2).astype(np.uint32).T
                np.testing.assert_array_equal(lo + (hi << 16), ids[0])
            else:
                self.assertEqual(texture.format, "R32F")
                np.testing.assert_array_equal(texture.data, ids[0])

    def test_owner_width_and_overlapping_windows(self):
        first = dict(name="first", mask=np.array([[.6, .05, .049]], np.float32),
                     window=np.s_[0:1, :], frame_shape=(2, 3))
        last = dict(first, name="last", mask=np.array([[.7, .05, .01]], np.float32))
        for count, dtype in ((255, np.uint8), (256, np.uint16), (65536, np.uint32)):
            with self.subTest(count=count):
                masks = [first]*(count-1) + [last]
                owners = self.env["_owner_map"](masks)
                self.assertEqual(owners.dtype, dtype)
                self.assertTrue(owners.flags.c_contiguous)
                np.testing.assert_array_equal(owners, [[0, 0, 0], [count, 1, 0]])
                self.env["_store_mask_map"](masks, self.scene, owners=owners)
                self.assertEqual(len(self.env["mask_owners"]), count)
                self.env["ops"] = NS(**self.env)
                self.scene.crypto_color = NS(items=NS(find=["last", "first"].index))
                ctx = NS(scene=self.scene, region=NS(view2d=NS(region_to_view=lambda x,y: (x,y))))
                self.assertEqual(self.env["_mask_at"](ctx, .1, .75), 0)
                self.assertEqual(self.env["_mask_at"](ctx, .5, .75), 1)
                self.assertIsNone(self.env["_mask_at"](ctx, .1, .25))
