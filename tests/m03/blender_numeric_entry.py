"""Blender 5.3 --enable-event-simulate, with blender_rapid_tabs arguments."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "m02"))
import blender_rapid_tabs as f


PRIMARY = {"oskey": True} if sys.platform == "darwin" else {"ctrl": True}


def exercise():
    p,ctx,area=f.p,f.ctx,f.area
    area.spaces.active.image=f.bpy.data.images["Render Result"]
    area.spaces.active.show_gizmo=True
    area.spaces.active.show_region_ui=False
    p.ui.tab="picture"
    p.ui.open.update(light=False,gradients=True)
    p.ui.folded=False
    layer=f.settings.layers.add()
    layer.paint="GRADIENT"
    layer.enabled=True
    layer.opacity=88.03125
    f.settings.layer_index=len(f.settings.layers)-1
    key=("amount","picture","layer:%d"%f.settings.layer_index)
    area.tag_redraw()
    yield 1.
    x,y=f.hit(key)
    def send(k,v="PRESS",**mods):
        f.window.event_simulate(type=k,value=v,x=x+f.region.x,y=y+f.region.y,**mods)
    def tap(k,**mods):
        send(k,**mods)
        send(k,"RELEASE",**mods)
    send("MOUSEMOVE","NOTHING")
    yield .2
    if p.ui.hover!=key:
        tap("MIDDLEMOUSE")
        yield .3
    f.click(key)
    yield .3
    e=p.ui.entry
    assert e and e["kind"]=="number" and e["text"]=="88.0",e
    frame=ctx.scene.frame_current
    tap("LEFT_ARROW")
    yield .1
    assert e["pos"]==0 and layer.opacity==88.03125
    tap("RIGHT_ARROW",shift=True)
    yield .1
    assert (e["anchor"],e["pos"])==(0,1)
    for arrow,mods,expected in [("UP_ARROW",{},89.),("DOWN_ARROW",{"shift":True},88.9),
                                 ("UP_ARROW",PRIMARY,98.9),("UP_ARROW",PRIMARY,100.)]:
        tap(arrow,**mods)
        yield .15
        assert abs(layer.opacity-expected)<1.e-4,(e,layer.opacity)
        assert float(e["text"])==expected and (e["anchor"],e["pos"])==(0,1)
        assert ctx.scene.frame_current==frame
    tap("ESC")
    yield .25
    assert p.ui.entry is None and layer.opacity==88.03125,layer.opacity
    f.result["restored"]=layer.opacity
    # A held key updates the preview repeatedly, but only Enter commits.
    f.bpy.ops.ed.undo_push(message="Numeric entry baseline")
    f.click(key)
    yield .3
    for _ in range(3):
        send("DOWN_ARROW")
        yield .055
    send("DOWN_ARROW","RELEASE")
    yield .15
    assert layer.opacity==85.,layer.opacity
    tap("RET")
    yield .3
    assert not p.ui.entry and layer.opacity==85.
    tap("Z",**PRIMARY)
    yield .4
    settings=ctx.scene.crypto_color
    assert settings.layers[-1].opacity==88.03125
    f.result["undo"]=settings.layers[-1].opacity
    p.ui.open.update(light=True,gradients=False)
    area.tag_redraw()
    yield .9
    key=("slider_number","picture","g_exposure")
    x,y=f.hit(key)
    f.click(key)
    yield .25
    start=settings.g_exposure
    tap("UP_ARROW",shift=True)
    yield .2
    assert abs(settings.g_exposure-start-.01)<1.e-5,(p.ui.entry,settings.g_exposure)
    tap("ESC")
    yield .2
    assert settings.g_exposure==start
    p.ui.open.update(light=False,levels=True)
    area.tag_redraw()
    yield .9
    key=("level","level_white")
    x,y=f.hit(key)
    f.click(key)
    yield .25
    start=settings.level_white
    tap("DOWN_ARROW")
    yield .2
    assert round(settings.level_white*2.55)==round(start*2.55)-1
    tap("ESC")
    yield .2
    assert settings.level_white==start
    f.result["levels"]=True
    path=("picture","layer:%d"%settings.layer_index)
    p.ui.open.update(levels=False,gradients=True)
    p._inspect(settings,path)
    area.tag_redraw()
    yield .8
    p._wheel_open(settings,("stopcolor",*path,"color_a"),(path,"color_a"))
    area.tag_redraw()
    yield .7
    key=("wheel_channel",3)
    x,y=f.hit(key)
    f.click(key)
    yield .25
    start=settings.layers[-1].alpha_a
    tap("DOWN_ARROW",**PRIMARY)
    yield .2
    assert abs(settings.layers[-1].alpha_a-max(0,start-10))<.01
    tap("ESC")
    yield .2
    assert settings.layers[-1].alpha_a==start
    f.result["wheel"]=True
    f.result["ok"]=True


f.steps=exercise()
