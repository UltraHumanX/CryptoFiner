"""Analytical visual springs in seconds, logical pixels or normalized units."""
import math
import time
from typing import NamedTuple

ANIMATION_SPEEDS=(.5,.75,1.,1.25,1.5,2.)

TRAVEL = (21.6, .78)
FOLLOW = (96., 1.)
SLIDER_TRAVEL = (39., .82)
PRESS = (62., .82)
RELEASE = (38., .72)
HOVER = (48., .82)
HOLD_DELAY = .28
TIP_DELAY = .55
BUTTON_IN = (43., .58)
BUTTON_OUT = (40., .60)
BUTTON_CLICK_IN = (52., .58)
BUTTON_CLICK_OUT = (48., .60)
CAPTURE = (58., .56)
CAPTURE_RELEASE = (36., .58)
BUBBLE = (39., .48)
HOVER_BUBBLE = (32., .48)

# Stretch only the shape response. Pointer tracking and value updates stay live.
ROUND_RATE = .68
ROUND_KEYS = frozenset({"gcolor","gpick","thumb","stopcolor","selection_swatch","light_color",
                        "gpoint","hstart","hend","hstop","slider","input"})
ROUND_PRESETS = {preset: (preset[0]*ROUND_RATE, preset[1]) for preset in (
    BUTTON_IN, BUTTON_OUT, CAPTURE, CAPTURE_RELEASE, HOVER, PRESS, RELEASE, BUBBLE, HOVER_BUBBLE)}

# The fixed switch footprint drives both interaction and deformation.
SWITCH_WIDTH = 34
SWITCH_HEIGHT = 18
SWITCH_THUMB = 12
SWITCH_PAD = (SWITCH_HEIGHT - SWITCH_THUMB) // 2
SWITCH_DRAG_THRESHOLD = 3
SWITCH_FLEX = .85
RAIL_FLEX = 1.35
GRIP_RADIUS = 11.
GRIP_GAIN = .88
CAPSULE_GAIN = .52
SWITCH_TRAVEL = SWITCH_WIDTH - SWITCH_HEIGHT
SWITCH_GRAB_KICK = 38.
SWITCH_RELEASE_KICK = 52.
SWITCH = (42., .80)
SWITCH_IMPULSE = (28., .38)
REVEAL = (42., 1.)
POP = (36., .82)
MENU_OPEN = (34., .68)
MENU_CLOSE = (40., 1.)
NOTICE_OPEN = (22., .80)
NOTICE_CLOSE = (26., 1.)
INSPECTOR_OPEN = (23., .70)
INSPECTOR_CLOSE = (32., .95)
TOOL_FADE_SECONDS = .040
NOTICE_OCCLUSION = (29., 1.)


def arc_offset(dx, dy, progress, limit):
    """A bounded perpendicular bend; endpoints and spring overshoot stay exact."""
    length=math.hypot(dx,dy)
    if length<=0. or not 0.<progress<1.:
        return 0.,0.
    bend=min(limit,length*.23)*4.*progress*(1.-progress)
    return -dy/length*bend,dx/length*bend


PASS_LABEL = (45., 1.)
NOTICE_REPLACED = (36., 1.)


def notice_rebound(opening):
    """Bounce the glyph on the same timeline as its notice."""
    if opening>=1.:return 1.,0.

    def ease(a,b):
        x=max(0.,min(1.,(opening-a)/(b-a)))
        return x*x*(3.-2.*x)

    scale=.55+.57*ease(.02,.39)-.17*ease(.39,.66)+.05*ease(.66,1.)
    squash=.12-.205*ease(0.,.29)+.12*ease(.29,.57)-.035*ease(.57,.94)
    return scale,squash


def notice_pose(progress, width, height):
    """Stretch the badge while it is still growing along the original arc."""
    p=max(0.,min(1.06,progress))
    t=min(1.,p)
    # Give the first frames a visible circle. Rejoin the original height
    # by halfway without stopping the vertical motion.
    diameter=height*t*(2.-t+4.*max(0.,1.-2.*t)**3)
    bend=height*.075*(4.*t*(1.-t))**2
    # Ramp into horizontal travel with continuous velocity, recovering the
    # initial offset before the spring reaches its original overshoot.
    lead=max(0.,t-.08)
    stretch=lead*lead/.16 if lead<.08 else t-.12
    stretch+=.12*smooth_unit((t-.32)/.54)
    extra=min(width-height,height*.14)
    rebound=extra*math.tanh((width-height)*(p-t)/extra) if extra>0. else 0.
    span=diameter+(width-height)*stretch+rebound
    return span,diameter,bend


def header_scale(progress):
    """Grow from a point and meet the unfolding body with zero end velocity."""
    return 1. if progress>=.34 else smooth_unit(progress/.34)


def menu_open_preset(travel):
    """Keep the short-popup bounce, reduce absolute overshoot for tall menus."""
    if travel<=120.:return MENU_OPEN
    blend=min(1.,(travel-120.)/380.)
    overshoot=6.5-3.5*blend
    logarithm=math.log(travel/overshoot)
    damping=max(MENU_OPEN[1],logarithm/math.hypot(math.pi,logarithm))
    return MENU_OPEN[0]-5.*blend,min(.97,damping)


