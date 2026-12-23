"""Interactive M01 regression: registered scroll operator and drawn layout."""
import importlib
from pathlib import Path
import sys
import traceback
from types import SimpleNamespace

import bpy

assert not bpy.app.background and bpy.app.factory_startup
root = (Path(sys.argv[-1]) if "--installed" in sys.argv else Path(__file__).resolve().parents[2])
sys.path.insert(0, str(root.parent))
addon = importlib.import_module(root.name)
addon.register()
panel = addon.panel
scene = bpy.context.scene
addon.grade.enter(scene)
area = max(bpy.context.screen.areas, key=lambda a: a.width*a.height)
area.type = 'IMAGE_EDITOR'
area.spaces.active.image = bpy.data.images['Render Result']


def wheel(x, y, direction=1):
    with bpy.context.temp_override(area=area,region=region):
        # Blender's window.event_simulate does not route mouse events into the
        # isolated test window on every host. Exercise the actual invoke path
        # and dispatch the registered operator with the resulting region state.
        operator=SimpleNamespace(execute=lambda context: bpy.ops.crypto_color.panel_scroll(step=direction))
        event=SimpleNamespace(type="WHEELDOWNMOUSE" if direction>0 else "WHEELUPMOUSE",mouse_region_x=x,mouse_region_y=y)
        return panel.CCB_OT_panel_scroll.invoke(operator,bpy.context,event)


def pan(x,y,dy):
    with bpy.context.temp_override(area=area,region=region):
        operator=SimpleNamespace(pan_pixels=0)
        operator.execute=lambda context: bpy.ops.crypto_color.panel_scroll(pan_pixels=operator.pan_pixels)
        event=SimpleNamespace(type="TRACKPADPAN",mouse_region_x=x,mouse_region_y=y,
                              mouse_y=region.y+int(y),mouse_prev_y=region.y+int(y)-dy)
        return panel.CCB_OT_panel_scroll.invoke(operator,bpy.context,event)


