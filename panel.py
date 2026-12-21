"""Our own panel over the Image Editor: dark, neutral, round, with colour only in
the user's hexes.

Blender's panels can't be restyled, so this one is drawn with gpu and blf inside
a Gizmo. A gizmo gets hover, click and drag from Blender with no modal operator
running all the time. Keyboard input and the full colour picker stay Blender's
own dialogs."""

import math
from collections import namedtuple
import json
import colorsys
import re
import os
import time

import blf
import bpy
from . import icons
import gpu
import numpy as np
from . import native, motion, updates
from bpy.app.handlers import persistent
from gpu_extras.batch import batch_for_shader

from . import grade, ops, props, drag_preview
from .ops import PASS_PROPS


from functools import lru_cache

DEFAULT_SCALE = 100
SCALE_OPTIONS = (70,75,80,85,90,95,100,110,120,125)
_session_scale = DEFAULT_SCALE
_session_magnet = True
COMPARE_REACH_PX = 1200


def _compare_magnet(context):
    addon=context.preferences.addons.get(__package__)
    return addon.preferences.compare_magnet if addon else _session_magnet


def _set_compare_magnet(context,enabled):
    global _session_magnet
    addon=context.preferences.addons.get(__package__)
    if addon:
        addon.preferences.compare_magnet=enabled
        context.preferences.is_dirty=True
    else:
        _session_magnet=enabled
    _redraw()


def _scale_percent(context):
    # Standalone development builds register without a Preferences entry.
    addon=context.preferences.addons.get(__package__)
    return addon.preferences.interface_scale if addon else _session_scale


def _set_scale(context,value):
    global _session_scale
    old=_scale_percent(context)
    if value==old:return
    addon=context.preferences.addons.get(__package__)
    if addon:
        addon.preferences.interface_scale=value
        context.preferences.is_dirty=True
    else:
        _session_scale=value
    for view in _views.values():
        view.scroll*=value/old
        view.side_scroll*=value/old
        view.presented=None
    _redraw()

@lru_cache(1024)
def _width(text, size):
    blf.size(0, size)
    return blf.dimensions(0, text)[0]

@lru_cache(512)
def _fit(text, width, size):
    if _width(text, size) <= width:
        return text
    lo, hi = 0, len(text)
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if _width(text[:mid] + "…", size) <= width:
            lo = mid
        else:
            hi = mid
    return text[:lo] + "…"

@lru_cache(128)
def hexc(h, a=1.0):
    return (int(h[0:2], 16) / 255, int(h[2:4], 16) / 255, int(h[4:6], 16) / 255, a)


# Base swatches and the tonal steps between them are resolved once on import.
INK = hexc("121214")
ON_WHITE = hexc("000000")
PANEL = hexc("1C1C1F")
PILL = hexc("27272B")
TRACK = hexc("333338")
TEXT = hexc("F1F1F2")
TEXT_DOWN = hexc("D8D8D9")
ACCENT_HOT = hexc("8266FF")
FILLED = hexc("6E52ED")
ACCENT_DOWN = hexc("5F47CC")
ALERT = hexc("D4233C")
ALERT_DOWN = hexc("B81F34")


def _tone(a,b,t):
    return tuple(round((lo+(hi-lo)*t)*255)/255 for lo,hi in zip(a,b))


THUMB_LINEAR = tuple(((v+.055)/1.055)**2.4 for v in PANEL[:3])+(1.,)
EDGE = TRACK
LINE = _tone(PILL,TRACK,.33)
MUTED = _tone(TRACK,TEXT_DOWN,.62)
FAINT = _tone(TRACK,TEXT_DOWN,.30)
PILL_ON = _tone(TRACK,TEXT_DOWN,.115)
ROW = _tone(TRACK,TEXT_DOWN,.065)
DETAIL_ROW = _tone(PILL,TRACK,.60)
HOVER = PILL
ERROR = _tone(ALERT,TEXT,.40)
FIELD = _tone(PANEL,PILL,.45)
FIELD_HOT = _tone(INK,PANEL,.65)
PROGRESS = _tone(TRACK,TEXT_DOWN,.085)
NOTICE_DETAIL = _tone(TEXT,ALERT,.09)
GUIDE = _tone(ACCENT_HOT,TEXT,.42)
CHANNEL_INK = {"RGB":GUIDE,"Red":ERROR,"Green":hexc("78D9AC"),"Blue":hexc("82A6FF")}

WIDTH = 360
EDITOR_MARGIN = 16
PAD = 20
MASK_ROWS = 6
FINE = 0.1  # with Shift, on top of that

# (property, label, low, high, format)
LIGHT_SLIDERS = (
    ("g_exposure", "Exposure", -3.0, 3.0, "%+.2f"),
    ("g_contrast", "Contrast", -100.0, 100.0, "%+.0f"),
    ("g_brightness", "Brightness", -100.0, 100.0, "%+.0f"),
    ("g_gamma", "Gamma", 0.2, 3.0, "%.2f"),
    ("g_offset", "Offset", -0.2, 0.2, "%+.3f"),
)
TONE_SLIDERS = (
    ("g_highlights", "Highlights", -100.0, 100.0, "%+.0f"),
    ("g_shadows", "Shadows", -100.0, 100.0, "%+.0f"),
    ("g_whites", "Whites", -100.0, 100.0, "%+.0f"),
    ("g_blacks", "Blacks", -100.0, 100.0, "%+.0f"),
)
LEVEL_SLIDERS = (
    ("level_black", "Black Point", 0.0, 100.0, "%.0f%%"),
    ("level_white", "White Point", 0.0, 100.0, "%.0f%%"),
    ("level_middle", "Midtones", 0.2, 3.0, "%.2f"),
)
VIGNETTE_SLIDERS = (
    ("vignette", "Vignette", -100.0, 100.0, "%+.0f"),
    ("vignette_size", "Size", 0.0, 140.0, "%.0f%%"),
    ("vignette_soft", "Feather", 1.0, 100.0, "%.0f%%"),
)
GLARE_SLIDERS = (
    ("glare_strength", "Strength", 0.0, 100.0, "%.0f%%"),
    ("glare_threshold", "Threshold", 0.0, 2.0, "%.2f"),
    ("glare_size", "Size", 0.0, 100.0, "%.0f%%"),
    ("glare_saturation", "Saturation", 0.0, 100.0, "%.0f%%"),
)
COLOR_SLIDERS = (
    ("g_temperature", "Temperature", -100.0, 100.0, "%+.0f"),
    ("g_tint", "Tint", -100.0, 100.0, "%+.0f"),
    ("g_hue", "Hue", -0.5, 0.5, "%+.2f"),
    ("g_saturation", "Saturation", 0.0, 2.0, "%.2f"),
)
MASK_TUNE_SLIDERS = (
    ("exposure", "Exposure", -3.0, 3.0, "%+.2f"),
    ("highlights", "Highlights", -100.0, 100.0, "%+.0f"),
    ("shadows", "Shadows", -100.0, 100.0, "%+.0f"),
    ("hue", "Hue", -0.5, 0.5, "%+.2f"),
    ("saturation", "Saturation", 0.0, 2.0, "%.2f"),
)
SECTION_SLIDERS = {"light": LIGHT_SLIDERS, "tones": TONE_SLIDERS, "color": COLOR_SLIDERS, "levels": LEVEL_SLIDERS,
                   "effects": VIGNETTE_SLIDERS + GLARE_SLIDERS, "mask_tune": MASK_TUNE_SLIDERS}


COMMON_ADJUSTMENTS=(*LIGHT_SLIDERS[:2],COLOR_SLIDERS[3],*COLOR_SLIDERS[:2],*TONE_SLIDERS[:2])
PRIMARY=(*COMMON_ADJUSTMENTS,LIGHT_SLIDERS[2],*TONE_SLIDERS[2:],COLOR_SLIDERS[2])
LOCAL=tuple((k[2:],*rest) for k,*rest in PRIMARY if k not in {"g_brightness","g_whites","g_blacks"})
LEVEL_ADJUSTMENTS=LIGHT_SLIDERS[3:]
SECTION_SLIDERS.update(light=PRIMARY,mask_tune=LOCAL,levels=LEVEL_SLIDERS+LEVEL_ADJUSTMENTS)
CONFIG_FIELDS=("compare","grade_view","layer","opacity","min_pixels","out_dir")
FX_FIELDS=("grain","glare","glare_tint")+tuple(s[0] for s in SECTION_SLIDERS["effects"])
BG_FIELDS=("enabled","paint","color_a","offset","color_b","kind","pos_a","pos_b","alpha_a","alpha_b","scale","angle")


def _changed(owner,fields):
    for name in fields:
        prop=owner.bl_rna.properties[name]
        current=getattr(owner,name)
        if getattr(prop,"is_array",False):
            if any(abs(a-b)>1e-6 for a,b in zip(current,prop.default_array)):return True
        elif current!=prop.default:return True
    return False
TUNE_FIELDS={q[0] for q in MASK_TUNE_SLIDERS+LOCAL}|{"feather"}
class State:
    def __init__(self):
        self.anim=motion.Runtime(native,lambda end:_request_redraw(self,end))

    row_drag=None
    no_active=False
    clear_selection=False
    pending=None
    pending_applied=False
    unmatched=()
    picker=None
    invalid_hex=None
    upload_error=None
    channel="RGB"
    feedback=()
    preset_base=None
    preset_dirty=False
    popup=None

    """What the panel remembers between redraws; none of it belongs in the file."""
    entry = None
    inspector = None
    sheet = None
    sheet_box = None
    sheet_scroll = 0
    sheet_scroll_max = 0
    side_box = None
    side_scroll = 0
    side_scroll_max = 0
    size_hidden = False
    drawn_size = None
    presented = None
    pointer = (0,0)
    folded = False
    image_move = None
    tab = "picture"  # or "mask"
    open = {"light": True, "tones": False, "color": False, "levels": False, "gradients": False, "effects": False,
            "settings": False,"transform":False,"legacy":False, "mask_tune": True, "mask_gradients": False}
    wipe_zone = None
    wipe = None  # where the line of Before / After is, 0 to 1 across the frame; None when it is off
    wipe_pixels = None  # the picture without corrections, bottom row first
    wipe_version = 0
    wipe_read = -1  # which read of the masks they came from
    clip = False  # blown out and crushed places are shown on the picture
    clip_codes = None  # for each pixel: 0 nothing, 1 blown out, 2 crushed; bottom row first
    clip_version = 0
    clip_seen = -1  # the compositor's count when they were worked out
    pick = None  # the eyedropper at work: target, pixels of the picture, the place under the mouse
    scroll = 0.0  # of the whole panel, when it doesn't fit the window
    scroll_max = 0.0
    list_top = 0  # first mask row shown
    box = (0, 0, 0, 0)
    hits = []  # (key, x, y, w, h, data)
    places = {}  # region: its hits and box, each Image Editor on the render draws its own
    region = 0  # the region under the mouse
    hover = None
    press = None
    press_data = None
    press_value = None
    press_free = 0.0  # where the slider would be if it had no ends
    press_at = 0  # x of the press, on a slider
    press_moved = False  # a drag, not a click
    number = ("", "%.2f")  # label and format of the value being typed
    last_click = (None, 0.0)
    mouse = (0, 0)
    stop = "color_a"  # the selected point of a gradient: an end, or the index of a point between
    press_new = False  # the point being dragged was made by this press
    line = None  # the gradient line on the picture, ends in region pixels
    line_t = None  # where on it the mouse is
    target = (("mask", 0), "color")  # what the hex dialog and the picker change
    edit = None  # the gradient whose handles are on the picture
    over = None  # the mask under the mouse on the picture
    over_at = (0, 0)
    over_time = 0.0
    flash = (None, 0.0)  # the mask just selected, shown for a moment


ui = State()
_views = {}
_preview_focus_region=None
_gpu = {}


def _shader():
    if "shader" in _gpu:
        return _gpu["shader"]
    iface = gpu.types.GPUStageInterfaceInfo("ccb_panel_iface")
    iface.smooth("VEC2", "vPos")
    info = gpu.types.GPUShaderCreateInfo()
    info.push_constant("VEC2", "size")
    info.push_constant("VEC4", "rect")
    info.push_constant("VEC4", "fill")
    info.push_constant("VEC4", "fillEnd")
    info.push_constant("VEC2", "shimmer")
    info.push_constant("VEC4", "edge")
    info.push_constant("VEC4", "params")  # radius, edge width, softness
    info.vertex_in(0, "VEC2", "pos")
    info.vertex_out(iface)
    info.fragment_out(0, "VEC4", "fragColor")
    info.vertex_source("""
void main() {
    float margin = params.z + 2.0;
    vPos = rect.xy - margin + pos * (rect.zw + 2.0 * margin);
    gl_Position = vec4(vPos / size * 2.0 - 1.0, 0.0, 1.0);
}
""")
    info.fragment_source("""
float box(vec2 p, vec2 b, float r) {
    r = min(r, min(b.x,b.y));
    vec2 q = abs(p) - b + r;
    vec2 v = max(q,0.0);
    // 60% continuous corners. Fold along the diagonal, invert the cubic
    // shoulder, then join the central circular arc at 27 degrees.
    float arc=min(max(q.x,q.y),0.0)+length(v)-r;
    if(r<2.0 || min(b.x,b.y)<1.6*r) return arc;
    float x=min(q.x,q.y)/r+0.6;
    float y=(max(q.x,q.y)-r)/r;
    if(x<=0.0) return y*r;
    if(x>=1.0539905) return arc;
    float t=x/1.0539905;
    float dx=1.0;
    for(int i=0;i<3;i++){
        dx=1.68016-1.68016*t+0.6417315*t*t;
        t-=(t*(1.68016+t*(-0.84008+0.2139105*t))-x)/dx;
    }
    float slope=0.3269805*t*t/dx;
    return (y+0.1089935*t*t*t)*r*inversesqrt(1.0+slope*slope);
}
void main() {
    float d = box(vPos - rect.xy - rect.zw * 0.5, rect.zw * 0.5, params.x);
    float aa = max(params.z, max(fwidth(d)*0.75, 0.75));
    float cover = 1.0 - smoothstep(-aa, aa, d);
    vec4 col = mix(fill, fillEnd, clamp((vPos.x - rect.x) / rect.z, 0.0, 1.0));
    if(params.w<=-4.0){
        // Paint inside the original SDF. Only the leading edge is flat.
        float boundary = rect.x + rect.z * clamp(-params.w-4.,0.,1.);
        col=mix(fill,fillEnd,smoothstep(boundary-.5,boundary+.5,vPos.x));
    } else if(params.w< -2.5){
        float h=clamp((vPos.y-rect.y)/rect.w,0.,1.);
        col.a*=1.-smoothstep(.0,1.,h);
    } else if(params.w<0.){
        vec2 uv=clamp((vPos-rect.xy)/rect.zw,0.,1.);
        if(params.w< -1.5)col.rgb=clamp(abs(fract(uv.x+vec3(0.,.6666667,.3333333))*6.-3.)-1.,0.,1.);
        else col.rgb*=uv.y;
    }
    if (shimmer.y > 0.) {
        vec2 st = (vPos - rect.xy) / rect.zw;
        float band = st.x - .16*(st.y-.5) - shimmer.x;
        col.rgb += shimmer.y * (.035 + .115 * exp(-band*band*19.)) * vec3(.90,.91,1.);
    }
    if (params.y > 0.0) {
        float ring = 1.0 - smoothstep(-aa, aa, abs(d + params.y * 0.5) - params.y * 0.5);
        if(params.w>0.){
            vec2 q=abs(vPos-rect.xy-rect.zw*.5)-rect.zw*.5+params.x;
            float s=(q.x<0.)?q.x:((q.y<0.)?1.5707963*params.x-q.y:atan(q.x,q.y)*params.x);
            ring*=smoothstep(-.2,.2,cos(s*6.2831853/params.w));
        }
        col = mix(col, vec4(edge.rgb, 1.0), edge.a * ring);
        col.a = max(col.a, edge.a * ring);
    }
    /* This surface encodes with a plain gamma of 2.2, not the sRGB curve: with the curve
       #1C1C1F came out as #212123, and every dark hex lighter than it is. */
    fragColor = vec4(pow(max(col.rgb, vec3(0.0)), vec3(2.2)), col.a * cover);
}
""")
    shader = gpu.shader.create_from_info(info)
    _gpu["iface"] = iface  # must outlive the shader
    _gpu["shader"] = shader
    # One triangle over the whole rectangle: gizmos draw with polygon smoothing,
    # which would leave a seam along the diagonal of a quad.
    _gpu["quad"] = batch_for_shader(shader, "TRIS", {"pos": ((0, 0), (2.2, 0), (0, 2.2))})
    return shader


def _mask_shader():
    if "mask_shader" in _gpu:
        return _gpu["mask_shader"]
    iface = gpu.types.GPUStageInterfaceInfo("ccb_mask_iface")
    iface.smooth("VEC2", "vPos")
    info = gpu.types.GPUShaderCreateInfo()
    info.push_constant("VEC2", "size")
    info.push_constant("VEC4", "rect")
    info.push_constant("VEC4", "params")  # mask id, tint, outline width in texels, strength
    info.push_constant("VEC4","sweep")
    info.sampler(0, "FLOAT_2D", "owners")
    info.vertex_in(0, "VEC2", "pos")
    info.vertex_out(iface)
    info.fragment_out(0, "VEC4", "fragColor")
    info.vertex_source("""
void main() {
    vPos = rect.xy + pos * rect.zw;
    gl_Position = vec4(vPos / size * 2.0 - 1.0, 0.0, 1.0);
}
""")
    info.fragment_source("""
float memberAt(ivec2 p, ivec2 last) {
    return float(abs(texelFetch(owners, clamp(p, ivec2(0), last), 0).r - params.x) < 0.5);
}
// Interpolate binary membership, never interpolate the numeric Cryptomatte IDs.
float coverageAt(vec2 pos, ivec2 last) {
    ivec2 p = ivec2(floor(pos));
    vec2 f = fract(pos);
    return mix(mix(memberAt(p,last),memberAt(p+ivec2(1,0),last),f.x),
               mix(memberAt(p+ivec2(0,1),last),memberAt(p+ivec2(1,1),last),f.x),f.y);
}
void main() {
    vec2 uv = (vPos - rect.xy) / rect.zw;
    if (any(lessThan(uv,vec2(0.0))) || any(greaterThan(uv,vec2(1.0)))) discard;
    ivec2 full = textureSize(owners, 0);
    ivec2 last = full - 1;
    vec2 stepPx = vec2(full) / rect.zw;
    vec2 p = uv * vec2(full) - 0.5;
    float inner = 0.0, outer = 0.0, tint = 0.0;
    for (int i=0; i<4; i++) {
        vec2 q = p + (vec2(float(i%2),float(i/2))-0.5)*0.5*stepPx;
        vec2 dx = vec2(params.z,0.0), dy = dx.yx;
        float center = coverageAt(q,last);
        float a = coverageAt(q+dx,last), b = coverageAt(q-dx,last);
        float c = coverageAt(q+dy,last), d = coverageAt(q-dy,last);
        float border = 1.0-min(min(a,b),min(c,d));
        inner += center*border;
        outer += (1.0-center)*max(max(a,b),max(c,d));
        tint += center*(1.0-border);
    }
    float light = (0.95*inner+params.y*tint)*0.25;
    float alpha = light + outer*0.1125;
    float q=dot((uv-sweep.xy)*sweep.z,vec2(.65,.35));
    float z=(q-mix(-.24,1.24,sweep.w))/.102;
    float wave=.155*exp(-.5*z*z)*pow(max(0.,sin(3.141593*sweep.w)),2.)*memberAt(ivec2(uv*vec2(full)),last);
    vec3 gleam=mix(vec3(.39,.69,1.),vec3(.99,.52,.86),smoothstep(.15,.85,q));
    float a=alpha*params.w+wave;
    fragColor=vec4((vec3(light*params.w)+gleam*wave)/max(.00001,a),a);
}
""")
    shader = gpu.shader.create_from_info(info)
    _gpu["mask_iface"] = iface
    _gpu["mask_shader"] = shader
    _gpu["mask_quad"] = batch_for_shader(shader, "TRIS", {"pos": ((0, 0), (2.2, 0), (0, 2.2))})
    return shader


def _wipe_shader():
    if "wipe_shader" in _gpu:
        return _gpu["wipe_shader"]
    iface = gpu.types.GPUStageInterfaceInfo("ccb_wipe_iface")
    iface.smooth("VEC2", "vPos")
    info = gpu.types.GPUShaderCreateInfo()
    info.push_constant("VEC2", "size")
    info.push_constant("VEC4", "rect")
    info.push_constant("VEC4", "dark")
    info.push_constant("VEC4", "light")
    info.push_constant("VEC4", "params")  # the line in region pixels, the size of a checker square
    info.sampler(0, "FLOAT_2D", "before")
    info.vertex_in(0, "VEC2", "pos")
    info.vertex_out(iface)
    info.fragment_out(0, "VEC4", "fragColor")
    info.vertex_source("""
void main() {
    vPos = rect.xy + pos * rect.zw;
    gl_Position = vec4(vPos / size * 2.0 - 1.0, 0.0, 1.0);
}
""")
    info.fragment_source("""
void main() {
    vec2 uv = (vPos - rect.xy) / rect.zw;
    fragColor = vec4(0.0);
    if (uv.x < 0.0 || uv.y < 0.0 || uv.x > 1.0 || uv.y > 1.0 || vPos.x > params.x) {
        return;
    }
    vec4 p = texture(before, uv);
    /* Opaque, over the same checker as the Image Editor: blended over the graded
       picture, soft edges and glass would show it through. */
    vec2 cell = floor(vPos / params.y);
    vec3 back = mod(cell.x + cell.y, 2.0) < 0.5 ? dark.rgb : light.rgb;
    /* This surface encodes with a plain gamma of 2.2: measured against the file, with the
       sRGB curve the picture's shadows came out lighter. The Image Editor's own checker
       does go through the sRGB curve, and the two have to meet at the line. */
    vec3 behind = mix(back / 12.92, pow((back + 0.055) / 1.055, vec3(2.4)), step(0.04045, back));
    fragColor = vec4(mix(behind, pow(max(p.rgb, vec3(0.0)), vec3(2.2)), clamp(p.a, 0.0, 1.0)), 1.0);
}
""")
    shader = gpu.shader.create_from_info(info)
    _gpu["wipe_iface"] = iface
    _gpu["wipe_shader"] = shader
    _gpu["wipe_quad"] = batch_for_shader(shader, "TRIS", {"pos": ((0, 0), (2.2, 0), (0, 2.2))})
    return shader


def _wipe_texture():
    if ui.wipe_pixels is None:
        return None
    if _gpu.get("wipe_version") != (ui.region,ui.wipe_version):
        height, width = ui.wipe_pixels.shape[:2]
        data = gpu.types.Buffer("FLOAT", width * height * 4, ui.wipe_pixels.ravel())
        _gpu["wipe_texture"] = gpu.types.GPUTexture((width, height), format="RGBA16F", data=data)
        _gpu["wipe_version"] = (ui.region,ui.wipe_version)
    return _gpu["wipe_texture"]


def _load_wipe(scene):
    """The picture without corrections: reading the masks leaves it next to them."""
    if ops.preview_source is not None and ops.owners_of(scene) is not None:
        # The clean display is already bottom-up and contiguous after reversing.
        ui.wipe_pixels = np.ascontiguousarray(ops.preview_source[1][::-1])
    else:
        path = os.path.join(ops.out_dir(scene.crypto_color), "beauty.png")
        if (ops.read_count==0 and ops.owners_of(scene) is None) or not os.path.exists(path):
            return False
        ui.wipe_pixels = np.ascontiguousarray(ops._load_display(path)[::-1])
    ui.wipe_version += 1
    ui.wipe_read = ops.read_count
    return True


def _wipe_tick(scene_name,view):
    global ui
    if view not in _views.values() or view.wipe is None:return None
    current=ui
    ui=view
    try:return _refresh_wipe(scene_name)
    finally:ui=current


def _refresh_wipe(scene_name):
    "Refresh the reference after rendering."
    if ui.wipe is None:
        return None
    scene = bpy.data.scenes.get(scene_name)
    if scene is not None and ui.wipe_read != ops.read_count and not ops.reading and _load_wipe(scene):
        _redraw()
    return 0.25


def _toggle_wipe(scene):
    if ui.wipe is not None:
        ui.wipe = ui.wipe_pixels = None
        _gpu.pop("wipe_texture",None)
        _gpu.pop("wipe_version",None)
        _feedback("A02")
        return
    if not _load_wipe(scene):
        _say("Render first (F12)")
        return
    ui.anim.reset_track("compare_y")
    ui.wipe_zone = None
    ui.wipe = 0.5
    _feedback("A01")
    name,view=scene.name,ui
    bpy.app.timers.register(lambda:_wipe_tick(name,view),first_interval=.25)


def _frame_on_screen(context):
    # view_to_region truncates each endpoint independently. Invert the
    # continuous transform over the whole region, including off-screen pixels.
    region=context.region
    view=region.view2d
    u0,v0=view.region_to_view(0,0)
    u1,v1=view.region_to_view(region.width,region.height)
    if u1<=u0 or v1<=v0:return (0.,0.,0.,0.)
    w,h=region.width/(u1-u0),region.height/(v1-v0)
    return -u0*w,-v0*h,(1-u0)*w,(1-v0)*h


def _draw_wipe(c, context):
    """Under everything else: outlines and handles stay on top of it."""
    texture = _wipe_texture() if ui.wipe is not None else None
    if texture is None:
        return
    x0, y0, x1, y1 = _frame_on_screen(context)
    theme = context.preferences.themes[0].user_interface
    shader = _wipe_shader()
    gpu.state.blend_set("ALPHA")
    shader.bind()
    shader.uniform_float("size", (c.width, c.height))
    shader.uniform_float("rect", (x0, y0, x1 - x0, y1 - y0))
    shader.uniform_float("dark", (*theme.transparent_checker_primary, 1.0))
    shader.uniform_float("light", (*theme.transparent_checker_secondary, 1.0))
    shader.uniform_float("params", (x0 + (x1 - x0) * ui.wipe, theme.transparent_checker_size * c.u, 0.0, 0.0))
    shader.uniform_sampler("before", texture)
    _gpu["wipe_quad"].draw(shader)


def _draw_wipe_line(c, context):
    if ui.wipe is None:
        return
    u = c.u
    x0, y0, x1, y1 = _frame_on_screen(context)
    x = x0 + (x1 - x0) * ui.wipe
    bottom, top = max(y0, 0.0), min(y1, float(c.height))
    gpu.state.blend_set("ALPHA")
    _line((x, bottom), (x, top), (*INK[:3],.45), 3.0 * u)
    _line((x, bottom), (x, top), (*TEXT[:3],.95), 1.5 * u)
    key=("wipe",)
    held=ui.press==key
    # Project image pixels through the same transform as the divider.
    # At extreme zoom-out keep a smooth approach outside the hit strip.
    zoom=(x1-x0)/ui.wipe_pixels.shape[1]
    reach=max(26*u,COMPARE_REACH_PX*zoom)
    inner=max(13*u,36*zoom)
    magnet=_compare_magnet(context)
    tracking=reach if magnet else 13*u
    ui.wipe_zone=(x-tracking,bottom,2*tracking,top-bottom)
    # Editors own their input. Follow the live pointer even during a UV drag.
    px,py=ui.mouse if ui.press else ui.pointer
    pointer_y=py if held else None
    if not held and _inside(ui.wipe_zone,px,py) and not _in_panel(px,py):
        weight=motion.smooth_unit((reach-abs(px-x))/(reach-inner)) if magnet else 1.
        center=(bottom+top)*.5
        pointer_y=center+(py-center)*weight
    middle=motion.compare_center(ui.anim,bottom,top,u,pointer_y,held)
    pose=_button_motion(c,key,hovered=held or ui.hover==key,pressed=False,
                        profile=motion.Button.COMPARE_GRIP)
    rx,ry=motion.compare_radii(u,*pose,ui.anim.capture(ui.region,key,held))
    left,low,w,h=_flex(c,key,x-rx,middle-ry,2*rx,2*ry,strength=1.35,horizontal=True)
    radius=min(w,h)/2
    c.shape(left,low-u,w,h,(*INK[:3],.5),radius,soft=4*u)
    c.shape(left,low,w,h,TEXT,radius)
    cx,cy=left+w/2,low+h/2
    for side in (-1,1):
        c.shape(cx+side*w*2/11-u,cy-h*2/11,2*u,h*4/11,PANEL,u)
    height = 22 * u
    y = top - height - 10 * u
    # Make space for the grip as it approaches the two labels.
    gap=u*(8+20*motion.smooth_unit((top-middle)/(-28*u)+2.25))
    for label, right in (("Before", True), ("After", False)):
        blf.size(0, 11 * u)
        width = blf.dimensions(0, label)[0] + 18 * u
        place = x - width - gap if right else x + gap
        c.shape(place, y, width, height, PANEL, height / 2)
        c.text(place + 9 * u, y + 7 * u, label, TEXT, 11)
    pad=6*u
    c.hit(key,left-pad,low-pad,w+2*pad,h+2*pad,"grip")
    c.hit(key,x-13*u,bottom,26*u,top-bottom)


def _clip_shader():
    if "clip_shader" in _gpu:
        return _gpu["clip_shader"]
    iface = gpu.types.GPUStageInterfaceInfo("ccb_clip_iface")
    iface.smooth("VEC2", "vPos")
    info = gpu.types.GPUShaderCreateInfo()
    info.push_constant("VEC2", "size")
    info.push_constant("VEC4", "rect")
    info.define("lowInk", "vec4"+str(ACCENT_HOT))
    info.define("highInk", "vec4"+str(ALERT))
    info.sampler(0, "FLOAT_2D", "codes")
    info.vertex_in(0, "VEC2", "pos")
    info.vertex_out(iface)
    info.fragment_out(0, "VEC4", "fragColor")
    info.vertex_source("""
void main() {
    vPos = rect.xy + pos * rect.zw;
    gl_Position = vec4(vPos / size * 2.0 - 1.0, 0.0, 1.0);
}
""")
    info.fragment_source("""
void main() {
    vec2 uv = (vPos - rect.xy) / rect.zw;
    fragColor = vec4(0.0);
    if (uv.x < 0.0 || uv.y < 0.0 || uv.x > 1.0 || uv.y > 1.0) {
        return;
    }
    float code = texelFetch(codes, ivec2(uv * vec2(textureSize(codes, 0))), 0).r;
    if (code > 1.5) {
        fragColor = lowInk;
    } else if (code > 0.5) {
        fragColor = highInk;
    }
}
""")
    shader = gpu.shader.create_from_info(info)
    _gpu["clip_iface"] = iface
    _gpu["clip_shader"] = shader
    _gpu["clip_quad"] = batch_for_shader(shader, "TRIS", {"pos": ((0, 0), (2.2, 0), (0, 2.2))})
    return shader


def _clip_texture():
    if ui.clip_codes is None:
        return None
    if _gpu.get("clip_version") != ui.clip_version:
        height, width = ui.clip_codes.shape
        data = gpu.types.Buffer("FLOAT", width * height, ui.clip_codes.ravel())
        _gpu["clip_texture"] = gpu.types.GPUTexture((width, height), format="R32F", data=data)
        _gpu["clip_version"] = ui.clip_version
    return _gpu["clip_texture"]


def _measure_clip(scene):
    """Blown out and crushed places of the picture as it is now. This is not a node on
    purpose: drawn over the picture here, it can't get into a saved file or a render."""
    picture = os.path.join(ops.out_dir(scene.crypto_color), "clip.png")
    try:
        ops._save_render(ops.graded_image(), scene, picture, "PNG16", packed=False)
    except (RuntimeError, KeyError, AttributeError):
        return False
    pixels = ops._load_display(picture)[::-1]
    ui.clip_codes = native.clipping(pixels)
    ui.clip_version += 1
    return True


def _clip_tick(scene_name):
    """After each finished picture, unless the mouse is still moving something: saving
    the picture takes a moment, and it would stall a drag."""
    if not ui.clip:
        return None
    state = grade._compositing
    if ui.clip_seen != state["finished"] and not grade.busy() and not ui.press:
        scene = bpy.data.scenes.get(scene_name)
        ui.clip_seen = state["finished"]
        if scene is not None and _measure_clip(scene):
            _redraw()
    return 0.25


def _toggle_clip(scene):
    ui.clip = not ui.clip
    ui.clip_codes = None
    if ui.clip:
        if not _measure_clip(scene):
            ui.clip = False
            _say("Render first (F12)")
            return
        ui.clip_seen = grade._compositing["finished"]
        bpy.app.timers.register(lambda: _clip_tick(scene.name), first_interval=0.25)


def _draw_clip(c, context):
    if not ui.clip or (ui.press and (ui.press[0] == "slider" or ui.press[0] in HANDLES)):
        return  # while something moves the picture it would be out of date
    texture = _clip_texture()
    if texture is None:
        return
    x0,y0,x1,y1=_frame_on_screen(context)
    shader = _clip_shader()
    gpu.state.blend_set("ALPHA")
    shader.bind()
    shader.uniform_float("size", (c.width, c.height))
    shader.uniform_float("rect", (x0, y0, x1 - x0, y1 - y0))
    shader.uniform_sampler("codes", texture)
    _gpu["clip_quad"].draw(shader)


def _mask_texture():
    """The owner of each pixel as a texture, rebuilt after each read of the masks."""
    if ops.mask_map is None:
        return None
    if _gpu.get("mask_version") != ops.mask_map_version:
        height, width = ops.mask_map.shape
        data = gpu.types.Buffer("FLOAT", width * height, ops.mask_map.astype("float32").ravel())
        _gpu["mask_texture"] = gpu.types.GPUTexture((width, height), format="R32F", data=data)
        _gpu["mask_version"] = ops.mask_map_version
    return _gpu["mask_texture"]


class Canvas:
    """Immediate drawing in region pixels. A dry run only measures: the same
    code then knows how tall the panel is before anything is drawn."""

    def __init__(self, region, scale):
        self.alpha=1.
        self.width, self.height = region.width, region.height
        self.ranges={}
        self.pending_reveals=[]
        self.button_keys=set()
        self.menu_transform=None
        self.menu_content_alpha=1.
        self.menu_content_clip=None
        self.menu_radius=None
        self.squeeze=self.fold=0.
        self.in_motion=False
        self.u = scale
        self.dry = True
        self.clip = None
        self.y = 0.0
        self.x0 = self.x1 = 0.0

    def measure_reveal(self,key,on):
        channel=(ui.region,"reveal",key)
        value=ui.anim.measure_reveal(channel,float(on),self.pending_reveals)
        self.ranges[key]=[value,0.]

    def finish_measure(self):
        self.dry=False
        ui.anim.commit_reveals(self.pending_reveals)

    def transformed_rect(self,x,y,w,h):
        if self.menu_transform is None:return x,y,w,h
        sx,sy,tx,ty=self.menu_transform
        return x*sx+tx,y*sy+ty,w*sx,h*sy

    def shape(self, x, y, w, h, fill, radius=0.0, edge=None, edge_w=0.0, soft=0.0, end=None, dash=0., shimmer=(0.,0.)):
        if self.dry:
            return
        if self.squeeze:
            y+=(self.anchor-y)*self.squeeze
            h*=1-self.squeeze
            radius=min(radius,h/2)
            fill=(*fill[:3],fill[3]*(1-self.squeeze))
        if self.menu_transform is not None:
            x,y,w,h=self.transformed_rect(x,y,w,h)
            scale=min(self.menu_transform[:2])
            radius*=scale
            edge_w*=scale
        if self.alpha<1:
            fill=(*fill[:3],fill[3]*self.alpha)
            if end:end=(*end[:3],end[3]*self.alpha)
            if edge:edge=(*edge[:3],edge[3]*self.alpha)
        shader = _shader()
        gpu.state.blend_set("ALPHA")  # blf.draw leaves blending off
        shader.bind()
        shader.uniform_float("size", (self.width, self.height))
        shader.uniform_float("rect", (x, y, w, h))
        shader.uniform_float("fill", fill)
        shader.uniform_float("fillEnd", end or fill)
        shader.uniform_float("shimmer", shimmer)
        shader.uniform_float("edge", edge or (0, 0, 0, 0))
        shader.uniform_float("params", (radius, edge_w, soft, dash))
        _gpu["quad"].draw(shader)

    def text(self, x, y, s, color=TEXT, size=14, right=False, center=False):
        if self.dry:
            return
        if self.squeeze:
            y+=(self.anchor-y)*self.squeeze
            color=(*color[:3],color[3]*(1-self.squeeze)**3)
        if self.menu_transform is not None:
            x,y,_,_=self.transformed_rect(x,y,0.,0.)
            size*=min(self.menu_transform[:2])
        blf.size(0, size * self.u)
        width = _width(s, size * self.u) if right or center else 0
        if right:
            x -= width
        elif center:
            x -= width / 2
        blf.color(0,*color[:3],color[3]*self.alpha)
        blf.position(0, round(x), round(y), 0)
        blf.draw(0, s)

    def fit(self, s, width, size=14):
        return s if self.dry else _fit(s, width, size * self.u)

    def hit(self, key, x, y, w, h, data=None):
        if self.dry:
            return
        if self.squeeze:return
        if self.menu_content_clip is not None and key==("background",):
            ui.hits.append((key,*self.menu_content_clip,data))
            return
        if self.menu_transform is not None and key!=("background",) and self.menu_content_alpha<.12:return
        if self.clip:
            lo,hi=self.clip
            end=min(y+h,hi)
            y=max(y,lo)
            h=end-y
            if h<2:return
        if self.menu_transform is not None:x,y,w,h=self.transformed_rect(x,y,w,h)
        if self.menu_content_clip is not None:
            mx,my,mw,mh=self.menu_content_clip
            right,top=min(x+w,mx+mw),min(y+h,my+mh)
            x,y=max(x,mx),max(y,my)
            w,h=right-x,top-y
            if w<2 or h<2:return
        ui.hits.append((key, x, y, w, h, data))

    def hovered(self, key):
        if ui.press and ui.press[0]=="selectlayer" and ui.press_moved:
            return key==ui.press
        if key and key[0]=="selectlayer":
            path=key[1:]
            for child in (ui.hover,ui.press):
                if child and ((child[0] in {"selectlayer","visible","amount","more"} and child[1:]==path)
                              or (child[:2]==("choice","mode") and child[2:]==path)):
                    return True
            return False
        return ui.hover == key or ui.press == key


