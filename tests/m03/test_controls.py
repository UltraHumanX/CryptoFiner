"""Record draw calls without GPU access, using the real button/scrub springs."""
import ast
import colorsys
import math
import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import foundations as design
import notices
import motion
import native
import selection_colors


class Canvas:
    dry = False
    alpha = 1.
    progress = 1.
    wave = .25
    add = False
    apply = True
    width = 1120
    height = 800
    px = 52.
    pw = 360.
    y = 520.
    fold = 0.

    def __init__(self, u, view):
        self.u = u
        self.view = view
        self.calls = []
        self.button_keys = set()

    def hovered(self, key):
        return key == self.view.hover

    def shape(self, *args, **kw):
        self.calls.append(("shape", args, kw))

    def text(self, *args, **kw):
        self.calls.append(("text", args, kw))

    def hit(self, *args):
        self.calls.append(("hit", args))
        self.view.hits.append(args)

    def fit(self, label, *_):
        return label


def panel_functions(source):
    names = set("""
    _action_atom _tool_button _text_button _circle_action _button_motion _elastic _hover _ease _gap _footer _tool_alpha _resolve_notices _line_opacity
    _act _open_settings _retire_hits _inspector_progress _show_inspector _inspector_window _draw_advanced _floating_tools _reset_visible
    _free_window _wheel_slot _place_window _wheel_active _window_release
    _window_position _visible_windows _inside _inspector_at _wheel_open
    _section _reveal _sliders _selection_controls _selection_palette _light_notice _selection_mask_path _mask_detail _mask_tab _marked
    _inline _inline_row _badge _frame_lighting
    _lift _pulse _checkbox _eye _indicator_pair _tool_header _field_shell _field
    _setting_field _setting_row _color_row _color_chip _swatch_shape _field_open _icon_label _input_box _draw_entry _grip_radii _flex _grip_box _scrub_capsule _progress
    _palette_index _palette_target _point _chosen _wheel_action _wheel_write
    _percent_label _number_hover _slider_grip _rail_grip _arrival _bubble
    _switch _switch_atom _control_label _scrub_cell _stop_percent _level_cell _level_row _unit
    _slider _display _axis _digits _snap _nudge_value _key_limits _key_slider _background_controls _hex
    _entry_number _entry_step_text _entry_step_spec _level_text
    _list_cell _option_cell _menu_frame _button _title _message_text
    _draw_sheet_content _menu_rows _choice_menu _add_menu _browser_menu _visible_rows _blend_key
    _notice_copy _notice_lines _notice_opacity _window_bounds _window_pose _tool_shell _tool_window _surface _notice_card _notice_actions _pipette _throw_velocity _throw_path _coast_offset _window_trail _tool_fold _body_visibility _capsule_rebound _fold_height _fold_geometry
    """.split())
    tree = ast.parse(source)
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    nodes.extend(n for n in tree.body if isinstance(n,ast.Assign) and isinstance(n.targets[0],ast.Name)
                 and n.targets[0].id=="_LIGHT_LABELS")
    env = dict(vars(design), design=design, notices=notices, motion=motion, math=math, re=re, colorsys=colorsys,
               _copy_shimmer=lambda _: (.2, .8), _percent_height=lambda size: size*.7,
               _chevron=lambda *_: None,
               _wheel_active=lambda _: False, _width=lambda text, size: len(text)*size*.6,
               ADJUSTMENT_SPECS=frozenset())
    exec(compile(ast.Module(nodes, []), "panel.py", "exec"), env)
    return SimpleNamespace(**env), env


def view_for(env):
    view = SimpleNamespace(anim=motion.Runtime(native, lambda _: None, lambda: view.time),
                           time=1., region=1, tab="mask", wipe=None, press=None, hover=None, hits=[],
                           advanced=None, advanced_folded=False, adjustments=True, sheet=None, box=None, side_box=None, advanced_box=None, sheet_box=None, gesture=None,
                           settings_folded=False, settings_open=False, closing_settings=False, settings_box=None,
                           settings_position=None, settings_hits=None, tool_order=("inspector","advanced","settings"))
    env["ui"] = view
    return view


class ControlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p, cls.env = panel_functions((ROOT / "panel.py").read_text(encoding="utf-8"))

    def setUp(self):
        self.ui = view_for(self.env)
        self.c = Canvas(1., self.ui)

    def test_lighting_header_hits_align_and_disable_independently(self):
        from unittest.mock import patch
        target=("CryptoObject","card")
        for u in (.65,1.,1.25,2.):
            c=Canvas(u,self.ui)
            box=(52.,40.,design.LIGHT_WIDTH*u,308*u)
            c.alpha=1.
            for available,on,changed in ((True,True,True),(True,False,False),(False,True,False)):
                self.ui.anim.reset()
                self.ui.hits.clear()
                c.calls.clear()
                c.light_actions=target,available,on,changed
                with patch.dict(self.env,_icon=lambda c,name,*a,**kw:c.calls.append(("icon",name))):
                    self.p._tool_shell(c,box,box[0],(*box,u),"Edit Lighting",
                                       ("advanced_drag",),("close_advanced",),0.)
                hits={k[0]:rect for k,*rect in self.ui.hits}
                self.assertEqual("light_toggle" in hits,available)
                self.assertEqual("light_reset" in hits,available and changed)
                self.assertIn(("icon","eye" if on else "eye_closed"),c.calls)
                for i,key in enumerate(("close_advanced","advanced_fold","light_toggle","light_reset")):
                    if key not in hits:continue
                    x,y,w,h=hits[key]
                    self.assertAlmostEqual(x,box[0]+(352-48*i)*u)
                    self.assertAlmostEqual(y,box[1]+252*u)
                    self.assertEqual((w,h),(40*u,40*u))

    def test_lighting_reset_stays_on_at_neutral_only_during_its_own_drag(self):
        ui=self.ui
        card=("light_reset","CryptoObject","card")
        for key in (card,("reset","mask_tune")):
            ui.reset_latch=set()
            sequence=[self.p._reset_visible(key,v!=100) for v in (100,70,100,150,100)]
            self.assertEqual(sequence,[False,True,True,True,True])
            self.assertFalse(self.p._reset_visible(("light_reset","CryptoObject","glass"),False))
            ui.reset_latch=None
            self.assertFalse(self.p._reset_visible(key,False))

    def test_bypass_blinks_without_moving_the_button(self):
        from unittest.mock import patch
        c,ui=self.c,self.ui
        key=("light_toggle","CryptoObject","card")
        def frame(closed):
            c.calls.clear()
            ui.hits.clear()
            icons=[]
            def paint(c,name,x,y,size,alpha,*,squash):
                self.assertAlmostEqual(size*(1+squash),24.)
                self.assertEqual((x,y),(40,60))
                icons.append((name,alpha,squash))
            with patch.dict(self.env,_icon=paint):
                self.p._circle_action(c,key,20,40,"eye",24,active=closed,alternate="eye_closed")
            self.assertEqual(ui.hits,[(key,20,40,40,40)])
            return icons,c.calls[0][1][4]
        self.assertEqual(frame(False),([("eye",1.,0.)],design.PILL))
        for closed in (True,False):
            frame(closed)
            start=ui.time
            ui.time=start+.025
            icons,fill=frame(closed)
            self.assertEqual(len(icons),2)
            self.assertAlmostEqual(icons[0][1],.5)
            self.assertGreater(icons[0][2],.5)
            self.assertAlmostEqual(sum(i[1] for i in icons),1.)
            self.assertNotIn(fill,(design.PILL,design.FILLED))
            ui.time=start+.050
            name="eye_closed" if closed else "eye"
            self.assertEqual(frame(closed),([(name,1.,0.)],design.FILLED if closed else design.PILL))

    def test_inspector_heights_follow_independent_springs_in_both_directions(self):
        from unittest.mock import Mock, patch
        ui=self.ui
        c=self.c
        c.width,c.height=1600,900
        c.alpha=1.
        def draw(channel,height):
            with patch.dict(self.env,gpu=Mock(),_tool_window=lambda c,box,*args:box):
                for _ in self.p._inspector_window(c,channel,"Title",(400,800),360,height,1.,False):
                    shown=ui.anim.channels[(channel,"height")].x
                    self.assertAlmostEqual(c.clip[0],c.y+design.TOOL_HEADER_HEIGHT-shown)
            box={"advanced":ui.advanced_box,"settings":ui.settings_box,"inspector":ui.side_box}[channel]
            self.assertAlmostEqual(box[1]+box[3],800.)
            return box[3]
        for name,other in (("advanced","inspector"),("inspector","advanced"),("settings","advanced")):
            ui.anim.reset()
            self.assertEqual(draw(name,220),220)
            for start,end in ((220,520),(520,220)):
                frames=[]
                for _ in range(90):
                    frames.append(draw(name,end))
                    self.assertEqual(draw(other,310),310)
                    ui.time+=1/90
                self.assertEqual(frames[0],start)
                self.assertEqual(frames[-1],end)
                self.assertTrue(any(220<h<520 for h in frames))
                self.assertTrue(max(frames)>520 if end>start else min(frames)<220)
            draw(name,520)
            ui.time+=.045
            mid=draw(name,520)
            self.assertEqual(draw(name,220),mid)

    def test_picker_add_uses_the_header_action_row(self):
        from unittest.mock import patch
        self.ui.pick = None
        keys = [("wheel_add",), ("wheel_pick",), ("wheel_fold",), ("dismiss",)]
        for u in (.65, 1., 1.25, 1.5):
            c = Canvas(u, self.ui)
            c.alpha = 1.
            def header(title, width):
                box = (52., 40., width*u, design.PICKER_HEIGHT*u)
                self.ui.hits.clear()
                with patch.dict(self.env, _icon=lambda *a, **kw: None):
                    self.p._tool_shell(c, box, box[0], (*box,u), title, ("wheel_drag",), ("dismiss",), 0.)
                return {k: rect for k,*rect in self.ui.hits if k in keys}
            row = header("Add Color", design.WIDTH)
            for key, following in zip(keys, keys[1:]):
                x,y,w,h = row[key]
                self.assertAlmostEqual(h,design.ACTION_HEIGHT*u)
                self.assertAlmostEqual(y,row[following][1])
                self.assertAlmostEqual(row[following][0]-x-w,(design.TOOL_ACTION_STEP-design.ACTION_HEIGHT)*u)
            self.assertNotIn(keys[0],header("Color", design.WIDTH))
            self.assertNotIn(keys[0],header("Add Color", design.WIDTH-90))
            self.ui.sheet=(("colorwheel","light_color","Object","card","emission"),)
            keys[0]=("wheel_reset",)
            row=header("Color",design.WIDTH)
            x,y,w,h=row[keys[0]]
            self.assertAlmostEqual(row[keys[1]][0]-x-w,(design.TOOL_ACTION_STEP-design.ACTION_HEIGHT)*u)
            self.assertAlmostEqual(row[keys[1]][1],y)
            self.assertNotIn(keys[0],header("Color",design.WIDTH-100))
            self.ui.sheet=None
            keys[0]=("wheel_add",)
            self.assertEqual(c.alpha,1.)

    def test_reset_changes_only_the_active_pass_tint_once(self):
        from unittest.mock import patch, Mock
        ui=self.ui
        ui.advanced=("Object","card")
        tint=(.2,.3,.4)
        white=(1.,1.,1.)
        path=("light",*ui.advanced)
        prop="light_color_emission"
        owner=SimpleNamespace(light_color_emission=tint,light_emission=278.,light_muted_emission=True,
                              light_color_diffuse_direct=tint,
                              bl_rna=SimpleNamespace(properties={prop:SimpleNamespace(default_array=white)}))
        state=dict(target=(path,prop),rgb=tint,hsv=colorsys.rgb_to_hsv(*tint))
        ui.sheet=(("colorwheel","light_color",*ui.advanced,"emission"),"Color",[],state)
        undo=Mock()
        write=Mock(side_effect=lambda st,path,obj,name,v:setattr(obj,name,v))
        scene=SimpleNamespace(crypto_color=object())
        with patch.dict(self.env,_undo_step=undo,_set_fill_value=write,_owner=lambda *_:owner):
            for _ in range(2):self.p._wheel_action(scene,("wheel_reset",))
            self.assertEqual(state["rgb"],white)
            self.assertEqual(state["hsv"][1:],(0.,1.))
            self.assertEqual(owner.light_color_emission,white)
            self.assertEqual(owner.light_color_diffuse_direct,tint)
            self.assertTrue(owner.light_muted_emission)
            self.assertEqual(owner.light_emission,278.)
            owner.light_color_emission=tint
            ui.advanced=("Object","other")
            self.p._wheel_action(scene,("wheel_reset",))
            self.assertEqual(owner.light_color_emission,tint)
        write.assert_called_once()
        undo.assert_called_once()

    def test_palette_selection_follows_color_stop_and_alpha(self):
        from unittest.mock import patch
        rgb=(.1,.2,.3)
        palette=SimpleNamespace(custom=True,colors=[SimpleNamespace(alpha=v) for v in (-1.,25.,60.)])
        st=SimpleNamespace(id_data=SimpleNamespace(ccb_palette=palette))
        g=SimpleNamespace(paint="SOLID",color_a=rgb,opacity=60.,color_b=rgb,alpha_b=25.)
        with patch.dict(self.env,_owner=lambda *_:g):
            index=lambda:self.p._palette_index(st,("picture","layer:0"),[rgb]*3)
            self.assertEqual(index(),2)
            g.paint="GRADIENT"
            self.ui.stop="color_b"
            self.assertEqual(index(),1)
            g.alpha_b=80.
            self.assertEqual(index(),0)
            g.color_b=(.8,.7,.6)
            self.assertIsNone(index())

    def test_swatch_uses_one_animated_box_and_one_pixel_selection_at_all_scales(self):
        for u in (.65,1.,1.25,2.):
            for kind in ("selection_swatch","light_color","stopcolor","gcolor"):
                ui=view_for(self.env)
                c=Canvas(u,ui)
                key=(kind,1)
                poses=[]
                for frame in range(95):
                    ui.time+=1/120
                    ui.press=key if 2<=frame<9 else None
                    c.calls.clear()
                    self.p._color_chip(c,key,design.PANEL[:3],16*u,24*u,20*u,selected=frame>=9)
                    (op,args,style),=c.calls
                    self.assertEqual(op,"shape")
                    x,y,w,h=args[:4]
                    self.assertAlmostEqual(x+w/2,26*u)
                    self.assertAlmostEqual(y+h/2,34*u)
                    poses.append((w,-style["dash"]-1.,style["edge"][3]))
                self.assertGreater(max(p[0] for p in poses),20*u)
                self.assertTrue(any(0.<p[1]<1. for p in poses))
                self.assertEqual(poses[0][1:],(0.,design.SWATCH_RIM))
                self.assertAlmostEqual(poses[-1][1],1.)
                self.assertAlmostEqual(poses[-1][2],design.SWATCH_ACTIVE)

    def test_selection_tap_between_frames_expands_even_on_reselection(self):
        ui,c = self.ui,self.c
        key = ("selection_swatch","layer","Object",(.25,.5,.75))
        def draw():
            ui.anim.begin()
            c.calls.clear()
            self.p._color_chip(c,key,key[-1],20.,40.,20.,selected=True)
            ui.anim.finish(True)
            x,y,w,h = c.calls[0][1][:4]
            self.assertAlmostEqual(x+w/2,30.)
            self.assertAlmostEqual(y+h/2,50.)
            return min(w,h)
        rest = draw()
        for _ in range(2):
            ui.anim.swatch_tap = key
            ui.time += .3
            draw()
            ui.time += .05
            self.assertGreater(draw(),rest+2.)
            ui.time += .75
            self.assertAlmostEqual(draw(),rest)

    def test_window_lag_preserves_resting_capture_and_header_priority(self):
        from unittest.mock import patch
        for u in (.65, 1., 1.35):
            c = Canvas(u, self.ui)
            for name in ("wheel_drag", "side_drag"):
                key = (name,)
                self.ui.pick = None
                self.ui.window_samples=[(.99,0,0),(1.,20*u,-10*u)]
                gesture = self.ui.gesture = SimpleNamespace(key=key, x=4., y=-2., held=True)
                box,x,rest = self.p._window_pose(c,key,200,40,360*u,504*u)
                self.assertEqual(rest,(200,40,360*u,504*u,u))
                self.assertAlmostEqual(x,200-13.6*u)
                self.assertAlmostEqual(box[1],40+6.8*u)
                c.calls.clear()
                with patch.dict(self.env,_icon=lambda *a,**kw: None):
                    self.p._tool_window(c,box,x,rest,"Title",key,("dismiss",))
                hits = [a[1] for a in c.calls if a[0]=="hit"]
                expected = [("background",),key,("dismiss",),(name.replace("drag","fold"),)]
                if name=="wheel_drag":
                    expected.append(("wheel_pick",))
                    self.assertAlmostEqual(hits[2][1]-hits[3][1],hits[3][1]-hits[4][1])
                    self.assertAlmostEqual(hits[2][2],hits[4][2])
                self.assertEqual([a[0] for a in hits],expected)
                self.assertEqual(hits[1][-1],rest)
                self.assertAlmostEqual(hits[1][1],x)
                gesture.key = ("slider",)
                settled,_,_ = self.p._window_pose(c,key,*rest[:4])
                self.assertEqual(settled,rest[:4])

    def test_saved_picker_can_overlap_without_writing_any_other_position(self):
        for u in (.65,1.,1.25,2.):
            c,ui = Canvas(u,self.ui),self.ui
            c.width,c.height = 1600*u,850*u
            home = [(x*u,260*u,360*u,504*u) for x in (1212,844,476)]
            ui.box,ui.side_box,ui.advanced_box = home
            saved = self.p._visible_windows()
            for left in (1212,990,844,620,476,10,1212):
                at = (u*left,u*260)
                state = dict(position=at, fixed=saved)
                ui.sheet = (("colorwheel",),"Color",[],state,(1300*u,520*u,20*u,20*u))
                self.assertEqual(self.p._wheel_slot(c,state,ui.sheet[4])[:2],at)
                for key,box in zip(("main_drag","side_drag","advanced_drag"),home):
                    self.assertEqual(self.p._window_pose(c,(key,),*box)[0],box)
                    self.assertIsNone(self.p._window_position((key,)))
            ui.sheet = None
            self.assertEqual(self.p._visible_windows(),saved)

    def test_most_recent_tool_draws_on_top(self):
        from unittest.mock import patch
        order = []
        self.ui.press = self.ui.entry = None
        self.ui.side_box = (20,20,360,400)
        self.ui.advanced_box = (50,20,360,400)
        self.ui.settings_box=(55,20,360,400)
        self.ui.settings_open=True
        with patch.dict(self.env,_draw_inspector=lambda *_:order.append("inspector"),
                        _draw_settings=lambda *_:order.append("settings"),
                        _draw_advanced=lambda *_:order.append("advanced")):
            for channel in ("advanced","inspector","settings","advanced"):
                self.p._show_inspector(channel,None)
                self.p._floating_tools(self.c,None,1100,750)
                self.assertEqual(order[-1],channel)
                front = {"inspector":self.ui.side_box,"advanced":self.ui.advanced_box,"settings":self.ui.settings_box}[channel]
                self.assertIs(self.p._inspector_at(60,40),front)
                self.assertIs(self.p._inspector_at(30,40),self.ui.side_box)

    def test_dragging_each_window_keeps_picker_layout_until_dismissed(self):
        c,ui = self.c,self.ui
        c.width,c.height = 1600,850
        ui.window_flights = {}
        keys = ("main_drag",),("side_drag",),("advanced_drag",),("wheel_drag",)
        ui.sheet = (("colorwheel",),"Color",[],{"position":(1212,260)},(1300,520,20,20))
        def frame():
            ui.time += 1/120
            for key,field,box,home in zip(keys,("main_position","side_position","advanced_position"),
                                         ("box","side_box","advanced_box"),(1212,844,476)):
                x,top = getattr(ui,field,(home,764))
                setattr(ui,box,self.p._window_pose(c,key,x,top-504,360,504)[0])
            if ui.sheet:
                slot = self.p._wheel_slot(c,ui.sheet[3],ui.sheet[4])
                ui.sheet_box = self.p._window_pose(c,keys[-1],*slot)[0]
            return [b[:2] for b in (ui.box,ui.side_box,ui.advanced_box,ui.sheet_box)]
        for _ in range(90):before = frame()
        self.assertEqual([x for x,y in before],[1212,844,476,1212])
        for i in (3,0,1,2):
            key = keys[i]
            ui.gesture = SimpleNamespace(held=True,key=key)
            ui.press = key
            ui.press_data = (*before[i],360,design.PICKER_HEIGHT if i==3 else 504,1.)
            ui.window_samples = [(ui.time,*before[i])]
            self.assertEqual(frame(),before)
            # Cross a neighbouring tool and intentionally release over it.
            point = (720+12*i,200+5*i)
            ui.window_samples.append((ui.time,*point))
            self.p._place_window(key,*point,*ui.press_data[2:])
            expected = before.copy()
            expected[i] = point
            for _ in range(20):held = frame()
            self.assertEqual(held,expected)
            ui.gesture = ui.press = None
            self.p._window_release(c,key)
            for _ in range(100):self.assertEqual(frame(),expected)
            before = expected
        ui.sheet = None
        for _ in range(90):self.assertEqual(frame(),before)
        # A fresh picker session must respect all four intentional overlaps.
        ui.sheet = (("colorwheel",),"Add Color",[],{"position":ui.color_position},(1200,480,22,22))
        for _ in range(90):self.assertEqual(frame(),before)
        ui.sheet = None
        for _ in range(90):self.assertEqual(frame(),before)

    def test_picker_retargets_immediately_without_reopening(self):
        from unittest.mock import Mock, patch
        ui = self.ui
        owner = SimpleNamespace(red=(1.,0.,0.), blue=(0.,0.,.5), white=(1.,1.,1.))
        state = dict(hsv=(0.,1.,1.),rgb=owner.red,target=(("light",),"red"))
        ui.sheet = (("colorwheel","red"),"Color",[],state,(20,30,16,16))
        with patch.dict(self.env,_owner=lambda *_:owner,_redraw=Mock()):
            for name in ("blue","white","red"):
                self.p._wheel_open(None,(name,),(("light",),name))
                rgb = getattr(owner,name)
                self.assertIs(ui.sheet[3],state)
                self.assertEqual(ui.sheet[4],(20,30,16,16))
                self.assertEqual(state["rgb"],rgb)
                self.assertEqual(state["hsv"],colorsys.rgb_to_hsv(*rgb))

    def test_auto_picker_and_inspector_avoid_manual_window_on_open(self):
        import colorsys
        from unittest.mock import Mock, patch
        c,ui = self.c,self.ui
        c.width,c.height = 1600,850
        ui.box = (1212,260,360,504)
        ui.advanced_position = (844,764)
        ui.advanced_box = (844,260,360,504)
        anchor = (1330,500,24,24)
        def menu(key,title,items,state,**kwargs):
            ui.sheet = (key,title,items,state,anchor)
        with patch.dict(self.env,_menu=menu,_redraw=Mock(),colorsys=colorsys,
                        _inside=lambda box,*args:box==ui.box):
            self.p._wheel_open(None,("gpick",),None,adding=True)
        state = ui.sheet[3]
        self.assertEqual(state["fixed"],(ui.box,ui.advanced_box))
        self.assertEqual(self.p._wheel_slot(c,state,anchor)[0],476)
        ui.sheet = None
        self.p._show_inspector("inspector",None)
        ui.advanced_box = None
        self.assertEqual(ui.opening_slots["inspector"]["neighbours"],state["fixed"])
        c.alpha = 1.
        with patch.dict(self.env,gpu=Mock(),_tool_window=lambda c,box,*args:box):
            for _ in self.p._inspector_window(c,"inspector","Fill",(844,764),360,504,1.,False):
                pass
            self.assertEqual(ui.side_box[0],476)
            ui.side_position = (844,764)
            for _ in self.p._inspector_window(c,"inspector","Fill",ui.side_position,360,504,1.,False):
                pass
            self.assertEqual(ui.side_box[0],844)

    def test_overlap_drop_keeps_momentum_and_stays_fixed_on_picker_reopen(self):
        c,ui = self.c,self.ui
        c.width,c.height = 1600,850
        ui.window_flights = {}
        key = ("main_drag",)
        def picker():
            return (("colorwheel",),"Color",[],{"position":(844,240)},(1280,480,22,22))
        def frame():
            x,top = ui.main_position
            ui.box,_,hit = self.p._window_pose(c,key,x,top-504,360,504)
            return hit
        ui.main_position = (450,764)
        ui.sheet = picker()
        ui.press_data = frame()
        ui.press = key
        ui.gesture = SimpleNamespace(held=True,key=key)
        ui.window_samples = [(ui.time,450,260)]
        for i in range(1,5):
            ui.time += .02
            x = 450+30*i
            ui.window_samples.append((ui.time,x,260))
            self.p._place_window(key,x,260,360,504,1.)
            frame()
        released = ui.box
        ui.press = ui.gesture = None
        self.p._window_release(c,key)
        frame()
        self.assertLess(math.dist(ui.box,released),1.e-8)
        previous = released[0]
        for _ in range(120):
            ui.time += .01
            hit = frame()
            self.assertEqual(ui.box,hit[:4])
            self.assertGreaterEqual(ui.box[0],previous)
            previous = ui.box[0]
        self.assertAlmostEqual(previous,930.)
        ui.sheet = picker()
        for _ in range(90):
            ui.time += 1/120
            self.assertAlmostEqual(frame()[0],previous)
        ui.sheet = None
        for _ in range(90):
            ui.time += 1/120
            self.assertAlmostEqual(frame()[0],previous)

    def test_advanced_position_preserves_wider_header(self):
        self.p._place_window(("advanced_drag",),476,260,372,504,1.)
        self.assertEqual(self.ui.advanced_position,(476,764))

    def test_folded_lighting_drag_keeps_the_grabbed_header_in_place(self):
        for u in (.65,1.,1.35,2.):
            full = self.ui.advanced_width = (design.LIGHT_WIDTH+9)*u
            width = 324*u
            height = design.HEADER_HEIGHT*u
            for left in (100*u,101*u,180*u):
                self.p._place_window(("advanced_drag",),left,260*u,width,height,u)
                x,top = self.ui.advanced_position
                self.assertAlmostEqual(x+full-width,left)
                self.assertAlmostEqual(top-height,260*u)

    def test_folded_picker_uses_actual_height_for_manual_drag(self):
        c,ui = self.c,self.ui
        state = {}
        ui.sheet = (("colorwheel",),"Color",[],state,(735,500,24,24))
        h = design.HEADER_HEIGHT
        self.p._place_window(("wheel_drag",),100,100,200,h,1.)
        x,y,w,full = self.p._wheel_slot(c,state,ui.sheet[4])
        anchor,height = self.p._fold_geometry(c,y+full,full,1.)
        box,_,_ = self.p._window_pose(c,("wheel_drag",),x+w-200,anchor-height,200,height)
        self.assertEqual(box,(100,100,200,h))

    def test_window_throw_respects_speed_direction_and_pause(self):
        samples=[(0.,0.,0.),(.02,40.,-20.),(.04,80.,-40.)]
        vx,vy=self.p._throw_velocity(samples,.041,1.)
        self.assertGreater(vx,1000.)
        self.assertAlmostEqual(vx,-2*vy)
        self.assertEqual(self.p._throw_velocity(samples,.15,1.),(0.,0.))
        slow=[(t,x/10,y/10) for t,x,y in samples]
        self.assertEqual(self.p._throw_velocity(slow,.041,1.),(0.,0.))
        samples.append((.05,60.,-30.))
        self.assertLess(self.p._throw_velocity(samples,.051,1.)[0],0.)
        self.assertLess(self.p._window_trail(samples,.05,1.)[0],0.)
        self.assertEqual(self.p._window_trail(samples,.15,1.),(0.,0.))

    def test_throw_speed_survives_distance_limit(self):
        self.assertEqual(self.p._throw_velocity([(0.,0.,0.),(.001,36.,-20.)],.001,1.),(0.,0.))
        for speed in (1600.,4000.,8000.):
            samples=[(0.,0.,0.),(.02,.02*speed,0.)]
            vx,vy=self.p._throw_velocity(samples,.021,1.)
            dx,dy,duration=self.p._throw_path(vx,vy)
            self.assertAlmostEqual(dx,min(800.,.24*speed))
            for distance in (dx,dx/4):
                offset=lambda t:self.p._coast_offset(distance,speed,duration,t)
                self.assertAlmostEqual((distance-offset(1e-8))/(duration*1e-8),speed,delta=.01)
                self.assertEqual(offset(1.),0.)
                self.assertGreater(offset(.5),offset(.8))
            if speed>=4000:
                self.assertGreater(duration,1.2)
                self.assertGreater(self.p._coast_offset(dx,speed,duration,.6/duration),30.)
            self.assertEqual(dy,0.)

    def test_main_corner_keeps_one_continuous_path(self):
        for u in (.65,1.,1.35):
            c=Canvas(u,self.ui)
            for anchor in (80*u,310*u,c.height-8*u):
                full=520*u
                poses=[self.p._fold_geometry(c,anchor,full,i/20) for i in range(21)]
                for i,(top,h) in enumerate(poses):
                    self.assertAlmostEqual(top,poses[0][0]+(poses[-1][0]-poses[0][0])*i/20)
                    self.assertGreaterEqual(top-h,8*u-1e-6)
                top,h=self.p._fold_geometry(c,anchor,full,-.04)
                self.assertGreater(h,full)
                self.assertLessEqual(top,c.height-8*u)
                self.assertGreaterEqual(top-h,8*u-1e-6)

    def test_tool_unfold_exceeds_rest_then_settles(self):
        for key,title,count in (("side_fold","Gradient Fill",2),("wheel_fold","Color",3)):
            self.p._tool_fold(key,True,title,count,1.)
            frames=[]
            for _ in range(120):
                self.ui.time+=1/120
                frames.append(self.p._tool_fold(key,False,title,count,1.))
            self.assertTrue(-.031 < min(h for h,_,_ in frames) < -.015)
            self.assertTrue(-11 < min(w for _,w,_ in frames) < -3)
            self.assertTrue(9 < max(b for _,_,b in frames) < 16)
            self.assertEqual(frames[-1],(0.,0.,0.))
            closing=[]
            peak=0.
            for _ in range(120):
                self.ui.time+=1/120
                phase,_,bend=self.p._tool_fold(key,True,title,count,1.)
                peak=max(peak,phase)
                closing.append(bend)
            self.assertGreater(peak,1.03)
            self.assertEqual(self.p._fold_height(504.,1.,peak),72.)
            x,y,w,h=self.p._capsule_rebound((50.,50.,220.,72.),peak)
            self.assertTrue(x<50 and y<50 and x+w>270 and y+h>122)
            self.assertAlmostEqual(x+w/2,160.)
            self.assertAlmostEqual(y+h/2,86.)
            self.assertTrue(9 < max(closing) < 16)
            self.assertEqual(closing[-1],0.)

    def test_open_header_and_fold_share_one_continuous_pose(self):
        scales=[motion.header_scale(i/240) for i in range(241)]
        self.assertEqual((scales[0],scales[-1]),(0.,1.))
        self.assertTrue(all(0<=b-a<.02 for a,b in zip(scales,scales[1:])))
        for title,count in (("Color",3),("Gradient Fill",2),("Edit Lighting",4)):
            for progress in (0.,.1,.34,.7,1.,1.04):
                phase,trim,bend=self.p._tool_fold(title,False,title,count,1.,progress,408 if count==4 else 360)
                self.assertAlmostEqual(phase,1-progress if progress<=1 else -.03*math.tanh((progress-1)/.03))
                if progress==0:self.assertGreater(trim,0.)
                if progress==1:self.assertEqual((trim,bend),(0.,0.))

    def test_tool_close_fades_in_40ms_and_can_reverse(self):
        for channel in ("inspector","menu","advanced"):
            self.assertEqual(self.p._tool_alpha(channel,.4,True),1.)
            self.assertEqual(self.p._tool_alpha(channel,.3,True),1.)
            self.ui.time+=.020
            self.assertAlmostEqual(self.p._tool_alpha(channel,.2,True),.5)
            self.assertAlmostEqual(self.p._tool_alpha(channel,.2,False),.5)
            self.ui.time+=.041
            self.assertEqual(self.p._tool_alpha(channel,.6,False),1.)
            self.assertEqual(self.p._tool_alpha(channel,.3,True),1.)
            self.ui.time+=.040
            self.assertAlmostEqual(self.p._tool_alpha(channel,.1,True),0.)

    def test_advanced_exit_reverses_without_resetting_the_fill_spring(self):
        ui = self.ui
        ui.advanced = ui.closing_advanced = None
        ui.advanced_hits = ui.sheet_hits = None
        settings = SimpleNamespace(items=[SimpleNamespace(name="card")], index=0, layer="CryptoObject")
        ctx = SimpleNamespace(scene=SimpleNamespace(crypto_color=settings))
        target = settings.layer, "card"
        fill = ui.anim.visibility("inspector", True, motion.INSPECTOR, restart=True)
        self.p._act(ctx, ("advanced", *target))
        spring = ui.anim.channels["advanced"]
        ui.time += .08
        self.assertAlmostEqual(ui.anim.visibility("advanced",True,motion.INSPECTOR),
                               ui.anim.visibility("inspector",True,motion.INSPECTOR))
        ui.hits = ("fill", "advanced", "sheet")
        ui.advanced_hits, ui.sheet_hits = (1,2), (2,3)
        self.p._act(ctx, ("close_advanced",))
        self.assertIsNone(ui.advanced)
        self.assertIs(ui.anim.channels.get("advanced"), spring)
        self.assertEqual(spring.preset, motion.INSPECTOR_CLOSE)
        self.assertEqual(ui.closing_advanced,target)
        self.assertEqual(ui.hits, ("fill","sheet"))
        self.assertEqual(ui.sheet_hits, (1,2))
        ui.time += .04
        self.assertGreater(self.p._inspector_progress("advanced",False),fill)
        pose = spring.x, spring.v
        self.p._act(ctx, ("advanced", *target))
        self.assertIsNone(ui.closing_advanced)
        self.assertIs(ui.anim.channels["advanced"], spring)
        self.assertEqual((spring.x,spring.v),pose)
        self.assertEqual(spring.preset,motion.INSPECTOR_OPEN)
        self.assertEqual(ui.anim.channels["inspector"].target,1.)

    def test_fill_does_not_move_advanced_while_opening_and_closing(self):
        from unittest.mock import Mock, patch
        ui = self.ui
        ui.advanced, ui.closing_advanced = ("CryptoObject","card"), None
        ui.advanced_position = None
        settings = SimpleNamespace(light_pass=True, id_data=SimpleNamespace(render=SimpleNamespace(engine="CYCLES")))
        def place(px, progress, closing):
            c = Canvas(1.,ui)
            c.alpha, c.width = 1., 1500
            ui.hits = []
            def shell(c, box, *args):
                c.hit(("background",), *box)
                return box
            with patch.dict(self.env, gpu=Mock(), _tool_window=shell):
                for _ in self.p._inspector_window(c,"inspector","Gradient Fill",
                                                  (px-368,710),360,460,progress,closing):
                    c.hit(("body",))
            if closing:
                self.assertIsNone(ui.side_box)
                self.assertFalse(ui.hits)
            window = Mock(return_value=())
            with patch.dict(self.env, _inspector_window=window, _owner=lambda *_:None, ops=Mock()):
                self.p._draw_advanced(c,settings,px,710)
            self.advanced_width=window.call_args.args[4]
            return window.call_args.args[3]
        for px in (1080,685):
            opening = [place(px,i/60,False) for i in range(61)]
            closing = [place(px,i/60,True) for i in range(60,-1,-1)]
            self.assertEqual(closing[0],opening[-1])
            self.assertEqual(closing,opening[::-1])
            self.assertEqual(closing[-1],(px-self.advanced_width-8,710))
            self.assertTrue(all(position == closing[0] for position in opening + closing))
        ui.advanced_position = (140.,580.)
        self.assertEqual(place(1080,.5,True),ui.advanced_position)

    def test_object_sections_share_dividers_and_footer_clearance(self):
        from unittest.mock import Mock, patch
        ui = self.ui
        ui.open, ui.no_active = {}, False
        item = SimpleNamespace(marked=True, selections=[], name="Object")
        settings = SimpleNamespace(index=0, items=[item], layer="layer", id_data=None)
        item.id_data = SimpleNamespace(crypto_color=settings)
        context = SimpleNamespace(scene=None, view_layer=None)
        grade = Mock()
        grade.curve_node.return_value = None
        with patch.dict(self.env, grade=grade, PASS_PROPS={"layer":"enabled"},
                        LOCAL=(), LEVEL_SLIDERS=(), _is_set=lambda *_:False,
                        _slider=Mock(), _mask_list=Mock()):
            for u in (.65, 1., 1.75):
                c = Canvas(u,ui)
                c.x0,c.x1 = 20*u,340*u
                c.dry,c.sections,c.ranges = True,{},{}
                c.lighting = None
                c.owner = lambda path: item
                for phase in (0.,.5,1.):
                    c.calls.clear()
                    c.y = 0.
                    def measure(key,on):
                        c.ranges[key] = [phase if key=="mask_tune" else 0.,0.]
                    c.measure_reveal = measure
                    self.p._mask_tab(c,settings,context)
                    self.assertEqual(list(c.sections),["mask_selection","mask_tune","mask_levels"])
                    dividers = [call[1] for call in c.calls if call[0]=="shape"]
                    self.assertEqual(len(dividers),3)
                    for i,(x,y,w,h,ink) in enumerate(dividers):
                        self.assertEqual((x,w,h,ink),(c.x0,c.x1-c.x0,2*u,design.LINE))
                        # The heading is fixed, only the body animates.
                        extra = 12*phase if i<2 else 0.
                        self.assertAlmostEqual(y-c.y,((3-i)*54-2+extra)*u)

    def test_selection_section_follows_diffuse_support(self):
        from unittest.mock import Mock, patch
        ui = self.ui
        ui.open = {"mask_selection":True}
        item = SimpleNamespace(name="Object", selections=[])
        settings = SimpleNamespace(layer="layer", items=[item], index=0, id_data=None)
        profile = SimpleNamespace(main={"glossy_direct"}, available={"diffuse_indirect"})
        session = SimpleNamespace(profiles=[profile])
        target = (settings.layer,item.name)
        section = Mock(return_value=())
        with patch.dict(self.env, _section=section):
            for dry in (True,False):
                c = Canvas(1.,ui)
                c.dry,c.y,c.lighting = dry,100.,session
                ui.all_passes = None
                self.p._selection_controls(c,settings)
                self.assertEqual((c.y,c.calls,ui.hits),(100.,[],[]))
            section.assert_not_called()
            self.assertTrue(ui.open["mask_selection"])
            for expanded,saved in ((target,[]),(None,[object()])):
                ui.all_passes,item.selections = expanded,saved
                self.p._selection_controls(c,settings)
                section.assert_called_once_with(c,"mask_selection","Selection Colors",reset=bool(saved))
                section.reset_mock()

    def test_open_selection_palette_gutters_and_hit_rows(self):
        from unittest.mock import Mock, patch
        ui = self.ui
        ui.pick = None
        colors = [(j/8.,.5,.5) for j in range(8)]
        rule = SimpleNamespace(source_color=colors[0], replacement=colors[1],strength=100.,
                               hue_shift=25.,chroma=12.,lightness=-7.)
        item = SimpleNamespace(selection_index=0, name="Test")
        settings = SimpleNamespace(layer="layer", items=[item], index=0, id_data=None)
        ui.all_passes = None
        diffuse = {"diffuse_direct"}
        session = SimpleNamespace(mixer=SimpleNamespace(palettes=[colors]),
                                  profiles=[SimpleNamespace(main=diffuse, available=diffuse)])
        with patch.dict(self.env, ops=SimpleNamespace(lighting_for=lambda _:session),
                        selection_colors=selection_colors, _icon=Mock(), _SELECTION_SLIDERS=()):
            for u in (.65,1.,1.75):
                for selections in ([],[rule]):
                    item.selections = selections
                    c = Canvas(u,ui)
                    ui.hits = []
                    c.x0,c.x1 = 20*u,340*u
                    ui.open = {"mask_selection":True}
                    c.ranges = {"mask_tune":[0.,0.]}
                    c.measure_reveal = lambda key,on: c.ranges.update({key:[float(on),0.]})
                    c.dry = True
                    self.p._selection_controls(c,settings)
                    measured = c.y
                    c.dry,c.y = False,520.
                    c.calls.clear()
                    ui.hits.clear()
                    self.p._selection_controls(c,settings)
                    self.assertAlmostEqual(c.y,measured)
                    list(self.p._section(c,"mask_tune","Light & Color"))
                    hits = {key[0]: (x,y,w,h) for key,x,y,w,h in ui.hits}
                    texts = {args[2]:args[1] for kind,args,*_ in c.calls if kind=="text"}
                    lines = [args for kind,args,*_ in c.calls if kind=="shape" and args[4]==design.LINE]
                    self.assertEqual(len(lines),2)
                    for x,_,width,_,_ in lines:
                        self.assertEqual((x,width),(c.x0,c.x1-c.x0))
                    bottom = lines[1][1]
                    _,y,_,h = hits["selection_swatch"]
                    self.assertAlmostEqual(y+h,ui.hits[0][2])
                    self.assertAlmostEqual(texts["Selection Colors"]-(y+h/2),39*u)
                    swatches = [hit[1:] for hit in ui.hits if hit[0][0]=="selection_swatch"]
                    dots = [args for kind,args,*extras in c.calls if kind=="shape" and extras[0].get("dash",0)<0
                            and abs(args[1]+args[3]/2-(y+h/2))<.01]
                    self.assertEqual(len(dots),len(colors))
                    splits = [(args[4],kw["end"]) for kind,args,*extras in c.calls if kind=="shape"
                              for kw in extras if kw.get("dash",0)<0 and kw.get("edge_w")]
                    expected = [((*selection_colors.display(colors[0]),1.),
                                 (*selection_colors.replacement(rule),1.))] if selections else []
                    self.assertEqual(splits,expected)
                    self.assertAlmostEqual(dots[0][0],c.x0)
                    for j, (dot, hit) in enumerate(zip(dots,swatches)):
                        self.assertAlmostEqual(dot[0],c.x0+j*design.BUTTON_HEIGHT*u)
                        self.assertAlmostEqual(dot[0]+dot[2]/2,hit[0]+hit[2]/2)
                    self.assertLess(swatches[-1][0]+swatches[-1][2],hits["selection_pick"][0])
                    if item.selections:
                        rx,ry,rw,rh = hits["selection_color"]
                        self.assertEqual((rw,rh),(design.SETTING_WIDTH*u,design.FIELD_HEIGHT*u))
                        self.assertAlmostEqual(rx+rw,c.x1)
                        self.assertAlmostEqual(y-(ry+rh),8*u)
                        divider_top=bottom+lines[1][3]
                        for action in ("selection_show","selection_remove"):
                            self.assertAlmostEqual(hits[action][1]-divider_top,16*u)
                    else:
                        baseline = texts["Choose a swatch or sample the object"]
                        self.assertAlmostEqual(y+h/2-baseline,46*u)
                        self.assertAlmostEqual(baseline-bottom,22*u)

    def test_selection_detail_opens_and_reverses_without_accessing_deleted_rule(self):
        from unittest.mock import patch
        ui = self.ui
        ui.open,ui.all_passes = {"mask_selection":True},None
        rgb = (.1,.2,.3)
        item = SimpleNamespace(name="Card",selection_index=0,selections=[])
        st = SimpleNamespace(items=[item],index=0,layer="layer",id_data=None)
        diffuse = {"diffuse_direct"}
        session = SimpleNamespace(mixer=SimpleNamespace(palettes=[[rgb]]),
                                  profiles=[SimpleNamespace(main=diffuse,available=diffuse)])
        def measure():
            c = Canvas(1.,ui)
            c.x0,c.x1,c.dry,c.lighting,c.ranges = 20.,340.,True,session,{}
            pending = []
            def reveal(key,on):
                t = ui.anim.measure_reveal((ui.region,"reveal",key),float(on),pending)
                c.ranges[key]=[t,0.]
            c.measure_reveal = reveal
            self.p._selection_controls(c,st)
            ui.anim.commit_reveals(pending)
            ui.time += 1/120
            return 520.-c.y
        with patch.dict(self.env,selection_colors=selection_colors,_SELECTION_SLIDERS=()):
            start=measure()
            item.selections.append(SimpleNamespace(source_color=rgb,replacement=rgb))
            opened=[measure() for _ in range(90)]
            self.assertAlmostEqual(opened[0],start)
            self.assertGreater(opened[-1],start)
            self.assertTrue(any(start<h<opened[-1] for h in opened))
            item.selections.clear()
            closed=[measure() for _ in range(90)]
            self.assertAlmostEqual(closed[0],opened[-1])
            self.assertAlmostEqual(closed[-1],start)
            self.assertTrue(any(start<h<opened[-1] for h in closed))

    def test_clipped_switch_does_not_leave_an_orphan_thumb(self):
        c=self.c
        c.x0,c.x1=20.,340.
        c.clip=(c.y-4,c.y+100)
        self.p._switch(c,"Bloom",("glare",),True)
        self.assertEqual(c.calls,[])

    def test_notice_copy_and_wrapping(self):
        camera='No camera found in scene "Scene" (used in compositor)'
        self.assertEqual(self.p._notice_copy(camera),("No active camera","Set a camera for scene “Scene”."))
        self.assertEqual(self.p._notice_copy("No camera found in scene"),("No active camera","Set the scene’s active camera."))
        self.c.fit=lambda s,w,size:s if len(s)<=w else s[:w-1]+"…"
        lines=lambda s,d="",w=25:self.p._notice_lines(self.c,s,d,w)
        self.assertEqual(lines("Render failed. Check the active view."),("Render failed.","Check the active view."))
        self.assertEqual(lines("Short message"),("Short message",""))
        self.assertEqual(lines("First\nSecond"),("First","Second"))
        self.assertEqual(lines("Select another output folder"),("Select another output","folder"))
        title,name=lines("Image saved","Camera test with a very long filename.001.png")
        self.assertTrue(name.endswith(".001.png") and len(name)<=25)
        self.assertEqual(lines("No active camera","Set a camera for scene “"+"A"*60+"”.",34)[1],"Set the scene’s active camera.")

    def test_notice_fades_in_place_and_releases_capture(self):
        from unittest.mock import patch
        rect=(16,720,360,64)
        self.ui.box=self.ui.side_box=self.ui.advanced_box=self.ui.sheet_box=None
        for field in ("box","side_box","advanced_box","sheet_box"):
            for depth,alpha in ((0,1.),(6,.625),(12,.25),(60,.25),(0,1.)):
                setattr(self.ui,field,(376-depth,720,200,90))
                self.assertAlmostEqual(self.p._notice_opacity(rect,1.),alpha)
                self.ui.notice_boxes=[]
                self.ui.hits.clear()
                self.c.calls.clear()
                with patch.dict(self.env,_badge=lambda *a: None):
                    card=self.p._notice_card(self.c,("Render","",False,"render_now",None),1.,True,
                                        self.ui.time,16,784,360,64,360,64)
                self.assertFalse(self.ui.hits)
                self.p._resolve_notices([card],1.)
                self.ui.time+=.016
                spring=self.ui.anim.channels[card[1]]
                self.assertAlmostEqual(spring.target,alpha)
                if depth==6:self.assertTrue(alpha<spring.sample(self.ui.time)<1.)
                self.assertEqual(self.c.calls[0][1][:4],rect)
                self.assertEqual(self.ui.notice_boxes,[] if depth else [rect])
                self.assertEqual(bool(self.ui.hits),not depth)
                self.assertEqual(self.c.alpha,1.)

    def test_notice_actions_retire_before_the_surface(self):
        from unittest.mock import patch
        for offer,keys in (("passes",[("passes",)]),("render_now",[("render_now",)]),
                           ("install_update",[("install_update","v"),("dismiss_version","v")]),
                           (None,[])):
            for live in (True,False):
                self.c.calls.clear()
                self.ui.notice_boxes = []
                self.ui.hits.clear()
                with patch.dict(self.env,_badge=lambda *a: None,_pass_line=lambda *a: None):
                    card=self.p._notice_card(self.c,("Test","Detail",False,offer,"v"),1.,live,
                                        1.,16,784,360,64,360,64)
                self.p._resolve_notices([card],1.)
                self.assertEqual(self.ui.notice_boxes,[(16,720,360,64)])
                self.assertEqual([a[0] for a in self.ui.hits],keys if live else [])
                self.assertEqual(self.c.alpha,1.)

    def test_menu_organisms_use_visible_items_for_layout_and_capture(self):
        from unittest.mock import patch
        self.c.clip = None
        self.ui.sheet_scroll = 0
        anchor = (360, 250, 220, 40)
        with patch.dict(self.env, _menu_geometry=lambda *a: None,
                        _menu_surface=lambda c,*a,**kw: c.shape(*a,**kw),
                        _scroll_offset=lambda channel,target,*a: target,
                        _icon=lambda *a,**kw: None):
            def draw(key, items, selected=None):
                self.c.calls.clear()
                self.ui.sheet = (key,"Test",items,selected,anchor)
                self.p._draw_sheet_content(self.c,None)
                return [a[1] for a in self.c.calls if a[0]=="hit" and a[1][0][0]=="option"]
            items = [("SOLID","Solid Fill"),("GRADIENT","Gradient Fill"),("IMAGE","UV Image")]
            hits = draw(("addlayer",), items)
            self.assertEqual([a[1][2] for a in self.c.calls if a[0]=="text"], [v for _,v in items])
            self.assertEqual(hits[0], (("option",0),368,378,204,34))
            self.assertEqual(self.c.calls[0][1][3],126)
            for path in (("picture",),("mask",0)):
                for hover in (None,("option",2)):
                    self.ui.hover=hover
                    draw(("more",)+path+("layer:0",),[("copy","Duplicate"),("toggle","Disable"),("delete","Delete")])
                    self.assertEqual([a[1][3] for a in self.c.calls if a[0]=="text"],
                                     [design.TEXT,design.TEXT,design.ERROR])
            for menu in (("looks",),("recipes",)):
                self.assertEqual(len(draw(menu,[(0,""),(1,"")])),2)
                self.assertEqual([a[1][2] for a in self.c.calls if a[0]=="text"],
                                 ["Save As…","Open Folder"])
            self.ui.sheet_scroll = -1
            hits = draw(("choice","mode"), [(i,str(i)) for i in range(50)], 30)
            self.assertEqual(hits[len(hits)//2][0], ("option",30))
            self.assertEqual(self.ui.sheet_scroll_max,50-len(hits))
            self.assertEqual(hits[0][2],hits[1][2]+hits[1][4])

    def test_option_cells_preserve_continuous_preview_and_picker_close(self):
        from unittest.mock import patch
        for u in (.65, 1., 1.1388888, 2.):
            c = Canvas(u, self.ui)
            with patch.dict(self.env, _icon=lambda *args: None):
                for i in range(3):
                    self.p._option_cell(c, ("option", i), 0, (90-38*i)*u, 170*u,
                                        "Screen", i == 1, continuous=True)
                hits = [call[1] for call in c.calls if call[0] == "hit"]
                self.assertEqual(len(hits), 3)
                for top, bottom in zip(hits, hits[1:]):
                    self.assertAlmostEqual(top[2], bottom[2]+bottom[4])
                for enabled in (True, False):
                    c.calls.clear()
                    self.p._option_cell(c, ("wheel_type","RGB"), 0, 0, 170*u, "RGB",
                                        True, wheel=True, enabled=enabled)
                    self.assertEqual(sum(call[0]=="hit" for call in c.calls), int(enabled))
                    self.assertAlmostEqual(c.calls[0][1][2], 158*u)
                    self.assertAlmostEqual(c.calls[0][1][5], 12*u)

    def test_list_capture_is_independent_of_lift_and_landing(self):
        for layer in (False, True):
            key = ("selectlayer", 1) if layer else ("mask", 1)
            for lift, moving in ((0., False), (.75, False), (0., True)):
                if not layer and (lift or moving): continue
                self.c.calls.clear()
                self.p._list_cell(self.c, key, 20, 200, 320, design.PANEL, True,
                                  layer=layer, lift=lift, moving=moving)
                hit = self.c.calls[-1]
                self.assertEqual(hit, ("hit", (key,8,200,344,48,(200,52)) if layer
                                      else (key,8,200,344,36)))

    def test_menu_frame_and_standard_action_bounds(self):
        from unittest.mock import patch
        for width, outlined, radius in ((170,False,18),(222,True,18),(320,True,28),(360,True,32)):
            self.c.calls.clear()
            with patch.dict(self.env, _menu_geometry=lambda *a: None,
                            _menu_surface=lambda c,*a,**kw: c.shape(*a,**kw)):
                self.p._menu_frame(self.c, 10, 20, width, 126, (0,0,20,20),
                                   ("image",), outlined=outlined)
            self.assertEqual(self.c.calls[0][1][-1], radius)
            self.assertEqual(self.c.calls[-1], ("hit", (("background",),10,20,width,126)))
        for key in (("open_dir",), ("move_image",1)):
            self.p._button(self.c, 10, 320, 20, "Action", key)
            self.assertEqual(self.c.calls[-1], ("hit", (key,10,20,320,40)))

    def test_control_rows_keep_hit_bounds_during_capture(self):
        state = SimpleNamespace(level_black=0., level_middle=1., level_white=100.)
        for u in (.65, 1., 1.1388888, 1.5, 2.):
            c = Canvas(u, self.ui)
            c.x0, c.x1 = 20*u, 340*u
            for step in range(32):
                c.calls.clear()
                c.y = 520*u
                self.ui.time += 1/120
                self.ui.hover = ("glare",) if step < 16 else ("level","level_middle")
                self.ui.press = self.ui.hover if 4 <= step < 24 else None
                self.ui.switch_drag = (0., step/16, True)
                self.p._switch(c, "Bloom", ("glare",), True)
                self.p._level_row(c, state)
                fixed = [call for call in c.calls if call[0] in ("text", "hit")]
                if not step:
                    resting = fixed
                    hits = [args for kind,args,*_ in fixed if kind == "hit"]
                    self.assertEqual(len(hits), 4)
                    self.assertEqual(hits[0][-1], (1., 16*u))
                    for i, hit in enumerate(hits[1:]):
                        self.assertAlmostEqual(hit[1], (20+i*112)*u)
                        self.assertEqual(hit[3:5], (96*u, 40*u))
                self.assertEqual(fixed, resting)
            c.dry = True
            c.calls.clear()
            y = c.y
            self.p._switch(c, "Bloom", ("glare",), False)
            self.p._level_row(c, None)
            self.assertAlmostEqual(y-c.y, 110*u)
            self.assertFalse(c.calls)

    def test_levels_bind_only_the_selected_object(self):
        state = SimpleNamespace(level_black=10., level_middle=1.5, level_white=90.)
        self.c.x0, self.c.x1 = 20., 340.
        self.p._level_row(self.c, state, 3)
        hits = [args[0] for kind,args,*_ in self.c.calls if kind == "hit"]
        self.assertEqual(hits, [("level","mask",3,prop)
                               for prop in ("level_black","level_middle","level_white")])
        self.assertEqual(self.p._key_slider(hits[1]), ("slider","mask",3,"level_middle"))
        self.assertEqual(self.p._key_slider(("level","level_white")), ("slider","picture","level_white"))

    def test_slider_mixed_and_single_use_same_value_and_rail_bounds(self):
        from unittest.mock import patch
        spec = ("exposure","Exposure",-3.,3.,"%+.2f")
        owner = SimpleNamespace(exposure=1.25, id_data=SimpleNamespace(crypto_color=None),
                                bl_rna=SimpleNamespace(properties={"exposure":SimpleNamespace(default=0.)}))
        c = self.c
        c.owner = lambda path: owner
        c.x0, c.x1, c.clip = 20, 340, None
        for mixed in (False, True):
            c.calls.clear()
            c.y = 420
            with patch.dict(self.env, ADJUSTMENT_SPECS={spec}, _mixed=lambda *_: mixed, _icon=lambda *_a, **_kw: None):
                self.p._slider(c, ("mask",0), spec)
            self.assertEqual([args[2] for op,args,*_ in c.calls if op == "text"],
                             ["Exposure", "Mixed" if mixed else "+1.25"])
            self.assertEqual([args[1:] for op,args,*_ in c.calls if op == "hit"], [
                (130,387,140,26,(138,124,-3.,3.,"%.1f")),
                (282,387,58,26,("+1.25","%.2f"))])

    def test_slider_groups_use_the_same_pitch_and_light_value_clearance(self):
        for u in (.7,1.,1.25,2.):
            c=Canvas(u,self.ui)
            c.clip=None
            for path,start,end,x in ((("picture",),20,340,138),(("light","Object","card"),50,356,157)):
                c.x0,c.x1,c.y=start*u,end*u,520.
                self.ui.hits.clear()
                owner=SimpleNamespace(gain=100.,id_data=SimpleNamespace(crypto_color=None),
                                      bl_rna=SimpleNamespace(properties={"gain":SimpleNamespace(default=100.)}))
                c.owner=lambda _:owner
                for _ in range(3):
                    self.p._slider(c,path,("gain","Gain",0.,400.,"%.1f%%"))
                rails=self.ui.hits[::2]
                for i,(_,left,bottom,w,h,data) in enumerate(rails):
                    self.assertAlmostEqual(data[0],x*u)
                    self.assertAlmostEqual(data[1],124*u)
                    self.assertAlmostEqual(bottom+h/2,520-(20+36*i)*u)
                    self.assertLessEqual(left+w,self.ui.hits[2*i+1][1]+1e-6)

    def test_keyboard_steps_and_soft_limits(self):
        for prop,limits,steps in [
                ("g_exposure",(-3,3,2),(.01,.1,1)),
                ("highlights",(-100,100,1),(.1,1,10)),
                ("g_gamma",(.2,3,2),(.01,.05,.5)),
                ("g_offset",(-.2,.2,3),(.001,.01,.1)),
                ("g_saturation",(-100,100,1),(.1,1,10)),
                ("opacity",(0,100,0),(1,1,10))]:
            start=1. if prop=="g_gamma" else 0.
            for i,step in enumerate(steps):
                v=self.p._nudge_value(prop,start,limits,1,i==0,i==2)
                self.assertAlmostEqual(v,start+step)
                self.assertEqual(self.p._nudge_value(prop,v,limits,-1,i==0,i==2),start)
                for side,limit in ((-1,limits[0]),(1,limits[1])):
                    self.assertEqual(self.p._nudge_value(prop,limit,limits,side,i==0,i==2),limit)
        self.assertEqual(self.p._nudge_value("exposure",5.,(-3,3,2),-1,False,False),4.9)
        self.assertEqual(self.p._key_slider(("amount","picture","layer:1")),("slider","picture","layer:1","opacity"))
        self.assertEqual(self.p._key_limits(("level","level_white"),None),(0.,255.,0))

    def test_entry_arrows_in_display_units(self):
        step=self.p._entry_step_text
        self.assertEqual(step("−0,01","g_exposure",(-3,3,2),1,True,False),"0.00")
        self.assertEqual(step("98%","opacity",(0,100,1),1,False,True),"100.0")
        self.assertEqual(step("88.0","opacity",(0,100,1),-1,True,False),"87.9")
        self.assertEqual(step("255","level_white",(0,255,0),-1,False,True),"245")
        self.assertEqual(step("1","min_pixels",(1,2147483647,0),-1,False,False),"1")
        for t in ("", "-", "NaN", "inf", "1e500", "1.5"):
            with self.assertRaises(ValueError):
                step(t,"min_pixels",(1,2147483647,0),1,False,False)
        for kind in ("hex","name","preset","wheel"):
            self.assertIsNone(self.p._entry_step_spec(dict(kind=kind,target=(None,None)),self.ui))

    def test_horizontal_grip_keeps_rail_center(self):
        key = ("gpoint","picture","layer:0","color_a")
        self.ui.press = key
        gesture = self.ui.gesture = SimpleNamespace(key=key,x=0.,y=0.,edge_x=1.,edge_y=1.)
        for gesture.x in (-6.,0.,6.):
            boxes = []
            for gesture.y in (-7.,0.,7.):
                box = self.p._grip_box(self.c,key,30,20,18,18,horizontal=True)
                self.assertAlmostEqual(box[1]+box[3]/2,29.)
                boxes.append(box)
            self.assertEqual(len(set(boxes)),1)

    def test_scrub_data_and_hit_padding(self):
        c = self.c
        self.p._stop_percent(c, ("pos",), 5, 20, 46, .113, ("Position","%.1f%%"))
        self.p._stop_percent(c, ("opacity",), 80, 20, 60, .17, ("Stop opacity","%.0f%%"))
        self.assertEqual([call[2]["dash"] for call in c.calls if call[0]=="shape"], [-4.113,-4.17])
        self.p._scrub_cell(c, ("amount",), (10,8,64,32), .5, "50%", 12,
                           data=(10,64), hit_box=(10,5,64,38))
        self.p._scrub_cell(c, ("wheel_channel",0), (12,12,77,38), .5, "180", prefix="H", data=77)
        self.assertEqual([args[1:] for kind,args,*_ in c.calls if kind == "hit"], [
            (5,23,46,26,("Position","%.1f%%")), (80,23,60,26,("Stop opacity","%.0f%%")),
            (10,5,64,38,(10,64)), (12,12,77,38,77)])

    def test_action_hit_and_label_are_stable(self):
        key = ("copy_image",)
        for step in range(60):
            self.ui.time += 1/120
            self.ui.hover = key if 2 <= step < 36 else None
            self.ui.press = key if 9 <= step < 18 else None
            self.p._action_atom(self.c, key, 20, 10, 80, "Copy", design.PILL)
            self.assertEqual(self.c.calls[-1], ("hit", (key, 20, 10, 80, 40)))
            self.assertEqual(self.c.calls[-2][1][:3], (60, 25, "Copy"))
        self.assertGreater(len({args[2] for op, args, *_ in self.c.calls if op == "shape"}), 5)
        self.c.calls.clear()
        self.p._action_atom(self.c, key, 20, 10, 80, "Copy", design.PILL, hit=False)
        self.assertFalse(any(call[0] == "hit" for call in self.c.calls))

    def test_copy_shimmer_never_dims_label(self):
        for strength in (0., .25, 1., .6, 0.):
            self.p._action_atom(self.c, ("copy_image",), 20, 10, 80, "Copy", design.PILL,
                                shimmer=(.3, strength))
            self.assertEqual(self.c.calls[-2][1][:4], (60, 25, "Copy", design.TEXT))

    def test_stretched_slider_and_halo_keep_semicircular_ends(self):
        from unittest.mock import patch
        for width, height in ((32, 18), (18, 32)):
            self.c.calls.clear()
            with patch.dict(self.env, {
                "_rail_grip": lambda *_: (15, 20, width, height),
                "_ease": lambda *_: 1., "_arrival": lambda *_: 0., "_bubble": lambda *_: 0.,
            }):
                self.p._slider_grip(self.c, ("exposure",), True, 30, 20, 0, False)
            self.assertEqual(len(self.c.calls), 2)
            for kind, (x, y, w, h, color, radius), _ in self.c.calls:
                self.assertEqual(kind, "shape")
                self.assertEqual((x + w/2, y + h/2), (15 + width/2, 20 + height/2))
                self.assertEqual(2*radius, min(w, h))

    def test_slider_focus_has_only_one_outer_ring(self):
        from unittest.mock import patch
        key=("slider","picture","g_exposure")
        self.ui.slider_focus=key
        with patch.dict(self.env,{"_rail_grip":lambda *_:(15,20,16,16),
                                  "_ease":lambda *_:1., "_arrival":lambda *_:0., "_bubble":lambda *_:0.}):
            self.p._slider_grip(self.c,key,False,30,20,0,False)
        self.assertEqual([call[1][4] for call in self.c.calls],[design.FILLED,design.TEXT])
        self.assertFalse(any("edge" in call[2] for call in self.c.calls))

    def test_background_setting_icons(self):
        from unittest.mock import patch
        bg = SimpleNamespace(enabled=True, include_output=False, image=None, color_a=(1., .5, 0.))
        ctx = SimpleNamespace(scene=SimpleNamespace(ccb_preview=bg, crypto_color=None))
        self.ui.upload_error = None
        for paint, icons in (("GRADIENT", []), ("IMAGE", ["upload"]), ("SOLID", ["bucket"])):
            bg.paint = paint
            c = Canvas(1., self.ui)
            c.x0, c.x1 = 20, 340
            drawn = []
            with patch.dict(self.env, _icon=lambda c,name,x,*a,**kw: drawn.append((name,x)),
                            ops=SimpleNamespace(lighting_for=lambda scene: None),
                            _gradient=lambda *_: None, _field=lambda *_: None):
                self.p._background_controls(c, ctx)
            self.assertEqual(drawn, [(name,32) for name in ["custom_equalizer", *icons]])
            labels=[args[:3] for op,args,*_ in c.calls if op=="text"]
            self.assertEqual([label for _,_,label in labels[:3]],["Enable Override","Include in Output","Type"])
            self.assertEqual(labels[0][1]-labels[1][1],design.SWITCH_STEP)
            self.assertEqual(labels[2][0],48)

    def test_setting_rows_use_resting_field_bounds(self):
        for u in (.65, 1., 1.1388888, 1.5, 2.):
            c = Canvas(u, self.ui)
            c.x0, c.x1 = 20*u, 340*u
            c.dry = True
            key = ("view",)
            self.p._setting_row(c, "View Transform", "ACES 2.0", key)
            self.assertAlmostEqual(c.y, 520-48*u)
            self.assertFalse(c.calls)
            c.dry = False
            self.p._setting_row(c, "View Transform", "ACES 2.0", key)
            self.assertAlmostEqual(c.y, 520-96*u)
            self.assertEqual(c.calls[0][1][:3], (20*u, c.y+19*u, "View Transform"))
            self.assertEqual(c.calls[-1], ("hit", (key, c.x1-170*u, c.y+4*u, 170*u, 40*u)))
            c.calls.clear()
            self.p._setting_row(c, "Storage Used", "2.0 GB")
            self.assertEqual([op for op, *_ in c.calls], ["text", "text"])
            y = c.y
            self.p._setting_field(c, 344*u, 60*u, "HSV", ("wheel_mode",))
            self.assertEqual(c.y, y)
            self.assertAlmostEqual(c.calls[-1][1][1], 174*u)

    def test_color_fields_share_the_same_geometry_and_roles(self):
        from unittest.mock import patch, Mock
        with patch.dict(self.env,_icon=Mock()):
            for u in (.7,1.,1.25,2.):
                for key in (("solidpick","bg",0),("glarepick",),("selection_color","card")):
                    c=Canvas(u,self.ui)
                    c.x0,c.x1=20*u,340*u
                    self.p._color_row(c,key,(.2,.4,.6))
                    chip, = [call for call in c.calls if call[0]=="shape" and call[1][4]==(.2,.4,.6,1.)]
                    self.assertEqual(len(chip[1]), 6)
                    self.assertEqual(chip[2]["edge"], (*design.TEXT[:3],design.SWATCH_RIM))
                    self.assertEqual(chip[2]["dash"],-1.)
                    self.assertEqual(c.calls[-1],("hit",(key,c.x1-170*u,c.y+4*u,170*u,40*u)))
                    self.assertIn("#336699",[a[1][2] for a in c.calls if a[0]=="text"])

    def test_inline_warnings_share_gutters_axis_and_action_bounds(self):
        from unittest.mock import patch
        rows=[(*notices.RENDER,None,"","render"),
              ("No Objects in the Scene","Add a mesh to start",("notice_action","add_mesh"),"Add","info"),
              ("No Cryptomatte Data","Enable missing passes",("passes",),"Enable","stacks"),
              ("Image Unavailable","Choose another file.",("notice_action","browse","bg"),"Browse","error")]
        for u in (.65,1.,1.1388888,1.75,2.):
            for width in (360,408):
                for title,hint,key,label,glyph in rows:
                    c=Canvas(u,self.ui)
                    c.pw=width*u
                    c.dry=True
                    self.p._inline(c,title,hint,key,label,glyph)
                    measured=c.y
                    self.assertFalse(c.calls)
                    c.y,c.dry=520.,False
                    self.ui.hits.clear()
                    with patch.dict(self.env,_icon=lambda *a,**kw:None):
                        self.p._inline(c,title,hint,key,label,glyph)
                    self.assertAlmostEqual(c.y,measured)
                    shapes=[a for op,a,*_ in c.calls if op=="shape"]
                    self.assertEqual(len(shapes),1+bool(key))
                    x,y,w,h=shapes[0][:4]
                    self.assertAlmostEqual(x-c.px,16*u)
                    self.assertAlmostEqual(y+h/2,c.y+20*u)
                    self.assertEqual(w,h)
                    text=[a for op,a,*_ in c.calls if op=="text"][-2:]
                    self.assertEqual([a[2] for a in text],[title,hint.rstrip(".")])
                    self.assertAlmostEqual(text[0][0]-x-w,12*u)
                    self.assertAlmostEqual(text[0][1]-text[1][1],20*u)
                    if key:
                        (action,bx,by,bw,bh),=self.ui.hits
                        self.assertEqual(action,key)
                        self.assertAlmostEqual(by+bh/2,y+h/2)
                        self.assertAlmostEqual(c.px+c.pw-bx-bw,16*u)
                    else:self.assertFalse(self.ui.hits)

    def test_lighting_is_validated_once_per_draw_including_missing_data(self):
        from unittest.mock import Mock, patch
        scene,source=object(),object()
        ops=Mock()
        ops.lighting_for.side_effect=[None,source]
        with patch.dict(self.env,ops=ops):
            for expected in (None,source):
                c=Canvas(1.,self.ui)
                for _ in range(4):
                    self.assertIs(self.p._frame_lighting(c,scene),expected)
        self.assertEqual(ops.lighting_for.call_count,2)

    def test_lighting_notices_offer_actions_only_when_available(self):
        from unittest.mock import patch
        settings=SimpleNamespace(id_data=SimpleNamespace(render=SimpleNamespace(engine="CYCLES")),
                                 light_pass=False)
        ops=SimpleNamespace(reading=False,rendering=lambda:False,
                            lighting_unavailable=lambda scene:"Return to rendered frame 3")
        with patch.dict(self.env,ops=ops):
            notice=self.p._light_notice
            self.assertEqual(notice(settings,None)[2],("notice_action","light_setup"))
            ops.reading=True
            self.assertIsNone(notice(settings,None)[2])
            ops.reading=False
            settings.light_pass=True
            self.assertEqual(notice(settings,None)[1],"Return to rendered frame 3")
            source=SimpleNamespace(transmission=False)
            self.assertEqual(notice(settings,source,setup=True)[2],("notice_action","render_now"))
            source.transmission=True
            self.assertIsNone(notice(settings,source,setup=True))
            settings.id_data.render.engine="OTHER"
            self.assertIsNone(notice(settings,None)[2])

    def test_inline_error_and_input_bounds(self):
        from unittest.mock import patch
        self.env["_draw_input"] = lambda c, e, box, size: c.calls.append(("input", box, size))
        for kind, h, inset, size in (("amount", 40, 4, 14), ("slider_number", 26, 0, 13),
                                     ("area_px", 40, 0, 14), ("wheel_channel", 38, 0, 14)):
            key = (kind,)
            self.ui.hits = [(key, 10., 50., 64., h, None)]
            entry = dict(confirm=False, key=key, error="Invalid number")
            with patch.dict(self.env,_icon=lambda *a,**kw:None):
                self.p._draw_entry(self.c, entry)
            self.assertEqual(self.c.calls[-5], ("input", (10, 50+inset, 64, h-2*inset), size))
            self.assertEqual(self.c.calls[-2][1][2], "Check Your Entry")
            self.assertEqual(self.c.calls[-1][1][2], "Invalid number")
            self.assertEqual(self.c.u, 1.)


if __name__ == "__main__":
    unittest.main()
