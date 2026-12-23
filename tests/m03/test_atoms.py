"""Paint invariants for the Ultra System switch and grip atoms."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import motion


def atom_trace():
    """Sample actual atom geometry with the portable gesture backend at 120 Hz."""
    runtime = motion.Runtime(None, lambda _: None, lambda: 1 + frame / 120)
    gesture = motion.Gesture(runtime, SimpleNamespace(lib=None))
    key = ("compare_magnet",)
    grip = ("gpick", 0)
    frames = []
    travel = motion.SWITCH_TRAVEL
    for frame in range(193):
        runtime.begin()
        held = 36 <= frame < 110
        hovered = 12 <= frame < 140
        dx = min(1., max(0., (frame-48)/25)) * travel
        dx += min(1., max(0., (frame-73)/16)) * 32
        if frame == 36:
            gesture.grab(key, 0., 0., 1., [])
            runtime.kick(key, motion.SWITCH_GRAB_KICK, motion.SWITCH_IMPULSE)
            runtime.kick(grip, 42.)
        elif frame == 110:
            gesture.sample(key, dx, 0., release=True)
            runtime.kick(key, motion.SWITCH_RELEASE_KICK, motion.SWITCH_IMPULSE)
        target = min(1., dx/travel)
        if held and frame > 48:
            gesture.sample(key, dx, 0.)
            gesture.resist(dx-target*travel)
            gesture.edge_x = 2*target-1
        gesture.update()
        pose = runtime.switch_pose(1, key, 1., 0., 0., target, hovered, held,
                                   held and dx > motion.SWITCH_DRAG_THRESHOLD, gesture)
        feedback = runtime.button(1, grip, hovered, False, motion.Button.COMPARE_GRIP)
        radii = motion.compare_radii(1., *feedback, runtime.capture(1, grip, held))
        frames.append([round(v, 5) for v in (*pose, *radii)])
        runtime.finish(True)
    return frames


class AtomMotion(unittest.TestCase):
    def test_press_and_overgrip(self):
        frames = atom_trace()
        self.assertEqual(frames[0], [0, 0, 0, 34, 18, 3, 3, 12, 12, 11, 11])
        for t, x, y, w, h, kx, ky, kw, kh, rx, ry in frames:
            self.assertTrue(0 <= t <= 1)
            self.assertGreaterEqual(kx - x, 2.99998)
            self.assertGreaterEqual(x + w - kx - kw, 2.99998)
            self.assertAlmostEqual(ky + kh / 2, y + h / 2, delta=.00002)
            self.assertGreater(min(kw, kh, rx, ry), 0)
        self.assertGreater(frames[109][3], frames[73][3])
        self.assertAlmostEqual(frames[109][0], 1)
        self.assertGreater(frames[109][9], frames[30][9])
        self.assertGreater(frames[114][7], frames[114][8] * 1.35)
        self.assertLess(frames[128][7], frames[128][8])
        for actual, expected in zip(frames[-1], [1, 0, 0, 34, 18, 19, 3, 12, 12, 11, 11]):
            self.assertAlmostEqual(actual, expected, delta=.03)

    def test_regrab_preserves_shape_and_changes_velocity(self):
        now = 1.
        anim = motion.Runtime(None, lambda _: None, lambda: now)
        key = ("compare_magnet",)
        def pose(held):
            return anim.switch_pose(1, key, 1., 0., 0., float(held), True, held, False, None)
        pose(False)
        anim.kick(key, motion.SWITCH_GRAB_KICK, motion.SWITCH_IMPULSE)
        pose(True)
        now += .08
        anim.kick(key, motion.SWITCH_RELEASE_KICK, motion.SWITCH_IMPULSE)
        pose(False)
        now += .055
        before = pose(False)
        speed = anim.bubbles[key].v
        anim.kick(key, motion.SWITCH_GRAB_KICK, motion.SWITCH_IMPULSE)
        self.assertEqual(before, pose(True))
        self.assertGreater(anim.bubbles[key].v, speed)


if __name__ == "__main__":
    unittest.main()
