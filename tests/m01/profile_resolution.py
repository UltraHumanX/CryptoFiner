"""Resolution profile for the real card scene in a separate factory Blender UI.
Pass a disposable scene copy after --. The same layer opacity edits
are measured after a fresh render at each resolution. The scene is never saved.
"""
import importlib
import ctypes as ct
import statistics
import sys
import tempfile
import time
import traceback
from pathlib import Path

import bpy
import numpy as np

assert bpy.app.factory_startup and not bpy.app.background
root = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(root.parent))
addon=importlib.import_module(root.name)
addon.register()
bpy.ops.wm.open_mainfile(filepath=sys.argv[-1],load_ui=True,use_scripts=False)
scene=bpy.context.scene
settings=scene.crypto_color
grade,ops=addon.grade,addon.ops
grade.warm_up=lambda *_:None
folder=tempfile.TemporaryDirectory()
settings.out_dir=folder.name
scene.cycles.samples=2
scene.cycles.use_denoising=False
scene.render.resolution_x=scene.render.resolution_y=2000
scene.render.resolution_percentage=100
area=max((a for w in bpy.context.window_manager.windows for a in w.screen.areas
          if a.type=="IMAGE_EDITOR"),key=lambda a:a.width*a.height)
index=next(i for i,item in enumerate(settings.items) if item.name=="card_face_debit")
item=settings.items[index]
assert [g.mode for g in item.layers]==["COLOR","SCREEN","SCREEN"]
assert len(item.layers)==3 and all(g.paint=="IMAGE" and g.image for g in item.layers)
print("CARD",[(g.mode,round(g.opacity,2),tuple(g.image.size),g.image.colorspace_settings.name)
              for g in item.layers],flush=True)


def settle():
    started=time.perf_counter()
    while grade.busy() or not ops.read_count or time.perf_counter()-started<.8:
        assert time.perf_counter()-started<45
        area.tag_redraw()
        yield .01


start_events=[]
times=[]
def pre(*args):
    start_events.append(time.perf_counter())


def post(*args):
    if start_events: times.append((time.perf_counter()-start_events[-1])*1000)


bpy.app.handlers.composite_pre.append(pre)
bpy.app.handlers.composite_post.append(post)


def exercise():
    for res in (500,1000,1500,2000,3000):
        scene.render.resolution_x=scene.render.resolution_y=res
        expected_read=ops.read_count+1
        bpy.ops.render.render()
        area.spaces.active.image=bpy.data.images['Render Result']
        start=time.perf_counter()
        while (ops.read_count<expected_read or grade.busy() or ops.viewer_image() is None
               or tuple(ops.viewer_image().size)!=(res,res)):
            assert time.perf_counter()-start<45,(res,ops.read_count,expected_read,settings.status)
            yield .02
        yield from settle()
        tree=grade.tree_of(scene)
        counters=(ct.c_size_t*9)()
        assert ct.windll.psapi.GetProcessMemoryInfo(ct.c_void_p(-1),ct.byref(counters),ct.sizeof(counters))
        for name in ('CCB Layer 0 0','CCB Layer 1 0'):
            node=tree.nodes[name]
            orig=node.inputs['Opacity'].default_value
            times.clear()
            start_events.clear()
            wall=[]
            for i in range(12):
                previous=len(times)
                t=time.perf_counter()
                node.inputs['Opacity'].default_value=.4+(.02 if i%2 else .04)
                area.tag_redraw()
                while len(times)==previous:
                    assert time.perf_counter()-t<5,(res,name)
                    yield .003
                wall.append((time.perf_counter()-t)*1000)
            print('RESOLUTION',res,name,'job median',round(statistics.median(times),2),'wall median',round(statistics.median(wall),2),'wall p95',round(float(np.percentile(wall,95)),2),'RAM MiB',round(counters[2]/2**20),flush=True)
            node.inputs['Opacity'].default_value=orig
            yield from settle()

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

bpy.app.timers.register(tick,first_interval=1)
