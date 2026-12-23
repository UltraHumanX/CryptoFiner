"""Factory UI, -- <isolated-addon>. Compare no-op stacks with the same picture."""
import hashlib
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"m01"))
import profile_live as f

grade=f.grade
clock=f.clock


def settle(before):
    start=clock()
    while grade._compositing["finished"]<=before or grade.busy():
        assert clock()-start<60,grade._compositing
        f.area.tag_redraw()
        yield .005


def pixels():
    data=np.empty(2000*2000*4,np.float32)
    f.ops.viewer_image().pixels.foreach_get(data)
    assert np.isfinite(data).all() and data.std()>0
    return hashlib.sha256(data).hexdigest()


def run(count):
    tree=grade.tree_of(f.scene)
    nodes={n.name:n for n in tree.nodes}
    stacks=[nodes[grade.PREFIX+"Stack %d"%i] for i in range(count)]
    active=max(1,count//10)
    reference={}
    sync=grade._sync_stack
    def controlled(nodes,owner,key,box,size,enabled=True):
        if mode=="base" and owner.layers:
            grade._sync_layers(nodes,owner,key,box,size,enabled)
            grade._mute(nodes[grade.PREFIX+"Stack "+key],False)
        else:
            sync(nodes,owner,key,box,size,enabled)

    grade._sync_stack=controlled
    print("GRAPH",count,len(nodes),sum(n.mute for n in nodes.values()),flush=True)
    for state in ("zero","disabled"):
        f.addon.props.muted=True
        for item in list(f.settings.items)[active:]:
            item.enabled=state=="zero"
            item.exposure=0.
            item.stack_opacity=0 if state=="zero" else 100
        f.addon.props.muted=False
        for mode in ("base","production","bypass","restore"):
            start=clock()
            if mode=="bypass":
                targets=[link.to_socket for output in stacks[-1].outputs for link in output.links]
                assert targets
                for target in targets:
                    tree.links.new(next(o for o in stacks[active-1].outputs if o.type=="RGBA"),target)
            elif mode=="restore":
                for target in targets:
                    tree.links.new(next(o for o in stacks[-1].outputs if o.type=="RGBA"),target)
            grade.sync(f.scene)
            setup=(clock()-start)*1000
            if mode!="base":
                assert all(n.mute==(state=="zero" and i>=active) for i,n in enumerate(stacks))
            times=[]
            dispatch=[]
            for angle in range(10,111,10):
                before=grade._compositing["finished"]
                start=clock()
                f.settings.items[0].layers[0].angle=angle
                dispatch.append((clock()-start)*1000)
                yield from settle(before)
                times.append((clock()-start)*1000)
            digest=pixels()
            assert digest==reference.setdefault(state,digest),(state,mode,digest,reference)
            print("STACK",count,state,mode,"setup",round(setup,1),"first",round(times[0],1),
                  "p50,p95",np.round(np.percentile(times[2:],[50,95]),2),
                  "dispatch",round(float(np.median(dispatch)),2),digest[:12],flush=True)
        before=grade._compositing["finished"]
        start=clock()
        f.addon.props.muted=True
        item=f.settings.items[active]
        item.enabled=True
        item.stack_opacity=100
        f.addon.props.muted=False
        mode="production"
        grade._send(f.scene)
        yield from settle(before)
        elapsed=(clock()-start)*1000
        assert not stacks[active].mute and pixels()!=digest
        print("REACTIVATE",state,round(elapsed,1),flush=True)
    grade._sync_stack=sync


def full_strength(count):
    # Swap only the output of each PASS mix, leaving its inputs intact.
    tree=grade.tree_of(f.scene)
    nodes={n.name:n for n in tree.nodes}
    stacks=[nodes[grade.PREFIX+"Stack %d"%i] for i in range(count)]
    links=[(l.from_socket,l.to_socket) for l in tree.links if l.from_node in stacks]
    assert all(n.inputs[0].default_value==1 and not n.mute for n in stacks)
    reference=pixels()
    print("FULL",count,len(links),reference[:12],flush=True)
    for bypass in (True,False):
        start=clock()
        for source,target in links:
            socket=next(i for i in source.node.inputs if i.type=="RGBA" and i.name=="B")
            tree.links.new(socket.links[0].from_socket if bypass else source,target)
        setup=(clock()-start)*1000
        times=[]
        for angle in range(0,120,10):
            before=grade._compositing["finished"]
            start=clock()
            f.settings.items[0].layers[0].angle=angle
            yield from settle(before)
            times.append((clock()-start)*1000)
        print("FULL",count,bypass,round(setup,2),np.percentile(times[2:],[50,95]),
              "equal",pixels()==reference,flush=True)
        assert pixels()==reference


def commits(count):
    from types import SimpleNamespace
    d=f.addon.drag_preview
    path=("mask",0,"layer:0")
    item=f.settings.items[0]
    layer=item.layers[0]
    reference=[]
    for method in ("all","finish"):
        times=[]
        settled=[]
        for value in (47,63,82,36,91,58):
            f.addon.props.muted=True
            layer.opacity=value
            f.addon.props.muted=False
            ui=SimpleNamespace(drag_preview=dict(current=(1,),scene=f.scene.session_uid,
                path=path,control=True,edit_key=d._edit_key(f.scene,path,layer,None,False,())))
            before=grade._compositing["finished"]
            start=clock()
            if method=="all":grade.request(f.scene)
            else:d.finish(f.scene,ui)
            times.append((clock()-start)*1000)
            yield from settle(before)
            settled.append((clock()-start)*1000)
            digest=pixels()
            if method=="all":reference.append(digest)
            else:assert digest==reference[len(times)-1]
        assert len(set(reference))==len(reference)
        print("COMMIT",count,method,"dispatch",np.round(np.percentile(times,[50,95]),2),
              "settled",np.round(np.percentile(settled,[50,95]),2),flush=True)


def hidden(count):
    for scope,owner in (("Global",f.settings),("0",f.settings.items[0])):
        f.addon.props.muted=True
        if not owner.layers:
            layer=owner.layers.add()
            layer.enabled=True
            layer.color_a=(.25,.6,.1)
        layer=owner.layers[0]
        f.addon.props.muted=False
        for blend in ("PASS","MULTIPLY"):
            f.addon.props.muted=True
            owner.stack_mode=blend
            owner.stack_opacity=70
            f.addon.props.muted=False
            before=grade._compositing["finished"]
            grade._send(f.scene)
            yield from settle(before)
            initial=pixels()
            before=grade._compositing["finished"]
            owner.stack_opacity=0
            yield from settle(before)
            tree=grade.tree_of(f.scene)
            stack=tree.nodes[grade.PREFIX+"Stack "+scope]
            assert stack.mute and pixels()!=initial
            f.addon.props.muted=True
            layer.angle=(layer.angle+41)%180
            layer.opacity=38 if layer.opacity!=38 else 61
            f.addon.props.muted=False
            grade.sync(f.scene)
            assert stack.mute
            before=grade._compositing["finished"]
            owner.stack_opacity=70
            yield from settle(before)
            assert not stack.mute
            final=pixels()
            assert final!=initial
            before=grade._compositing["finished"]
            grade.rebuild(f.scene)
            grade._settle_later(f.scene)
            yield from settle(before)
            assert pixels()==final
            print("VISIBLE",scope,blend,final[:12],flush=True)


if "--hidden" in sys.argv:
    f.steps=f.exercise((2,),after_count=hidden)
elif "--commit" in sys.argv:
    f.steps=f.exercise((100,),after_count=commits)
else:
    f.steps=f.exercise((100,),after_count=full_strength if "--full" in sys.argv else run)
