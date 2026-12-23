"""Run only in a separate factory Blender UI with -- <package> <test.blend>.
Never saves the input file. Outputs go to a temporary directory.
"""
import bpy
import os
import importlib
import sys
import time
import traceback
import tempfile
from pathlib import Path
import numpy as np

assert bpy.app.factory_startup and not bpy.app.background and not bpy.data.filepath
root, source = map(Path,sys.argv[-2:])
sys.path.insert(0,str(root.parent))
addon = importlib.import_module(root.name)
addon.register()
bpy.ops.wm.open_mainfile(filepath=str(source),load_ui=True,use_scripts=False)
grade, panel, ops = addon.grade, addon.panel, addon.ops
scene = bpy.context.scene
settings = scene.crypto_color
folder = tempfile.TemporaryDirectory()
settings.out_dir = folder.name
scene.cycles.samples = 2
if os.getenv("CF_FULL"):
    scene.render.compositor_precision = "FULL"
scene.cycles.use_denoising = False
scene.render.use_persistent_data = False
area = max((a for a in bpy.context.window_manager.windows[0].screen.areas if a.type=="IMAGE_EDITOR"),key=lambda a:a.width)
region = next(r for r in area.regions if r.type=="WINDOW")
clock = time.perf_counter
frames = []
seen = []
def draw():
    if bpy.context.area == area:
        frames.append(clock())
        if hasattr(panel,"drag_preview"):
            seen.append(panel.drag_preview.draws)

def settle():
    start = clock()
    while not ops.read_count or grade.busy() or clock()-start < .65:
        assert clock()-start<45,(ops.reading,settings.status)
        yield .025

