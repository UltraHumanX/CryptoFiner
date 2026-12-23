"""Blender 5.3 factory process. Optionally open a disposable scene copy first."""
import importlib
from pathlib import Path
import sys
import tempfile
import time
import traceback
import bpy
import numpy as np

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root.parent))
addon = importlib.import_module(root.name)
addon.register()
grade = addon.grade
scene = bpy.context.scene
if not bpy.data.filepath:
    grade.enter(scene)
    scene.crypto_color.layers.add().paint = "SOLID"
    grade.sync(scene)
assert grade.EFFECTS and grade.is_on(scene)
print("BEFORE", len(grade.tree_of(scene).nodes), flush=True)
grade.migrate_all()
tree = grade.tree_of(scene)
print("AFTER", len(tree.nodes), flush=True)
assert tree is not None
layers = len(scene.crypto_color.layers)
masks = len(scene.crypto_color.items)
view = scene.crypto_color.grade_view
external = bpy.data.node_groups.new("User", "CompositorNodeTree")
external.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
user = external.nodes.new("CompositorNodeRLayers")
user.name = "CCB User"
output = external.nodes.new("NodeGroupOutput")
external.links.new(user.outputs[0], output.inputs[0])
scene.compositor_effects.new("User").node_group = external

for deletion in ("disable", "group", "nodes", "effect"):
    if deletion == "nodes":
        tree.nodes.clear()
    elif deletion == "effect":
        scene.compositor_effects.remove(grade._effect(scene))
    elif deletion == "group":
        bpy.data.node_groups.remove(tree)
    addon.unregister()
    assert grade.tree_of(scene) is None, "CryptoFiner graph survived disable"
    assert output.inputs[0].links[0].from_node == user
    addon.register()
    grade.migrate_all()
    assert grade.is_on(scene)
    tree = grade.tree_of(scene)
    assert tree is not None, "missing effect after re-enable"
    assert len(scene.crypto_color.layers) == layers and len(scene.crypto_color.items) == masks
    assert scene.crypto_color.grade_view == view
    assert tree.nodes["CCB Straight"].inputs[0].links[0].from_node.type == "GROUP_INPUT"
    assert grade._base_nodes(tree)[1].inputs[0].links[0].from_node.name == "CCB Premultiplied"
    assert output.inputs[0].links[0].from_node == user
    before = tree.nodes["CCB Exposure"].as_pointer()
    grade.migrate_all()
    assert tree.nodes["CCB Exposure"].as_pointer() == before
    assert sum(bool(t.get(grade.EFFECT_KEY)) for t in grade.compositor_trees(scene)) == 1
    assert len(scene.compositor_effects) == 2

scene.crypto_color.glare = True
grade.rebuild(scene)
count = len(tree.nodes)
for _ in range(3):
    grade.rebuild(scene)
    assert len(tree.nodes) == count
assert output.inputs[0].links[0].from_node == user
print("LIFECYCLE PASS", masks, layers, count, flush=True)


def live():
    with tempfile.TemporaryDirectory() as folder:
        bpy.data.node_groups.remove(external)
        scene.crypto_color.out_dir = folder
        scene.render.engine = "CYCLES"
        scene.cycles.samples = 2
        scene.render.resolution_x = scene.render.resolution_y = 256
        scene.render.resolution_percentage = 100
        layer = bpy.context.view_layer
        layer.use_pass_cryptomatte_object = True
        layer.update_render_passes()
        area = max(bpy.context.screen.areas, key=lambda a: a.width*a.height)
        area.type = "IMAGE_EDITOR"
        addon.unregister()
        assert grade.tree_of(scene) is None
        addon.register()
        yield .5
        assert grade.tree_of(scene) is not None
        bpy.ops.render.render()
        area.spaces.active.image = bpy.data.images["Render Result"]
        ops = addon.ops

        def settle():
            start = time.monotonic()
            while (time.monotonic() - start < .8 or ops.owners_of(scene) is None or grade.busy()
                   or not ops.viewer_image() or not ops.viewer_image().has_data
                   or area.spaces.active.image != ops.viewer_image()):
                assert time.monotonic() - start < 30, (scene.crypto_color.status, grade._compositing)
                yield .1

        def pixels():
            path = str(Path(folder) / "preview.png")
            ops._save_render(ops.viewer_image(), scene, path, "PNG16")
            return ops._load_display(path)

        yield from settle()
        reads = ops.read_count
        addon.unregister()
        assert grade.tree_of(scene) is None
        addon.register()
        yield from settle()
        assert ops.read_count > reads
        old = pixels()
        fill = scene.crypto_color.layers.add()
        fill.enabled = True
        fill.color_a = (1, 0, 0)
        fill.color_b = (0, 0, 1)
        fill.opacity = 100
        for kind in ("SOLID", "GRADIENT"):
            fill.paint = kind
            yield from settle()
            new = pixels()
            delta = np.max(np.abs(new - old))
            print("LIFECYCLE", kind, delta, flush=True)
            assert delta > .01
            old = new
        print("LIFECYCLE LIVE PASS", len(scene.crypto_color.items), ops.read_count, flush=True)


if bpy.app.background:
    addon.unregister()
else:
    steps = live()

    def tick():
        try:
            return next(steps)
        except StopIteration:
            pass
        except Exception:
            traceback.print_exc()
            print("LIFECYCLE FAILED", flush=True)
        bpy.ops.wm.quit_blender()

    bpy.app.timers.register(tick, first_interval=.5)
