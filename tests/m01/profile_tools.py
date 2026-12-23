"""M01 interactive tool audit on a private scene copy, no saves.
Run factory Blender UI with -- <package directory> <scene copy>.
Reports UI draw cadence, compositor completions, accelerated image updates and
release-to-settle latency separately. Completions are a proxy for image cadence.
"""
import bpy
import importlib
import os
import sys
import time
import tempfile
import traceback
from pathlib import Path

import numpy as np

assert bpy.app.factory_startup and not bpy.app.background and not bpy.data.filepath
root, source = map(Path, sys.argv[-2:])
sys.path.insert(0, str(root.parent))
addon = importlib.import_module(root.name)
addon.register()
bpy.ops.wm.open_mainfile(filepath=str(source), load_ui=True, use_scripts=False)
scene = bpy.context.scene
settings = scene.crypto_color
grade, panel, ops = addon.grade, addon.panel, addon.ops
folder = tempfile.TemporaryDirectory()
settings.out_dir = folder.name
scene.cycles.samples = 2
scene.cycles.use_denoising = False
scene.render.use_persistent_data = False
area = max((a for w in bpy.context.window_manager.windows for a in w.screen.areas
            if a.type == "IMAGE_EDITOR"), key=lambda a: a.width*a.height)
window = next(w for w in bpy.context.window_manager.windows if area in w.screen.areas[:])
region = next(r for r in area.regions if r.type == "WINDOW")
clock = time.perf_counter
frames = []
images = []
last = None
successful = 0
cancelled = 0
latest_input = None
job_input = None
job_started = None
job_latencies = []
job_durations = []


def started(*_):
    global job_input, job_started
    job_input, job_started = latest_input, clock()


def completed(*_):
    global successful
    successful += 1
    now = clock()
    if job_input is not None and job_started is not None:
        job_latencies.append((now-job_input)*1000)
        job_durations.append((now-job_started)*1000)


def cancelled_job(*_):
    global cancelled
    cancelled += 1


bpy.app.handlers.composite_pre.append(started)
bpy.app.handlers.composite_post.append(completed)
bpy.app.handlers.composite_cancel.append(cancelled_job)


def draw():
    global last
    if bpy.context.area == area:
        now = clock()
        frames.append(now)
        revision = (grade._compositing["finished"], panel.drag_preview.draws)
        if revision != last:
            images.append(now)
            last = revision


def settle():
    start = clock()
    while not ops.read_count or grade.busy() or clock()-start < .65:
        assert clock()-start < 90, (ops.reading, settings.status)
        yield .01