def run():
    print("RENDER",flush=True)
    bpy.ops.render.render()
    area.spaces.active.image = bpy.data.images["Render Result"]
    yield from settle()
    assert area.spaces.active.image == ops.viewer_image()
    bg=scene.ccb_preview
    mode=os.getenv("CF_BACKGROUND")
    if mode:
        bg.enabled=True
        bg.paint="GRADIENT" if mode=="FADE" else mode
        if mode=="FADE":
            bg.alpha_b=20
        if mode=="IMAGE":
            bg.image=bpy.data.images.new("Preview fixture",128,64)
            bg.image.generated_color=(.25,.4,.7,1.)
    print("READY",len(settings.items),list(ops.viewer_image().size),scene.ccb_preview.enabled,flush=True)
    if os.getenv("CF_KEEP_LAYERS"):
        index=settings.index
        print("SAVED STACK",index,sum(len(it.layers) for it in settings.items),flush=True)
    else:
        index=0
        addon.props.muted = True
        for i,it in enumerate(settings.items):
            it.layers.clear()
            if i==0:
                for j,mode in enumerate(filter(None,os.getenv("CF_PREFIX","").split(","))):
                    lower=it.layers.add()
                    lower.enabled=True
                    lower.mode=mode
                    lower.opacity=68+j*7
                    lower.color_a,lower.color_b=(.32,.82,.16),(.74,.08,.51)
                    lower.angle=37+j*39
            g=it.layers.add()
            g.kind=os.getenv("CF_KIND","LINEAR") if i==0 else "LINEAR"
            g.enabled=True
            g.mode=os.getenv("CF_BLEND","NORMAL") if i==0 else "NORMAL"
            g.opacity=100
            g.color_a,g.color_b=(.8,.1,.2),(.1,.6,.9)
        settings.index=0
        if os.getenv("CF_GRAIN"):
            settings.grain=float(os.getenv("CF_GRAIN"))
        addon.props.muted=False
        grade.rebuild(scene)
    control=os.getenv("CF_CONTROL")
    index=int(os.getenv("CF_INDEX",index))
    layer=int(os.getenv("CF_LAYER",0))
    settings.index=index
    count=int(os.getenv("CF_STOPS", "0"))
    move_stop=bool(os.getenv("CF_DRAG_STOP"))
    insert=bool(os.getenv("CF_INSERT"))
    if count:
        addon.props.muted=True
        g=settings.items[index].layers[layer]
        for j in range(count-int(insert)):
            pt=g.stops.add()
            pt.position=100*(j+1)/(count+1)
            pt.color=(.14+.03*j,.76-.02*j,.32+.01*j)
            pt.alpha=100
        addon.props.muted=False
        grade.sync(scene)
    yield from settle()
    with bpy.context.temp_override(area=area,region=region):
        if os.getenv("CF_ZOOM"):
            bpy.ops.image.view_zoom_ratio(ratio=float(os.getenv("CF_ZOOM")))
    yield .15
    with bpy.context.temp_override(area=area,region=region):
        panel._here(bpy.context)
        ui=panel.ui
        ui.tab="layers"
        path=("mask",index,f"layer:{layer}")
        ui.folded=False
        g=settings.items[index].layers[layer]
        ui.edit=path if g.paint=="GRADIENT" else None
        ui.inspector=None
        ui.image_move=None
        if control:
            key=(("amount",)+path if control=="opacity" else
                 ("number",)+path+("stop",0,"alpha") if control=="alpha" else
                 ("slider",)+path+(control,))
            print("CONTROL",key,g.paint,g.opacity,len(g.stops),flush=True)
            if g.paint=="IMAGE":
                print("UV",ops.uv_pass is not None,getattr(ops,"uv_valid",None) is not None,
                      bpy.data.colorspace.working_space,g.image.type,g.image.channels,g.image.alpha_mode,
                      g.image.is_float,g.image.colorspace_settings.name,flush=True)
        ui.press=("hstop",0) if move_stop else ("hend",)
        ui.press_value=(g.angle,g.scale,tuple(g.offset))
        if hasattr(panel,"_begin_drag_preview"):
            started=clock()
            if control:
                ui.press=key
                if hasattr(panel,"_begin_fill_control"):
                    panel._begin_fill_control(bpy.context, settings, key)
            else:
                panel._begin_drag_preview(bpy.context,settings,g)
            which=0
            if insert:
                which=panel._new_stop(scene,g,.42)
                assert which == count-1
                ui.press=("hstop",which)
            print("PRESS ms",round(1000*(clock()-started),2),flush=True)
            print("CACHE",bool(ui.drag_preview),len(ops.preview_masks),ui.clip,area.spaces.active.display_channels,flush=True)
    yield .1
    yield from snapshot()
    frames.clear()
    seen.clear()
    before=grade._compositing["finished"]
    start=clock()
    for i in range(300):
        with bpy.context.temp_override(area=area,region=region):
            panel._here(bpy.context)
            left,bottom,right,top=settings.items[index].bbox
            target=(1000*(left+right)+800*(right-left)*np.cos(.04*i),
                    1000*(bottom+top)+800*(top-bottom)*np.sin(.04*i))
            if not (os.getenv("CF_KEEP_LAYERS") or os.getenv("CF_BBOX")):
                target=(840+300*np.cos(.04*i),870+280*np.sin(.04*i))
            x,y=panel._to_region(bpy.context,target)
            if control:
                value=50+45*np.sin(.05*i)
                if control.startswith("image_"):
                    value=110+value if control=="image_scale" else value-50
                if hasattr(panel,"_set_fill_value"):
                    panel._set_fill_value(settings,path, g.stops[0] if control=="alpha" else g, control,value)
                else:
                    setattr(g.stops[0] if control=="alpha" else g,control,value)
            elif move_stop:
                panel._move_stop(g,which,.5+.4*np.sin(.05*i))
            else:
                panel._move_handle(bpy.context,settings,"hend",x,y,False)
            area.tag_redraw()
        yield .004
    elapsed=clock()-start
    print("DRAG",elapsed,len(frames),"composites",grade._compositing["finished"]-before,"preview",len(set(seen)), "p95",np.percentile(np.diff(frames)*1000,95),flush=True)
    if hasattr(panel,"drag_preview"):
        if control:
            # Compare the same UI state on both sides (pressed amount text
            # has a different tint). Keep the actual preview active.
            ui.press=None
            area.tag_redraw()
            yield .25
        yield from snapshot()
        state=ui.drag_preview
        assert state and "output" in state
        predicted=np.array(state["output"].read(),dtype=np.float32).reshape(state["base_tex"].height,state["base_tex"].width,4)
        offset=state["offset"]
        panel.drag_preview.finish(scene,ui)
    ui.press=None
    yield from settle()
    if hasattr(panel,"drag_preview"):
        yield from snapshot()
        d=np.abs(captures[1]-captures[-1])
        difference=np.abs(captures[0]-captures[-1])
        mask=difference.max(axis=2)>.02
        print("ALL QUANTILES",np.percentile(d.max(axis=2),[50,90,95,99,99.9,100]),"bad",np.count_nonzero(d.max(axis=2)>.03),flush=True)
        bad=np.argwhere(d.max(axis=2)>.03)
        if len(bad):print("OUTLIERS",bad[:5],offset,state["output"].width,state["output"].height,flush=True)
        print("SCREEN MAX",difference.max(),d.max(),flush=True)
        assert mask.any(), "Viewer did not change"
        print("SCREEN",mask.sum(),"before",np.percentile(difference[mask],[50,95,100]),"after",np.percentile(d[mask],[50,95,99,100]),flush=True)
        x,y=offset
        h,w=predicted.shape[:2]
        image=np.empty((*tuple(ops.viewer_image().size)[::-1],4),np.float32)
        ops.viewer_image().pixels.foreach_get(image.ravel())
        delta=np.abs(image[y:y+h,x:x+w]-predicted)
        print("DELTA",np.percentile(delta,[50,95,99,99.9,100]),"mean",delta.mean(),flush=True)
        if delta.max()>2**-9:
            row,col,channel=np.unravel_index(delta.argmax(),delta.shape)
            weight=np.array(state["weight_tex"].read(),dtype=np.float32).reshape(h,w)
            base=np.array(state["base_tex"].read(),dtype=np.float32).reshape(h,w,4)
            print("MAX ERROR",(x+col,y+row,channel),"weight",weight[row,col],"base",base[row,col],
                  "predicted",predicted[row,col],"actual",image[y+row,x+col],"inverse",state.get("inverse"),flush=True)
        assert len(set(seen)) / elapsed >= 60
        # The default Viewer uses half precision. At unit intensity one
        # binary16 ULP is 2**-10; both the captured and final Viewer are rounded.
        tolerance = 5e-6 if scene.render.compositor_precision == "FULL" else 2**-9
        assert delta.max() <= tolerance, (delta.max(), tolerance)
        # Compare actual screen output with the compositor after release.
        # Quantization to the display adds a code step and UI chrome can change.
        assert np.percentile(d[mask],99) <= 2/255
        assert np.count_nonzero(d.max(axis=2) > .03) == 0
        assert getattr(ui,"drag_preview",None) is None
    print("M01 DRAG PASS",flush=True)

captures=[]
def snapshot():
    # Exclude selection handles from the two pixel comparisons only.
    original=panel._draw_handles
    panel._draw_handles=lambda *args: None
    area.tag_redraw()
    yield .15
    with bpy.context.temp_override(area=area,region=region):
        path=str(Path(folder.name)/"screen.png")
        bpy.ops.screen.screenshot_area(filepath=path)
        captures.append(ops._load_display(path))
    panel._draw_handles=original

steps=run()
def tick():
    try:return next(steps)
    except StopIteration:pass
    except Exception:traceback.print_exc()
    ops.masks_written()
    folder.cleanup()
    bpy.ops.wm.quit_blender()

handler=bpy.types.SpaceImageEditor.draw_handler_add(draw,(),"WINDOW","POST_PIXEL")
bpy.app.timers.register(tick,first_interval=1)
