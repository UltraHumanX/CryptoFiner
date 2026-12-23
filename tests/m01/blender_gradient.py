"""Exercise the actual Add Effect operator and the drag update on a 14-mask tree."""
import importlib
from pathlib import Path
import sys
import time
import tempfile
import bpy
import numpy as np

root = Path(sys.argv[-1]) if "--" in sys.argv else Path(__file__).resolve().parents[2]
sys.path.insert(0,str(root.parent))
addon = importlib.import_module(root.name)
addon.register()
grade, panel = addon.grade, addon.panel
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.samples = 1
scene.cycles.use_denoising = False
scene.render.resolution_x = scene.render.resolution_y = 96
scene.render.resolution_percentage = 100
layer = bpy.context.view_layer
layer.use_pass_cryptomatte_object = True
layer.update_render_passes()
grade.enter(scene)
scene.render.compositor_device = "CPU"
settings = scene.crypto_color
for i in range(14):
    item = settings.items.add()
    item.name = "Cube" if i==0 else f"Other{i}"
grade.rebuild(scene)
tree = grade.tree_of(scene)
rebuild = grade.rebuild
calls = []


def track(scene):
    calls.append(1)
    return rebuild(scene)


grade.rebuild = track
times = []
for base in (("mask",0),("mask",0),("picture",),("mask",12)):
    panel.ui.layer_base = base
    start = time.perf_counter()
    assert bpy.ops.crypto_color.choose(value="GRADIENT",add=True)=={"FINISHED"}
    times.append(round((time.perf_counter()-start)*1000,2))
    g = panel._owner(settings,base).layers[-1]
    g.color_a,g.color_b = (.8,.2,.1),(.1,.2,.8)
    g.opacity = 65
print("ADD ms",times,"rebuilds",len(calls),flush=True)
path = ("mask",0,"layer:1")
g = panel._owner(settings,path)
times = []
for i in range(100):
    start = time.perf_counter()
    addon.props.muted = True
    g.angle,g.scale,g.offset = i, 50+i, (.002*i,.1)
    addon.props.muted = False
    if hasattr(grade,"request_handle"):
        grade.request_handle(scene,path)
    else:
        grade.request(scene)
    times.append((time.perf_counter()-start)*1000)
print("HANDLE ms",np.percentile(times,[50,95,99]),flush=True)
writes = grade._writes
grade.sync(scene)
assert writes == grade._writes, "Handle differs from full sync"


def pixels(folder):
    bpy.ops.render.render()
    output = str(Path(folder)/"output.png")
    addon.ops._save_render(bpy.data.images["Render Result"],scene,output,"PNG16")
    return addon.ops._load_display(output)


with tempfile.TemporaryDirectory() as folder:
    fast = pixels(folder)
    rebuild(scene)
    np.testing.assert_array_equal(fast,pixels(folder))
    g.angle = -45
    assert np.max(np.abs(fast-pixels(folder))) > .01
if "--" not in sys.argv:
    assert not calls, calls
    for target in (g, scene.ccb_preview):
        definition = target.bl_rna.properties["kind"]
        assert panel._choices(definition) == [("LINEAR","Linear"),("RADIAL","Radial")]
        for legacy in ("ANGULAR", "DIAMOND"):
            target.kind = legacy
            assert target.kind == legacy
        target.kind = "RADIAL"
        assert target.kind == "RADIAL"
        target.kind = "LINEAR"
    panel.ui.target = (path,"kind")
    assert bpy.ops.crypto_color.choose(value="ANGULAR",add=False) == {"CANCELLED"}
    assert g.kind == "LINEAR"
    settings.items[0].fill_type = "GRADIENT"
    for path in (("mask",0,"ramp"), ("picture","grad1"), ("mask",0,"grad2")):
        gradient = panel._owner(settings,path)
        gradient.enabled = True
        addon.props.muted = True
        gradient.angle = 43
        addon.props.muted = False
        grade.request_handle(scene,path)
        before = grade._writes
        grade.sync(scene)
        assert before == grade._writes, path
    # Both radial endpoints pivot about the other. The midpoint translates both.
    from unittest.mock import patch
    path = ("mask",0,"layer:1")
    panel.ui.edit, panel.ui.tab, settings.index = path, "layers", 0
    g = panel._owner(settings, path)
    g.kind = "RADIAL"
    settings.items[0].bbox = (0,0,1,1)
    with patch.object(grade, "request_fill", wraps=grade.request_fill) as local_request:
        stop = panel._new_stop(scene, g, .35)
        assert stop is not None and len(g.stops) == 1
        panel._remove_stop(scene, g, stop)
        assert not g.stops and local_request.call_count == 2
        assert all(call.args == (scene, path) for call in local_request.call_args_list)
    print("LOCAL STOP EDIT PASS")
    for key, moving, fixed in (("hstart",0,1),("hend",1,0),("hmiddle",2,None)):
        old = np.array(panel._line_points(bpy.context,settings,g))
        delta = np.array([3.,-2.])
        target = old[moving]+delta
        with patch.object(panel,"_from_region",return_value=target):
            panel._move_handle(bpy.context,settings,key,0,0,False)
        new = np.array(panel._line_points(bpy.context,settings,g))
        np.testing.assert_allclose(new[moving],target,atol=1e-4)
        if fixed is None:
            np.testing.assert_allclose(new,old+delta,atol=1e-4)
        else:
            np.testing.assert_allclose(new[fixed],old[fixed],atol=1e-4)
    print("RADIAL HANDLES PASS")
    for shape in ("SOLID", "IMAGE", "RADIAL", "LINEAR"):
        group = grade._gradient_group("NORMAL", 1, shape)
        nodes = list(group.nodes)
        operations = [getattr(n, "operation", None) for n in nodes]
        assert ("DOT_PRODUCT" in operations) == (shape == "LINEAR")
        assert ("LENGTH" in operations) == (shape == "RADIAL")
        assert any(n.bl_idname == "CompositorNodeImageCoordinates" for n in nodes) == (shape in {"LINEAR", "RADIAL"})
        print("CHAIN", shape, len(nodes))
    # Structural changes outside the append contract must still rebuild.
    settings.items[0].layers.remove(1)
    grade.request(scene)
    assert calls and grade.PREFIX+"Layer 0 1" not in tree.nodes
    # Build an isolated radial fill with intermediate stops directly, then
    # compare it with the group produced by editing an existing stack.
    settings.items[0].stack_mode="MULTIPLY"
    layer=settings.items[0].layers[0]
    layer.kind="RADIAL"
    layer.mode="SOFT_LIGHT"
    stop=layer.stops.add()
    stop.position=37
    stop.alpha=65
    grade.sync(scene)
    key=grade.PREFIX+"Layer 0 0"
    expected=grade._gradient_group("SOFT_LIGHT",2,"RADIAL",True)
    assert tree.nodes[key].node_tree==expected
    with tempfile.TemporaryDirectory() as folder:
        edited=pixels(folder)
        with patch.object(grade,"_swap_group",side_effect=AssertionError("placeholder group")):
            rebuild(scene)
        assert tree.nodes[key].node_tree==expected
        np.testing.assert_array_equal(edited,pixels(folder))
addon.unregister()
print("GRADIENT PASS")