def solve(x, v, target, omega, damping, dt):
    if not all(map(math.isfinite, (x, v, target, omega, damping, dt))):
        return x, v
    if omega <= 0 or damping < 0 or dt <= 0:
        return x, v
    y = x - target
    a = omega * damping
    if damping < 1:
        b = omega * math.sqrt((1-damping)*(1+damping))
        e = math.exp(-a*dt)
        c = e*math.cos(b*dt)
        s = e*math.sin(b*dt)/b
    elif damping == 1:
        c = math.exp(-a*dt)
        s = c*dt
    else:
        q = math.sqrt((damping-1)*(damping+1))
        r = -omega/(damping+q)
        R = -omega*(damping+q)
        e = math.exp(r*dt)
        c = (e+math.exp(R*dt))/2
        s = -e*math.expm1((R-r)*dt)/(2*omega*q)
    return target+c*y+s*(v+a*y), c*v-s*(a*v+omega*omega*y)


class Spring:
    __slots__ = ("x", "v", "target", "at", "preset")

    def __init__(self, value, now, preset):
        self.x = self.target = float(value)
        self.v = 0.
        self.at = now
        self.preset = preset

    @property
    def moving(self):
        return self.x != self.target or self.v != 0.

    def sample(self, now):
        if now <= self.at:
            return self.x
        if self.moving:
            w, z = self.preset
            self.x, self.v = solve(self.x, self.v, self.target, w, z, now-self.at)
            if z > 0 and abs(self.x-self.target) <= .0005 and abs(self.v) <= .01:
                self.x, self.v = self.target, 0.
        self.at = now
        return self.x

    def aim(self, target, now, preset):
        self.sample(now)
        self.target, self.preset = target, preset
        return self.x

    def impulse(self, velocity, now, limit=72.):
        """Add a bounded velocity impulse without changing position."""
        self.sample(now)
        self.v = max(-limit,min(limit,self.v+velocity))

    def strain(self, gain, limit):
        return min(limit, gain*abs(self.v)/self.preset[0])


# Scale frequency and kick together to preserve the shape of both pulses.
SHIMMER=.50
SELECTION_FADE=.105
RELEASE_TIME=.25
RETURN_TIME=.30
DROP_TIME=.35
REVEAL_TIME=.130
ACTION_TIME=.155
FOLD_DELAY=.050
FOLD_END=.400-FOLD_DELAY
FOLD_SPEED=.335/FOLD_END
FOLD_TIME=.195/FOLD_SPEED
FOLD_BUBBLE=(36.*FOLD_SPEED,.26)
FOLD_BODY=("fold","body")
# Duration-based channels share these values across draw, input and pulses.
DURATIONS={
    "checked":.175, "mixed":.14, "enabled":.18, "reverse":.185,
    "swap":.095, "turn":.145, "eye":.050, "highlight":.145, "wheel":.145,
    "action":ACTION_TIME, "collapse":FOLD_TIME, "reveal":REVEAL_TIME,
}
CONTROL_CHANNELS=frozenset(("press","pressed","lift","hot","over","handle","switch",
                            "reveal","button","tab_capture","enter","slider_track"))


def resize_time(distance):
    return min(.185,.085+.00025*abs(distance))


class ButtonProfile(NamedTuple):
    hover: float
    click: float
    hover_impulse: float


class Button:
    PRIMARY=ButtonProfile(.55,1.,.55)
    COMPARE_GRIP=ButtonProfile(1.,.85,.68)
    MORE=ButtonProfile(0.,1.,0.)
    DROPDOWN=ButtonProfile(.15,.5,.45)
    STOP_ROW=ButtonProfile(.18,.45,.18)


class Visibility(NamedTuple):
    opening: tuple
    closing: tuple
    ceiling: float | None = None


MENU=Visibility(MENU_OPEN,MENU_CLOSE,1.045)
INSPECTOR=Visibility(INSPECTOR_OPEN,INSPECTOR_CLOSE)
NOTICE_VISIBLE=.025
NOTICE_DELAY=.055
NOTICE_HOLD=.14
WAKE_INTERVAL=.035
BUTTON_DOWN=.62
HOVER_KICK=35.


def button_extent(w,h,u,swell,wave,impulse,pop=0.):
    dx=min(w*.075,4.2*u)*swell+min(w*.018,1.7*u)*wave+min(w*.04,3.8*u)*impulse+min(w*.016,5*u)*pop
    dy=min(h*.095,3.5*u)*swell-min(h*.05,1.5*u)*wave-min(h*.07,2.7*u)*impulse-min(h*.08,3*u)*pop
    return dx,dy


COMPARE_FOLLOW=(36.,.91)
PICK_FOLLOW=(54.,.74)
COMPARE_RETURN=(23.,.86)


def compare_center(runtime,bottom,top,u,pointer_y,held):
    """Track a vertical offset only. The image split does not follow this spring."""
    center=(bottom+top)*.5
    limit=max(0.,(top-bottom)*.5-19*u)
    target=0. if pointer_y is None else min(limit,max(-limit,pointer_y-center))
    preset=COMPARE_RETURN if pointer_y is None else FOLLOW if held else COMPARE_FOLLOW
    offset=runtime.track("compare_y",target,preset,initial=0.)
    return center+min(limit,max(-limit,offset))


