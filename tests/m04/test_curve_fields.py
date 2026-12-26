"""Selected-point edits against the panel's real curve handlers."""
import ast
import json
import math
from pathlib import Path
from types import SimpleNamespace as NS
import unittest


class CurveFields(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Path(__file__).resolve().parents[2] / "panel.py"
        tree = ast.parse(source.read_text(encoding="utf-8"))
        body = [f for f in tree.body if isinstance(f, ast.FunctionDef) and
                (f.name.startswith("_curve_") or f.name in
                 {"_entry_number", "_begin_adjustment", "_change_curve", "_finish_curve", "_nudge_value", "_entry_step_text",
                  "_entry_step_spec", "_preview_entry_step", "_end_entry_steps"})]
        cls.code = compile(ast.Module(body, []), str(source), "exec")

    def setUp(self):
        self.ui = NS(press=("graph",), channel="RGB", press_at_xy=(0, 0), overlay_scale=1.,
                     gesture=NS(resist=lambda value: None), drag_preview=None)
        obj = NS(curves="original", as_pointer=lambda: 22)
        self.settings = NS(curves="", items=[obj], index=0, as_pointer=lambda: 11)
        self.scene = NS(crypto_color=self.settings, session_uid=37)
        self.original = [[[0., 0., "AUTO"], [.27182818, .31415926, "VECTOR"],
                          [.8, .91, "AUTO"], [1., 1., "AUTO"]] for _ in range(4)]
        self.writes, self.undo = [], []
        def node(scene, index):
            owner = self.settings if index is None else obj
            data = self.original if owner.curves in ("", "original") else json.loads(owner.curves)
            return NS(mapping=NS(curves=[NS(points=[NS(location=p[:2], handle_type=p[2])
                                                     for p in row]) for row in data]))
        def write(scene, value, index):
            self.writes.append((index, json.loads(value)))
            (self.settings if index is None else obj).curves = value
        env = dict(ui=self.ui, json=json, math=math, grade=NS(curve_node=node, set_curve=write),
                   _undo_step=lambda: self.undo.append(1), bpy=NS(app=NS(background=True)),
                   drag_preview=NS(finish=lambda *a, **kw: None, begin=lambda *a, **kw: None),
                   design=NS(SLIDER_WIDTH=124, LEVEL_LABEL_OFFSET=52, LEVEL_INSET=6, LEVEL_ROW=80, FIELD_GAP=10,
                             TYPE_CAPTION=12, TYPE_BODY=14, FIELD_HEIGHT=38),
                   _kick_bubble=lambda *a: None, MUTED=None,
                   _reveal=lambda c, key, on: [None] if on else [],
                   _gap=lambda c, h: setattr(c, "y", c.y-h*c.u),
                   _scrub_cell=lambda c, *args: c.cells.append(args),
                   _scrub_capsule=lambda c, *args: c.disabled.append(args))
        exec(self.code, env)
        self.p = NS(**env)

    def select(self, owner=None, axis=0, i=1):
        coords = (0, 0, 312, 120, 3, owner)
        x, y = self.original[3][i][:2]
        self.assertTrue(self.p._change_curve(self.scene, coords, x*312, y*120, True))
        self.p._finish_curve(self.scene, False)
        key = ("curve_field", owner, self.ui.curve_selection, axis)
        self.ui.press = key
        self.p._curve_press(self.scene, key)
        return dict(key=key, target=self.ui.curve_edit, kind="curve_field")

    def test_global_clamp_keeps_other_channels_handles_and_output_exact(self):
        e = self.select()
        self.p._curve_commit(self.scene, e, "0,95")
        expected = json.loads(json.dumps(self.original))
        expected[3][1][0] = .799
        self.assertEqual(self.writes, [(None, expected)])
        self.assertEqual(self.undo, [1])

    def test_object_preview_fine_step_and_escape(self):
        e = self.select(0, 1)
        e.update(text="0.314", pos=5, anchor=0, step_scene=self.scene)
        self.p._preview_entry_step(NS(scene=self.scene), self.ui, e, 1, True, False)
        self.assertEqual(e["text"], "0.315")
        self.assertEqual(self.writes[-1][1][3][1], [.27182818, .315, "VECTOR"])
        self.p._end_entry_steps(self.ui, e, True)
        self.assertEqual(self.writes[-1], (0, self.original))
        self.assertEqual(self.settings.items[0].curves, "original")
        self.assertEqual(self.settings.curves, "")
        self.assertFalse(self.undo)

    def test_invalid_input_and_stale_owner_never_write(self):
        e = self.select(0, 1)
        for value in ("nan", "inf", "broken"):
            with self.assertRaises(ValueError):
                self.p._curve_commit(self.scene, e, value)
        self.settings.items[0].as_pointer = lambda: 23
        with self.assertRaises(ValueError):
            self.p._curve_commit(self.scene, e, ".8")
        self.assertFalse(self.writes)

    def test_scrub_one_axis_and_cancel(self):
        e = self.select(0, 1)
        self.p._curve_drag(NS(scene=self.scene), e["key"], 62, True)
        self.assertAlmostEqual(self.writes[-1][1][3][1][1], .36415926)
        self.p._curve_release(self.scene, e["key"], True)
        self.assertEqual(self.settings.items[0].curves, "original")
        self.assertFalse(self.undo)

    def test_selected_only_and_fixed_endpoint_input_has_no_hit(self):
        c = NS(x0=10, x1=650, y=400, u=2, dry=False, text=lambda *a: None, cells=[], disabled=[])
        self.p._curve_fields(c, None, None, None)
        self.assertEqual((c.y, c.cells), (400, []))
        e = self.select(i=0, axis=1)
        self.p._curve_fields(c, None, self.ui.curve_selection, self.original[3])
        self.assertEqual(c.y, 240)
        self.assertEqual(len(c.cells), 1)
        self.assertEqual(c.cells[0][:2], (e["key"], (340, 252, 310, 76)))
        self.assertEqual(c.disabled[0][1], (10, 252, 310, 76))
        self.p._curve_commit(self.scene, e, "1.5")
        self.assertEqual(self.writes[-1][1][3][0], [0., 1., "AUTO"])

    def test_add_point_then_remove_clears_selection(self):
        coords = (0, 0, 312, 120, 3, 0)
        self.p._change_curve(self.scene, coords, 156, 60, True)
        self.p._finish_curve(self.scene, False)
        self.assertEqual(self.ui.curve_selection[3:], (2, 5))
        self.assertFalse(self.p._change_curve(self.scene, coords, 156, 60, True, True))
        self.assertIsNone(self.ui.curve_selection)
        self.assertEqual(self.writes[-1], (0, self.original))
        self.assertEqual(len(self.undo), 2)
