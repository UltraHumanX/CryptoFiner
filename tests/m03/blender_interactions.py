"""Factory Blender UI with blender_rapid_tabs arguments. All presets are temporary."""
from pathlib import Path
import sys
from types import SimpleNamespace
import time

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"m02"))
import blender_rapid_tabs as f


def exercise():
    p,ui,ctx=f.p,f.p.ui,f.ctx
    presets=f.addon.presets
    root=Path(f.folder.name)/"presets"
    presets.root=lambda:str(root)
    prefs=ctx.preferences.addons["cycles"].preferences
    prefs.compute_device_type="OPTIX"
    prefs.refresh_devices()
    for dev in prefs.devices:dev.use=dev.type=="OPTIX" and "RTX 5080" in dev.name
    assert any(dev.use for dev in prefs.devices)
    f.scene.cycles.device="GPU"
    f.bpy.ops.render.render()
    deadline=time.monotonic()+60
    while not f.ops.read_count or f.grade.busy():
        assert time.monotonic()<deadline
        yield .05
    f.area.spaces.active.image=f.ops.viewer_image()
    f.area.spaces.active.show_gizmo=True
    ui.tab="picture"
    ui.folded=False
    f.area.tag_redraw()
    yield .8
    for menu,kind,tab in (("looks","LOOK","picture"),("recipes","RECIPE","mask")):
        ui.tab=tab
        f.area.tag_redraw()
        yield .45
        owner=f.settings if tab=="picture" else f.settings.items[f.settings.index]
        attr="look" if tab=="picture" else "recipe"
        name="Test 01"
        path=Path(presets.path_of(kind,name))
        peer=Path(presets.path_of(kind,"Test 02"))
        assert path.is_relative_to(root) and peer.is_relative_to(root)
        path.write_text("{}")
        peer.write_text("{}")
        setattr(owner,attr,name)
        original=f.settings.g_exposure
        key=("delete_preset",menu,name)
        f.click((menu,))
        yield .5
        assert len([k for k,*_ in ui.hits if k[0]=="delete_preset"])==2
        confirm=("confirm_preset",)
        parent,box=ui.sheet,ui.sheet_box
        for action in ("escape","outside","changed","confirm"):
            origin=f.hit(key)
            f.click(key)
            assert path.exists() and peer.exists() and ui.sheet is parent
            assert not any(k==confirm for k,*_ in ui.hits)
            yield .45
            assert ui.sheet is parent and p._preset_confirmation(ui)
            assert max(abs(a-b) for a,b in zip(box,ui.sheet_box))<.5
            assert p._inside(ui.sheet_box,*f.hit(confirm)) and f.hit(key)==origin
            assert f.hit(confirm)!=origin and p._find(*origin)[0]!=confirm
            if action=="escape":
                assert f.bpy.ops.crypto_color.pick_cancel()=={"FINISHED"}
            elif action=="outside":
                f.g.invoke(None,ctx,f.event(*origin))
                f.g.exit(None,ctx,False)
            else:
                if action=="changed":path.write_text('{"changed":true}')
                f.click(confirm)
            assert ui.sheet and not p._preset_confirmation(ui) and not any(k==confirm for k,*_ in ui.hits)
            if action!="confirm":
                assert peer.exists() and path.exists() and getattr(owner,attr)==name
            yield .4
        assert not path.exists() and peer.exists() and ui.sheet[0]==(menu,)
        assert [k for k,*_ in ui.hits if k[0]=="delete_preset"]==[("delete_preset",menu,peer.stem)]
        p._retire_sheet()
        assert not (path.parent/"Deleted").exists()
        assert getattr(owner,attr)=="" and f.settings.g_exposure==original
        f.result[menu]=True
        yield .4
    ui.tab="picture"
    f.area.tag_redraw()
    yield .6
    coords=next((x,y) for x in range(30,f.region.width-20,24) for y in range(30,f.region.height-20,24)
                if not p._in_panel(x,y) and not p._find(x,y)[0] and p._mask_at(ctx,x,y)!=None)
    selected=f.settings.index
    entry=ui.entry=dict(kind="preset",text="ABC",original="ABC",pos=2,all=False,confirm=None,key=("looks",),error="")
    op=SimpleNamespace(state=ui,edit=entry,scene_id=f.scene.as_pointer(),area_id=f.area.as_pointer())
    assert p.CCB_OT_edit_field.modal(op,ctx,f.event(*coords))=={"RUNNING_MODAL"}
    ui.over_time-=p.HOVER_REST+1
    yield .2
    assert p._shown_mask()[0]==p._mask_at(ctx,*coords) and ui.highlight
    assert entry["pos"]==2 and entry["text"]=="ABC" and selected==f.settings.index
    p._finish_entry(ui)
    f.result["hover"]=True
    assert p._start_pick(f.scene,None)
    ui.pick["pixels"]=np.zeros((8,8,4),np.float32)
    q=f.region.view2d.view_to_region(.5,.5,clip=False)
    for point in (q,(-100000,-100000)):
        f.g.test_select(None,ctx,point)
        yield .18
        assert ui.pick and p._picked(ctx,*point) is None and ui.pick["cell"]==p._pick_coords(ctx,*point)
        f.g.invoke(None,ctx,f.event(*point))
        f.g.exit(None,ctx,False)
        assert ui.pick
    p._stop_pick()
    f.result.update(loupe=True,ok=True)


f.steps=exercise()
