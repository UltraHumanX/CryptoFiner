"""Strict live comparisons and their separate same-input controls."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from regression_summary import compare_fixed, load, summarize, ux_gallery
from run_regression import (BACKEND, new_folder, prune_reports, register_report,
                            report_folder, report_inventory, retire_manual_render, run_note, save, workspace)
from unittest.mock import patch


class RunNames(unittest.TestCase):
    def test_require_three_paired_revisions_even_if_setup_also_checked_a_crop(self):
        with tempfile.TemporaryDirectory() as folder, patch("builtins.print"):
            out = Path(folder)
            label = BACKEND + "-cache"
            save(out/"progress.json", dict(backend=BACKEND, cases=["cache"], controls=[],
                 errors={}, passed=[label, BACKEND+"-native", "bench", "m03", "m04"], skipped=[],
                 git="test", scene="scene", core_sha256="core",
                 builds={BACKEND:dict(bytes=1024, sha256="expected")}))
            values = {str(i):[1.] for i in range(11)}
            save(out/"bench.json", dict(ms=values, digests=values))
            for crops, expected in (([12,14,16,18], 0), ([12,14,16], 1), ([14,16,16], 1)):
                save(out/(label+".json"), dict(ok=True, board_mb=1, dll="expected",
                     cache_parity=[14,16,18], crop_parity=crops))
                self.assertEqual(summarize(out), expected, crops)

    def test_live_sync_is_background_and_its_report_rotates(self):
        with tempfile.TemporaryDirectory() as folder, patch("builtins.print"):
            out = Path(folder).resolve()
            label = BACKEND + "-live_sync"
            save(out/"progress.json", dict(backend=BACKEND, cases=["live_sync"], controls=[],
                 errors={}, passed=[label, BACKEND+"-native", "bench", "m03", "m04"], skipped=[],
                 git="test", scene="scene", core_sha256="core",
                 builds={BACKEND:dict(bytes=1024, sha256="expected")}))
            values = {str(i):[1.] for i in range(11)}
            save(out/"bench.json", dict(ms=values, digests=values))
            save(out/(label+".json"), dict(ok=True, board_mb=1))
            self.assertEqual(summarize(out), 0)
            (out/(label+".log")).touch()
            (out/"00 - Готово.txt").touch()
            self.assertIn(label+".json", report_inventory(out))
            save(out/(label+".json"), dict(ok=False))
            self.assertEqual(summarize(out), 1)
            save(out/(label+".json"), dict(ok=True, dll="unexpected"))
            self.assertEqual(summarize(out), 1)
            state = load(out/"progress.json")
            state["cases"] = ["tabs"]
            state["passed"][0] = BACKEND + "-tabs"
            save(out/"progress.json", state)
            for result, expected in (({}, 1), ({"dll":"unexpected"}, 1), ({"dll":"expected"}, 0)):
                save(out/(BACKEND+"-tabs.json"), dict(ok=True, **result))
                self.assertEqual(summarize(out), expected)

    def test_current_render_cleanup_preserves_user_files(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder).resolve()
            root = out / "Manual output"
            frame = root / "Current/Render-2026-12-26-12.13.14-CryptoFiner/render.exr"
            mask = root / "Current/masks/cf-2026-12-26-12.13.15-CryptoFiner/000_Card.png"
            for path in (frame, mask):
                path.parent.mkdir(parents=True)
                path.write_bytes(b"test")
            (root/"Previous").mkdir()
            save(out/"advanced.json", {"initial_render": {
                path.relative_to(root).as_posix(): [4, path.stat().st_mtime_ns] for path in (frame, mask)}})
            image = root/"Current/artwork.png"
            image.touch()
            retire_manual_render(out)
            self.assertTrue(image.exists() and frame.exists() and mask.exists())
            image.unlink()
            retire_manual_render(out)
            self.assertFalse(root.exists())

    def test_only_the_untouched_manual_render_expires(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder).resolve()
            root = out / "Manual output"
            mask = root / "masks/cf-2026-12-26-12.13.14-CryptoFiner/000_Card.png"
            mask.parent.mkdir(parents=True)
            mask.write_bytes(b"mask")
            save(out/"advanced.json", {"initial_render": {
                mask.relative_to(root).as_posix(): [4, mask.stat().st_mtime_ns]}})
            for name in ("Scene saved.txt", "My image.png"):
                (root/name).touch()
                retire_manual_render(out)
                self.assertTrue(mask.exists())
                (root/name).unlink()
            retire_manual_render(out)
            self.assertFalse(root.exists())
            mask.parent.mkdir(parents=True)
            mask.write_bytes(b"new render")
            retire_manual_render(out)
            self.assertEqual(mask.read_bytes(), b"new render")

    def test_rotate_only_untouched_finished_runs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            runs = [new_folder(root, f"2026-12-26 13.00.0{i} - 0.8.5 - Compare") for i in range(8)]
            for i, out in enumerate(runs):
                save(out/"progress.json", {"backend": BACKEND, "cases": ["compare"]})
                save(out/"summary.json", {"status": "PASS"})
                (out/("00 - Идёт проверка - не удалять.txt" if i == 2 else "00 - Готово.txt")).touch()
                if i == 3:
                    (out/"Manual output").mkdir()
                if i != 4:
                    register_report(out)
            (runs[0]/"summary.json").write_text("edited")
            (runs[1]/"my render.png").touch()
            prune_reports(root, 0)
            self.assertTrue(all(out.exists() for out in runs))
            prune_reports(root, 2)
            self.assertEqual([out.exists() for out in runs], [True]*5+[False,True,True])
            self.assertTrue((runs[1]/"my render.png").exists())

    def test_simultaneous_runs_get_readable_names_and_unique_directories(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            args = SimpleNamespace(advanced_ui=False,light_stress=False,cases=["ux"],out=root,
                                   scene=root/"original.blend")
            args.scene.write_bytes(b"test")
            with patch("run_regression.time.strftime", return_value="2026-12-26 13.14.15"):
                first,second = report_folder(args),report_folder(args)
            self.assertTrue(first.name.startswith("2026-12-26 13.14.15 - "))
            self.assertTrue(first.name.endswith(" - Interface review"))
            self.assertEqual(second.name,first.name+" - 02")
            args.work = new_folder(root,"Test 2026-12-26 13.14.15")
            run_note(first,args)
            self.assertTrue(any(first.glob("00*не удалять.txt")))
            with workspace(first,args) as (work,copy):
                self.assertEqual(copy.read_bytes(),args.scene.read_bytes())
            self.assertFalse(work.exists())
            run_note(first,args,0)
            self.assertEqual([p.name for p in first.iterdir()],["00 - Готово.txt"])
            self.assertTrue(second.is_dir())

    def test_manual_changes_survive_close(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            args = SimpleNamespace(advanced_ui=True,light_stress=False,cases=["advanced"],
                                   scene=root/"original.blend",out=root,work=new_folder(root,"Manual"))
            args.scene.write_bytes(b"original")
            out=report_folder(args)
            run_note(out,args)
            with workspace(out,args) as (work,copy):
                copy.write_bytes(b"user edits")
            run_note(out,args,0)
            self.assertTrue((out/"00 - Проверьте рабочие файлы.txt").is_file())
            self.assertEqual(copy.read_bytes(),b"user edits")
            self.assertEqual(args.scene.read_bytes(),b"original")


class ReplayChecks(unittest.TestCase):
    def test_control_success_keeps_live_failure(self):
        initial = dict(output_pixels=["a","b"], export_control=dict(pixels=["a","b"], viewer_changed=0))
        repeat = dict(output_pixels=["c","d"], export_control=dict(pixels=["a","b"], viewer_changed=10))
        summary = dict(errors={"repeat-export":"Live pixels differ"})
        compare_fixed("uv", initial, repeat, summary, [])
        self.assertEqual(list(summary["errors"]), ["repeat-export"])
        self.assertEqual(summary["fixed_controls"]["uv"]["viewer_changed"], [10])
        initial["export_control"]["pixels"][0]="bad"
        compare_fixed("uv", initial, repeat, summary, [])
        self.assertIn("fixed-uv", summary["errors"])

    def test_layer_controls_require_all_frames_and_both_matches(self):
        rows = [dict(paint="IMAGE", count=i, viewer_changed=0, under_changed=0,
                     pixels=[str(i),"b"]) for i in range(5)]
        initial = dict(layers=rows, layer_controls=deepcopy(rows))
        repeat = deepcopy(initial)
        summary = dict(errors={})
        compare_fixed("layers", initial, repeat, summary, [])
        self.assertFalse(summary["errors"])
        repeat["layer_controls"][0]["pixels"][1]="bad"
        compare_fixed("layers", initial, repeat, summary, [])
        self.assertIn("fixed-layers",summary["errors"])
        repeat["layer_controls"].pop()
        with self.assertRaises(ValueError):
            compare_fixed("layers", initial, repeat, summary, [])

    def test_gallery_requires_local_captures(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            name = "test.01-controls.png"
            (path/name).touch()
            ux_gallery(path,[name])
            self.assertIn(f'href="{name}"',(path/"ux.html").read_text(encoding="utf8"))
            for other in ("missing.png","../"+name,"wrong.txt"):
                with self.assertRaises(ValueError):
                    ux_gallery(path,[other])


if __name__ == "__main__":
    unittest.main()