def compare_radii(u,hover,wave,impulse,pressure):
    """The divider stays fixed while its grip expands and recoils."""
    radius=GRIP_RADIUS+2.*hover+2.25*pressure
    pulse=.55*wave+2.2*impulse
    return u*(radius+pulse),u*(radius-.68*pulse)


def slider_radii(u,over,down,arrival,impulse):
    r=(6+1.15*over+.75*down+.5*arrival)*u
    return r*(1+.25*down+.32*impulse),r*(1+.08*down-.24*impulse)


def tab_size(part,u,strain,pressure,impulse):
    return (part*(1.+strain+.13*pressure+.062*impulse),
            32*u*(1.+strain)**(-.45)+8.5*u*pressure-3.8*u*impulse)


def switch_shape(u,hover,pressure,impulse):
    return (SWITCH_WIDTH*u*(1+.035*hover+.17*pressure+.105*impulse),
            SWITCH_HEIGHT*u*(1+.055*hover+.27*pressure-.12*impulse),
            SWITCH_THUMB*u*(1+.035*hover+.25*pressure+.22*impulse),
            SWITCH_THUMB*u*(1+.055*hover+.20*pressure-.16*impulse))


class Gesture:
    def __init__(self, runtime, native):
        self.runtime=runtime
        self.native=native
        self.state=(self.native.ct.c_double*56)() if self.native.lib else None
        self.unit=1.
        self.held=False
        self.samples=None if self.state is not None else [[0.,0.,0.] for _ in range(16)]
        self.key=None
        self.x=self.y=self.vx=self.vy=self.tx=self.ty=0.
        self.last=self.until=0.
        self.n=0

    def grab(self,key,x,y,unit,hits):
        self.unit=max(.5,unit)
        self.edge_x=self.edge_y=0.
        self.pull_x=self.pull_y=0.
        self.base_x=self.base_y=0.
        self.last_input=self.filtered_at=self.runtime.now()
        self.prev_x=x/self.unit
        self.prev_y=y/self.unit
        self.held=True
        for hit,x0,y0,w,h,_ in reversed(hits):
            if hit==key and x0<=x<=x0+w and y0<=y<=y0+h:
                self.edge_x=2*(x-x0)/max(1.,w)-1.
                self.edge_y=2*(y-y0)/max(1.,h)-1.
                break
        self.sample(key,x,y)

    def resist(self,dx=0.,dy=0.):
        # A sustained pull at a hard limit remains loaded until release.
        if dx:self.edge_x=math.copysign(1.,dx)
        if dy:self.edge_y=math.copysign(1.,dy)
        self.pull_x=dx/self.unit
        self.pull_y=dy/self.unit
        self.drive()

    def drive(self):
        if not self.held:return
        def force(v,d,edge):
            drag=v*(.64+.35*abs(edge))
            load=7*.55*d/(7+.55*abs(d))
            return min(7.,max(-7.,drag+load))
        self.tx=force(self.base_x,self.pull_x,self.edge_x)
        self.ty=force(self.base_y,self.pull_y,self.edge_y)
        if self.state is not None:
            self.state[4]=self.tx
            self.state[5]=self.ty

    def advance(self,now):
        if self.state is not None:
            self.native.lib.cf_gesture(self.state,56,now,0.,0.,0)
            self.x,self.y=self.state[0],self.state[1]
            return
        dt=now-self.last
        if dt<=0:return
        self.last=now
        # Match cf_gesture even on release, when held is already false.
        if dt>.25 and self.n:
            self.vx=self.vy=self.tx=self.ty=0.
            self.n=0
            return
        # Exact displacement and velocity for damping ratio 0.78.
        decay=math.exp(-28*dt)
        co=decay*math.cos(22*dt)
        si=decay*math.sin(22*dt)/22
        x,y=self.x-self.tx,self.y-self.ty
        self.x=self.tx+co*x+si*(self.vx+28*x)
        self.y=self.ty+co*y+si*(self.vy+28*y)
        self.vx=co*self.vx-si*(28*self.vx+1268*x)
        self.vy=co*self.vy-si*(28*self.vy+1268*y)

    def smooth_drive(self,now,x,y):
        dt=max(0.,now-self.filtered_at)
        # Bound the target by actual travel per sample; a lone one-pixel
        # event after a pause must not look like a high-speed flick.
        elapsed=max(.012,now-self.last_input)
        k=1.-math.exp(-dt/.032)
        def filtered(previous,raw,delta):
            limit=min(6.,abs(delta)*.006/elapsed+.12)
            return previous+k*(max(-limit,min(limit,raw))-previous)
        self.base_x=filtered(self.base_x,self.tx,x-self.prev_x)
        self.base_y=filtered(self.base_y,self.ty,y-self.prev_y)
        self.prev_x,self.prev_y=x,y
        self.last_input=self.filtered_at=now
        self.drive()

    def sample(self,key,x,y,release=False):
        now=self.runtime.now()
        x/=self.unit
        y/=self.unit
        self.held=not release
        if self.state is not None:
            if self.key!=key:
                self.native.ct.memset(self.state,0,56*8)
                self.key=key
            self.native.lib.cf_gesture(self.state,56,now,x,y,2 if release else 1)
            if not release:
                self.tx,self.ty=self.state[4],self.state[5]
                self.smooth_drive(now,x,y)
            self.until=now+(DROP_TIME if key[0]=="selectlayer" else RETURN_TIME)
            self.runtime.request(self.until)
            return
        if self.key!=key:
            self.x=self.y=self.vx=self.vy=self.tx=self.ty=0.
            self.key=key
            self.n=0
        self.advance(now)
        sample=self.samples[self.n%16]
        sample[0]=now;sample[1]=x;sample[2]=y
        self.n+=1
        st=ss=sx=sy=xt=yt=0.
        n=0
        for i in range(min(self.n,16)):
            ts,px,py=self.samples[i]
            t=ts-now
            if t<-.1:continue
            n+=1;st+=t;ss+=t*t;sx+=px;sy+=py;xt+=px*t;yt+=py*t
        denom=n*ss-st*st
        if denom>1.e-7:
            dx=(n*xt-st*sx)/denom*.009
            dy=(n*yt-st*sy)/denom*.009
            self.tx=6*.55*dx/(6+.55*abs(dx))
            self.ty=6*.55*dy/(6+.55*abs(dy))
        if not release:self.smooth_drive(now,x,y)
        if release:
            self.vx+=self.tx*10;self.vy+=self.ty*10
            self.tx=self.ty=0.
            self.n=0
        self.until=now+(DROP_TIME if key[0]=="selectlayer" else RETURN_TIME)
        self.runtime.request(self.until)

    def update(self):
        now=self.runtime.now()
        if now>=self.until and not self.held:self.key=None
        else:
            self.advance(now)
            if self.held and now-self.last_input>.024:
                dt=now-max(self.filtered_at,self.last_input+.024)
                self.filtered_at=now
                decay=math.exp(-max(0.,dt)/.045)
                self.base_x*=decay
                self.base_y*=decay
                self.drive()


