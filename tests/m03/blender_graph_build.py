"""Time P1 graph setup and compare its final layout and Viewer to a reference."""
import hashlib
import json
from pathlib import Path
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"m01"))
import profile_live as f


def exercise():
    grade=f.grade
    report=Path(sys.argv[-2])
    swaps=[]
    swap=grade._swap_group
    rebuild=grade.rebuild
    def timed_swap(*args):
        start=time.perf_counter()
        swap(*args)
        swaps.append(time.perf_counter()-start)
    def timed_build(scene):
        swaps.clear()
        start=time.perf_counter()
        rebuild(scene)
        print("BUILD",len(f.settings.items),time.perf_counter()-start,
              "SWAPS",len(swaps),sum(swaps),flush=True)
    grade._swap_group=timed_swap
    grade.rebuild=timed_build
    yield from f.exercise((100,))
    tree=grade.tree_of(f.scene)
    nodes=sorted((n.name,n.bl_idname,n.mute,n.node_tree.name if n.type=="GROUP" else "")
                 for n in tree.nodes)
    links=sorted((l.from_node.name,l.from_socket.identifier,l.to_node.name,l.to_socket.identifier)
                 for l in tree.links)
    viewer=f.ops.viewer_image()
    pixels=f.np.empty(len(viewer.pixels),dtype=f.np.float32)
    viewer.pixels.foreach_get(pixels)
    assert pixels.size==2000*2000*4 and f.np.isfinite(pixels).all() and pixels.std()>0
    result=dict(nodes=len(nodes),links=len(links),
                graph=hashlib.sha256(json.dumps([nodes,links]).encode()).hexdigest(),
                pixels=hashlib.sha256(pixels).hexdigest())
    print("GRAPH",result,flush=True)
    if report.exists():
        assert json.loads(report.read_text())==result
        assert not swaps
    else:
        with report.open("x") as out:json.dump(result,out)
    print("GRAPH PASS",flush=True)


f.steps=exercise()
