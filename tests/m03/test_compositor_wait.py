"""Exercise the real queue and settle timer with a deterministic job clock."""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


class CompositorWait(unittest.TestCase):
    def setUp(self):
        tree=ast.parse((Path(__file__).resolve().parents[2]/"grade.py").read_text(encoding="utf8"))
        names={"_free","_pump","_settle_tick","request","_composite_ended","busy"}
        tree.body=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names]
        self.scene=SimpleNamespace(name="Test",crypto_color=object())
        self.jobs=Mock(return_value=True)
        self.timer=Mock()
        self.state=dict(since=10.,running=True,waiting=None,due=0.,finished=0)
        self.now=14.
        app=SimpleNamespace(background=False,is_job_running=self.jobs,timers=SimpleNamespace(register=self.timer))
        data=SimpleNamespace(scenes={"Test":self.scene})
        self.env=dict(bpy=SimpleNamespace(app=app,data=data),_compositing=self.state,
                      persistent=lambda fn:fn,_warming=False,
                      STUCK=3.,time=SimpleNamespace(perf_counter=lambda:self.now),
                      _send=Mock(),_refresh=Mock(),_settle={"scene":"Test"},
                      tree_of=lambda _:SimpleNamespace(nodes={"Exposure":True}),
                      is_on=lambda _:True,PREFIX="",WAIT_FOR_START=.8)
        exec(compile(tree,"grade.py","exec"),self.env)

    def test_slow_job_defers_settle_without_dropping_it(self):
        self.assertEqual(self.env["_settle_tick"](),.05)
        self.jobs.assert_called_once_with("COMPOSITE")
        self.env["_refresh"].assert_not_called()
        self.assertEqual(self.env["_settle"]["scene"],"Test")
        self.state["running"]=False
        self.assertIsNone(self.env["_settle_tick"]())
        self.env["_refresh"].assert_called_once()
        self.assertIsNone(self.env["_settle"]["scene"])
        self.assertFalse(self.env["_free"]())

    def test_one_pending_edit_and_missing_completion_recovery(self):
        for i in range(60):
            self.env["request"](self.scene,("mask",i,"layer:0"))
        self.timer.assert_called_once()
        self.assertEqual(self.env["_pump"](),.005)
        self.env["_send"].assert_not_called()
        self.jobs.return_value=False
        self.assertIsNone(self.env["_pump"]())
        self.env["_send"].assert_called_once_with(self.scene,None)
        self.assertIsNone(self.state["waiting"])
        self.assertFalse(self.state["running"])
        self.assertEqual(self.state["finished"],1)

    def test_idle_poll_recovers_only_once_after_job_stops(self):
        self.env["_settle"]["scene"]=None
        self.assertTrue(self.env["busy"]())
        self.assertEqual(self.state["finished"],0)
        self.jobs.return_value=False
        self.assertFalse(self.env["busy"]())
        self.assertFalse(self.env["busy"]())
        self.assertEqual(self.state["finished"],1)

    def test_no_job_query_during_normal_frames(self):
        self.now=10.05
        self.assertFalse(self.env["_free"]())
        self.state["running"]=False
        self.assertTrue(self.env["_free"]())
        self.jobs.assert_not_called()