HANDLES = ("hstart", "hend", "hmiddle", "hstop", "hline", "wipe")


def _inside(box,x,y):
    if not box:return False
    bx,by,bw,bh=box
    return bx<=x<=bx+bw and by<=y<=by+bh


def _in_panel(x,y):
    return any(_inside(b,x,y) for b in (ui.box,ui.side_box,ui.sheet_box,*getattr(ui,"notice_boxes",())))


def _along(x, y):
    """Where a region point is against the gradient line: 0 to 1 between its ends,
    and how many pixels off it."""
    (ax, ay), (bx, by) = ui.line
    dx, dy = bx - ax, by - ay
    square = max(dx * dx + dy * dy, 1.0)
    return ((x - ax) * dx + (y - ay) * dy) / square, abs((x - ax) * dy - (y - ay) * dx) / math.sqrt(square)


def _find(x, y):
    if ui.size_hidden:return None,None
    inside = _in_panel(x, y)
    if any(_inside(box,x,y) for box in getattr(ui,"notice_boxes",())):
        for key,hx,hy,hw,hh,data in reversed(ui.hits):
            if key[0] in {"render_now","passes","install_update","dismiss_version"} and _inside((hx,hy,hw,hh),x,y):
                return key,data
        return ("background",),None
    if ui.sheet and not _inside(ui.sheet_box,x,y):
        return ("dismiss",),None
    for key, hx, hy, hw, hh, data in reversed(ui.hits):
        if hx <= x <= hx + hw and hy <= y <= hy + hh and not (inside and key[0] in HANDLES):
            if key==("wipe",) and data=="grip":
                if ((x-hx)*2/hw-1)**2+((y-hy)*2/hh-1)**2>1:continue
                return key,None
            return key, data
    if not inside and ui.image_move and not ui.folded:
        if getattr(ui,"uv_hit",None) is not None:
            center,axes=ui.uv_hit
            if np.max(np.abs(np.linalg.solve(axes.T,(x,y)-center)))<=.5:
                return ("uvdrag",)+ui.image_move,None
    if ui.line and not inside:
        t, off = _along(x, y)
        if 0.0 < t < 1.0 and off < 7 * ui.overlay_scale:
            return ("hline",), t
    return None, None


def _owner(settings, path):
    """Hits keep a path, not the property group: the collection may be rebuilt."""
    owner = settings
    if path[0]=="bg":
        bg=settings.id_data.ccb_preview
        if path[-2:-1]==("stop",):return bg.stops[path[-1]]
        return bg.second if path==("bg",1) else bg
    if path[0] == "mask":
        owner = settings.items[path[1]] if path[1] < len(settings.items) else None
    stop = None
    if path[-2:-1] == ("stop",):
        path, stop = path[:-2], path[-1]
    if owner is not None and path[-1] in ("ramp", "grad1", "grad2"):
        owner = getattr(owner, path[-1])
    if owner is not None and isinstance(path[-1],str) and path[-1].startswith("layer:"):
        index=int(path[-1][6:])
        owner=owner.layers[index] if index<len(owner.layers) else None
    if stop is not None:
        owner = owner.stops[stop] if owner is not None and stop < len(owner.stops) else None
    return owner


def _chosen(gradient):
    """The selected point; one left from another gradient falls back to the start."""
    if isinstance(ui.stop, int) and ui.stop >= len(gradient.stops):
        ui.stop = "color_a"
    return ui.stop


def _point(path, which):
    """Where a point of the gradient at `path` keeps itself: the path of its owner,
    its colour, its opacity."""
    if isinstance(which, int):
        return path + ("stop", which), "color", "alpha"
    return path, which, "alpha_a" if which == "color_a" else "alpha_b"


def _new_stop(scene, gradient, t):
    """A new point has the colour the gradient has at that place, so nothing changes
    on the picture until the point is moved or painted."""
    if len(gradient.stops) >= grade.MAX_STOPS:
        return None
    color, alpha = grade.color_at(gradient, t)
    was_muted = props.muted
    props.muted = True
    try:
        stop = gradient.stops.add()
        stop.color, stop.alpha, stop.position = color, alpha * 100.0, round(t * 100.0)
    finally:
        props.muted = was_muted
    if not drag_preview.move(scene, ui, gradient, stop=True):
        _request_stop_edit(scene, gradient)
    return len(gradient.stops) - 1


def _remove_stop(scene, gradient, which):
    gradient.stops.remove(which)
    ui.stop = "color_a"
    _request_stop_edit(scene, gradient)


def _request_stop_edit(scene, gradient):
    path = ui.edit
    if (path and path[0] in {"picture", "mask"}
            and isinstance(path[-1], str) and path[-1].startswith("layer:")
            and _owner(scene.crypto_color, path) == gradient):
        grade.request_fill(scene, path)
    else:
        grade.request(scene)


def _move_stop(gradient, which, t):
    if gradient is None:return
    if which in ("color_a","color_b"):
        owner, prop = gradient, "pos_" + which[-1]
        position = round(min(1.,max(0.,t))*100,1)
    elif which < len(gradient.stops):
        owner, prop = gradient.stops[which], "position"
        position = round(min(max(t, 0.0), 1.0) * 100.0)
    else:
        return
    if getattr(owner, prop) == position:
        return
    if not getattr(ui, "drag_preview", None) or ui.edit == ("bg",):
        if ui.edit and ui.edit != ("bg",):
            _set_fill_value(gradient.id_data.crypto_color,ui.edit,owner,prop,position)
        else:
            setattr(owner, prop, position)
        return
    was_muted = props.muted
    props.muted = True
    try:
        setattr(owner, prop, position)
    finally:
        props.muted = was_muted
    scene = gradient.id_data
    if not drag_preview.move(scene, ui, gradient, stop=True):
        grade.request(scene)


def _gap(c, pixels):
    c.y -= pixels * c.u


def _divider(c):
    _gap(c, 16)
    c.shape(c.x0, c.y, c.x1-c.x0, 2*c.u, LINE)
    _gap(c, 16)


def _title(c, label, right="", key=None):
    u = c.u
    _gap(c, 28)
    c.text(c.x0, c.y + 8 * u, label)
    if right:
        if key:c.text(c.x1,c.y+8*u,right,_hover(c,key,MUTED,TEXT),right=True)
        else:c.text(c.x1,c.y+8*u,right,MUTED,right=True)
    if key:
        c.hit(key, c.x0, c.y, c.x1 - c.x0, 26 * u)




def _section(c, key, label, note="", reset=False):
    """A heading that folds what is under it; True when it is open. A folded section
    still says that something is set in it."""
    u = c.u
    # Preserve opacity inherited from a parent section.
    if c.dry and hasattr(c,"sections"):c.sections[key]=-c.y
    if c.dry:
        c.measure_reveal(key,ui.open.get(key,False))
    progress=c.ranges[key][0]
    h=54-(8*progress if key in {"mask_tune","light","effects"} else 0)
    _gap(c,h)
    y=c.y-(54-h)*u
    if key not in {"light","transform"}:
        full=key in {"light","mask_tune"}
        c.shape(c.px if full else c.x0,y+54*u,c.pw if full else c.x1-c.x0,2*u,LINE)
    fold=("section",key)
    c.text(c.x0,y+22*u,label,TEXT,14)
    right=c.x1-22*u
    if not c.dry:
        t=progress
        ink=_hover(c,fold,MUTED,TEXT)
        bounce=u*_pulse((ui.region,"reveal",key))
        _icon(c,"add",c.x1-6*u,y+27*u,16+2*bounce/u,1-t,ink=ink)
        _icon(c,"subtract",c.x1-6*u,y+27*u,16+2*bounce/u,t,ink=ink)
    c.hit(fold,c.x0,c.y,c.x1-c.x0,h*u)
    if not c.dry:
        # Remember a dirty section for the entire drag, even through neutral.
        latch=getattr(ui,"reset_latch",None)
        if latch is not None and reset:latch.add(key)
        visible=bool(reset or (latch is not None and key in latch))
        alpha=_ease((ui.region,"hot","reset_visible",key),float(visible))
        if alpha>0.:
            cmd=("reset",key)
            ink=_hover(c,cmd,MUTED,TEXT)
            c.text(right,y+22*u,"Reset",(*ink[:3],ink[3]*alpha),11,right=True)
            if visible:c.hit(cmd,right-60*u,y+8*u,62*u,38*u)
    if note and not reset:
        c.text(right, y + 9 * u, note, MUTED, 11, right=True)
    yield from _reveal(c,fold[1])

def _reveal(c,key,on=None):
    if on is not None and c.dry:
        c.measure_reveal(key,on)
    t,full=c.ranges[key]
    if 0<t<1:
        c.in_motion=True
    if t<=0:return
    start=c.y
    if c.dry:
        yield None
        full=start-c.y
        c.ranges[key][1]=full
    elif t>=1:
        yield None
    else:
        old,alpha=c.clip,c.alpha
        lo,hi=start-full*t,start
        if old:lo,hi=max(lo,old[0]),min(hi,old[1])
        if hi>lo:
            c.alpha=alpha*t
            c.clip=(lo,hi)
            c.y-=min(7*c.u,full*.06)*(1-t)
            saved=gpu.state.scissor_get() if old else None
            gpu.state.scissor_test_set(True)
            visible=(hi-lo)*(1-c.squeeze)
            if c.squeeze:lo+=(c.anchor-lo)*c.squeeze
            gpu.state.scissor_set(0,int(lo),int(c.width),max(1,int(visible)))
            try:yield None
            finally:
                c.clip,c.alpha=old,alpha
                if saved:gpu.state.scissor_set(*saved)
                else:gpu.state.scissor_test_set(False)
    c.y=start-full*t


def _is_set(owner, specs):
    return any(abs(getattr(owner, s[0]) - owner.bl_rna.properties[s[0]].default) > 1e-6 for s in specs)


def _sliders(c, key, label, path, specs):
    owner=c.owner(path)
    group=_marked(owner.id_data.crypto_color) if path[0]=="mask" else ()
    for _ in _section(c,key,label,reset=any(_is_set(it,specs) for it in group or (owner,))):
        for i,spec in enumerate(specs):
            if i==len(COMMON_ADJUSTMENTS):_gap(c,10)
            _slider(c, path, spec)



_active_regions={}
_wake=None

def _sleep_animation():
    global _wake
    if _wake:
        try:bpy.context.window_manager.event_timer_remove(_wake)
        except (ReferenceError,RuntimeError,TypeError):pass
        _wake=None
    _active_regions.clear()

def _animate():
    global _wake
    if _wake is None and bpy.context.window:
        _wake=bpy.context.window_manager.event_timer_add(1/120,window=bpy.context.window)
    now=time.perf_counter()
    for region,(handle,until) in tuple(_active_regions.items()):
        try:handle.tag_redraw()
        except (ReferenceError,RuntimeError):until=0
        if now>=until:_active_regions.pop(region,None)
    if not _active_regions:
        _sleep_animation()
        return None
    return .004

def _wake_region(end):
    ui.anim.request(end)


def _request_redraw(view,end):
    if bpy.app.background:return
    r=getattr(view,"region",None)
    handle=bpy.context.region
    if not handle or handle.as_pointer()!=r:
        handle=next((reg for w in bpy.context.window_manager.windows for a in w.screen.areas if a.type=="IMAGE_EDITOR" for reg in a.regions if reg.as_pointer()==r),None)
    if not handle:return
    _active_regions[r]=(handle,max(end,_active_regions.get(r,(None,0))[1]))
    _schedule(_animate,.001)

def _ease(key,target,duration=None,*,scale=1.):
    dragging=False
    if key[1]=="switch" and ui.press==key[-1]:
        drag=getattr(ui,"switch_drag",None)
        dragging=bool(drag and drag[2])
    return ui.anim.ease(key,target,duration,scale=scale,dragging=dragging)


SWITCH_KEYS={"bg_enable","glare","clip","gon","tint","compare_magnet"}
DRAG_KEYS={"slider","amount","selectlayer","number","level","graph","gpoint","sv","huebar","tab","uvscale","uvdrag","uvrotate",*HANDLES,*SWITCH_KEYS}

def _flex(c,key,x,y,w,h,strength=1.,horizontal=False):
    g=getattr(ui,"gesture",None)
    if not g or g.key!=key:return x,y,w,h
    return motion.flex(g,c.u,x,y,w,h,strength,horizontal)


def _hover(c,key,base=PILL,hot=PILL_ON):
    if c.dry:return base
    t=_ease((ui.region,"hot",key),float(c.hovered(key)))
    return tuple(a+(b-a)*t for a,b in zip(base,hot))

def _pulse(key,duration=None):
    return ui.anim.pulse(key,duration)


def _arrival(c,key):
    if c.dry:return 0.
    _lift(c,key)
    return _pulse((ui.region,"lift",key))


def _kick_bubble(key,velocity=64.,view=None,preset=motion.BUBBLE):
    (ui if view is None else view).anim.kick(key,velocity,preset)


def _bubble(key):
    return ui.anim.bubble(key)


def _button_motion(c,key,hovered=None,pressed=None,profile=motion.Button.PRIMARY):
    if c.dry:return 0.,0.,0.
    c.button_keys.add(key)
    if hovered is None:hovered=ui.hover==key
    if pressed is None:pressed=ui.press==key
    if key[0]=="more":profile=motion.Button.MORE
    return ui.anim.button(ui.region,key,hovered,pressed,profile)


def _grip_box(c,key,x,y,w,h,*,capsule=False,owner=None):
    """Compare response around a fixed center. Hit bounds stay at rest."""
    if c.dry:return x,y,w,h
    held=ui.press==key
    over=c.hovered(key)
    if owner is not None:
        held=ui.press==owner and _inside((x,y,w,h),*ui.press_at_xy)
        over=held or (ui.hover==owner and _inside((x,y,w,h),*ui.pointer))
    pose=_button_motion(c,key,hovered=over,pressed=False,profile=motion.Button.COMPARE_GRIP)
    rx,ry=motion.compare_radii(1.,*pose,ui.anim.capture(ui.region,key,held))
    scale=min(h/22.,.52*c.u if capsule else .88*c.u)
    dx,dy=(rx-11.)*scale,(ry-11.)*scale
    return _flex(c,key,x-dx,y-dy,w+2*dx,h+2*dy)


def _elastic(c,key,x,y,w,h,fill,r,pop=0.,hovered=None,pressed=None,profile=motion.Button.PRIMARY,**style):
    if c.dry:return
    pose=_button_motion(c,key,hovered,pressed,profile)
    if fill[3]<=0. and not style.get("edge") and not style.get("end"):return
    dx,dy=motion.button_extent(w,h,c.u,*pose,pop)
    c.shape(x-dx,y-dy,w+2*dx,h+2*dy,fill,max(0.,r+dy),**style)


def _text_button(c,key,x,y,label,color=TEXT,size=14,right=False,center=False,hovered=None,pressed=None,profile=motion.Button.PRIMARY):
    swell,wave,impulse=_button_motion(c,key,hovered,pressed,profile)
    scale=1.+.08*swell+.035*wave+.07*impulse
    c.text(x,y,label,color,size*scale,right=right,center=center)


def _lift(c,key):
    if c.dry:return 0.
    return .82*c.u*_ease((ui.region,"lift",key),-1. if ui.press==key else float(c.hovered(key)))

def _enter(key):
    k=(ui.region,"enter",key)
    ui.anim.snap(k,0.)
    _ease(k,1.)

def _phase(key):
    return _ease((ui.region,"enter",key),1.)

def _tab_position(x):
    left,width,last=ui.tab_limits
    raw=(x-left-ui.tab_offset)/width-.5
    pos=max(0.,min(last,raw))
    ui.gesture.resist((raw-pos)*width)
    return pos


def _pills(c, key, labels, active, room=0.0):
    """A segmented switch; `key` + index is what a click reports."""
    u = c.u
    _gap(c, 40)
    if c.dry:
        return
    y,height=c.y,40*u
    x=c.x0-4*u
    full=c.x1-c.x0+8*u-room
    c.shape(x,y,full,height,PILL,20*u)
    part=(full-8*u)/len(labels)
    x+=4*u
    tab_drag=bool(key==("tab",) and ui.press and ui.press[0]=="tab")
    dragging=tab_drag and ui.tab_moved
    dest=active
    last=len(labels)-1
    if key==("tab",):
        last=last if c.owner(("picture",)).items and not ui.no_active else 1
        ui.tab_limits=(x,part,last)
        if dragging:dest=_tab_position(ui.mouse[0])
        elif tab_drag:dest=ui.press[1]
    pos,travel_strain=ui.anim.pill(key,dest,active,last,dragging)
    if key==("tab",):ui.tab_visual=pos
    pressure=ui.anim.capture(ui.region,key,tab_drag)
    impulse=_bubble(key)
    gesture=getattr(ui,"gesture",None)
    elastic_drag=bool(key==("tab",) and gesture and gesture.key and gesture.key[0]=="tab"
                      and (getattr(ui,"tab_moved",False) or abs(gesture.x)>.001))
    # Keep horizontal pull independent of the centered capture/release bounce.
    # Only autonomous clicks use travel-speed stretch.
    strain=0. if elastic_drag else travel_strain
    width,h=motion.tab_size(part,u,strain,pressure,impulse)
    center=x+part*(pos+.5)
    left=max(x-3*u,min(center-width/2,x+part*len(labels)+3*u-width))
    rect=(left,y+(height-h)/2,width,h)
    if elastic_drag:
        # Keep the trailing edge anchored while the leading edge gives way
        # past either end. Hit targets and logical tab limits stay fixed.
        rect=_flex(c,gesture.key,*rect,strength=1.55,horizontal=True)
    c.shape(*rect,PILL_ON,min(rect[2],rect[3])/2)
    for i,label in enumerate(labels):
        k=key+(i,)
        if k==("tab",2) and (ui.no_active or not c.owner(("picture",)).items):
            c.text(x+part*(i+.5),y+15*u,label,FAINT,12,center=True)
            continue
        c.text(x+part*(i+.5),y+15*u,label,_hover(c,k,TEXT if i==active else MUTED,TEXT),12,center=True)
        c.hit(k,x+part*i,y,part,height)


def _button(c, x, w, y, label, key, primary=False, on=False):
    u = c.u
    height = 32 * u
    fill = TEXT if primary else PILL_ON if on else PILL
    if not c.dry and not primary and not on:
        t = _ease((ui.region, key), float(c.hovered(key)))
        fill = tuple(a + (b-a)*t for a,b in zip(PILL, ROW))
    if key==("open_dir",):c.shape(x,y,w,height,fill,16*u)
    else:_elastic(c,key,x,y,w,height,fill,16*u)
    c.text(x + w / 2, y + 11 * u, label, PANEL if primary else TEXT, center=True)
    c.hit(key, x, y, w, height)


def _axis(owner,prop,lo,hi):
    if prop in {"feather","opacity","stack_opacity","fill","alpha","alpha_a","alpha_b","grain"}:return None
    d=_display(prop,owner.bl_rna.properties[prop].default)
    return d if lo<d<hi else None

def _unit(v,lo,hi,d):
    if d is None:return (v-lo)/(hi-lo)
    return .5+.5*(v-d)/((hi-d) if v>=d else (d-lo))

def _ununit(t,lo,hi,d,fine=False):
    if d is None:return lo+(hi-lo)*t
    x=native.drag(2*t-1,-1.,1.,124.,fine)
    return d+x*((hi-d) if x>=0 else (d-lo))

def _slider(c, path, spec):
    prop, label, low, high, fmt = spec
    owner = c.owner(path)
    u = c.u
    _gap(c,33 if spec in LOCAL+PRIMARY or prop in ("grain","vignette") else 32)
    y = c.y
    if c.dry or (c.clip and (y > c.clip[1]+4*u or y+30*u < c.clip[0])):
        return
    st=owner.id_data.crypto_color
    mixed=len(path)==2 and path[0]=="mask" and _mixed(st,prop)
    value=getattr(owner,prop)
    if spec in PRIMARY+LOCAL and prop not in {"hue","g_hue"}:
        value=_display(prop,value)
        low,high=_display(prop,low),_display(prop,high)
        fmt="%.1f"
    key = ("slider",) + path + (prop,)
    shown = c.hovered(key)
    number = ("number",) + path + (prop,)
    c.text(c.x0, y + 8 * u, label, TEXT if shown else MUTED)
    if c.hovered(number):
        c.shape(c.x1 - 42 * u, y + 3 * u, 48 * u, 20 * u, ROW, 7 * u)
    if (spec in PRIMARY+LOCAL and prop not in {"hue","g_hue"}) or prop in ("grain","vignette"):
        display=round(value,1) or 0.
        label=("%+.1f" if display and prop!="grain" else "%.1f")%display
    else:label=(fmt%value) if _snap(value,fmt) else (fmt%0.).lstrip("+")
    c.text(c.x1,y+8*u,"Mixed" if mixed else label,TEXT,right=True)
    tx, tw = c.x0 + 130 * u, 124*u
    start = low if prop in {"feather","opacity","stack_opacity","fill","alpha","alpha_a","alpha_b"} else owner.bl_rna.properties[prop].default
    start=_display(prop,start)
    d=_axis(owner,prop,low,high)
    t=min(1.,max(0.,_unit(value,low,high,d)))
    track=(ui.region,"track",key)
    if ui.press==key:
        ui.anim.discard(track)
    else:t=_ease(track,t)
    t0=min(1.,max(0.,_unit(start,low,high,d)))
    c.shape(tx, y + 10 * u, tw, 6 * u, TRACK, 3 * u)
    if mixed:
        _icon(c,"pause",tx+tw*.5,y+13*u,16,ink=MUTED)
        c.hit(key,tx-8*u,y,tw+16*u,26*u,(tx,tw,low,high,fmt))
        c.hit(number,c.x1-56*u,y,60*u,26*u,(label,fmt))
        return
    a, b = sorted((t0, t))
    over=_ease((ui.region,"handle",key),float(shown))
    down=_ease((ui.region,"pressed",key),float(ui.press==key))
    arrival=_arrival(c,key)
    cx,cy=tx+tw*t,y+13*u
    impulse=_bubble(key)
    rx,ry=motion.slider_radii(u,over,down,arrival,impulse)
    hx,hy,hw,hh=_flex(c,key,cx-rx,cy-ry,2*rx,2*ry,strength=1.35,horizontal=True)
    center=hx+hw/2
    if b>a:
        left,right=sorted((tx+tw*t0,center))
        c.shape(left,y+10*u,max(right-left,1),6*u,FILLED,3*u)
    if over:
        pad=3*u*over
        # The hover layer follows the deformed capsule, with its own existing
        # hover spring controlling the padding and opacity.
        c.shape(hx-pad,hy-pad,hw+2*pad,hh+2*pad,
                (*FILLED[:3],.19*over),min(hw,hh)/2+pad)
    c.shape(hx,hy,hw,hh,TEXT,min(hw,hh)/2)
    c.hit(key, tx - 8 * u, y, tw + 16 * u, 26 * u, (tx, tw, low, high, fmt))
    c.hit(number, c.x1 - 40 * u, y, 46 * u, 26 * u, (label, fmt))


def _hex(rgb):
    return "#%02X%02X%02X" % tuple(int(round(min(max(v, 0.0), 1.0) * 255)) for v in rgb)


def _color_thumb(c,key,g,x,y,d):
    box=_grip_box(c,("thumb",)+key,x,y,d,d,owner=key)
    _thumb(c,g,*box,min(box[2:])/2)


def _thumb(c,g,x,y,w,h,r):
    if c.dry:return
    if g.paint!="IMAGE":
        c.shape(x,y,w,h,(*g.color_a,1.),r,end=(*g.color_b,1.) if g.paint=="GRADIENT" else None)
        return
    _image_thumb(c,g.image,x,y,w,h,r)


def _image_thumb(c,image,x,y,w,h,r,*,checker=False,cover=False):
    if not image or not all(image.size):
        c.shape(x,y,w,h,TRACK,r)
        return
    if c.menu_transform is not None:
        x,y,w,h=c.transformed_rect(x,y,w,h)
    if c.squeeze:
        y+=(c.anchor-y)*c.squeeze
        h*=1-c.squeeze
        r=min(r,h/2)
    if "thumb" not in _gpu:
        iface=gpu.types.GPUStageInterfaceInfo("cf_preview_iface")
        iface.smooth("VEC2","uv")
        info=gpu.types.GPUShaderCreateInfo()
        info.push_constant("VEC2","size")
        info.push_constant("VEC4","rect")
        info.push_constant("VEC4","params")
        info.define("backdrop", "vec4"+str(THUMB_LINEAR))
        info.push_constant("FLOAT","straight_alpha")
        info.push_constant("FLOAT","checker_size")
        info.sampler(0,"FLOAT_2D","picture")
        info.vertex_in(0,"VEC2","pos")
        info.vertex_out(iface)
        info.fragment_out(0,"VEC4","fragColor")
        info.vertex_source("""
        void main(){
            uv=pos;
            gl_Position=vec4((rect.xy+pos*rect.zw)/size*2.0-1.0,0.,1.);
        }""")
        info.fragment_source("""
        void main(){
            if(any(greaterThan(uv,vec2(1.0)))) discard;
            vec2 q=abs(uv-.5)*rect.zw-rect.zw*.5+params.x;
            float d=length(max(q,0.))+min(max(q.x,q.y),0.)-params.x;
            vec2 st=(uv-.5)*params.yz+.5;
            vec4 p=texture(picture,clamp(st,0.,1.));
            if(any(greaterThan(abs(st-.5),vec2(.5)))) p=vec4(0.);
            float a=clamp(p.a,0.,1.);
            if(straight_alpha>0.5) p.rgb*=a;
            vec3 bg=backdrop.rgb;
            if(checker_size>0.){
                vec2 tile=floor(uv*rect.zw/checker_size);
                bg+=vec3(.025+.045*mod(tile.x+tile.y,2.));
            }
            fragColor=vec4(max(p.rgb,vec3(0.))+bg*(1.-a),params.w*(1.-smoothstep(-.85,.85,d)));
        }""")
        sh=gpu.shader.create_from_info(info)
        _gpu["thumb"]=(iface,sh,batch_for_shader(sh,"TRIS",{"pos":((0,0),(2,0),(0,2))}))
    _,sh,batch=_gpu["thumb"]
    try:tex=gpu.texture.from_image(image)
    except (RuntimeError,ValueError):
        c.shape(x,y,w,h,TRACK,r)
        return
    aspect=w*image.size[1]/(h*image.size[0])
    gpu.state.blend_set("ALPHA")
    sh.bind()
    sh.uniform_float("size",(c.width,c.height))
    sh.uniform_float("rect",(x,y,w,h))
    fit=min if cover else max
    sh.uniform_float("params",(r,fit(1.,aspect),fit(1.,1./aspect),c.alpha*(1-c.squeeze)))
    sh.uniform_float("straight_alpha",float(image.alpha_mode=="STRAIGHT"))
    sh.uniform_float("checker_size",5*c.u if checker else 0.)
    sh.uniform_sampler("picture",tex)
    batch.draw(sh)

def _icon(c,index,x,y,size,alpha=1.,angle=0.,squash=0.,key=None,ink=TEXT):
    if bpy.app.background or c.dry or alpha<=0:return
    if isinstance(index,str):index=icons.INDEX[index]
    if key is not None:
        swell,wave,impulse=_button_motion(c,key)
        size*=1.+.10*swell+.04*wave+.08*impulse
        squash=max(-.35,min(.35,squash+.10*impulse))
    if c.squeeze:
        y+=(c.anchor-y)*c.squeeze
        size*=1-c.squeeze*.35
        alpha*=(1-c.squeeze)**3
    if c.menu_transform is not None:
        x,y,_,_=c.transformed_rect(x,y,0.,0.)
        size*=min(c.menu_transform[:2])
    if "icons_rotated" not in _gpu:
        data=np.frombuffer(icons.pixels(),np.uint8)
        buf=gpu.types.Buffer("FLOAT",len(data),data.astype(np.float32)/255.)
        tex=gpu.types.GPUTexture((96,96*len(icons.NAMES)),format="R8",data=buf)
        info=gpu.types.GPUShaderCreateInfo()
        iface=gpu.types.GPUStageInterfaceInfo("cf_icon_uv")
        iface.smooth("VEC2","uv")
        info.vertex_out(iface)
        info.vertex_in(0,"VEC2","pos")
        info.sampler(0,"FLOAT_2D","atlas")
        info.push_constant("VEC4","rect")
        info.push_constant("VEC4","opts")
        info.push_constant("VEC2","rotation")
        info.push_constant("VEC4","tint")
        info.fragment_out(0,"VEC4","fragColor")
        info.vertex_source("""
        void main(){
            uv=pos;
            vec2 d=(pos-.5)*rect.zw;
            vec2 r=rotation.x*d+rotation.y*vec2(-d.y,d.x);
            gl_Position=vec4((rect.xy+.5*rect.zw+r)/opts.xy*2.-1.,0.,1.);
        }""")
        info.fragment_source("""
        void main(){
            if(any(greaterThan(uv,vec2(1.)))) discard;
            float count=float(textureSize(atlas,0).y)/96.;
            vec2 p=vec2(uv.x,(opts.z+uv.y)/count);
            vec2 d=vec2(.24/rect.z,.24/(count*rect.w));
            vec4 col=(texture(atlas,p+d)+texture(atlas,p-d)+texture(atlas,p+vec2(d.x,-d.y))+texture(atlas,p+vec2(-d.x,d.y)))*.25;
            fragColor=vec4(pow(tint.rgb,vec3(2.2)),col.r*opts.w*tint.a);
        }""")
        sh=gpu.shader.create_from_info(info)
        _gpu["icons_rotated"]=iface,tex,sh,batch_for_shader(sh,"TRIS",{"pos":((0,0),(2,0),(0,2))})
    _,tex,sh,batch=_gpu["icons_rotated"]
    gpu.state.blend_set("ALPHA")
    sh.bind()
    w,h=size*c.u*(1+squash),size*c.u*(1-squash)
    sh.uniform_float("rect",(x-w/2,y-h/2,w,h))
    sh.uniform_float("rotation",(math.cos(angle),math.sin(angle)))
    sh.uniform_float("opts",(c.width,c.height,index,c.alpha*alpha))
    sh.uniform_float("tint",ink)
    sh.uniform_sampler("atlas",tex)
    batch.draw(sh)

def _row_mark(i,item):
    drag=ui.row_drag
    return drag.value if drag and ("mark",i) in drag.active else item.marked


def _mark_state(items):
    first=_row_mark(0,items[0])
    for i,item in enumerate(items):
        if _row_mark(i,item)!=first:return None
    return first


def _checkbox(c,key,x,y,state):
    u=c.u
    ck=(ui.region,"checked",key)
    t=_ease(ck,float(state is True))
    wave=_pulse(ck)
    size=24+2*_lift(c,key)/u+3*abs(wave)
    mix=_ease((ui.region,"mixed",key),float(state is None)) if key[0]=="mark_all" else 0.
    _icon(c,"box_empty",x,y,size,1-t-mix,squash=.13*wave,key=key,ink=MUTED)
    _icon(c,"box_filled",x,y,size,t,squash=.13*wave,key=key)
    _icon(c,"box_intermediate",x,y,size,mix,key=key)


def _mask_row(c, settings, i):
    u = c.u
    item = settings.items[i]
    _gap(c,40)
    y=c.y
    key=("mask",i)
    x=c.x0
    right=x+c.list_width
    selected=_ease((ui.region,"object",i),float(settings.index==i and not ui.no_active))
    over=ui.hover in (key,("mark",i),("eye",i)) or ui.over==i
    t=_ease((ui.region,"over",i),float(over))
    bg=tuple(a+(b-a)*t for a,b in zip(PANEL,HOVER))
    _elastic(c,key,x-12*u,y,c.list_width+24*u,36*u,tuple(a+(b-a)*selected for a,b in zip(bg,ROW)),12*u,
             hovered=ui.hover in (key,("mark",i),("eye",i)))
    c.hit(key,x-12*u,y,c.list_width+24*u,40*u)
    check=("mark",i)
    _checkbox(c,check,x+9*u,y+19*u,_row_mark(i,item))
    c.hit(check,x-6*u,y,32*u,38*u)
    top=next((g for g in reversed(item.layers) if g.enabled),None)
    label={"IMAGE":"Image","SOLID":"Solid","GRADIENT":"Gradient Fill"}[top.paint] if top else ""
    left=right-27*u-_width(label,13*u)
    base,hot=(MUTED,TEXT) if item.enabled else (FAINT,MUTED)
    intensity=min(1.,max(0.,selected,t))
    color=tuple(a+(b-a)*intensity for a,b in zip(base,hot))
    c.text(x+30*u,y+14*u,c.fit(item.name,left-x-64*u),color)
    if item.name in ui.unmatched:
        c.text(right-27*u,y+14*u,"Unmatched",MUTED,13,right=True)
    elif top:
        _color_thumb(c,key,top,left-23*u,y+11*u,16*u)
        c.text(right-27*u,y+14*u,label,MUTED,13,right=True)
    _eye(c,("eye",i),right-16*u,y+11*u,item.enabled)

def _eye(c,k,x,y,on):
    u=c.u
    ink=_hover(c,k,MUTED,TEXT)
    t=_ease((ui.region,"enabled",k),float(on))
    _icon(c,"radio_empty",x+8*u,y+8*u,21,1-t,key=k,ink=ink)
    _icon(c,"radio_filled",x+8*u,y+8*u,21,t,key=k,ink=ink)
    c.hit(k,x-5*u,y-10*u,26*u,36*u,"mute_row")

def _visible_rows(c,top,row,shown,count,offset):
    # Clip partial rows and their click targets to the same viewport.
    first=int(offset)
    fraction=offset-first
    old=c.clip
    partial=fraction>0
    if partial:
        lo,hi=top-row*shown,top
        if old:
            lo,hi=max(lo,old[0]),min(hi,old[1])
            saved=gpu.state.scissor_get()
        if hi<=lo:return
        c.clip=(lo,hi)
        gpu.state.scissor_test_set(True)
        _,clip_y,_,clip_h=c.transformed_rect(0,lo,c.width,hi-lo)
        if c.menu_transform is not None and old:
            # Preserve the horizontal bounds of the popup while scrolling.
            left,bottom,width,height=saved
            lower=max(bottom,int(math.floor(clip_y)))
            upper=min(bottom+height,int(math.ceil(clip_y+clip_h)))
            gpu.state.scissor_set(left,lower,width,max(1,upper-lower))
        else:
            gpu.state.scissor_set(0,int(clip_y),int(c.width),max(1,int(clip_h)))
    try:
        for i in range(first,min(count,first+shown+int(partial))):
            yield i,top-(i-offset)*row
    finally:
        if partial:
            c.clip=old
            if old:gpu.state.scissor_set(*saved)
            else:gpu.state.scissor_test_set(False)

def _mask_list(c, settings):
    u = c.u
    count = len(settings.items)
    shown = min(MASK_ROWS, count)
    if c.dry:
        _gap(c, 40 * shown)
        return
    ui.list_top = max(0, min(ui.list_top, count - shown))
    c.list_width = c.x1 - c.x0
    top = c.y
    offset=_scroll_offset("objects",ui.list_top,count-shown,"mask")
    for i,edge in _visible_rows(c,top,40*u,shown,count,offset):
        c.y=edge
        _mask_row(c, settings, i)
    c.y=top-shown*40*u
    if count > shown:
        height = top - c.y
        before = len(ui.hits)
        c.hit(("list", 0), c.x0 - 6 * u, c.y, c.x1 - c.x0 + 12 * u, height)  # below the rows: wheel target
        if len(ui.hits) > before:
            ui.hits.insert(0, ui.hits.pop())


def _colors(settings):
    palette=settings.id_data.ccb_palette
    if palette.custom:
        return [tuple(item.color) for item in palette.colors]
    if settings.rules:
        return [tuple(r.target) for r in settings.rules[:7]]
    return [ops.hex_color(hx) for _,hx,_,_ in ops.DEFAULT_PALETTE]


def _edit_palette(settings,action,index=None,rgb=None):
    """Edit a scene-local copy. Never remove a color rule or change a stop."""
    palette=settings.id_data.ccb_palette
    if action=="restore":
        if not palette.custom:return False
        palette.colors.clear()
        palette.custom=False
        return True
    colors=_colors(settings)
    if action=="add":
        if any(_hex(c)==_hex(rgb) for c in colors):
            _say("Color already in palette")
            return False
    elif action!="remove" or index is None or not 0<=index<len(colors):
        return False
    if not palette.custom:
        for color in colors:palette.colors.add().color=color
        palette.custom=True
    if action=="add":palette.colors.add().color=rgb
    else:palette.colors.remove(index)
    return True


GRADIENT_SLIDERS = (
    ("opacity", "Opacity", 0.0, 100.0, "%.0f%%"),
    ("angle", "Angle", -180.0, 180.0, "%.0f°"),
    ("scale", "Scale", 10.0, 400.0, "%.0f%%"),
)


