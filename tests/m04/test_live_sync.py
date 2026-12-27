"""Exercise Photoshop dispatch without importing Blender or launching a process."""
import ast
from contextlib import redirect_stdout
from io import StringIO
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import photoshop


def load(filename, names, **env):
    source = ROOT / filename
    body = [node for node in ast.parse(source.read_text(encoding="utf-8")).body
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in names]
    exec(compile(ast.Module(body=body, type_ignores=[]), str(source), "exec"), env)
    return NS(**env)


class LiveSync(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bpy = NS(types=NS(Operator=object), ops=Mock(), app=NS(handlers=NS(persistent=lambda f:f)),
                     path=NS(basename=os.path.basename), data=NS(filepath="example.blend"))
        cls.photoshop = Mock()
        cls.launch = Mock()
        cls.ops = load("ops.py", {"_launch_script", "_prepare_masks", "_render_stem",
                                  "update_photoshop", "CCB_OT_update", "CCB_OT_append",
                                  "CCB_OT_masks", "CCB_OT_send_graded", "CCB_OT_ps_tag", "CCB_OT_ps_export"},
                       os=os, time=time, sys=NS(platform="win32"), no_render=Mock(return_value=False),
                       bpy=cls.bpy, photoshop=cls.photoshop, run_in_photoshop=cls.launch,
                       GROUP_NAME="Blender Colors", MASK_GROUP="Blender Masks", out_dir=lambda _: "shared",
                       _photoshop_dir=lambda _: "shared/Photoshop", _photoshop_inputs=Mock(),
                       script_items=lambda s:list(s.items), _call=lambda *_:{"FINISHED"},
                       _png_size=lambda _: (5, 6), graded_image=object, _save_render=Mock(),
                       colorspace=NS(icc_profile=lambda _:"sRGB", ICC_FOR_DISPLAY={"sRGB":"sRGB"}),
                       _beauty_file=lambda *_:"beauty.png", _beauty_name=lambda _:"Render")
        cls.props = load("props.py", {"_live_update", "_live_target_changed", "_clear_live_updates",
                                     "_cancel_live_update"}, bpy=cls.bpy,
                         _live_updates={}, muted=False, __package__="sync_fixture")

    def setUp(self):
        def scene(uid, name, live):
            settings = NS(psd_path=name+".psd", items=[name], live=live, opacity=100.,
                          export_format="PNG", color_mode="sRGB")
            settings.id_data = NS(session_uid=uid, crypto_color=settings)
            return settings.id_data
        self.a, self.b = scene(1, "A", True), scene(2, "B", False)
        self.bpy.data.scenes = [self.a, self.b]
        self.bpy.context = NS(scene=self.a)
        self.jobs = []
        self.bpy.app.timers = NS(register=lambda f, first_interval:self.jobs.append(f),
                                 is_registered=self.jobs.__contains__, unregister=self.jobs.remove)
        self.photoshop.reset_mock()
        self.launch.reset_mock(side_effect=True)
        self.props._live_updates.clear()
        fixture = patch.dict(sys.modules, sync_fixture=NS(ops=self.ops))
        fixture.start()
        self.addCleanup(fixture.stop)

    def manual(self, cls):
        command = cls()
        command.report = Mock()
        self.report = command.report
        return command.execute(self.bpy.context)

    def queue(self, scene):
        self.props._live_update(NS(id_data=scene), self.bpy.context)

    def test_owner_survives_context_switch_and_coalesces_latest_items(self):
        self.queue(self.a)
        self.bpy.context.scene = self.b
        self.a.crypto_color.items.append("new")
        self.queue(self.a)
        self.assertEqual(len(self.jobs), 1)
        self.jobs.pop()()
        self.assertEqual(self.photoshop.update_script.call_args.args[1],
                         {"psd":"A.psd", "group":"Blender Colors", "items":["A","new"]})

    def test_two_scenes_have_separate_jobs_and_scripts_in_shared_folder(self):
        self.b.crypto_color.live = True
        for scene in (self.a, self.b):
            self.bpy.context.scene = scene
            self.queue(scene)
        self.assertEqual(len(self.jobs), 2)
        for fire in self.jobs:fire()
        sent = [call.args for call in self.photoshop.update_script.call_args_list]
        self.assertEqual([data["psd"] for _,data in sent], ["A.psd","B.psd"])
        self.assertNotEqual(sent[0][0], sent[1][0])

    def test_reverting_path_or_live_cannot_revive_cancelled_callbacks(self):
        settings = self.a.crypto_color
        for attr, value in (("live",False), ("psd_path","other.psd")):
            self.queue(self.a)
            stale, = self.jobs
            original = getattr(settings,attr)
            setattr(settings,attr,value)
            self.props._live_target_changed(settings,None)
            self.assertFalse(self.jobs)
            setattr(settings,attr,original)
            self.queue(self.a)
            stale()
            self.photoshop.update_script.assert_not_called()
            self.props._clear_live_updates()
            self.assertFalse(self.jobs)
            self.assertFalse(self.props._live_updates)

    def test_fire_rechecks_scene_path_and_live_even_without_update_callback(self):
        for change in (dict(psd_path="new.psd"),dict(live=False),{}):
            self.a.crypto_color.psd_path, self.a.crypto_color.live = "A.psd", True
            self.queue(self.a)
            vars(self.a.crypto_color).update(change)
            if not change:self.bpy.data.scenes.remove(self.a)
            self.jobs.pop()()
            self.assertFalse(self.props._live_updates)
            self.launch.assert_not_called()

    def test_registration_failure_does_not_leave_phantom_job(self):
        with patch.object(self.bpy.app.timers,"register",side_effect=RuntimeError("busy")):
            with self.assertRaisesRegex(RuntimeError,"busy"):
                self.queue(self.a)
        self.assertFalse(self.props._live_updates)
        self.queue(self.a)
        self.assertEqual(len(self.jobs),1)

    def test_failure_does_not_block_retry_or_manual_command(self):
        self.launch.side_effect = RuntimeError("no bridge")
        self.queue(self.a)
        with redirect_stdout(StringIO()) as log:self.jobs.pop()()
        self.assertIn("no bridge",log.getvalue())
        self.assertFalse(self.props._live_updates)
        self.queue(self.a)
        self.assertEqual(len(self.jobs),1)
        self.launch.side_effect = None
        self.bpy.context.scene = self.b
        self.assertEqual(self.manual(self.ops.CCB_OT_update),{"FINISHED"})
        self.assertEqual(self.photoshop.update_script.call_args.args[1]["psd"],"B.psd")
        self.assertEqual(Path(self.launch.call_args.args[1]).name,"update.jsx")
        self.b.crypto_color.psd_path = ""
        self.assertEqual(self.manual(self.ops.CCB_OT_update),{"CANCELLED"})
        self.report.assert_called_once_with({"WARNING"},"Send the render to Photoshop first")

    def test_mac_graded_waits_for_photoshop_and_reports_missing_inputs(self):
        op = self.ops.CCB_OT_send_graded
        with patch.object(self.ops.sys, "platform", "darwin"):
            with patch.dict(op.execute.__globals__, no_render=lambda _: True):
                self.assertEqual(self.manual(op), {"CANCELLED"})
                self.report.assert_called_once_with({"ERROR"}, "Render first (F12)")
            with patch.dict(op.execute.__globals__, _photoshop_inputs=Mock(side_effect=FileNotFoundError())):
                self.assertEqual(self.manual(op), {"CANCELLED"})
                self.report.assert_called_once_with({"ERROR"}, "Press F12 to refresh the masks.")
            self.launch.assert_not_called()
            self.assertEqual(self.manual(op), {"FINISHED"})
            self.launch.assert_called_once()
            self.report.assert_not_called()

    def test_mac_foreign_working_paths(self):
        ops = load("ops.py", {"working_path"}, sys=NS(platform="darwin"), re=re)
        for folder in (r"C:\Users\Artist", "D:/Render", r"\\Server\Render"):
            settings = NS(out_dir=folder)
            self.assertEqual(ops.working_path(settings), "//CryptoFiner/")
            self.assertEqual(settings.out_dir, folder)
        for folder in ("//custom", "/Volumes/Art/Render"):
            self.assertEqual(ops.working_path(NS(out_dir=folder)), folder)

    def test_mac_passes_path_as_data_and_executes_utf8_text(self):
        filename = '/Users/test/слои "demo".jsx'
        tool, flag, script, arg = photoshop._mac_command(filename, "")
        self.assertEqual((tool, flag, arg), ("/usr/bin/osascript", "-e", filename))
        self.assertNotIn(filename, script)
        self.assertIn("read jsxFile as «class utf8»", script)
        self.assertIn('tell application id "com.adobe.Photoshop" to do javascript jsxText', script)

    def test_six_manual_commands_keep_action_reports_and_errors(self):
        cases = (("append","new render","Sent the render and new masks to Photoshop"),
                 ("masks","masks","Sent 1 masks to Photoshop"),
                 ("send_graded","graded image","Sent to Photoshop"),
                 ("update","color update",None), ("ps_tag","document profile",None),
                 ("ps_export","sRGB export",None))
        for name,action,message in cases:
            command = getattr(self.ops,"CCB_OT_"+name)
            with self.subTest(name=name):
                self.launch.side_effect = None
                self.assertEqual(self.manual(command),{"FINISHED"})
                self.assertEqual(self.launch.call_args.args[2],action)
                if message:self.report.assert_called_once_with({"INFO"},message)
                else:self.report.assert_not_called()
                self.launch.side_effect = RuntimeError("unavailable")
                self.assertEqual(self.manual(command),{"CANCELLED"})
                self.report.assert_called_once_with({"ERROR"},"Failed to start Photoshop: unavailable")

    @unittest.skipUnless(shutil.which("node"), "The ExtendScript mock requires Node.js")
    def test_pixel_scripts_restore_settings_on_errors_and_close_only_temporary_source(self):
        js = r"""
const vm = require("vm"), assert = require("assert");
const scripts = JSON.parse(require("fs").readFileSync(0, "utf8"));
const File = function(name) { this.fsName = name; this.exists = true; };
const app = {displayDialogs:"normal", preferences:{rulerUnits:"inches"}, documents:[],
             open() { throw {line:17, toString:()=>"cancelled"}; }};
const ctx = {app, File, DATA:{psd:"test.psd", beauty:"test.png", group:"group", aces:false},
             DialogModes:{NO:"off"}, Units:{PIXELS:"pixels"}, SaveOptions:{DONOTSAVECHANGES:"discard"}};
const run = body => {
    const result = vm.runInNewContext(scripts.common.replace(/^#target.*$/m,"") + body, ctx);
    assert.equal(app.displayDialogs,"normal");
    assert.equal(app.preferences.rulerUnits,"inches");
    return result;
};
for (const body of [scripts.build,scripts.append,scripts.masks,scripts.update])
    assert.equal(run(body),"ERROR: cancelled (line 17)");
let closed = 0;
const unit = n => ({as:()=>n});
const doc = {fullName:new File("test.psd"), layerSets:[{name:"group"}], artLayers:[],
             width:unit(7), height:unit(6)};
app.documents = [doc];
app.open = () => ({width:unit(5),height:unit(6),close(mode){assert.equal(mode,"discard");closed++;}});
assert(run(scripts.append).startsWith("ERROR: Render 5"));
assert.equal(closed,1);
"""
        scripts = {name.lower():getattr(photoshop,"JSX_"+name)
                   for name in ("COMMON","BUILD","APPEND","MASKS","UPDATE")}
        result = subprocess.run(["node","-e",js],input=json.dumps(scripts),text=True,capture_output=True)
        self.assertEqual(result.returncode,0,result.stderr)
