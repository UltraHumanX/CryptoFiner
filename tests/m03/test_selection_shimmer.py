"""V8-06. Run directly in factory GUI Blender for the additional GLSL fixtures."""
import importlib
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import motion


class SelectionTiming(unittest.TestCase):
    def test_clock_and_profile(self):
        for fps in (24, 30, 60, 120, 144):
            now = 4.
            deadlines = []
            runtime = motion.Runtime(None, deadlines.append, lambda: now)
            start = runtime.sweep()
            self.assertEqual(deadlines, [4.5])
            poses = []
            for i in range(fps // 2 + 1):
                now = start + i / fps
                poses.append(motion.selection_pose(runtime.sweep_phase(start)))
            self.assertEqual(poses[0][2], 0.)
            self.assertEqual(poses[-1][2], 0.)
            self.assertTrue(all(a[0] < b[0] for a, b in zip(poses, poses[1:])))
            self.assertLess(poses[1][0]-poses[0][0],
                            poses[len(poses)//2][0]-poses[len(poses)//2-1][0])
            self.assertLess(poses[0][1], max(p[1] for p in poses))
            self.assertLessEqual(max(p[2] for p in poses), .155)
        self.assertAlmostEqual(motion.selection_pose(.5)[0], .5)
        self.assertEqual(motion.copy_shimmer(.69, 0., None), (-.46, 1.))

    def test_interruption_and_generation(self):
        sweeps = ()
        for i in range(100):
            sweeps = motion.selection_start(sweeps, i//2, str(i//2), i*.01, 7)
            self.assertLessEqual(len(sweeps), 2)
            self.assertIsNone(sweeps[-1].interrupted)
            if i:
                self.assertLessEqual(sweeps[0].interrupted, sweeps[-1].start)
                self.assertLess(sweeps[-1].start-sweeps[0].interrupted, motion.SELECTION_FADE)
        self.assertEqual(len(motion.selection_start(sweeps, 0, "a", 1., 8)), 1)
        self.assertEqual(len(motion.selection_start(sweeps, 0, "a", 2., 7)), 1)
        opacity = [motion.selection_pose(.5, t*motion.SELECTION_FADE)[2]
                   for t in (0., .25, .5, .75, 1.)]
        self.assertTrue(all(a > b for a, b in zip(opacity, opacity[1:])))
        self.assertEqual(opacity[-1], 0.)

    def test_burst_keeps_visible_pass_without_extending_it(self):
        a = motion.selection_start((), 0, "A", 0., 7)
        ab = motion.selection_start(a, 1, "B", .25, 7)
        ac = motion.selection_start(ab, 2, "C", .27, 7)
        self.assertEqual(ac[0], ab[0])
        self.assertEqual(ac[0].interrupted, .25)
        self.assertEqual(ac[1].name, "C")
        cd = motion.selection_start(ac, 3, "D", .36, 7)
        self.assertEqual(cd[0].name, "C")
        self.assertEqual(cd[0].interrupted, .36)


def blender_fixtures():
    import bpy
    import gpu
    import numpy as np

    assert bpy.app.factory_startup and not bpy.app.background
    sys.path.insert(0, str(ROOT.parent))
    panel = importlib.import_module(ROOT.name + ".panel")
    size = 129
    owners = np.ones((size, size), np.uint8)
    owners[:, :8] = 2
    roi = np.ones((70, 103), np.float32)
    roi[10:20] = .25
    roi[30:40] = 0.
    original = roi.copy()
    masks = {"obj": (roi, (slice(4, 74), slice(12, 115)))}
    canvas = SimpleNamespace(width=size, height=size, u=1.)
    context = SimpleNamespace(scene=None, region=None)
    settings = SimpleNamespace(items=[SimpleNamespace(name="obj", bbox=(0., 0., 1., 1.))])
    target = gpu.types.GPUOffScreen(size, size, format="RGBA32F")
    try:
        with target.bind(), patch.object(panel, "_gpu", {}), \
                patch.object(panel, "_frame_on_screen", return_value=(0, 0, size, size)), \
                patch.multiple(panel.ops, owners_of=lambda _: owners, mask_map=owners, mask_map_version=1,
                               mask_owners=["obj", "other"], preview_masks=masks):
            frame = gpu.state.active_framebuffer_get()

            def draw(rgb, age=.5):
                frame.clear(color=(*rgb, 1.))
                panel._paint_mask(canvas, context, settings, (0, 0., 0.), 0.,
                                  motion.selection_pose(age))
                return np.array(frame.read_color(0, 0, size, size, 4, 0, "FLOAT"))[..., :3]

            black = draw((0.,)*3)
            assert not black[:55].any() and not black[125:].any()
            assert not black[:, :12].any() and not black[:, 115:].any()
            assert not black[85:95].any()
            assert .12 < black[64, 64, 2] < .156
            for level in (.45, 1., 2.):
                result = draw((level,)*3)
                delta = (result[64, 64]-level) @ np.array([.2126, .7152, .0722])
                assert delta > .025 if level < .5 else delta < -.03, delta
            match = draw((.75, .69, 1.))[64] - (.75, .69, 1.)
            assert match[44, 0] < -.015 and match[84, 0] > .012
            assert not draw((0.,)*3, 0.).any() and not draw((0.,)*3, 1.).any()
            masks.clear()
            fallback = draw((0.,)*3)
            assert not fallback[:, :8].any()
            np.testing.assert_allclose(black[110, 44], fallback[110, 44]*.25, atol=1e-5)
            np.testing.assert_array_equal(original, roi)
            assert fallback[64, 32, 2] > fallback[64, 96, 2]
            for count, dtype in ((256, np.uint16), (65537, np.uint32)):
                owners = owners.astype(dtype)
                owners[:, 8:] = count
                owners[:, :8] = count - 65536 if count > 65536 else 255
                panel.ops.mask_map = owners
                panel.ops.mask_owners = ["other"]*(count-1) + ["obj"]
                panel.ops.mask_map_version += 1
                np.testing.assert_array_equal(draw((0.,)*3), fallback)
            print("M03 SELECTION SHIMMER GLSL PASS", flush=True)
    finally:
        target.free()
    bpy.app.timers.register(lambda: bpy.ops.wm.quit_blender() and None, first_interval=.2)


if __name__ == "__main__":
    if "bpy" in sys.modules:
        blender_fixtures()
    else:
        unittest.main()
