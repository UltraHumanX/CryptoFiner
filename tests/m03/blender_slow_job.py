"""Run with profile_live arguments. Exercise timeout recovery on a live job."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"m01"))
import profile_live as f


def exercise():
    grade=f.grade
    # Use the same 3 s production timeout even on faster GPUs. Only age the
    # job timestamp, leaving the actual Blender job state and timers intact.
    original=grade._free
    observed=[]
    def check():
        if grade._compositing["running"] and f.bpy.app.is_job_running("COMPOSITE"):
            observed.append(grade._compositing["started"])
            grade._compositing["since"]=f.clock()-grade.STUCK-1
        return original()
    grade._free=check
    cancelled=[]
    f.bpy.app.handlers.composite_cancel.append(lambda *_:cancelled.append(f.clock()))
    yield from f.exercise((25,))
    assert len(set(observed))>=10,len(set(observed))
    assert not cancelled,len(cancelled)
    print("SLOW JOB PASS",len(set(observed)),flush=True)


f.steps=exercise()
