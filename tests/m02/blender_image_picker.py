"""Use the isolated scene arguments of blender_rapid_tabs.py."""
import os, sys, time
from pathlib import Path

sys.path.insert(0,str(Path(__file__).parent))
import blender_rapid_tabs as f


def exercise():
    p=f.p
    if model:=os.getenv("CF_TEST_OPTIX"):
        prefs=f.ctx.preferences.addons["cycles"].preferences
        prefs.compute_device_type="OPTIX"
        prefs.refresh_devices()
        for device in prefs.devices:
            device.use=device.type=="OPTIX" and model in device.name
        assert any(d.use for d in prefs.devices)
        f.scene.cycles.device="GPU"
    f.area.spaces.active.image=f.bpy.data.images["Render Result"]
    f.area.tag_redraw()
    yield .45
    ui=p.ui
    layer=f.settings.layers.add()
    layer.paint="IMAGE"
    layer.enabled=True
    path=("picture",f"layer:{len(f.settings.layers)-1}")
    ui.tab="picture"
    ui.open["gradients"]=True
    ui.folded=False
    p._inspect(f.settings,path)
    for i in range(32):
        image=f.bpy.data.images.new(f"Picker test {i}",width=64,height=32,alpha=True,float_buffer=i%2==0)
        image.generated_color=(1.,.4,.15,.5)
    f.area.tag_redraw()
    yield .7
    upload=("image",)+path
    [(x,y,w,h)]=[(x,y,w,h) for k,x,y,w,h,_ in ui.hits if k==upload]
    assert p._find(round(x+w/2),round(y+h*1.5))[0]!=upload
    cold_files={im.session_uid for im in f.bpy.data.images if im.source=="FILE" and not im.has_data and im.packed_file}
    timings={}
    original=p._image_option
    def measure(c,im,*args):
        start=time.perf_counter()
        original(c,im,*args)
        if im:
            ms=round((time.perf_counter()-start)*1000,3)
            timings[im.name]=max(ms,timings.get(im.name,0))
    p._image_option=measure
    def open_menu(phase):
        timings.clear()
        ticks=[time.perf_counter()]
        f.click(("image",)+path)
        ticks.append(time.perf_counter())
        while time.perf_counter()-ticks[0]<.9:
            yield .001
            ticks.append(time.perf_counter())
        f.result[phase]=dict(click=round(1000*(ticks[1]-ticks[0]),3),
            gap=round(1000*max(b-a for a,b in zip(ticks,ticks[1:])),3),
            rows=sorted(timings.values(),reverse=True)[:5])
    yield from open_menu("cold")
    loaded=cold_files.intersection(ui.image_rows)
    assert loaded.issubset(p._menu_textures)
    cached={uid:p._menu_textures[uid] for uid in loaded}
    f.result["cached"]=len(cached)
    assert ui.sheet and ui.sheet[2][0][0] is None
    assert ui.sheet[1]=="UV Image"
    assert f.hit(("dismiss",))[1]>f.hit(("option",0))[1]
    f.click(("dismiss",))
    yield .6
    assert not ui.sheet and ui.inspector==path and layer.image is None
    yield from open_menu("warm")
    assert all(p._menu_textures.get(uid) is entry for uid,entry in cached.items())
    p._image_option=original
    f.result.update(count=len(ui.sheet[2]),maximum=ui.sheet_scroll_max,ready=len(ui.image_rows or ()),kind=image.type)
    assert ui.sheet_scroll_max and 1<len(ui.image_rows)<len(ui.sheet[2])-1
    first=ui.image_rows.copy()
    ui.sheet_scroll=ui.sheet_scroll_max
    f.area.tag_redraw()
    yield .9
    assert ui.image_rows and ui.image_rows!=first
    last=len(ui.sheet[2])-1
    key=("option",last)
    name=ui.sheet[2][last][0]
    f.g.test_select(None,f.ctx,f.hit(key))
    yield .2
    assert layer.image is None
    f.click(key)
    yield .5
    assert layer.image.name==name and not ui.sheet and not ui.image_rows
    # Select a file before its first row draw. The pending choice must be
    # cancelable, and a later click must commit exactly once after decoding.
    previous=layer.image
    fixture=Path(f.folder.name)/"Picker cold.png"
    source=f.bpy.data.images["Picker test 0"]
    source.save(filepath=str(fixture))
    for cancel in (True,False):
        cold=f.bpy.data.images.load(str(fixture),check_existing=False)
        cold.buffers_free()
        assert not cold.has_data
        f.click(upload)
        index=next(i for i,(value,_) in enumerate(ui.sheet[2]) if value==cold.name)
        p._dispatch(f.ctx,index)
        assert ui.sheet and layer.image==previous and cold.session_uid in p._pending_images
        if cancel:p._image_key(f.ctx,"ESC")
        limit=time.monotonic()+10
        while ui.sheet or cold.session_uid in p._pending_images or f.bpy.app.is_job_running("RENDER_PREVIEW"):
            assert time.monotonic()<limit
            yield .02
        yield .35
        assert layer.image==(previous if cancel else cold)
        assert cold.has_data
    f.result["early_selection"]=True
    f.result.update(ok=True,visible=len(first))


f.steps=exercise()
