"""M02 visual trajectories and preservation of the accepted release payload."""
import ast
import hashlib
import importlib.util
import math
from pathlib import Path
import sys
import zipfile

root = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("motion", root / "motion.py")
motion = importlib.util.module_from_spec(spec)
spec.loader.exec_module(motion)
# The circle stretches while the badge is still growing on the original arc.
poses = [motion.notice_pose(i/100,360.,64.) for i in range(101)]
assert poses[0] == (0.,0.,0.) and poses[-1] == (360.,64.,0.)
assert all(0 <= h <= w and 0 <= bend <= 9.6 for w,h,bend in poses)
assert all(a[0]<b[0] for a,b in zip(poses,poses[1:]))
assert all(w==h for w,h,_ in poses[:9])
assert all(w>h for w,h,_ in poses[9:])
assert all(a[1]<b[1] for a,b in zip(poses,poses[1:]))
assert poses[50][1:]==(48.,4.8) and 165<poses[50][0]<196
for i,(w,h,bend) in enumerate(poses):
    t=i/100
    assert math.isclose(bend,4.8*(4*t*(1-t))**2)
    if t>=.86:assert math.isclose(w,64*t*(2-t)+296*t)
# The stack below must slide down continuously without bouncing vertically.
offsets=[h+bend+4*i/100 for i,(_,h,bend) in enumerate(poses)]
assert all(a<b for a,b in zip(offsets,offsets[1:]))
notice=motion.Spring(0.,0.,motion.NOTICE_OPEN)
notice.aim(1.,0.,motion.NOTICE_OPEN)
frames=[motion.notice_pose(notice.sample(i/60),360.,64.) for i in range(61)]
assert max(b[0]-a[0] for a,b in zip(frames,frames[1:])) < 65
assert 360 < max(w for w,h,bend in frames) < 365
assert frames[-1] == (360.,64.,0.)
assert 360 < motion.notice_pose(1.06,360.,64.)[0] < 370
bounce=[motion.notice_rebound(i/1000) for i in range(1001)]
glyph,squash=map(list,zip(*bounce))
assert 1.10<max(glyph)<1.15 and glyph.index(max(glyph))==390
assert min(squash)<0.<max(squash) and bounce[-1]==(1.,0.)
assert all(abs(a-b)<.003 for curve in (glyph,squash) for a,b in zip(curve,curve[1:]))
for preset in (motion.NOTICE_CLOSE,motion.NOTICE_REPLACED):
    spring=motion.Spring(1.,0.,preset)
    spring.aim(0.,0.,preset)
    phases=[spring.sample(i/120.) for i in range(121)]
    assert all(0<=b<=a for a,b in zip(phases,phases[1:]))
    assert phases[-1]==0.
cases = 0
for damping in (0., .72, .78, .82, .99, .9999, .999999, .99999999, 1.,
                1.00000001, 1.000001, 1.0001, 1.01, 2.):
    for omega in (5., 34., 62., 112.):
        for dt in (0., 1e-6, 1/144, 1/60, .25, .5, 2., 60.):
            for velocity in (-40., 0., 40.):
                expected = motion.solve(3.5, velocity, -2., omega, damping, dt)
                half = motion.solve(3.5, velocity, -2., omega, damping, dt/2)
                actual = motion.solve(*half, -2., omega, damping, dt/2)
                assert all(math.isfinite(x) for x in actual)
                assert all(math.isclose(a, b, abs_tol=1e-7, rel_tol=1e-7)
                           for a, b in zip(expected, actual))
                cases += 1
for hz in (30, 60, 120, 144):
    s = motion.Spring(0., 0., motion.TRAVEL)
    s.aim(2., 0., motion.TRAVEL)
    for i in range(1, 11):
        now = i/hz
        s.sample(now)
        before = s.x, s.v
        s.aim(i % 3, now, motion.TRAVEL)
        assert before == (s.x, s.v)
        assert s.sample(now-.001) == before[0]
        assert 0. <= s.strain(.22, .10) <= .10
    s.sample(3.)
    assert not s.moving
    # Release retains capture velocity at the same timestamp.
    s.aim(1., 3., motion.FOLLOW)
    s.sample(3.015)
    before = s.x, s.v
    s.aim(0., 3.015, motion.TRAVEL)
    assert before == (s.x, s.v)
