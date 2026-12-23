"""Use profile_live.py arguments. Run the companion when LOAD is printed.

Keep one graph and repeat the same angle edits before, during and after
the companion. Pass the completion marker as --marker PATH before the addon.
With --staged, start blender_cache_budget.py --hold PATH at LOAD, then
create PATH once that companion process exits. Use a fresh path each run.
"""
import json
from pathlib import Path
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"m01"))
import profile_live as f

clock=time.perf_counter
events=[]


def stamp(kind):
    def record(*_):
        events.append((kind,clock()))
    return record


def exercise():
    marker=Path(sys.argv[sys.argv.index("--marker")+1])
    assert not marker.exists()
    grade=f.grade
    handlers=f.bpy.app.handlers
    handlers.composite_pre.append(stamp("start"))
    handlers.composite_post.append(stamp("done"))
    handlers.composite_cancel.append(stamp("cancel"))
    start=clock()
    original=grade.rebuild
    def rebuild(*args,**kwargs):
        t=clock()
        result=original(*args,**kwargs)
        print("BUILD",len(f.settings.items),round(clock()-t,3),flush=True)
        return result
    grade.rebuild=rebuild
    yield from f.exercise((100,))
    staged="--staged" in sys.argv
    phases=("solo","resident","active","rest","recovery") if staged else ("solo","load","recovery")
    for phase in phases:
        if phase in ("resident","load"):
            print("LOAD",time.time(),flush=True)
            if not staged:yield 5.
        if phase in ("resident","active","rest"):
            signal=marker.with_suffix("."+phase)
            signal.touch(exist_ok=False)
            while not signal.with_suffix("."+phase+".ready").exists():
                assert clock()-start<360 and not marker.exists(),phase
                yield .1
            yield 1.
        if phase=="recovery":
            if staged:marker.with_suffix(".stop").touch(exist_ok=False)
            while not marker.exists():
                assert clock()-start<360
                yield .25
            yield 2.
        for k in range(12):
            if staged and phase in ("resident","active","rest"):assert not marker.exists()
            assert not grade.busy() and len(f.settings.items)==100
            events.clear()
            f.frames.clear()
            wall=time.time()
            t=clock()
            f.settings.items[0].layers[0].angle=k*10
            dispatch=clock()-t
            while grade.busy() or not events:
                assert clock()-t<20,(phase,k,events)
                f.area.tag_redraw()
                yield .005
            elapsed=clock()-t
            assert f.ops.viewer_image().has_data and not f.ops.reading
            row=dict(phase=phase,k=k,wall=wall,dispatch=dispatch,elapsed=elapsed,
                     events=[(kind,at-t) for kind,at in events],
                     frame_gap=max(f.np.diff([t,*f.frames,t+elapsed])))
            print("EDIT",json.dumps(row),flush=True)
            assert [kind for kind,_ in events]==["start","done","start","done"],row
    print("CONTENTION PASS",flush=True)


f.steps=exercise()
