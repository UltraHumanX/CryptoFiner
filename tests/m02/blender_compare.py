"""Run with the same private scene arguments as blender_rapid_tabs.py."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent))
import blender_rapid_tabs as f

p,g,ctx=f.p,f.g,f.ctx
key=("wipe",)
flex=p._flex
sizes=[]
centers=[]
def measure(c,k,*args,**kwargs):
    rect=flex(c,k,*args,**kwargs)
    if k==key:
        sizes.append(tuple(v/c.u for v in rect))
        centers.append(rect[1]+rect[3]/2)
    return rect
p._flex=measure

def exercise():
    f.ctx.view_layer.use_pass_uv=True
    f.ctx.view_layer.update_render_passes()
    f.bpy.ops.render.render()
    f.area.spaces.active.image=f.bpy.data.images["Render Result"]
    deadline=f.time.perf_counter()+45
    while not f.ops.read_count or f.grade.busy():
        assert f.time.perf_counter()<deadline
        yield .025
    yield .45
    f.click(("compare",))
    # Measure rest with the same pointer state used at each zoom. The OS
    # cursor can be directly over the newly created handle on first draw.
    p.ui.keep_hover=f.time.perf_counter()+1.5
    g.test_select(None,ctx,(3,-1))
    yield .65
    assert p.ui.wipe==.5
    assert p.ui.hover!=key
    rest=sizes[-1][2]
    x,_=f.hit(key)
    y=round(centers[-1])
    u=p.ui.overlay_scale
    for sign in (-1,1):
        extra=round(x+sign*(rest/2+5)*u)
        assert p._find(extra,y)[0]==key,(extra,y,[hit for hit in p.ui.hits if hit[0]==key])
        assert p._find(round(x+sign*(rest/2+7)*u),y)[0]!=key
        assert p._find(extra,y+round(40*u))[0]!=key
    g.invoke(None,ctx,f.event(extra,y))
    assert p.ui.press==key and p.ui.wipe==.5
    g.exit(None,ctx,True)
    yield .6
    # Compare identical image-space distances at three actual editor zooms.
    f.result["reach"]=[]
    for ratio in (.5,2.,1.):
        # Even the editor corner can fall within the projected radius.
        p.ui.keep_hover=f.time.perf_counter()+1.5
        g.test_select(None,ctx,(3,-1))
        assert f.bpy.ops.image.view_zoom_ratio(ratio=ratio)=={"FINISHED"}
        yield .45
        x,y=f.hit(key)
        center=centers[-1]
        y+=80
        p.ui.keep_hover=f.time.perf_counter()+1.4
        reach=p.ui.wipe_zone[2]/2
        f.result["reach"].append(reach)
        assert abs(reach-1200*ratio)<1,(ratio,reach)
        assert abs(sizes[-1][2]-rest)<.05,(ratio,rest,sizes[-1][2],p.ui.hover)
        for distance,low,high in ((1220,-2,2),(1040,2,7),(618,35,45),(32,76,84)):
            near=x-round(distance*ratio)
            # On Retina the 16px sample can be inside the divider itself.
            # Check both the grip and an actual outside point at this zoom.
            if x-near < 13*u-.5:
                assert p._find(near,y)[0]==key
                near=x-round(13*u+3)
            g.test_select(None,ctx,(near,y))
            assert p.ui.hover!=key and p._find(near,y)[0]!=key
            yield .18
            assert low<centers[-1]-center<high,(ratio,distance,centers[-1]-center)
            assert p.ui.wipe==.5
    x+=5
    f.result["early_follow"]=True
    p._act(ctx,("compare_magnet",))
    yield .5
    assert abs(p.ui.wipe_zone[2]-26*p.ui.overlay_scale)<.01 and abs(centers[-1]-center)<1
    p.ui.keep_hover=f.time.perf_counter()+1.2
    g.test_select(None,ctx,(x,y))
    assert p.ui.hover==key
    yield .18
    assert abs(centers[-1]-y)<2. and p.ui.wipe==.5,centers[-5:]
    y-=120
    g.test_select(None,ctx,(x,y))
    yield .18
    assert abs(centers[-1]-y)<2.,centers[-5:]
    hover=sizes[-1][2]
    assert hover>rest+2,(rest,hover)
    g.invoke(None,ctx,f.event(x,y))
    g.modal(None,ctx,f.event(x,y),set())
    assert abs(p.ui.wipe-.5)<1e-8
    yield .2
    grab=sizes[-1][2]
    assert grab>hover+1,(grab,hover)
    x0,_,x1,_=p._frame_on_screen(ctx)
    cursor=(x,y)
    for sign in (-1,1):
        edge=x0 if sign<0 else x1
        dest=(round(edge+sign*90),y+60)
        yield from f.glide(cursor,dest[0]-cursor[0],dest[1]-cursor[1],90 if sign>0 else 55)
        cursor=dest
        yield .23
        assert p.ui.wipe==float(sign>0)
        assert abs(centers[-1]-(y+60))<1.
        assert sizes[-1][2]>grab+2 and p.ui.gesture.pull_x*sign>0
    yield from f.glide(cursor,x+36-cursor[0],y-cursor[1],55)
    target=.5+36/(x1-x0)
    assert abs(p.ui.wipe-target)<1e-8
    g.exit(None,ctx,False)
    assert p.ui.anim.bubbles[key].moving
    g.test_select(None,ctx,(3,3))
    yield .65
    assert abs(sizes[-1][2]-rest)<.05
    assert abs(centers[-1]-center)<.05
    x,y=f.hit(key)
    g.invoke(None,ctx,f.event(x,y))
    yield from f.glide((x,y),-45,0,30)
    g.exit(None,ctx,True)
    assert abs(p.ui.wipe-target)<1e-8
    p._act(ctx,("compare_magnet",))
    yield .2
    assert p.ui.wipe_zone
    layer=f.settings.layers.add()
    layer.paint="IMAGE"
    layer.enabled=True
    layer.image=f.bpy.data.images.new("UV drag probe",width=16,height=16)
    layer.image_scale=100
    path=("picture",f"layer:{len(f.settings.layers)-1}")
    p.ui.open["gradients"]=True
    p._inspect(f.settings,path)
    f.area.tag_redraw()
    yield .7
    # A two-card panel may occlude the wipe in a compact Image Editor.
    if p._inside(p.ui.side_box,x0+(x1-x0)*target,centers[-1]):
        _,bottom,width,height=p.ui.side_box
        p._place_window(("side_drag",),8*u,bottom,width,height,u)
        f.area.tag_redraw()
        yield .45
    x,y=f.hit(key)
    point=(x-100,y+90)
    p.ui.keep_hover=f.time.perf_counter()+1.
    g.test_select(None,ctx,point)
    assert p.ui.hover==("uvdrag",)+path,p.ui.hover
    yield .25
    assert abs(centers[-1]-point[1])<5
    before=(layer.image_x,layer.image_y)
    g.invoke(None,ctx,f.event(*point))
    yield from f.glide(point,40,-160,72)
    yield .25
    assert p.ui.press==("uvdrag",)+path and (layer.image_x,layer.image_y)!=before
    assert abs(centers[-1]-(y-70))<5 and p.ui.wipe==target
    g.exit(None,ctx,False)
    f.result["uv_drag"]=True
    p._toggle_wipe(f.scene)
    assert p.ui.wipe is None and not any(m[4] in {"A01","A02"} for m in p.ui.feedback)
    yield .4
    # Keep one local plane across releases. Use actual hit targets and data
    # from the real UV pass, including the first click after moving an image.
    frame=p.ui.uv_frame
    assert frame and p.ui.uv_hit is not None
    # Inspector occlusion must never move a UV grip, even for one redraw.
    def grips():
        return [(k[0],x+w/2,y+h/2) for k,x,y,w,h,_ in p.ui.hits
                if k[0] in {"uvdrag","uvrotate","uvscale"} and k[1:]==path]
    original=grips()
    _,cx,cy=next(grip for grip in original if grip[0]=="uvdrag")
    _,_,width,height=p.ui.side_box
    for left,covered in ((cx-width/2,True),(8*u,False)):
        p._place_window(("side_drag",),left,cy-height/2,width,height,u)
        f.area.tag_redraw()
        for _ in range(12):
            yield .035
            assert grips()==original,(grips(),original)
        assert p._inside(p.ui.side_box,cx,cy)==covered,(p.ui.side_box,cx,cy)
        hit=p._find(cx,cy)[0]
        assert (hit==("uvdrag",)+path)!=covered,(hit,p.ui.side_box,cx,cy)
        suffix=".uv-covered.png" if covered else ".uv-revealed.png"
        f.bpy.ops.screen.screenshot(filepath=str(f.output.with_suffix(suffix)))
    f.result["uv_stationary_grips"]=True
    # At high zoom the real handles can be offscreen. Their logical hits
    # must stay on the projected corners, including the rotation arm.
    import numpy as np
    start_scale=layer.image_scale
    layer.image_scale=400.
    f.area.tag_redraw()
    yield .45
    (center,_),_,corners=p._uv_geometry(frame[1],p._frame_on_screen(ctx),layer)
    mid=(corners[2]+corners[3])*.5
    knob=mid+25*p.ui.overlay_scale*(mid-center)/np.linalg.norm(mid-center)
    projected=np.vstack((center,knob,corners))
    np.testing.assert_allclose([(x,y) for _,x,y in grips()],projected,atol=1.e-5)
    outside=sum(not (0<=x<f.region.width and 0<=y<f.region.height) for x,y in projected)
    assert outside, projected
    f.result["uv_offscreen_grips"]=int(outside)
    # Fit the test image, so the next gestures actually use visible points.
    radius=max(np.linalg.norm(corners-center,axis=1))
    layer.image_scale=min(start_scale,400.*min(f.region.width,f.region.height)*.18/radius)
    f.area.tag_redraw()
    yield .6
    scale=layer.image_scale
    angle=layer.image_rotation
    def gesture(kind,delta,cancel=False):
        k=(kind,)+path
        try:x,y=f.hit(k)
        except AssertionError:
            f.result["unreachable"]=dict(kind=kind,handles=[(a[0],x+w/2,y+h/2,str(p._find(round(x+w/2),round(y+h/2))[0]))
                for a,x,y,w,h,d in p.ui.hits if a[0].startswith("uv")],
                box=p.ui.box,side=p.ui.side_box,viewport=(f.region.width,f.region.height))
            raise
        g.invoke(None,ctx,f.event(x,y))
        assert p.ui.press==k
        yield from f.glide((x,y),*delta,frames=32)
        g.exit(None,ctx,cancel)
    for delta in [(12,5),(-12,-5),(8,-6),(-8,6)]:
        yield from gesture("uvdrag",delta)
        yield .2
        assert p.ui.uv_frame is frame and layer.image_rotation==angle and layer.image_scale==scale
    yield from gesture("uvscale",(18,13))
    yield .25
    assert layer.image_scale!=scale and layer.image_rotation==angle
    assert p.ui.uv_frame is frame
    yield from gesture("uvrotate",(31,-8))
    yield .25
    assert layer.image_rotation!=angle and p.ui.uv_frame is frame
    saved=(layer.image_x,layer.image_y,layer.image_scale,layer.image_rotation)
    yield from gesture("uvrotate",(-20,17),cancel=True)
    yield .3
    assert saved==(layer.image_x,layer.image_y,layer.image_scale,layer.image_rotation)
    f.result.update(uv_plane=True,uv_rotate=True,uv_scale=True,uv_cancel=True)
    f.result.update(ok=True,rest=rest,hover=hover,grab=grab,samples=len(sizes))
f.steps=exercise()