for preset in (motion.TRAVEL, motion.PRESS, motion.RELEASE, motion.HOVER, motion.POP):
    s = motion.Spring(0., 0., preset)
    s.aim(1., 0., preset)
    assert s.sample(1/120)>0.
    s.sample(.50 if preset==motion.TRAVEL else .35)
    assert abs(s.x-1.)<.003
    s.sample(2.)
    assert not s.moving
# Hover swelling and withdrawal both have a single noticeable overshoot.
for preset,start,target in ((motion.BUTTON_IN,0.,1.),(motion.BUTTON_OUT,1.,0.)):
    spring=motion.Spring(start,0.,preset)
    spring.aim(target,0.,preset)
    samples=[spring.sample(i/240) for i in range(1,121)]
    assert (max(samples)>1.05 if target else min(samples)<-.05)
    assert abs(samples[-1]-target)<.001
# Impulse is velocity-only, survives clicks shorter than one display frame,
# rebounds in the opposite direction and reaches exact rest.
impulse=motion.Spring(0.,0.,motion.BUBBLE)
impulse.impulse(64.,0.)
assert impulse.x==0. and impulse.v==64.
samples=[impulse.sample(i/240) for i in range(1,241)]
assert max(samples)>.65 and min(samples)<-.10
assert not impulse.moving
impulse.impulse(64.,1.)
impulse.sample(1.02)
before=impulse.x
impulse.impulse(64.,1.02)
assert impulse.x==before and abs(impulse.v)<=72.
impulse.sample(3.)
assert not impulse.moving
# Held tab inflates immediately and has an underdamped release.
capture=motion.Spring(0.,0.,motion.CAPTURE)
capture.aim(1.,0.,motion.CAPTURE)
assert capture.sample(.05)>.8
capture.sample(.5)
capture.aim(0.,.5,motion.CAPTURE_RELEASE)
assert min(capture.sample(.5+i/240) for i in range(1,121))<-.05
cleanup_payload = {
    # Bounded sharing of identical UV windows, checked by blender_cache_replay.
    "uv_preview.py": ("dddfaddbdf79d241c089af2bbc1e7aafa4e3d869745855354a830274b398249b",
                      "936c40597e02188fb4a7ce07b3e956fb4c97eb41afac7c7f79b27ab298325675"),
    "icons.py": ("a4c8d36a80e512600e88e3c898e61dba547e234000550736efe0a6d31a019ede",
                 "4a04470042da39c1957611cde48ed74eac2844e68a3bda572caf41d0403b53eb"),
    "tokens.py": ("3ae1872ef0eebe29f63e7a1d69b5296db8e39f26a81435d191b0c7f1dcb4efc9",
                 "66cd4ebc2ecf4e0ca2adbbbd9ffe93db533de711dcde890e3aca5a93260bbe7e"),
    "props.py": ("4338e818e0ff6154f0083f506ec10b38d51d35148188e1392ebc97bfec09c8a3",
                 "6d6fd3861f07b7930a61f222754cacf6ae6788ffdcfaa250fd4bfcbc73549344"),
    "ui.py": ("e2c8192e828ffd056c2fa9311c9e2b2b7b6d7b50a242cab839792bdbbda74b8e",
                 "e6e676ce5ad8c814639da1f8ef7d9dcae13e5f28fc33518f35ea418054a81de2"),
    "presets.py": ("c385c45285fd2d8b0deb526c0db57ba376449437cb899c1bf519a0ff4e526ec1",
                   "58a769a656b324dce1fcbc99de7650e510b02f691338f923e18030da13c1a4db"),
    "ops.py": ("f003a70e285d47b1f2e14341932e2a3345b8edc44b1f184d93331b93d38286b6",
                 "f0b596791ec5617b73c43081426e8856ef06e3bb6b6a41d60d3c227a0ed7df85"),
    "colorspace.py": ("efdd2426550861c398f348e43b5cdeb9e8f70a65bb2de86c65a08df7dac80caf",
                 "105825d32c087216b75b65a2fc9693a938106f5c6f17930bcd618f5bf6b3da5f"),
}
with zipfile.ZipFile(sys.argv[1]) as archive:
    names=archive.namelist()
    for name in names:
        if name not in ("panel.py", "drag_preview.py", "grade.py", "blender_manifest.toml", "__init__.py"):
            actual, expected = (root/name).read_bytes(), archive.read(name)
            if name.endswith((".py", ".rs", ".toml")):
                actual, expected = (data.replace(b"\r\n", b"\n") for data in (actual, expected))
            # Pin both LF-normalized payloads, including pass setup and the custom icon atlas.
            if name in cleanup_payload:
                assert (hashlib.sha256(expected).hexdigest(),
                        hashlib.sha256(actual).hexdigest()) == cleanup_payload[name], name
            else:
                assert actual == expected, name
    baseline=ast.parse(archive.read("panel.py").decode("utf-8-sig"))
    baseline_preview=ast.parse(archive.read("drag_preview.py").decode("utf-8-sig"))
    baseline_grade=ast.parse(archive.read("grade.py").decode("utf-8-sig"))
