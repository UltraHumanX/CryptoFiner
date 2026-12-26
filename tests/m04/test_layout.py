"""M04 controls and image picker without a Blender or GPU dependency."""
import ast
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock


ROOT = Path(__file__).resolve().parents[2]


def panel_namespace():
    source = (ROOT / "panel.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    functions = {"_act", "_reset_section", "_open_image_picker", "_release_image_choices", "_picker_image",
                 "_image_key", "_start_image_previews", "_picture_tab", "_gap", "_footer","_reveal",
                 "_add_button", "_changed", "_is_set", "_frame_lighting"}
    start = source.index("LIGHT_SLIDERS =")
    end = source.index("def _changed(", start)
    env = {}
    exec(source[start:end], env)
    body = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in functions]
    exec(compile(ast.Module(body, []), "panel.py", "exec"), env)
    return env


class LayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p = panel_namespace()

    def setUp(self):
        self.ui = NS(clip=True, clip_codes=object(), tab="mask", adjustments=True, wipe=None,
                     anim=NS(now=lambda: 0.), scroll_position=None, inspector=None)
        self.settings = NS(index=0, items=[], layers=[], compare=False, glare=False,
                           grad1=NS(enabled=False), grad2=NS(enabled=False), opacity=45.,
                           layer="OBJECT", grade_view="VIEW", min_pixels=5, out_dir="/tmp")
        self.context = NS(scene=NS(crypto_color=self.settings, ccb_preview=NS(image=None, stops=[])),
                          area=NS(tag_redraw=Mock()))
        self.settings.id_data=self.context.scene
        self.context.scene.render=NS(engine="CYCLES")
        self.settings.light_pass=False
        self.p.update(ui=self.ui, _owner=lambda st, path: st, _undo_step=Mock(),
                      _close_inspector=Mock(), grade=NS(request=Mock(), curve_node=lambda _: None),
                      _compare_magnet=lambda _: True, _scale_percent=lambda _: 100,
                      DEFAULT_SCALE=100, _set_scale=Mock(), _changed=lambda obj, keys: "opacity" in keys)

    def test_offset_keeps_precision_and_global_scope(self):
        groups = self.p["SECTION_SLIDERS"]
        offset, = [s for s in groups["light"] if s[0]=="g_offset"]
        self.assertEqual(offset[2:], (-.2, .2, "%+.3f"))
        self.assertNotIn(offset, self.p["ADJUSTMENT_SPECS"])
        self.assertNotIn(offset, groups["levels"])
        self.assertNotIn("offset", [s[0] for s in groups["mask_tune"]])
        self.assertIn("g_gamma", [s[0] for s in groups["levels"]])

    def test_section_resets_follow_controls(self):
        self.settings.property_unset = Mock()
        self.p["_act"](self.context, ("reset","effects"))
        self.assertTrue(self.ui.clip)
        self.p["_act"](self.context, ("reset","settings"))
        self.assertFalse(self.ui.clip)
        self.assertIsNone(self.ui.clip_codes)
        self.assertNotIn("opacity", self.p["CONFIG_FIELDS"])
        self.assertNotIn("opacity", self.p["FX_FIELDS"])
        self.settings.property_unset.reset_mock()
        self.p["_undo_step"].reset_mock()
        self.p["props"] = NS(muted=False, mute_updates=nullcontext)
        self.p["_act"](self.context, ("reset","gradients"))
        self.assertNotIn(("opacity",), [call.args for call in self.settings.property_unset.call_args_list])
        self.assertFalse(self.p["props"].muted)
        self.p["_undo_step"].assert_called_once()

    def test_processing_and_diagnostics_are_unique(self):
        seen = []
        def section(c, key, label, reset):
            c.key = key
            seen.append((key,reset))
            yield
        def record(c, label, *_args, **_kw):
            seen.append((c.key,label))
        enum = NS(enum_items={k:NS(name=k) for k in ("OBJECT","VIEW")})
        self.settings.bl_rna = NS(properties={"grade_view":enum,"layer":enum})
        c = NS(u=1., x0=0, x1=320, y=1000, ranges={"light":(1.,),"glow_body":(0.,)}, text=Mock(), shape=Mock(),
               fit=lambda text,*_: text, hit=Mock())
        self.p.update(_section=section, _sliders=Mock(), _slider=lambda c,path,s:record(c,s[1]),
                      _gradients=Mock(), _levels=Mock(), _is_set=lambda *_:False, _switch=record,
                      _reveal=lambda *_:(), _background_controls=Mock(), _setting_row=record,
                      _divider=Mock(), _field_shell=Mock(), _hover=Mock(), _text_button=Mock(),
                      motion=NS(Button=NS(PRIMARY=1)), design=NS(TYPE_VALUE=1,FIELD_RADIUS=19,
                          SWITCH_INSET=5,SETTING_INSET=4,SECTION_BOTTOM=16,GROUP_INSET=8,HEADER_INSET=16),
                      MUTED=0, EDGE=0, PANEL=0, PILL=0)
        self.p["_picture_tab"](c,self.settings,self.context)
        self.assertFalse(any(s[1]=="Fill Opacity" for s in seen))
        self.assertEqual([s for s in seen if s[1]=="Show Clipping"],[("settings","Show Clipping")])
        self.assertEqual([s for s in seen if s[1]=="Light Passes"],[("settings","Light Passes")])
        self.assertIn(("gradients",False),seen)
        self.assertIn(("effects",False),seen)
        self.assertIn(("settings",True),seen)
        self.assertEqual([call.args[0] for call in c.hit.call_args_list],
                         [("area_px",),("browse_dir",),("dir_text",)])
        self.settings.light_pass=self.settings.light_transmission=True
        self.p.update(ops=NS(lighting_for=lambda scene:None),_light_notice=lambda *a,**kw:None)
        seen.clear()
        self.p["_picture_tab"](c,self.settings,self.context)
        self.assertEqual([label for section,label in seen if section=="settings" and isinstance(label,str)],
                         ["Interface Scale","Preview","Compare Grip Magnet","Show Clipping",
                          "Light Passes","Transmission","Working Space","View Transform","Cryptomatte"])
        self.assertEqual([label for section,label in seen if section=="effects" and isinstance(label,str)],
                         ["Vignette","Size","Feather","Grain","Bloom"])

    def test_context_actions_match_add_effect_and_stay_inside_card(self):
        actions = {}
        def action(c,key,x,y,w,label,fill,ink=None,size=None,**kw):
            actions[key]=(x,x+w,size,kw.get("hit",True))
        self.p.update(_action_atom=action, _hover=Mock(), _text_button=Mock(), _copy_shimmer=Mock(),
                      design=NS(TYPE_BODY=15,HEADER_INSET=16,PANEL_RADIUS=36,OPTION_GAP=4,
                                FOOTER_HEIGHT=110,ACTION_HEIGHT=40), WIDTH=360,
                      FILLED=1, ACCENT_HOT=2, ROW=3, TEXT=4, FAINT=5, TEXT_DOWN=6, ON_WHITE=7,
                      PILL=0, PANEL=0)
        for u in (.65,1.,1.75,2.):
            c=NS(u=u,px=10,pw=360*u,y=800,shape=Mock(),hit=Mock(),apply=True,progress=1.,
                 dry=False,add=False,wave=0.,alpha=1.)
            self.p["_footer"](c,self.settings)
            bottom = c.y
            self.ui.wipe = .5
            c.y = 800
            self.p["_footer"](c,self.settings)
            self.assertEqual(c.y, bottom)
            self.ui.wipe = None
            self.p["_add_button"](c,("mask",0))
            copy,paste,add=(actions[key] for key in (("copy_adj",),("paste_adj",),("addlayer","mask",0)))
            self.assertAlmostEqual(copy[0],add[0])
            self.assertAlmostEqual(paste[1],add[1])
            self.assertAlmostEqual(paste[0]-copy[1],8*u)
            self.assertEqual(copy[2],add[2])
            self.assertEqual(paste[2],add[2])
            self.assertEqual(c.hit.call_args_list[-1].args[0],("open_dir","footer"))
        self.ui.adjustments=None
        self.p["_footer"](c,self.settings)
        self.assertFalse(actions[("paste_adj",)][3])

    def open_picker(self):
        def menu(key,title,items,selected):
            self.ui.sheet=(key,title,items,selected,None)
            self.ui.sheet_scroll=0
        images=[NS(session_uid=i, name="Sky", name_full=f"Sky [{i}]", type="IMAGE",
                   library=i or None) for i in range(6)]
        self.settings.image=images[2]
        self.p.update(bpy=NS(data=NS(images=images)), _menu=menu, _menu_textures={0:"warm",99:"old"},
                      _dispatch=Mock(), _retire_sheet=Mock())
        self.p["_open_image_picker"](self.settings,("image","picture","layer:0"))
        return images

    def test_picker_identity_deletion_and_warm_reopen(self):
        images=self.open_picker()
        values=[v for v,_ in self.ui.sheet[2]]
        self.assertIsNone(values[0])
        self.assertEqual(len(set(values)),7)
        self.assertIs(self.p["_picker_image"](self.ui.sheet[3]),images[2])
        self.assertEqual(self.p["_menu_textures"],{0:"warm"})
        images[0].session_uid=12
        self.assertIsNone(self.p["_picker_image"](values[1]))
        self.assertFalse(self.p["_menu_textures"])
        self.p["_pending_images"]={0:images[0]}
        self.p["_start_image_previews"]()
        self.assertFalse(self.p["_pending_images"])
        self.p["_release_image_choices"](self.ui)
        self.assertIsNone(self.ui.image_choices)
        self.assertIsNone(self.ui.image_rows)

    def test_keys_follow_selection_without_committing_until_enter(self):
        images=self.open_picker()
        self.ui.sheet_scroll_max=4
        press=lambda key:self.p["_image_key"](self.context,key)
        press("DOWN_ARROW")
        self.assertEqual((self.ui.image_cursor,self.ui.sheet_scroll),(4,2))
        press("END")
        press("DOWN_ARROW")
        self.assertEqual((self.ui.image_cursor,self.ui.sheet_scroll),(6,4))
        press("HOME")
        press("UP_ARROW")
        self.assertEqual((self.ui.image_cursor,self.ui.sheet_scroll),(0,0))
        self.assertIs(self.settings.image,images[2])
        self.p["_dispatch"].assert_not_called()
        press("RET")
        self.p["_dispatch"].assert_called_once_with(self.context,0)
        press("ESC")
        self.p["_retire_sheet"].assert_called_once()


if __name__=="__main__":
    unittest.main()
