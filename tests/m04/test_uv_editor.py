"""Viewport UV projection and direct manipulation without Blender or a GPU."""
import ast
from contextlib import nullcontext
import math
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock

import numpy as np


SOURCE = Path(__file__).resolve().parents[2] / "panel.py"
TREE = ast.parse(SOURCE.read_text(encoding="utf-8"))
NAMES = {"_owner", "_box", "_inside", "_in_panel", "_find", "_image_handles", "_move_uv"}
CODE = compile(ast.Module([node for node in TREE.body if isinstance(node, ast.FunctionDef)
                           and (node.name.startswith("_uv_") or node.name in NAMES)], []),
               str(SOURCE), "exec")


class UVEditor(unittest.TestCase):
    def setUp(self):
        y, x = np.indices((96, 160))
        u, v = (x + .5) / 160, (y + .5) / 96
        # Two islands of the same object. Only the second is reflected and rotated.
        uv = np.stack((np.where(x < 80, 2*u, v + .25),
                       np.where(x < 80, v, 2*u - 1)), axis=-1)
        ids = np.ones(x.shape, dtype=np.uint8)
        self.ops = NS(mask_map=ids, mask_map_version=5, mask_owners=["Cube", "Other"],
                      uv_pass=uv, uv_valid=np.ones_like(u), owners_of=lambda scene: ids,
                      rendering=lambda: False)
        self.g = NS(enabled=True, paint="IMAGE", image=NS(size=(32, 32)), image_x=0.,
                    image_y=0., image_scale=100., image_rotation=0., as_pointer=lambda: 42)
        item = NS(name="Cube", bbox=(0., 0., 1., 1.), layers=[self.g])
        self.settings = NS(items=[item], index=0, layers=[self.g])
        self.ctx = NS(scene=NS(as_pointer=lambda: 3), view_layer=NS(use_pass_uv=True))
        self.path = ("mask", 0, "layer:0")
        self.ui = NS(inspector=self.path, image_move=self.path, overlay_scale=1.5,
                     uv_layer=42, press_version=5, box=None, side_box=None, advanced_box=None, settings_box=None, sheet_box=None,
                     hits=[], size_hidden=False, sheet=None, line=None)
        self.screen = (-13., 27., 787., 507.)
        env = dict(np=np, math=math, ops=self.ops, ui=self.ui, props=NS(muted=False, mute_updates=nullcontext),
                   drag_preview=NS(move=Mock(return_value=True)), HANDLES=("wipe",),
                   _set_fill_value=lambda settings, path, g, prop, value: setattr(g, prop, value),
                   _frame_on_screen=lambda ctx: self.screen, _line=lambda *args: None,
                   INK=(0, 0, 0), GUIDE=0, ACCENT_DOWN=0, TEXT=0)
        exec(CODE, env)
        self.p = NS(**env)

    def test_retired_light_slider_does_not_capture_next_press(self):
        self.ui.advanced = ("CryptoObject", "Other")
        self.ui.advanced_box = (80, 90, 150, 100)
        for key, expected in (
                (("slider", "light", "CryptoObject", "Cube", "light_emission"), ("background",)),
                (("number", "light", "CryptoObject", "Cube", "light_emission"), ("background",)),
                (("section", "light"), ("section", "light")),
                (("slider", "light", "CryptoObject", "Other", "light_emission"), None)):
            self.ui.hits = [(key, 100, 110, 50, 25, None)]
            self.assertEqual(self.p._find(120, 120)[0], expected or key)

    def frame(self):
        return self.p._uv_frame(self.ctx, self.settings, self.path)

    def gesture(self, kind, start, end):
        self.ui.press_data = self.p._uv_geometry(self.frame(), self.screen, self.g)[0]
        self.ui.press_at_xy = tuple(start)
        self.ui.press_moved = False
        self.ui.press_value = ((self.g.image_x, self.g.image_y) if kind == "uvdrag"
                               else (self.g.image_scale, self.g.image_rotation))
        self.p._move_uv(self.ctx, self.settings, (kind,)+self.path, *end)

    def test_island_pinned_across_releases_slider_and_reopen(self):
        frame = self.frame()
        center = self.p._uv_geometry(frame, self.screen, self.g)[0][0]
        np.testing.assert_allclose(center, (187, 267))
        for click in [(120, 110), (260, 305), (177, 170)]:
            self.gesture("uvdrag", click, np.add(click, (40, -24)))
            self.assertIs(frame, self.frame())
            center += (40, -24)
            np.testing.assert_allclose(self.p._uv_geometry(frame, self.screen, self.g)[0][0], center)
        self.g.image_x = 53.
        self.assertIs(self.frame(), frame)
        self.ui.uv_frame = None
        for before, after in zip(frame, self.frame()):
            np.testing.assert_allclose(before, after)
        self.ops.mask_map_version += 1
        self.assertIsNot(self.frame(), frame)

    def test_singular_center_uses_same_object_and_pins_recovered_basis(self):
        y, x = np.indices(self.ops.mask_map.shape)
        uv = np.stack(((x+.5)/160, (y+.5)/96), axis=-1)
        uv[25:71, 48:112] = .5
        self.ops.uv_pass = uv
        self.ops.mask_map.fill(2)
        self.ops.mask_map[25:71, 48:112] = 1
        self.assertIsNone(self.frame())
        self.ops.mask_map[12:80, 8:32] = 1
        self.ops.mask_map_version += 1
        self.ui.press_version = self.ops.mask_map_version
        frame = self.frame()
        self.assertIsNotNone(frame)
        np.testing.assert_allclose(frame[0], np.eye(2))
        np.testing.assert_allclose(frame[1], (.5, .5))
        self.gesture("uvdrag", (110, 150), (190, 198))
        self.assertIs(self.frame(), frame)
        np.testing.assert_allclose((self.g.image_x, self.g.image_y), (10., 10.))

    def test_mirrored_sheared_surface_matches_shader_and_drag(self):
        y, x = np.indices(self.ops.mask_map.shape)
        self.ops.uv_pass = np.stack((1-(x+.5)/160+.2*((y+.5)/96-.5), (y+.5)/96), axis=-1)
        self.g.image_rotation = 90.
        data, inverse, corners = self.p._uv_geometry(self.frame(), self.screen, self.g)
        center, matrix = data
        np.testing.assert_allclose(center, (387, 267))
        np.testing.assert_allclose(matrix @ (corners[0]-center), (.5, -.5))
        np.testing.assert_allclose(inverse @ (corners[0]-center), (-.5, -.5))
        self.gesture("uvscale", corners[0], center + 1.5*(corners[0]-center))
        self.assertAlmostEqual(self.g.image_scale, 150.)
        self.gesture("uvrotate", corners[0], corners[1])
        self.assertAlmostEqual(abs(self.g.image_rotation), 180.)
        self.gesture("uvdrag", center, center + (80., 48.))
        np.testing.assert_allclose((self.g.image_x, self.g.image_y), (-8., 10.))

    def test_click_jitter_and_invalidated_drag_do_not_write(self):
        self.g.image_rotation = 180.
        for kind in ("uvdrag", "uvrotate", "uvscale"):
            self.gesture(kind, (100, 100), (102, 101))
            self.assertFalse(self.ui.press_moved)
        self.ui.press_version -= 1
        self.gesture("uvdrag", (100, 100), (220, 220))
        self.assertEqual((self.g.image_x, self.g.image_y, self.g.image_rotation,
                          self.g.image_scale), (0., 0., 180., 100.))
        self.p.drag_preview.move.assert_not_called()

    def test_global_pass_reprojects_under_pan_zoom_without_changing_anchor(self):
        self.ui.tab = "picture"
        self.ui.open = {"gradients": True}
        self.path = self.ui.inspector = self.ui.image_move = ("picture", "layer:0")
        # A global layer can use covered pixels outside named object masks.
        self.ops.mask_map.fill(0)
        frame = self.frame()
        data, _, corners = self.p._uv_geometry(frame, self.screen, self.g)
        zoomed = (77., -50., 1677., 910.)
        after, _, enlarged = self.p._uv_geometry(self.frame(), zoomed, self.g)
        np.testing.assert_allclose(enlarged-after[0], 2*(corners-data[0]))
        np.testing.assert_allclose(after[0], (477., 430.))
        self.assertIs(self.frame(), frame)
        self.assertIsNone(self.p._uv_geometry(frame, (0., 0., 0., 0.), self.g))
        self.ui.open["gradients"] = False
        self.assertIsNone(self.frame())

    def test_handles_and_interior_leave_other_objects_and_panels_accessible(self):
        self.frame()
        canvas = NS(u=1.5, width=960, height=610, hit=lambda *args: self.ui.hits.append(args), shape=Mock())
        self.p._image_handles(canvas, self.ctx, self.settings)
        self.assertEqual([k[0] for k, *_ in self.ui.hits], ["uvdrag", "uvrotate"] + ["uvscale"]*4)
        for key, x, y, w, h, data in self.ui.hits:
            hit, payload = self.p._find(x+w/2, y+h/2)
            self.assertEqual(hit, key)
            self.assertIs(payload, data)
        self.assertEqual(self.p._find(120, 130)[0], ("uvdrag",)+self.path)
        self.ops.mask_map[:, :40] = 2
        self.assertIsNone(self.p._find(120, 130)[0])
        self.ui.side_box = (80, 40, 260, 300)
        self.assertIsNone(self.p._find(187, 267)[0])
        self.ui.image_move = None
        self.assertIsNone(self.p._find(387, 507)[0])

    def test_handles_follow_projected_geometry_even_offscreen(self):
        canvas=NS(u=1.,width=800,height=550,hit=lambda *args: self.ui.hits.append(args),shape=Mock())
        self.ui.presented=NS(box=(640,100,150,420),side_box=(510,100,120,420),advanced_box=None,sheet_box=None)
        frame=self.frame()
        for scale,angle in ((400.,0.),(320.,-27.),(1.,60.)):
            self.g.image_scale,self.g.image_rotation=scale,angle
            self.ui.hits.clear()
            self.p._image_handles(canvas,self.ctx,self.settings)
            (center,_),_,corners=self.p._uv_geometry(frame,self.screen,self.g)
            mid=(corners[2]+corners[3])*.5
            knob=mid+25*(mid-center)/np.linalg.norm(mid-center)
            hits=[(x+w/2,y+h/2) for _,x,y,w,h,_ in self.ui.hits]
            np.testing.assert_allclose(hits,np.vstack((center,knob,corners)),atol=1e-10)

    def test_windows_occlude_uv_grips_without_moving_them(self):
        # 1600 x 900 recording, with a second panel over the right half.
        canvas=NS(u=1.,width=1600,height=900,hit=lambda *args: self.ui.hits.append(args),shape=Mock())
        self.screen=(0.,0.,1600.,900.)
        self.g.image_scale=73.45
        self.ui.uv_frame=(None,(np.diag([.43,.57]),np.array([.56,.52])))
        def draw():
            self.ui.hits.clear()
            self.p._image_handles(canvas,self.ctx,self.settings)
            return [(k,x+w/2,y+h/2) for k,x,y,w,h,_ in self.ui.hits]
        initial = draw()
        self.assertEqual(len(initial),6)
        np.testing.assert_allclose(initial[0][1:],(896.,468.))
        for field in ("box","side_box","advanced_box","settings_box","sheet_box"):
            for key,x,y in initial:
                # Move a window over each grip, then reveal it again.
                setattr(self.ui,field,(x-60,y-40,120,80))
                self.ui.presented = NS(**{k:getattr(self.ui,k) for k in
                                          ("box","side_box","advanced_box","settings_box","sheet_box")})
                self.assertEqual(draw(),initial)
                self.assertIsNone(self.p._find(x,y)[0])
                self.ui.hits.append((("slider","window"),x-20,y-12,40,24,None))
                self.assertEqual(self.p._find(x,y)[0],("slider","window"))
                setattr(self.ui,field,None)
                self.assertEqual(draw(),initial)
                self.assertEqual(self.p._find(x,y)[0],key)

    def test_closed_disabled_stale_or_invalid_pass(self):
        self.assertIsNotNone(self.frame())
        for target, name, value in ((self.ui, "inspector", None), (self.settings, "index", 1),
                                    (self.g, "enabled", False), (self.g, "image", None),
                                    (self.g, "paint", "GRADIENT"), (self.ctx.view_layer, "use_pass_uv", False),
                                    (self.ops, "owners_of", lambda scene: None), (self.ops, "uv_pass", None),
                                    (self.ops, "uv_valid", np.zeros((96, 160))),
                                    (self.ops, "uv_pass", np.ones((96, 160, 2))),
                                    (self.ops, "uv_pass", np.full((96, 160, 2), np.nan))):
            with self.subTest(field=name):
                old = getattr(target, name)
                setattr(target, name, value)
                self.assertIsNone(self.frame())
                setattr(target, name, old)


if __name__ == "__main__":
    unittest.main()