current=ast.parse((root/"panel.py").read_text(encoding="utf-8"))
def definitions(tree):
    return {node.name:ast.dump(node, include_attributes=False)
            for node in tree.body if isinstance(node, ast.FunctionDef)}
from types import SimpleNamespace
flex=next(node for node in current.body if isinstance(node,ast.FunctionDef) and node.name=="_flex")
gesture=SimpleNamespace(key=("tab",0),x=-5.,y=6.,edge_x=-1.,edge_y=1.)
namespace={"ui":SimpleNamespace(gesture=gesture),"motion":motion}
exec(compile(ast.Module(body=[flex],type_ignores=[]),"<flex>","exec"),namespace)
geometry=namespace["_flex"]
canvas=SimpleNamespace(u=1.)
rect=(10.,20.,100.,32.)
left=geometry(canvas,gesture.key,*rect,strength=1.55,horizontal=True)
assert left[0]<rect[0]
assert abs(left[1]+left[3]/2-(rect[1]+rect[3]/2))<1e-10
gesture.y=-6.
assert geometry(canvas,gesture.key,*rect,strength=1.55,horizontal=True)==left
gesture.x=5.
gesture.edge_x=1.
right=geometry(canvas,gesture.key,*rect,strength=1.55,horizontal=True)
assert right[0]+right[2]>rect[0]+rect[2]
assert abs(right[1]+right[3]/2-(rect[1]+rect[3]/2))<1e-10
# The gradient stop continues to use the two-axis default.
assert geometry(canvas,gesture.key,*rect)!=geometry(canvas,gesture.key,*rect,horizontal=True)
# Test the actual button edge detector without a GPU, including distinct
# click and hover springs and no repeated impulses while stationary.
nodes=[node for node in current.body if isinstance(node,ast.FunctionDef)
       and node.name in ("_button_motion","_elastic")]
kicks=[]
values={}
anim=motion.Runtime(None,lambda end:None)
anim.kick=lambda key,v,preset:kicks.append((key,v,preset))
anim.ease=lambda key,target:target
anim.pulse=lambda key:0.
anim.bubble=lambda key:values.get(key,0.)
view=SimpleNamespace(hover=None,press=None,region=1,anim=anim)
fake=SimpleNamespace(dry=False,u=1.,button_keys=set())
env={"ui":view,"motion":motion}
exec(compile(ast.Module(body=nodes,type_ignores=[]),"<buttons>","exec"),env)
button=env["_button_motion"]
for key in (("compare",),("mask",2),("copy_image",),("save",),("recipes",)):
    view.hover=key
    button(fake,key)
    button(fake,key)
    assert kicks[-1]==(("hover",key),35.,motion.HOVER_BUBBLE)
    assert kicks.count((("hover",key),35.,motion.HOVER_BUBBLE))==1
    view.hover=None
    button(fake,key)
    button(fake,key)
    assert kicks[-1]==(("hover",key),-35.,motion.HOVER_BUBBLE)
    assert kicks.count((("hover",key),-35.,motion.HOVER_BUBBLE))==1
    assert key in fake.button_keys