def _menu_row(c, label, value, key):
    """A label and a value that opens a menu."""
    u = c.u
    _gap(c, 28)
    c.text(c.x0, c.y + 9 * u, label, MUTED)
    c.text(c.x1,c.y+9*u,c.fit(value,c.x1-c.x0-90*u),_hover(c,key,MUTED,TEXT),right=True)
    c.hit(key, c.x0, c.y, c.x1 - c.x0, 26 * u)


def _swap_points(path,g):
    points=grade.gradient_points(g)
    state=getattr(ui,"swap_state",None)
    if not state or state[0]!=path:return points,0.
    _,before=state
    t=_phase_swap(path)
    if t>=1 or len(before)!=len(points):
        ui.swap_state=None
        return points,1.
    return motion.swap_points(before,points,t),t
def _phase_swap(path):
    return _ease((ui.region,"reverse",path),1.)

def _strip(c, path, gradient, points=None):
    """The gradient as a bar with its points on it. A click on the bar adds one."""
    u = c.u
    _gap(c, 34)
    if c.dry:
        return
    y = c.y+5*u
    middle = y + 12 * u
    left, width = c.x0 + 7 * u, c.x1 - c.x0 - 14 * u
    if points is None:points=grade.gradient_points(gradient)
    for point, x in ((points[0], left), (points[-1], left + width)):  # the bar's round ends
        c.shape(x - 5 * u, middle - 5 * u, 10 * u, 10 * u, (*point[2], point[3]), 5 * u)
    if points[0][1]>0:
        c.shape(left,middle-5*u,width*points[0][1],10*u,(*points[0][2],points[0][3]))
    if points[-1][1]<1:
        c.shape(left+width*points[-1][1],middle-5*u,width*(1-points[-1][1]),10*u,(*points[-1][2],points[-1][3]))
    for (_a, start, color, alpha), (_b, end, next_color, next_alpha) in zip(points, points[1:]):
        if end<=start: continue
        c.shape(left + width * start, middle - 5 * u, width * (end - start), 10 * u, (*color, alpha),
                end=(*next_color, next_alpha))
    c.hit(("gbar",) + path, left, y, width, 24 * u, (left, width))
    chosen = _chosen(gradient)
    for which, position, color, _alpha in sorted(points,key=lambda point:point[0]==chosen):
        key = ("gpoint",) + path + (which,)
        x = left + width * position
        selected=which==chosen
        r=(9 if selected else 6.5)*u
        box=_grip_box(c,key,x-r,middle-r,r*2,r*2)
        c.shape(*box,TEXT if selected else FILLED,min(box[2],box[3])/2,
                edge=FILLED if selected else None,edge_w=1.2*u if selected else 0.)
        rim=(3.2 if selected else 2.)*u
        bx,by,bw,bh=box
        inner_w,inner_h=max(u,bw-2*rim),max(u,bh-2*rim)
        c.shape(bx+(bw-inner_w)/2,by+(bh-inner_h)/2,inner_w,inner_h,(*color,1.),min(inner_w,inner_h)/2)
        c.hit(key, x - 9 * u, y, 18 * u, 24 * u, (left, width))


def _choices(prop):
    if prop.identifier == "kind":
        return [(key, label) for key, label, _ in props.SHAPES]
    return [(e.identifier, e.name) for e in prop.enum_items]


def _choice(c, path, prop, title):
    owner=c.owner(path)
    label=owner.bl_rna.properties[prop].enum_items[getattr(owner,prop)].name
    u=c.u
    _gap(c,44)
    if c.dry:return
    key=("choice",prop)+path
    _icon_label(c,title,{"paint":"custom_equalizer","mode":"stacks"}.get(prop,"contrast"))
    if prop=="paint" and owner.paint=="IMAGE":label="UV Image"
    _field(c,c.x1-170*u,c.y+3*u,170*u,label,key)

def _icon_label(c,label,icon):
    u=c.u
    _icon(c,icon,c.x0+12*u,c.y+22*u,24,ink=MUTED)
    c.text(c.x0+28*u,c.y+17*u,label,MUTED)

def _layer_name(g):
    return g.label or g.paint.title()+" Fill"

def _warning(c,title,hint):
    u=c.u
    _gap(c,68)
    _badge(c,"error",c.x0+18*u,c.y+25*u,36*u)
    c.text(c.x0+46*u,c.y+30*u,c.fit(title,266*u,14),ERROR,14)
    c.text(c.x0+46*u,c.y+10*u,c.fit(hint,266*u,12),MUTED,12)

def _picker(c,g,path):
    u=c.u
    x=c.x0
    w=312*u
    h,s,v=colorsys.rgb_to_hsv(*g.color_a)
    if s<.00001:h=getattr(ui,"last_hue",0.)
    _gap(c,138)
    y=c.y
    c.shape(x,y,w,126*u,(1,1,1,1),12*u,end=(*colorsys.hsv_to_rgb(h,1,1),1),dash=-1)
    c.shape(*_flex(c,("sv",)+path,x+w*s-6*u,y+126*u*v-6*u,12*u,12*u),(0,0,0,0),6*u,edge=TEXT,edge_w=2*u)
    c.hit(("sv",)+path,x,y,w,126*u,(x,y,w,126*u))
    _gap(c,32)
    c.shape(x,c.y,w,12*u,TEXT,6*u,dash=-2)
    c.shape(*_flex(c,("huebar",)+path,x+h*w-2*u,c.y-3*u,4*u,18*u),TEXT,2*u)
    c.hit(("huebar",)+path,x,c.y-6*u,w,24*u,(x,c.y,w,12*u))
    _gap(c,44)
    _text_button(c,("hexedit",)+path,x,c.y+12*u,"HEX   "+_hex(g.color_a),MUTED,12)
    c.hit(("hexedit",)+path,x,c.y,w,36*u)

def _paint_at(st,key,x,y):
    g=_owner(st,key[1:])
    if not g:return
    x0,y0,w,h=ui.press_data
    a=min(1.,max(0.,(x-x0)/w))
    hue,sat,val=colorsys.rgb_to_hsv(*g.color_a)
    if key[0]=="huebar":
        hue=ui.last_hue=a
    else:
        if sat<1e-6:hue=getattr(ui,"last_hue",0.)
        sat=a
        val=min(1.,max(0.,(y-y0)/h))
    _set_fill_value(st,key[1:],g,"color_a",colorsys.hsv_to_rgb(hue,sat,val))

def _gradient(c, settings, base, which, number):
    u = c.u
    path = base + (which,)
    gradient = c.owner(path)
    extra=which.startswith("layer:")
    if which not in ("ramp","bg") and not extra:
        _switch(c,"Gradient %d"%number,("gon",)+path,gradient.enabled)
        if not gradient.enabled:
            return
    if extra:
        if not gradient.enabled:
            _menu_row(c,"Layer hidden","Show layer",("visible",)+path)
        _choice(c,path,"paint","Type")
        _choice(c,path,"mode","Blend mode")
    if not extra and which!="bg":
        _choice(c,path,"mode","Blend mode")
        _slider(c,path,("opacity","Opacity",0.,100.,"%.0f%%"))
    if gradient.paint=="IMAGE":
        k=("image",)+path
        x=c.px+16*u
        w=328*u
        if gradient.image and all(gradient.image.size):
            _gap(c,294)
            if not c.dry:
                _image_thumb(c,gradient.image,x,c.y,w,282*u,12*u,cover=True)
            c.hit(("transform",)+path,x,c.y,w,282*u)
        else:
            _gap(c,108)
            _elastic(c,k,x,c.y,w,96*u,PILL,12*u,edge=EDGE,edge_w=u)
            mid=x+w*.5
            c.text(mid,c.y+53*u,"No image selected",TEXT,14,center=True)
            name=c.owner(base).name if base[0]=="mask" else "the render"
            c.text(mid,c.y+30*u,c.fit("Choose a texture to map to "+name,w-24*u,12),MUTED,12,center=True)
            c.hit(k,x,c.y,w,96*u)
        _gap(c,60)
        _elastic(c,k,x,c.y,w,48*u,_hover(c,k,PANEL,PILL),12*u,edge=EDGE,edge_w=u,dash=8*u)
        _icon(c,"upload",x+108*u,c.y+24*u,20)
        c.text(x+176*u,c.y+19*u,"Replace Image" if gradient.image else "Upload Image",MUTED,13,center=True)
        c.hit(k,x,c.y,w,(48 if gradient.image and all(gradient.image.size) else 60)*u)
        obj=bpy.context.scene.objects.get(settings.items[base[1]].name) if base[0]=="mask" else None
        if ui.upload_error==path or (gradient.image and not all(gradient.image.size)):
            _warning(c,"Image could not be loaded","Choose a PNG, JPEG or EXR file.")
        elif gradient.image and obj and obj.type=="MESH" and not obj.data.uv_layers:
            _warning(c,"No UV map on "+obj.name,"Add a UV map in Blender to apply the image.")
        elif gradient.image and not bpy.context.view_layer.use_pass_uv:
            _menu_row(c,"UV pass","Enable + render",("enableuv",))
        elif gradient.image and ops.uv_pass is None:_warning(c,"UV pass unavailable","Render again with the UV pass enabled.")
        for _ in _reveal(c,("transform",path),bool(gradient.image and ui.open["transform"])):
            _gap(c,10)
            _title(c,"Placement","Reset",("reset_image",)+path)
            _gap(c,38)
            _button(c,c.x0,c.x1-c.x0,c.y,"Done moving" if ui.image_move==path else "Move on canvas",("move_image",)+path,on=ui.image_move==path)
            for spec in (("image_x","Offset X",-100.,100.,"%.1f%%"),("image_y","Offset Y",-100.,100.,"%.1f%%"),
                         ("image_scale","Scale",1.,400.,"%.1f%%"),("image_rotation","Rotation",-180.,180.,"%.1f°")):
                _slider(c,path,spec)
        return
    if gradient.paint=="SOLID":
        _gap(c,44)
        _icon_label(c,"Color","bucket")
        _field(c,c.x1-170*u,c.y+3*u,170*u,ui.invalid_hex or _hex(gradient.color_a),("solidpick",)+path,gradient.color_a)
        if ui.invalid_hex:
            c.shape(c.x1-170*u,c.y+3*u,170*u,38*u,(0,0,0,0),19*u,edge=ERROR,edge_w=u)
            _warning(c,"Invalid HEX color","Enter 6 hexadecimal digits.")
        for _ in _reveal(c,("picker",path),ui.picker==path):_picker(c,gradient,path)
        if extra and gradient.tint_source and which=="layer:0" and base[0]=="mask" and gradient.mode==("NORMAL" if c.owner(base).mix_mode=="RAW" else "COLOR"):
            _switch(c,"Preserve lighting",("tint",)+path,gradient.tint_source)
        return
    _gap(c,0)
    _choice(c,path,"kind","Gradient")
    _gap(c,38)
    c.text(c.x0,c.y+8*u,"Stops",MUTED)
    swap=("gswap",)+path
    points,phase=_swap_points(path,gradient) if not c.dry else (grade.gradient_points(gradient),0.)
    if not c.dry:
        t=_ease((ui.region,"swap",path),float(c.hovered(swap)))
        _elastic(c,swap,c.x1-61*u,c.y,67*u,26*u,(*PILL_ON[:3],t),10*u)
        _icon(c,"arrow_left_right",c.x1-44*u,c.y+13*u,motion.swap_size(t,phase),angle=-math.pi*phase)
    _text_button(c,swap,c.x1,c.y+8*u,"Swap",_hover(c,swap,MUTED,TEXT),12,right=True)
    c.hit(("gswap",)+path,c.x1-80*u,c.y,80*u,26*u)
    _strip(c, path, gradient,points)
    chosen = _chosen(gradient)
    place, color, alpha = _point(path, chosen)
    for which,position,rgb,opacity in points:
        _gap(c,32)
        if c.dry:continue
        row=("stoprow",)+path+(which,)
        y=c.y
        x=c.x0
        selected=which==chosen
        _elastic(c,row,x,y,c.x1-x,28*u,DETAIL_ROW,14*u,
                 profile=motion.Button.STOP_ROW,edge=FILLED if selected else None,
                 edge_w=u if selected else 0.)
        c.hit(row,x,y,c.x1-x,28*u)
        owner,channel,alpha_prop=_point(path,which)
        pos_prop="position" if isinstance(which,int) else "pos_"+which[-1]
        pos_key=("number",)+owner+(pos_prop,)
        _stop_percent(c,pos_key,x+2*u,y,51,("%g%%"%round(position*100,1)))
        c.hit(("number",)+owner+(pos_prop,),x,y,54*u,28*u,("Position","%.1f%%"))
        c.shape(x+57*u,y+u,1.5*u,26*u,PANEL)
        dot=("stopcolor",)+path+(which,)
        box=_grip_box(c,dot,x+68*u,y+6*u,16*u,16*u)
        c.shape(*box,(*rgb,1.),min(box[2:])/2,edge=MUTED,edge_w=1)
        code=("stophex",)+path+(which,)
        hot=_ease((ui.region,"hot",code),float(c.hovered(code)))
        label=_hex(rgb)
        bounds=(x+87*u,y+2*u,_width(label,11*u)+10*u,24*u)
        if hot:c.shape(*bounds,(*PILL_ON[:3],hot),12*u)
        c.text(x+92*u,y+10*u,label,TEXT,11)
        c.hit(dot,x+66*u,y+4*u,20*u,20*u)
        c.hit(code,*bounds)
        scrub=("number",)+owner+(alpha_prop,)
        _stop_percent(c,scrub,c.x1-98*u,y,60,"%.0f%%"%(opacity*100),opacity)
        c.hit(("number",)+owner+(alpha_prop,),c.x1-98*u,y,60*u,28*u,("Stop opacity","%.0f%%"))
        if isinstance(which,int):
            _icon(c,"subtract",c.x1-17*u,y+14*u,14,key=("stopdel",)+path+(which,))
            c.hit(("stopdel",)+path+(which,),c.x1-34*u,y,34*u,28*u)
        else:
            _icon(c,"checkbox-blank-circle-fill" if selected else "radio_empty",c.x1-17*u,y+14*u,11,ink=MUTED)
    _gap(c,38)
    y=c.y
    _pipette(c,c.x1-4*u,y,("pipette",)+path)
    size,step=14*u,24*u
    left=c.x0+4*u
    x=left
    right=c.x1-32*u
    colors=_colors(settings)
    for i in range(len(colors)+1):
        if x+step-3*u>right:
            _gap(c,24)
            x,y=left,c.y
        adding=i==len(colors)
        key=("gpick",)+path if adding else ("gcolor",)+path+(i,)
        if not c.dry and (not c.clip or y+step>=c.clip[0] and y<=c.clip[1]):
            box=_grip_box(c,key,x,y+5*u,size,size)
            radius=min(box[2:])/2
            if adding:
                c.shape(*box,(0,0,0,0),radius,edge=TEXT if c.hovered(key) else FAINT,edge_w=1)
                _icon(c,"add",x+size/2,y+5*u+size/2,11,ink=MUTED)
            else:
                c.shape(*box,(*colors[i],1.),radius)
            c.hit(key,x-3*u,y,step,24*u)
        x+=step

    _gap(c,10)
    _slider(c,place,(alpha,"Stop opacity",0.,100.,"%.0f%%"))
    _gap(c,0)
    for spec in GRADIENT_SLIDERS[1:]:
        _slider(c,path,spec)


def _pipette(c, right, y, key):
    u = c.u
    on = ui.pick is not None
    _icon(c,"dropper",right-10*u,y+12*u,20,key=key,ink=TEXT if on or c.hovered(key) else MUTED)
    c.hit(key,right-24*u,y,28*u,24*u)


def _progress(c,box,base,color,fraction,radius,**style):
    amount=max(0.,min(1.,fraction))
    c.shape(*box,color if amount else base,radius,
            end=base if amount<1. else color,dash=-4.-amount,**style)


def _stop_percent(c,key,x,y,width,label,opacity=None):
    u=c.u
    active=_ease((ui.region,"hot",key),float(c.hovered(key)))
    down=_ease((ui.region,"press",key),float(ui.press==key))
    # Keep both the field and the label distinct from the selected row.
    rest=TRACK if opacity is not None else DETAIL_ROW
    hot=FIELD_HOT
    fill=tuple(a+(b-a)*active for a,b in zip(rest,hot))
    box=(x,y+2*u,width*u,24*u)
    if opacity is not None:
        box=_grip_box(c,key,*box,capsule=True)
        _progress(c,box,fill,PROGRESS,opacity,min(box[2],box[3])/2,
                  edge=(*ACCENT_HOT[:3],.55*active+.25*down),edge_w=u)
    elif active or down:
        c.shape(*box,fill,12*u,edge=(*ACCENT_HOT[:3],.55*active+.25*down),edge_w=u)
    _percent_label(c,box,label,11,TEXT)


@lru_cache(64)
def _percent_height(size):
    blf.size(0,size)
    return blf.dimensions(0,"100%")[1]


def _percent_label(c,box,label,size,color):
    if c.dry:return
    x,y,w,h=box
    c.text(x+w*.5,y+(h-_percent_height(size*c.u))*.5,label,color,size,center=True)


def _drag_target(y):
    # Blender collections are drawn bottom to top. Base the target on the
    # original grab point, never on a row currently sliding out of the way.
    pitch=ui.press_data[1]
    delta=y-ui.press_at_xy[1]-(ui.scroll-ui.drag_scroll)
    slot=ui.press_value+delta/pitch
    near=round(slot)
    if abs(slot-ui.drag_target)>.60:
        ui.drag_target=max(0,min(ui.drag_count-1,near))
    return slot

def _stack_rows(c,base,count):
    pitch=52*c.u
    bottom=c.y-count*pitch+3*c.u
    _gap(c,count*52)
    if c.dry:return
    dragging=ui.press and ui.press[0]=="selectlayer" and ui.press[1:-1]==base and ui.press_moved and ui.drag_count==count
    springs=getattr(ui,"row_springs",None)
    if not springs and not dragging:
        for i in reversed(range(count)):yield i,bottom+i*pitch,False
        return
    if springs is None:springs=ui.row_springs={}
    now=ui.anim.now()
    source=ui.press_value if dragging else -1
    if dragging:
        slot=_drag_target(ui.mouse[1])
        target=ui.drag_target
    for i in reversed(range(count)):
        if i==source:continue
        pos=i
        if dragging:pos+=-1 if source<i<=target else 1 if target<=i<source else 0
        token=(base,i)
        spring=springs.get(token)
        if spring is None and pos!=i:
            spring=springs[token]=_row_spring(i,now)
        if spring:
            spring.advance(now)
            if spring.tx!=pos:
                spring.tx=pos
                if spring.state is not None:spring.state[4]=pos
                spring.until=now+motion.DROP_TIME
                _wake_region(spring.until)
            # A displaced neighbour still owns its slot after settling.
            # Dropping its spring here used to restart the move every 350 ms.
            if now>=spring.until:
                if pos==i:del springs[token]
            else:pos=spring.x
        yield i,bottom+pos*pitch,False
    if not dragging:return
    lo,hi=bottom,bottom+(count-1)*pitch
    if c.clip:
        lo=max(lo,c.clip[0])
        hi=min(hi,c.clip[1]-48*c.u)
    y=min(hi,max(lo,bottom+slot*pitch))
    ui.drag_slot=(y-bottom)/pitch
    yield source,y,True


def _row_spring(pos,now):
    # Same exact damped oscillator as the drag gesture, in row units.
    spring=motion.Gesture(ui.anim,native)
    spring.last=now
    spring.x=spring.tx=pos
    if spring.state is not None:
        spring.state[0]=spring.state[4]=pos
        spring.state[6]=now
    return spring


def _land_rows(settings,owner,base,src,dst):
    def index(i):
        if i==src:return dst
        return i-1 if src<i<=dst else i+1 if dst<=i<src else i
    def path(k):
        n=len(base)
        if isinstance(k,tuple) and k[:n]==base and len(k)>n and str(k[n]).startswith("layer:"):
            return base+("layer:%d"%index(int(k[n][6:])),)+k[n+1:]
        return k
    now=ui.anim.now()
    springs=getattr(ui,"row_springs",{})
    springs[base,src]=_row_spring(getattr(ui,"drag_slot",src),now)
    ui.row_springs={(b,index(i)):g for (b,i),g in springs.items() if b==base}
    ui.hover=None
    ui.drop_at=ui.mouse
    ui.landing=(base,dst,now)
    if getattr(ui,"gesture",None):ui.gesture.key=("selectlayer",)+base+("layer:%d"%dst,)
    # A row index is a slot, not the identity of the selected fill.
    ui.anim.discard_layers(ui.region,base)
    _wake_region(now+motion.DROP_TIME)
    if src==dst:return
    active=index(min(len(owner.layers)-1,max(0,owner.layer_index)))
    owner.layers.move(src,dst)
    owner.layer_index=active
    for attr in ("inspector","edit","image_move","picker"):
        setattr(ui,attr,path(getattr(ui,attr,None)))
    if base[0]=="mask":
        memory=getattr(ui,"picker_memory",{})
        oid=_object_id(settings,base[1])
        if memory.get(oid) is not None:memory[oid]=index(memory[oid])


def _drop_base(settings,key):
    hit,_=_find(*ui.mouse)
    if hit==("tab",0) and key[1]=="mask":return ("picture",)
    if hit==("tab",2) and key[1]=="picture" and 0<=settings.index<len(settings.items):
        return ("mask",settings.index)
    return None

def _finish_reorder(context,key,cancel):
    base=key[1:-1]
    settings=context.scene.crypto_color
    owner=_owner(settings,base)
    ui.layer_click=(None,0.)
    if not owner or len(owner.layers)!=ui.drag_count:return
    src,dst=ui.press_value,ui.drag_target
    if owner.layers[src].as_pointer()!=ui.drag_layer:return
    target=None if cancel else _drop_base(settings,key)
    if target:
        ui.row_springs={}
        receiver=_owner(settings,target)
        values=ops.gradient_values(owner.layers[src])
        muted=props.muted
        props.muted=True
        try:
            ops._set_gradient(receiver.layers.add(),values)
            receiver.layer_index=len(receiver.layers)-1
        finally:props.muted=muted
        ui.tab="picture" if target[0]=="picture" else "layers"
        ui.scroll=0
        if ui.tab=="picture":
            ui.open["gradients"]=True
            ui.reveal="gradients"
        _inspect(settings,target+("layer:%d"%receiver.layer_index,))
        grade.request(context.scene)
        _undo_step()
        return
    if cancel or not _inside(ui.box,*ui.mouse):dst=src
    _land_rows(settings,owner,base,src,dst)
    if src==dst:return
    grade.request(context.scene)
    _undo_step()

def _gradients(c, settings, key, base):
    owner=c.owner(base)
    u=c.u
    count=len(owner.layers)
    if base[0]=="mask":
        _gap(c,34)
        title=c.fit(owner.name,c.x1-c.x0-120*u,13)
        c.text(c.x0,c.y+7*u,title+" Effects",TEXT,13)
        k=("clearstack",)+base
        if count or owner.fill or owner.grad1.enabled or owner.grad2.enabled:
            c.text(c.x1,c.y+7*u,"Reset",_hover(c,k,MUTED,ERROR),right=True)
            c.hit(k,c.x1-60*u,c.y,64*u,32*u)

    if count:
        _gap(c,8 if base[0]=="mask" else 0)
        idx=min(max(owner.layer_index,0),count-1)
        for i,y,lifting in _stack_rows(c,base,count):
            g=owner.layers[i]
            path=base+("layer:%d"%i,)
            row=("selectlayer",)+path
            x,r=c.x0,c.x1
            k=(ui.region,"layer",path)
            selected=_ease(k,float(idx==i and not ui.clear_selection))
            bg=_hover(c,row,PANEL,HOVER)
            fill=tuple(a+(b-a)*selected for a,b in zip(bg,DETAIL_ROW))
            landing=getattr(ui,"landing",None)
            strength=1. if lifting else 0.
            if not lifting and landing and landing[:2]==(base,i):
                strength=ui.anim.landing(landing[2])
                if strength==0.:ui.landing=None
            if strength:
                c.shape(x-13*u,y-3*u,r-x+26*u,50*u,(*INK[:3],.20*strength),13*u)
                tint=tuple(a+(b-a)*strength for a,b in zip(fill,DETAIL_ROW if selected else PILL))
                c.shape(*_flex(c,row,x-12*u,y,r-x+24*u,48*u),tint,14*u,edge=(*MUTED[:3],.65*strength),edge_w=u)
            elif getattr(ui,"row_springs",None) and (base,i) in ui.row_springs:
                c.shape(*_flex(c,row,x-12*u,y,r-x+24*u,48*u),fill,14*u)
            else:_elastic(c,row,x-12*u,y,r-x+24*u,48*u,fill,14*u,hovered=c.hovered(row))
            c.hit(row,x-12*u,y,r-x+24*u,48*u,(y,52*u))
            # Grip, visibility, layer name, opacity and actions have separate bounds.
            _icon(c,"dragable",x+4*u,y+24*u,16)
            _eye(c,("visible",)+path,x+20*u,y+16*u,g.enabled)
            left=x+48*u
            field=r-96*u
            _color_thumb(c,row,g,field-32*u,y+12*u,24*u)
            c.text(left,y+28*u,c.fit(_layer_name(g),field-left-40*u),TEXT if g.enabled else MUTED)
            mode=("choice","mode")+path
            label=g.bl_rna.properties["mode"].enum_items[g.mode].name
            mw=min(field-left-5*u,_width(label,11*u)+26*u)
            if c.hovered(mode):
                c.shape(left-4*u,y+3*u,mw,20*u,TRACK,5*u)
            c.text(left,y+9*u,label,TEXT if c.hovered(mode) else MUTED,11)
            _chevron(c,mode,left+mw-14*u,y+13*u,16)
            c.hit(mode,left-4*u,y+2*u,mw,22*u)
            k=("amount",)+path
            box=_grip_box(c,k,field,y+8*u,64*u,32*u,capsule=True)
            _progress(c,box,_hover(c,k,FIELD,PILL),
                      TRACK if g.enabled else PILL,g.opacity*.01,min(box[2],box[3])/2)
            _percent_label(c,box,"%.0f%%"%g.opacity,12,TEXT if g.enabled else MUTED)
            c.hit(k,field,y+5*u,64*u,38*u,(field,64*u))
            more=("more",)+path
            mx,my=r-12*u,y+24*u
            strength=_ease((ui.region,"hot",more),float(c.hovered(more)))
            if strength:_elastic(c,more,mx-14*u,my-14*u,28*u,28*u,(*PILL_ON[:3],strength),8*u)
            _icon(c,"more",mx,my,24,key=more)
            c.hit(more,mx-16*u,my-17*u,32*u,34*u)
    if not count:
        _gap(c,60 if base[0]=="mask" else 24)
        c.text((c.x0+c.x1)/2,c.y+9*u,"Add a color, gradient or UV Texture" if base[0]=="mask" else "No global layers. Add a layer to begin.",MUTED,13,center=True)
    if base[0]!="mask":
        _gap(c,52)
        _add_button(c,base)
        _gap(c,16)
    if owner.grad1.enabled or owner.grad2.enabled:
        for _ in _section(c,key,"Legacy fills"):
            for n in (1,2):
                _gradient(c,settings,base,"grad%d"%n,n)


def _mask_detail(c, settings):
    if settings.index >= len(settings.items):
        return
    index=settings.index
    if not settings.items[index].marked:
        index=next((i for i,it in enumerate(settings.items) if it.marked),index)
    path=("mask",index)
    _slider(c,path,("feather","Edge Feather",0.,12.,"%.1f px"))
    _gap(c,19)
    _sliders(c,"mask_tune","Light & Color",path,LOCAL)
    _gap(c,10)


def _object_header(c,settings):
    return ui.tab in {"mask","layers"} and 0<=settings.index<len(settings.items)


def _header(c,settings,compact=False):
    u=c.u
    _gap(c,16)
    _pills(c,("tab",),("Global","Objects","Layers"),("picture","mask","layers").index(ui.tab),room=48*u)
    x=c.x1-36*u
    _elastic(c,("fold",),x,c.y,40*u,40*u,_hover(c,("fold",)),20*u)
    _icon(c,"subtract",x+20*u,c.y+20*u,20,1-c.fold)
    _icon(c,"add",x+20*u,c.y+20*u,20,c.fold)
    c.hit(("fold",),x,c.y,40*u,40*u)
    if compact:return
    c.squeeze=getattr(c,"fold",0.)
    obj=_object_header(c,settings)
    if ui.tab!="picture" and (not obj or ui.no_active):
        _gap(c,48)
        c.text(c.x0,c.y+17*u,"No active object" if obj and ui.no_active else "Object Settings")
        _gap(c,38)
        c.text(c.x0,c.y+14*u,"Preset",FAINT)
        c.shape(c.x0+104*u,c.y,220*u,38*u,PANEL,19*u,edge=PILL,edge_w=u)
        c.text(c.x0+118*u,c.y+14*u,"Select preset",FAINT)
        _icon(c,"arrow_down",c.x1-22*u,c.y+19*u,24,.45)
        return
    item=settings.items[settings.index] if obj else None
    _gap(c,48)
    multi=False
    title=item.name if obj else "Image Settings"
    c.text(c.x0,c.y+17*u,c.fit(title,210*u,14),TEXT,14)
    reset=("resetmask",) if obj else ("resetall",)
    if not multi:c.text(c.x1,c.y+17*u,("Reset Object" if ui.tab=="layers" else "Reset") if obj else "Reset All",_hover(c,reset,MUTED,ERROR),right=True)
    if not multi:c.hit(reset,c.x1-100*u,c.y,104*u,44*u)
    _gap(c,38)
    c.text(c.x0,c.y+14*u,"Preset",MUTED)
    name=item.recipe if obj else settings.look
    dirty=bool(name and not obj and _modified(settings))
    _field(c,c.x0+104*u,c.y,220*u,(name+("*" if dirty else "")) or "Select preset",("recipes",) if obj else ("looks",))


def _chevron(c,key,x,y,size):
    if c.dry:return
    opened=bool(ui.sheet and ui.sheet[0]==key)
    turn=_ease((ui.region,"turn",key),float(opened))
    _icon(c,"arrow_down",x,y,size,angle=-math.pi*turn)

def _field(c,x,y,w,label,key,rgb=None):
    u=c.u
    opened=bool(ui.sheet and ui.sheet[0]==key)
    fill=PILL if opened else _hover(c,key,PANEL,PILL)
    edge=PILL if opened else _hover(c,key,EDGE,TRACK)
    blend_mode=key[:2]==("choice","mode")
    closing=getattr(ui,"fading_sheet",None)
    transitioning=opened or bool(closing and closing[0]==key)
    if blend_mode:c.shape(x,y,w,38*u,fill,19*u,edge=edge,edge_w=u)
    else:_elastic(c,key,x,y,w,38*u,fill,19*u,profile=motion.Button.DROPDOWN,edge=edge,edge_w=u)
    if rgb is not None:
        box=_grip_box(c,("thumb",)+key,x+w-31*u,y+7*u,24*u,24*u,owner=key)
        c.shape(*box,(*rgb,1.),min(box[2:])/2,edge=(*TEXT[:3],.18),edge_w=1)
    pad=14*u
    c.text(x+pad,y+14*u,c.fit(label,w-pad-32*u),MUTED if label=="Select preset" or (ui.box and x<ui.box[0]) else TEXT)
    if rgb is None:_chevron(c,key,x+w-26*u,y+19*u,24 if blend_mode or transitioning else 24+.6*_lift(c,key)/u)
    c.hit(key,x,y,w,38*u)


def _content(c, settings, context):
    u=c.u
    _gap(c,0)
    if ui.tab=="layers":
        if not ui.no_active and 0<=settings.index<len(settings.items):
            _gradients(c,settings,"mask_gradients",("mask",settings.index))
        else:
            _title(c,"Select an object to edit layers")
    elif ui.tab == "picture":
        _picture_tab(c, settings, context)
    else:
        _mask_tab(c, settings, context)


def _switch(c, label, key, on):
    """The track and thumb share one elastic capture, with fixed input bounds."""
    u = c.u
    _gap(c, 28)
    c.text(c.x0, c.y + 8 * u, label, TEXT if on else MUTED)
    if c.dry:
        return
    drag=getattr(ui,"switch_drag",None)
    held=ui.press==key
    t = _ease((ui.region,"switch",key), drag[1] if held and drag else float(on))
    x, y = c.x1-34*u, c.y+5*u
    track = tuple(a+(b-a)*t for a,b in zip(TRACK, FILLED))
    hovered=c.hovered(key)
    hover=_ease((ui.region,"handle",key),float(hovered))
    pressure=ui.anim.capture(ui.region,key,held)
    impulse=_bubble(key)
    w,h,kw,kh=motion.switch_shape(u,hover,pressure,impulse)
    sx,sy,sw,sh=_flex(c,key,x+(34*u-w)/2,y+(18*u-h)/2,w,h,strength=.85,horizontal=True)
    c.shape(sx,sy,sw,sh,track,min(sw,sh)/2,edge=MUTED if hovered else None,edge_w=1 if hovered else 0)
    # Keep the white thumb inside the same stretched capsule, including at the ends.
    pad=3*u
    kw=min(kw,sw-2*pad)
    kh=min(kh,sh-2*pad)
    cx=sx+pad+kw/2+max(0.,sw-2*pad-kw)*t
    c.shape(cx-kw/2,sy+(sh-kh)/2,kw,kh,TEXT,min(kw,kh)/2)
    c.hit(key, c.x0, c.y, c.x1 - c.x0, 26 * u,(float(on),16*u))


def _switch_position(original, dx, travel):
    return max(0.,min(1.,original+dx/travel))


def _glow_color(c, settings):
    """The halo's colour: the swatch opens the full picker, the hex its dialog."""
    u = c.u
    _gap(c, 30)
    y = c.y
    c.text(c.x0, y + 9 * u, "Color", MUTED)
    _elastic(c,("glarepick",),c.x0+104*u,y+6*u,16*u,16*u,(*settings.glare_tint,1.),8*u,edge=(*TEXT[:3],.18),edge_w=1)
    c.hit(("glarepick",), c.x0 + 100 * u, y, 24 * u, 28 * u)
    _text_button(c,("glarehex",),c.x0+130*u,y+9*u,_hex(settings.glare_tint),TEXT if c.hovered(("glarehex",)) else MUTED)
    c.hit(("glarehex",), c.x0 + 126 * u, y, 62 * u, 28 * u)


def _signature(st):
    from . import presets
    node=grade.curve_node(st.id_data)
    return repr((presets._plain({k:getattr(st,k) for k in presets.LOOK_VALUES if k!="curves"}),
        grade._curve_points(node) if node else st.curves,ops.stack_values(st),
        ops.gradient_values(st.grad1),ops.gradient_values(st.grad2)))

def _remember(st):
    ui.preset_base=(st.id_data.as_pointer(),st.look,_signature(st))
    ui.preset_dirty=False

def _modified(st):
    if not ui.preset_base or ui.preset_base[:2]!=(st.id_data.as_pointer(),st.look):_remember(st)
    dirty=ui.preset_base[2]!=_signature(st)
    if dirty and not ui.preset_dirty:_feedback("G10")
    ui.preset_dirty=dirty
    return dirty

def _change_curve(scene,coords,x,y,begin=False,remove=False):
    node=grade.curve_node(scene)
    if not node:return False
    x0,y0,w,h,ch=coords
    px=min(1.,max(0.,(x-x0)/w))
    py=min(1.,max(0.,(y-y0)/h))
    if begin:
        ui.press_value=json.dumps(grade._curve_points(node))
        ui.curve_data=json.loads(ui.press_value)
        points=ui.curve_data[ch]
        dist=[math.hypot((p[0]-px)*w,(p[1]-py)*h) for p in points]
        i=dist.index(min(dist))
        near=dist[i]<=w*10/312
        if remove:
            if near and 0<i<len(points)-1:
                points.pop(i)
                grade.set_curve(scene,json.dumps(ui.curve_data))
                _undo_step()
            return False
        if not near and .003<px<.997:
            i=next((j for j,p in enumerate(points) if p[0]>=px),len(points)-1)
            if min(abs(p[0]-px) for p in points)>.002:
                points.insert(i,[px,py,"AUTO"])
            else:i=min(range(len(points)),key=lambda j:abs(points[j][0]-px))
        elif near:
            ui.curve_index=i
            return True
        ui.curve_index=i
    points=ui.curve_data[ch]
    i=ui.curve_index
    if i==0 or i==len(points)-1:px=points[i][0]
    else:px=max(points[i-1][0]+.001,min(points[i+1][0]-.001,px))
    points[i][:2]=[px,py]
    if drag_preview.adjust(scene,ui,curve=json.dumps(ui.curve_data)):
        return True
    if bpy.app.background or ui.press!=("graph",):
        grade.set_curve(scene,json.dumps(ui.curve_data))
    else:
        ui.curve_scene=scene.name
        _schedule(_curve_tick,.001)
    return True

def _curve_tick():
    pending=False
    for v in tuple(_views.values()):
        name=getattr(v,"curve_scene",None)
        if not name or not v.curve_data:continue
        if grade._compositing["running"] and not grade._free():
            pending=True
            continue
        v.curve_scene=None
        scene=bpy.data.scenes.get(name)
        if scene:
            grade.set_curve(scene,json.dumps(v.curve_data))
            grade.tree_of(scene).update_tag()
            _redraw()
    return .016 if pending else None


