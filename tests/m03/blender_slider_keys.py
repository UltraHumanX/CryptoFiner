"""Run with --enable-event-simulate and blender_rapid_tabs arguments."""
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
    p.ui.open["light"]=True
    p.ui.folded=False
    area.tag_redraw()
    yield .8
    key=("slider","picture","g_exposure")
    x,y=f.hit(key)
    f.g.invoke(None,ctx,f.event(x,y))
    f.g.exit(None,ctx,False)
    yield .35
    assert p.ui.slider_focus==key, p.ui.slider_focus
    for arrow in ("LEFT_ARROW", "RIGHT_ARROW"):
        bindings = [item for _, item in p._keys if item.idname == "crypto_color.slider_key" and item.type == arrow]
        assert len(bindings) == 3
        assert sum(bool(item.oskey) for item in bindings) == int(sys.platform == "darwin")
        assert sum(bool(item.ctrl) for item in bindings) == int(sys.platform != "darwin")
    initial=f.settings.g_exposure
    frame=ctx.scene.frame_current
    def send(k,v="PRESS",**kw):
        f.window.event_simulate(type=k,value=v,x=x+f.region.x,y=y+f.region.y,**kw)
    def tap(k,**kw):
        send(k,**kw)
        send(k,"RELEASE",**kw)
    send("MOUSEMOVE","NOTHING")
    yield .15
    if p.ui.hover!=key:
        tap("MIDDLEMOUSE")
        yield .3
    f.result["before"]=[frame,x,y,str(p._focused_slider(ctx)),str(p.ui.hover)]
    f.result["bindings"]=[(m.name,i.idname) for m in ctx.window_manager.keyconfigs.user.keymaps if m.name in ("Frames","Image") for i in m.keymap_items if i.type=="RIGHT_ARROW"]
    for arrow,mods,delta in [("RIGHT_ARROW",{},.1),("LEFT_ARROW",{"shift":True},.09),
                              ("RIGHT_ARROW",PRIMARY,1.09)]:
        tap(arrow,**mods)
        yield .3
        actual=f.settings.g_exposure
        f.result[str(mods)]=[actual,ctx.scene.frame_current]
        assert abs(actual-initial-delta)<1.e-5,(initial,actual,delta,p.ui.slider_focus,ctx.scene.frame_current)
        assert ctx.scene.frame_current==frame
    for _ in range(4):
        send("RIGHT_ARROW")
        yield .06
    send("RIGHT_ARROW","RELEASE")
    yield .3
    assert abs(f.settings.g_exposure-initial-1.49)<1.e-5, f.settings.g_exposure
    tap("Z",**PRIMARY)
    yield .5
    settings=ctx.scene.crypto_color
    f.result["undo"]=settings.g_exposure
    assert abs(settings.g_exposure-initial-1.09)<1.e-5,settings.g_exposure
    if not p._focused_slider(ctx):
        x,y=f.hit(key,.66)
        f.click(key)
        yield .3
    before_entry=settings.g_exposure
    tap("RET")
    yield .25
    assert p.ui.entry and p.ui.entry["kind"]=="number"
    tap("LEFT_ARROW")
    yield .1
    assert abs(settings.g_exposure-before_entry)<1.e-5
    tap("ESC")
    yield .25
    assert not p.ui.entry
    f.click(key)
    yield .3
    assert p.ui.slider_focus==key
    tap("ESC")
    yield .2
    assert not p.ui.slider_focus
    tap("RIGHT_ARROW")
    yield .3
    assert ctx.scene.frame_current==frame+1,ctx.scene.frame_current
    # A click outside the card must release capture, even on an empty canvas.
    f.click(key)
    yield .3
    x,y=f.region.width//2,f.region.height//2
    send("MOUSEMOVE","NOTHING")
    yield .15
    send("LEFTMOUSE")
    yield .15
    send("LEFTMOUSE","RELEASE")
    yield .25
    f.result["outside"]=[str(p.ui.slider_focus),str(p.ui.pointer),str(p.ui.hover)]
    outside=p.ui.slider_focus
    settings=ctx.scene.crypto_color
    layer=settings.layers.add()
    layer.paint="GRADIENT"
    layer.enabled=True
    layer.opacity=50.
    settings.layer_index=len(settings.layers)-1
    path=("picture","layer:%d"%settings.layer_index)
    p.ui.open.update(light=False,gradients=True)
    p._inspect(settings,path)
    area.tag_redraw()
    yield 1.
    key=("amount",*path)
    x,y=f.hit(key)
    f.g.invoke(None,ctx,f.event(x,y))
    f.g.modal(None,ctx,f.event(x+4,y),set())
    f.g.exit(None,ctx,False)
    assert p.ui.slider_focus==key,p.ui.slider_focus
    yield .3
    send("MOUSEMOVE","NOTHING")
    yield .15
    old=layer.opacity
    tap("RIGHT_ARROW",**PRIMARY)
    yield .3
    assert abs(layer.opacity-old-10)<.01,(old,layer.opacity,p.ui.slider_focus)
    for _ in range(6):
        send("RIGHT_ARROW",**PRIMARY)
        yield .05
    send("RIGHT_ARROW","RELEASE",**PRIMARY)
    yield .3
    assert layer.opacity==100.,layer.opacity
    f.result["opacity"]=layer.opacity
    assert not outside,outside
    f.result["ok"]=True


f.steps=exercise()