def check_trackpad(view,x,y):
    import ctypes
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory() as folder:
        lib=Path(folder)/"phases.dylib"
        subprocess.run(["xcrun","clang","-fobjc-arc","-dynamiclib",
                        str(Path(__file__).with_name("scroll_phases.m")),
                        "-framework","AppKit","-framework","CoreGraphics","-o",str(lib)],check=True)
        phase=ctypes.PyDLL(str(lib)).test_scroll
    phase.argtypes=[ctypes.c_int]*3
    phase.restype=None
    api=panel.native.ScrollView.api
    config=bpy.context.window_manager.keyconfigs.user
    items=[k.idname for k in config.keymaps["Image"].keymap_items
           if k.active and k.type=="TRACKPADPAN" and k.value=="ANY"
           and (k.any or not (k.ctrl or k.shift or k.alt or k.oskey))]
    assert items.index("crypto_color.panel_scroll")<items.index("image.view_pan"),items
    assert panel.DEFAULT_SCALE==panel._scale_percent(bpy.context)==85
    phase(1,0,0)
    assert pan(4,4,11)=={"PASS_THROUGH"} and api.cf_scroll_claimed()<0
    phase(2,0,-8)
    assert pan(x,y,1)=={"FINISHED"} and api.cf_scroll_claimed()<0
    assert pan(4,4,1)=={"PASS_THROUGH"}
    phase(4,0,0)

    def begin(px,py,delta):
        phase(1,0,0)
        phase(2,0,delta)
        # A sentinel delta distinguishes original NSEvent delivery from fallback.
        assert pan(px,py,1)=={"FINISHED"} and api.cf_scroll_claimed()
        return view.scroll_position

    def stationary(px,py):
        before=(view.scroll,view.side_scroll,view.sheet_scroll,view.scroll_position)
        phase(1,0,0)
        for i in range(48):
            phase(2,0,-3)
            assert pan(px,py,1)=={"FINISHED"} and api.cf_scroll_claimed()>0
        phase(4,0,0)
        phase(0,1,-3)
        assert pan(4,4,1)=={"FINISHED"}
        phase(0,3,0)
        phase(0,0,-2)
        assert wheel(px,py)=={"FINISHED"}
        assert (view.scroll,view.side_scroll,view.sheet_scroll,view.scroll_position)==before
        phase(0,0,-2)
        assert wheel(4,4)=={"PASS_THROUGH"}
        api.cf_scroll_clear()

    box=(12,12,30,30)
    for field,value in (("notice_boxes",(box,)),("closing_sheet_box",box),("entry",{"box":box}),
                        ("side_box",box),("folded",True)):
        old=getattr(view,field,None)
        setattr(view,field,value)
        try:stationary(x,y) if field=="folded" else stationary(20,20)
        finally:setattr(view,field,old)
    pos=begin(x,y,-12)
    samples=[]
    for i in range(15):
        phase(2,0,-4)
        pan(x,y,1)
        yield .016
        samples.append(view.scroll)
    phase(4,0,0)
    yield .01
    print("DIRECT",samples,view.scroll,pos.offset,pos.moving,flush=True)
    assert view.scroll>50 and len(set(samples))>=6 and samples==sorted(samples)
    before=view.scroll
    phase(0,1,-6)
    for i in range(8):
        phase(0,2,-3)
        assert pan(4,4,1)=={"FINISHED"}
        yield .018
    phase(0,3,0)
    yield .3
    print("MOMENTUM",view.scroll,pos.moving,flush=True)
    assert view.scroll>before and not pos.moving
    pos=begin(x,y,90)
    for i in range(8):
        phase(2,0,22)
        pan(x,y,-1)
        yield .015
    yield .18
    print("EDGE",view.scroll,pos.offset,pos.moving,flush=True)
    assert view.scroll==0 and pos.offset<0
    phase(4,0,0)
    returning=[]
    for i in range(120):
        phase(0,1 if not i else 2,6)
        assert pan(x,y,-1)=={"FINISHED"}
        yield .016
        if i%4==0:returning.append(pos.offset)
    phase(0,3,0)
    print("RETURN",returning,pos.moving,flush=True)
    assert any(v<0 for v in returning) and not any(returning[9:])
    yield .15
    assert not pos.moving
    with bpy.context.temp_override(area=area,region=region):
        panel._here(bpy.context)
        panel._menu(("image","bg"),"Choose image",[(str(i),str(i)) for i in range(100)])
        area.tag_redraw()
    yield .5
    mx,my,mw,mh=view.sheet_box
    bx,by,bw,bh=view.box
    # Simulate a smaller modal dropdown exposing the panel behind it.
    view.sheet_box=(mx,my,20,20)
    try:
        stationary(bx+bw/2,by+bh/2)
        limit=view.sheet_scroll_max
        view.sheet_scroll_max=0
        try:stationary(mx+10,my+10)
        finally:view.sheet_scroll_max=limit
    finally:view.sheet_box=(mx,my,mw,mh)
    pos=begin(mx+mw/2,my+mh/2,-6)
    yield .1
    print("MENU",view.sheet_scroll,pos.offset,pos.key,flush=True)
    assert 0<view.sheet_scroll<1 and pos.key[2]=="menu"
    phase(2,0,100)
    pan(mx+mw/2,my+mh/2,-1)
    yield .1
    phase(8,0,0)
    yield .65
    print("CANCEL",view.sheet_scroll,pos.offset,pos.moving,flush=True)
    assert view.sheet_scroll==0 and pos.offset==0 and not pos.moving
    assert view.scroll==0
    view.sheet=view.sheet_box=None
    area.tag_redraw()
    yield .4
    # The same Cocoa event path routes the side inspector and nested list.
    saved=view.tab,view.side_box,view.side_scroll_max,view.side_scroll,view.list_top
    entries=scene.crypto_color.items
    size=len(entries)
    try:
        view.side_box=(x-10,y-10,20,20)
        view.side_scroll_max=120
        view.side_scroll=0
        pos=begin(x,y,-8)
        assert pos.key[2]=="side"
        phase(4,0,0)
        view.side_box=None
        view.tab="mask"
        view.list_top=0
        while len(entries)<=panel.MASK_ROWS:
            entries.add()
        hits=view.hits
        view.hits=(*hits,(("list",0),x-10,y-10,20,20,None))
        try:
            pos=begin(x,y,-8)
            assert pos.key[2]=="objects"
            phase(4,0,0)
        finally:
            view.hits=hits
    finally:
        while len(entries)>size:
            entries.remove(len(entries)-1)
        view.tab,view.side_box,view.side_scroll_max,view.side_scroll,view.list_top=saved
    phase(0,0,-2)
    assert wheel(x,y)=={"FINISHED"}
    yield .45
    print("WHEEL",view.scroll,flush=True)
    assert view.scroll>0
    phase(0,0,2)
    assert wheel(x,y,-1)=={"FINISHED"}
    yield .45
    assert view.scroll==0
    api.cf_scroll_clear()
    view.scroll_position=None
    settings=scene.crypto_color
    addon.props.muted=True
    try:
        item=settings.items.add()
        item.name="card_face_debit"
        for _ in range(3):item.layers.add().paint="IMAGE"
        settings.index=len(settings.items)-1
    finally:
        addon.props.muted=False
    scale_fn=panel._panel_scale
    saved=view.tab,view.no_active,view.scroll
    panel._panel_scale=lambda *args:1.632
    try:
        view.tab="layers"
        view.no_active=False
        view.scroll=0
        area.tag_redraw()
        yield .7
        bx,by,bw,bh=view.box
        print("SHORT",view.scroll_max,view.main_room,view.box,flush=True)
        phase(1,0,0)
        phase(2,0,90)
        assert pan(bx+bw/2,by+bh/2,-1)=={"FINISHED"}
        yield .15
        print("STRETCH",getattr(view.scroll_position,"offset",None),flush=True)
        phase(4,0,0)
        assert view.scroll_max==0 and view.scroll_position is None
        stationary(bx+bw/2,by+bh/2)
        print("SCROLL CAPTURE PASS",flush=True)
    finally:
        panel._panel_scale=scale_fn
        view.tab,view.no_active,view.scroll=saved
        addon.props.muted=True
        try:
            settings.items.remove(len(settings.items)-1)
        finally:
            addon.props.muted=False
        api.cf_scroll_clear()
        area.tag_redraw()
    yield .5
    print("TRACKPAD PASS",items,view.scroll_max,flush=True)