def _levels(c,st,scene):
    u=c.u
    _gap(c,44)
    c.text(c.x0,c.y+16*u,"Channel",MUTED)
    _field(c,c.x1-170*u,c.y+3*u,170*u,ui.channel,("channel",))
    _gap(c,137)
    if not c.dry:
        x,y,w,h=c.x0,c.y,320*u,124*u
        c.shape(x,y,w,h,FIELD,12*u)
        for i in (1,2,3):
            c.shape(x+w*i/4,y,1,h,PILL)
            c.shape(x,y+h*i/4,w,1,PILL)
        node=grade.curve_node(scene)
        channel={"RGB":3,"Red":0,"Green":1,"Blue":2}[ui.channel]
        curve=node.mapping.curves[channel] if node else None
        last=None
        ink=CHANNEL_INK[ui.channel]
        current=getattr(ui,'drag_preview',None)
        live=current.get('curve_draw') if current and current.get('adjustment')=='curves' else None
        for i in range(65):
            t=i/64
            v=live[channel][i] if live is not None else node.mapping.evaluate(curve,t) if node else t
            pt=(x+4*u+(w-8*u)*t,y+4*u+(h-8*u)*max(0,min(1,v)))
            if c.squeeze:pt=(pt[0],pt[1]+(c.anchor-pt[1])*c.squeeze)
            if last:_line(last,pt,(*ink[:3],c.alpha*(1-c.squeeze)),1.6*u)
            last=pt
        if curve:
            points=ui.curve_data[channel] if live is not None and ui.curve_data else [point.location for point in curve.points]
            for index,point in enumerate(points):
                a,b=point[:2]
                c.shape(*_flex(c,("graph",) if index==getattr(ui,"curve_index",-1) else (),x+(w-8*u)*a,y+(h-8*u)*b,8*u,8*u),TEXT,4*u)
        if curve:
            c.hit(("graph",),x,y,w,h,(x+4*u,y+4*u,w-8*u,h-8*u,channel))
    _gap(c,80)
    for i,(prop,label) in enumerate((("level_black","Black"),("level_middle","Midtone"),("level_white","White"))):
        x=c.x0+i*110*u
        k=("level",prop)
        c.text(x,c.y+52*u,label,MUTED,12)
        box=_flex(c,k,x,c.y+6*u,100*u,38*u)
        v=getattr(st,prop)
        if not c.dry:
            base=_hover(c,k,PANEL,PILL)
            amount=_unit(v,.1,5.,1.) if i==1 else v*.01
            _progress(c,box,base,_hover(c,k,TRACK,PILL_ON),
                      amount,19*u,edge=EDGE,edge_w=u)
        c.text(x+14*u,c.y+20*u,"%.2f"%v if i==1 else str(round(v*2.55)))
        c.hit(k,x,c.y+6*u,100*u,38*u)
    _gap(c,16)

class CCB_PreviewColor(bpy.types.PropertyGroup):
    color_a:bpy.props.FloatVectorProperty(size=3,subtype="COLOR_GAMMA",min=0,max=1,default=(.15,.17,.22))

class CCB_PreviewBG(bpy.types.PropertyGroup):
    enabled:bpy.props.BoolProperty(default=False)
    paint:bpy.props.EnumProperty(items=[("SOLID","Solid",""),("GRADIENT","Gradient",""),("IMAGE","Image","")])
    color_a:bpy.props.FloatVectorProperty(size=3,subtype="COLOR_GAMMA",min=0,max=1,default=(.75,.78,.85))
    offset:bpy.props.FloatVectorProperty(size=2,default=(0.,0.))
    second:bpy.props.PointerProperty(type=CCB_PreviewColor)
    color_b:bpy.props.FloatVectorProperty(size=3,subtype="COLOR_GAMMA",min=0,max=1,default=(.15,.17,.22))
    kind:bpy.props.EnumProperty(items=props.SAVED_SHAPES, options={"HIDDEN"})
    pos_a:bpy.props.FloatProperty(default=0,min=0,max=100)
    pos_b:bpy.props.FloatProperty(default=100,min=0,max=100)
    alpha_a:bpy.props.FloatProperty(default=100,min=0,max=100)
    alpha_b:bpy.props.FloatProperty(default=100,min=0,max=100)
    scale:bpy.props.FloatProperty(default=100,min=1,max=1000)
    stops:bpy.props.CollectionProperty(type=props.CCB_Stop)
    angle:bpy.props.FloatProperty(default=90,min=-180,max=180)
    image:bpy.props.PointerProperty(type=bpy.types.Image)

def _background_controls(c,context):
    bg=context.scene.ccb_preview
    u=c.u
    _switch(c,"Enable Override",("bg_enable",),bg.enabled)
    _gap(c,44)
    c.text(c.x0,c.y+16*u,"Type",MUTED)
    _field(c,c.x1-170*u,c.y+3*u,170*u,bg.paint.title(),("bg_type",))
    if bg.paint=="IMAGE":
        _gap(c,44)
        c.text(c.x0,c.y+16*u,"Image",MUTED)
        _field(c,c.x1-170*u,c.y+3*u,170*u,bg.image.name if bg.image else "Choose Image",("image","bg"))
        if ui.upload_error==("bg",):_warning(c,"Image unavailable","Choose another file.")
    elif bg.paint=="GRADIENT":
        _gradient(c,context.scene.crypto_color,(),"bg",0)
    else:
        for i in range(1):
            path=("bg",i)
            g=c.owner(path)
            _gap(c,44)
            c.text(c.x0,c.y+16*u,("Start","End")[i] if bg.paint=="GRADIENT" else "Color",MUTED)
            _field(c,c.x1-170*u,c.y+3*u,170*u,_hex(g.color_a),("solidpick",)+path,g.color_a)
            for _ in _reveal(c,path,ui.picker==path):_picker(c,g,path)

    _gap(c,32)
    c.text(c.x0,c.y+12*u,"Preview only · Transparent areas",MUTED,12)
    _gap(c,10)

def _bg_shader():
    if "bg_shader" in _gpu:return _gpu["bg_shader"]
    iface=gpu.types.GPUStageInterfaceInfo("cf_bg_iface")
    iface.smooth("VEC2","uv")
    info=gpu.types.GPUShaderCreateInfo()
    info.push_constant("VEC2","size")
    for name in ("rect","first","last","opts"):info.push_constant("VEC4",name)
    info.sampler(0,"FLOAT_2D","frontImage")
    info.sampler(1,"FLOAT_2D","backImage")
    info.sampler(2,"FLOAT_2D","dragImage")
    info.sampler(3,"FLOAT_2D","dragBase")
    info.push_constant("VEC4","dragRect")
    info.vertex_in(0,"VEC2","pos")
    info.vertex_out(iface)
    info.fragment_out(0,"VEC4","fragColor")
    info.vertex_source("""
void main(){
    uv=pos;
    gl_Position=vec4((rect.xy+pos*rect.zw)/size*2.-1.,0.,1.);
}""")
    info.fragment_source("""
void main(){
    vec4 src;
    if(first.a<.5)src=vec4(0.,0.,0.,texelFetch(frontImage,clamp(ivec2(uv*last.zw),ivec2(0),ivec2(last.zw)-1),0).r);
    else src=texture(frontImage,uv);
    if(src.a>=.99999)discard;
    // The drag surface already drew opaque pixels. At soft edges replace
    // only the foreground contribution; the background retains its own UVs.
    vec2 local = uv*last.zw - dragRect.xy;
    bool moving = all(greaterThanEqual(local,vec2(0.))) && all(lessThan(local,dragRect.zw));
    if(moving) {
        // Geometry edits cannot change alpha. Sample it from the original
        // full-frame texture so the opaque cutoff stays identical at edges.
        if(first.a<.5) src.rgb = texelFetch(dragImage,ivec2(local),0).rgb;
        else {
            // Keep the full-frame neighbours for bilinear samples at the crop boundary.
            vec2 st = local/dragRect.zw;
            src.rgb += texture(dragImage,st).rgb - texture(dragBase,st).rgb;
        }
    }
    float t=.5;
    vec3 bg=pow(first.rgb,vec3(2.2));
    float opacity=1.;
    if(opts.z<0.){
        vec2 d=(uv-last.xy)*last.zw;
        vec2 q=vec2(dot(d,opts.xy),dot(d,vec2(-opts.y,opts.x)))/max(.001,opts.w);
        t=.5+q.x;
        if(opts.z== -2.)t=length(q)*2.;
        if(opts.z== -3.)t=fract(atan(q.y,q.x)/6.2831853+1.);
        if(opts.z== -4.)t=(abs(q.x)+abs(q.y))*2.;
        vec4 paint=texture(backImage,vec2(clamp(t,0.,1.),.5));
        bg=pow(max(paint.rgb,vec3(0.)),vec3(2.2));
        opacity=paint.a;
    }
    if(opts.z>0.){
        float ratio=(rect.z/rect.w)/opts.z;
        vec2 st=(uv-.5)*vec2(min(1.,ratio),min(1.,1./ratio))+.5;
        bg=texture(backImage,st).rgb;
    }
    float a=clamp(src.a,0.,1.);
    if(first.a<.5){
        fragColor=vec4(bg*(1.-a),0.);
        if(moving && a>0.) fragColor += vec4(pow(max(src.rgb,vec3(0.)),vec3(2.2)),1.);
        return;
    }
    vec3 fg=pow(max(src.rgb/max(.00001,a),vec3(0.)),vec3(2.2));
    fragColor=vec4(mix(bg,fg,a),opacity);
}""")
    shader=gpu.shader.create_from_info(info)
    _gpu["bg_shader"]=shader
    _gpu["bg_quad"]=batch_for_shader(shader,"TRIS",{"pos":((0,0),(1,0),(1,1),(0,0),(1,1),(0,1))})
    return shader

def _draw_background(c,context,preview):
    scene=context.scene
    bg=scene.ccb_preview
    if not bg.enabled or not grade.is_on(scene):return
    if context.space_data.display_channels!="COLOR_ALPHA":return
    im=context.space_data.image
    if not im or im.type!="COMPOSITING":return
    _composite_bg(c,context,bg,im,preview)

def _composite_bg(c,context,bg,im,preview):
    scene=context.scene
    identity=(scene.as_pointer(),im.as_pointer())
    stamp=_gpu.get("bg_stamp")
    front=_gpu.get("bg_front") if stamp and stamp[:2]==identity else None
    state=grade._compositing
    # Never retire the previous upload while the Viewer is being rewritten.
    # Avoid locking the Viewer (including .size/.has_data) on UI-only frames.
    revision=(state["finished"],ops.read_count)
    same=stamp and stamp[:2]==identity and stamp[-1]==revision[-1]
    static=(im.type=="COMPOSITING" and not grade._glowing(scene.crypto_color)
            and (bg.paint!="GRADIENT" or all(point[3]>=.99999 for point in grade.gradient_points(bg))))
    cached=(_gpu.get("bg_plan") or ("",))[0]=="matte"
    update=not same or cached!=static or (not static and stamp[-2:]!=revision)
    if update and not state["running"] and not bpy.app.is_job_running("RENDER"):
        if im.has_data:
            w,h=im.size
            pending=(*identity,w,h,*revision)
            try:
                if not w or not h:raise BufferError
                cache=_gpu.get("bg_buffer")
                if not cache or cache[1].size!=4*w*h:
                    buf=gpu.types.Buffer("FLOAT",w*h*4)
                    pixels=np.frombuffer(buf,dtype=np.float32)
                    if pixels.nbytes<=64*1024**2:_gpu["bg_buffer"]=(buf,pixels)
                    else:_gpu.pop("bg_buffer",None)
                else:buf,pixels=cache
                im.pixels.foreach_get(pixels)
                if not state["running"] and pending[-2]==state["finished"]:
                    if static:
                        # Blender grades the foreground. With unchanged render alpha,
                        # draw only the background contribution in the overlay.
                        alpha=np.ascontiguousarray(pixels[3::4])
                        candidate=gpu.types.GPUTexture((w,h),format="R32F",data=gpu.types.Buffer("FLOAT",alpha.size,alpha))
                        _gpu.pop("bg_buffer",None)
                    else:
                        candidate=gpu.types.GPUTexture((w,h),format="RGBA32F",data=buf)
                    _gpu.update(bg_front=candidate,bg_stamp=pending,bg_plan=("matte",None) if static else None)
                    front=candidate
            except (RuntimeError,ValueError,BufferError,TypeError):
                # A resize can race with the upload. Keep the last complete
                # frame visible, and reacquire dimensions on the next draw.
                if stamp:
                    _gpu["bg_stamp"]=(*stamp[:4],-1,-1)
                    if stamp[-1]!=-1:_wake_region(ui.anim.now()+.03)
    if front is None:return
    back=front
    aspect=0.
    if bg.paint=="IMAGE":
        if not bg.image or not all(bg.image.size):return
        try:back=gpu.texture.from_image(bg.image)
        except RuntimeError:return
        aspect=bg.image.size[0]/bg.image.size[1]
    elif bg.paint=="GRADIENT":
        points=grade.gradient_points(bg)
        if _gpu.get("bg_points")!=points:
            lut=np.empty((1024,4),np.float32)
            x=np.linspace(0,1,len(lut))
            positions=[p[1] for p in points]
            for i,channel in enumerate(zip(*[(*p[2],p[3]) for p in points])):
                lut[:,i]=np.interp(x,positions,channel)
            _gpu["bg_lut"]=gpu.types.GPUTexture((1024,1),format="RGBA16F",data=gpu.types.Buffer("FLOAT",lut.size,lut.ravel()))
            _gpu["bg_points"]=points
        back=_gpu["bg_lut"]
        aspect=-1.-("LINEAR","RADIAL","ANGULAR","DIAMOND").index(bg.kind)
    x,y,r,t=_frame_on_screen(context)
    if r<=x or t<=y:return
    sh=_bg_shader()
    sh.bind()
    sh.uniform_float("size",(c.width,c.height))
    plan=_gpu.get("bg_plan")
    # View2D exposes texel coordinates; Image Engine samples screen centres.
    if plan and plan[0]=="matte":
        x0,y0=x+.5,y+.5
        sh.uniform_float("rect",(x0,y0,r-x,t-y))
    else:sh.uniform_float("rect",(x,y,r-x,t-y))
    matte=plan and plan[0]=="matte"
    sh.uniform_float("first",(*bg.color_a,0. if matte else 1.))
    w,h=_gpu["bg_stamp"][2:4]
    cx,cy,cs,sn,length,_=grade.gradient_line(bg,(0.,0.,1.,1.),(w,h))
    sh.uniform_float("last",(cx/w,cy/h,w,h))
    sh.uniform_float("opts",(cs,sn,aspect,length))
    sh.uniform_sampler("frontImage",front)
    sh.uniform_sampler("backImage",back)
    if preview and preview["size"] == (w,h):
        texture = preview["output"]
        sh.uniform_float("dragRect", (*preview["offset"], texture.width, texture.height))
        sh.uniform_sampler("dragImage", texture)
        sh.uniform_sampler("dragBase", preview["base_tex"])
    else:
        sh.uniform_float("dragRect", (0.,0.,0.,0.))
        sh.uniform_sampler("dragImage", front)
        sh.uniform_sampler("dragBase", front)
    gpu.state.blend_set("NONE" if matte else "ALPHA")
    _gpu["bg_quad"].draw(sh)
    gpu.state.blend_set("ALPHA")

def _picture_tab(c, settings, context):
    u = c.u
    path = ("picture",)
    _sliders(c,"light","Light & Color",path,PRIMARY)
    _gap(c,16*c.ranges["light"][0])
    for _ in _section(c,"gradients","Global Layers",reset=bool(settings.layers or settings.grad1.enabled or settings.grad2.enabled)):
        _gradients(c,settings,"legacy",path)
    curve = grade.curve_node(context.scene)
    bent = curve is not None and not grade.curve_is_flat(curve)
    for _ in _section(c, "levels", "Curves & Levels", reset=bent or _is_set(settings, SECTION_SLIDERS["levels"])):
        _levels(c,settings,context.scene)
        for spec in LEVEL_ADJUSTMENTS:_slider(c,path,spec)
        _gap(c,12)
    for _ in _section(c,"effects","Effects",reset=ui.clip or _changed(settings,FX_FIELDS)):
        for spec in VIGNETTE_SLIDERS:_slider(c,path,spec)
        _slider(c,path,("grain","Grain",0.,100.,"%.1f"))
        _gap(c,10)
        _switch(c,"Bloom",("glare",),settings.glare)
        for _ in _reveal(c,"glow_body",settings.glare):
            for spec in GLARE_SLIDERS:_slider(c,path,spec)
            _glow_color(c,settings)
        _switch(c,"Show Clipping",("clip",),ui.clip)
        _gap(c,16)
    bg=context.scene.ccb_preview
    for _ in _section(c,"background","BG Override",reset=bool(bg.image or bg.stops or _changed(bg,BG_FIELDS))):
        _background_controls(c,context)
    scale=_scale_percent(context)
    magnet=_compare_magnet(context)
    for _ in _section(c,"settings","Advanced Settings",reset=not magnet or scale!=DEFAULT_SCALE or _changed(settings,CONFIG_FIELDS)):
        _gap(c,44)
        c.text(c.x0,c.y+16*u,"Interface Scale",MUTED)
        _field(c,c.x1-170*u,c.y+3*u,170*u,f"{scale}%",("interface_scale",))
        _gap(c,8)
        _switch(c,"Compare Grip Magnet",("compare_magnet",),magnet)
        _gap(c,44)
        c.text(c.x0,c.y+16*u,"Working Space",MUTED)
        c.text(c.x1,c.y+16*u,"Scene Linear",TEXT,right=True)
        _gap(c,44)
        c.text(c.x0,c.y+16*u,"Preview",MUTED)
        _field(c,c.x1-170*u,c.y+3*u,170*u,"Original" if settings.compare else "Live",("preview",))
        _divider(c)
        for title,prop in (("View Transform","grade_view"),("Cryptomatte","layer")):
            _gap(c,44)
            c.text(c.x0,c.y+16*u,title,MUTED)
            enum=settings.bl_rna.properties[prop].enum_items
            _field(c,c.x1-170*u,c.y+3*u,170*u,enum[getattr(settings,prop)].name,("view",) if prop=="grade_view" else ("matte_type",))
        _gap(c,6)
        _slider(c,path,("opacity","Fill Opacity",0.,100.,"%.0f%%"))
        _gap(c,44)
        c.text(c.x0,c.y+16*u,"Minimum Area",MUTED)
        _elastic(c,("area_px",),c.x1-170*u,c.y+3*u,170*u,38*u,_hover(c,("area_px",),PANEL,PILL),19*u,edge=EDGE,edge_w=u)
        c.text(c.x1-156*u,c.y+16*u,str(settings.min_pixels)+" px")
        c.hit(("area_px",),c.x1-170*u,c.y,170*u,44*u)
        _gap(c,32)
        c.text(c.x0,c.y+7*u,"Output Directory",MUTED)
        c.text(c.x1,c.y+7*u,"Browse…",_hover(c,("browse_dir",),MUTED,TEXT),12,right=True)
        c.hit(("browse_dir",),c.x1-88*u,c.y,88*u,32*u)
        _gap(c,42)
        c.shape(c.x0,c.y,320*u,38*u,_hover(c,("dir_text",),PANEL,PILL),12*u,edge=EDGE,edge_w=u)
        c.text(c.x0+12*u,c.y+14*u,c.fit(settings.out_dir,296*u,13),TEXT,13)
        c.hit(("dir_text",),c.x0,c.y,320*u,38*u)
        _gap(c,42)
        _button(c,c.x0,320*u,c.y,"Open Folder",("open_dir",))
        _gap(c,16)


def _marked(st):
    return [it for it in st.items if it.marked]

def _draft(st):
    key=(st.id_data.as_pointer(),tuple(it.name for it in st.items if it.marked))
    if not ui.pending or ui.pending[0]!=key:ui.pending=(key,{})
    return ui.pending[1]

def _mixed(st,prop):
    if prop not in TUNE_FIELDS:return False
    values={round(getattr(it,prop),5) for it in st.items if it.marked}
    return len(values)>1

def _mixed_group(st):
    return any(_mixed(st,k) for k in TUNE_FIELDS)

class _RowDrag:
    """A fixed anchor and a moving endpoint, scoped to one visible list."""
    def __init__(self,settings,key):
        self.anchor=key
        self.bounds={}
        self.original={}
        self.active=set()
        for k,_,bottom,_,height,data in ui.hits:
            if k[:-1]!=key[:-1] or (k[0]!="mark" and data!="mute_row"):
                continue
            item=self.target(settings,k)
            if item is None:continue
            self.bounds[k]=(bottom,bottom+height)
            self.original[k]=(item.as_pointer(),item.marked if k[0]=="mark" else item.enabled)
        self.value=key in self.original and not self.original[key][1]

    @staticmethod
    def target(settings,key):
        if key[0]=="visible":return _owner(settings,key[1:])
        return settings.items[key[1]] if key[1]<len(settings.items) else None

    def move(self,settings,y):
        if self.anchor not in self.bounds:return
        bottom,top=self.bounds[self.anchor]
        origin=(bottom+top)/2
        low,high=sorted((origin,y))
        active={k for k,(a,b) in self.bounds.items() if low<=b and high>=a}
        self.apply(settings,active)

    def apply(self,settings,active):
        if self.anchor[0]!="mark" and self.active!=active:
            # One composite request per range change, even on a large mouse jump.
            changed=False
            muted=props.muted
            props.muted=True
            try:
                for k in self.active^active:
                    item=self.target(settings,k)
                    pointer,old=self.original[k]
                    if item is None or item.as_pointer()!=pointer:continue
                    value=self.value if k in active else old
                    if item.enabled!=value:
                        item.enabled=value
                        changed=True
            finally:props.muted=muted
            if changed and not muted:grade.request(settings.id_data)
        self.active=active

    def finish(self,context,cancel):
        settings=context.scene.crypto_color
        if cancel or not self.active:
            self.apply(settings,set())
            return
        if self.anchor[0]=="mark":
            _commit_marks(settings,[k[1] for k in self.active],self.value,self.anchor[1])
        else:
            if self.anchor[0]=="eye":props._live_update(settings,context)
            _undo_step()


def _object_input_valid(context,key):
    if ui.press_version!=ops.mask_map_version or ops.rendering():return False
    scene=context.scene
    if key[0]=="pick" or (ops.has_render(scene)):
        return ops.owners_of(scene) is not None
    return True


def _commit_marks(settings,indices,value,first):
    for i in indices:
        if settings.items[i].marked!=value:
            settings.items[i].marked=value
    ui.pending=None
    ui.pending_applied=False
    if ui.no_active and value:
        _select_mask(settings,first)
        ui.no_active=False


def _mask_tab(c, settings, context):
    u = c.u
    available=getattr(grade.view_layer(context.scene,context.view_layer),PASS_PROPS[settings.layer])
    # Pass switches configure the next render. Already loaded items stay editable.
    n=len(settings.items)
    _gap(c,6)
    _gap(c,28)
    if not c.dry:
        x=c.x0
        if n:
            key=("mark_all",)
            _checkbox(c,key,x+9*u,c.y+14*u,_mark_state(settings.items))
            c.hit(key,x-6*u,c.y,32*u,28*u)
            x+=30*u
        c.text(x,c.y+8*u,"Scene Objects")
        c.text(x+_width("Scene Objects",14*u)+7*u,c.y+8*u,str(n),FAINT)
    if n:
        _gap(c,8)
        _mask_list(c,settings)
        _gap(c,9)
        if ui.no_active or not 0<=settings.index<n:
            _gap(c,35)
            c.text(c.x0,c.y+13*u,"Select a scene object to edit its settings.",MUTED,13)
        else:_mask_detail(c,settings)
        _gap(c,4)
    else:
        empty=not any(ob.type not in {"CAMERA","LIGHT","EMPTY"} for ob in context.scene.objects)
        _gap(c,92)
        if not empty and not available:_elastic(c,("passes",),c.x0-4*u,c.y,328*u,84*u,PILL,16*u)
        else:c.shape(c.x0-4*u,c.y,328*u,84*u,PILL,16*u)
        _badge(c,"info",c.x0+28*u,c.y+42*u,40*u)
        c.text(c.x0+60*u,c.y+48*u,"No objects in the scene" if empty else "No Cryptomatte data")
        hint="Add an object in Blender to get started." if empty else ("Waiting for render data." if available else "Click to enable render passes.")
        c.text(c.x0+60*u,c.y+26*u,c.fit(hint,254*u,13),MUTED,13)
        if not empty:
            if not available:c.hit(("passes",),c.x0,c.y,320*u,84*u)


def _add_button(c,base):
    u=c.u
    action=("addlayer",)+base
    x=c.px+16*u
    _elastic(c,action,x,c.y,328*u,40*u,_hover(c,action),20*u,getattr(c,"add_wave",0.))
    _icon(c,"add",x+123*u,c.y+20*u,16+2*_lift(c,action)/u)
    c.text(x+174*u,c.y+15*u,"Add Effect" if base[0]=="mask" else "Add Layer",TEXT,center=True)
    c.hit(action,x,c.y,328*u,40*u)

def _copy_shimmer(now):
    start = getattr(ui, "copy_start", None)
    if start is None:
        return (0., 0.)
    pose=motion.copy_shimmer(now,start,getattr(ui,"copy_end",None))
    if pose is None:
        ui.copy_start=None
        return (0.,0.)
    _wake_region(now + motion.WAKE_INTERVAL)
    return pose


def _finish_action(view, action):
    if action:
        view.pending_actions.discard(action)
        if action == "copy_image":
            view.copy_end = view.anim.now()


def _prepare_footer(c, settings):
    c.add=ui.tab=="layers" and not ui.no_active and 0<=settings.index<len(settings.items)
    c.apply=ui.tab=="mask" and 0<=settings.index<len(settings.items) and not ui.no_active
    # A disappearing Add Effect must never become Apply on the next tab.
    c.action_key=(ui.region,"action",ui.tab)
    target=float(c.add or c.apply)
    if getattr(ui,"footer_tab",None)!=ui.tab:
        ui.footer_tab=ui.tab
        ui.anim.snap(c.action_key,target)
    c.progress=_ease(c.action_key,target)
    c.wave=_pulse(c.action_key)
    c.add_wave=c.wave if c.add else 0.


def _footer(c, settings):
    u=c.u
    x=c.px+16*u
    amount=max(0.,c.progress)
    if amount>0:
        c.y-=56*u*amount
        if not c.dry and (c.add or ui.tab=="mask"):
            c.alpha=min(1.,amount)
            bottom=c.y
            c.y=bottom+16*u
            c.shape(c.px,c.y+24*u,360*u,40*u,PANEL,dash=-3)
            if c.add:
                _add_button(c,("mask",settings.index))
            else:
                for i,label in enumerate(("Copy Adjustments","Paste Adjustments")):
                    k=("paste_adj" if i else "copy_adj",)
                    enabled=c.apply and (not i or bool(getattr(ui,"adjustments",None)))
                    bx=x+167*i*u
                    _elastic(c,k,bx,c.y,161*u,40*u,_hover(c,k,FILLED if i else PILL,ACCENT_HOT if i else ROW) if enabled else PILL,20*u,c.wave)
                    c.text(bx+80.5*u,c.y+15*u,label,TEXT if enabled else FAINT,14,center=True)
                    if enabled:c.hit(k,bx,c.y,161*u,40*u)
            c.y=bottom
            c.alpha=1.
    _gap(c,4)
    h=108*u
    c.shape(c.px,c.y-h,c.pw,h,PANEL,32*u)
    _gap(c,56)
    w=316*u/3
    for i,(label,key) in enumerate((("Compare","compare"),("Copy","copy_image"),("Save","save"))):
        a=x+i*(w+6*u)
        on=i==0 and (ui.wipe is not None or settings.compare)
        fill=_hover(c,(key,),TEXT,TEXT_DOWN) if i==2 else _hover(c,(key,),FILLED if on else PILL)
        shimmer = _copy_shimmer(ui.anim.now()) if i == 1 and not c.dry else (0.,0.)
        _elastic(c,(key,),a,c.y,w,40*u,fill,20*u,shimmer=shimmer)
        c.text(a+w/2,c.y+15*u,label,ON_WHITE if i==2 else TEXT,12,center=True)
        c.hit((key,),a,c.y,w,40*u)
    _gap(c,36)
    key=("tophotoshop",)
    c.text(x+82*u,c.y+10*u,"Send to Photoshop",_hover(c,key,MUTED,TEXT),12,center=True)
    c.hit(key,x,c.y,164*u,35*u)
    c.text(x+246*u,c.y+10*u,"Open Folder",_hover(c,("open_dir",),MUTED,TEXT),12,center=True)
    c.hit(("open_dir",),x+164*u,c.y,164*u,35*u)
    _gap(c,16)

def _notices(context):
    """The same editor-wide messages apply to every tab and both panel sizes."""
    scene=context.scene
    settings=scene.crypto_color
    status=settings.status
    if ops.reading==scene.name:
        yield "Extracting masks…","",False,None,None
        return
    if ops.rendering():
        return
    missing=ops.missing_passes(context)
    if missing:
        yield "Missing render passes"," · ".join(missing),False,"passes",None
    elif status.startswith(("Render missing ","Enable the «","Missing «")):
        name=settings.layer.removeprefix("Crypto")
        enabled=getattr(grade.view_layer(scene,context.view_layer),PASS_PROPS[settings.layer])
        detail=name+" enabled. Press F12 to refresh." if enabled else "Enable "+name+" and press F12."
        yield "Cryptomatte missing from render",detail,True,None,None
    elif status and "F12" not in status and all(status!=m[0] for m in getattr(ui,"feedback",())):
        yield status,"",True,None,None
    if version:=updates.offer(context):
        yield "Update available","CryptoFiner "+version,False,"install_update",version
    if not missing and ("F12" in status or ops.no_render(scene)):
        yield ops.NO_RENDER,"",False,"render_now",None


def _notice_slots(messages,now):
    """New rows push older ones down. A closing row never accepts clicks."""
    if bpy.app.background:
        for msg in messages:yield msg,1.,True
        return
    yield from ui.anim.notice_slots(messages,now,_PASS_NAMES)


_PASS_NAMES=tuple(kind[6:] for kind in PASS_PROPS)+("UV",)


def _pass_line(c,detail,now,limit):
    # Allocate each label its own sliding, clipped slot even on rapid reversals.
    u=c.u
    x=c.x0
    right=x+min(limit,c.pw-168*u)
    y=c.y+15*u
    ink=NOTICE_DETAIL
    if ui.anim.pass_weights is None:
        c.text(x,y,c.fit(detail,limit,12),ink,12)
        return
    prior=0.
    gap=_width(" · ",12*u)
    for name,p in zip(_PASS_NAMES,ui.anim.pass_frame(detail,now)):
        if p<=0.:continue
        sep=prior*p
        if sep>.5 and x+gap<=right:
            c.text(x+gap*sep/2,y,"·",(*ink[:3],motion.smooth_unit(2*sep-1)),12,center=True)
        x+=gap*sep
        width=_width(name,12*u)*p
        if width>u and x<right:
            blf.clipping(0,x,c.y,min(right,x+width),c.y+32*u)
            blf.enable(0,blf.CLIPPING)
            try:
                c.text(x-6*u*(1.-p),y-3*u*(1.-p),name,(*ink[:3],motion.smooth_unit(p)),12)
            finally:blf.disable(0,blf.CLIPPING)
        x+=width
        prior=max(prior,p)


def _badge(c,glyph,x,y,d,bright=False,opacity=1.,scale=1.,squash=0.):
    c.shape(x-d/2,y-d/2,d,d,(*TEXT[:3],.075+.060*bright),d/2)
    _icon(c,glyph,x,y,.56*d*scale/c.u,alpha=opacity,squash=squash,ink=TEXT)


def _notice(c,context):
    u=c.u
    x=EDITOR_MARGIN*u
    top=c.height-EDITOR_MARGIN*u
    ui.notice_boxes=[]
    messages=[*getattr(ui,"feedback",()),*_notices(context)]
    w=min(WIDTH*u,c.width-2*x)
    h=64*u
    now=ui.anim.now() if not bpy.app.background else time.perf_counter()
    for msg,p,live in _notice_slots(messages,now):
        span,diameter,bend=motion.notice_pose(p,w,h)
        row_top=top-bend
        top=row_top-diameter-4*u*p
        if p<motion.NOTICE_VISIBLE:continue
        scale,squash=motion.notice_rebound(p)
        badge=diameter*.625  # 40 in a 64-unit notice, concentric with the end cap.
        scale*=1.2  # Preserve the glyph size as the backing shrinks.
        message,detail,error,offer,version=msg
        dismissible=offer=="install_update"
        bright=bool(offer and offer!="render_now")
        glyph="error" if error else "info"
        if not offer and not error and (version in {"A03","A05","A07"} or "copied" in message.lower()):
            glyph="check"
        elif offer=="render_now":glyph="render"
        elif dismissible:glyph="download"
        rect=(x,row_top-diameter,span,diameter)
        ui.notice_boxes.append(rect)
        c.alpha=motion.smooth_unit(p/.30)
        c.shape(*rect,ALERT if bright else PANEL,diameter/2)
        cy=row_top-diameter/2
        # The badge stays circular. Fade the labels in at their native font size.
        reserved=(226 if dismissible else 168 if offer else 88)*u
        if p<=.60 or span<=reserved:
            _badge(c,glyph,x+diameter/2,cy,badge,bright,1.,scale,squash)
            c.alpha=1.
            continue
        c.px,c.pw=x,span
        c.x0,c.x1=x+68*u,x+span-12*u
        c.y=cy-h/2
        surface_alpha=motion.smooth_unit((p-.60)/.40)
        c.alpha=surface_alpha
        limit=w-reserved
        ink=TEXT if bright else ERROR if error else TEXT
        # Reveal a fixed string so the ellipsis never changes during the spring.
        if span<w:
            blf.clipping(0,c.x0,c.y,c.x0+max(0.,span-reserved),c.y+h)
            blf.enable(0,blf.CLIPPING)
        try:
            c.text(c.x0,c.y+(36 if detail else 27)*u,c.fit(message,limit,13),ink,13)
            if offer=="passes":_pass_line(c,detail,now,limit)
            elif detail:c.text(c.x0,c.y+15*u,c.fit(detail,limit,12),NOTICE_DETAIL if bright else MUTED,12)
        finally:
            if span<w:blf.disable(0,blf.CLIPPING)
        if offer:
            key=(offer,version) if dismissible else (offer,)
            bx=c.x1-80*u
            by=c.y+12*u
            label={"render_now":"Render","install_update":"Update"}.get(offer,"Enable")
            if bright:
                fill,fg=_hover(c,key,TEXT,TEXT_DOWN),ON_WHITE
            else:
                fill,fg=_hover(c,key,PILL,FILLED),TEXT
            _elastic(c,key,bx,by,80*u,40*u,fill,20*u)
            c.text(bx+40*u,by+15*u,label,fg,12,center=True)
            if live and surface_alpha>.5:c.hit(key,bx,by,80*u,40*u)
            if dismissible:
                dismiss=("dismiss_version",version)
                left=bx-62*u
                shade=_hover(c,dismiss,(*INK[:3],.16),(*INK[:3],.29))
                _elastic(c,dismiss,left,by,56*u,40*u,shade,20*u)
                c.text(left+28*u,by+15*u,"Skip",TEXT,12,center=True)
                if live and c.alpha>.5:c.hit(dismiss,left,by,56*u,40*u)
        c.alpha=1.
        _badge(c,glyph,x+diameter/2,cy,badge,bright,1.,scale,squash)


def _bg_editable(settings):
    bg=settings.id_data.ccb_preview
    return (ui.tab=="picture" and ui.open.get("background")
            and bg.enabled and bg.paint=="GRADIENT" and not ui.folded and not ui.inspector)

def _edited(settings):
    """The gradient to put handles on, if it can be seen now."""
    path = ui.edit
    if path and path[0]=="bg":
        bg=settings.id_data.ccb_preview
        return bg if _bg_editable(settings) else None
    if path is None:
        return None
    if path[0] == "mask" and path[1] != settings.index:
        return None
    if isinstance(path[-1],str) and path[-1].startswith("layer:"):
        g=_owner(settings,path)
        return g if ((path[0]=="mask" and (ui.inspector==path or ui.tab=="layers")) or (ui.tab=="picture" and path[0]=="picture" and ui.open["gradients"])) and g and g.enabled and g.paint=="GRADIENT" else None
    if path[-1] == "ramp":
        if ui.tab == "mask" and path[1] < len(settings.items) and settings.items[path[1]].fill_type == "GRADIENT":
            return _owner(settings, path)
        return None
    if ui.tab != "layers" or not ui.open["gradients" if path[0] == "picture" else "mask_gradients"]:
        return None
    gradient = _owner(settings, path)
    return gradient if gradient is not None and gradient.enabled else None


def _box(settings, path):
    return (0.0, 0.0, 1.0, 1.0) if path[0] in ("picture","bg") else tuple(settings.items[path[1]].bbox)


def _frame_size(context):
    if ui.edit==("bg",):
        im=getattr(context.space_data,"image",None)
        if im and all(im.size):return tuple(im.size)
    render = context.scene.render
    return render.resolution_x, render.resolution_y


def _line_points(context, settings, gradient):
    """Start, end and middle of the gradient line in frame pixels. A radial one
    starts in its centre."""
    x, y, cos, sin, length, _ = grade.gradient_line(gradient, _box(settings, ui.edit), _frame_size(context))
    half = length / 2
    end = (x + cos * half, y + sin * half)
    if gradient.kind == "RADIAL":
        return (x, y), end, ((x + end[0]) / 2, (y + end[1]) / 2)
    if gradient.kind != "LINEAR":
        return (x, y), end, None
    return (x - cos * half, y - sin * half), end, (x, y)


