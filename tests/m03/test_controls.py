"""Record draw calls without GPU access, using the real button/scrub springs."""
import ast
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


class Canvas:
    dry = False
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
    _action_atom _text_button _circle_action _button_motion _elastic _hover _ease _gap _footer _tool_alpha _resolve_notices _line_opacity
    _act _retire_hits _inspector_progress _show_inspector _inspector_window _draw_advanced _advanced_origin
    _free_window _window_shift _wheel_slot _wheel_reservation _place_window _wheel_active _window_release
    _window_position _manual_windows _wheel_open
    _section _reveal _sliders _selection_controls _selection_palette _selection_hint _selection_mask_path _mask_detail _mask_tab _marked
    _lift _pulse _checkbox _eye _indicator_pair _tool_header _field_shell _field
    _setting_field _setting_row _color_row _color_chip _field_open _icon_label _input_box _draw_entry _grip_radii _flex _grip_box _scrub_capsule _progress
    _percent_label _number_hover _slider_grip _rail_grip _arrival _bubble
    _switch _switch_atom _control_label _scrub_cell _stop_percent _level_row _unit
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
    env = dict(vars(design), design=design, notices=notices, motion=motion, math=math, re=re,
               _copy_shimmer=lambda _: (.2, .8), _percent_height=lambda size: size*.7,
               _chevron=lambda *_: None,
               _wheel_active=lambda _: False, _width=lambda text, size: len(text)*size*.6,
               ADJUSTMENT_SPECS=frozenset())
    exec(compile(ast.Module(nodes, []), "panel.py", "exec"), env)
    return SimpleNamespace(**env), env


def view_for(env):
    view = SimpleNamespace(anim=motion.Runtime(native, lambda _: None, lambda: view.time),
                           time=1., region=1, tab="mask", wipe=None, press=None, hover=None, hits=[],
                           adjustments=True, sheet=None, box=None, side_box=None, advanced_box=None, sheet_box=None, gesture=None)
    env["ui"] = view
    return view


class ControlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p, cls.env = panel_functions((ROOT / "panel.py").read_text(encoding="utf-8"))

    def setUp(self):
        self.ui = view_for(self.env)
        self.c = Canvas(1., self.ui)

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
            self.assertEqual(c.alpha,1.)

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

    def test_picker_moves_the_whole_row_then_rebounds_without_drift(self):
        for u in (.7,1.,1.35):
            c, ui = Canvas(u,self.ui), self.ui
            c.width,c.height = 1600*u,850*u
            keys = ("main_drag",),("side_drag",),("advanced_drag",)
            homes = [tuple(v*u for v in (x,260,360,560)) for x in (1212,844,476)]
            state = {"source":homes[0]}
            picker = self.p._wheel_slot(c,state,(1310*u,570*u,20*u,20*u))
            self.assertAlmostEqual(picker[0],844*u)
            def sample(slot):
                ui.time += 1/120
                c.window_slots = [slot] if slot else None
                xs = []
                for key,home in zip(keys,homes):
                    box,x,rest = self.p._window_pose(c,key,*home)
                    self.assertEqual(rest[:4],box)
                    self.assertAlmostEqual(box[1],home[1])
                    xs.append(round(x/u,4))
                return xs
            home = sample(None)
            for _ in range(2):
                self.assertEqual(sample(picker),home)
                out = [sample(picker) for _ in range(72)]
                self.assertEqual(out[-1],[1212,476,108])
                self.assertTrue(any(476 < row[1] < 840 for row in out))
                back = [sample(None) for _ in range(72)]
                self.assertEqual(back[-1],home)
                for i in (1,2):
                    peak = max(row[i] for row in back)-home[i]
                    self.assertTrue(3 < peak < 24,peak)
            manual = (1212*u,260*u,360*u,504*u)
            shifted = [sample(manual) for _ in range(72)]
            self.assertEqual(shifted[-1],[844,476,108])
            for _ in range(72):sample(None)

    def test_picker_vertical_fallback_and_reversal(self):
        c,ui = self.c,self.ui
        c.width,c.height = 760,1100
        key = ("advanced_drag",)
        def place(opened):
            c.window_slots = [(8,570,360,504),(376,280,360,794)] if opened else None
            return self.p._window_pose(c,key,8,710,360,364)[0]
        home = place(False)
        self.assertEqual(place(True),home)
        ui.time += .055
        moving = place(True)
        self.assertLess(moving[1],home[1])
        self.assertEqual(place(False),moving)
        ui.time += .032
        self.assertEqual(place(False),place(True))
        ui.time += .7
        self.assertEqual(place(True),(8,198,360,364))
        place(False)
        ui.time += .7
        self.assertEqual(place(False),home)

    def test_dragging_each_window_keeps_picker_layout_until_dismissed(self):
        c,ui = self.c,self.ui
        c.width,c.height = 1600,850
        ui.window_flights = {}
        keys = ("main_drag",),("side_drag",),("advanced_drag",),("wheel_drag",)
        ui.sheet = (("colorwheel",),"Color",[],{"position":(1212,260)},(1300,520,20,20))
        def frame():
            ui.time += 1/120
            c.window_slots = [self.p._wheel_reservation(c,ui.sheet)] if ui.sheet else None
            for key,field,box,home in zip(keys,("main_position","side_position","advanced_position"),
                                         ("box","side_box","advanced_box"),(1212,844,476)):
                x,top = getattr(ui,field,(home,764))
                setattr(ui,box,self.p._window_pose(c,key,x,top-504,360,504)[0])
            if ui.sheet:
                slot = self.p._wheel_slot(c,ui.sheet[3],ui.sheet[4])
                ui.sheet_box = self.p._window_pose(c,keys[-1],*slot)[0]
            return [b[:2] for b in (ui.box,ui.side_box,ui.advanced_box,ui.sheet_box)]
        for _ in range(90):before = frame()
        self.assertEqual([x for x,y in before],[844,476,108,1212])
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

    def test_fill_drag_across_stack_threshold_does_not_move_advanced(self):
        from unittest.mock import Mock, patch
        c,ui = self.c,self.ui
        ui.advanced_position = None
        c.alpha,c.width = 1.,1600
        with patch.dict(self.env,gpu=Mock(),_tool_window=lambda c,box,*args:box):
            for left in (844,800,400,322,10,1060):
                if left!=844:self.p._place_window(("side_drag",),left,250,360,460,1.)
                for _ in self.p._inspector_window(c,"inspector","Fill",(left,710),360,460,1.,False):
                    pass
                self.assertEqual(self.p._advanced_origin(c,1212,710,360),(476,710))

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
        self.assertEqual(state["fixed"],{("advanced_drag",):ui.advanced_box})
        slot = self.p._wheel_reservation(c,ui.sheet)
        self.assertEqual(slot,self.p._wheel_slot(c,state,anchor))
        self.assertEqual(slot[0],476)
        ui.sheet = None
        self.p._show_inspector("inspector",None)
        for _ in range(90):
            ui.time += 1/120
            box,_,_ = self.p._window_pose(c,("side_drag",),844,260,360,504)
        self.assertEqual(box[0],476)

    def test_pinned_advanced_precedes_automatic_row_and_survives_other_drags(self):
        c,ui = self.c,self.ui
        c.width,c.height = 1600,850
        pinned = (844,260,360,504)
        ui.advanced_box = pinned
        ui.advanced_position = (844,764)
        state = {"position":(1212,260),"fixed":self.p._manual_windows()}
        ui.sheet = (("colorwheel",),"Color",[],state,(1300,520,20,20))
        def frame():
            ui.time += 1/120
            c.window_slots = [self.p._wheel_reservation(c,ui.sheet),*state["fixed"].values()]
            x,top = getattr(ui,"main_position",(1212,764))
            ui.box = self.p._window_pose(c,("main_drag",),x,top-504,360,504)[0]
            ui.side_box = self.p._window_pose(c,("side_drag",),844,260,360,504)[0]
            ui.advanced_box = self.p._window_pose(c,("advanced_drag",),*pinned)[0]
            self.assertEqual(ui.advanced_box,pinned)
        for _ in range(90):frame()
        self.assertEqual((ui.box[0],ui.side_box[0]),(476,108))
        ui.press = ("main_drag",)
        ui.gesture = SimpleNamespace(held=True,key=ui.press)
        ui.window_samples = [(ui.time,*ui.box[:2])]
        for x in range(480,1041,8):
            ui.window_samples.append((ui.time,x,260))
            self.p._place_window(ui.press,x,260,360,504,1.)
            frame()
            self.assertEqual(ui.side_box[0],108)

    def test_overlap_drop_keeps_momentum_and_stays_fixed_on_picker_reopen(self):
        c,ui = self.c,self.ui
        c.width,c.height = 1600,850
        ui.window_flights = {}
        key = ("main_drag",)
        def picker():
            return (("colorwheel",),"Color",[],{"position":(844,240)},(1280,480,22,22))
        def frame():
            c.window_slots = [self.p._wheel_reservation(c,ui.sheet)] if ui.sheet else None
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

    def test_drag_regrabs_visible_shift_and_cancel_returns_from_release(self):
        c,ui = self.c,self.ui
        c.width = 1600
        key = ("side_drag",)
        def place(left=844):
            c.window_slots = [(844,260,360,504)]
            return self.p._window_pose(c,key,left,260,360,504)[0][0]
        place()
        ui.time += .05
        grab = place()
        ui.press = key
        ui.gesture = SimpleNamespace(key=key,held=True)
        ui.window_samples = [(ui.time,grab,260)]
        ui.time += .1
        self.assertAlmostEqual(place(),grab)
        ui.window_samples.append((ui.time,grab+1,260))
        released = place(grab+1)
        self.assertLessEqual(abs(released-grab),1)
        ui.gesture = ui.press = None
        self.assertAlmostEqual(place(),released)
        ui.time += .65
        self.assertAlmostEqual(place(),476)

    def test_advanced_follows_opening_fill_without_second_spring(self):
        self.c.width = 1600
        for left in (844,800,670,530,476):
            self.ui.time += 1/60
            box,_,_ = self.p._window_pose(self.c,("advanced_drag",),left,260,360,504,(844,260))
            self.assertEqual(box[0],left)
        # A long light-pass label can widen Advanced Edit beyond WIDTH.
        self.p._place_window(("advanced_drag",),476,260,372,504,1.)
        self.assertEqual(self.ui.advanced_position,(476,764))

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
        for title,count in (("Color",3),("Gradient Fill",2),("Advanced Edit",1)):
            for progress in (0.,.1,.34,.7,1.,1.04):
                phase,trim,bend=self.p._tool_fold(title,False,title,count,1.,progress)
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

    def test_fill_reserves_the_same_space_while_opening_and_closing(self):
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
            self.assertGreater(math.dist(closing[0],closing[-1]),300)
            self.assertLess(max(map(math.dist,closing,closing[1:])),35)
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
                        # The slider heading gives back 8 units as the body opens.
                        extra = (design.HEADER_INSET-8)*phase if i<2 else 0.
                        self.assertAlmostEqual(y-c.y,((3-i)*54+extra)*u)

    def test_open_selection_palette_gutters_and_hit_rows(self):
        from unittest.mock import Mock, patch
        ui = self.ui
        ui.pick = None
        colors = [(j/8.,.5,.5) for j in range(8)]
        rule = SimpleNamespace(source_color=colors[0], replacement=colors[1])
        item = SimpleNamespace(selection_index=0, name="Test")
        settings = SimpleNamespace(layer="layer", items=[item], index=0, id_data=None)
        session = SimpleNamespace(mixer=SimpleNamespace(palettes=[colors]),
                                  influence=[{"diffuse_direct":1.}])
        palette = SimpleNamespace(LIMIT=8, display=lambda rgb:rgb)
        with patch.dict(self.env, ops=SimpleNamespace(lighting_for=lambda _:session),
                        selection_colors=palette, _icon=Mock(), _SELECTION_SLIDERS=()):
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
                    self.assertAlmostEqual(texts["Selection Colors"]-(y+h/2),30*u)
                    if item.selections:
                        rx,ry,rw,rh = hits["selection_color"]
                        self.assertEqual((rw,rh),(design.SETTING_WIDTH*u,design.FIELD_HEIGHT*u))
                        self.assertAlmostEqual(rx+rw,c.x1)
                        self.assertAlmostEqual(y-(ry+rh),design.HEADER_INSET*u)
                        self.assertAlmostEqual(hits["selection_remove"][1]-bottom,design.HEADER_INSET*u)
                    else:
                        baseline = texts["Choose a swatch or sample the object"]
                        self.assertAlmostEqual(y+h/2-baseline,40*u)
                        self.assertAlmostEqual(baseline-bottom,20*u)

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
                                      else (key,8,200,344,40)))

    def test_menu_frame_and_compact_action_bounds(self):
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
            self.assertEqual(self.c.calls[-1], ("hit", (key,10,20,320,32)))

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
                        self.assertAlmostEqual(hit[1], (20+i*110)*u)
                        self.assertEqual(hit[3:5], (100*u, 38*u))
                self.assertEqual(fixed, resting)
            c.dry = True
            c.calls.clear()
            y = c.y
            self.p._switch(c, "Bloom", ("glare",), False)
            self.p._level_row(c, None)
            self.assertAlmostEqual(y-c.y, 108*u)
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
            self.assertIn("Include in Output", [args[2] for op,args,*_ in c.calls if op=="text"])
            self.assertIn((48,465,"Type"), [args[:3] for op,args,*_ in c.calls if op=="text"])

    def test_setting_rows_use_resting_field_bounds(self):
        for u in (.65, 1., 1.1388888, 1.5, 2.):
            c = Canvas(u, self.ui)
            c.x0, c.x1 = 20*u, 340*u
            c.dry = True
            key = ("preview",)
            self.p._setting_row(c, "Preview", "Live", key)
            self.assertAlmostEqual(c.y, 520-44*u)
            self.assertFalse(c.calls)
            c.dry = False
            self.p._setting_row(c, "Preview", "Live", key)
            self.assertAlmostEqual(c.y, 520-88*u)
            self.assertEqual(c.calls[0][1][:3], (20*u, c.y+16*u, "Preview"))
            self.assertEqual(c.calls[-1], ("hit", (key, c.x1-170*u, c.y+3*u, 170*u, 38*u)))
            c.calls.clear()
            self.p._setting_row(c, "Working Space", "Scene Linear")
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
                    self.assertNotIn("edge", chip[2])
                    self.assertNotIn("edge_w", chip[2])
                    self.assertEqual(c.calls[-1],("hit",(key,c.x1-170*u,c.y+3*u,170*u,38*u)))
                    self.assertIn("#336699",[a[1][2] for a in c.calls if a[0]=="text"])

    def test_inline_error_and_input_bounds(self):
        self.env["_draw_input"] = lambda c, e, box, size: c.calls.append(("input", box, size))
        for kind, h, inset, size in (("amount", 38, 3, 12), ("slider_number", 26, 0, 13),
                                     ("area_px", 44, 3, 14), ("wheel_channel", 38, 0, 14)):
            key = (kind,)
            self.ui.hits = [(key, 10., 50., 64., h, None)]
            entry = dict(confirm=False, key=key, error="Invalid number")
            self.p._draw_entry(self.c, entry)
            self.assertEqual(self.c.calls[-4], ("input", (10, 50+inset, 64, h-2*inset), size))
            self.assertEqual(self.c.calls[-2][1][2], "Check Your Entry")
            self.assertEqual(self.c.calls[-1][1][2], "Invalid number")
            self.assertEqual(self.c.u, 1.)


if __name__ == "__main__":
    unittest.main()
