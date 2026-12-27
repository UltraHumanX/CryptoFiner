"""Exercise production slider gestures and springs without a Blender window."""
import ast
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import motion
import native


class Slider(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tree = ast.parse((ROOT / "panel.py").read_text(encoding="utf-8"))
        names = set("""_press_slider _drag_slider _release_slider _click_slider _ease
                       _get_slider _set_slider _axis _unit _ununit _display _stored
                       _digits _snap""".split())
        nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
        cls.code = compile(ast.Module(nodes, []), "panel.py", "exec")

    def setUp(self):
        self.now = 0.
        self.undo = []
        self.writes = []
        self.owner = NS(grain=20., items=[])
        self.context = NS(preferences=NS(system=NS(ui_scale=1.)))
        self.key = ("slider", "picture", "grain")
        self.track = (1, "slider_track", self.key)
        self.ui = NS(region=1, press_data=(0., 100., 0., 100., "%.1f"),
                     gesture=NS(resist=lambda x: None),
                     anim=motion.Runtime(None, lambda end: None, lambda: self.now))

        def write(settings, path, owner, prop, value):
            self.writes.append(value)
            setattr(owner, prop, value)

        env = dict(ui=self.ui, native=native, FINE=.1, _owner=lambda st, path: st,
                   _targets=lambda *_: [], _set_fill_value=write,
                   _undo_step=lambda: self.undo.append(self.owner.grain))
        exec(self.code, env)
        self.p = NS(**env)

    def press(self, x):
        self.ui.mouse = (x, 0)
        self.p._press_slider(self.context, self.owner, self.key, x)

    def release(self, cancel=False):
        self.p._release_slider(self.owner, self.key, cancel)

    def position(self, dt):
        self.now += dt
        return self.ui.anim.slider_position(self.track, self.owner.grain / 100.)

    @patch.object(native, "lib", None)
    def test_detents_follow_logical_pixels_and_shift_bypasses_them(self):
        # A midpoint may represent zero, gamma 1, or 100% on a 0–400% rail.
        for lo,hi,d in ((-3.,3.,0.),(.2,3.,1.),(0.,400.,100.),(0.,100.,None)):
            for center in ([.5] if lo else [0.] if d is None else [0.,.5]):
                for sign in ((-1,1) if center else (1,)):
                    for px in (0,1,2,3,4,5,6,8,9,10,31,62):
                        t=center+sign*px/124
                        actual=self.p._ununit(t,lo,hi,d,dragging=True)
                        pos=self.p._unit(actual,lo,hi,d)
                        fine=self.p._ununit(t,lo,hi,d,True,dragging=True)
                        self.assertAlmostEqual(self.p._unit(fine,lo,hi,d),t)
                        if px<=4:self.assertAlmostEqual(pos,center)
                        elif px<9:self.assertTrue(0<abs(pos-center)<abs(t-center))
                        else:self.assertAlmostEqual(pos,t)
        self.assertAlmostEqual(self.p._ununit(.02,0.,100.,None),2.)

    def test_double_click_preserves_selected_value_and_single_undo(self):
        self.press(80)
        self.assertEqual(self.owner.grain, 80.)
        self.assertTrue(.2 < self.position(.025) < .8)
        self.release()
        self.press(80)
        self.release()
        self.assertEqual(self.position(.5), .8)
        self.assertNotIn(self.track, self.ui.anim.controls)
        self.assertEqual(self.writes, [80.])
        self.assertEqual(self.undo, [80.])

    def test_reversal_continues_from_current_position_and_velocity(self):
        self.press(95)
        self.release()
        shown = self.position(.04)
        speed = self.ui.anim.controls[self.track][1].v
        self.press(5)
        self.assertEqual(self.position(0), shown)
        self.assertEqual(self.ui.anim.controls[self.track][1].v, speed)
        self.assertEqual(self.owner.grain, 5.)
        self.release()
        self.assertEqual(self.position(.5), .05)

    def test_moving_thumb_regrab_fine_drag_and_cancel(self):
        self.press(90)
        self.release()
        x = self.position(.035) * 100
        self.press(x + 2)
        self.assertAlmostEqual(self.ui.slider_grab * 100, x)
        self.p._drag_slider(self.owner, self.key, x + 3, False)
        self.ui.mouse = (x + 3, 0)
        self.p._drag_slider(self.owner, self.key, x + 12, True)
        self.assertEqual(self.owner.grain, round(x + 1, 1))
        self.assertEqual(self.position(.01), self.owner.grain / 100)
        self.release(cancel=True)
        self.assertEqual(self.owner.grain, 90.)
        self.assertEqual(self.undo, [90.])

    def test_catch_and_release_resumes_without_another_edit(self):
        self.press(85)
        self.release()
        shown = self.position(.03)
        self.press(shown * 100)
        self.now += .25
        self.release()
        self.assertAlmostEqual(self.position(0), shown)
        self.assertEqual(self.position(.5), .85)
        self.assertEqual(self.writes, [85.])
        self.assertEqual(self.undo, [85.])

    def test_hold_drag_and_external_edit(self):
        self.press(75)
        self.assertEqual(self.position(.5), .75)
        self.p._drag_slider(self.owner, self.key, 88, False)
        self.release()
        self.assertEqual(self.undo, [88.])
        self.press(40)
        self.release()
        self.owner.grain = 33.
        self.assertEqual(self.position(.01), .33)
        self.assertNotIn(self.track, self.ui.anim.controls)


if __name__ == "__main__":
    unittest.main()
