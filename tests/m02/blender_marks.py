"""Exercise UI.35 in Blender without rendering or changing a user scene."""
import bpy, importlib, sys
from pathlib import Path
from types import SimpleNamespace as NS

root=Path(sys.argv[-1])
sys.path.insert(0,str(root.parent))
addon=importlib.import_module(root.name)
addon.register()
p=addon.panel
common=["Exposure","Contrast","Saturation","Temperature","Tint","Highlights","Shadows"]
assert [s[1] for s in p.COMMON_ADJUSTMENTS]==common
assert [s[1] for s in p.PRIMARY]==common+["Brightness","Whites","Blacks","Hue"]
assert [s[1] for s in p.LOCAL]==common+["Hue"]
g=p.CCB_GT_panel
ctx=NS(scene=bpy.context.scene,preferences=bpy.context.preferences,
       area=NS(regions=[],tag_redraw=lambda:None),
       region=NS(as_pointer=lambda:1,width=900,height=900))
st=ctx.scene.crypto_color
for i in range(10):
    st.items.add().name=str(i)
p._here(ctx)
u=p.ui
u.overlay_scale=1.  # The synthetic 100% layout bypasses _draw_panel.
def present_rows():
    # Publish synthetic rows through the same snapshot boundary as real input.
    def layout(_):
        u.notice_boxes=[]
        u.button_keys=set()
    original=p._draw_panel
    try:
        p._draw_panel=layout
        p.draw(ctx)
    finally:
        p._draw_panel=original
    assert u.presented.hits is u.hits and p._panel_ready(ctx)

u.tab="mask"
u.box=(0,0,350,800)
u.hits=[(("mark",i),10,600-i*40,32,38,None) for i in range(6)]
u.hits.append((("mark_all",),10,660,32,28,None))
present_rows()

def gesture(start,*moves,cancel=False):
    def event(i):
        x,y=(20,670) if i=="all" else (20,619-i*40)
        return NS(mouse_region_x=x,mouse_region_y=y,type="MOUSEMOVE",shift=False,alt=False,ctrl=False)
    assert g.invoke(None,ctx,event(start))=={"RUNNING_MODAL"}
    for i in moves:
        g.modal(None,ctx,event(i),set())
    g.exit(None,ctx,cancel)
    assert u.row_drag is None
    return {i for i,it in enumerate(st.items) if it.marked}

assert gesture("all")==set(range(10))
assert gesture("all")==set()
assert gesture(2)=={2}
assert gesture(0,5,1)=={0,1,2}
assert gesture(4,1,3)==set(range(5))
assert gesture(1,5,cancel=True)==set(range(5))
assert p._mark_state(st.items) is None
assert gesture("all")==set(range(10))
assert p._mark_state(st.items) is True
assert gesture(0,5)==set(range(6,10))
assert gesture("all")==set(range(10))
assert gesture("all")==set()
assert p._mark_state(st.items) is False
assert gesture(5,0)==set(range(6))
assert gesture(5,0)==set()

assert gesture(0,5)==set(range(6))
assert gesture(2,5,0)=={3,4,5}
assert gesture(5,0,5)=={3,4}
assert gesture("all")==set(range(10))
assert gesture("all")==set()
assert p._mark_state(st.items) is False
undo=[]
requests=[]
p._undo_step=lambda:undo.append(True)
p.grade.request=lambda *args:requests.append(True)
for tab,base,rows in (("mask",("eye",),st.items),("picture",("visible","picture"),st.layers),
                      ("layers",("visible","mask",0),st.items[0].layers)):
    u.tab=tab
    if tab!="mask":
        for i in range(6):rows.add()
    u.hits=[(base+((i if tab=="mask" else f"layer:{5-i}"),),10,600-i*40,26,36,"mute_row") for i in range(6)]
    present_rows()
    items=[p._RowDrag.target(st,k) for k,*_ in u.hits]
    for initial in (False,True):
        for i,row in enumerate(items):row.enabled=initial if i%2==0 else not initial
        before=[row.enabled for row in items]
        count=len(undo)
        gesture(2,5,0,4,cancel=True)
        assert [r.enabled for r in items]==before and len(undo)==count
        gesture(2,5,0)
        assert [r.enabled for r in items]==[not initial]*3+before[3:]
        gesture(0,5,1)
        assert [r.enabled for r in items]==[initial]*2+[not initial]+before[3:]
        gesture(5,0,5)
        assert items[5].enabled==initial and len(undo)==count+3
print("PASS UI.35: reversible marks, bulk, Mute in Objects/Global/Layers, mixed states, cancel, undo grouping")
# Canvas picking resumes the selected object's tool without navigating.
gradient=st.items[1].layers.add()
gradient.paint="GRADIENT"
gradient.enabled=True
solid=st.items[2].layers.add()
solid.paint="SOLID"
for tab in ("picture","mask","layers"):
    u.tab,u.scroll=tab,42.
    u.canvas_click=(None,0.,0,0)  # A tab press clears the canvas double-click in invoke().
    for index in (1,2,1,3):
        p._act(ctx,("pick",index))
        assert st.index==index and u.tab==tab and u.scroll==42.
        if index==3:
            assert u.inspector is None
            continue
        path=("mask",index,"layer:0")
        assert u.inspector==path
        if index==1:
            assert u.edit==path and p._edited(st)==gradient
        else:
            assert p._edited(st) is None and not p._wheel_active(u)
            assert p._owner(st,path)==solid
print("PASS canvas picking, tab, scroll, gradient handles and solid inspector without automatic popup")
addon.unregister()