def flex(g,u,x,y,w,h,strength,horizontal):
    dx=max(-7.,min(7.,g.x))*u*strength
    dy=0. if horizontal else max(-7.,min(7.,g.y))*u*strength
    # Pin the trailing edge. Pulling the near edge outward stretches,
    # pushing it inward compresses, with a small transverse response.
    def axis(d,e,length):
        drive=d*e+abs(d)*(.55*(1.-abs(e)))
        return min(length*.3,max(-length*.2,drive))
    sx=axis(dx,g.edge_x,w)
    sy=axis(dy,g.edge_y,h)
    a=sx-max(-w*.1,min(w*.1,sy*.28))
    b=sy-max(-h*.1,min(h*.1,sx*.28))
    return x+.5*(dx-a),y+.5*(dy-b),w+a,h+b


def height_pulse(delta,t,u):
    # For content-driven resizing, keep the controls on their own timeline.
    if not .48<t<1.:return 0.
    return max(-6*u,min(6*u,.038*delta))*math.sin(math.pi*(t-.48)/.52)**2


def smooth_unit(value):
    t=max(0.,min(1.,value))
    return t*t*(3.-2.*t)


class SelectionSweep(NamedTuple):
    index: int
    name: str
    start: float
    version: int
    interrupted: float | None = None


def selection_start(previous,index,name,now,version):
    """Keep at most one outgoing pass, including when reselecting the same mask."""
    current=SelectionSweep(index,name,now,version)
    if previous:
        old=previous[-1]
        if old.version==version and old.interrupted is None and now-old.start<SHIMMER:
            if len(previous)==2:
                fading=previous[0]
                elapsed=now-fading.interrupted
                # During a burst the last selection may barely have appeared.
                # Preserve the stronger pass without restarting its fade.
                if (elapsed<SELECTION_FADE and
                        selection_pose((now-fading.start)/SHIMMER,elapsed)[2]>
                        selection_pose((now-old.start)/SHIMMER)[2]):
                    return fading,current
            return SelectionSweep(old.index,old.name,old.start,old.version,now),current
    return (current,)


def selection_pose(age,elapsed=None):
    """Projected centre, Gaussian width and peak alpha in normalized ROI units."""
    t=max(0.,min(1.,age))
    envelope=math.sin(math.pi*t)**2 if 0.<t<1. else 0.
    fade=1. if elapsed is None else 1.-smooth_unit(elapsed/SELECTION_FADE)
    phase=.65*t+.35*smooth_unit(t)
    return -.16+1.32*phase, .092+.032*envelope, .155*envelope*fade


def copy_shimmer(now,start,end):
    age = max(0., now - start)
    fade = 0. if end is None else min(1., max(0., now - max(start + .32, end)) / .24)
    if fade >= 1.:
        return None
    intro = min(1., age / .10)
    opacity = intro*intro*(3.-2.*intro) * (1.-fade*fade*(3.-2.*fade))
    return (-.46 + 1.92*((age / .69) % 1.), opacity)