def _to_region(context, point):
    width, height = _frame_size(context)
    x,y,r,t=_frame_on_screen(context)
    return x+(r-x)*point[0]/width,y+(t-y)*point[1]/height


def _from_region(context, x, y):
    width, height = _frame_size(context)
    u, v = context.region.view2d.region_to_view(x, y)
    return u * width, v * height


def _line(a, b, color, width):
    shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
    batch = batch_for_shader(shader, "LINES", {"pos": ((*a, 0.0), (*b, 0.0))})
    shader.bind()
    shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
    shader.uniform_float("lineWidth", width)
    shader.uniform_float("color", color)
    batch.draw(shader)


def _dot(c, key, x, y, rgb, r):
    """A point on the line: a colour in a white ring, with a shadow."""
    u = c.u
    bx,by,w,h=_grip_box(c,key,x-r,y-r,2*r,2*r)
    radius=min(w,h)/2
    c.shape(bx,by-u,w,h,(*INK[:3],.5),radius,soft=4*u)
    c.shape(bx,by,w,h,TEXT,radius)
    rim=min(2.5*u,radius*.5)
    c.shape(bx+rim,by+rim,w-2*rim,h-2*rim,(*rgb,1.),radius-rim)
    c.hit(key, x - r - 3 * u, y - r - 3 * u, r * 2 + 6 * u, r * 2 + 6 * u)


def _draw_handles(c, context, settings):
    gradient = _edited(settings)
    if gradient is None:
        return
    u = c.u
    start, end, middle = _line_points(context, settings, gradient)
    a, b = _to_region(context, start), _to_region(context, end)
    ui.line = (a, b)
    gpu.state.blend_set("ALPHA")
    _line(a, b, (*INK[:3],.45), 3.0 * u)
    _line(a, b, (*TEXT[:3],.9), 1.5 * u)
    chosen = _chosen(gradient)
    if middle:
        x, y = _to_region(context, middle)
        r = (6 if ui.press == ("hmiddle",) or ui.hover == ("hmiddle",) else 4.5) * u
        c.shape(*_flex(c,("hmiddle",),x-r,y-r,2*r,2*r), TEXT, r, edge=(*INK[:3], 0.4), edge_w=1)
        c.hit(("hmiddle",), x - 9 * u, y - 9 * u, 18 * u, 18 * u)
    for key, (x, y), rgb, which in (("hstart", a, gradient.color_a, "color_a"), ("hend", b, gradient.color_b, "color_b")):
        _dot(c, (key,), x, y, rgb, (10 if chosen == which else 8.5) * u)
    for which, place, rgb, _alpha in grade.gradient_points(gradient):
        if not isinstance(which,int): continue
        key = ("hstop", which)
        _dot(c, key, a[0] + (b[0] - a[0]) * place, a[1] + (b[1] - a[1]) * place, rgb,
             (9 if chosen == which else 7.5) * u)
    if ui.hover == ("hline",) and len(gradient.stops) < grade.MAX_STOPS:  # where a click would put a point
        x, y = a[0] + (b[0] - a[0]) * ui.line_t, a[1] + (b[1] - a[1]) * ui.line_t
        r = 5 * u
        c.shape(x - r, y - r, r * 2, r * 2, (*grade.color_at(gradient, ui.line_t)[0], 1.0), r, edge=TEXT, edge_w=1.5)


def _uv_basis(uv,owners,owner,fx,fy):
    """Local screen-to-UV derivative. Both arrays have bottom-up rows."""
    if uv is None:return None
    h,w=uv.shape[:2]
    x,y=round(fx*w-.5),round(fy*h-.5)
    if not (0<=x<w and 0<=y<h):return None
    if owner and (owners is None or owners[y,x]!=owner):return None
    if owners is not None:owner=owners[y,x]
    ys=slice(max(0,y-4),min(y+5,h))
    xs=slice(max(0,x-4),min(x+5,w))
    patch=uv[ys,xs].astype(np.float64)
    valid=np.isfinite(patch).all(axis=2)
    if owners is not None:valid &= owners[ys,xs]==owner
    # Reject discontinuities between UV islands and background pixels.
    valid &= np.max(np.abs(patch-uv[y,x]),axis=2)<.15
    axes=[]
    for axis,scale in ((1,w),(0,h)):
        good=(valid[:,1:] & valid[:,:-1]) if axis else (valid[1:] & valid[:-1])
        if good.sum()<3:return None
        axes.append(np.median(np.diff(patch,axis=axis)[good],axis=0)*scale)
    matrix=np.array(axes).T
    if not np.isfinite(matrix).all() or abs(np.linalg.det(matrix))<1e-6 or np.linalg.cond(matrix)>60:return None
    return matrix

