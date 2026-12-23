"""Generation, layer identity and mask guards on a prepared replay."""
import ast
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
import numpy as np


class Handoff(unittest.TestCase):
    def setUp(self):
        src=Path(__file__).resolve().parents[2]/"drag_preview.py"
        tree=ast.parse(src.read_text(encoding="utf8"))
        tree.body=[n for n in tree.body if isinstance(n,ast.FunctionDef)
                   and n.name in {"_handoff","is_global_adjustment"}]
        self.fill=NS(paint="GRADIENT",kind="LINEAR",enabled=True,mode="NORMAL",as_pointer=lambda:123)
        item=NS(name="red",enabled=True,layers=[self.fill],stack_mode="PASS",
                stack_opacity=100,bbox=(0.,0.,.5,.5))
        self.scene=NS(crypto_color=NS(items=[item]))
        self.path=("mask",0,"layer:0")
        self.key=((1,2,self.path,"fill",False,()),4,3)
        self.table=np.zeros((6,3,4),np.float32)
        self.state=dict(edit_key=(1,2,("picture",),"adjustment",False,()),raw_input=True,
                        metadata=self.table,mode_slots={123:1},raw_masks=[("red",(),())],
                        raw_previous_tex=object(),raw_revision=5,size=(4,3),offset=(0,0))
        self.env=dict(ops=NS(preview_masks={None:np.ones((3,4))}),_reuse=("same",self.state),
                      _signature=lambda scene:"same",grade=NS(_material_tint=lambda owner:None),
                      _line=lambda *args:(1,2,3,4),_ramp=lambda g:(),FILL_MODES={"NORMAL":0})
        exec(compile(tree,str(src),"exec"),self.env)

    def promote(self):
        return self.env["_handoff"](self.scene,self.key,self.fill,None,True)

    def test_mask_attached_only_to_live_operation(self):
        prediction=self.state["raw_previous_tex"]
        state=self.promote()
        self.assertIs(state["raw_previous_tex"],prediction)
        self.assertEqual(state["metadata"][5,1,2],1)
        self.assertFalse(self.table.any())
        self.assertEqual(state["raw_revision"],6)
        self.assertTrue(state["carry"])
        self.key=((1,2,("mask",0,"layer:1"),"fill",False,()),5,4)
        self.assertIsNone(self.promote())

    def test_invalidated_inputs_do_not_mutate_baseline(self):
        for key,value in (("raw_masks",[]),("edit_key",(1,99,("picture",),"adjustment",False,())),
                          ("size",(3,4)),("curve_override",object()),("mode_slots",{})):
            old=self.state.get(key)
            self.state[key]=value
            self.assertIsNone(self.promote(),key)
            self.state[key]=old
        self.env["_signature"]=lambda scene:"changed"
        self.assertIsNone(self.promote())
        self.assertNotIn("live_fill",self.state)
        self.assertIs(self.state["metadata"],self.table)