# Three-dot hover never starts an impulse or changes geometry. Its click is
# still registered and uses the same release channel.
more=("more","picture","layer:0")
count=len(kicks)
view.hover=more
assert button(fake,more)==(0.,0.,0.)
assert more in fake.button_keys and len(kicks)==count
view.hover=None
assert button(fake,more)==(0.,0.,0.) and len(kicks)==count
values[more]=.8
assert button(fake,more)[2]==.8
values.pop(more)
# Compare retains its original click contribution with a smaller hover size.
view.hover=("compare",)
button(fake,view.hover)
values[view.hover]=.8
drawn=[]
fake.shape=lambda *args,**kwargs:drawn.append(args)
env["_elastic"](fake,view.hover,10.,20.,104.,40.,(1.,1.,1.,1.),20.)
dx=.55*min(104*.075,4.2)+min(104*.04,3.8)*.8
dy=.55*min(40*.095,3.5)-min(40*.07,2.7)*.8
assert all(abs(a-b)<1e-10 for a,b in zip(drawn[-1][:4],(10-dx,20-dy,104+2*dx,40+2*dy)))
# Restrained hover profiles keep the click impulse distinct.
values.clear()
regular=button(fake,view.hover)
field=button(fake,view.hover,profile=motion.ButtonProfile(.22,.5,.22))
small=button(fake,view.hover,profile=motion.Button.STOP_ROW)
assert small[0]<field[0]<regular[0]
values[view.hover]=.8
assert button(fake,view.hover)[2]==.8
assert button(fake,view.hover,profile=motion.ButtonProfile(.22,.5,.22))[2]==.4
# Popup morph starts at the actual trigger, shares paint/hit geometry and
# closes from the last presented progress without a position jump.
canvas_class=next(node for node in current.body if isinstance(node,ast.ClassDef) and node.name=="Canvas")
transform=next(node for node in canvas_class.body if isinstance(node,ast.FunctionDef) and node.name=="transformed_rect")
hit=next(node for node in canvas_class.body if isinstance(node,ast.FunctionDef) and node.name=="hit")
menu_nodes=[node for node in current.body if isinstance(node,ast.FunctionDef)
            and node.name in ("_menu_geometry","_menu_content_geometry")]
key=("addlayer",)
live=(key,"Add effect",(),None,(100.,325.,200.,38.))
v=SimpleNamespace(region=1,anim=motion.Runtime(None,lambda end:None),sheet=live,fading_sheet=None,menu_progress=0.,hits=[])
env2={"ui":v,"motion":motion,"math":math}
exec(compile(ast.Module(body=[transform,hit,*menu_nodes],type_ignores=[]),"<menu>","exec"),env2)
c2=SimpleNamespace(menu_transform=None,menu_content_clip=None,u=1.,width=800.,height=600.,dry=False,squeeze=0.,clip=None)
c2.transformed_rect=lambda *args:env2["transformed_rect"](c2,*args)
args=(100.,200.,200.,120.,live[-1],key)
env2["_menu_geometry"](c2,*args)
assert v.sheet_box==(100.,282.,200.,38.)
assert v.sheet_box[1]+v.sheet_box[3]<live[-1][1]
assert c2.menu_content_alpha==0.
env2["_menu_content_geometry"](c2,*args[:4])
assert c2.menu_transform[:2]==(1.,1.)
env2["hit"](c2,("option",0),110.,250.,180.,34.)
assert v.hits==[] # No invisible option can be activated.
v.menu_progress=.6
env2["_menu_geometry"](c2,*args)
assert c2.menu_content_alpha>.12
env2["_menu_content_geometry"](c2,*args[:4])
assert c2.menu_transform[:2]==(1.,1.)
# Entire rows retain their native size; hit targets are clipped to the
# animated viewport rather than shrinking with the body.
natural=c2.transformed_rect(110.,250.,180.,34.)
assert natural[2:]==(180.,34.)
env2["hit"](c2,("option",0),110.,250.,180.,34.)
hx,hy,hw,hh=v.hits[-1][1:5]
mx,my,mw,mh=v.sheet_box
assert hw<=180. and hh<=34.
assert hx>=mx and hy>=my and hx+hw<=mx+mw and hy+hh<=my+mh
env2["hit"](c2,("background",),100.,200.,200.,120.)
assert v.hits[-1][1:5]==v.sheet_box
before=v.sheet_box
v.fading_sheet=v.sheet
v.menu_close_from=v.menu_progress
v.menu_close_progress=0.
env2["_menu_geometry"](c2,*args)
assert v.sheet_box==before
v.menu_close_progress=1.
v.menu_progress=0.
env2["_menu_geometry"](c2,*args)
assert v.sheet_box==(100.,282.,200.,38.) and c2.menu_content_alpha==0.
v.fading_sheet=None
v.menu_progress=1.
env2["_menu_geometry"](c2,*args)
assert v.sheet_box==(100.,200.,200.,120.)
# Add Effect opens on the upper side of its button when there is room.
v.menu_progress=0.
above=(100.,367.,200.,126.,live[-1],("addlayer",))
env2["_menu_geometry"](c2,*above)
assert v.sheet_box[1]==367. and v.sheet_box[1]>live[-1][1]+live[-1][3]
v.menu_progress=1.
env2["_menu_geometry"](c2,*above)
assert v.sheet_box==(100.,367.,200.,126.)
popup=motion.Spring(0.,0.,motion.MENU_OPEN)
popup.aim(1.,0.,motion.MENU_OPEN)
assert 1.025<max(popup.sample(i/240) for i in range(1,121))<1.10
# Short popup motion stays identical; tall surfaces have much less
# absolute overshoot instead of multiplying the same percentage by height.
assert motion.menu_open_preset(100.)==motion.MENU_OPEN
for travel in (180.,350.,650.):
    preset=motion.menu_open_preset(travel)
    adaptive=motion.Spring(0.,0.,preset)
    adaptive.aim(1.,0.,preset)
    peak=max(adaptive.sample(i/480) for i in range(1,481))
    assert (peak-1.)*travel<6.
    assert preset[1]>motion.MENU_OPEN[1]
