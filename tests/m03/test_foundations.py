"""Verify the panel, palette and motion contracts without importing Blender."""
import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import foundations
import motion
from tools.catalog import RUNTIME


class Foundations(unittest.TestCase):
    def test_panel_uses_shared_paint_roles(self):
        source=(ROOT / "panel.py").read_text(encoding="utf-8")
        tree=ast.parse(source)
        sizes={"c.text":4,"c.fit":2,"_icon":4,"_scrub_cell":5,"_percent_label":3}
        for call in (n for n in ast.walk(tree) if isinstance(n,ast.Call)):
            name=ast.unparse(call.func)
            if name in sizes and len(call.args)>sizes[name]:
                size=call.args[sizes[name]]
                self.assertNotIsInstance(size,ast.Constant,f"Use a size role at panel.py:{call.lineno}")
            if name=="hexc":
                self.assertNotIsInstance(call.args[0],ast.Constant,"Define UI swatches in foundations.py")
            self.assertNotEqual(name,"blf.load","Use the shared Blender font")
        for name in ("_button_motion","_action_atom","_button","_text_button"):
            node=next(n for n in tree.body if getattr(n,"name",None)==name)
            keys=[n for n in ast.walk(node) if isinstance(n,ast.Compare) and
                  any(isinstance(v,ast.Name) and v.id=="key" for v in ast.walk(n)) and
                  any(isinstance(v,ast.Constant) and isinstance(v.value,str) for v in ast.walk(n))]
            self.assertFalse(keys,f"Hosts select feedback profiles for {name}")

    def test_grid(self):
        d = vars(foundations)
        self.assertIn("foundations.py", RUNTIME)
        self.assertEqual(d["CONTENT_WIDTH"], 320)
        self.assertEqual(d["PANEL_RADIUS"], d["ACTION_RADIUS"] + d["HEADER_INSET"])
        for role in ("ACTION", "BUTTON", "FIELD", "NUMBER"):
            self.assertEqual(d[role + "_HEIGHT"], 2 * d[role + "_RADIUS"])
        self.assertEqual(d["NOTICE_BADGE_RATIO"] * d["NOTICE_HEIGHT"], 40)
        # Native drag conversion is pinned by M02. Catch any drift in its width.
        tree = ast.parse((ROOT / "panel.py").read_text(encoding="utf-8"))
        ununit = next(n for n in tree.body if getattr(n, "name", "") == "_ununit")
        drag, = [n for n in ast.walk(ununit) if isinstance(n, ast.Call)
                 and ast.unparse(n.func) == "native.drag"]
        self.assertEqual(ast.literal_eval(drag.args[3]), d["SLIDER_WIDTH"])

    def test_palette(self):
        self.assertEqual(foundations.FILLED, (110/255, 82/255, 237/255, 1.))
        # Thumbnail backgrounds use the linear equivalent of the display panel.
        self.assertEqual(foundations.THUMB_LINEAR[3], 1.)
        for display, linear in zip(foundations.PANEL[:3], foundations.THUMB_LINEAR[:3], strict=True):
            self.assertAlmostEqual(1.055 * linear ** (1 / 2.4) - .055, display)

    def test_switch(self):
        m = vars(motion)
        frames = {}
        for phase in ("GRAB", "RELEASE"):
            kick = m["SWITCH_" + phase + "_KICK"]
            held = int(phase == "GRAB")
            capture = m["CAPTURE" if held else "CAPTURE_RELEASE"]
            samples = []
            for i in range(73):
                t = i / 120
                pressure = max(-.18, min(1.15, motion.solve(1-held, 0, held, *capture, t)[0]))
                impulse = max(-1.2, min(1.2, motion.solve(0, kick, 0, *m["SWITCH_IMPULSE"], t)[0]))
                samples.append([round(v, 5) for v in motion.switch_shape(1, 0, pressure, impulse)])
            frames[phase] = samples
        self.assertEqual(frames["GRAB"][0], [34, 18, 12, 12])
        self.assertEqual(m["SWITCH_TRAVEL"], 16)
        self.assertEqual((m["SWITCH_GRAB_KICK"], m["SWITCH_RELEASE_KICK"]), (38, 52))
        self.assertEqual(m["SWITCH_IMPULSE"], (28, .38))
        self.assertGreater(max(x[0] for x in frames["RELEASE"]), 34)
        for actual, expected in zip(frames["RELEASE"][-1], frames["GRAB"][0]):
            self.assertAlmostEqual(actual, expected, delta=.06)


if __name__ == "__main__":
    unittest.main()
