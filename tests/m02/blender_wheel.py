"""Blender UI A/B probe. Use --enable-event-simulate and blender_rapid_tabs arguments.
Measures input to observable property change, not GPU presentation.
"""
import sys,math,time,statistics
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent))
import blender_rapid_tabs as f
p,bpy=f.p,f.bpy
def exercise():
    prefs=bpy.context.preferences.addons["cycles"].preferences
    prefs.compute_device_type="OPTIX"
    prefs.refresh_devices()
    for d in prefs.devices:d.use=d.type=="OPTIX" and "RTX 5080" in d.name
    assert any(d.use for d in prefs.devices)
    f.scene.cycles.device="GPU"
    bpy.ops.render.render()
    f.area.spaces.active.image=bpy.data.images["Render Result"]
    for i in range(900):
        if f.ops.read_count and not f.grade.busy():break
        yield .05
    assert f.ops.read_count
    layer=f.settings.layers.add()
    layer.paint="GRADIENT"
    layer.enabled=True
    path=("picture",f"layer:{len(f.settings.layers)-1}")
    f.settings.layer_index=len(f.settings.layers)-1
    p.ui.tab="picture";p.ui.folded=False;p.ui.open["gradients"]=True
    p._inspect(f.settings,path)
    f.area.tag_redraw()
    yield 1.5
    def send(x,y,t="MOUSEMOVE",v="NOTHING"):
        f.window.event_simulate(type=t,value=v,x=round(x),y=round(y))
    key=("stopcolor",*path,"color_a")
    x,y=f.hit(key);x+=f.region.x;y+=f.region.y
    # Blender may defer the first simulated move until a button event.
    # Establish hover without clicking the swatch or moving the image.
    send(x,y);yield .25
    if p.ui.hover!=key:
        send(x,y,"MIDDLEMOUSE","PRESS");yield .08
        send(x,y,"MIDDLEMOUSE","RELEASE");yield .3
    assert p.ui.hover==key and not p.ui.sheet
    tmp=[]
    if hasattr(p,'CCB_PT_picker') and not hasattr(p,'_wheel_draw'):
        orig=p.CCB_PT_picker.draw
        def trace(self,ctx):
            tmp.append(True)
            orig(self,ctx)
        p.CCB_PT_picker.draw=trace
    start=time.perf_counter()
    send(x,y,"LEFTMOUSE","PRESS");yield .01
    send(x,y,"LEFTMOUSE","RELEASE")
    for i in range(100):
        if tmp or any(k==('wheel','hs') for k,*_ in p.ui.hits):break
        yield .001
    f.result['open_ms']=round((time.perf_counter()-start)*1000,2)
    assert tmp or p.ui.sheet
    yield .65
    if p.ui.sheet:
        x,y=f.hit(('wheel','hs'));x+=f.region.x;y+=f.region.y
    else:
        # Native popup centers its wheel just left of the click on this display.
        assert tmp
        x-=12
    send(x,y);yield .2
    previous=tuple(layer.color_a)
    start=time.perf_counter()
    send(x,y,"LEFTMOUSE","PRESS")
    yield .001
    while tuple(layer.color_a)==previous and time.perf_counter()-start<.2:yield .001
    f.result['grab_ms']=round((time.perf_counter()-start)*1000,2)
    assert tuple(layer.color_a)!=previous
    yield .06
    samples=[];colors=set()
    for i in range(200):
        start=time.perf_counter()
        previous=tuple(layer.color_a)
        send(x+(20+.14*i)*math.cos(.18*i),y+(20+.14*i)*math.sin(.18*i))
        yield .001
        while tuple(layer.color_a)==previous and time.perf_counter()-start<.05:yield .001
        samples.append((time.perf_counter()-start)*1000)
        colors.add(tuple(layer.color_a))
    start=time.perf_counter()
    send(x,y,"LEFTMOUSE","RELEASE")
    yield .001
    f.result['release_tick_ms']=round((time.perf_counter()-start)*1000,2)
    yield .5
    s=sorted(samples)
    f.result.update(unique=len(colors),median=statistics.median(s),p95=s[189],p99=s[197],maximum=s[-1],over16=sum(t>16.67 for t in s))
    assert len(colors)==200
    f.result['ok']=True
f.steps=exercise()
