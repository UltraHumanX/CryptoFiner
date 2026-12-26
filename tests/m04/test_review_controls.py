"""Interaction contracts for temporary views, control help and menu focus."""
import ast
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock


ROOT=Path(__file__).resolve().parents[2]


class ReviewControls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source=(ROOT/"panel.py").read_text(encoding="utf-8")
        selected={"CCB_OT_inspect","CCB_OT_image_key","CCB_OT_enter_hex","CCB_OT_add_swatch",
                  "_wheel_active","_image_key","_preset_confirmation",
                  "_selection_mask_path","_tag","_message_text","_notice_lines","_light_tip","_tip_tick","_line_opacity","_reveal"}
        nodes=[n for n in ast.parse(source).body if getattr(n,"name",None) in selected]
        cls.code=compile(ast.Module(nodes,[]),"panel.py","exec")

    def setUp(self):
        self.ui=NS(box=(0,0,320,480),inspecting=False,press=None,entry=None,pick=None,
                   size_hidden=False, sheet=None,region=3,scroll_position=None)
        self.ctx=NS(area=NS(type="IMAGE_EDITOR",tag_redraw=Mock()),
                    region=NS(type="WINDOW",as_pointer=lambda:3),window_manager=Mock())
        self.env=dict(ui=self.ui,_views={3:self.ui},_redraw=Mock(),_dispatch=Mock(),
                      CCB_GGT_panel=NS(poll=lambda c:True),bpy=NS(types=NS(Operator=object),props=Mock()))
        exec(self.code,self.env)

    def test_inspection_is_region_local_and_never_steals_text(self):
        op=self.env["CCB_OT_inspect"]()
        for field in ("entry","pick","press","size_hidden","inspecting"):
            setattr(self.ui,field,True)
            self.assertFalse(op.poll(self.ctx),field)
            setattr(self.ui,field,None)
        self.ui.sheet=(("colorwheel",),"",[],{},None)
        self.assertTrue(op.poll(self.ctx))
        for key,value in (("H","RELEASE"),("ESC","PRESS"),("WINDOW_DEACTIVATE","NOTHING")):
            before=self.ui.sheet
            op.invoke(self.ctx,None)
            self.assertTrue(self.ui.inspecting)
            self.assertFalse(op.poll(self.ctx))
            self.assertEqual(op.modal(self.ctx,NS(type=key,value=value)),{"FINISHED"})
            self.assertFalse(self.ui.inspecting)
            self.assertIs(self.ui.sheet,before)
        op.invoke(self.ctx,None)
        self.ctx.region=None
        op.modal(self.ctx,NS(type="MOUSEMOVE",value="NOTHING"))
        self.assertFalse(self.ui.inspecting)

    def test_operator_shortcuts_use_the_shared_picker_and_hex_field(self):
        self.ctx.scene=NS(crypto_color=object())
        self.env.update(_here=Mock(),_wheel_open=Mock(),_act=Mock())
        add=self.env["CCB_OT_add_swatch"]()
        edit=self.env["CCB_OT_enter_hex"]()
        self.assertEqual(add.invoke(self.ctx,None),{"FINISHED"})
        self.env["_wheel_open"].assert_called_once_with(self.ctx.scene.crypto_color,("gpick",),None,adding=True)
        self.assertEqual(edit.invoke(self.ctx,None),{"CANCELLED"})
        self.ui.sheet=(("colorwheel","glarepick"),"Color",[],{},None)
        self.assertEqual(edit.invoke(self.ctx,None),{"FINISHED"})
        self.env["_act"].assert_called_once_with(self.ctx,("wheel_hex",))
        self.ctx.window_manager.invoke_props_dialog.assert_not_called()

    def test_keyboard_focus_scrolls_without_applying_until_enter(self):
        op=self.env["CCB_OT_image_key"]()
        for kind in ("image","choice","inspector_choice","addlayer","channel","looks"):
            self.ui.sheet=((kind,),"",[(i,str(i)) for i in range(18)],4,None)
            self.ui.image_cursor=None
            self.ui.sheet_scroll=0
            self.ui.sheet_scroll_max=14
            self.assertTrue(op.poll(self.ctx))
            for key,expected in (("END",17),("UP_ARROW",16),("HOME",0),("DOWN_ARROW",1)):
                self.env["_image_key"](self.ctx,key)
                self.assertEqual(self.ui.hover,("option",expected))
                self.assertTrue(self.ui.sheet_scroll<=expected<self.ui.sheet_scroll+4)
                self.env["_dispatch"].assert_not_called()
            self.env["_image_key"](self.ctx,"RET")
            self.env["_dispatch"].assert_called_once_with(self.ctx,1)
            self.env["_dispatch"].reset_mock()
        self.ui.preset_confirm=True
        self.assertFalse(op.poll(self.ctx))
        self.ui.sheet=(("colorwheel",),"",["HSV"],{},None)
        self.assertFalse(op.poll(self.ctx))

    def test_mask_hold_never_modifies_the_latch(self):
        path=("selection","CryptoObject","card",1,(.2,.3,.4))
        for saved in (None,path):
            self.ui.selection_mask=saved
            self.ui.press=("selection_show",*path[1:])
            self.assertEqual(self.env["_selection_mask_path"](),None if saved else path)
            self.ui.press=None
            self.assertIs(self.env["_selection_mask_path"](),saved)

    def test_delayed_help_sleeps_and_redraws_only_when_ready(self):
        self.env["time"]=NS(perf_counter=lambda:5.)
        self.ui.tip_due=5.5
        self.assertEqual(self.env["_tip_tick"](),.5)
        self.env["_redraw"].assert_not_called()
        self.ui.tip_due=4.
        self.assertIsNone(self.env["_tip_tick"]())
        self.env["_redraw"].assert_called_once()
        self.assertIsNone(self.ui.tip_due)

    def test_pass_help_includes_true_source_and_linear_gain(self):
        self.env["grade"]=NS(LIGHT_PASSES={"reflection":("Glossy Indirect","Glossy Color")})
        tip=self.env["_light_tip"](("slider","light","CryptoObject","card","light_reflection"))
        for value in ("Glossy Indirect","Glossy Color","0% off","100% original","200% double"):
            self.assertIn(value,tip)

    def test_hover_labels_wrap_and_fit_all_four_corners(self):
        self.env.update(design=NS(HEADER_INSET=16,PAD=20,WIDTH=360,TYPE_VALUE=13,
                                  TYPE_CAPTION=12,NOTICE_HEIGHT=64,BUTTON_HEIGHT=32,
                                  SETTING_INSET=3,BUTTON_RADIUS=16),NOTICE_DETAIL=4,
                        _width=lambda s,size:len(s)*size*.6, PANEL=1,EDGE=2,TEXT=3)
        for u in (.7,1.,1.25,2.):
            c=NS(width=450,height=500,alpha=.85,u=u,shape=Mock(),text=Mock(),
                 fit=lambda s,w,size:s[:int(w/(size*u*.6))])
            for point in ((0,0),(450,0),(0,500),(450,500)):
                self.env["_tag"](c,point,"Glossy Direct × Glossy Color · 100% original · 200% double",.8)
                x,y,w,h=c.shape.call_args.args[:4]
                self.assertTrue(x>=0 and y>=0 and x+w<=450 and y+h<=500)
                self.assertEqual(h,64*u)
                self.assertAlmostEqual(c.text.call_args.args[0]-x,20*u)
                self.assertAlmostEqual(c.text.call_args_list[-2].args[1]-c.text.call_args.args[1],21*u)
                self.assertEqual(c.alpha,.85)

    def test_scrolling_never_leaves_an_orphan_control(self):
        self.env.update(motion=NS(smooth_unit=lambda t:max(0.,min(1.,t))),design=NS(TEXT_FADE=8))
        opacity=self.env["_line_opacity"]
        for u in (.7,1.,1.25,2.):
            c=NS(u=u,clip=(20*u,100*u))
            self.assertEqual(opacity(c,22*u,14),0.)
            self.assertEqual(opacity(c,90*u,14),0.)
            self.assertEqual(opacity(c,52*u,14),1.)
            self.assertGreater(opacity(c,29*u,14),opacity(c,26*u,14))

    def test_notice_detail_reaches_full_opacity_before_disclosure_retires(self):
        self.env.update(motion=NS(smooth_unit=lambda t:max(0.,min(1.,t))),
                        design=NS(TEXT_FADE=8),gpu=NS(state=Mock()))
        self.env["gpu"].state.scissor_get.return_value=(0,0,640,480)
        reveal, opacity = self.env["_reveal"], self.env["_line_opacity"]
        for u in (.7,1.,1.25,2.):
            c=NS(u=u,width=640*u,alpha=1.,squeeze=0.,dry=False,clip=None)
            alphas=[]
            for frame in range(80,101):
                c.y=100*u
                c.ranges={"pass_notice":[frame/100,48*u]}
                for _ in reveal(c,"pass_notice"):
                    alphas.append(c.alpha*opacity(c,c.y-43*u,14))
                self.assertIsNone(c.clip)
            self.assertEqual(alphas,sorted(alphas))
            self.assertGreater(alphas[-2],.98)
            # A real viewport cut must still suppress the same line.
            c.y=100*u
            c.clip=(55*u,150*u)
            c.ranges={"pass_notice":[.999,48*u]}
            for _ in reveal(c,"pass_notice"):
                self.assertEqual(opacity(c,c.y-43*u,14),0.)


if __name__=="__main__":
    unittest.main()