def _uv_frame(context,settings,path,point=None):
    """Anchor to the texture center, independent of mouse-down and polygon choice."""
    g=_owner(settings,path)
    l,b,r,t=_box(settings,path)
    owners=ops.owners_of(context.scene)
    name=settings.items[path[1]].name if path[0]=="mask" else None
    owner=ops.mask_owners.index(name)+1 if name in ops.mask_owners else 0
    token=(context.scene.as_pointer(),ops.mask_map_version,path,name,g.as_pointer(),(l,b,r,t))
    old=getattr(ui,"uv_frame",None)
    offset=np.array((g.image_x,g.image_y))*.01
    if old and old[0]==token and (ui.press or np.array_equal(old[4],offset)):
        return old[1:4]
    uv=ops.uv_pass if owners is not None and (owner or not name) else None
    origin=np.array(((l+r)/2,(b+t)/2))
    basis=np.diag([1/max(.001,r-l),1/max(.001,t-b)])
    center=origin+basis.diagonal()**-1*offset
    if uv is not None:
        h,w=uv.shape[:2]
        # Cache a sparse inverse map per object, refine the nearest sample locally.
        cache=getattr(ui,"uv_samples",None)
        if cache is None or cache[0]!=token:
            step=max(1,max(w,h)//220)
            yy,xx=np.where(owners[::step,::step]==owner if owner else owners[::step,::step]>0)
            yy*=step;xx*=step
            samples=uv[yy,xx].astype(np.float64)
            ok=np.isfinite(samples).all(axis=1) & (samples!=0).any(axis=1)
            cache=ui.uv_samples=(token,xx[ok],yy[ok],samples[ok],step)
        _,xx,yy,samples,step=cache
        if len(xx):
            target=offset+.5
            near=old[3]+old[2]@offset if old and old[0]==token else origin
            score=((samples-target)**2).sum(axis=1)+1e-5*((xx/w-near[0])**2+(yy/h-near[1])**2)
            i=score.argmin()
            x,y=int(xx[i]),int(yy[i])
            x0,y0=max(0,x-step),max(0,y-step)
            roi=uv[y0:y+step+1,x0:x+step+1]
            ids=owners[y0:y+step+1,x0:x+step+1]
            cost=((roi-target)**2).sum(axis=2)
            cost[(ids!=owners[y,x]) | ~np.isfinite(cost)]=np.inf
            iy,ix=np.unravel_index(cost.argmin(),cost.shape)
            x,y=x0+ix,y0+iy
            anchor=np.array(((x+.5)/w,(y+.5)/h))
            local=_uv_basis(uv,owners,owner,*anchor)
            if local is not None and np.linalg.cond(local)<12:
                basis=local
                center=anchor+np.linalg.solve(local,target-uv[y,x])
            elif old and old[0]==token:
                basis=old[1]
                center=old[3]+old[2]@offset
            else:center=anchor
    inv=np.linalg.inv(basis)
    ui.uv_frame=(token,basis,inv,center-inv@offset,offset)
    return ui.uv_frame[1:4]

def _rigid_axes(inv,wh):
    # Closest orthogonal frame in screen pixels, preserving mirrored UV islands.
    m=wh[:,None]*inv
    a,s,b=np.linalg.svd(m)
    return (a@b)*math.sqrt(max(1.,s[0]*s[1]))

def _image_handles(c,context,settings):
    path=ui.image_move
    if not path or ui.folded:return
    g=_owner(settings,path)
    if not g or g.paint!="IMAGE":return
    x0,y0,x1,y1=_frame_on_screen(context)
    basis,inv,center=_uv_frame(context,settings,path)
    wh=np.array((x1-x0,y1-y0))
    cx,cy=np.array((x0,y0))+wh*(center+inv@np.array((g.image_x*.01,g.image_y*.01)))
    frame=_rigid_axes(inv,wh)
    rotation_matrix=np.linalg.inv(frame)
    scale=g.image_scale/100
    angle=math.radians(g.image_rotation)
    cs,sn=math.cos(angle),math.sin(angle)
    points=[]
    for xx,yy in ((-.5,-.5),(.5,-.5),(.5,.5),(-.5,.5)):
        dx,dy=frame@np.array((xx*cs-yy*sn,xx*sn+yy*cs))*scale
        points.append((float(cx+dx),float(cy+dy)))
    ui.uv_hit=(np.array((cx,cy)),np.array((points[1],points[3]))-points[0])
    for a,b in zip(points,points[1:]+points[:1]):
        _line(a,b,GUIDE,1.2*c.u)
    for i,(x,y) in enumerate(points):
        c.shape(*_flex(c,("uvscale",)+path,x-5*c.u,y-5*c.u,10*c.u,10*c.u),TEXT,2*c.u,edge=ACCENT_DOWN,edge_w=1*c.u)
        c.hit(("uvscale",)+path,x-9*c.u,y-9*c.u,18*c.u,18*c.u,(cx,cy,rotation_matrix))
    mid=(np.array(points[2])+points[3])*.5
    delta=mid-(cx,cy)
    x,y=mid+delta*(25*c.u/max(.001,np.linalg.norm(delta)))
    _line(((points[2][0]+points[3][0])/2,(points[2][1]+points[3][1])/2),(x,y),GUIDE,1.2*c.u)
    c.shape(*_flex(c,("uvrotate",)+path,x-6*c.u,y-6*c.u,12*c.u,12*c.u),TEXT,6*c.u,edge=ACCENT_DOWN,edge_w=1*c.u)
    c.hit(("uvrotate",)+path,x-10*c.u,y-10*c.u,20*c.u,20*c.u,(cx,cy,rotation_matrix))


def _begin_fill_control(context, settings, key):
    if not key:
        return
    if key[0] == 'slider' and key[1] in {'mask','picture'} and len(key)==(4 if key[1]=='mask' else 3):
        path=key[1:-1]
        targets=_targets(settings,key)
        try:
            drag_preview.begin(context,ui,None,path,adjustment=key[-1],all_objects=len(targets)>1,targets=tuple(it.name for it in targets))
        except (RuntimeError,ValueError,BufferError,MemoryError,ImportError) as exc:
            ui.drag_preview=None
            print('CryptoFiner adjustment preview unavailable:',exc)
        return
    if key[0] == 'level':
        try:
            drag_preview.begin(context,ui,None,('picture',),adjustment=key[-1])
        except (RuntimeError,ValueError,BufferError,MemoryError,ImportError) as exc:
            ui.drag_preview=None
            print('CryptoFiner adjustment preview unavailable:',exc)
        return
    if key[0] in {"amount","uvdrag","uvscale","uvrotate","sv","huebar"}:
        path = key[1:]
    elif key[0] in {"slider","number"} and key[-1] in {
            "alpha","alpha_a","alpha_b","opacity","image_x","image_y","image_scale",
            "image_rotation","scale","angle","pos_a","pos_b"}:
        path = key[1:-3] if key[-3:-2]==("stop",) else key[1:-1]
    else:
        return
    if (path[0] not in {"mask","picture"} or len(path) != (3 if path[0] == "mask" else 2)
            or not (str(path[-1]).startswith("layer:") or path[-1] in {"ramp","grad1","grad2"})):
        return
    g = _owner(settings,path)
    if g:
        if path[0]=='mask' and grade._material_tint(settings.items[path[1]])==g:
            try:
                drag_preview.begin(context,ui,None,path,adjustment='material_tint')
            except (RuntimeError,ValueError,BufferError,MemoryError,ImportError) as exc:
                ui.drag_preview=None
                print('CryptoFiner material preview unavailable:',exc)
        else:
            _begin_drag_preview(context,settings,g,path)


def _set_fill_value(settings,path,owner,prop,value):
    state = getattr(ui,"drag_preview",None)
    stack_control = (len(path) in (2,3) and path[0] in {"mask","picture"}
                     and str(path[-1]).startswith("layer:")
                     and prop in {"opacity","alpha","alpha_a","alpha_b","position","pos_a","pos_b",
                                  "color","color_a","color_b","image_x","image_y","image_scale",
                                  "image_rotation","scale","angle","offset"})
    preview = state and state.get("control") and state["path"]==path and "released" not in state
    if not preview and not stack_control:
        setattr(owner,prop,value)
        return
    if getattr(owner,prop)==value:
        return
    was_muted = props.muted
    props.muted = True
    try:
        setattr(owner,prop,value)
    finally:
        props.muted = was_muted
    if was_muted:
        return
    scene = settings.id_data
    if preview and state.get('adjustment') is not None and drag_preview.adjust(scene,ui):
        return
    if not preview or state.get('adjustment') is not None or not drag_preview.move(scene,ui,_owner(settings,path)):
        if stack_control:
            grade.request_fill(scene,path)
        else:
            grade.request(scene)


def _begin_drag_preview(context, settings, gradient, path=None):
    try:
        drag_preview.begin(context, ui, gradient, path)
    except (RuntimeError, ValueError, BufferError, MemoryError) as exc:
        ui.drag_preview = None
        print("CryptoFiner gradient preview unavailable:", exc)


def _move_handle(context, settings, key, x, y, snap):
    """Dragging an end sets the angle and the length with the other end staying
    put. Dragging the midpoint translates the whole line."""
    gradient = _edited(settings)
    if gradient is None:
        return
    size = _frame_size(context)
    box = _box(settings, ui.edit)
    start, end, _ = _line_points(context, settings, gradient)
    point = _from_region(context, x, y)
    radial = gradient.kind != "LINEAR"
    centre = None
    if key == "hmiddle":
        centre = point
        if radial:
            centre = tuple(p - (b - a) / 2 for p, a, b in zip(point, start, end))
    elif radial and gradient.kind != "RADIAL" and key == "hstart":
        centre = point
    else:
        anchor = start if key == "hend" else end
        vx, vy = point[0] - anchor[0], point[1] - anchor[1]
        if key == "hstart":
            vx, vy = -vx, -vy
        angle = math.degrees(math.atan2(vy, vx))
        if snap:
            angle = round(angle / 15.0) * 15.0
        reach = math.hypot(vx, vy)
        cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        props.muted = True
        try:
            gradient.angle = angle
            base = grade.gradient_line(gradient, box, size)[5]
            gradient.scale = min(max(reach * (2.0 if radial else 1.0) / base * 100.0, 1.0), 1000.0)
        finally:
            props.muted = False
        if gradient.kind == "RADIAL" and key == "hstart":
            radius = base * gradient.scale / 200
            centre = (anchor[0] - cos * radius, anchor[1] - sin * radius)
        elif not radial:
            sign = 1.0 if key == "hend" else -1.0
            centre = (anchor[0] + sign * cos * reach / 2, anchor[1] + sign * sin * reach / 2)
    if centre:
        left, bottom, right, top = box
        props.muted = True
        try:
            gradient.offset = (centre[0] / size[0] - (left + right) / 2, centre[1] / size[1] - (bottom + top) / 2)
        finally:
            props.muted = False
    if ui.edit==("bg",):_redraw()
    elif not drag_preview.move(context.scene, ui, gradient):
        grade.request_handle(context.scene, ui.edit)


FLASH = 1.4  # seconds the selected mask stays outlined
HOVER_REST = 2.5  # an outline goes away when the mouse rests on the picture


def _mask_at(context, x, y):
    """Index of the mask at a region point, or None."""
    owners = ops.owners_of(context.scene)
    if owners is None:
        return None
    u, v = context.region.view2d.region_to_view(x, y)
    height, width = owners.shape
    px, py = int(u * width), int(v * height)
    if not (0 <= px < width and 0 <= py < height):
        return None
    owner = int(owners[py, px])
    if owner == 0 or owner > len(ops.mask_owners):
        return None
    index = context.scene.crypto_color.items.find(ops.mask_owners[owner - 1])
    return index if index >= 0 else None


def _fade_tick():
    remaining = FLASH - (time.time() - ui.flash[1])
    if remaining > 0.5:
        return remaining - 0.5
    _redraw()
    return 0.05 if remaining > 0 else None


def _hover_tick():
    remaining = HOVER_REST - (time.time() - ui.over_time)
    if ui.over is not None and remaining > 0:
        return remaining + 0.02
    _redraw()
    return None


def _schedule(callback, delay):
    if not bpy.app.timers.is_registered(callback):
        bpy.app.timers.register(callback, first_interval=delay)


def _shown_mask():
    """(mask, strength, tint): the row under the mouse, then the object under the
    mouse, then the one just selected. Nothing while a slider or a handle moves:
    the colour has to be seen clean."""
    if ui.press and (ui.press[0] == "slider" or ui.press[0] in HANDLES):
        return None
    if ui.press and ui.press[0]=="pick" and ui.press_version == ops.mask_map_version:
        ui.over_time=time.time()
        return ui.press[1],1.,.08
    if ui.hover and ui.hover[0] in ("mask", "mark", "eye"):
        return ui.hover[1], 1.0, 0.14
    now = time.time()
    if ui.over is not None and now - ui.over_time < HOVER_REST:
        return ui.over, 1.0, 0.08
    index, since = ui.flash
    if index is not None and now - since < FLASH:
        return index, min(1.0, (FLASH - (now - since)) / 0.5), 0.0
    return None


def _draw_mask(c, context, settings):
    shown = _shown_mask() if not settings.compare else None
    # A click sweep owns its original mask independently of hover/drag.
    if getattr(ui,"sweeps",None):
        for i,(name,start) in tuple(ui.sweeps.items()):
            age=ui.anim.sweep_phase(start)
            if age>=1 or i>=len(settings.items) or settings.items[i].name!=name:
                del ui.sweeps[i]
            elif not settings.compare and ui.region:
                _paint_mask(c,context,settings,(i,0.,0.),0.,age)
    if (ui.press and ui.press[0] not in ("pick","mask","mark","eye")) or settings.compare or not ui.region:
        ui.highlight=None
        return
    old=getattr(ui,"highlight",None)
    if shown and (not old or shown[0]!=old[0]):
        ui.anim.snap((ui.region,"highlight"),0.)
    if shown:ui.highlight=shown
    if not shown and not old:return
    fade=_ease((ui.region,"highlight"),float(bool(shown)))
    ui.highlight_alpha=fade
    if not shown and fade<=0:
        ui.highlight=None
        return
    _paint_mask(c,context,settings,shown or old,fade,1.)


def _paint_mask(c,context,settings,shown,fade,age):
    if shown[0]>=len(settings.items) or ops.owners_of(context.scene) is None:return
    texture = _mask_texture()
    name = settings.items[shown[0]].name
    if texture is None or name not in ops.mask_owners:
        return
    _index, strength, tint = shown
    region = context.region
    x0,y0,x1,y1=_frame_on_screen(context)
    shader = _mask_shader()
    gpu.state.blend_set("ALPHA")
    shader.bind()
    shader.uniform_float("size", (c.width, c.height))
    shader.uniform_float("rect", (x0, y0, x1 - x0, y1 - y0))
    width = max(.88 * c.u * texture.width / max(x1 - x0, 1.0), .42)
    shader.uniform_float("params", (ops.mask_owners.index(name) + 1.0, tint*.34, float(width), strength*.43*fade))
    left,bottom,right,top=settings.items[_index].bbox
    shader.uniform_float("sweep",(left,bottom,1./max(.001,.65*(right-left)+.35*(top-bottom)),min(1.,max(0.,age))))
    shader.uniform_sampler("owners", texture)
    _gpu["mask_quad"].draw(shader)


def _name_tag(c, settings):
    """Which mask this is, next to the mouse."""
    shown = _shown_mask() if not settings.compare else None
    if (ui.press and ui.press[0]!="pick") or shown is None or shown[0] != ui.over or ui.over >= len(settings.items):
        return
    name = settings.items[ui.over].name
    u = c.u
    blf.size(0, 11 * u)
    width = blf.dimensions(0, name)[0] + 20 * u
    height = 24 * u
    x = min(ui.over_at[0] + 14 * u, c.width - width - 8 * u)
    y = min(ui.over_at[1] + 14 * u, c.height - height - 8 * u)
    c.alpha=getattr(ui,"highlight_alpha",0.)
    y-=3*u*(1-c.alpha)
    c.shape(x, y, width, height, PANEL, height / 2, edge=EDGE, edge_w=1)
    c.text(x + 10 * u, y + 8 * u, name, TEXT, 11)
    c.alpha=1.


def _picked(context, x, y):
    """The colour of the picture at a region point, None where there is nothing."""
    pixels = ui.pick["pixels"]
    u, v = context.region.view2d.region_to_view(x, y)
    height, width = pixels.shape[:2]
    px, py = int(u * width), int(v * height)
    if not (0 <= px < width and 0 <= py < height) or pixels[py, px, 3] <= 0.0:
        return None
    return tuple(float(value) for value in pixels[py, px, :3])


def _draw_pick(c, context):
    """The colour under the eyedropper, next to it."""
    if ui.pick is None or ui.pick["at"] is None:
        return
    x, y = ui.pick["at"]
    rgb = _picked(context, x, y)
    if rgb is None:
        return
    u = c.u
    text = _hex(rgb)
    blf.size(0, 11 * u)
    width, height = blf.dimensions(0, text)[0] + 38 * u, 24 * u
    x = min(x + 16 * u, c.width - width - 8 * u)
    y = min(y + 16 * u, c.height - height - 8 * u)
    c.shape(x, y, width, height, PANEL, height / 2, edge=EDGE, edge_w=1)
    c.shape(x + 6 * u, y + 5 * u, 14 * u, 14 * u, (*rgb, 1.0), 7 * u)
    c.text(x + 26 * u, y + 8 * u, text, TEXT, 11)


def _stop_pick():
    if ui.pick is not None:
        ui.pick["window"].cursor_modal_restore()
        ui.pick = None


def _start_pick(scene, target):
    """The whole picture as it is now, from the render: what the panel and the outlines
    draw over it stays out, and a colour read from it is exact."""
    picture = os.path.join(ops.out_dir(scene.crypto_color), "pick.png")
    try:
        ops._save_render(ops.graded_image(), scene, picture, "PNG16", packed=False)
    except (RuntimeError, KeyError, AttributeError):
        _say("Render first (F12)")
        return
    window = bpy.context.window
    ui.pick = {"target": target, "pixels": ops._load_display(picture)[::-1], "at": None, "window": window}
    window.cursor_modal_set("EYEDROPPER")


def _take_pick(context, x, y):
    rgb = _picked(context, x, y)
    if rgb is None:
        return False
    place, prop = ui.pick["target"]
    owner = _owner(context.scene.crypto_color, place)
    _stop_pick()
    if owner is not None:
        setattr(owner, prop, rgb)
        _undo_step()
    return True


def _reset(scene, owner, names):
    props.muted = True
    try:
        for name in names:
            setattr(owner, name, owner.bl_rna.properties[name].default)
    finally:
        props.muted = False
    grade.request(scene)
    _undo_step()


def _factory_reset(scene):
    st=scene.crypto_color
    reread=st.layer!="CryptoObject" or st.min_pixels!=64
    muted=props.muted
    props.muted=True
    try:
        # Keep render identities, the sampled material data and the integration
        # state needed to keep the compositor attached.
        keep={"rna_type","name","grade_initialized","scene_device","scene_viewports","items","stash",
              "data_version","psd_path","rules","author"}
        st.layers.clear()
        st.stash.clear()
        for prop in st.bl_rna.properties:
            key=prop.identifier
            if key not in keep and key!="layers":st.property_unset(key)
        st.grade_look="None"
        sampled={"rna_type","name","hash","pixels","mask_file","source","typical","neutral",
                 "bbox","glow","material","has_material","layers"}
        for item in st.items:
            item.layers.clear()
            for prop in item.bl_rna.properties:
                if prop.identifier not in sampled:item.property_unset(prop.identifier)
            item.color=item.source
        scene.property_unset("ccb_preview")
    finally:
        props.muted=muted
    for v in _views.values():
        v.pending=v.preset_base=v.picker=v.sheet=v.wipe=v.wipe_pixels=None
        v.fading_sheet=v.last_sheet=v.highlight=v.swap_state=None
        v.picker_memory={}
        v.adjustments=None
        v.edit=v.image_move=v.inspector=v.closing_side=v.reveal=None
        v.clip=v.pending_applied=v.no_active=False
        v.invalid_hex=v.upload_error=v.side_box=v.sheet_box=None
        v.scroll=v.side_scroll=v.list_top=0
        v.channel="RGB"
        v.open=State.open.copy()
        v.unmatched=set()
    for key in ("bg_stamp","bg_front","bg_buffer","bg_plan","wipe_texture","wipe_version"):_gpu.pop(key,None)
    grade.set_curve(scene,"")
    if reread and ops.has_render(scene) and not ops.reading:
        ops._read_later(scene.name)
    _redraw()

def _reset_mask(scene, item):
    """Back to how the render came: its colour and nothing on it. The list stays."""
    props.muted = True
    try:
        item.color = item.source
        item.recipe = ""
        item.fill_type = "SOLID"
        item.property_unset("ramp")
        item.layers.clear()
        item.enabled=True
        item.marked=False
        item.layer_index=0
        item.mix_mode="RAW"
        item.property_unset("grad1")
        item.property_unset("grad2")
        for state in _views.values():
            state.image_move=state.edit=None
            state.stop="color_a"
            state.scroll=0
        item.feather=2.0
        item.stack_mode="PASS"
        item.stack_opacity=100
        ui.edit = None
        item.grad1.enabled = item.grad2.enabled = False
    finally:
        props.muted = False
    _reset(scene, item, ("fill", "keep_light", "exposure", "highlights", "shadows", "hue", "saturation", "temperature","contrast","tint"))


def _object_id(settings,index):
    item=settings.items[index]
    return (settings.id_data.as_pointer(),settings.layer,item.hash,item.name)

def _select_mask(settings, index, resume=False):
    settings.index = index
    ui.image_move=None
    _close_inspector()
    chosen=settings.items[index]
    # A canvas pick changes the inspector target, not the main panel.
    if resume and chosen.layers:
        n=max(0,min(chosen.layer_index,len(chosen.layers)-1))
        path=("mask",index,"layer:%d"%n)
        _inspect(settings,path)
        if chosen.layers[n].paint=="SOLID" and getattr(ui,"picker_memory",{}).get(_object_id(settings,index))==n:
            ui.picker=path
    else:
        if not resume and ui.tab!="mask":ui.tab,ui.scroll="mask",0.
        if chosen.fill_type=="GRADIENT":ui.edit=("mask",index,"ramp")
    ui.flash = (index, time.time())
    if not hasattr(ui,"sweeps"):ui.sweeps={}
    ui.sweeps[index]=(chosen.name,ui.anim.sweep())
    if not ui.list_top <= index < ui.list_top + MASK_ROWS:
        ui.list_top = max(index - MASK_ROWS // 2, 0)
    _schedule(_fade_tick, FLASH - 0.5)


def _sidebar_width(area):
    region = next((r for r in area.regions if r.type == "UI"), None)
    return region.width if region and region.width > 1 else 0


def _here(context):
    """Take up the panel of the region the mouse is in."""
    global ui
    region=context.region.as_pointer()
    if region not in _views:
        state=ui if not _views else State()
        state.region=region
        state.open=state.open.copy()
        state.hits=[]
        _views[region]=state
        if len(_views)>12:
            live={r.as_pointer() for w in context.window_manager.windows for a in w.screen.areas if a.type=="IMAGE_EDITOR" for r in a.regions}
            for k in list(_views):
                if k not in live:del _views[k]
    ui=_views[region]


def _panel_size(context):
    region=context.region
    return region.width-_sidebar_width(context.area),region.height


def _panel_scale(context, width, height):
    # The two cards need a gap and space for Blender's navigation gizmos.
    span=WIDTH+70
    # Header 158, largest footer 168, margins 28, scroll viewport 98.
    scale=_scale_percent(context)/100
    minimum=min(.85,scale)*min(.8,context.preferences.system.ui_scale)
    if ui.inspector:
        span+=WIDTH+8
    elif getattr(ui,"closing_side",None):
        if width<(span+WIDTH+8)*minimum:
            ui.closing_side=None
        else:
            span+=WIDTH+8
    margin=12 if ui.size_hidden else 0
    if width<span*minimum+margin or height<452*minimum+margin:
        return None
    return min(scale*min(context.preferences.system.ui_scale,max(1.,height/812)),width/span,height/452)


def _panel_ready(context):
    # Events can arrive after a resize but before the first new draw.
    frame=ui.presented
    return (frame is not None and ui.anim.frame_time is None and not ui.size_hidden
            and frame.generation==ui.anim.generation and frame.drawn_size==_panel_size(context))


_PRESENTED_FIELDS=("hits","notice_boxes","overlay_scale","box","side_box","sheet_box","uv_hit","tab_limits",
                   "tab_visual","line","drawn_size","size_hidden","wipe_zone","button_keys",
                   "scroll_max","side_scroll_max","sheet_scroll_max")
PresentedFrame=namedtuple("PresentedFrame",("generation","at",*_PRESENTED_FIELDS))


def draw(context):
    global ui
    current=ui
    _here(context)
    view=ui
    previous=view.presented
    view.anim.begin()
    presented=False
    try:
        ui.line=None
        if ui.drawn_size!=_panel_size(context):
            ui.anim.discard((ui.region,"height"))
        ui.drawn_size=None
        _draw_panel(context)
        if not ui.size_hidden:
            ui.drawn_size=_panel_size(context)
        ui.hits=tuple(ui.hits)
        ui.button_keys=frozenset(ui.button_keys)
        ui.notice_boxes=tuple(ui.notice_boxes) if not ui.size_hidden else ()
        view.presented=PresentedFrame(view.anim.generation+1,view.anim.frame_time,
                                      *(getattr(view,name,None) for name in _PRESENTED_FIELDS))
        presented=True
    finally:
        if not presented:
            if previous is None:
                view.hits=view.notice_boxes=()
                view.drawn_size=None
            else:
                for name in _PRESENTED_FIELDS:setattr(view,name,getattr(previous,name))
        ui=current
        view.anim.finish(presented)


def _close_inspector():
    if ui.inspector:
        ui.closing_side=(ui.inspector,ui.side_scroll,ui.picker)
        ui.anim.visibility("inspector",False,motion.INSPECTOR)
    ui.clear_selection=True
    ui.picker=ui.invalid_hex=ui.upload_error=None
    ui.inspector=ui.edit=ui.image_move=None
    ui.side_box=None
    ui.side_scroll=0


def _has_auxiliary_tool():
    return ui.inspector is not None or ui.image_move is not None or ui.picker is not None


def _dismiss_empty_tool():
    if ui.inspector is not None or ui.image_move is not None:
        _close_inspector()
    elif ui.picker is not None:
        ui.picker=ui.invalid_hex=None


def _inspect(settings,path):
    if path[0]=="bg":
        ui.upload_error=None
        _redraw()
        return
    g=_owner(settings,path)
    if not g:return
    ui.clear_selection=False
    ui.picker=ui.invalid_hex=ui.upload_error=None
    if not ui.inspector:
        ui.anim.visibility("inspector",True,motion.INSPECTOR,restart=not getattr(ui,"closing_side",None))
    ui.closing_side=None
    ui.inspector=path
    if path[0]=="mask":
        settings.items[path[1]].layer_index=int(path[-1][6:])
    ui.side_scroll=0
    ui.stop="color_a"
    ui.edit=path if g.paint=="GRADIENT" else None
    ui.image_move=path if g.paint=="IMAGE" and g.image and g.enabled else None


def _prepare_menu_frame():
    if getattr(ui,"image_rows",None) and not any(
            sheet and sheet[0][0]=="image" for sheet in (ui.sheet,getattr(ui,"fading_sheet",None),getattr(ui,"last_sheet",None))):
        ui.image_rows=None
    if ui.sheet:
        preset=ui.anim.preset("menu",motion.MENU_OPEN)
        ui.menu_progress=ui.anim.visibility("menu",True,motion.MENU,opening=preset)
        ui.last_sheet=ui.sheet
        return
    if getattr(ui,"last_sheet",None):
        ui.menu_close_from=max(.001,getattr(ui,"menu_progress",1.))
        ui.fading_sheet,ui.last_sheet=ui.last_sheet,None
    if getattr(ui,"fading_sheet",None):
        if ui.entry:
            ui.fading_sheet=None
            return
        ui.menu_progress=ui.anim.visibility("menu",False,motion.MENU,initial=ui.menu_close_from)
        ui.menu_close_progress=max(0.,min(1.,1.-ui.menu_progress/ui.menu_close_from))
        if not ui.anim.moving("menu") or ui.menu_progress<=.0005:
            ui.fading_sheet=None
            ui.menu_progress=0.


def _menu_geometry(c,x,y,w,h,anchor,key):
    # The body opens just outside the trigger. Its nearest edge stays
    # separated throughout expansion and contraction.
    closing=ui.sheet is getattr(ui,"fading_sheet",None)
    progress=getattr(ui,"menu_progress",1.)
    fade=getattr(ui,"menu_close_progress",0.) if closing else 0.
    c.menu_transform,c.menu_content_alpha,c.menu_radius,preset=motion.menu_pose(
        x,y,w,h,anchor,c.width,c.height,c.u,progress,fade,closing)
    if not closing and ui.anim.preset("menu") is not None:
        ui.menu_open_preset=preset
        if ui.anim.preset("menu")!=preset:ui.anim.visibility("menu",True,motion.MENU,opening=preset)
    ui.sheet_box=c.transformed_rect(x,y,w,h)


def _menu_content_geometry(c,x,y,w,h):
    mx,my,mw,mh=ui.sheet_box
    # Keep natural row height, text size and icon size. Align the list's
    # top and center to the moving surface and reveal it through the clip.
    c.menu_transform=(1.,1.,mx+(mw-w)/2-x,my+mh-(y+h))
    c.menu_content_clip=(mx,my,mw,mh)
    # A narrow trigger can be much smaller than its opened list. Delay
    # the content fade until it has enough horizontal room to be read.
    c.menu_content_alpha*=motion.smooth_unit((mw/w-.65)/.30)


def _menu_surface(c,x,y,w,h,fill,radius,**style):
    scale=min(c.menu_transform[:2])
    p=max(0.,min(1.,getattr(ui,"menu_progress",1.)))
    # Canvas scales the supplied radius; the first-frame radius follows the
    # trigger and becomes the final menu radius as the surface expands.
    r=(c.menu_radius+p*radius)/scale
    c.shape(x,y,w,h,fill,r,**style)
    _menu_content_geometry(c,x,y,w,h)
    # Confine the content to the moving surface. Nested row scrolling clips
    # to this same logical viewport, then uses the same pixel transform.
    c.clip=(y,y+h)
    mx,my,mw,mh=ui.sheet_box
    gpu.state.scissor_test_set(True)
    left,bottom=math.floor(mx),math.floor(my)
    gpu.state.scissor_set(left,bottom,max(1,math.ceil(mx+mw)-left),max(1,math.ceil(my+mh)-bottom))
    c.alpha*=c.menu_content_alpha


def _surface(c,x,y,w,h,kind="menu"):
    u=c.u
    radius=32 if kind=="side" else 18 if w<250*u else 28 if w<350*u else 32
    c.shape(x,y,w,h,PANEL,radius*u,edge=EDGE,edge_w=1)


def _draw_inspector(c,settings,px,top):
    closing=getattr(ui,"closing_side",None)
    if not ui.inspector and not closing:return
    path=ui.inspector or closing[0]
    global_layer=path[0]=="picture"
    if ui.inspector and ((global_layer and (ui.tab!="picture" or not ui.open["gradients"])) or (
        not global_layer and path[1]!=settings.index)):
        _close_inspector()
        closing=ui.closing_side
    target=float(bool(ui.inspector))
    progress=ui.anim.visibility("inspector",bool(target),motion.INSPECTOR,initial=target)
    if not target and not ui.anim.moving("inspector"):
        ui.closing_side=None
        return
    g=_owner(settings,path)
    if g is None:
        _close_inspector()
        ui.closing_side=None
        return
    u=c.u
    inset,visibility=motion.inspector_pose(progress)
    w=360*u
    # Keep the text, icons and input geometry at their native scale. The
    # surface expands horizontally from the adjacent panel, while its entire
    # content follows the moving centre at fixed size.
    visible_w=w-inset*u
    x=max(8*u,px-8*u-visible_w)
    layout_x=x+(visible_w-w)/2
    c.alpha=visibility
    before=len(ui.hits)
    if closing:ui.side_scroll,ui.picker=closing[1:]
    c.px,c.pw=layout_x,w
    c.x0,c.x1=layout_x+24*u,layout_x+w-24*u
    c.y=0
    c.dry=True
    _gradient(c,settings,path[:-1],path[-1],0)
    c.finish_measure()
    full=-c.y+20*u
    head=64*u
    h=min(full+head,top-12*u)
    bottom=top-h
    room=max(1,h-head)
    ui.side_scroll_max=max(0,full-room)
    ui.side_scroll=min(max(ui.side_scroll,0),ui.side_scroll_max)
    ui.side_box=(x,bottom,visible_w,h)
    _surface(c,x,bottom,visible_w,h,"side")
    c.hit(("background",),x,bottom,visible_w,h)
    n=int(path[-1][6:])
    c.text(c.x0,top-41*u,c.fit(_layer_name(g),w-90*u,16),TEXT,16)
    close=("close_inspector",)
    _elastic(c,close,c.x1-32*u,top-56*u,40*u,40*u,_hover(c,close),20*u)
    _icon(c,"close",c.x1-12*u,top-36*u,24)
    c.hit(close,c.x1-32*u,top-56*u,40*u,40*u)
    c.y=top-head-7*u+_scroll_offset("side",ui.side_scroll,ui.side_scroll_max,path)
    c.clip=(bottom,top-head)
    gpu.state.scissor_test_set(True)
    try:
        gpu.state.scissor_set(int(x),int(bottom),int(visible_w),int(room))
        _gradient(c,settings,path[:-1],path[-1],0)
    finally:
        gpu.state.scissor_test_set(False)
        c.clip=None
        if closing or visibility<.08:
            del ui.hits[before:]
            ui.side_box=None
        if closing:
            ui.picker=None
            ui.side_scroll=0


def _menu(key,title,items,selected=None):
    choices=[h[1:5] for h in ui.hits if h[0]==key]
    anchor=next((b for b in choices if _inside(b,*ui.pointer)),choices[-1] if choices else ui.box)
    sheet=(key,title,items,selected,anchor)
    restart=getattr(ui,"fading_sheet",None)!=sheet
    if restart:
        preset=motion.menu_open_preset(max(0.,38.*(len(items)-1)))
    else:preset=getattr(ui,"menu_open_preset",motion.MENU_OPEN)
    ui.menu_progress=ui.anim.visibility("menu",True,motion.MENU,opening=preset,restart=restart)
    ui.fading_sheet=None
    ui.sheet=sheet
    if key[:2]==("choice","mode"):
        ui.hover=None
        ui.blend_failed=False
    ui.sheet_scroll=0
    ui.wheel_menu=None
    if key[:2]==("choice","mode"):ui.sheet_scroll=-1


def _number_entry(settings):
    path,prop=ui.target
    owner=_owner(settings,path)
    if owner:
        label,fmt=ui.number
        _entry(label,"%.*f"%(_digits(fmt),_get_slider(settings,("slider",)+path+(prop,))),"number",(path,prop,fmt))


def _field_default(kind,target):
    if kind not in ("number","level","pixels","hex"):return None
    path,prop,*fmt=target
    owner=_owner(bpy.context.scene.crypto_color,path)
    if owner is None:return None
    spec=owner.bl_rna.properties[prop]
    if kind=="hex":return _hex(spec.default_array)
    value=spec.default
    if kind=="level":return "%.2f"%value if prop=="level_middle" else str(round(value*2.55))
    if kind=="number":return "%.*f"%(_digits(fmt[0]),_display(prop,value))
    return str(value)


def _entry(title,value,kind,target):
    ui.exiting=None
    _schedule(_blink,.5)
    _enter("entry")
    ui.entry=dict(title=title,text=value,kind=kind,target=target,default=_field_default(kind,target),all=True,pos=len(value),
                  at=ui.pointer,error="",confirm=None)
    _later(lambda:bpy.ops.crypto_color.edit_field("INVOKE_DEFAULT"))


def _blink():
    active=False
    for v in _views.values():
        if v.entry:
            active=True
            v.entry["blink"]=not v.entry.get("blink",True)
    if active:
        _redraw()
        return .5

def _finish_entry(v):
    v.exiting=v.entry
    v.entry=None
    if v.exiting:
        v.exiting["closed"]=v.anim.now()
        v.exiting["opacity"]=v.anim.ease((v.region,"enter","entry"),0.)
        v.anim.request(v.exiting["closed"]+motion.DIALOG_OUT)
    _redraw()

def _draw_entry(c,e):
    u=c.u
    w,h=328*u,(184 if e["error"] else 156)*u
    x=min(max(8*u,e["at"][0]-w/2),c.width-w-8*u)
    y=min(max(8*u,e["at"][1]-h/2),c.height-h-8*u)
    e["box"]=(x,y,w,h)
    c.shape(x,y,w,h,PANEL,28*u,edge=EDGE,edge_w=u)
    c.text(x+18*u,y+h-30*u,"Replace preset?" if e["confirm"] else e["title"],TEXT,14)
    default=e.get("default")
    changed=default is not None and e["text"].strip()!=default
    if changed:
        e["Reset"]=(x+w-79*u,y+h-40*u,65*u,30*u)
        hot=_ease((ui.region,"hot","dialog","Reset"),float(e.get("hover")=="Reset"))
        ink=tuple(a+(b-a)*hot for a,b in zip(MUTED,TEXT))
        c.text(x+w-20*u,y+h-29*u,"Reset",ink,12,right=True)
    else:e.pop("Reset",None)
    fy=y+h-84*u
    e["field"]=(x+16*u,fy,w-32*u,38*u)
    c.shape(*e["field"],FIELD,12*u,edge=FILLED,edge_w=1.5*u)
    txt=e["text"]
    pos=e["pos"]
    anchor=e.setdefault("anchor",0 if e["all"] else pos)
    if e.get("cache")!=(txt,u):
        e["widths"]=[_width(txt[:i],14*u) for i in range(len(txt)+1)]
        e["cache"]=(txt,u)
    widths=e["widths"]
    room=w-60*u
    offset=max(0,min(e.get("offset",0),widths[pos],max(0,widths[-1]-room)),widths[pos]-room)
    tx=x+30*u
    e.update(offset=offset,tx=tx-offset)
    gpu.state.scissor_test_set(True)
    try:
        gpu.state.scissor_set(int(tx-2*u),int(fy),int(room+4*u),int(38*u))
        a,b=sorted((pos,anchor))
        if a!=b:c.shape(tx-offset+widths[a],fy+8*u,widths[b]-widths[a],22*u,ACCENT_DOWN,2*u)
        c.text(tx-offset,fy+14*u,txt)
        if e.get("blink",True):c.shape(tx-offset+widths[pos],fy+10*u,1.3*u,18*u,TEXT)
    finally:gpu.state.scissor_test_set(False)
    if e["error"]:c.text(x+16*u,y+69*u,c.fit(e["error"],w-32*u,12),ERROR,12)
    for i,label in enumerate(("Cancel","Replace" if e["confirm"] else "Apply")):
        name="OK" if i else "Cancel"
        bx=x+(16+152*i)*u
        e[name]=(bx,y+16*u,144*u,40*u)
        hover=_ease((ui.region,"hot","dialog",name),float(e.get("hover")==name))
        base,hot=(FILLED,ACCENT_HOT) if i else (PILL,ROW)
        fill=tuple(a+(b-a)*hover for a,b in zip(base,hot))
        _elastic(c,("dialog",name),bx,y+16*u,144*u,40*u,fill,20*u,hovered=e.get("hover")==name,pressed=e.get("down")==name)
        c.text(bx+72*u,y+31*u,label,TEXT,13,center=True)

class CCB_OT_edit_field(bpy.types.Operator):
    bl_idname="crypto_color.edit_field"
    bl_label="Edit value"
    bl_options={"INTERNAL"}

    def invoke(self,context,event):
        self.state=ui
        self.area_id=context.area.as_pointer()
        self.region_id=context.region.as_pointer()
        self.scene_id=context.scene.as_pointer()
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self,context,event):
        v=self.state
        e=v.entry
        if not e:return {"CANCELLED"}
        if context.scene.as_pointer()!=self.scene_id or not context.area or context.area.as_pointer()!=self.area_id:
            _finish_entry(v)
            return {"CANCELLED"}
        k=event.type
        context.area.tag_redraw()
        e.setdefault("anchor",0 if e["all"] else e["pos"])
        if k in ("LEFTMOUSE","MOUSEMOVE","INBETWEEN_MOUSEMOVE"):
            xy=event.mouse_region_x,event.mouse_region_y
            e["hover"]=next((n for n in ("OK","Cancel","Reset") if _inside(e.get(n),*xy)),None)
            if k=="LEFTMOUSE" and event.value=="PRESS":
                e["down"]=e["hover"]
                e["drag"]=_inside(e.get("field"),*xy)
                if not _inside(e.get("box"),*xy):k="ESC"
            if e.get("drag") and e.get("widths"):
                pos=min(range(len(e["widths"])),key=lambda i:abs(e["tx"]+e["widths"][i]-xy[0]))
                if k=="LEFTMOUSE" and event.value=="PRESS" and not event.shift:e["anchor"]=pos
                e.update(pos=pos,all=False,blink=True)
            if k=="LEFTMOUSE" and event.value=="RELEASE":
                e["drag"]=False
                button=e.pop("down",None)
                if button and button!="Reset" and button==e["hover"]:_kick_bubble(("dialog",button),view=v)
                if button=="Reset" and button==e["hover"]:
                    value=e["default"]
                    e.update(text=value,pos=len(value),anchor=0,all=True,offset=0.,error="",blink=True,hover=None)
                    return {"RUNNING_MODAL"}
                if button and button==e["hover"]:k="RET" if button=="OK" else "ESC"
            if k not in ("RET","ESC"):return {"RUNNING_MODAL"}
        elif event.value!="PRESS":return {"RUNNING_MODAL"}
        e["blink"]=True
        if k in {"ESC","RIGHTMOUSE"}:
            _finish_entry(v)
            return {"CANCELLED"}
        if k in {"RET","NUMPAD_ENTER"}:
            try:
                value=e["text"].strip()
                if e["kind"]=="preset":
                    from . import presets
                    if not value:raise ValueError("Enter a preset name")
                    if os.path.exists(presets.path_of(e["target"],value)) and e["confirm"]!=value:
                        e["confirm"]=value
                        raise ValueError("This preset already exists")
                    if "FINISHED" not in bpy.ops.crypto_color.save_preset(kind=e["target"],name=value):raise ValueError("Could not save preset")
                    if e["target"]=="LOOK":_remember(context.scene.crypto_color)
                    _feedback("G15","Preset saved: "+value)
                else:
                    path,prop,*fmt=e["target"]
                    owner=_owner(context.scene.crypto_color,path)
                    if owner is None:raise ValueError("Layer unavailable")
                    if e["kind"]=="hex":
                        if not re.fullmatch(r"#?[0-9a-fA-F]{6}",value):
                            v.invalid_hex=value or "#"
                            v.picker=None
                            _finish_entry(v)
                            _redraw()
                            return {"CANCELLED"}
                        value=hexc(value.lstrip("#"))[:3]
                        v.invalid_hex=None
                    if e["kind"]=="pixels":
                        if not value.isdecimal() or not 1<=int(value)<=2147483647:raise ValueError("Enter a positive integer")
                        value=int(value)
                    if e["kind"]=="level":
                        value=float(value.replace(",","."))
                        if not math.isfinite(value):raise ValueError("Enter a finite number")
                        if prop!="level_middle":value=value*100/255.
                    if e["kind"]=="number":
                        try:value=float(value.rstrip("%°").replace(",",".").replace("−","-"))
                        except ValueError:raise ValueError("Enter a number")
                        if not math.isfinite(value):raise ValueError("Enter a finite number")
                        _set_slider(context.scene.crypto_color,("slider",)+path+(prop,),_snap(value,fmt[0]))
                    else:setattr(owner,prop,value)
                    _undo_step()
            except (ValueError,RuntimeError,OSError) as exc:
                e["error"]=str(exc)
                return {"RUNNING_MODAL"}
            _finish_entry(v)
            return {"FINISHED"}
        t,pos=e["text"],e["pos"]
        a,b=sorted((pos,e["anchor"]))
        if event.ctrl and k=="A":
            e.update(anchor=0,pos=len(t),all=True)
            return {"RUNNING_MODAL"}
        if event.ctrl and k in ("C","X"):
            if a<b:context.window_manager.clipboard=t[a:b]
            if k=="C" or a==b:return {"RUNNING_MODAL"}
            k="DEL"
        if k in ("LEFT_ARROW","RIGHT_ARROW","HOME","END"):
            pos={"LEFT_ARROW":max(0,pos-1),"RIGHT_ARROW":min(len(t),pos+1),"HOME":0,"END":len(t)}[k]
            if not event.shift:
                if a<b and k in ("LEFT_ARROW","RIGHT_ARROW"):pos=a if k=="LEFT_ARROW" else b
                e["anchor"]=pos
        else:
            ch=context.window_manager.clipboard if event.ctrl and k=="V" else event.unicode
            if k in ("BACK_SPACE","DEL"):
                if a==b:
                    if k=="BACK_SPACE":a=max(0,a-1)
                    else:b=min(len(t),b+1)
                ch=""
            elif not ch:return {"RUNNING_MODAL"}
            ch="".join(ch.splitlines())[:max(0,512-len(t)+b-a)]
            t=t[:a]+ch+t[b:]
            pos=a+len(ch)
            e["anchor"]=pos
        e.update(text=t,pos=pos,all=False,error="",confirm=None)
        return {"RUNNING_MODAL"}


def _draw_sheet(c,settings):
    alpha=c.alpha
    clip=c.clip
    saved=gpu.state.scissor_get() if clip else None
    try:
        _draw_sheet_content(c,settings)
    finally:
        c.menu_transform=None
        c.menu_content_alpha=1.
        c.menu_content_clip=None
        c.menu_radius=None
        c.clip=clip
        if saved:gpu.state.scissor_set(*saved)
        else:gpu.state.scissor_test_set(False)
        c.alpha=alpha


def _image_option(c,image,x,y,ready,visible):
    """Borrow Blender's textures, warming at most one new visible row per draw."""
    u=c.u
    size=40*u
    uid=image.session_uid if image else None
    if image and c.alpha>.01:
        if uid in ready or not c.image_started:
            if uid not in ready:
                c.image_started=True
            visible.add(uid)
            try:
                if all(image.size):
                    _image_thumb(c,image,x,y,size,size,8*u,checker=True,cover=True)
                    return
            except (RuntimeError,ValueError,ReferenceError):
                pass
        elif ui.sheet is not getattr(ui,"fading_sheet",None):
            _wake_region(ui.anim.now()+motion.WAKE_INTERVAL)
    c.shape(x,y,size,size,TRACK,8*u)
    if image is None or uid in visible:
        _icon(c,"error",x+size/2,y+size/2,18,ink=MUTED)


def _draw_sheet_content(c,settings):
    if not ui.sheet:return
    ui.sheet_scroll_max=0
    key,title,items,selected,(ax,ay,aw,ah)=ui.sheet
    u=c.u
    if key[0] in ("bg_type","looks","recipes","choice","more","preview","channel","view","matte_type","interface_scale","gcolor","gpick"):
        preset=key[0] in ("looks","recipes")
        w=aw if preset or (aw>=162*u and key[0]!="more") else 170*u
        x=min(c.width-w-8*u,max(8*u,ax+aw-w))
        waiting=preset and len(items)==2 and key[0]=="looks"
        extra=8 if preset and len(items)>2 else 0
        row=38*u
        cap=max(2,int((max(ay,c.height-ay-ah)-50*u)/row))
        beside=key[:2]==("choice","mode") and (ax>w+16*u or c.width-ax-aw>w+16*u)
        if beside:cap=max(1,int((c.height-32*u)/row))
        n=min(len(items),cap)
        h=(12+extra+38*waiting)*u+row*n
        y=ay-h-4*u if ay-h>8*u else ay+ah+4*u
        if beside and h>max(ay,c.height-ay-ah)-12*u:
            x=ax-w-8*u if ax>w+16*u else ax+aw+8*u
            y=ay+(ah-h)*.5
        y=min(c.height-h-8*u,max(8*u,y))
        _menu_geometry(c,x,y,w,h,(ax,ay,aw,ah),key)
        _menu_surface(c,x,y,w,h,PILL,18*u)
        c.hit(("background",),x,y,w,h)
        top=y+h-6*u
        if waiting:
            top-=row
            c.text(x+16*u,top+12*u,"No presets in this folder",MUTED,12)
        if key[:2]==("choice","mode") and ui.sheet_scroll<0:
            ui.sheet_scroll=next((i for i,(value,_) in enumerate(items) if value==selected),0)-n//2
        ui.sheet_scroll_max=len(items)-n
        ui.sheet_scroll=max(0,min(ui.sheet_scroll_max,ui.sheet_scroll))
        offset=_scroll_offset("menu",ui.sheet_scroll,len(items)-n,key)
        for i,top in _visible_rows(c,top,row,n,len(items),offset):
            value,label=items[i]
            if preset and i>=len(items)-2:top-=extra*u
            top-=row-2*u
            k=("option",i)
            if preset:label={0:"Save As…",1:"Open Folder"}.get(value,label)
            if key[:2]==("choice","paint"):label={"SOLID":"Solid","GRADIENT":"Gradient","IMAGE":"UV Image"}.get(value,label)
            c.shape(x+8*u,top,w-16*u,34*u,_hover(c,k,ROW if value==selected else PILL,PILL_ON),10*u)
            c.text(x+16*u,top+12*u,c.fit(label,w-46*u),TEXT)
            if selected==value:_icon(c,"check",x+w-20*u,top+17*u,16)
            # Cover inter-row gaps so crossing them never restores the saved image.
            if key[:2]==("choice","mode"):c.hit(k,x+8*u,top-2*u,w-16*u,row)
            else:c.hit(k,x+8*u,top,w-16*u,34*u)
        return
    if key[0]=="addlayer":
        w=aw
        h=126*u
        x=ax
        y=ay+ah+4*u
        if y+h>c.height-8*u:y=max(8*u,ay-h-4*u)
        _menu_geometry(c,x,y,w,h,(ax,ay,aw,ah),key)
        _menu_surface(c,x,y,w,h,PILL,18*u)
        c.hit(("background",),x,y,w,h)
        for i,name in enumerate(("Solid Fill","Gradient Fill","UV Image")):
            k=("option",i)
            yy=y+h-(4+38*(i+1))*u
            c.shape(x+8*u,yy,w-16*u,34*u,_hover(c,k,PILL,ROW),10*u)
            c.text(x+16*u,yy+12*u,name)
            c.hit(k,x+8*u,yy,w-16*u,34*u)
        return
    images=key[0]=="image"
    w=min(c.width-16*u,(320 if images else 222)*u)
    row=(52 if images else 38)*u
    cap=max(1,int((c.height-74*u)/row))
    count=min(cap,len(items))
    h=48*u+count*row
    ui.sheet_scroll_max=len(items)-count
    ui.sheet_scroll=min(ui.sheet_scroll_max,max(0,ui.sheet_scroll))
    x=ax+aw-w
    if key[0] in ("more","choice") and ax-w>10*u:
        x=ax-w-8*u
        if key[0]=="choice" and key[1]=="mode":
            x=(ui.side_box[0] if ui.side_box and ax<ui.box[0] else ui.box[0])-w-10*u
    x=max(8*u,min(x,c.width-w-8*u))
    y=ay-h-4*u
    if y<8*u and ay+ah+h+6*u<c.height:y=ay+ah+5*u
    y=max(8*u,min(y,c.height-h-8*u))
    _menu_geometry(c,x,y,w,h,(ax,ay,aw,ah),key)
    _menu_surface(c,x,y,w,h,PANEL,(18 if w<250*u else 28 if w<350*u else 32)*u,edge=EDGE,edge_w=1)
    c.hit(("background",),x,y,w,h)
    c.text(x+15*u,y+h-24*u,title,MUTED,11)
    _icon(c,"close",x+w-20*u,y+h-20*u,18,ink=_hover(c,("dismiss",),MUTED,TEXT))
    c.hit(("dismiss",),x+w-40*u,y+h-36*u,40*u,36*u)
    if key[0] not in ("looks","recipes"):c.shape(x+10*u,y+h-36*u,w-20*u,1,LINE)
    offset=_scroll_offset("menu",ui.sheet_scroll,len(items)-count,key)
    if images:
        ready=getattr(ui,"image_rows",None) or ()
        visible=set()
        c.image_started=False
    for i,edge in _visible_rows(c,y+h-42*u,row,count,len(items),offset):
        value,label=items[i]
        k=("option",i)
        yy=edge-row+2*u
        checked=value==selected and (not images or value is not None)
        ink=_hover(c,k,ROW if checked else PANEL,TRACK)
        if images:
            if ink!=PANEL:c.shape(x+8*u,yy,w-16*u,48*u,ink,12*u)
            if value is None:
                _icon(c,"upload",x+32*u,yy+24*u,20,ink=MUTED)
            else:
                _image_option(c,bpy.data.images.get(value),x+12*u,yy+4*u,ready,visible)
            c.text(x+64*u,yy+19*u,c.fit(label,w-104*u))
            if checked:_icon(c,"check",x+w-24*u,yy+24*u,18)
            c.hit(k,x+8*u,yy,w-16*u,48*u)
            continue
        if ink!=PANEL:c.shape(x+8*u,yy,w-16*u,34*u,ink,10*u)
        if checked:_icon(c,"check",x+21*u,yy+17*u,16)
        c.text(x+34*u,yy+12*u,c.fit(label,w-52*u),ERROR if value=="delete" and key[0]=="more" else TEXT)
        c.hit(k,x+8*u,yy,w-16*u,34*u)
    if images:ui.image_rows=visible


def _dispatch(context,index):
    from . import presets
    key,title,items,selected,anchor=ui.sheet
    value=items[index][0]
    ui.sheet=ui.sheet_box=None
    kind=key[0]
    settings=context.scene.crypto_color
    if kind in {"gcolor","gpick"}:
        if _edit_palette(settings,value,key[-1] if kind=="gcolor" else None):
            _undo_step()
            _redraw()
    elif kind=="interface_scale":
        _set_scale(context,value)
    elif kind=="matte_type":
        if settings.layer!=value:
            settings.layer=value
            _close_inspector()
            if not getattr(grade.view_layer(context.scene,context.view_layer),PASS_PROPS[value]):
                _later(bpy.ops.crypto_color.enable_passes)
                _say("Cryptomatte updated","Render again (F12) to refresh the masks.")
            elif ops.has_render(context.scene):_later(bpy.ops.crypto_color.read_masks)
            else:_say("Render again (F12) to refresh the masks.")
    elif kind=="bg_type":
        _close_inspector()
        context.scene.ccb_preview.paint=value
        ui.picker=None
        _redraw()
    elif kind=="channel":ui.channel=value
    elif kind=="preview":settings.compare=value
    elif kind=="addlayer":
        ui.layer_base=key[1:]
        _later(lambda:bpy.ops.crypto_color.choose(value=value,add=True))
    elif kind=="more":
        base=key[1:-1]
        owner=_owner(settings,base)
        owner.layer_index=int(key[-1][6:])
        if value=="toggle":_act(context,("visible",)+key[1:])
        else:_act(context,("layerop",value)+base)
    elif key[:2]==("choice","mode"):
        fill=_owner(settings,key[2:])
        if fill and fill.mode==selected and value!=selected:
            shown=getattr(ui,"blend_shown",None)
            if shown and shown[:2]==(key,value):
                ui.blend_bridge=shown[2:]
            # The RNA update callback queues the only compositor request.
            fill.mode=value
            _undo_step()
        ui.blend_shown=None
        _redraw()
    elif kind in {"choice","view"}:
        ui.target=(key[2:],key[1]) if kind=="choice" else (("picture",),"grade_view")
        _later(lambda:bpy.ops.crypto_color.choose(value=value,add=False))
    elif kind=="image":
        ui.target=(key[1:],"image")
        if value is None:
            _later(lambda:bpy.ops.crypto_color.open_texture("INVOKE_DEFAULT"))
        else:
            g=_owner(settings,key[1:])
            if g:
                g.image=bpy.data.images.get(value)
                _inspect(settings,key[1:])
                _undo_step()
    elif kind in {"looks","recipes"}:
        preset="LOOK" if kind=="looks" else "RECIPE"
        if value==0:_entry("Save preset",selected or "","preset",preset)
        elif value==1:_later(lambda:bpy.ops.crypto_color.open_presets(kind=preset))
        else:
            _close_inspector()
            def use():
                if "FINISHED" in bpy.ops.crypto_color.apply_preset(kind=preset,name=value):
                    if preset=="LOOK":_remember(settings)
                    _feedback("G09","Preset applied: "+value)
            _later(use)


def _follow_render(context):
    # F11 can create a new temporary screen after the render_complete timer.
    # Only switch the combined result once, so manual pass inspection still works.
    if not ops.LIVE_IN_VIEWER or not context.screen.is_temporary:return
    space=context.space_data
    image=space.image
    if not image or image.type!="RENDER_RESULT" or bpy.app.is_job_running("RENDER"):return
    scene=context.scene
    viewer=ops.viewer_image()
    if not viewer or not viewer.has_data or not ops.has_render(scene):return
    key=(context.window.as_pointer(),context.area.as_pointer(),ops.read_count)
    if getattr(ui,"followed",None)==key:return
    ui.followed=key
    def follow():
        if bpy.app.is_job_running("RENDER"):return
        for window in bpy.context.window_manager.windows:
            if window.as_pointer()!=key[0] or window.scene!=scene or not window.screen.is_temporary:continue
            for area in window.screen.areas:
                if area.as_pointer()!=key[1] or area.type!="IMAGE_EDITOR":continue
                target=area.spaces.active
                if target.image==image and grade.is_on(scene):
                    target.image=viewer
                    area.tag_redraw()
    bpy.app.timers.register(follow,first_interval=.05)

def _backend_notice():
    if native.lib is None and not getattr(native, "warned", False):
        native.warned = True
        _say("Native backend unavailable", "Using NumPy fallback.", True)


def _tab_motion_active(view):
    return view.anim.tab_active(view.region,("picture","mask","layers").index(view.tab))


def _focus_preview(view):
    global _preview_focus_region
    _preview_focus_region=view.region


def _preview_can_warm(context,view):
    global _preview_focus_region
    if getattr(view,"pending_actions",None):return False
    if context.space_data.image!=ops.viewer_image():return False
    if _preview_focus_region is None:
        _preview_focus_region=view.region
    live={region.as_pointer() for window in context.window_manager.windows for area in window.screen.areas
          if area.type=="IMAGE_EDITOR" for region in area.regions if region.type=="WINDOW"}
    for region in live:
        other=_views.get(region)
        if other is None:continue
        preview=getattr(other,"drag_preview",None)
        if preview and "released" in preview and not grade.busy():
            other.drag_preview=None
        if other.press or (preview and "released" not in preview):
            return False
    # A spring requests 35 ms of redraws at a time. Its last sample may
    # already be settled while the timer still has a few ticks queued.
    # Only the current, fully drawn view can prove that its tail is idle.
    if not view.anim.settled() or any(
            region!=view.region and region in _active_regions for region in live):
        _schedule(_preview_idle_tick,.025)
        return False
    if _tab_motion_active(view):
        _wake_region(ui.anim.now()+motion.WAKE_INTERVAL)
        return False
    return True


def _warm_after_layout(context):
    if ui.press or getattr(ui,"drag_preview",None) or not grade.is_on(context.scene):
        return
    if not _preview_can_warm(context,ui):
        return
    try:
        if drag_preview.warmup(context,ui,_gpu,global_only=ui.region!=_preview_focus_region):
            _schedule(_preview_idle_tick,.025)
    except (RuntimeError,ValueError,ImportError,MemoryError,BufferError) as exc:
        print("CryptoFiner preview preparation unavailable:",exc)


def _preview_idle_tick():
    # Compositor completion can happen after the last visible redraw. Only
    # request another draw when the final generation is settled and the
    # user is not navigating or dragging. GPU preparation remains in draw.
    if bpy.app.background:return None
    if grade.busy() or ops.rendering():return .025
    viewer=ops.viewer_image()
    areas=[area for window in bpy.context.window_manager.windows for area in window.screen.areas
           if viewer is not None and area.type=="IMAGE_EDITOR" and area.spaces.active.image==viewer]
    live={region.as_pointer() for area in areas for region in area.regions if region.type=="WINDOW"}
    if any(view.press or region in _active_regions
           for region,view in _views.items() if region in live):
        return .025
    for area in areas:area.tag_redraw()
    return None


@persistent
def _preview_composite_finished(*_):
    if not bpy.app.background:_schedule(_preview_idle_tick,.025)


def _blend_menu(view):
    return bool(view.sheet and view.sheet[0][:2]==("choice","mode"))


def _draw_blend(context,c):
    """Sample the latest pointer once per draw. No queue of intermediate modes."""
    scene=context.scene
    ui.blend_shown=None
    bridge=getattr(ui,"blend_bridge",None)
    if bridge and not grade.busy():
        ui.blend_bridge=bridge=None
    if not (_blend_menu(ui) or bridge):return
    if (ui.wipe is not None or ui.clip or scene.crypto_color.compare or ops.rendering()
            or context.space_data.image!=ops.viewer_image() or context.space_data.display_channels!="COLOR_ALPHA"):
        ui.blend_bridge=None
        return
    if bridge:
        state,mode_pass=bridge
        if state['scene']!=scene.session_uid or state['version']!=ops.mask_map_version:
            ui.blend_bridge=None
            return
    else:
        if grade.busy() or getattr(ui,"blend_failed",False):return
        key,_,items,selected,_=ui.sheet
        if not ui.hover or ui.hover[0]!="option" or not 0<=ui.hover[1]<len(items):return
        value=items[ui.hover[1]][0]
        if value==selected:return
        path=key[2:]
        fill=_owner(scene.crypto_color,path)
        if not fill or fill.mode!=selected:return
        replay=drag_preview.mode_replay(scene,path,fill,value)
        if not replay:return
        state,mode_pass=replay
    try:
        drag_preview.draw_mode(state,_gpu,_frame_on_screen(context),(c.width,c.height),
                          context.preferences.themes[0].user_interface,mode_pass=mode_pass)
    except (RuntimeError, ValueError, BufferError, MemoryError) as exc:
        gpu.state.blend_set("ALPHA")
        ui.blend_failed=True
        ui.blend_bridge=None
        print("CryptoFiner blend preview unavailable:",exc)
        return
    if not bridge:ui.blend_shown=(key,value,state,mode_pass)
    return state


def _draw_panel(context):
    region, area = context.region, context.area
    settings = context.scene.crypto_color
    _backend_notice()
    if getattr(ui, "owner_version", None) != ops.mask_map_version:
        ui.owner_version = ops.mask_map_version
        ui.over = ui.highlight = None
        ui.flash = (None, 0.)
        ui.sweeps = {}
        if ui.hover and ui.hover[0] in ("mask", "mark", "eye"):
            ui.hover = None
    if grade.is_on(context.scene):
        ops.read_if_missing(context.scene)
        _follow_render(context)
    u=_panel_scale(context,*_panel_size(context))
    ui.size_hidden=u is None
    if ui.size_hidden:
        ui.hits=[]
        ui.button_keys=set()
        ui.anim.hovered.clear()
        ui.box=ui.side_box=ui.sheet_box=ui.uv_hit=None
        ui.hover=ui.over=None
        ui.sheet=ui.last_sheet=ui.fading_sheet=None
        ui.entry=ui.exiting=None
        return
    ui.overlay_scale=u
    _prepare_menu_frame()
    gesture=getattr(ui,"gesture",None)
    if gesture and gesture.key:gesture.update()
    c = Canvas(region, u)
    c.owner = lambda path: _owner(settings, path)
    right = region.width - _sidebar_width(area) - (48 if getattr(context.space_data,"show_gizmo_navigate",False) else EDITOR_MARGIN)*u
    top = region.height - EDITOR_MARGIN * u
    ui.hits = []
    ui.notice_boxes=[]
    ui.side_box=ui.sheet_box=None
    c.dry = False
    drawn = None
    preview = getattr(ui, "drag_preview", None)
    if preview and preview["current"] is not None:
        released = preview.get("released")
        expired = (not grade.busy() or (not (drag_preview.is_global_adjustment(preview) or drag_preview.is_fill_preview(preview))
                    and released != grade._compositing["finished"])
                   if released is not None else (not preview.get("carry") and
                    preview["revision"] != grade._compositing["started"]))
        if (expired or preview["version"] != ops.mask_map_version or preview["scene"] != context.scene.session_uid
                or ops.rendering() or context.space_data.image != ops.viewer_image()):
            ui.drag_preview = None
            if released is None and not ops.rendering():
                _later(lambda: grade.request(bpy.context.scene))
        else:
            try:
                drag_preview.draw(preview, _gpu, _frame_on_screen(context), (c.width, c.height),
                                  context.preferences.themes[0].user_interface)
                drawn = preview
            except (RuntimeError, ValueError, BufferError, MemoryError) as exc:
                gpu.state.blend_set("ALPHA")
                print("CryptoFiner gradient preview failed:", exc)
                _later(lambda: grade.request(bpy.context.scene))
                ui.drag_preview = None
    if drawn is None:drawn=_draw_blend(context,c)
    _draw_background(c, context, drawn)
    _draw_wipe(c, context)
    _draw_clip(c, context)
    if ui.image_move:
        moving=_owner(settings,ui.image_move)
        if not moving or moving.paint!="IMAGE" or not moving.enabled or (ui.image_move[0]=="mask" and ui.image_move[1]!=settings.index):
            ui.image_move=None
    ui.uv_hit=None
    if ui.image_move and not ui.folded:
        if getattr(ui,"highlight",None) or getattr(ui,"sweeps",None):_draw_mask(c,context,settings)
        tx=region.width/2
        c.shape(tx-104*u,22*u,208*u,32*u,PANEL,16*u,edge=EDGE,edge_w=1)
        c.text(tx,33*u,"Drag to move UV image",TEXT,12,center=True)
    else:
        _draw_mask(c, context, settings)
    if _bg_editable(settings):
        ui.edit=("bg",)
    elif ui.edit==("bg",):
        ui.edit=None
    _draw_handles(c, context, settings)
    _image_handles(c,context,settings)
    _draw_wipe_line(c, context)

    fold=_ease((ui.region,"collapse"),float(ui.folded))
    c.fold=fold
    rebound=ui.anim.fold_rebound()
    fold_inset=4*u*rebound
    rise=3*u*rebound
    compact_h=72*u
    radius=compact_h/2+rise  # Header inset plus the tab radius at every fold position.
    c.anchor=top-compact_h
    if fold>=1.:
        w,h=WIDTH*u,compact_h+2*rise
        ui.box=(right-w+fold_inset,top-h,w-2*fold_inset,h)
        c.px,c.pw=right-w,w
        c.x0,c.x1=right-w+20*u,right-20*u
        c.y=top
        c.dry=False
        c.shape(*ui.box,PANEL,radius)
        _header(c,settings,compact=True)
        if ops.owners_of(context.scene) is not None:_name_tag(c,settings)
        _draw_pick(c,context)
        _notice(c,context)
        ui.button_keys=c.button_keys
        ui.anim.hovered.intersection_update(c.button_keys)
        _warm_after_layout(context)
        gpu.state.blend_set("NONE")
        return

    w = WIDTH * u
    px = max(right - w, 8 * u)
    c.px, c.pw = px, w
    c.x0, c.x1 = px + PAD * u, px + w - PAD * u
    c.list_width = c.x1 - c.x0
    c.y = 0.0
    c.sections={}
    _prepare_footer(c,settings)
    c.dry=True
    _content(c, settings, context)
    full = -c.y
    height_key=(ui.region,"height")
    c.y = 0.0
    _footer(c, settings)
    c.finish_measure()
    foot = -c.y
    head=158*u
    # Limit the main card independently of the render size. Leave room
    # for the last control to scroll clear of the floating action.
    floating=foot>113*u
    inset=(16+4*min(1.,max(0.,(foot/u-112)/56)))*u
    # Interpolate the complete card on tab changes. A moving section or
    # footer already owns its height, including its exact final frame.
    limit=min(top,(780+112+12)*u)
    wanted=min(full+inset+foot,max(foot+inset,limit-12*u-head))
    moving=c.in_motion or (0<c.progress<1)
    if moving and not ui.anim.resizing:
        ui.resize_origin=ui.box[3] if ui.box else head+wanted
        ui.resize_started=ui.anim.now()
    extent=max(0.,ui.anim.panel_extent(height_key,wanted,u,moving)-inset-foot)
    at_target=abs(wanted-extent-inset-foot)<.25
    if full>extent and (at_target or full+foot+inset+head>=limit-12*u and extent+head+foot+inset>=limit-12*u-.25):extent=full
    # Allow a small overshoot into the bottom margin, never outside the viewport.
    ceiling=limit if at_target or moving else limit+6*u
    height,room,_,sw,sh=native.layout(u,ceiling,extent+inset,foot,head,ui.scroll,fold)
    if moving:
        duration=motion.REVEAL_TIME if c.in_motion else motion.ACTION_TIME
        phase=(ui.anim.now()-ui.resize_started)/duration
        bounce=motion.height_pulse(height-ui.resize_origin,phase,u)
        height+=bounce
        room=max(3.,room+bounce)
    scroll_max=max(0.,full+inset-room)
    ui.scroll_max=scroll_max
    ui.scroll=min(scroll_max,max(0.,ui.scroll))
    focus=getattr(ui,"reveal",None)
    if focus in c.sections:
        start=c.sections[focus]
        end=next((z for z in c.sections.values() if z>start),full)
        target=max(0.,min(start,max(ui.scroll,end+inset+8*u-room)))
        ui.scroll=min(target,scroll_max)
        if not c.in_motion and c.ranges[focus][0]>=1 and at_target:ui.reveal=None
    y=top-height
    ui.box=(px,y,w,height)
    c.dry=False
    main_h=height-112*u
    if fold:
        main_h=ui.anim.fold_height(ui.region,main_h,compact_h,fold,rise,u)
        ui.box=(px+fold_inset,top-main_h-112*u*(1-fold),w-2*fold_inset,main_h+112*u*(1-fold))
    c.shape(px+fold_inset,top-main_h,w-2*fold_inset,main_h,PANEL,min(main_h/2,radius))
    c.y=top
    _header(c,settings)
    top-=head
    clip = full+inset > room+.1
    if clip:
        gpu.state.scissor_test_set(True)
        edge=(0 if floating else min(16*u,room*.25))
        gpu.state.scissor_set(int(px),int(y+foot+edge+(c.anchor-y-foot-edge)*fold),int(w),max(1,int((room-edge)*(1-fold))))
    c.section_alpha=c.alpha=1.
    if clip and ui.press and ui.press[0]=="selectlayer" and ui.press_moved:
        now=ui.anim.now()
        dt=min(.032,now-ui.drag_time)
        ui.drag_time=now
        cursor=ui.mouse[1]
        lower=y+foot+16*u
        speed=min(1.,max(0.,(lower+28*u-cursor)/(28*u)))-min(1.,max(0.,(cursor-top+28*u)/(28*u)))
        if speed:
            ui.scroll=max(0.,min(scroll_max,ui.scroll+speed*420*u*dt))
            _wake_region(now+.03)
    c.y = top+_scroll_offset("main",ui.scroll,scroll_max,ui.tab)
    c.clip=(y+foot+min(16*u,room*.25),top) if clip else None
    _content(c, settings, context)
    c.clip = None
    c.alpha=1.
    if clip:
        gpu.state.scissor_test_set(False)
        if not floating:
            c.shape(px+8*u,y+foot+14*u,w-16*u,18*u,PANEL,dash=-3)

    c.y = y + foot
    _footer(c, settings)
    c.squeeze=0.
    if ops.owners_of(context.scene) is not None:
        _name_tag(c, settings)
    _draw_pick(c, context)
    if ui.press and ui.press[0]=="selectlayer" and ui.press_moved:
        target=_drop_base(settings,ui.press)
        if target:
            tx,ty=ui.mouse
            label="Copy to Global" if target[0]=="picture" else "Copy to Layers"
            ty-=45*u
            c.shape(*_flex(c,ui.press,tx-68*u,ty,136*u,32*u),FILLED,16*u)
            c.text(tx,ty+11*u,label,TEXT,12,center=True)
    _draw_inspector(c,settings,px,ui.box[1]+ui.box[3])
    c.alpha=1.
    if ui.sheet:
        c.alpha=1.
        _draw_sheet(c,settings)
        if _blend_menu(ui) and ui.hover and not ui.press and _inside(ui.sheet_box,*ui.pointer):
            # Wheel scrolling can change the row beneath a stationary pointer.
            current=_find(*ui.pointer)[0]
            if current!=ui.hover:
                ui.hover=current
                _wake_region(ui.anim.now()+motion.WAKE_INTERVAL)
    elif getattr(ui,"fading_sheet",None):
        fade=ui.menu_close_progress
        c.alpha=1.-motion.smooth_unit((fade-.82)/.18)
        count=len(ui.hits)
        ui.sheet=ui.fading_sheet
        try:_draw_sheet(c,settings)
        finally:
            ui.sheet=ui.sheet_box=None
            del ui.hits[count:]
    c.alpha=1.
    if ui.entry:
        c.alpha=_phase("entry")
        _draw_entry(c,ui.entry)
    elif getattr(ui,"exiting",None):
        progress=(ui.anim.now()-ui.exiting["closed"])/motion.DIALOG_OUT
        if progress>=1:ui.exiting=None
        else:
            c.alpha=min(ui.exiting["opacity"],_ease((ui.region,"enter","entry"),0.))
            _draw_entry(c,ui.exiting)
    c.alpha=1.
    _notice(c,context)
    ui.button_keys=c.button_keys
    ui.anim.hovered.intersection_update(c.button_keys)
    _warm_after_layout(context)
    gpu.state.blend_set("NONE")


def _redraw(context=None):
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "IMAGE_EDITOR":
                area.tag_redraw()


def _later(fn,*,wait_for_grade=False,action=None):
    """Operators can't run from inside the gizmo's own handling of a click."""
    window, area, region = bpy.context.window, bpy.context.area, bpy.context.region
    origin=ui
    if action:
        if action in getattr(origin,"pending_actions",()):return
        origin.pending_actions = {*getattr(origin,"pending_actions",()), action}
        if action == "copy_image":
            if getattr(origin, "copy_start", None) is None:
                origin.copy_start = origin.anim.now()
            origin.copy_end = None
        area.tag_redraw()
    scene_id=bpy.context.scene.as_pointer() if action else None
    read_id=ops.read_count
    deadline=time.perf_counter()+(30. if action else 5.)
    copy_job=None
    def run():
        global ui
        nonlocal copy_job
        if copy_job and copy_job[0].is_alive():
            return .012
        if not copy_job and wait_for_grade and (grade.busy() or ops.reading or (action and ops.rendering())):
            if time.perf_counter()<deadline:return .02
            ui=origin
            _finish_action(origin, action)
            _say("Preview is still updating. Try again.",error=True)
            return None
        ui=origin
        deferred=False
        try:
            with bpy.context.temp_override(window=window, area=area, region=region):
                if action and (scene_id!=bpy.context.scene.as_pointer() or read_id!=ops.read_count):
                    _say("Render changed. Try again.",error=True)
                elif copy_job:
                    _complete_copy(*copy_job[1:])
                else:
                    result=fn()
                    if action=="copy_image" and result is not None:
                        copy_job=result
                        deferred=True
                        return .012
        except (RuntimeError, ReferenceError) as e:
            _say(str(e).replace("Error: ", "", 1).strip())
        finally:
            if not deferred:_finish_action(origin, action)
            _redraw()
        return None

    bpy.app.timers.register(run, first_interval=.02 if action else 0.0)


def _undo_step():
    _later(lambda: bpy.ops.ed.undo_push(message="CryptoFiner"))


FEEDBACK={
"A01":("Compare enabled","Drag the divider to compare images."),
"A02":("Compare disabled","Showing the processed image."),
"A03":("Copied to clipboard","The processed image was copied."),
"A04":("Could not copy image","Check clipboard access and try again."),
"A05":("Image saved","Saved as Plane_edited.png."),
"A06":("Could not save image","Choose a writable folder and try again."),
"A07":("Sent to Photoshop","The processed image is ready to edit."),
"A08":("Photoshop is unavailable","Open Photoshop and try again."),
"G09":("Preset applied: Soft Contrast",""),"G10":("Preset modified · Save As to keep a copy",""),
"G13":("Global and object effects reset",""),"G15":("Preset saved: Soft Contrast v2",""),
"O07":("Exposure applied to Plane and Quadsphere.",""),"O08":("Auto Match: 3 of 3 objects matched.",""),
"O09":("Auto Match: 2 of 3 objects matched.",""),"O10":("Auto Match found no matching objects.",""),
"L04":("Effects cleared",""),"L15":("Plane reset to defaults.","")}

def _feedback(code,message=None,detail=None):
    text,hint=FEEDBACK[code]
    _say(message or text,hint if detail is None else detail,code in {"A04","A06","A08"},code)

def _say(text,detail="",error=False,code=""):
    v=ui
    row=(text,detail,error,None,code)
    # Keep each result and its icon until its own timer expires. Repeated
    # copies and toggles cannot create an unbounded column of duplicates.
    previous=(m for m in v.feedback if m!=row and
              not (code in {"A01","A02"} and m[4] in {"A01","A02"}))
    v.feedback=(row,*previous)[:3]
    def clear():
        if any(m is row for m in v.feedback):
            v.feedback=tuple(m for m in v.feedback if m is not row)
            _redraw()
    if not bpy.app.background:bpy.app.timers.register(clear,first_interval=4.)
    _redraw()

def _selection_image(scene,image,selection):
    from . import managed_files
    owners = ops.owners_of(scene)
    cached = ops.preview_masks if owners is not None else {}
    if not all(name in cached for name, _ in selection):
        ops.masks_written()
    # Use the same display transform as Save. The PNG is straight RGBA.
    # Mask files are unassociated coverage, not the binary hover owner map.
    with managed_files.Scratch("copy") as directory:
        path=os.path.join(directory,"graded.png")
        ops._save_render(image,scene,path,"PNG16",packed=False)
        rgba=ops._load_display(path)
        h,w=rgba.shape[:2]
        coverage=np.zeros((h,w),np.float32)
        for name,filename in selection:
            if name in cached and owners.shape == (h, w):
                # Match the exact 8-bit coverage written by the PNG worker.
                mask, window = cached[name]
                coverage[window] += ops.crypto.quantize(mask, 8).astype(np.float32) / 255.
                continue
            if not filename or not os.path.isfile(filename):
                raise ValueError("Missing mask for "+name)
            plane=ops._load_display(filename)
            if plane.shape[:2]!=(h,w):raise ValueError("Mask size differs from the render")
            coverage+=plane[:,:,0]
            del plane
        np.clip(coverage,0.,1.,out=coverage)
        if not coverage.any():raise ValueError("Selection has no visible pixels")
        np.minimum(rgba[:,:,3],coverage,out=rgba[:,:,3])
        rgba[rgba[:,:,3]<=0]=0
        # A byte-backed image stores display RGB with straight alpha, which
        # Blender can pass directly to the system clipboard.
        temp=bpy.data.images.new("CryptoFiner Selection",width=w,height=h,alpha=True,float_buffer=False)
        try:
            temp.alpha_mode="STRAIGHT"
            temp.pixels.foreach_set(np.ascontiguousarray(rgba[::-1]).reshape(-1))
            temp.update()
            return temp
        except Exception:
            bpy.data.images.remove(temp)
            raise


def _viewer_copy(scene, image, selection):
    # Only the graded Raw Viewer already contains display values. Keep the
    # native Blender path for other transforms, unsupported sizes and platforms.
    if os.name!="nt" or image!=ops.viewer_image() or not grade.is_on(scene):
        return None
    view=scene.view_settings
    if (view.view_transform!="Raw" or view.exposure!=0 or view.gamma!=1
            or view.use_curve_mapping or view.look!="None" or not image.is_float):
        return None
    width,height=image.size
    if not width or not height or width*height>4096**2:
        return None
    masks=[]
    if selection:
        owners=ops.owners_of(scene)
        if owners is None or owners.shape!=(height,width):return None
        for name,_ in selection:
            if name not in ops.preview_masks:return None
            masks.append(ops.preview_masks[name])
    import ctypes
    from . import clipboard_image
    sequence=ctypes.windll.user32.GetClipboardSequenceNumber()
    pixels=drag_preview._viewer_pixels(scene,image)
    thread,box=ops._aside(lambda:clipboard_image.encode(pixels,masks))
    return thread,box,sequence,selection


def _complete_copy(box,sequence,selection):
    from . import clipboard_image
    try:
        clipboard_image.publish(ops._waited(box),sequence)
    except (OSError,ValueError,RuntimeError,MemoryError) as exc:
        _feedback("A04",detail=str(exc) or None)
    else:
        _copy_feedback(selection)


def _copy_image(selection=(),scene_id=None,read_id=None):
    space=bpy.context.space_data
    scene=bpy.context.scene
    original=getattr(space,"image",None)
    ok=False
    temp=None
    error=""
    try:
        if scene_id is not None and (scene.as_pointer()!=scene_id or read_id!=ops.read_count):
            raise ValueError("Render changed. Copy again.")
        image=ops.graded_image()
        if image and space.type=="IMAGE_EDITOR" and image.has_data:
            job=_viewer_copy(scene,image,selection)
            if job is not None:return job
            if selection:
                temp=_selection_image(scene,image,selection)
                image=temp
            if original!=image:space.image=image
            ok=bpy.ops.image.clipboard_copy.poll() and "FINISHED" in bpy.ops.image.clipboard_copy()
    except (RuntimeError,OSError,ValueError) as exc:error=str(exc)
    finally:
        try:
            if space and getattr(space,"image",None)!=original:space.image=original
        finally:
            if temp is not None:bpy.data.images.remove(temp)
    if ok:_copy_feedback(selection)
    else:_feedback("A04",detail=error or None)


def _copy_feedback(selection):
    if selection:
        who=selection[0][0] if len(selection)==1 else str(len(selection))+" Objects"
        _feedback("A03","Copied "+who+" Only","")
    else:_feedback("A03")

def _save():
    try:
        if "FINISHED" in bpy.ops.crypto_color.save_graded():
            _feedback("A05",detail="Saved as "+os.path.basename(ops.last_saved)+".")
            return
    except (RuntimeError,OSError):pass
    _feedback("A06")

def _photoshop():
    try:ok="FINISHED" in bpy.ops.crypto_color.send_graded()
    except (RuntimeError,OSError):ok=False
    _feedback("A07" if ok else "A08")

def _act(context, key):
    """A click finished on `key`."""
    scene = context.scene
    settings = scene.crypto_color
    kind = key[0]
    item = None
    if settings.index < len(settings.items):
        item = settings.items[settings.index]
    if (kind=="bg_enable" or key==("section","background") or (len(key)>1 and key[1]=="bg")) and ui.inspector:
        _close_inspector()
    if kind=="bg_enable":
        scene.ccb_preview.enabled=not scene.ccb_preview.enabled
        if not scene.ccb_preview.enabled:
            _gpu.pop("bg_plan",None)
            _gpu.pop("bg_front",None)
            _gpu.pop("bg_buffer",None)
            _gpu.pop("bg_stamp",None)
        _redraw()
        return
    if kind=="bg_type":
        _menu(key,"Type",[(i.identifier,i.name) for i in scene.ccb_preview.bl_rna.properties["paint"].enum_items],scene.ccb_preview.paint)
        return
    if kind=="channel":
        _menu(key,"Channel",[(q,q) for q in ("RGB","Red","Green","Blue")],ui.channel)
        return
    if kind=="level":
        val=getattr(settings,key[1])
        _entry({"level_black":"Black","level_middle":"Midtone","level_white":"White"}[key[1]],"%.2f"%val if key[1]=="level_middle" else str(round(val*2.55)),"level",(("picture",),key[1]))
        return
    if kind=="area_px":
        _entry("Minimum Area",str(settings.min_pixels),"pixels",(("picture",),"min_pixels"))
        return
    if kind=="open_dir":
        _later(bpy.ops.crypto_color.open_folder)
        return
    if kind in {"dir_text","browse_dir"}:
        _later(lambda:bpy.ops.crypto_color.browse_output("INVOKE_DEFAULT"))
        return
    if kind=="compare_magnet":
        _set_compare_magnet(context,not _compare_magnet(context))
        return
    if kind=="interface_scale":
        _menu(key,"Interface Scale",[(v,f"{v}%") for v in SCALE_OPTIONS],_scale_percent(context))
        return
    if kind=="matte_type":
        _menu(key,"Cryptomatte",[(e.identifier,e.name) for e in settings.bl_rna.properties["layer"].enum_items],settings.layer)
        return
    if kind=="preview":
        _menu(key,"Preview",[(False,"Live"),(True,"Original")],settings.compare)
        return
    if kind=="resetall":
        _factory_reset(scene)
        _undo_step()
        _feedback("G13")
        return
    if kind=="clearstack":
        owner=_owner(settings,key[1:])
        _close_inspector()
        owner.layers.clear()
        owner.layer_index=0
        owner.stack_mode="PASS"
        owner.stack_opacity=100
        for slot in ("grad1","grad2"):owner.property_unset(slot)
        if key[1]=="mask":
            owner.fill=0
            owner.recipe=""
        grade.request(scene)
        _undo_step()
        return
    if kind=="dismiss":
        ui.sheet=ui.sheet_box=None
        return
    if kind=="option":
        if ui.sheet:_dispatch(context,key[1])
        return
    if kind=="close_inspector":
        _close_inspector()
        return
    if kind=="tab" and not ui.folded and ui.tab==("picture","mask","layers")[key[1]]:return
    if kind in {"tab","fold","resetmask"}:
        _close_inspector()
    if kind in {"layerop","addlayer","scope","tab","fold"}:
        ui.image_move=None
    if kind in {"stoprow","stopcolor","stophex","stopdel"}:
        ui.edit=key[1:-1]
        ui.stop=key[-1]
        if kind=="stopcolor":
            ui.target=_point(ui.edit,ui.stop)[:2]
            _later(lambda:bpy.ops.wm.call_panel(name="CCB_PT_picker",keep_open=True))
        elif kind=="stophex":
            path,prop,_=_point(ui.edit,ui.stop)
            _entry("HEX",_hex(getattr(_owner(settings,path),prop)),"hex",(path,prop))
        elif kind=="stopdel":
            _remove_stop(scene,_owner(settings,ui.edit),ui.stop)
            _undo_step()
    elif kind=="copy_image":
        selection=tuple((it.name,bpy.path.abspath(it.mask_file)) for it in _marked(settings))
        scene_id,read_id=scene.as_pointer(),ops.read_count
        _later(lambda:_copy_image(selection,scene_id,read_id),wait_for_grade=True,action=kind)

    elif kind=="more":
        g=_owner(settings,key[1:])
        _menu(key,"Layer",[("copy","Duplicate"),("toggle","Disable" if g.enabled else "Enable"),("delete","Delete")])
    elif kind=="reset_image":
        g=_owner(settings,key[1:])
        if g:
            props.muted=True
            try:g.image_x,g.image_y,g.image_scale,g.image_rotation=0.,0.,100.,0.
            finally:props.muted=False
            grade.request(scene)
            _undo_step()
    elif kind=="move_image":
        ui.image_move=None if ui.image_move==key[1:] else key[1:]
        if ui.image_move:
            g=_owner(settings,ui.image_move)
            if g and not g.enabled:
                g.enabled=True
                _undo_step()
            ui.edit=None
    elif kind=="choice":
        ui.target=(key[2:],key[1])
        owner=_owner(settings,key[2:])
        if owner:
            prop=owner.bl_rna.properties[key[1]]
            _menu(key,prop.name,_choices(prop),getattr(owner,key[1]))
    elif kind=="tint":
        g=_owner(settings,key[1:])
        g.tint_source=not g.tint_source
        _undo_step()
    elif kind=="solidpick":
        ui.invalid_hex=None
        ui.picker=key[1:] if ui.picker!=key[1:] else None
        if key[1]=="mask" and str(key[-1]).startswith("layer:"):
            if not hasattr(ui,"picker_memory"):ui.picker_memory={}
            ui.picker_memory[_object_id(settings,key[2])]=int(key[-1][6:]) if ui.picker else None
    elif kind=="hexedit":
        _entry("HEX",_hex(_owner(settings,key[1:]).color_a),"hex",(key[1:],"color_a"))
    elif kind=="transform":
        ui.open["transform"]=not ui.open["transform"]
        ui.image_move=key[1:]
    elif kind=="image":
        ui.target=(key[1:],"image")
        g=_owner(settings,key[1:])
        names=[(i.name,i.name) for i in bpy.data.images if i.type in {"IMAGE","UV_TEST"} and not i.name.startswith(".")]
        _menu(key,"Background Image" if key[1]=="bg" else "UV image",[(None,"Open image…")]+names,g.image.name if g and g.image else "")
    elif kind=="enableuv":
        context.view_layer.use_pass_uv=True
        _say("UV enabled. Press F12 to refresh the render.")
    elif kind=="addlayer":
        ui.layer_base=key[1:]
        _menu(key,"Add Effect",[("SOLID","Solid"),("GRADIENT","Gradient"),("IMAGE","UV Image")])
    elif kind in {"selectlayer","visible"}:
        owner=_owner(settings,key[1:-1])
        n=int(key[-1][6:])
        if kind=="visible":
            owner.layers[n].enabled=not owner.layers[n].enabled
            _undo_step()
        else:
            owner.layer_index=n
            last,when=getattr(ui,"layer_click",(None,0.))
            ui.layer_click=key,time.monotonic()
            if last==key and time.monotonic()-when<.34:
                _act(context,("layerop","rename")+key[1:-1])
                return
            _inspect(settings,key[1:])
            ui.stop="color_a"
    elif kind=="layerop":
        base=key[2:]
        owner=_owner(settings,base)
        i=min(max(owner.layer_index,0),len(owner.layers)-1)
        if i<0:return
        action=key[1]
        if action=="rename":
            ui.target=(base+("layer:%d"%i,),"label")
            _entry("Rename layer",owner.layers[i].label or owner.layers[i].paint.title(),"name",ui.target)
            return
        props.muted=True
        try:
            if action=="delete":
                owner.layers.remove(i)
                i=max(0,i-1)
            elif action=="copy":
                data=ops.gradient_values(owner.layers[i])
                data["label"]=(data["label"] or data["paint"].title())+" copy"
                ops._set_gradient(owner.layers.add(),data)
                i+=1
                owner.layers.move(len(owner.layers)-1,i)
            else:
                dest=max(0,min(i+(1 if action=="up" else -1),len(owner.layers)-1))
                owner.layers.move(i,dest)
                i=dest
            owner.layer_index=i
        finally:
            props.muted=False
        if action=="delete":_close_inspector()
        else:_inspect(settings,base+("layer:%d"%i,))
        ui.stop="color_a"
        grade.request(scene)
        _undo_step()
    elif kind == "fold":
        ui.folded = not ui.folded
        ui.anim.start_fold(ui.folded)
        _ease((ui.region,"collapse"),float(ui.folded))
    elif kind == "tab":
        if ui.folded:ui.anim.start_fold(False)
        ui.folded=False
        ui.reveal=None
        ui.tab,ui.scroll=("picture","mask","layers")[key[1]],0.0
        ui.image_move=None
        if ui.tab=="layers":
            ui.edit=None
        elif ui.tab=="mask" and item and item.fill_type=="GRADIENT":
            ui.edit=("mask",settings.index,"ramp")
    elif kind == "section":
        ui.open[key[1]] = not ui.open.get(key[1],False)
        _ease((ui.region,"reveal",key[1]),float(ui.open[key[1]]))
        if context.area:context.area.tag_redraw()
        ui.reveal=key[1] if ui.open[key[1]] else None
    elif kind == "reset":
        place = ("mask", settings.index) if key[1]=="mask_tune" else ("picture",)
        section=key[1]
        if section=="gradients":
            return _act(context,("clearstack","picture"))
        if section=="background":
            scene.property_unset("ccb_preview")
            if ui.edit==("bg",):ui.edit=None
            if ui.picker and ui.picker[0]=="bg":ui.picker=None
            for name in ("bg_buffer","bg_stamp","bg_front","bg_plan"):_gpu.pop(name,None)
            _undo_step()
            _redraw()
            return
        if section=="levels":grade.set_curve(scene,"")
        if section=="effects":
            ui.clip=False
            ui.clip_codes=None
        if section in ("effects","settings"):
            if section=="settings":
                _set_scale(context,DEFAULT_SCALE)
                if not _compare_magnet(context):_set_compare_magnet(context,True)
                if not _changed(settings,CONFIG_FIELDS):return
            reread=section=="settings" and _changed(settings,("layer","min_pixels"))
            if section=="settings":ui.wipe=ui.wipe_pixels=None
            for name in FX_FIELDS if section=="effects" else CONFIG_FIELDS:
                settings.property_unset(name)
            grade.request(scene)
            if reread and ops.has_render(scene):ops._read_later(scene.name)
            _undo_step()
            return
        group=_marked(settings) if place[0]=="mask" else ()
        if group:
            if _batch_adjust(settings,((obj,k,obj.bl_rna.properties[k].default) for obj in group
                                        for k,*_ in SECTION_SLIDERS[section])):_undo_step()
        else:_reset(scene,_owner(settings,place),[spec[0] for spec in SECTION_SLIDERS[section]])
    elif kind == "clip":
        _later(lambda: _toggle_clip(scene))
    elif kind == "glare":
        # Reuse the full frame across the switch and the first slider grab.
        # A cold switch must never allocate a new full-resolution replay here.
        drag_preview.begin(context,ui,None,("picture",),adjustment="glare",ready_only=True)
        if ui.drag_preview:
            muted=props.muted
            props.muted=True
            try:settings.glare = not settings.glare
            finally:props.muted=muted
            if drag_preview.adjust(scene,ui):
                drag_preview.finish(scene,ui)
            else:
                ui.drag_preview=None
                grade.request(scene)
        else:
            settings.glare = not settings.glare
        _undo_step()
    elif kind == "glarepick":
        ui.target = (("picture",), "glare_tint")
        _later(lambda: bpy.ops.wm.call_panel(name="CCB_PT_picker", keep_open=True))
    elif kind == "glarehex":
        ui.target = (("picture",), "glare_tint")
        _later(lambda: bpy.ops.wm.call_panel(name="CCB_PT_picker", keep_open=True))
    elif kind == "resetmask" and item:
        _reset_mask(scene, item)
        ui.pending=None
        ui.clear_selection=True
    elif kind == "pipette":
        if ui.pick is not None:
            _stop_pick()
        else:
            target = (("mask", settings.index), "color")
            if len(key) > 1:
                target = _point(key[1:], _chosen(_owner(settings, key[1:])))[:2]
            _later(lambda: _start_pick(scene, target))
    elif kind in ("mask", "pick"):
        ui.no_active=False
        _select_mask(settings,key[1],resume=kind=="pick")
    elif kind=="mark_all" and settings.items:
        _commit_marks(settings,range(len(settings.items)),_mark_state(settings.items) is not True,0)
    elif kind == "eye":
        settings.items[key[1]].enabled = not settings.items[key[1]].enabled
        _undo_step()
    elif kind == "number":
        ui.target, ui.number = (key[1:-1], key[-1]), ui.press_data
        _number_entry(settings)
    elif kind == "gswap":
        gradient = _owner(settings, key[1:])
        ui.swap_state=(key[1:],_swap_points(key[1:],gradient)[0])
        ui.anim.snap((ui.region,"reverse",key[1:]),0.)
        _phase_swap(key[1:])
        gradient.pos_a,gradient.pos_b=100-gradient.pos_b,100-gradient.pos_a
        gradient.color_a, gradient.color_b = tuple(gradient.color_b), tuple(gradient.color_a)
        gradient.alpha_a, gradient.alpha_b = gradient.alpha_b, gradient.alpha_a
        for stop in gradient.stops:
            stop.position = 100.0 - stop.position
        _undo_step()
    elif kind == "gcolor":
        place, color, _alpha = _point(key[1:-1], _chosen(_owner(settings, key[1:-1])))
        setattr(_owner(settings, place), color, _colors(settings)[key[-1]])
        _undo_step()
    elif kind == "gpick":
        path,prop,_=_point(key[1:],_chosen(_owner(settings,key[1:])))
        initial=tuple(getattr(_owner(settings,path),prop))
        _later(lambda:bpy.ops.crypto_color.add_swatch("INVOKE_DEFAULT",color=initial))
    elif kind in {"looks","recipes"}:
        from . import presets
        preset="LOOK" if kind=="looks" else "RECIPE"
        names=presets.names(preset)
        selected=settings.look if kind=="looks" else (item.recipe if item else "")
        _menu(key,"Look" if kind=="looks" else "Object preset",[(n,n) for n in names]+[(0,"Save as…"),(1,"Open folder")],selected)
    elif kind == "tophotoshop":
        _later(_photoshop)
    elif kind == "view":
        _menu(key,"View transform",[(e.identifier,e.name) for e in settings.bl_rna.properties["grade_view"].enum_items],settings.grade_view)
    elif kind == "compare":
        if settings.compare:settings.compare=False
        if ui.wipe is not None or (ops.preview_source is not None and ops.owners_of(scene) is not None):
            _toggle_wipe(scene)
        else:
            _later(lambda:_toggle_wipe(scene),action=kind)
    elif kind == "save":
        _later(_save,wait_for_grade=True,action=kind)
    elif kind=="copy_adj" and item:
        ui.adjustments={k:getattr(item,k) for k in TUNE_FIELDS}
        _say("Adjustments copied",item.name)
    elif kind=="paste_adj" and item and getattr(ui,"adjustments",None):
        targets=_marked(settings) or [item]
        props.muted=True
        try:
            for dest in targets:
                for prop,val in ui.adjustments.items():setattr(dest,prop,val)
        finally:props.muted=False
        grade.request(scene)
        _undo_step()
        _say("Adjustments pasted",targets[0].name if len(targets)==1 else str(len(targets))+" objects")
    elif kind == "apply":
        _later(bpy.ops.crypto_color.apply_to_marked)
    elif kind == "match":
        def match():
            count=ops.match_rules(settings)
            ui.unmatched=set(ops.last_unmatched) if settings.rules else {it.name for it in settings.items}
            _feedback("O08" if count==len(settings.items) else "O09" if count else "O10",
                      "Auto Match: %d of %d objects matched."%(count,len(settings.items)) if count else "Auto Match found no matching objects.")
            if count:_undo_step()
        _later(match)
    elif kind == "render_now":
        def render():
            if bpy.context.scene==scene and not ops.rendering() and not ops.reading:
                if ops.missing_passes(bpy.context):
                    _say("Enable missing passes before rendering")
                else:
                    bpy.ops.render.render("INVOKE_DEFAULT")
        _later(render,wait_for_grade=True)
    elif kind == "install_update":
        _later(lambda:updates.install(key[1]),wait_for_grade=True)
    elif kind == "dismiss_version":
        addon=context.preferences.addons.get(__package__)
        if addon:
            addon.preferences.dismissed_version=key[1]
            context.preferences.is_dirty=True
            _redraw()
    elif kind == "passes":
        _later(bpy.ops.crypto_color.enable_passes)


def _display(prop,value):
    return round((value-1)*100,4) if prop in {"saturation","g_saturation"} else value

def _stored(prop,value):
    return 1+value/100 if prop in {"saturation","g_saturation"} else value

def _batch_adjust(settings,changes):
    # Apply one RNA transaction per pointer event. Let the compositor coalesce
    # consecutive updates rather than scheduling a render per object.
    muted=props.muted
    props.muted=True
    changed=False
    try:
        for obj,prop,value in changes:
            if abs(getattr(obj,prop)-value)>1.e-7:
                setattr(obj,prop,value)
                changed=True
    finally:props.muted=muted
    if changed and not muted and not drag_preview.adjust(settings.id_data,ui):grade.request(settings.id_data)
    return changed


def _targets(settings,key):
    if len(key)==4 and key[1]=="mask" and key[-1] in TUNE_FIELDS:
        return _marked(settings) or [settings.items[key[2]]]
    return []


def _set_slider(settings,key,value):
    prop=key[-1]
    raw=_stored(prop,value)
    group=_targets(settings,key)
    if group:
        return _batch_adjust(settings,((it,prop,raw) for it in group))
    owner=_owner(settings,key[1:-1])
    if owner is not None:
        path = key[1:-3] if key[-3:-2]==("stop",) else key[1:-1]
        _set_fill_value(settings,path,owner,prop,raw)


def _get_slider(settings,key):
    owner=_owner(settings,key[1:-1])
    if owner is None:return 0.
    val=getattr(owner,key[-1])
    return _display(key[-1],val)


def _digits(fmt):
    return int(fmt.split(".")[1][0])


def _snap(value, fmt):
    """Round to what the number next to the slider shows: +0.35 is 0.35, not 0.3478."""
    return round(value, _digits(fmt))


def _click_slider(context, settings, key):
    """A click without a drag puts the slider there, unless it was on the handle itself."""
    tx, tw, low, high, fmt = ui.press_data
    d=_axis(_owner(settings,key[1:-1]),key[-1],low,high)
    now=_unit(_get_slider(settings,key),low,high,d)
    if (len(key)==4 and key[1]=="mask" and _mixed(settings,key[-1])) or abs(ui.press_at - (tx + tw * min(max(now, 0.0), 1.0))) > 8 * context.preferences.system.ui_scale:
        place = min(max((ui.press_at - tx) / tw, 0.0), 1.0)
        _set_slider(settings, key, _snap(_ununit(place,low,high,d),fmt))


def _begin_panel_edit(context, key):
    # A default or legacy scene may have no compositor yet. Drawing the
    # editor must never change scene data or touch a running render.
    if not key or key[0] in {"fold","passes","install_update","dismiss_version","render_now","section",
                              "open_dir","tophotoshop","copy_image","save","compare"}:
        return True
    scene=context.scene
    if grade.is_on(scene):
        return True
    if ops.rendering() or not scene.is_editable:
        return False
    grade.enter(scene)
    ops.read_if_missing(scene)
    return True


class CCB_GT_panel(bpy.types.Gizmo):
    bl_idname = "CCB_GT_panel"

    def draw(self, context):
        # test_select only runs inside the region. When the mouse leaves it Blender
        # takes the highlight off and redraws, and this is how the panel learns.
        view=_views.get(context.region.as_pointer())
        if view and not self.is_highlight and not view.press and time.perf_counter()>getattr(view,"keep_hover",0.):
            view.over = view.hover = None
        draw(context)

    def test_select(self, context, location):
        _here(context)
        if not _panel_ready(context):return -1
        x, y = location
        if (ui.wipe is not None and ui.pointer!=(x,y) and
                (_inside(ui.wipe_zone,x,y) or _inside(ui.wipe_zone,*ui.pointer))):
            context.area.tag_redraw()
        ui.pointer=(x,y)
        if ui.pick is not None and not _in_panel(x, y):
            ui.pick["at"] = (x, y)
            ui.over = ui.hover = None
            context.area.tag_redraw()
            return 0
        key, data = _find(x, y)
        if key == ("hline",):
            ui.line_t = data
            context.area.tag_redraw()
        over = None if _in_panel(x, y) or key else _mask_at(context, x, y)
        if over != ui.over or (over is not None and time.time() - ui.over_time > 1.0):
            ui.over_time = time.time()
            _schedule(_hover_tick, HOVER_REST + 0.05)
            context.area.tag_redraw()
        if over is not None and (x, y) != ui.over_at:
            ui.over_at = (x, y)
            context.area.tag_redraw()
        ui.over = over
        drop=getattr(ui,"drop_at",None)
        if drop:
            if abs(x-drop[0])+abs(y-drop[1])>3:ui.drop_at=None
            elif key and key[0] in ("selectlayer","amount","choice","visible","more"):key=None
        if key != ui.hover:
            ui.hover = key
            context.area.tag_redraw()
        if key or _in_panel(x,y) or over is not None:_focus_preview(ui)
        return 0 if _in_panel(x, y) or key or over is not None or _has_auxiliary_tool() else -1

    def invoke(self, context, event):
        _here(context)
        if not _panel_ready(context):return {"PASS_THROUGH"}
        _focus_preview(ui)
        settings = context.scene.crypto_color
        x, y = event.mouse_region_x, event.mouse_region_y
        if ui.sheet and not _inside(ui.sheet_box,x,y):
            ui.sheet=ui.sheet_box=ui.press=None
            if (not _in_panel(x,y) and _find(x,y)[0] is None
                    and _mask_at(context,x,y) is None):
                _dismiss_empty_tool()
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}
        if ui.pick is not None and not _in_panel(x, y):
            if not _take_pick(context, x, y):
                _stop_pick()
                _dismiss_empty_tool()
            ui.press = None
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}
        key, data = _find(x, y)
        if key is None and not _in_panel(x, y):
            over = _mask_at(context, x, y)
            key = ("pick", over) if over is not None else None
            if key is None and _has_auxiliary_tool():
                _dismiss_empty_tool()
                ui.press=None
                context.area.tag_redraw()
                return {"RUNNING_MODAL"}
        if not _begin_panel_edit(context,key):
            return {"CANCELLED"}
        ui.drop_at=None
        ui.press_version = ops.mask_map_version
        ui.press, ui.press_data, ui.mouse = key, data, (x, y)
        ui.reset_latch=({h[0][1] for h in ui.hits if h[0][0]=="reset"}
                        if key and key[0] in DRAG_KEYS else None)
        ui.press_at_xy=(x,y)
        if key and ("thumb",)+key in ui.button_keys:
            if ("thumb",)+key in ui.anim.hovered:_kick_bubble(("thumb",)+key,42.)
        ui.row_drag=None
        if key and (key[0]=="mark" or (key[0] in ("eye","visible") and data=="mute_row")):
            if key[0]=="visible" or _object_input_valid(context,key):
                ui.row_drag=_RowDrag(settings,key)
                ui.row_drag.move(settings,y)
            else:ui.press=None
        ui.switch_drag=None
        if key and key[0] in SWITCH_KEYS and data is not None:
            ui.switch_drag=(data[0],data[0],False)
            _kick_bubble(key,38.,preset=motion.SWITCH_IMPULSE)
        if key and (key[0] in {"gpoint","hstart","hend","hstop","gcolor","gpick","stopcolor","amount"}
                    or key[0]=="number" and key[-1] in {"alpha","alpha_a","alpha_b"}):
            _kick_bubble(key,42.)
        if key and key[0]=="tab":
            ui.tab_moved=False
            left,width,last=ui.tab_limits
            visual=ui.tab_visual
            selected=visual if abs((x-left)/width-.5-visual)<=.5 else key[1]
            ui.tab_offset=x-left-(selected+.5)*width
            _kick_bubble(("tab",))
        if key and key[0] in DRAG_KEYS:
            if not getattr(ui,"gesture",None):ui.gesture=motion.Gesture(ui.anim,native)
            ui.gesture.grab(key,x,y,ui.overlay_scale,ui.hits)
        if key and key[0] in ("gpoint","hstop","hstart","hend"):
            path=key[1:-1] if key[0]=="gpoint" else ui.edit
            which={"hstart":"color_a","hend":"color_b"}.get(key[0],key[-1])
            token=(path,which)
            last,at,lx,ly=getattr(ui,"stop_click",(None,0,0,0))
            now=time.monotonic()
            ui.stop_click=(token,now,x,y)
            if token==last and now-at<0.36 and abs(x-lx)+abs(y-ly)<10:
                ui.stop_click=(None,0,0,0)
                ui.press=None
                ui.stop=which
                ui.target=_point(path,which)[:2]
                _later(lambda:bpy.ops.wm.call_panel(name="CCB_PT_picker",keep_open=True))
                return {"RUNNING_MODAL"}
        if key==("graph",):
            try:
                drag_preview.begin(context,ui,None,('picture',),adjustment='curves')
            except (RuntimeError,ValueError,BufferError,MemoryError,ImportError) as exc:
                ui.drag_preview=None
                print('CryptoFiner curve preview unavailable:',exc)
            if not _change_curve(context.scene,data,x,y,True,event.ctrl or event.alt):ui.press=None
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}
        _begin_fill_control(context,settings,key)
        if key and key[0] in ("sv","huebar"):
            ui.press_value=tuple(_owner(settings,key[1:]).color_a)
            _paint_at(settings,key,x,y)
        elif key and key[0] in ("uvscale","uvrotate"):
            g=_owner(settings,key[1:])
            cx,cy,matrix=data
            vx,vy=matrix@(x-cx,y-cy)
            ui.press_value=(g.image_scale,g.image_rotation)
            ui.press_data=(cx,cy,max(1e-7,math.hypot(vx,vy)),math.atan2(vy,vx),matrix)
        elif key and (key[0]=="level" or (key[0]=="number" and key[-1] in ("alpha","alpha_a","alpha_b"))):
            ui.scrub_owner=("picture",) if key[0]=="level" else key[1:-1]
            ui.press_value=getattr(_owner(settings,ui.scrub_owner),key[-1])
            ui.press_moved=False
        elif key and key[0]=="amount":
            ui.press_value=_owner(settings,key[1:]).opacity
            ui.press_moved=False
        elif key and key[0]=="selectlayer":
            owner=_owner(settings,key[1:-1])
            ui.press_at_xy=(x,y)
            ui.press_value=ui.drag_target=int(key[-1][6:])
            ui.drag_count=len(owner.layers)
            ui.drag_layer=owner.layers[ui.press_value].as_pointer()
            ui.landing=None
            ui.drag_slot=ui.press_value
            ui.drag_scroll=ui.scroll
            ui.drag_time=ui.anim.now()
            ui.press_moved=False
            ui.wheel_main=ui.reveal=None
        elif key and key[0]=="uvdrag":
            g=_owner(settings,key[1:])
            if g is None or g.paint!="IMAGE":
                ui.press=ui.image_move=None
            else:
                x0,y0,x1,y1=_frame_on_screen(context)
                matrix,_,_=_uv_frame(context,settings,key[1:])
                ui.press_value=(g.image_x,g.image_y)
                ui.press_data=matrix/np.maximum(1.,(x1-x0,y1-y0))
        elif key and key[0] == "wipe":
            ui.press_value = ui.wipe
            x0,_,x1,_=_frame_on_screen(context)
            ui.wipe_offset=x-(x0+(x1-x0)*ui.wipe)
            _kick_bubble(key,42.)
        elif key and key[0] in ("hline", "gbar"):  # a new point, and it can be dragged at once
            path = ui.edit if key[0] == "hline" else key[1:]
            ui.edit = path
            gradient = _owner(settings, path)
            t = data if key[0] == "hline" else (x - data[0]) / data[1]
            if len(gradient.stops) < grade.MAX_STOPS:
                _begin_drag_preview(context, settings, gradient)
            which = _new_stop(context.scene, gradient, min(max(t, 0.01), 0.99))
            ui.press = None
            if which is not None:
                ui.stop, ui.press_new, ui.press_value = which, True, gradient.stops[which].position
                ui.press = ("hstop", which) if key[0] == "hline" else ("gpoint",) + path + (which,)
                if not getattr(ui,"gesture",None):ui.gesture=motion.Gesture(ui.anim,native)
                ui.gesture.grab(ui.press,x,y,ui.overlay_scale,ui.hits)
        elif key and key[0] in ("hstop", "gpoint"):
            if key[0] == "gpoint":
                ui.edit = key[1:-1]
            gradient = _owner(settings, ui.edit)
            _begin_drag_preview(context, settings, gradient)
            ui.stop, ui.press_new = key[-1], False
            if isinstance(key[-1], int):
                ui.press_value = gradient.stops[key[-1]].position
            else:
                ui.press_value=getattr(gradient,"pos_"+key[-1][-1])
        elif key and key[0] in HANDLES:
            gradient = _edited(settings)
            ui.press_value = (gradient.angle, gradient.scale, tuple(gradient.offset))
            _begin_drag_preview(context, settings, gradient)
            then_key, then = ui.last_click
            now = time.time()
            ui.last_click = (key, now)
            if key[0] == "hstart":
                ui.stop = "color_a"
            elif key[0] == "hend":
                ui.stop = "color_b"
            elif then_key == key and now - then < 0.35:  # the middle, twice: back to the object's centre
                ui.drag_preview = None
                gradient.offset = (0.0, 0.0)
                gradient.scale = 100.0
                ui.press = None
                _undo_step()
        elif key and key[0] == "slider":
            place = key[1:-3] if "stop" in key else key[1:-1]
            if place[-1] in ("ramp", "grad1", "grad2"):
                ui.edit = place
            ui.slider_t=None
            ui.press_value = ui.press_free = _get_slider(settings, key)
            ui.original_values={it.name:getattr(it,key[-1]) for it in _targets(settings,key)}
            ui.press_at, ui.press_moved = x, False
            then_key, then = ui.last_click
            now = time.time()
            ui.last_click = (key, now)
            if then_key == key and now - then < 0.35:  # double click: back to the start
                owner = _owner(settings, key[1:-1])
                _set_slider(settings,key,_display(key[-1],owner.bl_rna.properties[key[-1]].default))
                ui.press_data = None
        context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def modal(self, context, event, tweak):
        _here(context)
        if ui.size_hidden:return {"CANCELLED"}
        settings = context.scene.crypto_color
        x, y = event.mouse_region_x, event.mouse_region_y
        key = ui.press
        if key and key[0] in DRAG_KEYS and getattr(ui,"gesture",None) and (x,y)!=ui.mouse:
            ui.gesture.sample(key,x,y)
        if key and key[0] in ("sv","huebar","graph"):
            x0,y0,w,h=ui.press_data[:4]
            ui.gesture.resist(x-max(x0,min(x0+w,x)),0 if key[0]=="huebar" else y-max(y0,min(y0+h,y)))
        if ui.row_drag:
            if ui.press_version==ops.mask_map_version and not ops.rendering():
                ui.row_drag.move(settings,y)
        elif key==("graph",):
            if event.type in {"MOUSEMOVE","INBETWEEN_MOUSEMOVE"}:
                _change_curve(context.scene,ui.press_data,x,y)
        elif key and key[0] in SWITCH_KEYS and getattr(ui,"switch_drag",None):
            original,_,moved=ui.switch_drag
            dx=x-ui.press_at_xy[0]
            moved=moved or abs(dx)>3*ui.overlay_scale
            travel=ui.press_data[1]
            position=_switch_position(original,dx,travel)
            ui.switch_drag=(original,position,moved)
            ui.gesture.resist((original-position)*travel+dx)
            ui.gesture.edge_x=2*position-1
        elif key and key[0] in ("sv","huebar"):_paint_at(settings,key,x,y)
        elif key and key[0] in ("uvscale","uvrotate"):
            g=_owner(settings,key[1:])
            cx,cy,r,a,matrix=ui.press_data
            vx,vy=matrix@(x-cx,y-cy)
            if key[0]=="uvscale":
                _set_fill_value(settings,key[1:],g,"image_scale",max(1.,min(2000.,ui.press_value[0]*math.hypot(vx,vy)/r)))
            else:
                angle=ui.press_value[1]+math.degrees(math.atan2(vy,vx)-a)
                _set_fill_value(settings,key[1:],g,"image_rotation",(angle+180)%360-180)
        elif key and (key[0]=="level" or (key[0]=="number" and key[-1] in ("alpha","alpha_a","alpha_b"))):
            dx=x-ui.press_at_xy[0]
            ui.press_moved|=abs(dx)>2
            if ui.press_moved:
                lo,hi=(.1,5.) if key[-1]=="level_middle" else (0.,100.)
                delta=dx/(124*ui.overlay_scale)*(.1 if event.shift else 1.)
                if key[-1]=="level_middle":
                    val=_ununit(_unit(ui.press_value,lo,hi,1.)+delta,lo,hi,1.,event.shift)
                else:val=ui.press_value+delta*(hi-lo)
                raw=delta+_unit(ui.press_value,lo,hi,1. if key[-1]=="level_middle" else None)
                ui.gesture.resist((raw-min(1.,max(0.,raw)))*124*ui.overlay_scale)
                path = ui.scrub_owner
                if path[-2:-1]==("stop",):
                    path = path[:-2]
                _set_fill_value(settings,path,_owner(settings,ui.scrub_owner),key[-1],max(lo,min(hi,val)))
        elif key and key[0]=="amount":
            dx=x-ui.press_at_xy[0]
            ui.press_moved=ui.press_moved or abs(dx)>2
            g=_owner(settings,key[1:])
            if g and ui.press_moved:
                width=ui.press_data[1]
                amount=(ui.press_value+10*dx/width if event.shift else ui.press_value+100*dx/width)
                ui.gesture.resist((amount-max(0,min(100,amount)))*width*.01)
                _set_fill_value(settings,key[1:],g,"opacity",min(100,max(0,round(amount,1))))
        elif key and key[0]=="tab":
            ui.tab_moved|=abs(x-ui.press_at_xy[0])>4
            if ui.tab_moved:
                ui.anim.aim_tab(_tab_position(x),dragging=True)
        elif key and key[0]=="selectlayer":
            if abs(y-ui.press_at_xy[1])>max(3.,ui.press_data[1]*.07):ui.press_moved=True
            if ui.press_moved:
                slot=_drag_target(y)
                ui.gesture.resist(x-ui.press_at_xy[0],(slot-max(0,min(ui.drag_count-1,slot)))*ui.press_data[1])
        elif key and key[0]=="uvdrag":
            g=_owner(settings,key[1:])
            if g is not None:
                dx,dy=ui.press_value
                du,dv=ui.press_data@(x-ui.press_at_xy[0],y-ui.press_at_xy[1])
                props.muted=True
                try:
                    g.image_x=dx+100*du
                    g.image_y=dy+100*dv
                finally:props.muted=False
                if not drag_preview.move(context.scene,ui,g):
                    if str(key[-1]).startswith("layer:"):
                        grade.request_fill(context.scene,key[1:])
                    else:
                        grade.request(context.scene)
        elif key and key[0] == "wipe":
            x0, _y0, x1, _y1 = _frame_on_screen(context)
            ui.pointer=(x,y)
            pointer=x-ui.wipe_offset
            ui.wipe=min(1.,max(0.,(pointer-x0)/max(x1-x0,1.)))
            ui.gesture.resist(pointer-min(x1,max(x0,pointer)))
        elif key and key[0] == "hstop":
            if ui.line:
                _move_stop(_edited(settings), key[1], _along(x, y)[0])
        elif key and key[0] == "gpoint":
            ui.gesture.resist(x-min(ui.press_data[0]+ui.press_data[1],max(ui.press_data[0],x)))
            if ui.press_new or abs(x-ui.press_at_xy[0])>2:
                _move_stop(_owner(settings, key[1:-1]), key[-1], (x - ui.press_data[0]) / ui.press_data[1])
        elif key and key[0] in HANDLES:
            if (x, y) == ui.mouse and event.type not in {"LEFT_SHIFT", "RIGHT_SHIFT"}:
                return {"RUNNING_MODAL"}
            _move_handle(context, settings, key[0], x, y, event.shift)
        elif key and key[0] == "slider" and ui.press_data:
            _tx, tw, low, high, fmt = ui.press_data
            ui.press_moved = ui.press_moved or abs(x - ui.press_at) > 2  # a hand shakes on a click
            if ui.press_moved:
                # Past the end the handle waits for the mouse to come back to it.
                d=_axis(_owner(settings,key[1:-1]),key[-1],low,high)
                if not hasattr(ui,"slider_t") or ui.slider_t is None:ui.slider_t=_unit(ui.press_value,low,high,d)
                ui.slider_t+=(x-ui.mouse[0])/tw*(FINE if event.shift else 1.)
                ui.gesture.resist((ui.slider_t-min(1.,max(0.,ui.slider_t)))*tw)
                ui.gesture.edge_x=max(-1.,min(1.,2*ui.slider_t-1))
                value=_ununit(ui.slider_t,low,high,d,event.shift)
                # A typed value may lie past the track, it doesn't jump back at the first move.
                low, high = min(low, ui.press_value), max(high, ui.press_value)
                _set_slider(settings, key, min(max(_snap(value, fmt), low), high))
        ui.mouse = (x, y)
        context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def exit(self, context, cancel):
        _here(context)
        key, ui.press = ui.press, None
        drag,ui.row_drag=ui.row_drag,None
        switch_drag=getattr(ui,"switch_drag",None)
        ui.switch_drag=None
        state = getattr(ui,"drag_preview",None)
        if state and state.get("control") and "released" not in state and key!=("graph",):
            if cancel:
                if state['current'] is None:drag_preview.finish(context.scene,ui,request=False)
                else:ui.drag_preview = None
            else:
                drag_preview.finish(context.scene,ui)
        ui.reset_latch=None
        if drag:
            invalid=(ui.press_version!=ops.mask_map_version or ops.rendering()
                     or (drag.anchor[0]!="visible" and not _object_input_valid(context,drag.anchor)))
            drag.finish(context,cancel or invalid)
            context.area.tag_redraw()
            return
        if key and key[0] in ("pick","mask","mark_all","eye") and not _object_input_valid(context,key):
            return
        if key and key[0] in DRAG_KEYS and getattr(ui,"gesture",None):
            ui.gesture.sample(key,*ui.mouse,release=True)
        if key is None:
            return
        if not cancel and ("thumb",)+key in ui.anim.hovered:
            _kick_bubble(("thumb",)+key,54.)
        if key[0]=="tab":
            _kick_bubble(("tab",))
        elif key[0] in SWITCH_KEYS and switch_drag:
            _kick_bubble(key,52.,preset=motion.SWITCH_IMPULSE)
        elif key[0]=="wipe":
            if not cancel:_kick_bubble(key,54.)
        elif key[0]=="slider":
            _kick_bubble(key)
        elif not cancel and key in getattr(ui,"button_keys",()) and _find(*ui.mouse)[0]==key:
            _kick_bubble(key)
        _here(context)
        settings = context.scene.crypto_color
        if key==("graph",):
            ui.curve_scene=None
            if cancel:grade.set_curve(context.scene,ui.press_value)
            else:
                value=json.dumps(ui.curve_data)
                grade.set_curve(context.scene,value)
                drag_preview.finish(context.scene,ui,request=False)
                if value!=ui.press_value:_undo_step()
            if cancel:ui.drag_preview=None
            ui.curve_data=None
        elif key[0] in ("sv","huebar"):
            if cancel:_owner(settings,key[1:]).color_a=ui.press_value
            else:_undo_step()
        elif key[0] in ("uvscale","uvrotate"):
            g=_owner(settings,key[1:])
            if cancel and g:g.image_scale,g.image_rotation=ui.press_value
            elif g:_undo_step()
        elif getattr(ui,"press_moved",False) and (key[0]=="level" or (key[0]=="number" and key[-1] in ("alpha","alpha_a","alpha_b"))):
            if cancel:setattr(_owner(settings,ui.scrub_owner),key[-1],ui.press_value)
            else:_undo_step()
        elif key[0]=="amount":
            g=_owner(settings,key[1:])
            if not g:return
            if cancel:
                if g.opacity!=ui.press_value:g.opacity=ui.press_value
            elif ui.press_moved:
                if g.opacity!=ui.press_value:_undo_step()
            else:
                ui.target,ui.number=(key[1:],"opacity"),("Opacity","%.1f%%")
                _number_entry(settings)
        elif key[0]=="selectlayer" and ui.press_moved:
            _finish_reorder(context,key,cancel)
        elif key[0]=="uvdrag":
            g=_owner(settings,key[1:])
            if cancel and g:
                g.image_x,g.image_y=ui.press_value
                ui.image_move=None
            elif g and (g.image_x,g.image_y)!=ui.press_value:
                _undo_step()
        elif key[0] == "wipe":
            if cancel:
                ui.wipe = ui.press_value
        elif key[0] in ("hstop", "gpoint"):
            if cancel:
                ui.drag_preview = None
            else:
                drag_preview.finish(context.scene, ui)
            gradient = _owner(settings, ui.edit) if ui.edit else None
            which = key[-1]
            if gradient is not None and which in ("color_a","color_b"):
                prop="pos_"+which[-1]
                if cancel:setattr(gradient,prop,ui.press_value)
                elif getattr(gradient,prop)!=ui.press_value:_undo_step()
            elif isinstance(which, int) and gradient is not None and which < len(gradient.stops):
                if cancel and ui.press_new:
                    _remove_stop(context.scene, gradient, which)
                elif cancel:
                    gradient.stops[which].position = ui.press_value
                elif ui.press_new or gradient.stops[which].position != ui.press_value:
                    _undo_step()
        elif key[0] in HANDLES:
            gradient = _edited(settings)
            changed=gradient is not None and (gradient.angle,gradient.scale,tuple(gradient.offset))!=ui.press_value
            if cancel and gradient is not None:
                preview=getattr(ui,"drag_preview",None)
                if preview and preview["current"] is None:drag_preview.finish(context.scene,ui,request=False)
                else:ui.drag_preview = None
                if changed:gradient.angle, gradient.scale, gradient.offset = ui.press_value
            else:
                drag_preview.finish(context.scene, ui)
                if changed:_undo_step()
        elif key[0] == "slider":
            if cancel:
                old=getattr(ui,"original_values",{})
                if old:_batch_adjust(settings,((it,key[-1],old[it.name]) for it in settings.items if it.name in old))
                else:_set_slider(settings,key,ui.press_value)
            else:
                if ui.press_data and not ui.press_moved:
                    _click_slider(context, settings, key)
                old=getattr(ui,"original_values",{})
                if _get_slider(settings,key)!=ui.press_value or any(
                        it.name in old and getattr(it,key[-1])!=old[it.name] for it in settings.items):
                    _undo_step()
            ui.original_values={}
        elif key[0] in SWITCH_KEYS and switch_drag and switch_drag[2]:
            original,position,_=switch_drag
            if not cancel and (position>=.5)!=bool(original):_act(context,key)
        elif key[0]=="tab":
            if ui.tab_moved:
                dest=("picture","mask","layers").index(ui.tab) if cancel else int(_tab_position(ui.mouse[0])+.5)
                ui.anim.aim_tab(dest)
                ui.gesture.key=("tab",dest)
                if not cancel:_act(context,("tab",dest))
            elif not cancel:
                hit=_find(*ui.mouse)[0]
                if hit and hit[0]=="tab":
                    ui.anim.aim_tab(hit[1])
                    _act(context,hit)
        elif key[0] == "pick":
            if not cancel:
                ui.keep_hover=time.perf_counter()+.12
                _act(context, key)
        elif not cancel and _find(*ui.mouse)[0] == key:
            _act(context, key)
        context.area.tag_redraw()