def menu_pose(x,y,w,h,anchor,width,height,u,progress,fade,closing):
    ax,ay,aw,ah=anchor
    start_w,start_h=max(1.,min(w,aw)),max(1.,min(h,ah))
    start_x=max(x,min(x+w-start_w,ax+(aw-start_w)/2))
    start_y=max(y,min(y+h-start_h,ay+(ah-start_h)/2))
    if y+h<=ay:start_y=y+h-start_h
    elif y>=ay+ah:start_y=y
    elif x+w<=ax:start_x=x+w-start_w
    elif x>=ax+aw:start_x=x
    travel=max(abs(w-start_w),abs(h-start_h),abs(x-start_x),abs(y-start_y))/u
    preset=menu_open_preset(travel)
    def mix(a,b):return a+(b-a)*progress
    mx,my=mix(start_x,x),mix(start_y,y)
    mw,mh=max(1.,min(width,mix(start_w,w))),max(1.,min(height,mix(start_h,h)))
    # Only lateral entry has a curved path. A trigger above or below the
    # central portion of its menu unfolds directly on the vertical axis.
    dx=x+w/2-start_x-start_w/2
    dy=y+h/2-start_y-start_h/2
    lateral=ax+aw/2-(x+w/2)
    if abs(lateral)>max(8*u,.22*w) and abs(dx)>1.e-6:
        ox,oy=arc_offset(dx,dy,progress,9*u)
        direction=-math.copysign(1.,dx)
        mx+=ox*direction;my+=oy*direction
    if y+h<=ay:my=min(my,ay-1*u-mh)
    elif y>=ay+ah:my=max(my,ay+ah+1*u)
    elif x+w<=ax:mx=min(mx,ax-1*u-mw)
    elif x>=ax+aw:mx=max(mx,ax+aw+1*u)
    mx,my=max(0.,min(width-mw,mx)),max(0.,min(height-mh,my))
    sx,sy=mw/w,mh/h
    transform=(sx,sy,mx-x*sx,my-y*sy)
    # Start round like the trigger. Keep the content legible and bring it in
    # after the surface gains enough room.
    p=max(0.,min(1.,progress))
    alpha=smooth_unit((p-.22)/.63)
    if closing:alpha=min(alpha,1.-smooth_unit(fade/.65))
    radius=(1.-p)*min(start_w,start_h)/2
    return transform,alpha,radius,preset


def swap_points(before,points,t):
    def mix(a,b):return a+(b-a)*t
    return [(new[0],mix(old[1],new[1]),tuple(map(mix,old[2],new[2])),mix(old[3],new[3]))
            for old,new in zip(before,points)]