def exercise():
    global latest_input
    bpy.ops.render.render()
    area.spaces.active.image = bpy.data.images["Render Result"]
    yield from settle()
    assert area.spaces.active.image == ops.viewer_image()
    print("AUDIT SCENE", source.name, len(settings.items), tuple(ops.viewer_image().size), flush=True)
    selected = next(i for i,it in enumerate(settings.items) if any(g.paint=="GRADIENT" and g.enabled for g in it.layers))
    gradient_layer = next(j for j,g in enumerate(settings.items[selected].layers) if g.paint=="GRADIENT" and g.enabled)
    uv = next(((i,j) for i,it in enumerate(settings.items) for j,g in enumerate(it.layers)
              if g.paint=="IMAGE" and g.enabled and g.image), None)
    cases = []
    for prop in ("g_exposure","g_temperature","g_tint","g_brightness","g_contrast","g_gamma",
                 "g_offset","g_hue","g_saturation","g_highlights","g_shadows","g_whites","g_blacks",
                 "level_black","level_white","level_middle","grain","vignette","vignette_size","vignette_soft",
                 "stack_opacity","glare_strength","glare_threshold","glare_size","glare_saturation"):
        cases.append((("picture",), prop))
    for prop in ("exposure","temperature","tint","contrast","highlights","shadows","hue","saturation",
                 "fill","feather","stack_opacity"):
        cases.append((("mask",selected), prop))
    for prop in ("opacity","alpha_a","alpha_b","angle","scale","pos_a","pos_b"):
        cases.append((("mask",selected,f"layer:{gradient_layer}"),prop))
    if uv:
        for prop in ("opacity","image_x","image_y","image_rotation","image_scale"):
            cases.append((("mask",uv[0],f"layer:{uv[1]}"),prop))
    # Activation of vignette is included in the vignette case. Its size and
    # feather are measured with a visible vignette.
    only = set(os.getenv("CF_AUDIT_ONLY","").split(",")) - {""}
    for path,prop in cases:
        if only and prop not in only:
            continue
        with bpy.context.temp_override(window=window,area=area,region=region):
            panel._here(bpy.context)
            ui = panel.ui
            if path[0]=="mask":
                settings.index=path[1]
            ui.tab="layers" if len(path)==3 else ("mask" if path[0]=="mask" else "picture")
            ui.inspector=None
            ui.edit=path if len(path)==3 and panel._owner(settings,path).paint=="GRADIENT" else None
            ui.image_move=None
            ui.folded=False
            owner=panel._owner(settings,path)
            if len(path)==3 and path[-1].startswith('layer:'):
                panel._owner(settings,path[:-1]).layer_index=int(path[-1][6:])
            original=getattr(owner,prop)
            vignette=settings.vignette
            glare=settings.glare
            if prop.startswith("glare_") and not glare:
                settings.glare=True
            if prop in ("vignette_size","vignette_soft") and not vignette:
                settings.vignette=-35
            area.tag_redraw()
        yield from settle()
        key=("slider",)+path+(prop,)
        definition=owner.bl_rna.properties[prop]
        lo,hi=definition.soft_min,definition.soft_max
        lower=max(lo,original-(hi-lo)*.18)
        upper=min(hi,original+(hi-lo)*.18)
        if upper==lower:
            continue
        pressed=clock()
        with bpy.context.temp_override(window=window,area=area,region=region):
            ui.press=key
            panel._begin_fill_control(bpy.context,settings,key)
        cached=bool(ui.drag_preview)
        press_ms=(clock()-pressed)*1000
        prepared=bool(cached and ui.drag_preview.get('prepared'))
        frames.clear()
        images.clear()
        job_latencies.clear()
        job_durations.clear()
        before=grade._compositing["finished"]
        complete_before,cancel_before=successful,cancelled
        start=clock()
        for j in range(100):
            value=lower+(upper-lower)*(.5+.45*np.sin(j*.14))
            with bpy.context.temp_override(window=window,area=area,region=region):
                latest_input=clock()
                panel._set_slider(settings,key,panel._display(prop,value))
                area.tag_redraw()
            yield .005
        duration=clock()-start
        count=len(frames)
        image_count=len(images)
        comps=grade._compositing["finished"]-before
        success=successful-complete_before
        cancels=cancelled-cancel_before
        p95=float(np.percentile(np.diff(images)*1000,95)) if len(images)>1 else float("nan")
        job_p95=float(np.percentile(job_latencies,95)) if job_latencies else float("nan")
        job_median=float(np.median(job_durations)) if job_durations else float("nan")
        latest_input=None
        released=clock()
        predicted=None
        if os.getenv('CF_AUDIT_PARITY') and ui.drag_preview and 'output' in ui.drag_preview:
            state=ui.drag_preview
            texture=state['output']
            predicted=np.array(texture.read(),dtype=np.float32).reshape(texture.height,texture.width,4)
            offset=state['offset']
        with bpy.context.temp_override(window=window,area=area,region=region):
            ui.press=None
            panel.drag_preview.finish(scene,ui)
        while grade.busy():
            assert clock()-released<30
            yield .005
        if predicted is not None:
            image=ops.viewer_image()
            data=np.empty((*tuple(image.size)[::-1],4),np.float32)
            image.pixels.foreach_get(data.ravel())
            x,y=offset
            h,w=predicted.shape[:2]
            delta=np.abs(data[y:y+h,x:x+w]-predicted)
            print('PARITY',path,prop,np.percentile(delta,[95,99,99.9,100]),'mean',delta.mean(),flush=True)
        print("CONTROL",path,prop,"overlay",cached,"prepared",prepared,"press ms",round(press_ms,2),"UI FPS",round(count/duration,1),
              "image Hz",round(image_count/duration,1),"image p95 ms",round(p95,1),
              "completions",comps,"successful",success,"completion Hz",round(success/duration,1),
              "job median ms",round(job_median,1),"input-to-completion p95 ms",round(job_p95,1),
              "duration s",round(duration,3),"cancelled",cancels,"settle ms",round((clock()-released)*1000,1),flush=True)
        setattr(owner,prop,original)
        if prop in ("vignette_size","vignette_soft"):
            settings.vignette=vignette
        if prop.startswith("glare_"):
            settings.glare=glare
        yield from settle()
    print("M01 TOOL AUDIT COMPLETE",flush=True)


steps=exercise()
def tick():
    try:
        return next(steps)
    except StopIteration:
        pass
    except Exception:
        traceback.print_exc()
    ops.masks_written()
    folder.cleanup()
    bpy.ops.wm.quit_blender()

handle=bpy.types.SpaceImageEditor.draw_handler_add(draw,(),"WINDOW","POST_PIXEL")
bpy.app.timers.register(tick,first_interval=1)
