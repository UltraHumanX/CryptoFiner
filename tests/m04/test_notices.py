"""M04 copy and atlas contracts."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import icons
import notices


class Notices(unittest.TestCase):
    def test_cards(self):
        for title, hint, glyph, action in (*notices.EVENTS.values(), *notices.MESSAGES.values()):
            with self.subTest(title=title):
                self.assertTrue(title and hint)
                self.assertIn(glyph, icons.INDEX)
                if action:
                    self.assertEqual(len(notices.ACTIONS[action].split()), 1)

    def test_dynamic_content(self):
        for message, detail, code in (("Selection copied", "Cube", "A03"),
                                      ("Image saved", "Preview.png", "A05"),
                                      ("Missing render passes", "Material · UV", None)):
            self.assertEqual(notices.present(message, detail, False, None, code)[1], detail)
        self.assertEqual(notices.present("No active camera", "", True, None, "")[3], "camera")

    def test_render_and_input(self):
        self.assertEqual(notices.RENDER, ("Color Changes While Rendering",
                                          "They’ll look right again when it’s done."))
        self.assertIn("255", notices.validation("Enter 0 to 255")[1])
        self.assertIn("#FF536C", notices.validation("Enter six HEX digits")[1])