class Runtime:
    """One editor's animation state. Drawing and input share the same channels."""

    def __init__(self, curves, wake, clock=time.perf_counter):
        self.curves=curves
        self.wake=wake
        self.clock=clock
        self.reduced=False
        self.speed=1.
        self._real_origin=self._motion_origin=0.
        self.reset()

    def reset(self):
        self.states={}
        self.controls={}
        self.hovered=set()
        self.bubbles={}
        self.swatch_tap=None
        self.resizing=False
        self.fold_at=0.
        self.pills={}
        self.notice_motion={}
        self.pass_weights=None
        self.channels={}
        self.frame_time=None
        self.deadline=0.
        self.generation=0
        self.timed_until=0.
        self.motion_until=0.

    def now(self):
        """Real seconds for input, frame presentation and Blender timers."""
        return self.clock() if self.frame_time is None else self.frame_time

    def motion_time(self):
        """Continuous visual seconds, including across live speed changes."""
        return self._motion_origin+(self.now()-self._real_origin)*self.speed

    def set_speed(self,speed):
        speed=float(speed)
        if speed not in ANIMATION_SPEEDS:raise ValueError("Unsupported animation speed")
        if speed==self.speed:return
        now=self.now()
        self._motion_origin+=(now-self._real_origin)*self.speed
        self._real_origin=now
        self.speed=speed
        if self.motion_until>self._motion_origin:
            self.request_motion(self.motion_until)

    def request_motion(self,end):
        """Translate an absolute visual deadline to the real redraw clock."""
        self.motion_until=max(self.motion_until,end)
        self.request(self._real_origin+(end-self._motion_origin)/self.speed,sampled=True)

    def begin(self):
        self.frame_time=self.clock()
        self.deadline=0.
        if self.reduced:
            self.bubbles.clear()
            self.swatch_tap=None
        # A quick tap can fall entirely between paints. Start the radial
        # response on the first frame that can actually show it.
        if self.swatch_tap is not None:
            self.kick(("tap",self.swatch_tap),42.,ROUND_PRESETS[CAPTURE_RELEASE])
            self.swatch_tap=None
        # Layout reads the sampled reveal positions without advancing a spring.
        for key,(_,spring) in self.controls.items():
            if key[1]=="reveal":spring.sample(self.motion_time())

    def settled(self):
        """End-of-layout only. A sampled spring stops requesting frames at rest."""
        return (self.frame_time is not None and not self.deadline
                and self.frame_time>=self.timed_until and self.motion_time()>=self.motion_until)

    def request(self, end, *, sampled=False):
        if not sampled:self.timed_until=max(self.timed_until,end)
        if self.frame_time is None:
            self.wake(end)
        elif end>self.deadline:
            self.deadline=end

    def finish(self, presented):
        deadline=self.deadline
        self.frame_time=None
        self.deadline=0.
        if presented:
            self.generation+=1
            if deadline:self.wake(deadline)

    def discard(self,key):
        self.controls.pop(key,None)
        self.states.pop(key,None)

    def _state_time(self,key):
        if isinstance(key,tuple) and len(key)>1 and key[1]=="wheel":return self.now()
        return self.motion_time()

    def snap(self,key,value,now=None):
        if len(self.states)>=512 and key not in self.states:
            self.discard(min(self.states,key=lambda k:self.states[k][2]))
        self.controls.pop(key,None)
        if now is None:now=self._state_time(key)
        self.states[key]=(value,value,now)

    def slider_position(self,key,target):
        """Only rail clicks travel. External edits and drags take effect immediately."""
        item=self.controls.get(key)
        if item is None:return target
        if item[1].target!=target:
            self.discard(key)
            return target
        return self.ease(key,target)

    def track(self,key,target,preset,*,initial=None,pool=None):
        """Drive a named scalar; the caller owns the semantic value and bounds."""
        if pool is None:pool=self.channels
        now=self.motion_time()
        spring=pool.get(key)
        if spring is None:
            spring=pool[key]=Spring(target if initial is None else initial,now,preset)
        return self.drive(spring,target,preset,now)

    def drive(self,spring,target,preset,now):
        """Use for springs with a component-owned lifetime, such as a retiring row."""
        if self.reduced:
            spring.x=spring.target=target
            spring.v=0.
            spring.at,spring.preset=now,preset
            return target
        value=spring.aim(target,now,self._tracking_preset(preset))
        if spring.moving:self.request(self.now()+WAKE_INTERVAL,sampled=True)
        return value

    def _tracking_preset(self,preset):
        # Compensate only while following the pointer. The spring keeps one
        # time domain when a released control resumes animated travel.
        if self.speed!=1. and preset in (FOLLOW,PICK_FOLLOW,COMPARE_FOLLOW):
            return preset[0]/self.speed,preset[1]
        return preset

    def visibility(self,key,visible,profile,*,restart=False,opening=None,initial=None):
        """Restart for new content only. Reversals keep the current velocity."""
        if restart:self.channels.pop(key,None)
        preset=(opening or profile.opening) if visible else profile.closing
        if initial is None:initial=float(not visible)
        value=self.track(key,float(visible),preset,initial=initial)
        if profile.ceiling is None:return value
        return max(0.,min(profile.ceiling,value))

    def notice(self,spring,live,replaced,now,*,last=False):
        if replaced and spring.target==1. and spring.x>=.99:
            spring.at=now+NOTICE_HOLD
        preset=NOTICE_OPEN if live else NOTICE_REPLACED if replaced else NOTICE_CLOSE
        phase=spring.aim(float(live),now,preset)
        # A hidden trailing row cannot move any following notices. Retire
        # only on descent, preserving a reversal still travelling outward.
        if last and not live and phase<NOTICE_VISIBLE and spring.v<=0.:
            spring.x=spring.v=0.
            return 0.
        if spring.moving:self.request(self.now()+WAKE_INTERVAL,sampled=True)
        return phase

    def button(self,region,key,hovered,pressed,profile=Button.PRIMARY):
        hover,click,hover_impulse=profile
        if hovered!=(key in self.hovered):
            if hovered:self.hovered.add(key)
            else:self.hovered.discard(key)
            if hover:self.kick(("hover",key),HOVER_KICK if hovered else -HOVER_KICK,HOVER_BUBBLE)
        channel=(region,"button",key)
        target=(BUTTON_DOWN if pressed else float(hovered)) if hover else 0.
        swell=max(-.18,min(1.20,self.ease(channel,target)))
        wave=self.pulse(channel)
        impulse=max(-1.4,min(1.4,click*self.bubble(key)+hover_impulse*self.bubble(("hover",key))))
        return hover*swell,hover*wave,impulse

    def start_fold(self,closing=True):
        """Let the panel travel first, then sample the impulse from its scheduled start."""
        if self.reduced:return
        # Carry the visible position through a re-grab, including the fading tail.
        position=self.fold_rebound()
        self.kick(FOLD_BODY,(36. if closing else 20.)*FOLD_SPEED,FOLD_BUBBLE)
        spring=self.bubbles[FOLD_BODY]
        spring.x=position
        self.fold_at=spring.at=self.motion_time()+FOLD_DELAY

    def fold_rebound(self):
        if FOLD_BODY not in self.bubbles:return 0.
        elapsed=self.motion_time()-self.fold_at
        if elapsed>=FOLD_END:
            self.bubbles.pop(FOLD_BODY)
            return 0.
        # Fade the second pulse to rest before a third oscillation can start.
        t=max(0.,(elapsed-FOLD_TIME)/(FOLD_END-FOLD_TIME))
        return self.bubble(FOLD_BODY)*(1.-t*t*(3.-2.*t))

    def switch_pose(self,region,key,u,x,y,target,hovered,held,dragging,gesture):
        """Return paint geometry only. Travel, capture and recoil have separate clocks."""
        t=self.ease((region,"switch",key),target,dragging=dragging)
        hover=self.ease((region,"handle",key),float(hovered))
        pressure=self.capture(region,key,held)
        w,h,kw,kh=switch_shape(u,hover,pressure,self.bubble(key))
        x+=(SWITCH_WIDTH*u-w)/2
        y+=(SWITCH_HEIGHT*u-h)/2
        if gesture and gesture.key==key:
            x,y,w,h=flex(gesture,u,x,y,w,h,SWITCH_FLEX,True)
        # Interpolate inside the deformed rail, never the input rectangle.
        pad=SWITCH_PAD*u
        kw=min(kw,w-2*pad)
        kh=min(kh,h-2*pad)
        cx=x+pad+kw/2+max(0.,w-2*pad-kw)*t
        return t,x,y,w,h,cx-kw/2,y+(h-kh)/2,kw,kh

    def capture(self,region,key,held):
        pressure=self.ease((region,"tab_capture",key),float(held))
        if key[0]=="selection_swatch":
            pressure+=self.bubble(("tap",key))*(1.-min(1.,max(0.,pressure)))
        return max(-.18,min(1.15,pressure))

    def kick(self,key,velocity=64.,preset=BUBBLE):
        if self.reduced:return
        now=self.motion_time()
        pool=self.bubbles
        for token,spring in tuple(pool.items()):
            if now-spring.at>1.:
                spring.sample(now)
                if not spring.moving:pool.pop(token,None)
        target=key[1] if key[0]=="hover" else key
        rate=1.
        if target[0] in ROUND_KEYS and preset in (BUBBLE,HOVER_BUBBLE):
            rate=ROUND_RATE
            preset=ROUND_PRESETS[preset]
        spring=pool.get(key)
        if spring is None:spring=pool[key]=Spring(0.,now,preset)
        spring.impulse(velocity*rate,now,limit=72.*rate)
        self.request(self.now()+WAKE_INTERVAL,sampled=True)

    def bubble(self,key):
        spring=self.bubbles.get(key)
        if spring is None:return 0.
        now=self.motion_time()
        value=spring.sample(now)
        if spring.moving:self.request(self.now()+WAKE_INTERVAL,sampled=True)
        else:self.bubbles.pop(key,None)
        return max(-1.2,min(1.2,value))

    def pulse(self,key,duration=None):
        if self.reduced:return 0.
        item=self.controls.get(key)
        if item:
            spring=item[1]
            return max(-1.,min(1.,2.8*spring.v/spring.preset[0]))
        state=self.states.get(key)
        if not state or state[0]==state[1]:return 0.
        if key[1]=="lift" and state[1]<=0:return 0.
        if duration is None:duration=DURATIONS.get(key[1],.16)
        t=min(1.,(self._state_time(key)-state[2])/duration)
        return math.sin(t*math.tau)*(1.-t)**2*(1.+2.*t)

    def ease(self,key,target,duration=None,*,scale=1.,dragging=False):
        channel=key[1]
        now=self._state_time(key)
        if self.reduced:
            self.snap(key,target,now)
            return target
        if key not in self.states:
            initial=0. if channel in ("button","tab_capture") else target
            self.snap(key,initial,now)
            if initial==target:return target
        start,end,at=self.states[key]
        if channel in CONTROL_CHANNELS:
            return self._control(key,start,end,at,target,now,dragging)
        if channel=="height":duration=resize_time((end-start)/scale)
        elif duration is None:
            duration=DURATIONS.get(channel,.12)
        if end==target and (start==end or now-at>=duration):
            return target
        t=max(0.,min(1.,(now-at)/duration))
        if channel in ("turn","reverse","tool_fade"):
            smooth=t*t*(3-2*t)
        elif channel=="height":
            distance=max(.001,abs(end-start))
            amplitude=min(.038,6*scale/distance)
            if t<.76:
                q=t/.76
                smooth=(1+amplitude)*q*q*(3-2*q)
            else:
                q=(t-.76)/.24
                smooth=1+amplitude*(1-q*q*(3-2*q))
        elif channel in ("swap_turn","swap"):
            smooth=t*t*(3.-2.*t)
        elif channel in ("collapse","action","wheel","track","highlight"):
            smooth=self.curves.motion(t)
        else:smooth=self.curves.spring(t)
        if channel not in ("enabled","action","height"):
            smooth=min(1.,max(0.,smooth))
        value=start+(end-start)*smooth
        if end!=target:
            self.states[key]=(value,target,now)
            if channel=="height":duration=resize_time((target-value)/scale)
            if channel=="wheel":self.request(now+duration)
            else:self.request_motion(now+duration)
        return value

    def _control(self,key,start,end,at,target,now,dragging):
        pool=self.controls
        item=pool.get(key)
        if item is None and start==end==target:return target
        if item is None or item[0]!=at:
            spring=Spring(start,at,HOVER)
            spring.aim(end,at,HOVER)
        else:
            spring=item[1]
        channel=key[1]
        if channel=="tab_capture":preset=CAPTURE if target else CAPTURE_RELEASE
        elif channel=="button":
            if target==BUTTON_DOWN or end==BUTTON_DOWN:
                preset=BUTTON_CLICK_IN if target>end else BUTTON_CLICK_OUT
            else:preset=BUTTON_IN if target>end else BUTTON_OUT
        elif channel=="switch":
            preset=self._tracking_preset(FOLLOW) if dragging else SWITCH
        elif channel=="slider_track":preset=SLIDER_TRAVEL
        elif channel=="reveal":preset=REVEAL
        elif channel=="enter":preset=POP
        elif channel in ("press","pressed"):preset=PRESS if target else RELEASE
        elif channel=="lift":
            preset=PRESS if target<0 else RELEASE if end<0 else HOVER
        else:preset=HOVER
        if spring.target==target and item is not None and channel!="switch":preset=spring.preset
        elif channel in ("button","tab_capture","handle","pressed","lift") and len(key)>2:
            control=key[2]
            if isinstance(control,tuple) and control and control[0] in ROUND_KEYS:
                preset=ROUND_PRESETS.get(preset,preset)
        value=spring.aim(target,now,preset)
        if end!=target:
            at=now
            self.states[key]=(value,target,at)
        if spring.moving:
            pool[key]=(at,spring)
            self.request(self.now()+WAKE_INTERVAL,sampled=True)
        else:
            pool.pop(key,None)
            self.states[key]=(target,target,at)
        if channel in ("lift","button","tab_capture"):return value
        return min(1.,max(0.,value))

    def notice_slots(self,messages,now,pass_names):
        slots=self.notice_motion
        active={m[3] or (("feedback",id(m)) if m[4] is not None else ("status",m[0])):m
                for m in messages}
        opposite={"passes":"render_now","render_now":"passes"}
        fresh={}
        for key,msg in active.items():
            if key in slots:continue
            # Coalesce a brief pass toggle before making room for the new row.
            delay=NOTICE_DELAY if opposite.get(key) in slots else 0.
            fresh[key]=(Spring(0.,now+delay,NOTICE_OPEN),msg)
            if key=="passes":self.pass_weights=None
        self.notice_motion=slots={**fresh,**slots}
        for key,(spring,msg) in tuple(slots.items()):
            live=key in active
            if live and msg!=active[key]:
                if key=="passes":
                    if self.pass_weights is None:
                        self.pass_weights={name:Spring(float(name in msg[1].split(" · ")),now,PASS_LABEL)
                                         for name in pass_names}
                    self.pass_frame(active[key][1],now)
                msg=active[key]
                slots[key]=(spring,msg)
            replaced=not live and opposite.get(key) in active
            phase=self.notice(spring,live,replaced,now,last=key==next(reversed(slots)))
            if not live and not spring.moving:
                del slots[key]
                continue
            yield msg,max(0.,phase),live


    def pass_frame(self,detail,now):
        names=detail.split(" · ")
        weights=self.pass_weights
        values=[self.drive(spring,float(name in names),PASS_LABEL,now) for name,spring in weights.items()]
        if not any(s.moving for s in weights.values()):self.pass_weights=None
        return values

    def moving(self,key):
        spring=self.channels.get(key)
        return bool(spring and spring.moving)

    def preset(self,key,default=None):
        spring=self.channels.get(key)
        return spring.preset if spring else default

    def reset_track(self,key):
        self.channels.pop(key,None)

    def tab_active(self,region,wanted):
        spring=self.pills.get(("tab",))
        if spring is None:return False
        if spring.moving or spring.target!=wanted:return True
        bubble=self.bubbles.get(("tab",))
        capture=self.controls.get((region,"tab_capture",("tab",)))
        return bool((bubble and bubble.moving) or (capture and capture[1].moving))

    def aim_tab(self,target,dragging=False):
        spring=self.pills.get(("tab",))
        if spring:
            preset=self._tracking_preset(FOLLOW) if dragging else INSPECTOR_OPEN
            spring.aim(target,self.motion_time(),preset)
            self.request(self.now()+.035)

    def pill(self,key,dest,active,last,dragging):
        travel=INSPECTOR_OPEN if key==("tab",) else TRAVEL
        # Bound the target only. The painted capsule can rebound past either end.
        dest=max(0.,min(last,dest))
        position=self.track(key,dest,FOLLOW if dragging else travel,initial=active,pool=self.pills)
        return position,self.pills[key].strain(.25,.12)

    def fold_height(self,region,main_h,compact_h,fold,rise,u):
        if self.reduced:return main_h+(compact_h-main_h)*fold
        _,end,at=self.states[(region,"collapse")]
        phase=(self.motion_time()-at)/FOLD_TIME
        delta=(compact_h-main_h)*(1 if end else -1)
        return main_h+(compact_h-main_h)*fold+height_pulse(delta,phase,u)+2*rise

    def discard_layers(self,region,base):
        for k in tuple(self.states):
            if k[0]!=region:continue
            if k[1]=="layer" and k[2][:len(base)]==base:
                self.discard(k)
            elif len(k)>2 and isinstance(k[2],tuple) and k[2][1:1+len(base)]==base:
                self.discard(k)

    def measure_reveal(self,channel,target,pending):
        """Read the frame position. Keep retargets local to the measuring canvas."""
        if self.reduced:
            pending.append((channel,target))
            return target
        state=self.states.get(channel)
        item=self.controls.get(channel)
        if state is None or state[1]!=target or item is not None:
            pending.append((channel,target))
        if item is not None:return min(1.,max(0.,item[1].x))
        return target if state is None else state[1]

    def commit_reveals(self,pending):
        for channel,target in pending:self.ease(channel,target,REVEAL_TIME)
        pending.clear()

    def panel_extent(self,key,wanted,scale,moving):
        # Section reveals already supply a per-frame extent. For tab changes
        # use the inspector spring and keep its velocity on rapid retargets.
        if moving or self.resizing:self.reset_track(key)
        self.resizing=moving
        return self.track(key,wanted,INSPECTOR_OPEN)

    def landing(self,start):
        phase=(self.motion_time()-start)/RELEASE_TIME
        return 0. if phase>=1. else 1.-self.curves.motion(phase)

    def sweep(self):
        now=self.motion_time()
        self.request_motion(now+SHIMMER)
        return now

    def sweep_phase(self,start):
        return (self.motion_time()-start)/SHIMMER