close=motion.Spring(0.,0.,motion.MENU_CLOSE)
close.aim(1.,0.,motion.MENU_CLOSE)
assert all(0.<=close.sample(i/240)<=1. for i in range(1,121))
# Rapid reversal uses the same physical position and velocity.
popup=motion.Spring(0.,0.,motion.MENU_OPEN)
popup.aim(1.,0.,motion.MENU_OPEN)
popup.sample(.05)
previous=popup.x,popup.v
popup.aim(0.,.05,motion.MENU_CLOSE)
assert (popup.x,popup.v)==previous
popup.sample(.09)
previous=popup.x,popup.v
popup.aim(1.,.09,motion.MENU_OPEN)
assert (popup.x,popup.v)==previous
popup.sample(1.)
assert not popup.moving and popup.x==1.
# Four-stop selection remains identifiable even if another stop uses the
# same color. The selected marker is painted and hit-tested last.
strip=next(node for node in current.body if isinstance(node,ast.FunctionDef) and node.name=="_strip")
points=[("color_a",0.,(.5,.5,.5),1.),(0,.35,(.5,.5,.5),1.),
        (1,.65,(.5,.5,.5),1.),("color_b",1.,(.5,.5,.5),1.)]
shapes,hits=[],[]
fake_strip=SimpleNamespace(u=1.,y=0.,x0=0.,x1=200.,dry=False,
                           shape=lambda *args,**kw:shapes.append((args,kw)),
                           hit=lambda *args: hits.append(args),hovered=lambda key:False)
def strip_grip(c,key,*box,horizontal):
    assert horizontal is True
    return box

strip_env={"_gap":lambda c,n:None,"_chosen":lambda g:1,
           "ui":SimpleNamespace(region=1),"_ease":lambda key,target:target,
           "_grip_box":strip_grip,"TEXT":(1.,1.,1.,1.),"FILLED":(.4,.3,1.,1.)}
exec(compile(ast.Module(body=[strip],type_ignores=[]),"<strip>","exec"),strip_env)
strip_env["_strip"](fake_strip,("picture","ramp"),None,points)
# White rings distinguish the selected stop by diameter and thickness.
rings=[i for i,(args,kw) in enumerate(shapes) if args[4]==strip_env["TEXT"]]
assert len(rings)==4
assert not any(kw.get("edge")==strip_env["FILLED"] for args,kw in shapes)
for i,diameter,rim in zip(rings,[13.,13.,13.,18.],[1.5,1.5,1.5,2.7]):
    assert shapes[i][0][2:4]==(diameter,diameter)
    assert abs((diameter-shapes[i+1][0][2])/2-rim)<1e-6
