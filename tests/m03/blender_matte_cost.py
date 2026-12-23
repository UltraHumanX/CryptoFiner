"""Run like m01/profile_live.py. Isolate matte sourcing on opaque, disjoint tiles."""
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "m01"))
import profile_live as f

f.layer.use_pass_object_index = True
f.layer.update_render_passes()
for i in range(100):
    f.scene.objects["Patch%03d" % i].pass_index = i + 1


def measure(count):
    tree = f.grade.tree_of(f.scene)
    render = f.grade._base_nodes(tree)[0]
    inputs = [tree.nodes[f.grade.PREFIX + "Factor %d" % i].inputs[0] for i in range(count)]
    native = [socket.links[0].from_socket for socket in inputs]
    print([s.name for s in render.outputs],flush=True)
    index = [f.grade._math(tree, "COMPARE", next(s for s in render.outputs if s.name in {"IndexOB","Object Index"}), i+1, .01)
             for i in range(count)]
    reference = None
    for label, sources in (("native", native), ("unplug", native), ("index", index),
                           ("shared_alpha", [render.outputs["Alpha"]] * count), ("restore", native)):
        if label in {"unplug", "restore"}:
            for output in native:
                image = output.node.inputs["Image"]
                if label == "unplug":
                    tree.links.remove(image.links[0])
                else:
                    tree.links.new(render.outputs["Image"], image)
        for source, socket in zip(sources, inputs):
            if source != socket.links[0].from_socket:
                tree.links.new(source, socket)
        times = []
        jobs = []
        for angle in range(10, 131, 10):
            before = f.grade._compositing["finished"]
            start = f.clock()
            f.settings.items[0].layers[0].angle = angle
            while f.grade._compositing["finished"] <= before or f.grade.busy():
                assert f.clock() - start < 45
                f.area.tag_redraw()
                yield .005
            times.append((f.clock()-start)*1000)
            jobs.append(f.grade._compositing["finished"] - before)
        assert all(socket.links[0].from_socket == src for socket,src in zip(inputs,sources))
        pixels = np.empty(2000*2000*4, np.float32)
        f.ops.viewer_image().pixels.foreach_get(pixels)
        assert np.isfinite(pixels).all() and pixels.std() > 0
        if reference is None:
            reference = pixels
        delta = np.abs(pixels-reference)
        changed = np.count_nonzero(delta.reshape(-1,4).max(axis=1))
        print("COST", count, label, "p50,p95", np.round(np.percentile(times[2:], [50,95]),2),
              "jobs", jobs, "pixels", changed, "max", float(delta.max()), flush=True)
        if label in {"unplug","restore"}:
            assert changed == 0
        if label == "shared_alpha":
            assert changed > 0
    for output in index:
        tree.nodes.remove(output.node)


f.steps = f.exercise((9, 100), after_count=measure)