class CCB_GGT_panel(bpy.types.GizmoGroup):
    bl_idname = "CCB_GGT_panel"
    bl_label = "Crypto Color Panel"
    bl_space_type = "IMAGE_EDITOR"
    bl_region_type = "WINDOW"
    bl_options = {"PERSISTENT", "SHOW_MODAL_ALL"}

    @classmethod
    def poll(cls, context):
        image = getattr(context.space_data, "image", None)
        return image is not None and image.type in ("RENDER_RESULT", "COMPOSITING")  # the viewer: 5.3 and on

    @classmethod
    def setup_keymap(cls, keyconfig):
        km = keyconfig.keymaps.new(name=cls.bl_label, space_type="IMAGE_EDITOR", region_type="WINDOW")
        km.keymap_items.new("gizmogroup.gizmo_tweak", "LEFTMOUSE", "PRESS", any=True)
        return km

    def setup(self, context):
        gizmo = self.gizmos.new(CCB_GT_panel.bl_idname)
        gizmo.use_draw_modal = True


def _scroll_offset(channel,target,limit,scope):
    # Interpolate wheel input only. Tab changes and automatic reveals stay immediate.
    target=min(limit,max(0.,target))
    key=(ui.region,"wheel",channel,scope)
    if getattr(ui,"wheel_"+channel,None)!=key:
        ui.anim.snap(key,target)
        return target
    value=_ease(key,target)
    if value==target:setattr(ui,"wheel_"+channel,None)
    return min(limit,max(0.,value))

