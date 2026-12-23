"""Check Viewer upload selection without a Blender GPU context."""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import numpy as np


class ViewerStorage(unittest.TestCase):
    def setUp(self):
        path=Path(__file__).resolve().parents[2]/"drag_preview.py"
        tree=ast.parse(path.read_text(encoding="utf8"))
        tree.body=[n for n in tree.body if isinstance(n,ast.FunctionDef)
                   and n.name in {"_fits_half","_viewer_texture","_upload"}]
        self.env=dict(np=np,_texture=Mock(),_stationary_atlas=Mock(),
                      gpu=SimpleNamespace(types=Mock()))
        exec(compile(tree,str(path),"exec"),self.env)

    def test_finite_half_patterns_and_inexact_tail(self):
        half=np.arange(65536,dtype=np.uint16).view(np.float16)
        data=half[np.isfinite(half)].astype(np.float32).reshape(-1,128,4)
        fits=self.env["_fits_half"]
        self.assertTrue(fits(data))
        for value in (2**-25,3*2**-25,2**-14-2**-25,1+2**-11,-65536,np.inf,np.nan):
            data[-1,-1,3]=value
            self.assertFalse(fits(data),value)

    def test_unsupported_texture_retries_in_full_precision(self):
        pixels=np.ones((1,1,4),np.float32)
        self.env["_texture"].side_effect=[RuntimeError("unsupported"),"full"]
        self.assertEqual(self.env["_viewer_texture"](pixels),"full")
        self.assertEqual(self.env["_texture"].call_args.args,(pixels,))

    def test_cold_drag_skips_scan_and_local_weights_survive(self):
        pixels=np.ones((2,3,4),np.float32)
        weight=np.array([[0,.1,.2],[.3,.4,1]],np.float32)
        state=dict(base=pixels,weight=weight,under=pixels,operations=pixels,
                   stationary=[],atlas_size=(1,1))
        self.env["_fits_half"]=Mock(side_effect=AssertionError("cold input scan"))
        self.env["_upload"](state,{},warm=False)
        calls=self.env["_texture"].call_args_list
        self.assertEqual(calls[0].args,(pixels,))
        self.assertIs(calls[1].args[0],weight)
        self.assertEqual(calls[1].args[1],"R32F")
