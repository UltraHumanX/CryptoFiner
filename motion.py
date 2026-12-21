"""Analytical visual springs in seconds, logical pixels or normalized units."""
import math

TRAVEL = (21.6, .78)
FOLLOW = (96., 1.)
PRESS = (62., .82)
RELEASE = (38., .72)
HOVER = (48., .82)
BUTTON_IN = (43., .58)
BUTTON_OUT = (40., .60)
BUTTON_CLICK_IN = (52., .58)
BUTTON_CLICK_OUT = (48., .60)
CAPTURE = (58., .56)
CAPTURE_RELEASE = (36., .58)
BUBBLE = (39., .48)
HOVER_BUBBLE = (32., .48)
SWITCH = (42., .80)
REVEAL = (42., 1.)
POP = (36., .82)
MENU_OPEN = (34., .68)
MENU_CLOSE = (40., 1.)
INSPECTOR_OPEN = (23., .70)
INSPECTOR_CLOSE = (32., .95)


def arc_offset(dx, dy, progress, limit):
    """A bounded perpendicular bend; endpoints and spring overshoot stay exact."""
    length=math.hypot(dx,dy)
    if length<=0. or not 0.<progress<1.:
        return 0.,0.
    bend=min(limit,length*.23)*4.*progress*(1.-progress)
    return -dy/length*bend,dx/length*bend


def inspector_pose(progress):
    """A short horizontal expansion from the adjacent panel's edge."""
    p=max(0.,min(1.06,progress))
    fade=min(1.,p/.85)
    return 18.*(1.-p),fade*fade*(3.-2.*fade)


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