def resize(axis, target):
    # Factory Layout has a Properties column to the right and Timeline below.
    horizontal=axis=='width'
    boundary=(area.x+area.width+1,area.y+area.height//2) if horizontal else (
        area.x+area.width//2,area.y-1)
    delta=target-getattr(region,axis)
    with bpy.context.temp_override(area=area,region=region):
        result=bpy.ops.screen.area_move(x=boundary[0],y=boundary[1],
                                        delta=delta if horizontal else -delta)
        assert result=={'FINISHED'}, (axis,target,result)
    yield .35
    assert abs(getattr(region,axis)-target)<=2,(axis,target,region.width,region.height)


def check_resize(view):
    # A single card fits below the two-card threshold. Resize while Global
    # is scrolled, including a frame where no controls can be shown.
    for axis,small,large in [('width',310,900),('height',320,680)]:
        saved=view.scroll
        yield from resize(axis,small)
        assert view.size_hidden and wheel(150,150)=={'PASS_THROUGH'}
        yield from resize(axis,400)
        assert not view.size_hidden and view.tab=='picture' and view.scroll>0
        assert view.scroll==min(saved,view.scroll_max),(axis,saved,view.scroll,view.scroll_max)
        x,y,w,h=view.box
        before=view.scroll
        assert wheel(x+w/2,y+h/2,-1)=={'FINISHED'} and view.scroll<before
        yield from resize(axis,large)
    settings=scene.crypto_color
    addon.props.muted=True
    try:
        item=settings.items.add()
        item.name='Resize test'
        for _ in range(24):
            layer=item.layers.add()
        layer.paint='GRADIENT'
        layer.opacity=38
        settings.index=len(settings.items)-1
        path=('mask',settings.index,'layer:23')
    finally:
        addon.props.muted=False
    with bpy.context.temp_override(area=area,region=region):
        panel._here(bpy.context)
        view.tab='layers'
        view.no_active=False
        view.scroll=120
        panel._inspect(settings,path)
        area.tag_redraw()
    yield .6
    print('RESIZE START',region.width,region.height,view.box,view.side_box,flush=True)
    for axis,minimum in [('width',639),('height',362)]*2:
        # Leave room above the Timeline's minimum height snap point.
        original=min(getattr(region,axis),680 if axis=='height' else 1000)
        x,y,w,h=view.box
        px,py=int(x+w/2),int(y+h/2)
        assert wheel(px,py)=={'FINISHED'}
        saved=view.scroll
        for target in (minimum-40,minimum+5):
            yield from resize(axis,target)
            assert view.size_hidden and not view.hits and not view.box and not view.side_box
            px,py=region.width//2,region.height//2
            assert wheel(px,py)=={'PASS_THROUGH'}
            with bpy.context.temp_override(area=area,region=region):
                assert panel.CCB_GT_panel.test_select(None,bpy.context,(px,py))==-1
                assert panel.CCB_GT_panel.invoke(None,bpy.context,None)=={'PASS_THROUGH'}
            assert view.scroll==saved
        for target in (minimum+24,minimum+5,original):
            yield from resize(axis,target)
            assert not view.size_hidden and view.inspector==path and view.tab=='layers'
            assert settings.index==path[1] and item.layer_index==23 and layer.opacity==38
            assert view.scroll==saved,(saved,view.scroll)
            x,y,w,h=view.box
            sx,sy,sw,sh=view.side_box
            assert 0<=sx<sx+sw<x<x+w<=region.width and min(y,sy)>=0
            with bpy.context.temp_override(area=area,region=region):
                panel._here(bpy.context)
                for action in ('addlayer','compare','copy_image','save'):
                    key,a,b,c,d,_=next(hit for hit in view.hits if hit[0][0]==action)
                    assert 0<=b<b+d<=region.height and panel._find(a+c/2,b+d/2)[0]==key
            assert wheel(x+w/2,y+h/2,-1)=={'FINISHED'} and view.scroll<saved
            assert wheel(x+w/2,y+h/2)=={'FINISHED'} and view.scroll==saved
        print('RESIZE PASS',axis,original,flush=True)


def exercise():
    global region
    yield .5
    region = next(r for r in area.regions if r.type == 'WINDOW')
    area.tag_redraw()
    yield .5
    view = panel._views[region.as_pointer()]
    with bpy.context.temp_override(area=area, region=region):
        panel._here(bpy.context)
        view.open['background'] = view.open['settings'] = True
        view.advanced = True
        scene.ccb_preview.enabled = True
        scene.ccb_preview.paint = 'GRADIENT'
    area.tag_redraw()
    yield .5
    x, y, w, h = view.box
    px, py = x+w*.7, y+h*.5
    with bpy.context.temp_override(area=area, region=region):
        assert bpy.ops.crypto_color.panel_scroll.poll()
        keymap = bpy.context.window_manager.keyconfigs.addon.keymaps['Image']
        expected={('WHEELUPMOUSE',-1),('WHEELDOWNMOUSE',1)}
        if sys.platform=="darwin":expected.add(("TRACKPADPAN",0))
        assert {(item.type,item.properties.step) for item in keymap.keymap_items
                if item.idname=='crypto_color.panel_scroll'} ==expected
    if sys.platform=='darwin':
        yield from check_trackpad(view,px,py)
        if '--trackpad-only' in sys.argv:return
    # Scroll before exercising any other gizmo interaction.
    yield .1
    for _ in range(8):
        assert wheel(px,py)=={'FINISHED'}
        yield .03
    yield .4
    assert view.scroll > 120, view.scroll
    for _ in range(25):
        wheel(px,py)
        yield .015
    yield .4
    bottom = view.scroll
    assert bottom > 300, bottom
    assert any(hit[0]==('mode',0) for hit in view.hits), [hit[0] for hit in view.hits]
    # Wheel bursts can be dispatched before any new draw. Immediately reversing
    # at the edge must move the target, rather than undo an invisible overscroll.
    for _ in range(20):
        wheel(px,py)
    assert abs(view.scroll-bottom)<.01, (view.scroll,bottom)
    wheel(px,py,-1)
    assert view.scroll<bottom-20, (view.scroll,bottom)
    previous=view.scroll
    assert wheel(4,4)=={'PASS_THROUGH'}
    assert view.scroll==previous
    for _ in range(5):
        wheel(px,py,-1)
        yield .03
    yield .4
    assert view.scroll < bottom-100, (view.scroll,bottom)
    # Closing and reopening sections changes the true content limit while the
    # card height is animating. Scroll through both transitions.
    for advanced in (False,True):
        with bpy.context.temp_override(area=area,region=region):
            panel._here(bpy.context)
            view.advanced=advanced
            area.tag_redraw()
        for _ in range(30):
            wheel(px,py)
            yield .01
        yield .3
        assert abs(view.scroll-view.scroll_max)<.01
    assert any(hit[0]==('mode',0) for hit in view.hits)
    before=view.scroll
    with bpy.context.temp_override(area=area,region=region):
        panel._here(bpy.context)
        panel._menu(('image','bg'),'Choose image',[(str(i),str(i)) for i in range(100)])
        area.tag_redraw()
    yield .35
    mx,my,mw,mh=view.sheet_box
    for _ in range(50):
        wheel(mx+mw/2,my+mh/2)
    assert view.sheet_scroll==view.sheet_scroll_max>0
    wheel(mx+mw/2,my+mh/2,-1)
    assert view.sheet_scroll==view.sheet_scroll_max-3
    assert wheel(4,4)=={'PASS_THROUGH'} and view.scroll==before
    with bpy.context.temp_override(area=area,region=region):
        panel._here(bpy.context)
        view.sheet=view.sheet_box=None
        area.tag_redraw()
    yield .3
    wheel(px,py,-1)
    assert view.scroll<before-20
    before=view.scroll
    with bpy.context.temp_override(area=area,region=region):
        area.spaces.active.show_gizmo=False
        assert not bpy.ops.crypto_color.panel_scroll.poll()
        area.spaces.active.show_gizmo=True
    assert view.scroll==before
    print('SCROLL LIMIT / REVERSE',round(bottom,2),round(view.scroll_max,2),flush=True)
    yield from check_resize(view)
    print('M01 SCROLL PASS', flush=True)


steps = exercise()
def tick():
    try:
        return next(steps)
    except StopIteration:
        pass
    except Exception:
        traceback.print_exc()
        print('SCROLL FAILED',flush=True)
    bpy.ops.wm.quit_blender()

bpy.app.timers.register(tick, first_interval=.5)
