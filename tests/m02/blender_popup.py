"""Focused M02 popup geometry/lifecycle exercise, isolated factory scene."""
import bpy
import importlib
import json
import sys
import tempfile
import time
import traceback
from pathlib import Path
from types import SimpleNamespace

root=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(root.parent))
addon=importlib.import_module(root.name)
addon.register()
p=addon.panel
ctx=bpy.context
scene=ctx.scene
folder=tempfile.TemporaryDirectory()
scene.crypto_color.out_dir=folder.name
addon.grade.enter(scene)
scene.render.engine="CYCLES"
scene.cycles.samples=1
scene.render.resolution_x=scene.render.resolution_y=128
scene.render.resolution_percentage=100
bpy.ops.render.render()
area=max(ctx.screen.areas,key=lambda a:a.width*a.height)
area.type="IMAGE_EDITOR"
area.spaces.active.image=bpy.data.images["Render Result"]
region=next(r for r in area.regions if r.type=="WINDOW")
g=p.CCB_GT_panel
out=Path(sys.argv[-1])
result={"frames":[]}
original_draw=p._draw_panel
original_surface=p._menu_surface
original_text=p.Canvas.text
original_shape=p.Canvas.shape
surfaces=[]
fixed_content=[]

def text(c,*args,**kwargs):
    if c.menu_content_clip is not None:
        assert c.menu_transform[:2]==(1.,1.)
        fixed_content.append("text")
    return original_text(c,*args,**kwargs)

def shape(c,*args,**kwargs):
    if c.menu_content_clip is not None:
        assert c.menu_transform[:2]==(1.,1.)
        fixed_content.append("shape")
    return original_shape(c,*args,**kwargs)

def surface(c,*args,**kwargs):
    box=list(p.ui.sheet_box)
    anchor=p.ui.sheet[4]
    # The fixture has ample room below the preset button. The moving
    # surface may overshoot downward but must never overlap the trigger.
    assert box[1]+box[3]<=anchor[1]+.01,(box,anchor)
    surfaces.append(box)
    return original_surface(c,*args,**kwargs)

def draw(context):
    surfaces.clear()
    original_draw(context)
    if context.region.as_pointer()!=region.as_pointer():
        return
    assert len(surfaces)<=1,surfaces
    if not surfaces:return
    box=surfaces[0]
    hits=[(key,x,y,w,h) for key,x,y,w,h,_ in p.ui.hits if key[0]=="option"]
    assert len({tuple(h[0]) for h in hits})==len(hits),hits
    for _,x,y,w,h in hits:
        assert x>=box[0]-.01 and y>=box[1]-.01
        assert x+w<=box[0]+box[2]+.01 and y+h<=box[1]+box[3]+.01
    result["frames"].append(dict(progress=p.ui.menu_progress,box=box,
                                 options=len(hits),closing=p.ui.sheet is None))
p._draw_panel=draw
p._menu_surface=surface
p.Canvas.text=text
p.Canvas.shape=shape

def event(q):
    return SimpleNamespace(mouse_region_x=q[0],mouse_region_y=q[1],shift=False,alt=False,ctrl=False,type="MOUSEMOVE",value="PRESS")

def click(key):
    for k,x,y,w,h,_ in reversed(p.ui.hits):
        q=(round(x+w/2),round(y+h/2))
        if k==key and p._find(*q)[0]==key:
            p.ui.pointer=q
            g.invoke(None,ctx,event(q))
            g.exit(None,ctx,False)
            return
    raise AssertionError((key,p.ui.hits))

def exercise():
    p.ui.folded=False
    area.tag_redraw()
    yield .25
    click(("looks",))
    yield .06
    assert p.ui.sheet is not None
    # Cancel while still opening, then reopen while closing.
    q=(4,4)
    g.invoke(None,ctx,event(q))
    g.exit(None,ctx,False)
    yield .055
    assert p.ui.sheet is None
    click(("looks",))
    yield .45
    assert p.ui.sheet is not None and abs(p.ui.menu_progress-1.)<.003
    g.invoke(None,ctx,event(q))
    g.exit(None,ctx,False)
    yield .45
    assert p.ui.sheet is None and not p.ui.fading_sheet
    assert any(frame["closing"] for frame in result["frames"])
    assert any(frame["options"] for frame in result["frames"])
    assert "text" in fixed_content and "shape" in fixed_content
    result["fixed_content_samples"]=len(fixed_content)
    result["ok"]=True
steps=exercise()

def run():
    try:
        with ctx.temp_override(area=area,region=region):
            p._here(ctx)
            return next(steps)
    except StopIteration:
        pass
    except Exception:
        result["error"]=traceback.format_exc()
    out.write_text(json.dumps(result,indent=2),encoding="utf-8")
    print("POPUP",result.get("ok"),result.get("error"),"frames",len(result["frames"]),flush=True)
    bpy.ops.wm.quit_blender()

bpy.app.timers.register(run,first_interval=1.2)
