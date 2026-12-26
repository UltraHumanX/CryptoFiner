"""Use the isolated Blender UI and scene arguments of blender_rapid_tabs.py."""
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).parent))
import blender_rapid_tabs as f


def exercise():
    p,ctx,ui=f.p,f.ctx,f.p.ui
    f.area.spaces.active.image=f.bpy.data.images["Render Result"]
    ui.tab="picture"
    ui.open["light"]=False
    p._act(ctx,("open_settings",))
    p._set_section_open("preferences",True)
    f.area.tag_redraw()
    yield .7
    key=("interface_scale",)
    original=ctx.preferences.system.ui_scale
    width=ui.box[2]
    default=85 if sys.platform=="darwin" else 100
    assert p._scale_percent(ctx)==default
    generation=f.grade._compositing["started"]
    for value in (100 if default==85 else 85,70,default):
        f.click(key)
        yield .4
        assert ui.sheet[0]==key
        f.click(("option",p.SCALE_OPTIONS.index(value)))
        yield .5
        assert p._scale_percent(ctx)==value and not ui.sheet
        assert abs(ui.box[2]-width*value/default)<1
        assert ctx.preferences.system.ui_scale==original
        f.hit(key)
    assert generation==f.grade._compositing["started"]
    entry=ctx.preferences.addons.new()
    entry.module=p.__package__
    try:
        assert entry.preferences.interface_scale==default
        assert entry.preferences.animation_speed=="1"
        p._set_preference(ctx,"animation_speed","1.25")
        assert entry.preferences.animation_speed=="1.25" and ui.anim.speed==1.25
        f.click(("compare_magnet",))
        yield .2
        assert not entry.preferences.compare_magnet
        assert p.ui.anim.bubbles[("compare_magnet",)].preset==f.addon.motion.SWITCH_IMPULSE
        assert all(k[0]!="magnet_distance" for k,*_ in p.ui.hits)
        p._set_scale(ctx,110)
        assert entry.preferences.interface_scale==110 and p._scale_percent(ctx)==110
        p._act(ctx,("reset","preferences"))
        assert entry.preferences.interface_scale==default
        assert entry.preferences.animation_speed=="1" and ui.anim.speed==1.
        assert entry.preferences.compare_magnet
    finally:
        ctx.preferences.addons.remove(entry)
    f.result["ok"]=True


f.steps=exercise()
