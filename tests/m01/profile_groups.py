"""Compare group sizes in Blender 5.3's interactive GPU compositor at 2K.

Run in a separate factory-startup Blender UI with --python this_file.
Uses five distinct pixel sources and changes the same common opacity
for every topology. Report compositor job and event-to-completion times.
"""
import importlib
from pathlib import Path
import statistics
import sys
import time
import traceback

import bpy
import numpy as np


root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root.parent))
grade = importlib.import_module(root.name + ".grade")
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.samples = 1
scene.cycles.use_denoising = False
scene.render.resolution_x = scene.render.resolution_y = 2000
scene.render.resolution_percentage = 100
scene.render.compositor_device = "GPU"
scene.render.compositor_precision = "AUTO"
scene.render.use_compositing = True

images = []
y, x = np.ogrid[:2000, :2000]
for j in range(6):
    image = bpy.data.images.new(f"Group source {j}", 2000, 2000, alpha=True, float_buffer=True)
    pixels = np.empty((2000, 2000, 4), np.float32)
    pixels[..., 0] = (x / 1999 + j / 7) % 1
    pixels[..., 1] = (y / 1999 + j / 11) % 1
    pixels[..., 2] = ((x + y) / 3998 + j / 13) % 1
    pixels[..., 3] = 1
    image.pixels.foreach_set(pixels.ravel())
    image.update()
    images.append(image)
del pixels
slot = scene.compositor_effects.new("Group benchmark")
old_tree = None
groups = []


def build(chunk):
    global old_tree, groups
    tree, _, output = grade._group(f"Benchmark {chunk}", ())
    slot.node_group = tree
    if old_tree is not None:
        bpy.data.node_groups.remove(old_tree)
        for group in groups:
            if not group.users:
                bpy.data.node_groups.remove(group)
    old_tree, groups = tree, []
    sources = []
    for image in images:
        node = tree.nodes.new("CompositorNodeImage")
        node.image = image
        sources.append(node.outputs[0])
    mask = tree.nodes.new("CompositorNodeSeparateColor")
    tree.links.new(sources[0], mask.inputs[0])
    opacity = tree.nodes.new("ShaderNodeValue")
    opacity.outputs[0].default_value = .5
    factor = grade._math(tree, "MULTIPLY", opacity.outputs[0], mask.outputs[0])
    current = sources[0]
    modes = ("COLOR", "SCREEN", "SCREEN", "SOFT_LIGHT", "SOFT_LIGHT")
    for i in range(0, len(modes), chunk):
        block = modes[i:i+chunk]
        sockets = [("Image", "Color"), ("Factor", "Float")]
        sockets += [(f"Texture {j}", "Color") for j in range(len(block))]
        group, gi, go = grade._group(f"Batch {chunk} {i}", sockets)
        groups.append(group)
        last = gi.outputs["Image"]
        for j, mode in enumerate(block):
            blended = grade._blend(group, mode, last, gi.outputs[f"Texture {j}"])
            mix, a, b, out = grade._mix(group)
            group.links.new(gi.outputs["Factor"], mix.inputs[0])
            group.links.new(last, a)
            group.links.new(blended, b)
            last = out
        group.links.new(last, go.inputs[0])
        node = tree.nodes.new("CompositorNodeGroup")
        node.node_tree = group
        tree.links.new(current, node.inputs["Image"])
        tree.links.new(factor, node.inputs["Factor"])
        for j in range(len(block)):
            tree.links.new(sources[i+j+1], node.inputs[f"Texture {j}"])
        current = node.outputs[0]
    tree.links.new(current, output.inputs[0])
    viewer = tree.nodes.new("CompositorNodeViewer")
    tree.links.new(current, viewer.inputs[0])
    return opacity


job_times = []
start = None


def pre(*_):
    global start
    start = time.perf_counter()


def post(*_):
    if start is not None:
        job_times.append((time.perf_counter() - start) * 1000)


bpy.app.handlers.composite_pre.append(pre)
bpy.app.handlers.composite_post.append(post)
area = next(a for a in bpy.context.screen.areas if a.type == "VIEW_3D")
area.type = "IMAGE_EDITOR"
build(1)
bpy.ops.render.render()
area.spaces.active.image = next(i for i in bpy.data.images if i.type == "COMPOSITING")


def exercise():
    reference = None
    for chunk in (1, 2, 4, 5):
        opacity = build(chunk)
        yield 1.0
        job_times.clear()
        wall = []
        for edit in range(12):
            count = len(job_times)
            before = time.perf_counter()
            opacity.outputs[0].default_value = .2 + edit * .05
            area.tag_redraw()
            while len(job_times) == count:
                assert time.perf_counter() - before < 5, "No compositor job"
                yield .005
            wall.append((time.perf_counter() - before) * 1000)
        yield .2
        viewer = area.spaces.active.image
        pixels = np.empty(len(viewer.pixels), np.float32)
        viewer.pixels.foreach_get(pixels)
        if reference is None:
            reference = pixels
        delta = np.max(np.abs(reference - pixels))
        print("GROUP BENCH", chunk, "job median ms", round(statistics.median(job_times), 2),
              "wall median ms", round(statistics.median(wall), 2),
              "max pixel difference", float(delta), flush=True)
    print("GROUP BENCH COMPLETE", flush=True)


steps = exercise()


def tick():
    try:
        return next(steps)
    except StopIteration:
        pass
    except Exception:
        traceback.print_exc()
    bpy.ops.wm.quit_blender()


bpy.app.timers.register(tick, first_interval=1)
