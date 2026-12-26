"""Selected-point edits against the panel's real curve handlers."""
import ast
import json
import math
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch


class CurveFields(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Path(__file__).resolve().parents[2] / "panel.py"
        tree = ast.parse(source.read_text(encoding="utf-8"))
        body = [f for f in tree.body if isinstance(f, ast.FunctionDef) and
                (f.name.startswith("_curve_") or f.name in
                 {"_level_cell", "_entry_number", "_begin_adjustment", "_change_curve", "_finish_curve", "_nudge_value", "_entry_step_text",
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
                   design=NS(SLIDER_WIDTH=124, CURVE_COORD_ROW=50, CURVE_COORD_GAP=8,
                             CURVE_COORD_HEIGHT=38, TYPE_BODY=14),
                   _kick_bubble=lambda *a: None, MUTED=None,
                   _reveal=lambda c, key, on: [None] if on else [],
                   _gap=lambda c, h: setattr(c, "y", c.y-h*c.u),
                   _scrub_cell=lambda c, *args, **kw: c.cells.append((*args,kw["prefix"])),
                   _scrub_capsule=lambda c, *args, **kw: c.disabled.append((*args,kw["prefix"])))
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
        self.assertEqual(c.y, 300)
        self.assertEqual(len(c.cells), 1)
        self.assertEqual(c.cells[0][:2], (e["key"], (338, 316, 312, 76)))
        self.assertEqual(c.disabled[0][1], (10, 316, 312, 76))
        self.p._curve_commit(self.scene, e, "1.5")
        self.assertEqual(self.writes[-1][1][3][0], [0., 1., "AUTO"])

    def test_coordinates_fill_row_and_retire_hits_during_exit(self):
        self.select(0)
        for u in (.65, 1., 1.25, 2.):
            c = NS(x0=10, x1=10+320*u, y=400, u=u, dry=False, text=Mock(), cells=[], disabled=[])
            self.p._curve_fields(c, 0, self.ui.curve_selection, self.original[3])
            left,right = [cell[1] for cell in c.cells]
            self.assertAlmostEqual(right[0]+right[2], c.x1)
            self.assertAlmostEqual(right[0]-left[0]-left[2], 8*u)
            self.assertEqual(left[1:],right[1:])
            self.assertEqual([cell[-1] for cell in c.cells], ["In","Out"])
            self.assertFalse(c.text.called)
        self.remove_at(0,1)
        c.cells.clear()
        with patch.dict(self.p._curve_fields.__globals__, _reveal=lambda *args: [None]):
            self.p._curve_fields(c, 0, None, None)
        self.assertFalse(c.cells)
        self.assertEqual(len(c.disabled), 2)

    def test_add_point_then_remove_clears_selection(self):
        coords = (0, 0, 312, 120, 3, 0)
        self.p._change_curve(self.scene, coords, 156, 60, True)
        self.p._finish_curve(self.scene, False)
        self.assertEqual(self.ui.curve_selection[3:], (2, 5))
        self.assertFalse(self.p._change_curve(self.scene, coords, 156, 60, True, True))
        self.assertIsNone(self.ui.curve_selection)
        self.assertEqual(self.writes[-1], (0, self.original))
        self.assertEqual(len(self.undo), 2)

    def remove_at(self, owner, i, channel=3):
        x,y = self.original[channel][i][:2]
        self.p._change_curve(self.scene,(0,0,312,120,channel,owner),x*312,y*120,True,True)

    def test_remove_targets_pointer_and_preserves_endpoints_and_other_channels(self):
        for owner in (None, 0):
            self.select(owner,i=2)
            selected = self.ui.curve_selection
            self.remove_at(owner,0)
            self.remove_at(owner,-1)
            self.p._change_curve(self.scene,(0,0,312,120,3,owner),180,15,True,True)
            self.assertEqual(self.ui.curve_selection,selected)
            self.remove_at(owner,1)
            expected = json.loads(json.dumps(self.original))
            expected[3].pop(1)
            self.assertEqual(self.writes[-1], (owner, expected))
            self.assertEqual(self.ui.curve_selection, (*selected[:3],1,3))
        self.assertEqual(len(self.writes), 2)
        self.assertEqual(len(self.undo), 2)

    def test_remove_without_selection_and_ignore_stale_object_or_channel(self):
        x,y=self.original[0][1][:2]
        for scope in (((37,11,0),"RGB"), ((37,22,0),"Red"), ((17,22,0),"RGB")):
            self.p._change_curve(self.scene,(0,0,312,120,0,0,scope),312*x,120*y,True,True)
        self.assertFalse(self.writes)
        self.ui.channel="Red"
        self.remove_at(0,1,0)
        self.assertEqual(len(self.writes),1)
        self.assertEqual(len(self.undo),1)
        self.assertEqual(len(self.writes[0][1][0]),3)
        self.assertEqual(self.writes[0][1][1:],self.original[1:])

    def test_busy_light_commit_coalesces_positions_and_recovers_before_writing(self):
        ui = self.ui
        ui.curve_scene = ("Scene", 37)
        ui.curve_owner = 0
        ui.curve_data = self.original
        ui.curve_fallback = False
        ui.curve_retry_until = 1.25
        env = self.p._curve_tick.__globals__
        resume = Mock()
        adjust = Mock(side_effect=[False, False, True])
        with patch.dict(env, _views={7: ui}, _request_redraw=Mock(),
                        bpy=NS(data=NS(scenes={"Scene": self.scene})),
                        time=NS(perf_counter=lambda: 1.1),
                        grade=NS(busy=Mock(side_effect=[True, False, False])),
                        drag_preview=NS(adjust=adjust), _curve_retry_preview=resume):
            self.assertEqual(self.p._curve_tick(), .016)
            resume.assert_not_called()
            ui.curve_data[3][1][1] = .735
            self.assertIsNone(self.p._curve_tick())
            resume.assert_called_once_with(self.scene, ui)
            self.assertEqual(json.loads(adjust.call_args.kwargs["curve"]), ui.curve_data)
            self.assertIsNone(ui.curve_scene)
            self.assertFalse(ui.curve_fallback)