assert hits[-1][0]==("gpoint","picture","ramp",1)
# Slower hover maintains approximately the previous impulse amplitude while
# the click timing stays unchanged.
hover=motion.Spring(0.,0.,motion.HOVER_BUBBLE)
hover.impulse(35.,0.)
peak=max(hover.sample(i/240) for i in range(1,121))
assert .55<peak<.85 and motion.HOVER_BUBBLE[0]<motion.BUBBLE[0]
assert motion.BUTTON_CLICK_IN==(52.,.58) and motion.BUTTON_CLICK_OUT==(48.,.60)
b,c=definitions(baseline),definitions(current)
for name in ("_axis","_unit","_ununit","_set_slider","_get_slider","_snap",
             "_click_slider","_batch_adjust","_targets","_begin_fill_control",
             "_set_fill_value","_begin_drag_preview"):
    assert b[name]==c[name],name
# The cache change is limited to residency and scheduling. All preview
# sampling, shader replay and native grading operations remain identical.
preview=ast.parse((root/"drag_preview.py").read_text(encoding="utf-8"))
grade_tree=ast.parse((root/"grade.py").read_text(encoding="utf-8"))
# A 2K Global adjustment plus several stationary masks used to exceed the
# 512 MiB preview budget solely because of unused atlas space.
def check_atlas():
    pack_node=next(node for node in preview.body if isinstance(node,ast.FunctionDef) and node.name=="_pack_tiles")
    pack_env={"np":math}
    exec(compile(ast.Module(body=[pack_node],type_ignores=[]),"<packing>","exec"),pack_env)
    dims=[(2000,2000)]+[(1300,894)]*4+[(784,626),(763,300),(633,430),(497,579),(570,149)]
    tiles=[(i,(slice(0,h),slice(0,w))) for i,(w,h) in enumerate(dims)]
    (aw,ah),positions=pack_env["_pack_tiles"](tiles,(2000,2000))
    assert 4000000*84+aw*ah*16+1304*3549*4<=512*1024**2
    assert len(positions)==len(dims)
    for i,((x,y),(w,h)) in enumerate(zip(positions,dims)):
        assert 0<=x<=aw-w and 0<=y<=ah-h
        for (a,b),(u,v) in zip(positions[:i],dims[:i]):
            assert x+w<=a or a+u<=x or y+h<=b or b+v<=y
check_atlas()
# M03 shares the exact historical ramp GLSL with the stationary atlas.
# Inline it for comparison, then normalize only the replaced atlas upload.
import copy
normal_preview=copy.deepcopy(preview)
def preview_function(tree,name):
    return next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name==name)
ramp_sources=[n.value for n in normal_preview.body if isinstance(n,ast.Assign)
              and ast.unparse(n.targets[0])=="_RAMP_SOURCE"]
assert len(ramp_sources)==1 and isinstance(ramp_sources[0],ast.Constant)
ramp_refs=[n for n in ast.walk(preview_function(normal_preview,"_shader"))
           if isinstance(n,ast.Assign) and ast.unparse(n.value)=="_RAMP_SOURCE"]
assert len(ramp_refs)==1
ramp_refs[0].value=ramp_sources[0]
assert any(isinstance(n,ast.Name) and n.id=="_RAMP_SOURCE"
           for n in ast.walk(preview_function(preview,"_stationary_program")))
upload=preview_function(normal_preview,"_upload").body
original=preview_function(baseline_preview,"_upload").body
replacement=ast.parse("state['stationary_tex']=_stationary_atlas(state.pop('stationary'),state.pop('atlas_size'),cache)").body[0]
indices=[i for i,n in enumerate(upload) if ast.dump(n)==ast.dump(replacement)]
assert len(indices)==1
start=next(i for i,n in enumerate(original) if isinstance(n,ast.Assign)
           and ast.unparse(n.targets[0])=="samples")
end=next(i for i,n in enumerate(original) if isinstance(n,ast.Assign)
         and ast.unparse(n.targets[0])=="state['stationary_tex']")
upload[indices[0]:indices[0]+1]=original[start:end+1]
old,new=definitions(baseline_preview),definitions(normal_preview)
for name in ("_viewer_pixels","_signature","_coverage","_sample_ramp","_operations",
             "_upload","_render","_shader","draw"):
    assert old[name]==new[name],name
# The adjustment guard now permits an exact-match carried Global state while
# the previous compositor job finishes; the actual parameter replay is unchanged.
def adjustment_replay(tree):
    node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="adjust")
    return [ast.dump(n,include_attributes=False) for n in node.body[3:]]
