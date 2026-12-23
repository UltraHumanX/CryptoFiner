"""Factory UI Blender, 2K Viewer. Separate screen redraw and compositor latency."""
import importlib
from pathlib import Path
import sys
import time
import traceback
import bpy
import numpy as np

assert bpy.app.factory_startup and not bpy.app.background and not bpy.data.filepath
root = Path(sys.argv[-1]) if "--" in sys.argv else Path(__file__).resolve().parents[2]
sys.path.insert(0,str(root.parent))
addon = importlib.import_module(root.name)
addon.register()
grade, ops = addon.grade, addon.ops
scene = bpy.context.scene
settings = scene.crypto_color
scene.render.engine = "CYCLES"
scene.cycles.samples = 1
scene.cycles.use_denoising = False
scene.render.resolution_x = scene.render.resolution_y = 2000
scene.render.resolution_percentage = 100
layer = bpy.context.view_layer
layer.use_pass_cryptomatte_object = layer.use_pass_uv = True
layer.update_render_passes()
scene.camera.location = (0,0,15)
scene.camera.rotation_euler = (0,0,0)
scene.camera.data.type = "ORTHO"
scene.camera.data.ortho_scale = 20
bpy.data.objects.remove(bpy.data.objects["Cube"],do_unlink=True)
bpy.ops.mesh.primitive_plane_add(size=1.8)
tile = bpy.context.object
for i in range(100):
    obj = tile if not i else tile.copy()
    if i:
        scene.collection.objects.link(obj)
    obj.name = "Patch%03d"%i
    obj.location = ((i%10)*2-9,(i//10)*2-9,0)
image = bpy.data.images.new("UV",32,32)
image.generated_color = (.3,.2,.1,1)
area = max(bpy.context.screen.areas,key=lambda a:a.width*a.height)
area.type = "IMAGE_EDITOR"
frames = []
clock = time.perf_counter


def draw():
    if bpy.context.area == area:
        frames.append(clock())


def exercise(counts=None, after_count=None):
    bpy.ops.render.render()
    # render_complete already queued a read of all 100 planes. This benchmark
    # supplies its own increasing subset, so cancel that timer before yielding.
    ops._invalidate_reads()
    ops._read_started.add(scene.name)
    area.spaces.active.image = bpy.data.images["Render Result"]
    grade.enter(scene)
    ops.show_live(scene)
    print("DEVICE",scene.render.compositor_device,scene.render.compositor_precision,flush=True)
    if counts is None:
        counts=(14,) if "--handles" in sys.argv else (1,9,10,25,50,100)
    for count in counts:
        addon.props.muted = True
        for i in range(len(settings.items), count):
            item = settings.items.add()
            item.name = "Patch%03d"%i
            item.exposure = .2
            x,y = i%10,i//10
            item.bbox = (x*.1,y*.1,(x+1)*.1,(y+1)*.1)
            g = item.layers.add()
            g.enabled = True
            g.color_a,g.color_b = (.8,.1,.1),(.1,.8,.2)
            if i%5 == 4:
                g.paint,g.image = "IMAGE",image
        addon.props.muted = False
        grade.rebuild(scene)
        area.tag_redraw()
        yield .8
        if "--handles" in sys.argv:
            panel = addon.panel
            panel.ui.layer_base = ("mask", 0)
            start = clock()
            assert bpy.ops.crypto_color.choose(value="GRADIENT",add=True)=={"FINISHED"}
            print("ADD operator ms",round(1000*(clock()-start),2),flush=True)
            while grade.busy():
                assert clock()-start < 15
                yield .005
            print("ADD settled ms",round(1000*(clock()-start),2),flush=True)
            frames.clear()
            g = settings.items[0].layers[-1]
            path = ("mask",0,"layer:1")
            start = clock()
            finished = grade._compositing["finished"]
            samples = []
            for j in range(240):
                t = clock()
                addon.props.muted = True
                g.angle, g.scale, g.offset = (j%180)-90, 50+j%100, (.001*j,0)
                addon.props.muted = False
                if hasattr(grade,"request_handle"):
                    grade.request_handle(scene,path)
                else:
                    grade.request(scene)
                samples.append((clock()-t)*1000)
                area.tag_redraw()
                yield .008
            elapsed = clock()-start
            print("DRAG",round(elapsed,2),"seconds, frames",len(frames),"composites",
                  grade._compositing["finished"]-finished,"p95 draw ms",
                  round(np.percentile(np.diff(frames)*1000,95),2),"p95 dispatch ms",
                  round(np.percentile(samples,95),2),flush=True)
            while grade.busy():
                assert clock()-start < 30
                yield .005
            # The settle pass can change exposure by 2e-6. Check actual geometry.
            node = grade.tree_of(scene).nodes[grade.PREFIX+"Layer 0 1"]
            def geometry():
                return tuple(tuple(node.inputs[k].default_value) for k in ("Center","Direction","Orientation"))
            last = geometry()
            grade.sync(scene)
            assert last == geometry()
            continue
        times = []
        frames.clear()
        cpu = time.process_time()
        start = clock()
        for k in range(12):
            assert len(settings.items)==count,(count,len(settings.items))
            before = grade._compositing["finished"]
            t = clock()
            settings.items[0].layers[0].angle = k*10
            while grade._compositing["finished"] <= before or grade.busy():
                assert clock()-t < 20, (count,grade._compositing)
                area.tag_redraw()
                yield .005
            assert ops.viewer_image() and ops.viewer_image().has_data
            assert len(settings.items)==count and not ops.reading,(count,len(settings.items),ops.reading)
            times.append((clock()-t)*1000)
        print("BENCH",count,"first",round(times[0],1),"edit-to-settle",
              np.round(np.percentile(times[1:],[50,95,99]),1),"draw intervals",
              np.round(np.percentile(np.diff(frames)*1000,[50,95,99]),1) if len(frames)>1 else None,
              "cpu cores",round((time.process_time()-cpu)/(clock()-start),2),
              "waiting",grade._compositing["waiting"],flush=True)
        if after_count is not None:
            yield from after_count(count)
    print("LIVE PROFILE PASS",flush=True)


handle = bpy.types.SpaceImageEditor.draw_handler_add(draw,(),"WINDOW","POST_PIXEL")
steps = exercise()


def tick():
    try:
        return next(steps)
    except StopIteration:
        pass
    except Exception:
        traceback.print_exc()
        print("LIVE PROFILE FAIL",flush=True)
    bpy.types.SpaceImageEditor.draw_handler_remove(handle,"WINDOW")
    bpy.ops.wm.quit_blender()


bpy.app.timers.register(tick,first_interval=.5)
