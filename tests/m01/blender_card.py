"""One-render, 2K real card regression in a separate factory Blender UI.
Pass the scene copy after --. The same rendered beauty/Cryptomatte/UV passes
are used for both graph paths, so Cycles sampling noise cannot affect parity.
"""
import importlib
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


def pixels():
    viewer=ops.viewer_image()
    assert viewer and viewer.has_data and area.spaces.active.image==viewer
    a=np.empty(len(viewer.pixels),np.float32)
    viewer.pixels.foreach_get(a)
    return a


def exercise():
    bpy.ops.render.render()
    area.spaces.active.image=bpy.data.images["Render Result"]
    yield from settle()
    grade.tree_of(scene).nodes[grade.PREFIX+"Exposure"].inputs["Exposure"].default_value=settings.g_exposure
    yield from settle()
    before=pixels()
    index=next(i for i,item in enumerate(settings.items) if item.name=="card_face_debit")
    item=settings.items[index]
    # Compare shared coordinate images with three independently evaluated
    # affine chains using the same render and exact exposure.
    tree=grade.tree_of(scene)
    maps=[tree.nodes[grade.PREFIX+f"Map Layer {index} {j}"] for j in range(3)]
    coordinates=[tree.nodes[grade.PREFIX+f"UV coords Layer {index} {j}"] for j in range(3)]
    shared_count=len({node.inputs["UV"].links[0].from_node.name for node in maps})
    print("CARD UV SOURCES",shared_count,flush=True)
    for mapping,coords in zip(maps,coordinates):
        tree.links.new(coords.outputs[0],mapping.inputs["UV"])
    yield from settle()
    independent=pixels()
    np.testing.assert_array_equal(before,independent)
    grade.sync(scene)
    yield from settle()
    assert len({node.inputs["UV"].links[0].from_node.name for node in maps}) == shared_count
    assert shared_count == len({(g.image_x,g.image_y,g.image_rotation,g.image_scale) for g in item.layers})
    np.testing.assert_array_equal(independent,pixels())
    # Diverging transforms must reconnect only the edited layer.
    last=item.layers[2]
    original_x=last.image_x
    addon.panel._set_fill_value(settings,("mask",index,"layer:2"),last,"image_x",original_x+5.0)
    yield from settle()
    assert maps[2].inputs["UV"].links[0].from_node == coordinates[2]
    addon.panel._set_fill_value(settings,("mask",index,"layer:2"),last,"image_x",original_x)
    yield from settle()
    assert len({node.inputs["UV"].links[0].from_node.name for node in maps}) == shared_count
    # Removing the canonical coordinate branch must not strand the other maps.
    item.layers[0].paint = "SOLID"
    yield from settle()
    assert all(tree.nodes[grade.PREFIX+f"Map Layer {index} {j}"].inputs["UV"].is_linked for j in (1,2))
    item.layers[0].paint = "IMAGE"
    yield from settle()
    assert len({tree.nodes[grade.PREFIX+f"Map Layer {index} {j}"].inputs["UV"].links[0].from_node.name
                for j in range(3)}) == shared_count
    # Compare the restored source at the exact saved exposure.
    grade.tree_of(scene).nodes[grade.PREFIX+"Exposure"].inputs["Exposure"].default_value=settings.g_exposure
    yield from settle()
    before=pixels()
    np.testing.assert_array_equal(independent,before)
    print("CARD UV SHARING PASS",flush=True)
    # The settle pass must refresh the exact value without introducing an
    # exposure perturbation or leaving the previous Viewer frame visible.
    reference={}
    first=item.layers[0]
    original_opacity=first.opacity
    for opacity in (60.,80.)*4:
        completions=grade._compositing["finished"]
        addon.panel._set_fill_value(settings,("mask",index,"layer:0"),first,"opacity",opacity)
        yield from settle()
        assert grade._compositing["finished"]>completions
        assert tree.nodes[grade.PREFIX+"Exposure"].inputs["Exposure"].default_value==settings.g_exposure
        observed=pixels()
        if opacity in reference:
            np.testing.assert_array_equal(observed,reference[opacity])
        else:
            reference[opacity]=observed
    assert np.max(np.abs(reference[60.]-reference[80.])) > .01
    addon.panel._set_fill_value(settings,("mask",index,"layer:0"),first,"opacity",original_opacity)
    yield from settle()
    np.testing.assert_array_equal(before,pixels())
    print("CARD EXACT SETTLE PASS",flush=True)
    for j,g in enumerate(item.layers):
        path=("mask",index,f"layer:{j}")
        addon.panel._set_fill_value(settings,path,g,"image_x",g.image_x+12.0)
        addon.panel._set_fill_value(settings,path,g,"image_rotation",g.image_rotation+10.0)
    yield from settle()
    # Compare both graphs at the same exact value, using the same passes.
    def exact_exposure():
        grade.tree_of(scene).nodes[grade.PREFIX+"Exposure"].inputs["Exposure"].default_value=settings.g_exposure
    def sockets():
        nodes=grade.tree_of(scene).nodes
        result=[]
        for j in range(3):
            suffix=f" Layer {index} {j}"
            result.append((tuple(nodes[grade.PREFIX+"UV row0"+suffix].inputs[1].default_value),
                           tuple(nodes[grade.PREFIX+"UV row1"+suffix].inputs[1].default_value),
                           nodes[grade.PREFIX+"UV add0"+suffix].inputs[1].default_value,
                           nodes[grade.PREFIX+"UV add1"+suffix].inputs[1].default_value,
                           nodes[grade.PREFIX+"Layer "+str(index)+" "+str(j)].inputs["Opacity"].default_value))
        return result
    exact_exposure()
    yield from settle()
    incremental=pixels()
    original=sockets()
    assert np.max(np.abs(before-incremental)) > .01
    grade.sync(scene)
    exact_exposure()
    yield from settle()
    synced=pixels()
    print("CARD SYNC PARITY",np.max(np.abs(incremental-synced)),flush=True)
    assert sockets()==original
    grade.rebuild(scene)
    exact_exposure()
    yield from settle()
    rebuilt=pixels()
    assert sockets()==original
    error=np.max(np.abs(incremental-rebuilt))
    print("CARD PARITY",error,flush=True)
    assert error <= 2/65535
    print("M01 CARD PASS",flush=True)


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
