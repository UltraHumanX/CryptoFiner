"""Check actual Blender notice text and a failed render in a private scene."""
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"m02"))
import blender_rapid_tabs as f


def exercise():
    p=f.p
    f.area.spaces.active.show_gizmo=True
    f.area.spaces.active.image=f.bpy.data.images["Render Result"]
    # Blender can automatically select another linked camera on render.
    for obj in list(f.scene.objects):
        if obj.type=="CAMERA":
            for collection in list(obj.users_collection):collection.objects.unlink(obj)
    f.scene.camera=None
    f.ops.enable_required(f.ctx)
    f.settings.status=f.ops.NO_RENDER
    f.area.tag_redraw()
    yield .8
    f.result["preflight"]=[f.ops.pass_status(f.ctx),f.ops.has_render(f.scene),list(p._notices(f.ctx))]
    f.click(("render_now",))
    yield .8
    assert p.ui.feedback and p.ui.feedback[0][0]=="No active camera",(p.ui.feedback,f.settings.status,f.scene.camera)
    title,detail=p.ui.feedback[0][:2]
    assert f.scene.name in detail,detail
    assert f.hit(("render_now",)) and len(p.ui.notice_boxes)==2
    f.result["camera"]=[title,detail]
    cases=[*(event[:2] for event in p.notices.EVENTS.values()),(title,detail),("Cryptomatte missing","Press F12 to refresh Material masks."),
           ("Missing render passes","Object · Material · Asset · UV"),("Update available","CryptoFiner 0.8.0"),
           ("UV enabled","Press F12 to render again."),("Preview still updating","Try again shortly."),
           ("Render changed","Try again."),("Press F12 to refresh the masks.",""),
           ("Image saved","Living room overcast.001.png"),("Auto Match","100 of 100 objects matched.")]
    checks=0
    for u in (.65,1.,1.25,1.5,2.):
        c=SimpleNamespace(u=u,dry=False)
        c.fit=lambda text,width,size:p.Canvas.fit(c,text,width,size)
        for name,hint in cases:
            width={"Missing render passes":192,"Update available":134}.get(name,272)*u
            lines=p._notice_lines(c,name,hint,width)
            assert lines==(name,hint),(u,name,hint,lines)
            checks+=1
    f.result["checks"]=checks
    clipped=[]
    total=0
    for u in (.65,1.,1.25,1.5,2.):
        c=SimpleNamespace(u=u,dry=False)
        c.fit=lambda text,width,size:p.Canvas.fit(c,text,width,size)
        for title,helper,icon,action in (*p.notices.EVENTS.values(),*p.notices.MESSAGES.values()):
            width=(134 if action=="install_update" else 192 if action else 272)*u
            lines=p._notice_lines(c,title,helper,width)
            if lines!=(title,helper):clipped.append((u,title,lines))
            total+=1
    f.result["current_checks"]=total
    assert not clipped,clipped
    f.result["ok"]=True


f.steps=exercise()
