"""Run with Blender Python. The runtime has no Blender or GPU dependency."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
import motion
import native


class Clock:
    def __init__(self):
        self.t=0.
        self.calls=0

    def __call__(self):
        self.calls+=1
        return self.t


clock=Clock()
wakes=[]
a=motion.Runtime(native,wakes.append,clock)
b=motion.Runtime(native,wakes.append,clock)
key=(1,"button",("save",))
a.begin()
assert a.ease(key,1.)==0.
a.kick(key)
clock.t=.03
assert a.bubble(key)==0.
assert a.track("tab",2.,motion.TRAVEL,initial=0.)==0.
a.request(.15)
assert not wakes and clock.calls==1
a.finish(True)
assert wakes==[.15] and a.generation==1
assert not b.states and not b.bubbles and not b.channels
wakes.clear()
a.begin()
value=a.ease(key,1.)
assert 0.<value<1.2
assert a.bubble(key)>0.
tab=a.track("tab",2.,motion.TRAVEL)
assert 0.<tab<2.
velocity=a.channels["tab"].v
clock.t=.04
assert a.track("tab",1.,motion.TRAVEL)==tab
assert a.channels["tab"].v==velocity
assert a.ease(key,0.)==value
assert a.ease(key,0.)==value and clock.calls==2
a.finish(False)
assert a.generation==1 and not wakes and a.frame_time is None
clock.t=2.
a.begin()
assert a.ease(key,0.)==0. and not a.controls
assert a.track("tab",1.,motion.TRAVEL)==1.
assert a.bubble(key)==0. and not a.bubbles
a.finish(True)
assert not wakes
for i in range(600):
    clock.t+=.01
    a.snap((1,"scroll",i),0.)
assert len(a.states)==512 and key not in a.states
a.reset()
assert not a.states and not a.channels and a.generation==0
print("PASS single clock, coalescing, isolation, reversal, failed frame, idle and eviction")

# A sampled spring's final timer ticks must not hide an idle layout. A real
# duration-based animation remains active even without new wake requests.
clock.t=10.
a.begin()
a.request(10.035,sampled=True)
assert not a.settled()
a.finish(True)
clock.t=10.008
a.begin()
assert a.settled() and wakes[-1]>clock.t
a.request(10.03)
a.finish(True)
clock.t=10.02
a.begin()
assert not a.settled()
a.finish(True)
clock.t=10.031
a.begin()
assert a.settled()
a.finish(True)
assert not a.settled()

# The same visible channel can reverse at any sample without resetting speed.
for profile in (motion.MENU,motion.INSPECTOR):
    a.reset()
    ref=motion.Spring(0.,clock.t,profile.opening)
    for i in range(120):
        clock.t+=1/144
        visible=i%14<8
        if not i:ref.at=clock.t
        value=ref.aim(float(visible),clock.t,profile.opening if visible else profile.closing)
        if profile.ceiling is not None:value=max(0.,min(profile.ceiling,value))
        assert a.visibility("popup",visible,profile)==value
        assert a.channels["popup"].v==ref.v
    assert a.visibility("popup",True,profile,restart=True)==0.
    assert not a.channels["popup"].v
print("PASS settled spring tail, timed animation guard and visibility reversals")

def check_preview_gate():
    import ast
    from types import SimpleNamespace as NS
    source=(Path(__file__).resolve().parents[2]/"panel.py").read_text(encoding="utf-8")
    gate=next(n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef)
              and n.name=="_preview_can_warm")
    view=NS(region=1,anim=a,press=None)
    other=NS(region=2,press=None)
    area=NS(type="IMAGE_EDITOR",regions=[NS(type="WINDOW",as_pointer=lambda:1),
                                        NS(type="WINDOW",as_pointer=lambda:2)])
    ctx=NS(space_data=NS(image=1),window_manager=NS(windows=[NS(screen=NS(areas=[area]))]))
    active={1:(None,clock.t+.025)}
    env=dict(_views={1:view,2:other},_active_regions=active,_preview_focus_region=1,
             motion=motion,ops=NS(viewer_image=lambda:1),_tab_motion_active=lambda v:False,
             _schedule=lambda *args:None,_preview_idle_tick=None)
    exec(compile(ast.Module(body=[gate],type_ignores=[]),"<warm gate>","exec"),env)
    ready=lambda:env["_preview_can_warm"](ctx,view)
    a.reset()
    a.begin()
    assert ready()  # current region only has a timer tail
    active[2]=(None,clock.t+.01)
    assert not ready()
    del active[2]
    other.press=("slider",)
    assert not ready()
    other.press=None
    a.request(clock.t+.035,sampled=True)
    assert not ready()
    view.sheet=("blend",)
    env["_blend_menu"]=lambda v:v.sheet==("blend",)
    assert ready()
    active[2]=(None,clock.t+.01)
    assert not ready()
    del active[2]
    other.press=("slider",)
    assert not ready()
    a.finish(True)

check_preview_gate()
print("PASS Global warmup on settled layout, other region and capture guards")

a.reset()
a.start_fold(False)
clock.t+=.085
assert 0.<a.fold_rebound()<.5
clock.t+=.32
assert a.fold_rebound()==0. and not a.bubbles
a.start_fold()
clock.t+=.049
assert a.fold_rebound()==0.
clock.t+=.001
assert abs(a.fold_rebound())<1e-10
clock.t+=.008
assert .20<a.fold_rebound()<.29
clock.t+=.035/motion.FOLD_SPEED-.008
peak=a.fold_rebound()
assert .5<peak<.8 and a.fold_rebound()==peak
clock.t+=.18/motion.FOLD_SPEED
assert a.fold_rebound()>.09
clock.t+=1.
assert a.fold_rebound()==0. and not a.bubbles
a.start_fold()
clock.t+=.075
position=a.fold_rebound()
a.start_fold()
assert a.fold_rebound()==position and len(a.bubbles)==1
clock.t+=1.
assert a.fold_rebound()==0. and not a.bubbles
for fps in (30,60,144,1000):
    a.start_fold()
    start=clock.t
    peaks=[]
    previous=0.
    for frame in range(1,fps+1):
        clock.t=start+frame/fps
        value=a.fold_rebound()
        if value>0.:
            if previous<=0.:peaks.append(value)
            else:peaks[-1]=max(peaks[-1],value)
        if frame/fps<.050:assert value==0.
        if frame/fps>.400:assert value==0. and not a.bubbles
        if fps==1000 and frame==399:assert a.bubbles
        previous=value
    assert len(peaks)==2 and 0.<peaks[1]<peaks[0]*.25,peaks
print("PASS two fold pulses, interruption and rest at 30/60/144/1000 Hz")


# Measurements read one position per frame. A reversal is committed only once,
# with the same trajectory as the former immediate reveal channel.
def check_measurement():
    key=(3,"reveal","light")
    for fps in (30,60,120,144):
        timer=Clock()
        measured=motion.Runtime(native,lambda _:None,timer)
        direct=motion.Runtime(native,lambda _:None,timer)
        for i in range(fps):
            timer.t=i/fps
            target=float(i in range(1,5) or 8<=i<15)
            measured.begin()
            direct.begin()
            expected=direct.ease(key,target)
            pending=[]
            def trace():
                item=measured.controls.get(key)
                state=None if not item else (item[1].x,item[1].v,item[1].at,item[1].target)
                return measured.states.get(key),state,measured.deadline,measured.timed_until
            before=trace()
            assert measured.measure_reveal(key,target,pending)==expected
            assert measured.measure_reveal(key,target,[])==expected
            assert trace()==before
            measured.commit_reveals(pending)
            assert not pending and measured.deadline==direct.deadline
            measured.finish(True)
            direct.finish(True)
check_measurement()
print("PASS read-only reveal measurement, same-frame retarget and scheduling")

def check_gesture():
    from types import SimpleNamespace
    key=("slider","picture","g_exposure")
    hits=((key,10.,20.,80.,30.,None),)
    for backend in (native,SimpleNamespace(lib=None)):
        timer=Clock()
        timer.t=1.
        requests=[]
        runtime=motion.Runtime(native,requests.append,timer)
        grip=motion.Gesture(runtime,backend)
        grip.grab(key,80.,35.,1.,hits)
        for i in range(1,15):
            timer.t+=1/120
            grip.sample(key,80.+i*4,35.)
            grip.resist(i*4.)
            grip.update()
        assert 0.<grip.x<=7.1 and abs(grip.y)<1e-8
        grip.sample(key,136.,35.,release=True)
        assert not grip.held and requests[-1]==grip.until
        timer.t+=.1
        grip.update()
        grip.grab(key,20.,35.,1.,hits)
        assert grip.held and grip.edge_x<0.
        grip.sample(key,20.,35.,release=True)
        timer.t+=.5
        grip.update()
        assert grip.key is None
check_gesture()
print("PASS drag, overgrip, immediate re-grab and retirement")


def check_notice_tail():
    clock=Clock()
    runtime=motion.Runtime(native,lambda end:None,clock)
    message=("Extracting masks…","",True,None,None)
    key=("status",message[0])
    def tail():
        spring=motion.Spring(.01,0.,motion.NOTICE_CLOSE)
        spring.target=0.
        spring.v=-.1
        return spring,message
    runtime.notice_motion={key:tail()}
    runtime.begin()
    assert not list(runtime.notice_slots([],clock.t,()))
    assert not runtime.notice_motion and runtime.settled()
    runtime.finish(True)
    runtime.notice_motion={key:tail(),("status","next"):tail()}
    runtime.begin()
    rows=list(runtime.notice_slots([],clock.t,()))
    assert len(rows)==1 and key in runtime.notice_motion and not runtime.settled()
    runtime.finish(True)
    runtime.notice_motion={key:tail()}
    runtime.begin()
    assert list(runtime.notice_slots([message],clock.t,()))[0][2]
    assert not runtime.settled()
    runtime.finish(True)


check_notice_tail()
print("PASS hidden trailing notice releases warmup, stacked and reversing rows stay active")

# Time dilation preserves peak size and the velocity cap even on re-grab.
for control in ("slider","gpoint","stopcolor","thumb","gcolor","hstart","hend","hstop","gpick",
                "selection_swatch","light_color"):
    t=Clock()
    runtime=motion.Runtime(native,lambda end:None,t)
    key=(control,)
    for channel in ("handle","pressed","lift") if control=="slider" else ("button","tab_capture"):
        channel_key=(1,channel,key)
        runtime.ease(channel_key,0.)
        runtime.ease(channel_key,1.)
        assert runtime.controls[channel_key][1].preset in motion.ROUND_PRESETS.values()
    for part in (key,("hover",key)):
        preset=motion.BUBBLE if part==key else motion.HOVER_BUBBLE
        runtime.kick(part,64.,preset)
        runtime.kick(part,64.,preset)
        t.t=0.
        ref=motion.Spring(0.,0.,preset)
        ref.impulse(72.,0.)
        for i in range(1,61):
            t.t=i/240.
            expected=max(-1.2,min(1.2,ref.sample(t.t*motion.ROUND_RATE)))
            assert abs(runtime.bubble(part)-expected)<1e-6
        t.t=0.
assert 0.6 < motion.ROUND_RATE < .8
print("PASS round controls retain amplitude at slower speed")