assert adjustment_replay(baseline_preview)==adjustment_replay(preview)
def fill_replay(tree):
    node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="move")
    return [ast.dump(n,include_attributes=False) for n in node.body[3:]]
assert fill_replay(baseline_preview)==fill_replay(preview)
def begin_body(tree):
    node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="begin")
    index=next(i for i,n in enumerate(node.body) if isinstance(n,ast.Assign)
               and isinstance(n.targets[0],ast.Name) and n.targets[0].id=="prefix")
    return [ast.dump(n,include_attributes=False) for n in node.body[index:]]
# M03 records one pointer-to-slot lookup while building the warm state.
# Check the exact added expression and compare every existing statement.
normal_begin=normal_preview
begin_node=next(n for n in normal_begin.body if isinstance(n,ast.FunctionDef) and n.name=="begin")
slots=[(call,kw) for call in ast.walk(begin_node) if isinstance(call,ast.Call)
       for kw in call.keywords if kw.arg=="mode_slots"]
assert len(slots)==1
call,kw=slots[0]
assert ast.unparse(call.func)=="state.update"
assert ast.dump(kw.value)==ast.dump(ast.parse(
    "{op['fill'].as_pointer():i for i,op in enumerate(operations) if op['kind']==0}",mode="eval").body)
call.keywords.remove(kw)
# Only defer stationary ramp sampling. Preserve every argument and the CPU reference.
deferred=[n for n in ast.walk(begin_node) if isinstance(n,ast.Call)
          and isinstance(n.func,ast.Name) and n.func.id=="_stationary_ramp"]
assert len(deferred)==1
deferred[0].func.id="_sample_ramp"
assert begin_body(baseline_preview)==begin_body(normal_begin)
# Only the graph integrity guard in sync changes. Bloom bypasses the
# prepared branch instead of adding/removing nodes on every toggle.
old_guard='_glowing(settings) != (PREFIX + "Glare" in nodes)'
new_guard='any(PREFIX + name not in nodes for name in ("Glare", "Glare Picture", "Glare Alpha", "Straight", "Alpha"))'
grade_source=(root/"grade.py").read_text(encoding="utf-8")
assert grade_source.count(new_guard)==1
old,new=definitions(baseline_grade),definitions(ast.parse(grade_source.replace(new_guard,old_guard)))
for name in ("sync","request","request_fill","request_handle","_apply_edit",
             "_send","_settle_tick","_composite_started","_composite_ended"):
    assert old[name]==new[name],name
# Independent ready slots and exact invalidation on a new compositor generation.
slot_nodes=[n for n in preview.body if isinstance(n,ast.FunctionDef)
            and n.name in ("_ready_slot","_prune_ready","_needs_warm")]
ready={}
attempts={}
grade_state=SimpleNamespace(_compositing={"started":6,"finished":6})
env3={"_ready":ready,"_warm_attempt":attempts,"grade":grade_state,
      "ops":SimpleNamespace(mask_map_version=4)}
exec(compile(ast.Module(body=slot_nodes,type_ignores=[]),"<ready cache>","exec"),env3)
global_key=((1,4,("picture",),"adjustment",False,()),6,6)
local_key=((1,4,("mask",0),"adjustment",False,()),6,6)
assert env3["_ready_slot"](global_key)=="global" and env3["_ready_slot"](local_key)=="local"
layer_key=((1,4,("mask",0,"layer:0"),"fill",False,()),6,6)
assert env3["_ready_slot"](layer_key)=="layer"
ready["layer"]=(layer_key,object())
assert not env3["_needs_warm"](layer_key)
ready["global"]=(global_key,object())
assert not env3["_needs_warm"](global_key) and env3["_needs_warm"](local_key)
ready["local"]=(local_key,object())
assert not env3["_needs_warm"](global_key) and not env3["_needs_warm"](local_key)
grade_state._compositing.update(started=7,finished=7)
env3["_prune_ready"](SimpleNamespace(session_uid=1))
assert ready=={}

