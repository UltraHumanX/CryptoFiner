"""Blender handoff --tiles [--reference] N addon. Same render, full RGBA comparison."""
from types import SimpleNamespace
import sys
import numpy as np
import gpu


def compare(f, state, cache, count):
    d = f.addon.drag_preview
    s = f.settings
    test = state.copy()
    test.update(current=state["origin"],metadata=state["metadata"].copy(),carry=True,adjustment="g_exposure")
    ui = SimpleNamespace(drag_preview=test)
    reference = "--reference" in sys.argv
    backend = gpu.platform.backend_type_get()
    print("GPU",backend,gpu.platform.renderer_get(),test["colorspace"],flush=True)
    assert backend=="VULKAN" and "raw_previous_tex" in test
    key = ("drag_raw",False,test["colorspace"])
    linear = cache.copy()
    if not reference:
        linear[key]=d._shader(False,False,test["colorspace"],indexed=False)

    def edit(ev):
        start=f.clock()
        f.addon.props.muted=True
        try:s.g_exposure=ev
        finally:f.addon.props.muted=False
        assert d.adjust(f.scene,ui)
        d._render(test,cache,warm=True)
        with test["fb"].bind():
            test["fb"].read_color(0,0,1,1,4,0,"FLOAT")
        return 1000*(f.clock()-start)

    def parity(name, indexed=True):
        expected = 6 if reference or not indexed else 7
        tex = test["operations_now_tex"]
        assert (tex.height>=7 if expected==7 else tex.height==6), (name,tex.height)
        def read(program):
            test.pop("shown",None)
            d._render(test,program,warm=True)
            data = np.array(test["output"].read(),dtype=np.float32,copy=True)
            assert data.size==16000000 and np.isfinite(data).all()
            return data.view(np.uint32)
        a=read(cache)
        test["operations_now_tex"]=d._texture(test["metadata"])
        b=read(linear)
        test["operations_now_tex"]=tex
        diff=int(np.count_nonzero(a!=b))
        print("TILE PARITY",name,tex.height,diff,flush=True)
        assert not diff

    for ev in (.08,.3,-.28,.71):
        edit(ev)
        if not reference:parity(ev)
    op=test["operations_now_tex"]
    samples=[edit(-.2+j*.012) for j in range(40)]
    if not reference:
        assert test["operations_now_tex"] is op and test["curve_current_tex"] is test["curve_old_tex"]
    print("EXPOSURE",count,np.round(np.percentile(samples,[50,95]),4),flush=True)
    if reference:return
    # Deliberately move masks over each other and force the second tone scan.
    params=test["raw_values"].copy()
    params[0,0,3]=1
    params[0,1:4,2:]=(12.,-7.)
    params[8:10,2:4]=params[8:10,1:2]
    test["raw_values"]=params
    def check(name,indexed=True):
        test["raw_revision"]+=1
        d._render(test,cache,warm=True)
        parity(name,indexed)
    check("three-hits")
    table=test["metadata"]
    table[0,2,3]=.37
    check("fractional-stack")
    table[0,1,1]=d.FILL_MODES["MULTIPLY"]
    check("blend-change")
    # Keep texture coordinates valid, but make all mask and operation extents
    # overlap by assigning every tile the same single source rectangle.
    params[8:10,1:]=params[8:10,1:2]
    table[4:,1::3]=table[4:,1:2]
    check("shared-overlap")
    print("TILE PASS",count,flush=True)