def _wheel(channel,scope):
    setattr(ui,"wheel_"+channel,(ui.region,"wheel",channel,scope))

class CCB_OT_panel_scroll(bpy.types.Operator):
    bl_idname = "crypto_color.panel_scroll"
    bl_label = "Scroll Panel"
    bl_options = {"INTERNAL"}

    step: bpy.props.IntProperty()

    @classmethod
    def poll(cls,context):
        return (context.region is not None and context.region.type=="WINDOW"
                and context.area is not None and context.area.type=="IMAGE_EDITOR"
                and context.space_data.show_gizmo and CCB_GGT_panel.poll(context))

    def invoke(self,context,event):
        _here(context)
        if not _panel_ready(context):return {"PASS_THROUGH"}
        x,y=event.mouse_region_x,event.mouse_region_y
        ui.pointer=(x,y)
        if not _in_panel(x,y):return {"PASS_THROUGH"}
        if ui.sheet and not _inside(ui.sheet_box,x,y):return {"PASS_THROUGH"}
        return self.execute(context)

    def execute(self, context):
        _here(context)
        if not _panel_ready(context):return {"PASS_THROUGH"}
        if not _in_panel(*ui.pointer):return {"PASS_THROUGH"}
        ui.reveal=None
        if ui.sheet:
            _wheel("menu",ui.sheet[0])
            ui.sheet_scroll=min(ui.sheet_scroll_max,max(0,ui.sheet_scroll+self.step*3))
        elif _inside(ui.side_box,*ui.pointer):
            _wheel("side",ui.inspector)
            ui.side_scroll=min(ui.side_scroll_max,max(0,ui.side_scroll+self.step*42*ui.overlay_scale))
        elif (ui.tab=="mask" and len(context.scene.crypto_color.items)>MASK_ROWS
              and (hit:=_find(*ui.pointer)[0]) and hit[0] in ("mask", "mark", "eye", "list")):
            _wheel("objects","mask")
            ui.list_top=min(len(context.scene.crypto_color.items)-MASK_ROWS,max(0,ui.list_top+self.step))
        elif not ui.folded:
            _wheel("main",ui.tab)
            ui.scroll=min(ui.scroll_max,max(0.,ui.scroll+self.step*40*ui.overlay_scale))
        context.area.tag_redraw()
        return {"FINISHED"}


def _selected(context):
    settings = context.scene.crypto_color
    return settings.items[settings.index] if settings.index < len(settings.items) else None


def _target(context):
    """The property group and colour the open dialog works on."""
    path, prop = ui.target
    return _owner(context.scene.crypto_color, path), prop


class CCB_OT_enter_hex(bpy.types.Operator):
    bl_idname = "crypto_color.enter_hex"
    bl_label = "Mask Color"
    bl_description = "Enter a hexadecimal color value"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    value: bpy.props.StringProperty(name="Hex", description="Example: #FF0032")

    def invoke(self, context, event):
        owner, prop = _target(context)
        if owner is None:
            return {"CANCELLED"}
        self.value = _hex(getattr(owner, prop))
        title = "Bloom Tint" if prop == "glare_tint" else self.bl_label
        return context.window_manager.invoke_props_dialog(self, width=220, title=title)

    def draw(self, context):
        self.layout.activate_init = True  # the hex can be typed right away
        self.layout.prop(self, "value")

    def execute(self, context):
        code = self.value.strip().lstrip("#")
        owner, prop = _target(context)
        try:
            rgb = ops.hex_color(code)
            if owner is None or len(code) != 6:
                raise ValueError
        except ValueError:
            self.report({"ERROR"}, "Enter six hexadecimal digits, e.g. #FF0032")
            return {"CANCELLED"}
        setattr(owner, prop, rgb)
        return {"FINISHED"}


class CCB_Swatch(bpy.types.PropertyGroup):
    color:bpy.props.FloatVectorProperty(size=3,subtype="COLOR_GAMMA",min=0,max=1)


class CCB_Palette(bpy.types.PropertyGroup):
    custom:bpy.props.BoolProperty(default=False)
    colors:bpy.props.CollectionProperty(type=CCB_Swatch)


class CCB_OT_add_swatch(bpy.types.Operator):
    """Choose a palette color independently of the active gradient stop."""
    bl_idname="crypto_color.add_swatch"
    bl_label="Add Color"
    bl_options={"INTERNAL","UNDO"}

    color:bpy.props.FloatVectorProperty(name="Color",size=3,subtype="COLOR_GAMMA",
                                        min=0,max=1,options={"SKIP_SAVE"})

    def invoke(self,context,event):
        return context.window_manager.invoke_props_dialog(self,width=240,title="Add Color",confirm_text="Add")

    def draw(self,context):
        self.layout.template_color_picker(self,"color",value_slider=True)
        self.layout.prop(self,"color",text="")
        self.layout.prop(self,"color",expand=True,text="")
        self.layout.label(text=_hex(self.color))

    def execute(self,context):
        if not _edit_palette(context.scene.crypto_color,"add",rgb=tuple(self.color)):
            return {"CANCELLED"}
        _redraw()
        return {"FINISHED"}


class CCB_OT_swatch_menu(bpy.types.Operator):
    bl_idname="crypto_color.swatch_menu"
    bl_label="Palette Actions"
    bl_options={"INTERNAL"}

    @classmethod
    def poll(cls,context):
        return CCB_OT_panel_scroll.poll(context)

    def invoke(self,context,event):
        _here(context)
        if not _panel_ready(context) or ui.press or ui.sheet or ui.entry or ui.pick is not None:
            return {"PASS_THROUGH"}
        x,y=event.mouse_region_x,event.mouse_region_y
        key,_=_find(x,y)
        if not key or key[0] not in {"gcolor","gpick"}:return {"PASS_THROUGH"}
        items=[("remove","Remove Color")] if key[0]=="gcolor" else []
        if context.scene.ccb_palette.custom:items.append(("restore","Reset Palette"))
        if not items:return {"PASS_THROUGH"}
        ui.pointer=(x,y)
        _menu(key,"Palette",items)
        context.area.tag_redraw()
        return {"FINISHED"}


class CCB_OT_stop_remove(bpy.types.Operator):
    bl_idname = "crypto_color.stop_remove"
    bl_label = "Delete Stop"
    bl_description = "Remove the selected gradient stop"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    @classmethod
    def poll(cls, context):
        gradient = _edited(context.scene.crypto_color)
        return gradient is not None and isinstance(_chosen(gradient), int)

    def execute(self, context):
        _remove_stop(context.scene, _edited(context.scene.crypto_color), ui.stop)
        _redraw()
        return {"FINISHED"}


class CCB_OT_pick_cancel(bpy.types.Operator):
    bl_idname = "crypto_color.pick_cancel"
    bl_label = "Cancel Eyedropper or Blend Preview"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        if not context.region or context.region.type!="WINDOW":return False
        view=_views.get(context.region.as_pointer())
        return bool(view and (view.pick is not None or _blend_menu(view)))

    def execute(self, context):
        _here(context)
        if _blend_menu(ui):
            ui.sheet=ui.sheet_box=ui.hover=ui.blend_shown=None
        else:_stop_pick()
        _redraw()
        return {"FINISHED"}


class CCB_OT_apply_to_marked(bpy.types.Operator):
    bl_idname = "crypto_color.apply_to_marked"
    bl_label = "Apply to Selected"
    bl_description = "Copy adjustments to checked masks"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    def execute(self, context):
        settings = context.scene.crypto_color
        source = _selected(context)
        if source is None:
            return {"CANCELLED"}
        targets=_marked(settings)
        if not targets:return {"CANCELLED"}
        changes=dict(_draft(settings))
        if not changes:
            if _mixed_group(settings):return {"CANCELLED"}
            changes={prop:getattr(source,prop) for prop in TUNE_FIELDS}
        props.muted=True
        try:
            for target in targets:
                for prop,val in changes.items():setattr(target,prop,val)
        finally:props.muted=False
        _draft(settings).clear()
        ui.pending_applied=True
        grade.request(context.scene)
        label=next(iter(changes)).replace("_"," ").title() if len(changes)==1 else "Settings"
        _feedback("O07",label+" applied to "+(" and ".join(it.name for it in targets) if len(targets)<=2 else str(len(targets))+" objects")+".")
        return {"FINISHED"}


class CCB_OT_choose(bpy.types.Operator):
    bl_idname="crypto_color.choose"
    bl_label="Select"
    bl_options={"UNDO","INTERNAL"}
    value:bpy.props.StringProperty()
    add:bpy.props.BoolProperty(default=False,options={"SKIP_SAVE"})

    def execute(self,context):
        scene=context.scene
        settings=scene.crypto_color
        if self.add:
            if self.value not in {"SOLID","GRADIENT","IMAGE"} or not hasattr(ui,"layer_base"):
                return {"CANCELLED"}
            base=ui.layer_base
            owner=_owner(settings,base)
            if owner is None:return {"CANCELLED"}
            props.muted=True
            try:
                g=owner.layers.add()
                g.paint=self.value
                g.enabled=True
                g.opacity=100
                g.mode="NORMAL"
                owner.layer_index=len(owner.layers)-1
                path=base+("layer:%d"%owner.layer_index,)
            finally:
                props.muted=False
            _inspect(settings,path)
            if base[0]=="mask":ui.scroll=0
        else:
            path,prop=ui.target
            owner=_owner(settings,path)
            if owner is None:return {"CANCELLED"}
            definition=owner.bl_rna.properties.get(prop)
            if not definition or definition.type!="ENUM" or self.value not in dict(_choices(definition)):
                return {"CANCELLED"}
            if prop == "paint" and path[0] != "bg":
                # The request below synchronizes this change after _inspect.
                was_muted = props.muted
                props.muted = True
                try:
                    owner.paint = self.value
                finally:
                    props.muted = was_muted
            else:
                setattr(owner,prop,self.value)
            if prop=="fill_type":
                ui.edit=path+("ramp",) if self.value=="GRADIENT" else None
            if prop=="paint":_inspect(settings,path)
            if prop=="kind":ui.edit=path
        ui.stop="color_a"
        grade.request(scene)
        _redraw()
        return {"FINISHED"}


class CCB_OT_browse_output(bpy.types.Operator):
    bl_idname="crypto_color.browse_output"
    bl_label="Choose Output Directory"
    directory:bpy.props.StringProperty(subtype="DIR_PATH")
    filter_folder:bpy.props.BoolProperty(default=True,options={"HIDDEN"})
    def invoke(self,context,event):
        self.directory=bpy.path.abspath(context.scene.crypto_color.out_dir)
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}
    def execute(self,context):
        if not self.directory:return {"CANCELLED"}
        context.scene.crypto_color.out_dir=self.directory
        _redraw()
        return {"FINISHED"}


class CCB_OT_load_image(bpy.types.Operator):
    bl_idname="crypto_color.open_texture"
    bl_label="Open image"
    bl_options={"UNDO","INTERNAL"}
    filepath:bpy.props.StringProperty(subtype="FILE_PATH")
    filter_glob:bpy.props.StringProperty(default="*.png;*.jpg;*.jpeg;*.tif;*.tiff;*.exr;*.webp;*.bmp;*.tga;*.hdr",options={"HIDDEN"})
    def invoke(self,context,event):
        self.target_path=ui.target[0]
        self.scene_name=context.scene.name
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}
    def execute(self,context):
        if context.scene.name!=getattr(self,"scene_name",context.scene.name):
            return {"CANCELLED"}
        g=_owner(context.scene.crypto_color,getattr(self,"target_path",ui.target[0]))
        if not g or g.paint!="IMAGE":return {"CANCELLED"}
        try:
            candidate=bpy.data.images.load(self.filepath,check_existing=True)
            if not all(candidate.size):raise ValueError("Empty image")
            g.image=candidate
            ui.upload_error=None
            _inspect(context.scene.crypto_color,getattr(self,"target_path",ui.target[0]))
        except (RuntimeError,ValueError,OSError) as err:
            ui.upload_error=getattr(self,"target_path",ui.target[0])
            _redraw()
            return {"CANCELLED"}
        _redraw()
        return {"FINISHED"}


class CCB_PT_picker(bpy.types.Panel):
    """The full colour picker, opened from the panel's swatch."""
    bl_idname = "CCB_PT_picker"
    bl_label = "Color"
    bl_space_type = "TOPBAR"
    bl_region_type = "HEADER"
    bl_ui_units_x = 14

    def draw(self, context):
        owner, prop = _target(context)
        if owner:
            self.layout.template_color_picker(owner, prop, value_slider=True)
            self.layout.prop(owner, prop, text="")
            self.layout.prop(owner,prop,expand=True,text="")
            self.layout.operator("crypto_color.enter_hex", text="Hex    "+_hex(getattr(owner,prop)))


classes = (CCB_Swatch,CCB_Palette,CCB_OT_add_swatch,CCB_OT_swatch_menu,CCB_PreviewColor,CCB_PreviewBG,CCB_OT_browse_output,CCB_OT_edit_field,CCB_OT_load_image,CCB_OT_choose,CCB_GT_panel, CCB_GGT_panel, CCB_OT_panel_scroll, CCB_OT_enter_hex,
           CCB_OT_stop_remove, CCB_OT_pick_cancel, CCB_OT_apply_to_marked, CCB_PT_picker)


@persistent
def _on_load(*_):
    """What the panel remembers is about the file before."""
    global _preview_focus_region
    _preview_focus_region=None
    ui.edit = ui.over = ui.hover = ui.press = ui.pick = ui.clip_codes = ui.wipe = ui.wipe_pixels = None
    ui.clip = False
    _sleep_animation()
    ui.anim.reset()
    ui.row_springs={}
    ui.button_keys=set()
    _gpu.pop("bg_plan",None)
    _gpu.pop("bg_front",None)
    _gpu.pop("bg_buffer",None)
    _gpu.pop("bg_stamp",None)
    ui.uv_frame=None
    ui.tab = "picture"
    ui.drag_preview = None
    ui.pending_actions = set()
    ui.copy_start = ui.copy_end = None
    drag_preview.clear_cache()
    _views.clear()
    ui.size_hidden=False
    ui.drawn_size=None
    ui.presented=None
    _close_inspector()
    ui.closing_side=ui.highlight=ui.last_sheet=ui.fading_sheet=ui.swap_state=None
    ui.picker_memory={}
    ui.entry=ui.exiting=ui.gesture=ui.adjustments=None
    ui.sheet=ui.blend_bridge=ui.blend_shown=None
    ui.image_move=None
    ui.places = {}
    ui.flash = (None, 0.0)
    ui.list_top = 0
    ui.scroll = 0.0
    ui.scroll_max = 0.0
    ui.box = (0, 0, 0, 0)
    ui.side_box=ui.sheet_box=None
    ui.feedback=()


_keys = []


@persistent
def _image_update(scene,depsgraph):
    from . import uv_preview
    if uv_preview.image_updates(depsgraph):
        for view in _views.values():view.image_rows=None
        drag_preview.clear_cache()


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.Scene.ccb_preview=bpy.props.PointerProperty(type=CCB_PreviewBG)
    bpy.types.Scene.ccb_palette=bpy.props.PointerProperty(type=CCB_Palette)
    bpy.app.handlers.load_post.append(_on_load)
    bpy.app.handlers.depsgraph_update_post.append(_image_update)
    bpy.app.handlers.composite_post.append(_preview_composite_finished)
    bpy.app.handlers.composite_cancel.append(_preview_composite_finished)
    keyconfig = bpy.context.window_manager.keyconfigs.addon
    if keyconfig:  # there is none without a window
        keymap = keyconfig.keymaps.new(name="Image", space_type="IMAGE_EDITOR")
        # Image Editor dispatch must work even while Blender has no highlighted
        # gizmo. The operator passes through outside the card to normal zoom.
        for wheel, step in (("WHEELUPMOUSE", -1), ("WHEELDOWNMOUSE", 1)):
            item=keymap.keymap_items.new("crypto_color.panel_scroll",wheel,"PRESS",head=True)
            item.properties.step=step
            _keys.append((keymap,item))
        _keys.append((keymap,keymap.keymap_items.new("crypto_color.swatch_menu","RIGHTMOUSE","PRESS",head=True)))
        for key in ("DEL", "BACK_SPACE"):
            _keys.append((keymap, keymap.keymap_items.new("crypto_color.stop_remove", key, "PRESS")))
        _keys.append((keymap, keymap.keymap_items.new("crypto_color.pick_cancel", "ESC", "PRESS")))


def unregister():
    global _preview_focus_region
    _preview_focus_region=None
    for tick in (_fade_tick, _hover_tick, _animate,_blink,_curve_tick,_preview_idle_tick):
        if bpy.app.timers.is_registered(tick):
            bpy.app.timers.unregister(tick)
    _sleep_animation()
    ui.anim.reset()
    for view in _views.values():
        view.drag_preview = view.blend_bridge = view.blend_shown = None
        view.anim.reset()
        view.button_keys=set()
    drag_preview.clear_cache()
    _percent_height.cache_clear()
    _width.cache_clear()
    _fit.cache_clear()
    for keymap, item in _keys:
        keymap.keymap_items.remove(item)
    _keys.clear()
    del bpy.types.Scene.ccb_palette
    del bpy.types.Scene.ccb_preview
    bpy.app.handlers.load_post.remove(_on_load)
    bpy.app.handlers.depsgraph_update_post.remove(_image_update)
    bpy.app.handlers.composite_post.remove(_preview_composite_finished)
    bpy.app.handlers.composite_cancel.remove(_preview_composite_finished)
    for c in reversed(classes):
        bpy.utils.unregister_class(c)