def check_refresh():
    import numpy as np
    nodes=[n for n in preview.body if isinstance(n,ast.FunctionDef)
           and n.name in ("_tile_window","_retain_siblings")]
    retired={}
    scene=SimpleNamespace(session_uid=1)
    env=dict(env3,np=np,_refresh=retired,_signature=lambda scene:"current",
             _static_inputs=lambda *args:"fixed",
             _reuse=("current",dict(edit_key=global_key[0],revision=6,fixed="fixed")))
    exec(compile(ast.Module(body=nodes,type_ignores=[]),"<refresh>","exec"),env)
    rng=np.random.default_rng(42)
    for density in (.001,.4,1.):
        mask=(rng.random((97,121))<density).astype(np.float32)
        mask[0,3]=.1
        for domain in (mask,mask.T,mask[::-1]):
            y,x=np.nonzero(domain)
            assert env["_tile_window"](domain,domain.shape)==(
                slice(y.min(),y.max()+1),slice(x.min(),x.max()+1))
    state=dict(raw_input=True,fixed="fixed")
    retain=env["_retain_siblings"]
    for invalid in (dict(fixed="changed"),dict(raw_input=False),dict(feather_tiles={"a":1}),dict(released=1)):
        ready["local"]=(local_key,{**state,**invalid})
        retain(scene,None)
        assert not retired
    ready["local"]=(local_key,state)
    retain(scene,None)
    assert not ready and retired["local"]==((local_key[0],7,7),state)
    env["ops"].mask_map_version+=1
    retain(scene,None)
    assert not retired
check_refresh()
assert motion.arc_offset(0.,20.,0.,8.)==(0.,0.)
assert motion.arc_offset(0.,20.,1.,8.)==(0.,0.)
assert math.isclose(motion.arc_offset(0.,20.,.5,8.)[0],-4.6)
v.menu_progress=.5
env2["_menu_geometry"](c2,*args)
assert v.sheet_box[0]==args[0] and v.sheet_box[1]+v.sheet_box[3]<live[-1][1]
# A narrow trigger near either horizontal edge bends toward the menu in
# mirrored directions. The same geometry reverses on dismissal.
right=(100.,200.,200.,120.,(270.,325.,20.,38.),("more",))
left=(100.,200.,200.,120.,(110.,325.,20.,38.),("more",))
env2["_menu_geometry"](c2,*right)
rx,ry,rw,rh=v.sheet_box
env2["_menu_geometry"](c2,*left)
lx,ly,lw,lh=v.sheet_box
assert rx+rw/2>240. and lx+lw/2<160.
assert math.isclose(rx+rw/2+lx+lw/2,400.) and math.isclose(ry,ly)
assert ry+rh<325. and ly+lh<325.
for p in (0.,1.):
    v.menu_progress=p
    env2["_menu_geometry"](c2,*right)
    assert v.sheet_box==(270.,282.,20.,38.) if p==0. else v.sheet_box==(100.,200.,200.,120.)
switch=[n for n in current.body if isinstance(n,ast.FunctionDef) and n.name in ("_switch_shape","_switch_position")]
env4={"_switch_shape":motion.switch_shape}
exec(compile(ast.Module(body=switch,type_ignores=[]),"<switch>","exec"),env4)
assert env4["_switch_position"](0.,12.,16.)==.75
assert env4["_switch_position"](1.,-20.,16.)==0.
assert env4["_switch_shape"](1.,0.,0.,0.)==(34.,18.,12.,12.)
held=env4["_switch_shape"](1.,0.,1.,0.)
assert held[0]>39. and held[1]>22. and held[2]>14. and held[3]>14.
release=env4["_switch_shape"](1.,0.,0.,1.)
assert release[0]>34. and release[1]<18. and release[2]>12. and release[3]<12.
# The header grows continuously before the body is revealed.
inspector=motion.Spring(0.,0.,motion.INSPECTOR_OPEN)
inspector.aim(1.,0.,motion.INSPECTOR_OPEN)
assert motion.header_scale(inspector.x)==0.
poses=[]
peak=0.
for i in range(1,241):
    inspector.sample(i/240)
    peak=max(peak,inspector.x)
    poses.append(motion.header_scale(inspector.x))
assert 0.<poses[0]<.01 and poses[-1]==1.
assert all(0.<=a<=b<=1. for a,b in zip(poses,poses[1:]))
assert 1.02<peak<1.06
inspector.aim(0.,1.,motion.INSPECTOR_CLOSE)
inspector.sample(1.06)
before=inspector.x,inspector.v
inspector.aim(1.,1.06,motion.INSPECTOR_OPEN)
assert (inspector.x,inspector.v)==before
print(f"PASS {cases} trajectories, interruptions, bounds and accepted 0.5.1 input/payload")
