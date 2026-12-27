"""Our own panel over the Image Editor: dark, neutral, round, with colour only in
the user's hexes.

Blender's panels can't be restyled, so this one is drawn with gpu and blf inside
a Gizmo. A gizmo gets hover, click and drag from Blender with no modal operator
running all the time. The color wheel uses the same cached GPU batch."""

import math
from collections import namedtuple
from types import SimpleNamespace
import json
import colorsys
import re
import os
import sys
import time

import blf
import bpy
from . import icons
import gpu
import numpy as np
from . import native, motion, updates, notices, managed_files
from . import foundations as design
from .foundations import (
    hexc, _tone, INK, ON_WHITE, PANEL, PILL, TRACK, TEXT, TEXT_DOWN, ACCENT_HOT, FILLED,
    ACCENT_DOWN, ALERT, ALERT_DOWN, THUMB_LINEAR, EDGE, LINE, MUTED, FAINT, PILL_ON,
    ROW, DETAIL_ROW, STOP_FIELD, STOP_FIELD_HOT, HOVER, ERROR, FIELD, FIELD_HOT,
    PROGRESS, NOTICE_DETAIL, GUIDE, CHANNEL_INK, WIDTH, EDITOR_MARGIN, PAD,
)
from bpy.app.handlers import persistent
from gpu_extras.batch import batch_for_shader

from . import grade, ops, props, drag_preview, selection_colors, output
from .ops import PASS_PROPS


from functools import lru_cache

DEFAULT_SCALE = 85 if sys.platform == "darwin" else 100
SCALE_OPTIONS = (70,75,80,85,90,95,100,110,120,125)
SPEED_OPTIONS = tuple((f"{v:g}",f"{v:g}×") for v in motion.ANIMATION_SPEEDS)
_session_preferences = SimpleNamespace(interface_scale=DEFAULT_SCALE, animation_speed="1", compare_magnet=True,
                                       show_tooltips=True, reduce_motion=False)
COMPARE_REACH_PX = 1200


def _preferences(context):
    # Standalone builds register without an AddonPreferences entry.
    addon=context.preferences.addons.get(__package__)
    return addon.preferences if addon else _session_preferences


def _set_preference(context,name,value):
    prefs=_preferences(context)
    if getattr(prefs,name)==value:return
    setattr(prefs,name,value)
    if prefs is not _session_preferences:context.preferences.is_dirty=True
    for view in _views.values():
        if name=="show_tooltips":
            view.tip=view.last_tip=view.tip_due=None
        elif name=="reduce_motion":
            view.anim.reduced=value
        elif name=="animation_speed":
            view.anim.set_speed(value)
        elif name=="interface_scale":
            view.presented=None
    _redraw()


def _scale_percent(context):
    return _preferences(context).interface_scale


def _set_scale(context,value):
    old=_scale_percent(context)
    if value==old:return
    _set_preference(context,"interface_scale",value)
    for view in _views.values():
        view.scroll*=value/old
        view.side_scroll*=value/old
        view.settings_scroll*=value/old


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
    ("vignette", "Strength", -100.0, 100.0, "%+.0f"),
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


PRIMARY=(*LIGHT_SLIDERS[:3],*TONE_SLIDERS,*COLOR_SLIDERS[:2],COLOR_SLIDERS[3],COLOR_SLIDERS[2])
LOCAL=tuple((k[2:],*rest) for k,*rest in PRIMARY if k not in {"g_brightness","g_whites","g_blacks"})
ADJUSTMENT_SPECS=frozenset((*PRIMARY,*LOCAL))
# Offset keeps its three-decimal input and global scope.
LEVEL_ADJUSTMENTS=LIGHT_SLIDERS[3:4]
SECTION_SLIDERS = {"light": (*PRIMARY,LIGHT_SLIDERS[4]), "mask_tune": LOCAL,
                   "levels": LEVEL_SLIDERS+LEVEL_ADJUSTMENTS, "effects": VIGNETTE_SLIDERS+GLARE_SLIDERS,
                   "tones": TONE_SLIDERS, "color": COLOR_SLIDERS}
CONFIG_FIELDS=("grade_view",)
MASK_SIZES={1:"All Objects",16:"16 px",64:"64 px",256:"256 px"}
FX_FIELDS=("grain","vignette_enabled","glare","glare_tint")+tuple(s[0] for s in SECTION_SLIDERS["effects"])
BG_FIELDS=("enabled","include_output","shadow_strength","paint","color_a","offset","color_b","kind","pos_a","pos_b","alpha_a","alpha_b","scale","angle")


def _changed(owner,fields):
    for name in fields:
        prop=owner.bl_rna.properties[name]
        current=getattr(owner,name)
        if getattr(prop,"is_array",False):
            if any(abs(a-b)>1e-6 for a,b in zip(current,prop.default_array)):return True
        elif current!=prop.default:return True
    return False
TUNE_FIELDS={q[0] for q in LOCAL}|{"feather"}
class State:
    """What the panel remembers between redraws; none of it belongs in the file."""

    def __init__(self):
        self.anim=motion.Runtime(native,lambda end:_request_redraw(self,end))

    slider_focus=None
    slider_grab=None
    slider_owner=None
    row_drag=None
    pass_gesture=None
    no_active=False
    clear_selection=False
    custom_mask_size=False
    storage_stamp=storage_request=storage_snapshot=storage_error=None
    storage_confirm=False
    unmatched=()
    upload_error=None
    channel="RGB"
    feedback=()
    preset_base=None
    preset_dirty=False
    entry = None
    inspector = None
    advanced = closing_advanced = advanced_box = advanced_position = advanced_hits = None
    advanced_folded = False
    settings_open = closing_settings = settings_folded = False
    settings_box = settings_position = settings_hits = settings_reveal = None
    settings_scroll = settings_scroll_max = 0.
    settings_room = 1.
    tool_order = ("inspector","advanced","settings")
    all_passes = None
    sheet = None
    preset_confirm = None
    sheet_box = None
    sheet_hits = None
    side_hits = handle_hits = None
    sheet_scroll = 0
    sheet_scroll_max = 0
    sheet_row_height = 0
    main_room = side_room = menu_room = 1.
    scroll_position = None
    side_box = None
    side_scroll = 0
    side_scroll_max = 0
    size_hidden = False
    drawn_size = None
    presented = None
    pointer = (0,0)
    graph_rest = (0,0)
    folded = False
    image_move = None
    tab = "picture"  # or "mask"
    open = {"light": True, "tones": False, "color": False, "levels": False, "gradients": False, "effects": False,
            "legacy":False, "mask_tune": True, "mask_levels": False, "mask_selection": False, "mask_gradients": False}
    wipe_zone = None
    wipe = None  # where the line of Before / After is, 0 to 1 across the frame; None when it is off
    inspecting = False
    image_cursor = None
    wipe_pixels = None  # the picture without corrections, bottom row first
    wipe_version = 0
    wipe_read = -1  # which read of the masks they came from
    clip = False  # blown out and crushed places are shown on the picture
    clip_codes = None  # for each pixel: 0 nothing, 1 blown out, 2 crushed; bottom row first
    clip_version = clip_seen = clip_timer = None
    pick = None  # the eyedropper at work: target, pixels of the picture, the place under the mouse
    scroll = 0.0  # of the whole panel, when it doesn't fit the window
    scroll_max = 0.0
    list_top = 0  # first mask row shown
    box = (0, 0, 0, 0)
    hits = []  # (key, x, y, w, h, data)
    region = 0  # the region under the mouse
    hover = None
    press = None
    press_data = None
    press_value = None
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
    float margin = params.w <= -1.0 && params.w >= -2.0 ? 3.0 + max(0.0, -params.y-1.0) : params.z + 2.0;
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
    if (params.w <= -1.0 && params.w >= -2.0) {
        // Swatches use framebuffer pixels, independent of UI scale. Adjacent
        // coverages share a boundary, so the rim is never clipped by the fill.
        // Positive edge width marks split colors. Viewer stops use a wider
        // continuous rim and never split, so they supply a negative width.
        float rimWidth = max(1.0, -params.y);
        if (params.y > 0.0) {
            vec2 local = vPos - rect.xy - rect.zw * .5;
            float side = dot(local, normalize(vec2(rect.w, -rect.z)));
            col = mix(fill, fillEnd, smoothstep(-.75, .75, side));
        }
        vec2 grad = vec2(dFdx(d), dFdy(d));
        float px = d * inversesqrt(max(dot(grad, grad), 1e-6));
        float offset = px + params.w + 1.0;
        float body = col.a * (1.0 - smoothstep(-.85, .85, px));
        float rim = edge.a * (smoothstep(-.85, .85, offset)
                            - smoothstep(-.85, .85, offset - rimWidth));
        float alpha = body + rim;
        vec3 rgb = pow(max(col.rgb, vec3(0.0)), vec3(2.2)) * body
                 + pow(edge.rgb, vec3(2.2)) * rim;
        // Handles can sit on white. Fade a dark backing outside the fill.
        float shade = params.z * col.a * (1.0 - smoothstep(.5, 2.3, offset - rimWidth + 1.0));
        alpha += (1.0-alpha) * shade;
        fragColor = vec4(rgb / max(alpha, 1e-6), alpha);
        return;
    }
    if(params.w<=-6.0){
        vec2 q=(vPos-rect.xy)/rect.zw*2.-1.;
        if(params.w < -6.5) col.rgb*=clamp(.5+.5*q.y,0.,1.);
        else {
            float hue=atan(q.x,q.y+1e-7)*.159154943-.04;
            vec3 rgb=clamp(abs(fract(hue+vec3(0.,.6666667,.3333333))*6.-3.)-1.,0.,1.);
            float sat=min(max(abs(q.x),abs(q.y)),1.);
            col.rgb*=mix(vec3(1.),rgb,sat*sqrt(sat));
            vec2 grid=fract((vPos-rect.xy-rect.zw*.5)*33./rect.zw+.5)-.5;
            col.rgb*=1.-.095*(1.-smoothstep(.065,.15,length(grid)));
        }
    } else if(params.w<=-4.0){
        // Paint inside the original SDF. Only the leading edge is flat.
        float boundary = rect.x + rect.z * clamp(-params.w-4.,0.,1.);
        col=mix(fill,fillEnd,smoothstep(boundary-.5,boundary+.5,vPos.x));
    } else if(params.w< -2.5){
        float h=clamp((vPos.y-rect.y)/rect.w,0.,1.);
        col.a*=1.-smoothstep(.0,1.,h);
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


def _rect_shader_info(name):
    iface = gpu.types.GPUStageInterfaceInfo("ccb_" + name + "_iface")
    iface.smooth("VEC2", "vPos")
    info = gpu.types.GPUShaderCreateInfo()
    info.push_constant("VEC2", "size")
    info.push_constant("VEC4", "rect")
    return info, iface


def _finish_rect_shader(name, info, iface, fragment):
    info.vertex_in(0, "VEC2", "pos")
    info.vertex_out(iface)
    info.fragment_out(0, "VEC4", "fragColor")
    info.vertex_source("""
void main() {
    vPos = rect.xy + pos * rect.zw;
    gl_Position = vec4(vPos / size * 2.0 - 1.0, 0.0, 1.0);
}
""")
    info.fragment_source(fragment)
    shader = gpu.shader.create_from_info(info)
    _gpu[name + "_iface"] = iface
    _gpu[name + "_shader"] = shader
    _gpu[name + "_quad"] = batch_for_shader(shader, "TRIS", {"pos": ((0, 0), (2.2, 0), (0, 2.2))})
    return shader


def _mask_shader():
    if "mask_shader" in _gpu:
        return _gpu["mask_shader"]
    info, iface = _rect_shader_info("mask")
    info.push_constant("VEC4", "params")  # mask id, tint, outline width in texels, strength
    info.push_constant("VEC4","sweep")
    info.push_constant("VEC4","coverageRect")
    info.push_constant("VEC2","wave")
    info.sampler(0, "FLOAT_2D", "owners")
    return _finish_rect_shader("mask", info, iface, """
float memberAt(ivec2 p, ivec2 last) {
    if (coverageRect.z > 0.) {
        if (any(lessThan(p,ivec2(0))) || any(greaterThan(p,last))) return 0.;
        return clamp(texelFetch(owners,p,0).r,0.,1.);
    }
    // R32F supplies a zero green channel. Wide owner maps store two exact words.
    vec2 id = texelFetch(owners, clamp(p, ivec2(0), last), 0).rg;
    return float(all(equal(id, vec2(params.x, coverageRect.x))));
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
    if (wave.x > 0.) {
        // Recover the exact framebuffer pixel centre before mapping to mask texels.
        // Interpolated UV roundoff otherwise leaks coverage into transparent neighbours.
        vec2 pixel = floor(vPos)+0.5-rect.xy;
        p = pixel*(vec2(full)/rect.zw)-0.5;
        if (coverageRect.z > 0.) {
            // Compact Cryptomatte rows run top-down, unlike the owner atlas.
            p = vec2(pixel.x,rect.w-pixel.y)*(coverageRect.zw/rect.zw) - coverageRect.xy - 0.5;
            if (any(lessThan(p,vec2(-1.))) || any(greaterThan(p,vec2(full)))) discard;
        }
        float q=dot((uv-sweep.xy)*sweep.z,vec2(.65,.35));
        float z=(q-sweep.w)/wave.x;
        float core=exp(-.5*z*z);
        float halo=exp(-.15*z*z);
        float tail=exp(-.32*(z+1.25)*(z+1.25));
        float opacity=wave.y*(.72*core+.16*halo+.12*tail)*coverageAt(p,last);
        // ALPHA uses the actual displayed destination, including checker and wipe.
        // Delta Y = opacity * (Yfront - Ydisplay). Vary the crossover across
        // the band so a matching flat colour cannot swallow the entire pass.
        vec3 lavender=vec3(.75,.69,1.);
        vec3 gleam=mix(vec3(.43,.83,1.),lavender,smoothstep(-1.3,0.,z));
        gleam=mix(gleam,vec3(1.,.50,.79),smoothstep(0.,1.3,z));
        fragColor=vec4(gleam,opacity);
        return;
    }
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
    fragColor=vec4(vec3(light/max(.00001,alpha)),alpha*params.w);
}
""")


def _wipe_shader():
    if "wipe_shader" in _gpu:
        return _gpu["wipe_shader"]
    info, iface = _rect_shader_info("wipe")
    info.push_constant("VEC4", "dark")
    info.push_constant("VEC4", "light")
    info.push_constant("VEC2", "params")  # divider and checker size
    info.sampler(0, "FLOAT_2D", "before")
    return _finish_rect_shader("wipe", info, iface, """
void main() {
    vec2 uv = (vPos - rect.xy) / rect.zw;
    fragColor = vec4(0.0);
    if (uv.x < 0.0 || uv.y < 0.0 || uv.x > 1.0 || uv.y > 1.0 || vPos.x > params.x) {
        return;
    }
    vec4 p = texture(before, uv);
    /* Opaque, over the same checker as the Image Editor: blended over the graded
       picture, soft edges and glass would show it through. */
    vec2 cell = floor(gl_FragCoord.xy / params.y);
    vec3 back = mod(cell.x + cell.y, 2.0) < 0.5 ? dark.rgb : light.rgb;
    /* This surface encodes with a plain gamma of 2.2: measured against the file, with the
       sRGB curve the picture's shadows came out lighter. The Image Editor's own checker
       does go through the sRGB curve, and the two have to meet at the line. */
    vec3 behind = mix(back / 12.92, pow((back + 0.055) / 1.055, vec3(2.4)), step(0.04045, back));
    fragColor = vec4(mix(behind, pow(max(p.rgb, vec3(0.0)), vec3(2.2)), clamp(p.a, 0.0, 1.0)), 1.0);
}
""")


def _wipe_texture():
    if ui.wipe_pixels is None:
        return None
    version=ui.region,ui.wipe_version
    if _gpu.get("wipe_version") != version:
        height, width = ui.wipe_pixels.shape[:2]
        data = gpu.types.Buffer("FLOAT", width * height * 4, ui.wipe_pixels.ravel())
        _gpu["wipe_texture"] = gpu.types.GPUTexture((width, height), format="RGBA16F", data=data)
        _gpu["wipe_version"] = version
    return _gpu["wipe_texture"]


def _clear_compare(view):
    view.wipe = view.wipe_pixels = view.wipe_zone = view.wipe_timer = None
    _gpu.pop("wipe_texture", None)
    _gpu.pop("wipe_version", None)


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
        _clear_compare(ui)
        # The disappearing divider is the confirmation. Retire its earlier hint too.
        ui.feedback=tuple(row for row in ui.feedback if row[4]!="A01")
        return
    if not _load_wipe(scene):
        _say("Render first (F12)")
        return
    ui.anim.reset_track("compare_y")
    ui.wipe_zone = None
    ui.wipe = 0.5
    _feedback("A01")
    name,view=scene.name,ui
    def tick():
        if view.wipe_timer is tick:return _wipe_tick(name,view)
    view.wipe_timer=tick
    bpy.app.timers.register(tick,first_interval=.25)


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
    if ui.wipe is None:
        return
    texture = _wipe_texture()
    if texture is None:
        return
    x0, y0, x1, y1 = _frame_on_screen(context)
    if x1 <= x0 or y1 <= y0:
        return
    theme = context.preferences.themes[0].user_interface
    shader = _wipe_shader()
    gpu.state.blend_set("ALPHA")
    shader.bind()
    shader.uniform_float("size", (c.width, c.height))
    shader.uniform_float("rect", (x0, y0, x1 - x0, y1 - y0))
    shader.uniform_float("dark", (*theme.transparent_checker_primary, 1.0))
    shader.uniform_float("light", (*theme.transparent_checker_secondary, 1.0))
    shader.uniform_float("params", (x0 + (x1 - x0) * ui.wipe, drag_preview.checker_size(theme)))
    shader.uniform_sampler("before", texture)
    _gpu["wipe_quad"].draw(shader)


def _draw_wipe_line(c, context):
    if ui.wipe is None:
        ui.wipe_zone=None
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
    magnet=_preferences(context).compare_magnet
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
    rx,ry=_grip_radii(c,key,u,held or ui.hover==key,held)
    left,low,w,h=_rail_grip(c,key,x,middle,rx,ry)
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
        width = _width(label, design.TYPE_SMALL*u) + 18 * u
        place = x - width - gap if right else x + gap
        c.shape(place, y, width, height, PANEL, height / 2)
        c.text(place + 9 * u, y + 7 * u, label, TEXT, design.TYPE_SMALL)
    pad=6*u
    c.hit(key,left-pad,low-pad,w+2*pad,h+2*pad,"grip")
    c.hit(key,x-13*u,bottom,26*u,top-bottom)


def _clip_shader():
    if "clip_shader" in _gpu:
        return _gpu["clip_shader"]
    info, iface = _rect_shader_info("clip")
    info.define("lowInk", "vec4"+str(ACCENT_HOT))
    info.define("highInk", "vec4"+str(ALERT))
    info.sampler(0, "FLOAT_2D", "codes")
    return _finish_rect_shader("clip", info, iface, """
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


def _clip_texture():
    if ui.clip_codes is None:
        return None
    if _gpu.get("clip_version") != ui.clip_version:
        height, width = ui.clip_codes.shape
        data = gpu.types.Buffer("FLOAT", width * height, ui.clip_codes.ravel())
        _gpu["clip_texture"] = gpu.types.GPUTexture((width, height), format="R32F", data=data)
        _gpu["clip_version"] = ui.clip_version
    return _gpu["clip_texture"]


def _raw_viewer(scene, image):
    """The graded Viewer already contains display RGB. Other images need Blender's view."""
    view=scene.view_settings
    return (image is not None and image==ops.viewer_image() and image.has_data
            and image.is_float and grade.is_on(scene)
            and view.view_transform=="Raw" and view.look=="None"
            and view.exposure==0. and view.gamma==1. and not view.use_curve_mapping
            and not getattr(view,"use_white_balance",False))


def _viewer_clip(pixels):
    """Match the previous straight PNG16 thresholds without encoding an image.
    Bottom-up, private strips. The shared premultiplied Viewer stays immutable."""
    codes=np.empty(pixels.shape[:2],np.float32)
    for start in range(0,len(pixels),128):
        rows=slice(start,start+128)
        block=pixels[rows].copy()
        rgb,alpha=block[...,:3],block[...,3:]
        np.divide(rgb,alpha,out=rgb,where=alpha>0.)
        np.clip(block,0.,1.,out=block)
        block*=65535.
        block+=.5
        np.floor(block,out=block)
        block/=65535.
        codes[rows]=native.clipping(block)
    return codes


def _toggle_clip(scene):
    view=ui
    view.clip=not view.clip
    view.clip_codes=view.clip_seen=None
    if not view.clip:return
    job=None
    pending=None
    def tick():
        nonlocal job,pending
        if not view.clip or view.clip_timer is not tick or _views.get(view.region) is not view:
            return None
        if job and job[0].is_alive():return .016
        if view.press or ops.rendering() or ops.reading or grade.busy() or getattr(view,"drag_preview",None):
            pending=None
            return .08
        try:
            image=ops.graded_image()
            revision=(scene.session_uid,ops.mask_map_version,grade._compositing["finished"])
            if job:
                thread,box,stamp=job
                job=None
                if stamp!=revision:return .016
                codes=ops._waited(box)
            elif view.clip_seen==revision:
                return .15
            elif view.clip_seen is not None and revision!=pending:
                # Coalesce successive compositor completions. Never copy a
                # full-frame Viewer between two steps of the same adjustment.
                pending=revision
                return .09
            elif _raw_viewer(scene,image):
                pixels=drag_preview._viewer_pixels(scene,image)
                job=(*ops._aside(lambda:_viewer_clip(pixels)),revision)
                return .016
            else:
                codes=native.clipping(ops._output_display(scene,image)[::-1])
        except (RuntimeError,ReferenceError,KeyError,AttributeError,OSError,MemoryError,ValueError):
            view.clip=False
            view.clip_codes=None
            if view is ui:_say("Render first (F12)")
            _redraw()
            return None
        view.clip_codes=codes
        view.clip_seen=revision
        view.clip_version=object()
        _redraw()
        return .15
    view.clip_timer=tick
    bpy.app.timers.register(tick,first_interval=.02)


def _draw_clip(c, context):
    if (not ui.clip or (ui.press and ui.press[0] in DRAG_KEYS) or grade.busy() or ops.rendering() or ops.reading
            or ui.clip_seen!=(context.scene.session_uid,ops.mask_map_version,grade._compositing["finished"])):
        return  # Never cover a newer preview with the last completed mask.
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
        if ops.mask_map.dtype.itemsize > 2:
            # A single float cannot distinguish adjacent uint32 IDs above 2**24.
            pixels = ops.mask_map.astype("<u4", copy=False).view("<u2").astype("float32")
            fmt = "RG32F"
        else:
            pixels = ops.mask_map.astype("float32")
            fmt = "R32F"
        data = gpu.types.Buffer("FLOAT", pixels.size, pixels.ravel())
        _gpu["mask_texture"] = gpu.types.GPUTexture((width, height), format=fmt, data=data)
        _gpu["mask_version"] = ops.mask_map_version
    return _gpu["mask_texture"]


def _line_opacity(c,y,size):
    """Keep the text, grip and disclosure symbol together at the scroll edge."""
    clip=getattr(c,"clip",None)
    if not clip:return 1.
    lo,hi=clip
    reveal=getattr(c,"reveal_fade",None)
    if reveal and reveal[0] is clip:
        lo,hi=reveal[1:]
    room=min(y-lo-size*.24*c.u,hi-y-size*.8*c.u)
    return motion.smooth_unit(room/(design.TEXT_FADE*c.u))


class Canvas:
    """Immediate drawing in region pixels. A dry run only measures: the same
    code then knows how tall the panel is before anything is drawn."""

    def __init__(self, region, scale):
        self.alpha=1.
        self.chrome=1.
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
        opacity=self.alpha*self.chrome
        if opacity<1:
            fill=(*fill[:3],fill[3]*opacity)
            if end:end=(*end[:3],end[3]*opacity)
            if edge:edge=(*edge[:3],edge[3]*opacity)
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

    def text(self, x, y, s, color=TEXT, size=design.TYPE_BODY, right=False, center=False):
        if self.dry:
            return
        if self.clip:
            opacity=_line_opacity(self,y,size)
            if not opacity:return
            if opacity<1.:color=(*color[:3],color[3]*opacity)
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
        blf.color(0,*color[:3],color[3]*self.alpha*self.chrome)
        blf.position(0, round(x), round(y), 0)
        blf.draw(0, s)

    def fit(self, s, width, size=design.TYPE_BODY):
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
            if h<design.OPTION_INSET*self.u:return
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
    return any(_inside(b,x,y) for b in (ui.box,ui.side_box,ui.advanced_box,ui.settings_box,ui.sheet_box,*getattr(ui,"notice_boxes",())))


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
            if key[0] in {"render_now","passes","install_update","dismiss_version","notice_action"} and _inside((hx,hy,hw,hh),x,y):
                return key,data
        return ("background",),None
    outside=ui.sheet and not _inside(ui.sheet_box,x,y)
    if outside and not _wheel_active(ui):
        return ("outside_sheet",),None
    for key, hx, hy, hw, hh, data in reversed(ui.hits):
        if key[0] in ("uvscale","uvrotate","uvdrag") and (inside or key[1:]!=ui.image_move):
            continue
        if hx <= x <= hx + hw and hy <= y <= hy + hh and not (inside and key[0] in HANDLES):
            # A second press may arrive before the first redraw after a pick.
            if ((key[0] in {"slider","number","slider_number"} and key[1:2]==("light",)
                    and key[2:4]!=ui.advanced) or
                    (key[0] in {"light_solo","light_color"} and key[1:3]!=ui.advanced)):
                return ("background",),None
            if key==("wipe",) and data=="grip":
                if ((x-hx)*2/hw-1)**2+((y-hy)*2/hh-1)**2>1:continue
                return key,None
            return key, data
    if not inside and ui.image_move and ui.uv_hit is not None:
        hit=_uv_interior(x,y)
        if hit is not None:return ("uvdrag",)+ui.image_move,hit
    if ui.line and not inside:
        t, off = _along(x, y)
        if 0.0 < t < 1.0 and off < 7 * ui.overlay_scale:
            return ("hline",), t
    if outside and not inside:return ("outside_sheet",),None
    return None, None


def _owner(settings, path):
    """Hits keep a path, not the property group: the collection may be rebuilt."""
    owner = settings
    if path[0]=="selection":
        if settings.layer!=path[1] or not 0<=settings.index<len(settings.items):return None
        item=settings.items[settings.index]
        if item.name!=path[2] or not 0<=path[3]<len(item.selections):return None
        rule=item.selections[path[3]]
        return rule if tuple(rule.source_color)==path[4] else None
    if path[0]=="light":
        return settings.items.get(path[2]) if settings.layer == path[1] else None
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


def _stop_transition(index,removed=None):
    """Keep only value snapshots for outgoing rows. Blender renumbers live stops."""
    changes=getattr(ui,"stop_changes",{}) if getattr(ui,"stop_path",None)==ui.edit else {}
    ui.stop_path=ui.edit
    now=ui.anim.motion_time()
    if removed is None:
        spring=motion.Spring(0.,now,motion.MENU_OPEN)
        spring.aim(1.,now,motion.MENU_OPEN)
    else:
        previous=changes.pop(index,None)
        spring=previous[0] if previous else motion.Spring(1.,now,motion.MENU_CLOSE)
        spring.aim(0.,now,motion.MENU_CLOSE)
        if not previous:spring.impulse(14.,now)
        changes={(k-1 if k>index else k):v for k,v in changes.items()}
        index=min(0,min(changes,default=0))-1
    changes[index]=(spring,removed)
    ui.stop_changes=changes


def _advance_stops():
    changes=getattr(ui,"stop_changes",None)
    if not changes:return
    now=ui.anim.motion_time()
    for key,(spring,removed) in tuple(changes.items()):
        ui.anim.drive(spring,float(removed is None),spring.preset,now)
        if not spring.moving:del changes[key]


def _new_stop(scene, gradient, t):
    """A new point has the colour the gradient has at that place, so nothing changes
    on the picture until the point is moved or painted."""
    if len(gradient.stops) >= grade.MAX_STOPS:
        return None
    color, alpha = grade.color_at(gradient, t)
    with props.mute_updates():
        stop = gradient.stops.add()
        stop.color, stop.alpha, stop.position = color, alpha * 100.0, round(t * 100.0)
    if not drag_preview.move(scene, ui, gradient, stop=True):
        _request_stop_edit(scene, gradient)
    index=len(gradient.stops)-1
    _stop_transition(index)
    return index


def _remove_stop(scene, gradient, which):
    stop=gradient.stops[which]
    snapshot=(stop.position*.01,tuple(stop.color),stop.alpha*.01)
    gradient.stops.remove(which)
    _stop_transition(which,snapshot)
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
    with props.mute_updates():
        setattr(owner, prop, position)
    scene = gradient.id_data
    if not drag_preview.move(scene, ui, gradient, stop=True):
        grade.request(scene)


def _gap(c, pixels):
    c.y -= pixels * c.u


def _divider(c):
    _gap(c, 16)
    c.shape(c.x0, c.y, c.x1-c.x0, 2*c.u, LINE)
    _gap(c, 16)


def _title(c,label,right="",key=None):
    u=c.u
    _gap(c,design.GROUP_HEIGHT)
    if c.dry:return
    y=c.y+(design.GROUP_HEIGHT/2-5)*u
    c.text(c.x0,y,label,TEXT)
    if right:
        c.text(c.x1,y,right,_hover(c,key,MUTED,TEXT) if key else MUTED,right=True)
    if key:c.hit(key,c.x0,c.y,c.x1-c.x0,26*u)


def _reset_visible(key,changed):
    """Keep edits visible through neutral until the drag ends."""
    latch=getattr(ui,"reset_latch",None)
    if latch is None:return changed
    if changed:latch.add(key)
    return key in latch


def _section(c, key, label, note="", reset=False):
    """A heading that folds what is under it; True when it is open. A folded section
    still says that something is set in it."""
    u = c.u
    # Preserve opacity inherited from a parent section.
    if c.dry and hasattr(c,"sections"):c.sections[key]=-c.y
    if c.dry:
        c.measure_reveal(key,ui.open.get(key,False))
    progress=c.ranges[key][0]
    if key not in {"light","preferences"}:
        _gap(c,2)
        c.shape(c.x0,c.y,c.x1-c.x0,2*u,LINE)
    h=design.SECTION_HEIGHT
    _gap(c,h)
    y=c.y
    fold=("section",key)
    baseline=y+(h/2-5)*u
    opacity=1. if c.dry else _line_opacity(c,baseline,design.TYPE_BODY)
    if not opacity:
        yield from _reveal(c,key)
        return
    c.text(c.x0,baseline,label,TEXT,design.TYPE_BODY)
    right=c.x1-design.SECTION_INSET*u
    if not c.dry:
        t=progress
        ink=_hover(c,fold,MUTED,TEXT)
        bounce=u*_pulse((ui.region,"reveal",key))
        _icon(c,"add",c.x1-4*u,y+h*u/2,16+2*bounce/u,opacity*(1-t),ink=ink)
        _icon(c,"subtract",c.x1-4*u,y+h*u/2,16+2*bounce/u,opacity*t,ink=ink)
    c.hit(fold,c.x0,c.y,c.x1-c.x0,h*u)
    if not c.dry:
        cmd=("reset",key)
        visible=_reset_visible(cmd,reset)
        alpha=_ease((ui.region,"hot","reset_visible",key),float(visible))
        if alpha>0.:
            ink=_hover(c,cmd,MUTED,TEXT)
            c.text(right,baseline,"Reset",(*ink[:3],ink[3]*alpha),design.TYPE_BODY,right=True)
            if visible:c.hit(cmd,right-60*u,y+8*u,62*u,38*u)
    if note and not reset:
        c.text(right, y + 9 * u, note, MUTED, design.TYPE_SMALL, right=True)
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
        parent=getattr(c,"reveal_fade",None)
        lo,hi=start-full*t,start
        if old:lo,hi=max(lo,old[0]),min(hi,old[1])
        if hi>lo:
            c.alpha=alpha*t
            c.clip=(lo,hi)
            # The moving cut is temporary. Ease its text fade out over the
            # last few pixels, keeping the real scroll viewport and hits intact.
            fade=design.TEXT_FADE*c.u
            bottom=start-full*t-max(0.,fade-full*(1.-t))
            top=start+fade
            if old:
                outer=parent[1:] if parent and parent[0] is old else old
                bottom,top=max(bottom,outer[0]),min(top,outer[1])
            c.reveal_fade=(c.clip,bottom,top)
            c.y-=min(7*c.u,full*.06)*(1-t)
            saved=gpu.state.scissor_get() if old else None
            gpu.state.scissor_test_set(True)
            visible=(hi-lo)*(1-c.squeeze)
            if c.squeeze:lo+=(c.anchor-lo)*c.squeeze
            gpu.state.scissor_set(0,int(lo),int(c.width),max(1,int(visible)))
            try:yield None
            finally:
                c.clip,c.alpha=old,alpha
                c.reveal_fade=parent
                if saved:gpu.state.scissor_set(*saved)
                else:gpu.state.scissor_test_set(False)
    c.y=start-full*t


def _is_set(owner, specs):
    return any(abs(getattr(owner, s[0]) - owner.bl_rna.properties[s[0]].default) > 1e-6 for s in specs)


def _sliders(c, key, label, path, specs):
    owner=c.owner(path)
    group=_marked(owner.id_data.crypto_color) if path[0]=="mask" else ()
    if group:label+=f" · {len(group)} marked"
    for _ in _section(c,key,label,reset=any(_is_set(it,specs) for it in group or (owner,))):
        for spec in specs:
            prop=spec[0].removeprefix("g_")
            if prop in ("exposure","highlights","temperature"):
                if prop!="exposure":_gap(c,design.GROUP_INSET)
                title={"exposure":"Light","highlights":"Tone Range","temperature":"Color"}[prop]
                _title(c,title)
                _gap(c,-design.OPTION_GAP)
            _slider(c, path, spec)
        _gap(c,12)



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
    return ui.anim.ease(key,target,duration,scale=scale)


SWITCH_KEYS={"light_setup","uv_pass","shadow_pass","bg_enable","bg_output","vignette_enabled","glare","clip","gon",
             "compare_magnet","show_tooltips","reduce_motion"}
WINDOW_DRAGS={"wheel_drag","side_drag","main_drag","advanced_drag","settings_drag"}
DRAG_KEYS={*WINDOW_DRAGS,"wheel","wheel_channel","slider","amount","selectlayer","number","slider_number","level","curve_field","graph","gpoint","tab","uvscale","uvdrag","uvrotate",*HANDLES,*SWITCH_KEYS}

def _flex(c,key,x,y,w,h,strength=1.,horizontal=False):
    g=getattr(ui,"gesture",None)
    if not g or g.key!=key:return x,y,w,h
    return motion.flex(g,c.u,x,y,w,h,strength,horizontal)


def _hover(c,key,base=PILL,hot=PILL_ON):
    if c.dry:return base
    t=_ease((ui.region,"hot",key),float(c.hovered(key)))
    if not t:return base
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
    return ui.anim.button(ui.region,key,hovered,pressed,profile)


def _grip_radii(c,key,unit,over,held):
    """Round atom. Capture owns pressure, so a press cannot also fire a button click."""
    pose=_button_motion(c,key,hovered=over,pressed=False,profile=motion.Button.COMPARE_GRIP)
    return motion.compare_radii(unit,*pose,ui.anim.capture(ui.region,key,held))


def _rail_grip(c,key,cx,cy,rx,ry):
    """Only paint can stretch. Both slider and Compare retain their own input axes."""
    return _flex(c,key,cx-rx,cy-ry,2*rx,2*ry,strength=motion.RAIL_FLEX,horizontal=True)


def _grip_box(c,key,x,y,w,h,*,capsule=False,owner=None,horizontal=False):
    """Compare response around a fixed center. Hit bounds stay at rest."""
    if c.dry:return x,y,w,h
    held=ui.press==key
    over=c.hovered(key)
    if owner is not None:
        held=ui.press==owner and (owner==key or _inside((x,y,w,h),*ui.press_at_xy))
        over=held or (ui.hover==owner and _inside((x,y,w,h),*ui.pointer))
    rx,ry=_grip_radii(c,key,1.,over,held)
    r=motion.GRIP_RADIUS
    scale=min(h/(2*r),(motion.CAPSULE_GAIN if capsule else motion.GRIP_GAIN)*c.u)
    dx,dy=(rx-r)*scale,(ry-r)*scale
    return _flex(c,key,x-dx,y-dy,w+2*dx,h+2*dy,horizontal=capsule or horizontal)


def _elastic(c,key,x,y,w,h,fill,r,pop=0.,hovered=None,pressed=None,profile=motion.Button.PRIMARY,**style):
    if c.dry:return
    pose=_button_motion(c,key,hovered,pressed,profile)
    if fill[3]<=0. and not style.get("edge") and not style.get("end"):return
    dx,dy=motion.button_extent(w,h,c.u,*pose,pop)
    # Capsule ends follow the deformed bounds. List cells retain their own corners.
    radius=min(w+2*dx,h+2*dy)/2 if r>=min(w,h)/2 else max(0.,r+dy)
    c.shape(x-dx,y-dy,w+2*dx,h+2*dy,fill,radius,**style)


def _action_atom(c,key,x,y,w,label,fill,ink=TEXT,size=design.TYPE_BODY,*,hit=True,pop=0.,
                 hovered=None,pressed=None,shimmer=None,static=False,icon=None):
    """Fixed label and optional hit. Only the painted capsule follows the spring."""
    u=c.u
    h=design.ACTION_HEIGHT*u
    r=design.ACTION_RADIUS*u
    if static:c.shape(x,y,w,h,fill,r)
    elif shimmer is None:
        _elastic(c,key,x,y,w,h,fill,r,pop,hovered,pressed)
    else:
        _elastic(c,key,x,y,w,h,fill,r,pop,hovered,pressed,shimmer=shimmer)
    center=x+w/2
    if icon:
        offset=design.ICON_ACTION*u/2
        center+=offset
        _icon(c,icon,center-_width(label,size*u)/2-2*offset,y+r,design.ICON_SMALL+2*_lift(c,key)/u)
    c.text(center,y+15*u,label,ink,size,center=True)
    if hit:c.hit(key,x,y,w,h)


def _circle_action(c,key,x,y,icon,size,fold=None,*,active=False,enabled=None,alternate=None):
    u=c.u
    d=design.ACTION_HEIGHT*u
    r=design.ACTION_RADIUS*u
    opacity=1.
    if enabled is not None:
        opacity=.4+.6*_ease((ui.region,"checked",key),float(enabled))
    if alternate:
        t=_ease((ui.region,"turn",key),float(active),motion.DURATIONS["eye"])
        fill=_hover(c,key,_tone(PILL,FILLED,t),_tone(PILL_ON,ACCENT_HOT,t))
    else:
        fill=PILL_ON if active else _hover(c,key)
    if opacity<1.:fill=(*fill[:3],fill[3]*opacity)
    _elastic(c,key,x,y,d,d,fill,r)
    if alternate:
        # Blink through a narrow lid. Both glyphs share the same center and
        # width, and the button keeps its full hit area throughout the turn.
        blink=.65*(4*t*(1-t))**2
        mix=motion.smooth_unit((t-.35)/.30)
        if mix<1.:_icon(c,icon,x+r,y+r,size/(1+blink),opacity*(1-mix),squash=blink)
        if mix>0.:_icon(c,alternate,x+r,y+r,size/(1+blink),opacity*mix,squash=blink)
    elif fold is None:
        _icon(c,icon,x+r,y+r,size,opacity)
    else:
        _icon(c,icon,x+r,y+r,size,1-fold)
        _icon(c,"add",x+r,y+r,size,fold)
    if enabled is not False:c.hit(key,x,y,d,d)


def _text_button(c,key,x,y,label,*,size=design.TYPE_BODY,right=False,center=False,hot=TEXT):
    """Keep the text on its baseline. The host owns the clickable area."""
    c.text(x,y,label,_hover(c,key,MUTED,hot),size,right=right,center=center)


def _lift(c,key):
    if c.dry:return 0.
    return .82*c.u*_ease((ui.region,"lift",key),-1. if ui.press==key else float(c.hovered(key)))

def _tab_position(x):
    left,width,last=ui.tab_limits
    raw=(x-left-ui.tab_offset)/width-.5
    pos=max(0.,min(last,raw))
    ui.gesture.resist((raw-pos)*width)
    return pos


def _pills(c, key, labels, active, room=0.0):
    """A segmented switch; `key` + index is what a click reports."""
    u = c.u
    _gap(c,design.ACTION_HEIGHT)
    if c.dry:
        return
    y,height=c.y,design.ACTION_HEIGHT*u
    x=c.x0-4*u
    full=c.x1-c.x0+8*u-room
    pulse=getattr(c,"tab_pulse",0.) if key==("tab",) else 0.
    dx,dy=full*pulse*.5,height*pulse
    c.shape(x-dx,y-dy,full+2*dx,height+2*dy,PILL,design.ACTION_RADIUS*u+dy)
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
    if key==("tab",):ui.tab_visual=max(0.,min(last,pos))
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
    left=center-width/2
    rect=(left,y+(height-h)/2,width,h)
    if pulse:
        rect=(left+(left-x-part*1.5)*pulse,rect[1]-dy,width*(1+pulse),h+2*dy)
    if elastic_drag:
        # Keep the trailing edge anchored while the leading edge gives way
        # past either end. Hit targets and logical tab limits stay fixed.
        rect=_flex(c,gesture.key,*rect,strength=1.55,horizontal=True)
    c.shape(*rect,PILL_ON,min(rect[2],rect[3])/2)
    for i,label in enumerate(labels):
        k=key+(i,)
        label_x=x+part*(i+.5)+part*(i-1)*pulse
        if k==("tab",2) and (ui.no_active or not c.owner(("picture",)).items):
            c.text(label_x,y+15*u,label,FAINT,design.TYPE_BODY,center=True)
            continue
        c.text(label_x,y+15*u,label,_hover(c,k,TEXT if i==active else MUTED,TEXT),design.TYPE_BODY,center=True)
        c.hit(k,x+part*i,y,part,height)


def _button(c, x, w, y, label, key, on=False, *, static=False):
    fill=PILL_ON if on else _hover(c,key,PILL,ROW)
    _action_atom(c,key,x,y,w,label,fill,size=design.TYPE_BODY,static=static)


def _axis(owner,prop,lo,hi):
    if prop in {"feather","opacity","stack_opacity","fill","alpha","alpha_a","alpha_b","grain"}:return None
    d=_display(prop,owner.bl_rna.properties[prop].default)
    return d if lo<d<hi else None

def _unit(v,lo,hi,d):
    if d is None:return (v-lo)/(hi-lo)
    return .5+.5*(v-d)/((hi-d) if v>=d else (d-lo))

def _ununit(t,lo,hi,d,fine=False,*,dragging=False):
    # Drag toward the nearest detent. A rail click at the left end still
    # places the exact value, and Shift bypasses both detents.
    left=dragging and lo==0. and 0.<t<.25 and not fine
    if d is None and not left:return lo+(hi-lo)*t
    x=native.drag(2*t if left else 2*t-1,-1.,1.,124.,fine)
    if left:return x*(d if d is not None else hi*.5)
    return d+x*((hi-d) if x>=0 else (d-lo))

def _number_hover(c,number,field):
    # Skip untouched numbers entirely, including the spring lookup on idle frames.
    u=c.u
    y=field[1]
    hot=c.hovered(number)
    if (hot or number in ui.anim.hovered or ("hover",number) in ui.anim.bubbles
            or number in ui.anim.bubbles or (ui.region,"button",number) in ui.anim.controls):
        swell,wave,kick=_button_motion(c,number,hovered=hot,pressed=False,profile=motion.Button.COMPARE_GRIP)
        dx,dy=motion.button_extent(field[2],field[3],u,0.,wave,kick)
        opacity=min(1.,max(0.,swell))
        if opacity:
            c.shape(field[0]-dx,y-dy,field[2]+2*dx,field[3]+2*dy,(*ROW[:3],opacity),field[3]/2+dy)


def _slider_grip(c,key,shown,cx,y,origin,filled):
    u=c.u
    focused=getattr(ui,"slider_focus",None)==key
    over=_ease((ui.region,"handle",key),float(shown or focused))
    down=_ease((ui.region,"pressed",key),float(ui.press==key))
    arrival=_arrival(c,key)
    cy=y+design.NUMBER_RADIUS*u
    impulse=_bubble(key)
    rx,ry=motion.slider_radii(u,over,down,arrival,impulse)
    if focused:
        push=_bubble(("nudge",key))
        cx+=1.8*u*push
        rx+=1.4*u*abs(push)
        ry-=.65*u*abs(push)
    hx,hy,hw,hh=_rail_grip(c,key,cx,cy,rx,ry)
    center=hx+hw/2
    if filled:
        left,right=sorted((origin,center))
        c.shape(left,y+10*u,max(right-left,1),6*u,FILLED,3*u)
    if over:
        pad=(2 if focused else 3)*u*over
        # The hover layer follows the deformed capsule, with its own existing
        # hover spring controlling the padding and opacity.
        c.shape(hx-pad,hy-pad,hw+2*pad,hh+2*pad,
                FILLED if focused else (*FILLED[:3],.19*over),min(hw,hh)/2+pad)
    c.shape(hx,hy,hw,hh,TEXT,min(hw,hh)/2)


def _control_label(c,label,active):
    c.text(c.x0,c.y+design.CONTROL_BASELINE*c.u,label,TEXT if active else MUTED)


def _slider(c, path, spec):
    prop, label, low, high, fmt = spec
    owner = c.owner(path)
    u = c.u
    adjustment=spec in ADJUSTMENT_SPECS
    decimal=adjustment and prop not in {"hue","g_hue"}
    effect=prop in ("grain","vignette")
    _gap(c,design.SLIDER_STEP)
    y=c.y+(design.SLIDER_HEIGHT-design.NUMBER_HEIGHT)*u/2
    if c.dry or (c.clip and not _line_opacity(c,y+design.CONTROL_BASELINE*u,design.TYPE_BODY)):
        return
    st=owner.id_data.crypto_color
    mixed=len(path)==2 and path[0]=="mask" and _mixed(st,prop)
    value=getattr(owner,prop)
    if decimal:
        value=_display(prop,value)
        low,high=_display(prop,low),_display(prop,high)
        fmt="%.1f"
    key = ("slider",) + path + (prop,)
    shown = c.hovered(key)
    number = ("slider_number",) + path + (prop,)
    lighting=path[0]=="light"
    width=(design.LIGHT_NUMBER_WIDTH if lighting else design.NUMBER_WIDTH)*u
    field=(c.x1-width,y,width,design.NUMBER_HEIGHT*u)
    active=shown or getattr(ui,"slider_focus",None)==key
    c.text(c.x0,y+design.CONTROL_BASELINE*u,label,TEXT if active else MUTED)
    _number_hover(c,number,field)
    if decimal or effect:
        display=round(value,1) or 0.
        label=("%+.1f" if display and prop!="grain" else "%.1f")%display
    else:label=(fmt%value) if _snap(value,fmt) else (fmt%0.).lstrip("+")
    if prop in {"exposure","g_exposure"} and round(value,2)!=round(value,1):
        label="%+.2f"%value
    _percent_label(c,field,"Mixed" if mixed else label,design.TYPE_VALUE,TEXT)
    # Reserve room for the expanded thumb and the field impulse at full travel.
    tw=design.SLIDER_WIDTH*u
    compact_gap=lighting or prop=="shadow_strength"
    tx=field[0]-(design.LIGHT_SLIDER_GAP if compact_gap else design.SLIDER_GAP)*u-tw
    start = low if prop in {"feather","opacity","stack_opacity","fill","alpha","alpha_a","alpha_b"} else owner.bl_rna.properties[prop].default
    start=_display(prop,start)
    d=_axis(owner,prop,low,high)
    t=min(1.,max(0.,_unit(value,low,high,d)))
    if ui.press==key and ui.slider_grab is not None:t=ui.slider_grab
    else:t=ui.anim.slider_position((ui.region,"slider_track",key),t)
    t0=min(1.,max(0.,_unit(start,low,high,d)))
    c.shape(tx, y + 10 * u, tw, 6 * u, TRACK, 3 * u)
    if mixed:
        _icon(c,"pause",tx+tw*.5,y+design.NUMBER_RADIUS*u,design.ICON_SMALL,ink=MUTED)
    else:
        _slider_grip(c,key,shown,tx+tw*t,y,tx+tw*t0,t!=t0)
    c.hit(key, tx - 8 * u, y, tw + 16 * u, design.NUMBER_HEIGHT * u, (tx, tw, low, high, fmt))
    c.hit(number,*field,(label,"%.2f" if prop in {"exposure","g_exposure"} else fmt))


def _hex(rgb):
    return "#%02X%02X%02X" % tuple(int(round(min(max(v, 0.0), 1.0) * 255)) for v in rgb)


def _swatch_shape(c,box,fill,focus=0.,*,end=None,handle=False,split=False,viewer=False):
    """Keep the color and its outline on the same animated bounds."""
    focus=min(1.,max(0.,focus))
    # Handles sit on arbitrary images or a strip of their own color.
    idle=.75 if viewer else .48 if handle else design.SWATCH_RIM
    alpha=idle+(design.SWATCH_ACTIVE-idle)*focus
    c.shape(*box,fill,min(box[2:])/2,end=end,edge=(*TEXT[:3],alpha),
            soft=.42 if handle or viewer else 0.,dash=-1.-focus,
            edge_w=-max(1.5,2.*c.u) if viewer else float(split))


def _color_chip(c,key,rgb,x,y,d,*,owner=None,selected=False,replacement=None):
    """Keep the original pointer target while the swatch grows and settles."""
    if c.dry:return
    box=_grip_box(c,key,x,y,d,d,owner=owner)
    focus=_ease((ui.region,"checked",key),float(selected))
    end=(*replacement,1.) if replacement is not None else None
    _swatch_shape(c,box,(*rgb,1.),focus,end=end,split=end is not None)


def _color_thumb(c,key,g,x,y,d,focus):
    if c.dry:return
    box=_grip_box(c,("thumb",)+key,x,y,d,d,owner=key)
    if g.paint=="IMAGE":
        _image_thumb(c,g.image,*box,min(box[2:])/2)
        _swatch_shape(c,box,(0.,0.,0.,0.),focus)
    else:
        end=(*g.color_b,1.) if g.paint=="GRADIENT" else None
        _swatch_shape(c,box,(*g.color_a,1.),focus,end=end)


def _image_thumb(c,image,x,y,w,h,r,*,checker=False,cover=False,preview=None):
    if not preview and (not image or not all(image.size)):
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
    try:tex=preview[0] if preview else gpu.texture.from_image(image)
    except (RuntimeError,ValueError):
        c.shape(x,y,w,h,TRACK,r)
        return
    aspect=1. if preview else w*image.size[1]/(h*image.size[0])
    gpu.state.blend_set("ALPHA")
    sh.bind()
    sh.uniform_float("size",(c.width,c.height))
    sh.uniform_float("rect",(x,y,w,h))
    fit=min if cover else max
    crop=preview[1] if preview else 1.
    sh.uniform_float("params",(r,crop*fit(1.,aspect),crop*fit(1.,1./aspect),c.alpha*c.chrome*(1-c.squeeze)))
    sh.uniform_float("straight_alpha",float(not preview and image.alpha_mode=="STRAIGHT"))
    sh.uniform_float("checker_size",5*c.u if checker else 0.)
    sh.uniform_sampler("picture",tex)
    batch.draw(sh)

def _icon(c,index,x,y,size,alpha=1.,angle=0.,squash=0.,key=None,ink=TEXT,profile=motion.Button.PRIMARY):
    if bpy.app.background or c.dry or alpha<=0:return
    if isinstance(index,str):index=icons.INDEX[index]
    if key is not None:
        swell,wave,impulse=_button_motion(c,key,profile=profile)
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
    sh.uniform_float("opts",(c.width,c.height,index,c.alpha*c.chrome*alpha))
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


def _indicator_pair(c,key,x,y,size,empty,filled,t,ink,*,mix=0.,squash=0.,active_ink=TEXT,filled_scale=1.):
    _icon(c,empty,x,y,size,1-t-mix,squash=squash,key=key,ink=ink)
    _icon(c,filled,x,y,size*filled_scale,t,squash=squash,key=key,ink=active_ink)


def _checkbox(c,key,x,y,state):
    u=c.u
    ck=(ui.region,"checked",key)
    t=_ease(ck,float(state is True))
    wave=_pulse(ck)
    size=24+2*_lift(c,key)/u+3*abs(wave)
    mix=_ease((ui.region,"mixed",key),float(state is None)) if key[0]=="mark_all" else 0.
    _indicator_pair(c,key,x,y,size,"box_empty","box_filled",t,MUTED,mix=mix,squash=.13*wave)
    _icon(c,"box_intermediate",x,y,size,mix,key=key)


def _list_cell(c,key,x,y,width,fill,hovered,*,layer=False,lift=0.,selected=0.,moving=False):
    """Fixed capture geometry while selection, lift and landing animate."""
    u=c.u
    x-=design.ROW_INSET*u
    width+=2*design.ROW_INSET*u
    h=(design.LAYER_HEIGHT if layer else design.OBJECT_HEIGHT)*u
    r=(14 if layer else 12)*u
    if lift:
        c.shape(x-u,y-3*u,width+2*u,50*u,(*INK[:3],.20*lift),13*u)
        tint=tuple(a+(b-a)*lift for a,b in zip(fill,DETAIL_ROW if selected else PILL))
        c.shape(*_flex(c,key,x,y,width,h),tint,r,edge=(*MUTED[:3],.65*lift),edge_w=u)
    elif moving:
        c.shape(*_flex(c,key,x,y,width,h),fill,r)
    else:
        _elastic(c,key,x,y,width,h,fill,r,hovered=hovered)
    if layer:c.hit(key,x,y,width,h,(y,design.LAYER_STEP*u))
    else:c.hit(key,x,y,width,h)


def _mask_row(c, settings, i):
    u = c.u
    item = settings.items[i]
    _gap(c,design.OBJECT_STEP)
    y=c.y+design.OPTION_GAP*u
    key=("mask",i)
    x=c.x0
    right=x+c.list_width
    selected=_ease((ui.region,"object",i),float(settings.index==i and not ui.no_active))
    tool=("object_tool",i)
    row_hover=ui.hover in (key,("mark",i),("eye",i),tool)
    over=row_hover or ui.over==i
    t=_ease((ui.region,"over",i),float(over))
    bg=tuple(a+(b-a)*t for a,b in zip(PANEL,HOVER))
    _list_cell(c,key,x,y,c.list_width,tuple(a+(b-a)*selected for a,b in zip(bg,ROW)),row_hover)
    check=("mark",i)
    _checkbox(c,check,x+6*u,y+18*u,_row_mark(i,item))
    c.hit(check,x-10*u,y,32*u,36*u)
    top=next((g for g in reversed(item.layers) if g.enabled),None)
    label={"IMAGE":"Image","SOLID":"Solid","GRADIENT":"Gradient Fill"}[top.paint] if top else ""
    unmatched=item.name in ui.unmatched
    left=right-27*u-_width("Unmatched" if unmatched else label,design.TYPE_VALUE*u)
    base,hot=(MUTED,TEXT) if item.enabled else (FAINT,MUTED)
    intensity=min(1.,max(0.,selected,t))
    color=tuple(a+(b-a)*intensity for a,b in zip(base,hot))
    c.text(x+26*u,y+13*u,c.fit(item.name,left-x-55*u),color)
    if unmatched:
        c.text(right-27*u,y+14*u,"Unmatched",MUTED,design.TYPE_VALUE,right=True)
    elif top:
        _color_thumb(c,tool,top,left-23*u,y+11*u,16*u,selected)
        c.hit(tool,left-27*u,y+7*u,24*u,24*u)
        c.text(right-27*u,y+14*u,label,MUTED,design.TYPE_VALUE,right=True)
    _eye(c,("eye",i),right-14*u,y+10*u,item.enabled)

def _eye(c,k,x,y,on):
    u=c.u
    ink=_hover(c,k,MUTED,TEXT)
    t=_ease((ui.region,"enabled",k),float(on))
    _indicator_pair(c,k,x+8*u,y+8*u,21,"radio_empty","radio_filled",t,ink,active_ink=ink)
    c.hit(k,x-5*u,y-10*u,26*u,36*u,"mute_row")

def _visible_rows(c,top,row,shown,count,offset):
    # Clip partial rows and their click targets to the same viewport.
    first=max(0,min(count-shown,int(offset)))
    old=c.clip
    partial=offset!=first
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
        for i in range(first,min(count,first+shown+int(offset>first))):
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
        _gap(c, design.OBJECT_STEP * shown)
        return
    ui.list_top = max(0, min(ui.list_top, count - shown))
    c.list_width = c.x1 - c.x0
    top = c.y
    offset=_scroll_offset("objects",ui.list_top,count-shown,"mask")
    for i,edge in _visible_rows(c,top,design.OBJECT_STEP*u,shown,count,offset):
        c.y=edge
        _mask_row(c, settings, i)
    c.y=top-shown*design.OBJECT_STEP*u
    if count > shown:
        height = top - c.y
        before = len(ui.hits)
        c.hit(("list", 0), c.x0 - 6 * u, c.y, c.x1 - c.x0 + 12 * u, height)  # below the rows: wheel target
        if len(ui.hits) > before:
            ui.hits.insert(0, ui.hits.pop())
            if ui.handle_hits:
                a,b=ui.handle_hits
                ui.handle_hits=(a+1,b+1)


def _colors(settings):
    palette=settings.id_data.ccb_palette
    if palette.custom:
        return [tuple(item.color) for item in palette.colors]
    if settings.rules:
        return [tuple(r.target) for r in settings.rules[:7]]
    return [ops.hex_color(hx) for _,hx,_,_ in ops.DEFAULT_PALETTE]


def _edit_palette(settings,action,index=None,rgb=None,alpha=None):
    """Edit a scene-local copy. Never remove a color rule or change a stop."""
    palette=settings.id_data.ccb_palette
    if action=="restore":
        if not palette.custom:return False
        palette.colors.clear()
        palette.custom=False
        return True
    colors=_colors(settings)
    if action=="add":
        if any(_hex(c)==_hex(rgb) and (alpha is None or
                abs((palette.colors[i].alpha if palette.custom and palette.colors[i].alpha>=0 else 100.)-alpha)<.01)
                for i,c in enumerate(colors)):
            ui.palette_retry=tuple(rgb),alpha
            _say("Color already in palette")
            return False
    elif action!="remove" or index is None or not 0<=index<len(colors):
        return False
    if not palette.custom:
        for color in colors:palette.colors.add().color=color
        palette.custom=True
    if action=="add":
        swatch=palette.colors.add()
        swatch.color=rgb
        if alpha is not None:swatch.alpha=alpha
    else:palette.colors.remove(index)
    return True


GRADIENT_SLIDERS = (
    ("angle", "Angle", -180.0, 180.0, "%.0f°"),
    ("scale", "Scale", 10.0, 400.0, "%.0f%%"),
)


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

def _strip(c, path, gradient, points=None, changes=None):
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
    markers=points
    if changes:
        markers=[(i,*snapshot) for i,(_,snapshot) in changes.items() if snapshot]+list(points)
    for which, position, color, _alpha in sorted(markers,key=lambda point:point[0]==chosen):
        key = ("gpoint",) + path + (which,)
        x = left + width * position
        selected=which==chosen
        focus=_ease((ui.region,"checked",key),float(selected))
        r=(6.5+2.5*focus)*u
        if changes and which in changes:
            spring=changes[which][0]
            scale=max(0.,spring.x)
            if which<0:
                if scale>.04:
                    rx=9*u*scale
                    ry=rx*(1.-spring.strain(.48,.16))
                    _swatch_shape(c,(x-rx,middle-ry,2*rx,2*ry),(*color,min(1.,scale)),handle=True)
                continue
            r*=max(.05,scale)
        box=_grip_box(c,key,x-r,middle-r,r*2,r*2,horizontal=True)
        _swatch_shape(c,box,(*color,1.),focus,handle=True)
        c.hit(key, x - 9 * u, y, 18 * u, 24 * u, (left, width))


def _choices(prop):
    if prop.identifier == "kind":
        return [(key, label) for key, label, _ in props.SHAPES]
    return [(e.identifier, e.name) for e in prop.enum_items]


def _blend_key(key):
    return key[:2] in (("choice","mode"),("inspector_choice","mode"))


def _setting_field(c,right,y,value,key,rgb=None):
    """Positioned half of a settings cell, also used in floating tools."""
    width=design.SETTING_WIDTH*c.u
    _field(c,right-width,y,width,value,key,rgb)


def _setting_row(c,title,value,key=None,*,icon=None,rgb=None):
    """Measure once. The existing field atom owns hover, activation and the hit box."""
    _gap(c,design.SETTING_STEP)
    if c.dry:return
    u=c.u
    baseline=c.y+design.SETTING_BASELINE*u
    if icon:_icon_label(c,title,icon)
    else:c.text(c.x0,baseline,title,MUTED)
    if key is None:
        c.text(c.x1,baseline,value,TEXT,right=True)
    else:
        _setting_field(c,c.x1,c.y+design.SETTING_INSET*u,value,key,rgb)


def _color_row(c,key,rgb,title="Color",*,icon="bucket"):
    _setting_row(c,title,_hex(rgb),key,icon=icon,rgb=rgb)


def _choice(c, path, prop, title):
    owner=c.owner(path)
    label=owner.bl_rna.properties[prop].enum_items[getattr(owner,prop)].name
    key=("inspector_choice" if prop=="mode" else "choice",prop)+path
    icon={"paint":"custom_equalizer","mode":"stacks"}.get(prop,"contrast")
    if prop=="paint" and owner.paint=="IMAGE":label="UV Image"
    _setting_row(c,title,label,key,icon=icon)


def _icon_label(c,label,icon):
    u=c.u
    _icon(c,icon,c.x0+12*u,c.y+design.SETTING_STEP*u/2,design.ICON_LARGE,ink=MUTED)
    c.text(c.x0+28*u,c.y+design.SETTING_BASELINE*u,label,MUTED)

def _layer_name(g):
    return g.label or g.paint.title()+" Fill"

def _inline(c,title,hint,action=None,label="",glyph="info"):
    _gap(c,design.ACTION_HEIGHT)
    if c.dry:return
    _inline_row(c,c.px,c.y,c.pw,title,hint,action,label,glyph)


def _inline_row(c,x,y,width,title,hint,action=None,label="",glyph="info"):
    """Keep the badge and optional action on the same axis in every window."""
    u=c.u
    left=x+design.HEADER_INSET*u
    right=x+width-design.HEADER_INSET*u
    _badge(c,glyph,left+18*u,y+design.ACTION_RADIUS*u,36*u)
    x=left+48*u
    if action:
        button=_width(label,design.TYPE_BODY*u)+2*design.HEADER_INSET*u
        right-=button
        _action_atom(c,action,right,y,button,label,_hover(c,action,design.NOTICE_TEXT,TEXT_DOWN),ON_WHITE)
        right-=12*u
    ink=ERROR if glyph=="error" else TEXT
    c.text(x,y+25*u,c.fit(title,right-x),ink)
    c.text(x,y+5*u,c.fit(hint.rstrip("."),right-x),MUTED)


def _warning(c,title,hint,action=None,label="",glyph="error"):
    _gap(c,12)
    _inline(c,title,hint,action,label,glyph)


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
            _inline(c,"Layer Hidden","Show to preview edits",("visible",)+path,"Show","eye_closed")
            _gap(c,design.GROUP_INSET)
        _choice(c,path,"paint","Type")
        _choice(c,path,"mode","Blend mode")
    if not extra and which!="bg":
        _choice(c,path,"mode","Blend mode")
        _slider(c,path,("opacity","Opacity",0.,100.,"%.0f%%"))
    if gradient.paint=="IMAGE":
        k=("image",)+path
        x=c.px+16*u
        w=328*u
        uv_enabled=bpy.context.view_layer.use_pass_uv
        if not uv_enabled:
            _warning(c,"UV Pass Is Off","Required for mapping",("enableuv",),"Enable","stacks")
        loaded=bool(gradient.image and all(gradient.image.size))
        if loaded:
            _gap(c,294)
            if not c.dry:
                _image_thumb(c,gradient.image,x,c.y,w,282*u,12*u,cover=True)
        else:
            _gap(c,48)
            name=c.owner(base).name if base[0]=="mask" else "the render"
            c.text(x+w*.5,c.y+9*u,c.fit("Choose a texture to map to "+name,w-24*u,design.TYPE_VALUE),MUTED,design.TYPE_VALUE,center=True)
        _gap(c,12+design.ACTION_HEIGHT)
        action_h=design.ACTION_HEIGHT*u
        radius=action_h/2
        _elastic(c,k,x,c.y,w,action_h,_hover(c,k,PANEL,PILL),radius,edge=EDGE,edge_w=u,dash=8*u)
        label="Replace Image" if loaded else "Upload Image"
        offset=(design.ICON_ACTION+8)*u/2
        _icon(c,"upload",x+w/2-_width(label,design.TYPE_VALUE*u)/2-4*u,c.y+radius,design.ICON_ACTION)
        c.text(x+w/2+offset,c.y+15*u,label,MUTED,design.TYPE_VALUE,center=True)
        c.hit(k,x,c.y,w,action_h)
        obj=bpy.context.scene.objects.get(settings.items[base[1]].name) if base[0]=="mask" else None
        if ui.upload_error==path or (gradient.image and not all(gradient.image.size)):
            _warning(c,"Image Unavailable","Try a PNG, JPEG, or EXR.",("notice_action","browse")+path,"Browse")
        elif gradient.image and obj and obj.type=="MESH" and not obj.data.uv_layers:
            _warning(c,"Missing UV Map",obj.name,("notice_action","uv_add",obj.name) if obj.data.is_editable else None,"Add")
        elif loaded and uv_enabled and ops.uv_pass is None:_warning(c,"UV Pass Unavailable","Render to refresh UVs",("notice_action","uv_render"),"Render","stacks")
        if loaded:
            _gap(c,10)
            _title(c,"Placement","Reset",("reset_image",)+path)
            for spec in (("image_x","Offset X",-100.,100.,"%.1f%%"),("image_y","Offset Y",-100.,100.,"%.1f%%"),
                         ("image_scale","Scale",1.,400.,"%.1f%%"),("image_rotation","Rotation",-180.,180.,"%.1f°")):
                _slider(c,path,spec)
        return
    if gradient.paint=="SOLID":
        _color_row(c,("solidpick",)+path,gradient.color_a)
        _swatches(c,settings,path)
        return
    _choice(c,path,"kind","Gradient")
    _gap(c,38)
    c.text(c.x0,c.y+8*u,"Stops",MUTED)
    swap=("gswap",)+path
    points,phase=_swap_points(path,gradient) if not c.dry else (grade.gradient_points(gradient),0.)
    if not c.dry:
        t=_ease((ui.region,"swap",path),float(c.hovered(swap)))
        c.shape(c.x1-64*u,c.y,74*u,26*u,(*PILL_ON[:3],t),13*u)
        ink=_tone(MUTED,TEXT,t)
        angle=_ease((ui.region,"swap_turn",path),getattr(ui,"swap_turns",{}).get(path,0.),.25)
        _icon(c,"update",c.x1-48*u,c.y+13*u,design.ICON_SMALL,angle=-math.tau*angle,ink=ink)
        c.text(c.x1,c.y+8*u,"Swap",ink,design.TYPE_BODY,right=True)
    c.hit(swap,c.x1-64*u,c.y,74*u,26*u)
    changes=getattr(ui,"stop_changes",None) if getattr(ui,"stop_path",None)==path else None
    _strip(c,path,gradient,points,changes)
    if changes:
        points=list(points)
        for i,(_,snapshot) in changes.items():
            if snapshot:points.append((i,*snapshot))
        points.sort(key=lambda point:point[1])
    chosen = _chosen(gradient)
    for which,position,rgb,opacity in points:
        phase=max(0.,changes[which][0].x) if changes and which in changes else 1.
        _gap(c,36*phase)
        if c.dry or phase<.01:continue
        row=("stoprow",)+path+(which,)
        y=c.y+16*u*(phase-1)
        x=c.x0
        selected=which==chosen
        retiring=isinstance(which,int) and which<0
        alpha_before=c.alpha
        count=len(ui.hits)
        c.alpha*=min(1.,phase*1.5)
        owner,channel,alpha_prop=_point(path,which)
        pos_prop="position" if isinstance(which,int) else "pos_"+which[-1]
        pos_key=("number",)+owner+(pos_prop,)
        scrub=("number",)+owner+(alpha_prop,)
        children=(row, pos_key, scrub, ("stopcolor",)+row[1:], ("stophex",)+row[1:],
                  ("stopdel",)+row[1:], ("gpoint",)+row[1:])
        over=ui.hover in children or ui.press in children
        hot=_ease((ui.region,"hot",row),float(over))
        inset=(1.-phase)*32*u
        _elastic(c,row,x+inset,c.y,c.x1-x-2*inset,32*u*phase,
                 _tone(DETAIL_ROW,ROW,hot),16*u*phase,
                 hovered=over,pressed=ui.press in children,
                 profile=motion.Button.STOP_ROW,edge=FILLED if selected else None,
                 edge_w=u if selected else 0.)
        c.alpha=alpha_before*motion.smooth_unit((phase-.68)/.31)
        if phase<=.68:
            c.alpha=alpha_before
            continue
        c.hit(row,x,y,c.x1-x,32*u)
        _stop_percent(c,pos_key,x+3*u,y,46,position,("Position","%.1f%%"))
        c.shape(x+55*u,y+13*u,2*u,6*u,FAINT,u)
        dot=("stopcolor",)+path+(which,)
        _color_chip(c,dot,rgb,x+65*u,y+8*u,16*u,selected=selected)
        code=("stophex",)+path+(which,)
        hot=_ease((ui.region,"hot",code),float(c.hovered(code)))
        label=_hex(rgb)
        bounds=(x+84*u,y+4*u,_width(label,design.TYPE_SMALL*u)+10*u,24*u)
        if hot:c.shape(*bounds,(*PILL_ON[:3],hot),12*u)
        c.text(x+89*u,y+12*u,label,TEXT,design.TYPE_SMALL)
        c.hit(dot,x+63*u,y+6*u,20*u,20*u)
        c.hit(code,*bounds)
        _stop_percent(c,scrub,c.x1-98*u,y,60,opacity,("Stop opacity","%.0f%%"))
        if isinstance(which,int):
            _icon(c,"subtract",c.x1-17*u,y+16*u,design.ICON_TINY,key=("stopdel",)+path+(which,))
            c.hit(("stopdel",)+path+(which,),c.x1-34*u,y,34*u,32*u)
        else:
            state=(ui.region,"checked",row)
            t=_ease(state,float(selected))
            pulse=_pulse(state)
            size=11+2*pulse+2*_bubble(row)
            _indicator_pair(c,None,c.x1-17*u,y+16*u,size,"radio_empty","checkbox-blank-circle-fill",
                            t,MUTED,filled_scale=.65+.65*t)
        c.alpha=alpha_before
        if retiring:del ui.hits[count:]
    _swatches(c,settings,path)
    _gap(c,10)
    for spec in GRADIENT_SLIDERS:
        _slider(c,path,spec)


def _swatches(c,settings,path):
    u=c.u
    _gap(c,38)
    _pipette(c,c.x1-4*u,c.y,("pipette",)+path)
    colors=_colors(settings)
    selected=_palette_index(settings,path,colors) if not c.dry else None
    step=24*u
    left=c.x0+4*u
    right=c.x1-32*u
    x=left
    for i in range(len(colors)+1):
        adding=i==len(colors)
        width=(24 if adding else 14)*u
        if x+width+3*u>right:
            _gap(c,24)
            x=left
        y=c.y
        key=("gpick",)+path if adding else ("gcolor",)+path+(i,)
        if not c.dry and (not c.clip or y+step>=c.clip[0] and y<=c.clip[1]):
            if adding:
                edge=_hover(c,key,TRACK,MUTED)
                _elastic(c,key,x-3*u,y+4*u,width,16*u,_hover(c,key,PANEL,PILL),8*u,
                         edge=edge,edge_w=u)
                _icon(c,"add",x-3*u+width/2,y+12*u,design.ICON_TINY,ink=TEXT)
            else:
                _color_chip(c,key,colors[i],x,y+5*u,width,selected=i==selected)
            c.hit(key,x-3*u,y,step,step)
        x+=step


def _palette_target(settings,path):
    fill=_owner(settings,path)
    if fill.paint=="SOLID":return path,"color_a","opacity"
    return _point(path,_chosen(fill))


def _palette_index(settings,path,colors):
    """Follow the current fill or stop, including edits made outside the palette."""
    place,prop,opacity=_palette_target(settings,path)
    owner=_owner(settings,place)
    if owner is None:return None
    rgb=tuple(getattr(owner,prop))
    palette=settings.id_data.ccb_palette
    match=None
    for i,color in enumerate(colors):
        if not all(abs(a-b)<1e-6 for a,b in zip(color,rgb)):continue
        alpha=palette.colors[i].alpha if palette.custom else -1.
        if alpha<0:
            if match is None:match=i
        elif abs(alpha-getattr(owner,opacity,100.))<.01:
            return i
    return match


def _pipette(c, right, y, key):
    u = c.u
    on = ui.pick is not None
    _icon(c,"dropper",right-10*u,y+12*u,design.ICON_ACTION,key=key,ink=TEXT if on else _hover(c,key,MUTED,TEXT))
    c.hit(key,right-24*u,y,28*u,24*u)


def _progress(c,box,base,color,fraction,radius,**style):
    amount=max(0.,min(1.,fraction))
    c.shape(*box,color if amount else base,radius,
            end=base if amount<1. else color,dash=-4.-amount,**style)


def _scrub_capsule(c,key,box,fraction,label,size=design.TYPE_CAPTION,enabled=True,prefix=None,*,on_stop=False):
    if c.dry:return
    u=c.u
    active=_ease((ui.region,"hot",key),float(c.hovered(key) or getattr(ui,"slider_focus",None)==key))
    down=_ease((ui.region,"press",key),float(ui.press==key))
    shape=_grip_box(c,key,*box,capsule=True)
    contrast=on_stop or key[0]=="amount"
    base=INK if contrast else FIELD
    fill=STOP_FIELD if contrast and enabled else TRACK if enabled else PILL
    if active:
        fill=_tone(fill,STOP_FIELD_HOT if contrast else PROGRESS,active)
        base=_tone(base,FIELD_HOT,active)
    if key[0]=="level":
        # The three fields share a quiet surface until the user scrubs.
        fill=_tone(base,fill,min(1.,max(0.,active,down)))
    rim=min(1.,.65*active+.25*down)
    edge=(*ACCENT_HOT[:3],rim)
    if key[0]=="amount" and rim<.18:
        edge=(*TEXT[:3],.18)
    _progress(c,shape,base,fill,fraction,min(shape[2:])/2,edge=edge,edge_w=u)
    # Keep text on the resting baseline throughout hover, drag and release.
    ink=TEXT if enabled else MUTED
    if prefix is None:
        _percent_label(c,box,label,size,ink)
    else:
        x,y,w,h=box
        baseline=y+(h-_percent_height(size*u))*.5
        c.text(x+12*u,baseline,prefix,MUTED,size)
        c.text(x+w-12*u,baseline,label,ink,size,right=True)


def _scrub_cell(c,key,box,fraction,label,size=design.TYPE_BODY,*,data=None,prefix=None,on_stop=False,enabled=True,hit_box=None):
    """Keep the original input rectangle and payload independent of stretch."""
    if c.dry:return
    _scrub_capsule(c,key,box,fraction,label,size,enabled,prefix,on_stop=on_stop)
    c.hit(key,*(hit_box or box),data)


def _stop_percent(c,key,x,y,width,fraction,data):
    u=c.u
    box=(x,y+3*u,width*u,design.NUMBER_HEIGHT*u)
    _scrub_cell(c,key,box,fraction,"%.0f%%"%(fraction*100),design.TYPE_SMALL,data=data,on_stop=True)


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
    pitch=design.LAYER_STEP*c.u
    bottom=c.y-count*pitch+3*c.u
    _gap(c,count*design.LAYER_STEP)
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
        hi=min(hi,c.clip[1]-design.LAYER_HEIGHT*c.u)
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


def _land_rows(owner,base,src,dst):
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
    ui.landing=(base,dst,ui.anim.motion_time())
    ui.anim.request_motion(ui.landing[2]+motion.RELEASE_TIME)
    if getattr(ui,"gesture",None):ui.gesture.key=("selectlayer",)+base+("layer:%d"%dst,)
    # A row index is a slot, not the identity of the selected fill.
    ui.anim.discard_layers(ui.region,base)
    _wake_region(now+motion.DROP_TIME)
    if src==dst:return
    active=index(min(len(owner.layers)-1,max(0,owner.layer_index)))
    owner.layers.move(src,dst)
    owner.layer_index=active
    for attr in ("inspector","edit","image_move"):
        setattr(ui,attr,path(getattr(ui,attr,None)))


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
        with props.mute_updates():
            ops._set_gradient(receiver.layers.add(),values)
            receiver.layer_index=len(receiver.layers)-1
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
    _land_rows(owner,base,src,dst)
    if src==dst:return
    grade.request(context.scene,("move",base[1] if base[0]=="mask" else -1,src,dst))
    _undo_step()

def _gradients(c, settings, key, base):
    owner=c.owner(base)
    u=c.u
    count=len(owner.layers)
    if base[0]=="mask":
        _gap(c,34)
        title=c.fit(owner.name,c.x1-c.x0-120*u,design.TYPE_BODY)
        c.text(c.x0,c.y+11*u,title+" Effects",TEXT,design.TYPE_BODY)
        k=("clearstack",)+base
        if count or owner.fill or owner.grad1.enabled or owner.grad2.enabled:
            c.text(c.x1,c.y+11*u,"Reset",_hover(c,k,MUTED,ERROR),right=True)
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
            _list_cell(c,row,x,y,r-x,fill,c.hovered(row),layer=True,lift=strength,selected=selected,
                       moving=getattr(ui,"row_springs",None) and (base,i) in ui.row_springs)
            # Grip, visibility, layer name, opacity and actions have separate bounds.
            _icon(c,"dragable",x+4*u,y+24*u,design.ICON_SMALL)
            c.hit(row,x-design.ROW_INSET*u,y,design.LAYER_GRIP*u,design.LAYER_HEIGHT*u,
                  (y,design.LAYER_STEP*u,"grip"))
            _eye(c,("visible",)+path,x+20*u,y+16*u,g.enabled)
            left=x+48*u
            field=r-96*u
            _color_thumb(c,row,g,field-32*u,y+12*u,24*u,selected)
            c.text(left,y+28*u,c.fit(_layer_name(g),field-left-40*u),TEXT if g.enabled else MUTED)
            mode=("choice","mode")+path
            label=g.bl_rna.properties["mode"].enum_items[g.mode].name
            mw=min(field-left-5*u,_width(label,design.TYPE_SMALL*u)+26*u)
            if c.hovered(mode):
                c.shape(left-4*u,y+3*u,mw,20*u,TRACK,5*u)
            c.text(left,y+9*u,label,TEXT if c.hovered(mode) else MUTED,design.TYPE_SMALL)
            _chevron(c,mode,left+mw-14*u,y+13*u,16)
            c.hit(mode,left-4*u,y+2*u,mw,22*u)
            k=("amount",)+path
            _scrub_cell(c,k,(field,y+8*u,64*u,design.BUTTON_HEIGHT*u),g.opacity*.01,
                        "%.0f%%"%g.opacity,design.TYPE_BODY,enabled=g.enabled,data=(field,64*u),
                        hit_box=(field,y+4*u,64*u,design.FIELD_HEIGHT*u))
            more=("more",)+path
            mx,my=r-12*u,y+24*u
            strength=_ease((ui.region,"hot",more),float(c.hovered(more)))
            if strength:_elastic(c,more,mx-14*u,my-14*u,28*u,28*u,(*PILL_ON[:3],strength),14*u,profile=motion.Button.MORE)
            _icon(c,"more",mx,my,design.ICON_LARGE,key=more,profile=motion.Button.MORE)
            c.hit(more,mx-16*u,my-17*u,32*u,34*u)
    if not count:
        _gap(c,60 if base[0]=="mask" else 24)
        c.text((c.x0+c.x1)/2,c.y+9*u,"Add a color, gradient or UV Texture" if base[0]=="mask" else "No global layers. Add a layer to begin",MUTED,design.TYPE_BODY,center=True)
    if base[0]!="mask":
        _gap(c,design.ACTION_HEIGHT+12)
        _add_button(c,base)
        _gap(c,design.SECTION_BOTTOM)
    if owner.grad1.enabled or owner.grad2.enabled:
        for _ in _section(c,key,"Legacy fills"):
            for n in (1,2):
                _gradient(c,settings,base,"grad%d"%n,n)
            if base[0]!="mask":_gap(c,design.SECTION_BOTTOM)


_SELECTION_SLIDERS = (
    ("hue_shift","Hue",-180.,180.,"%+.1f°"),
    ("chroma","Saturation",-100.,100.,"%+.1f"),
    ("lightness","Lightness",-100.,100.,"%+.1f"),
    ("tolerance","Tolerance",0.,100.,"%.1f"),
    ("softness","Feather",0.,100.,"%.1f"),
    ("strength","Amount",0.,100.,"%.1f%%"),
)


def _selection_palette(item, colors):
    # Keep the original palette order while replacing a color. Manual samples
    # and saved colors from an earlier render always have a reachable swatch.
    saved = [tuple(rule.source_color) for rule in item.selections]
    extra = [rgb for rgb in saved if rgb not in colors]
    chosen = set(saved)
    budget = selection_colors.LIMIT-len(saved)
    result = []
    for rgb in colors:
        if rgb not in chosen:
            if budget <= 0:continue
            budget -= 1
        result.append(rgb)
    return result+extra


def _frame_lighting(c,scene):
    # One Canvas lives for one draw. Validate the mask names once across
    # measurement, paint and floating tools, including an unavailable source.
    if not hasattr(c,"lighting"):
        c.lighting=ops.lighting_for(scene)
    return c.lighting


def _light_notice(settings,session,*,setup=False):
    """Return one inline message for the current pass source, or None when ready."""
    scene=settings.id_data
    if ops.reading:
        return "Preparing Light Passes","Reading the rendered image",None,"","render"
    if ops.rendering():
        return "Rendering Light Passes","Available when rendering finishes",None,"","render"
    if scene.render.engine!="CYCLES":
        return "Light Passes Unavailable","Switch the render engine to Cycles",None,"","render"
    if not settings.light_pass:
        return "Light Passes Are Off","Enable before rendering",("notice_action","light_setup"),"Enable","stacks"
    if setup:
        if session is None or not session.transmission:
            target="transmission" if session else "light passes"
            return "Render Required","Capture "+target,("notice_action","render_now"),"Render","render"
    elif session is None:
        return "Light Passes Unavailable",ops.lighting_unavailable(scene),None,"","render"
    return None


def _selection_controls(c,settings):
    index=settings.index
    item=settings.items[index]
    target=(settings.layer,item.name)
    session=_frame_lighting(c,settings.id_data)
    if session is not None:
        profile=session.profiles[index]
        diffuse=profile.available if ui.all_passes==target or item.selections else profile.main
        if diffuse.isdisjoint(("diffuse_direct","diffuse_indirect")):
            return
    for _ in _section(c,"mask_selection","Selection Colors",reset=bool(len(item.selections))):
        u=c.u
        if session is None:
            _inline(c,*_light_notice(settings,session))
            _gap(c,design.SECTION_BOTTOM)
            continue
        colors=session.mixer.palettes[index]
        swatches=_selection_palette(item,colors)
        n=min(item.selection_index,len(item.selections)-1)
        rule=item.selections[n] if n>=0 else None
        source=tuple(rule.source_color) if rule else None
        _gap(c,36)
        if not c.dry:
            row=design.SLIDER_HEIGHT*u
            cy=c.y+18*u
            radius=10*u
            step=min(row,(c.x1-c.x0-row)/selection_colors.LIMIT)
            rules={tuple(r.source_color):r for r in item.selections}
            for j,rgb in enumerate(swatches):
                key=("selection_swatch",*target,rgb)
                x=c.x0+j*step
                original=selection_colors.display(rgb)
                saved=rules.get(rgb)
                changed=selection_colors.active_color(saved,rgb,original) if saved else None
                _color_chip(c,key,original,x,cy-radius,2*radius,
                            selected=source==rgb,replacement=changed)
                c.hit(key,x+radius-step*.5,c.y,step,36*u)
            _pipette(c,c.x1,cy-12*u,("selection_pick",*target))
        for _ in _reveal(c,"selection_hint",rule is None):
            _gap(c,design.SETTING_STEP)
            c.text(c.x0,c.y+design.PAD*u,c.fit("Choose a swatch or sample the object",c.x1-c.x0),MUTED)
        for _ in _reveal(c,"selection_detail",rule is not None):
            if rule is None:
                # The last rule can be deleted while its section is closing.
                # Retain only the measured space, never a removed RNA pointer.
                _gap(c,getattr(ui,"selection_detail_height",0.))
                continue
            start=c.y
            path=("selection",*target,n,source)
            _gap(c,design.OPTION_GAP)
            _color_row(c,("selection_color",*target,n,source),rule.replacement,"Replace Color",icon=None)
            for spec in _SELECTION_SLIDERS:_slider(c,path,spec)
            _gap(c,design.ACTION_HEIGHT+12)
            half=(c.x1-c.x0)/2
            left=c.x0-4*u
            showing=_selection_mask_path()==path
            _button(c,left,half,c.y,"Hide Mask" if showing else "Show Mask",
                    ("selection_show",*path[1:]),showing)
            _button(c,left+half+8*u,half,c.y,"Remove",("selection_remove",*path[1:]))
            _gap(c,design.SECTION_BOTTOM)
            if c.dry:ui.selection_detail_height=(start-c.y)/u


def _close_selection_wheel():
    if _wheel_active(ui) and ui.sheet[0][1:2]==("selection_color",):
        _retire_sheet()


def _commit_selection(scene):
    ui.selection_mask=None
    grade.request(scene,("light",))
    _undo_step()
    _redraw()


def _select_source(item,source):
    ui.selection_mask=None
    for i,rule in enumerate(item.selections):
        if tuple(rule.source_color)==source:
            item.selection_index=i
            _redraw()
            return i
    if len(item.selections)>=selection_colors.LIMIT:
        _say("Remove a color to add another")
        return
    with props.mute_updates():
        rule=item.selections.add()
        rule.source_color=source
        rule.replacement=selection_colors.display(rule.source_color)
        item.selection_index=len(item.selections)-1
    ui.reveal="mask_selection"
    _undo_step()
    _redraw()
    return item.selection_index


def _selection_action(context,settings,item,key):
    kind=key[0]
    scene=context.scene
    session=ops.lighting_for(scene)
    if session is None:return
    if kind=="selection_swatch":
        index=_select_source(item,key[3])
        ui.anim.swatch_tap=key
        if index is not None and _wheel_active(ui):
            source=tuple(item.selections[index].source_color)
            path=(*key[1:3],index,source)
            _wheel_open(settings,("selection_color",*path),(("selection",*path),"replacement"))
        return
    if kind=="selection_pick":
        if ui.pick is not None:
            _stop_pick()
            return
        _close_selection_wheel()
        ui.selection_mask=None
        for axis in ("pick_x","pick_y"):ui.anim.reset_track(axis)
        ui.pick=dict(target=key,pixels=session.mixer.base,at=None,window=context.window,
                     sample=(session.mixer,session.masks[settings.index]),premul=False)
        context.window.cursor_modal_set("EYEDROPPER")
        return
    path=("selection",*key[1:])
    if _owner(settings,path) is None:return
    if kind=="selection_color":
        ui.selection_mask=None
        _wheel_open(settings,key,(path,"replacement"))
    elif kind=="selection_show":
        ui.selection_mask=None if getattr(ui,"selection_mask",None)==path else path
        _redraw()
    elif kind=="selection_remove":
        _close_selection_wheel()
        item.selections.remove(path[3])
        item.selection_index=max(0,min(path[3],len(item.selections)-1))
        _commit_selection(scene)


def _tool_button(c,label,key,active):
    _gap(c,design.ACTION_HEIGHT+design.OPTION_GAP)
    if c.dry:return
    inset=design.HEADER_INSET*c.u
    _action_atom(c,key,c.px+inset,c.y,WIDTH*c.u-2*inset,label,
                 _hover(c,key,ROW if active else PILL),size=design.TYPE_BODY)


def _mask_detail(c, settings):
    if not 0<=settings.index<len(settings.items):
        return
    index=settings.index
    # Edit Lighting follows the selected object, even during a batch edit.
    target=(settings.layer,settings.items[index].name)
    _tool_button(c,"Edit Lighting",("advanced",*target),ui.advanced==target)
    _gap(c,4)
    if not settings.items[index].marked:
        index=next((i for i,it in enumerate(settings.items) if it.marked),index)
    path=("mask",index)
    _slider(c,path,("feather","Edge Feather",0.,12.,"%.1f px"))
    _gap(c,12)
    _selection_controls(c,settings)
    _sliders(c,"mask_tune","Light & Color",path,LOCAL)
    # A curve belongs to the selected object even when other rows are marked.
    owner=settings.items[settings.index]
    node=grade.curve_node(settings.id_data,settings.index)
    changed=(node is not None and not grade.curve_is_flat(node)) or _is_set(owner,LEVEL_SLIDERS)
    for _ in _section(c,"mask_levels","Curves & Levels",reset=changed):
        _levels(c,owner,settings.id_data,settings.index)


def _object_header(settings):
    return ui.tab in {"mask","layers"} and 0<=settings.index<len(settings.items)


def _header(c,settings,compact=False):
    u=c.u
    _gap(c,design.HEADER_INSET)
    _pills(c,("tab",),("Global","Objects","Layers"),("picture","mask","layers").index(ui.tab),room=48*u)
    x=c.x1-design.PANEL_RADIUS*u
    _circle_action(c,("fold",),x,c.y,"subtract",20,c.fold)
    if compact:return
    c.alpha*=_body_visibility(c.fold)
    obj=_object_header(settings)
    unavailable=ui.tab!="picture" and (not obj or ui.no_active)
    item=settings.items[settings.index] if obj else None
    _gap(c,design.EDITOR_HEAD-design.ACTION_OFFSET-design.FIELD_HEIGHT-12)
    if unavailable:
        title="Object Settings"
    else:
        title=item.name if obj else "Image Settings"
        reset=("resetmask",) if obj else ("resetall",)
        c.text(c.x1,c.y+19*u,"Reset Object" if obj else "Reset All",_hover(c,reset,MUTED,ERROR),right=True)
        c.hit(reset,c.x1-100*u,c.y,104*u,36*u)
    c.text(c.x0,c.y+18*u,c.fit(title,220*u,design.TYPE_TITLE),TEXT,design.TYPE_TITLE)
    _gap(c,design.FIELD_HEIGHT)
    c.text(c.x0,c.y+15*u,"Preset",FAINT if unavailable else MUTED)
    x=c.x0+104*u
    if unavailable:
        _field_shell(c,None,x,c.y,220*u,PANEL,PILL)
        c.text(x+16*u,c.y+15*u,"Select preset",FAINT)
        _icon(c,"arrow_down",x+192*u,c.y+design.FIELD_RADIUS*u,design.ICON_LARGE,.45)
    else:
        name=item.recipe if obj else settings.look
        dirty=bool(name and not obj and _modified(settings))
        _field(c,x,c.y,220*u,(name+("*" if dirty else "")) or "Select preset",("recipes",) if obj else ("looks",))
    _gap(c,12)


def _field_open(key):
    return bool(ui.sheet and ui.sheet[0] in (key,("colorwheel",)+key)) or (
        key==("wheel_mode",) and _wheel_active(ui) and ui.sheet[3]["options"])


def _chevron(c,key,x,y,size):
    if c.dry:return
    turn=_ease((ui.region,"turn",key),float(_field_open(key)))
    _icon(c,"arrow_down",x,y,size,angle=-math.pi*turn)

def _field_shell(c,key,x,y,w,fill,edge,profile=None):
    u=c.u
    h=design.FIELD_HEIGHT*u
    r=design.FIELD_RADIUS*u
    if profile is None:
        c.shape(x,y,w,h,fill,r,edge=edge,edge_w=u)
    else:
        _elastic(c,key,x,y,w,h,fill,r,profile=profile,edge=edge,edge_w=u)


def _field(c,x,y,w,label,key,rgb=None):
    u=c.u
    opened=_field_open(key)
    fill=PILL if opened else _hover(c,key,PANEL,PILL)
    edge=PILL if opened else EDGE if EDGE==TRACK else _hover(c,key,EDGE,TRACK)
    blend_mode=_blend_key(key)
    closing=getattr(ui,"fading_sheet",None)
    transitioning=opened or bool(closing and closing[0]==key)
    _field_shell(c,key,x,y,w,fill,edge,None if blend_mode else motion.Button.DROPDOWN)
    if rgb is not None:
        _color_chip(c,("thumb",)+key,rgb,x+w-32*u,y+8*u,24*u,owner=key,selected=opened)
    pad=16*u
    muted=rgb is None and (label=="Select preset" or (ui.box and x<ui.box[0]))
    c.text(x+pad,y+15*u,c.fit(label,w-pad-40*u),MUTED if muted else TEXT)
    if rgb is None:_chevron(c,key,x+w-28*u,y+design.FIELD_RADIUS*u,24 if blend_mode or transitioning else 24+.6*_lift(c,key)/u)
    c.hit(key,x,y,w,design.FIELD_HEIGHT*u)


def _content(c, settings, context):
    if ui.tab=="layers":
        if not ui.no_active and 0<=settings.index<len(settings.items):
            _gradients(c,settings,"mask_gradients",("mask",settings.index))
        else:
            _inline(c,"No Object Selected","Select an object to edit",("notice_action","objects"),"Objects","stacks")
    elif ui.tab == "picture":
        _picture_tab(c, settings, context)
    else:
        _mask_tab(c, settings, context)


def _switch(c, label, key, on):
    """The track and thumb share one elastic capture, with fixed input bounds."""
    u = c.u
    _gap(c,design.SWITCH_STEP)
    if c.dry:
        return
    # Text and switch must disappear together at the scrolling/reveal edge.
    opacity=_line_opacity(c,c.y+design.CONTROL_BASELINE*u,design.TYPE_BODY)
    if not opacity:return
    _control_label(c,label,on)
    previous=c.alpha
    c.alpha*=opacity
    _switch_atom(c,key,on,c.x1-motion.SWITCH_WIDTH*u,c.y+design.SWITCH_INSET*u)
    c.alpha=previous
    if opacity>.5:
        c.hit(key,c.x0,c.y,c.x1-c.x0,design.NUMBER_HEIGHT*u,(float(on),motion.SWITCH_TRAVEL*u))


def _switch_atom(c,key,on,x,y):
    """The host owns the label and hit area. All switches share this paint path."""
    held=ui.press==key
    drag=getattr(ui,"switch_drag",None) if held else None
    hovered=c.hovered(key)
    t,sx,sy,sw,sh,kx,ky,kw,kh=ui.anim.switch_pose(
        ui.region,key,c.u,x,y,drag[1] if drag else float(on),hovered,held,
        bool(drag and drag[2]),getattr(ui,"gesture",None))
    track=tuple(a+(b-a)*t for a,b in zip(TRACK,FILLED))
    c.shape(sx,sy,sw,sh,track,min(sw,sh)/2,edge=MUTED if hovered else None,edge_w=1 if hovered else 0)
    c.shape(kx,ky,kw,kh,TEXT,min(kw,kh)/2)


def _switch_position(original, dx, travel):
    return max(0.,min(1.,original+dx/travel))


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

def _curve_owner(scene,index):
    settings=scene.crypto_color
    if index is None:return settings
    if index==settings.index and 0<=index<len(settings.items):return settings.items[index]


def _curve_points(node):
    # Keep every untouched coordinate at Blender's full precision.
    return [[[*point.location,point.handle_type] for point in curve.points]
            for curve in node.mapping.curves]


def _curve_limits(points,i,axis):
    if axis:return 0.,1.,3
    if i==0 or i==len(points)-1:return points[i][0],points[i][0],3
    return points[i-1][0]+.001,points[i+1][0]-.001,3


def _curve_valid(scene,key):
    owner=_curve_owner(scene,key[1])
    selection=key[2]
    return (owner is not None and selection==getattr(ui,"curve_selection",None)
            and selection[:2]==(scene.session_uid,owner.as_pointer()))


def _curve_press(scene,key):
    ui.press_moved=False
    _,index,(_,_,ch,i,count),axis=key
    node=grade.curve_node(scene,index) if _curve_valid(scene,key) else None
    if not node or len(node.mapping.curves[ch].points)!=count:
        ui.press=None
        return
    data=_curve_points(node)
    ui.curve_edit=dict(key=key,data=data,original=json.dumps(data),
                       stored=_curve_owner(scene,index).curves,value=data[ch][i][axis],
                       limits=_curve_limits(data[ch],i,axis))
    _kick_bubble(key,42.)


def _curve_step_spec(e):
    return "curve_field",e["target"]["limits"]


def _curve_restore(scene,edit):
    if not _curve_valid(scene,edit["key"]):return
    index=edit["key"][1]
    grade.set_curve(scene,edit["original"],index=index)
    _curve_owner(scene,index).curves=edit["stored"]


def _curve_preview(scene,e,value):
    edit=e["target"]
    if not _curve_valid(scene,edit["key"]):raise ValueError("Point unavailable")
    _,index,(_,_,ch,i,count),axis=edit["key"]
    low,high,_=edit["limits"]
    value=max(low,min(high,value))
    point=edit["data"][ch][i]
    if point[axis]==value:return
    e["before_step"]=edit
    point[axis]=value
    grade.set_curve(scene,json.dumps(edit["data"]),index=index)


def _entry_number(text):
    try:
        value = float(text.replace(",", ".").replace("−", "-"))
    except ValueError:
        raise ValueError("Enter a number")
    if not math.isfinite(value):
        raise ValueError("Enter a finite number")
    return value


def _entry_hex(text):
    if not re.fullmatch(r"#?[0-9a-fA-F]{6}", text):
        raise ValueError("Enter six HEX digits")
    return hexc(text.lstrip("#"))[:3]


def _curve_commit(scene,e,text):
    value = _entry_number(text)
    _curve_preview(scene,e,value)
    edit=e["target"]
    if json.dumps(edit["data"])!=edit["original"]:_undo_step()
    elif "before_step" in e:_curve_restore(scene,edit)


def _begin_adjustment(context, path, adjustment, label, targets=None, *, view=None):
    if view is None:
        view = ui
    try:
        options = {}
        if targets is not None:
            options = dict(all_objects=len(targets) > 1, targets=tuple(it.name for it in targets))
        drag_preview.begin(context, view, None, path, adjustment=adjustment, **options)
    except (RuntimeError, ValueError, BufferError, MemoryError, ImportError) as exc:
        view.drag_preview = None
        print(f"CryptoFiner {label} preview unavailable:", exc)


def _curve_begin_preview(context, index):
    path = ("mask", index) if index is not None else ("picture",)
    _begin_adjustment(context, path, "curves", "curve")
    ui.curve_retry_until = time.perf_counter() + .25 if not bpy.app.background and grade.busy() else 0.


def _curve_retry_preview(scene, view):
    """Reacquire the original editor after a preceding light commit settles."""
    selection = view.curve_selection
    owner = _curve_owner(scene, view.curve_owner)
    if (view.press_version != ops.mask_map_version or not selection or owner is None
            or selection[:2] != (scene.session_uid, owner.as_pointer())):
        return
    path = ("mask", view.curve_owner) if view.curve_owner is not None else ("picture",)
    for window in bpy.context.window_manager.windows:
        if window.scene != scene:
            continue
        for area in window.screen.areas:
            if area.type != "IMAGE_EDITOR":
                continue
            for region in area.regions:
                if region.as_pointer() == view.region:
                    with bpy.context.temp_override(window=window, area=area, region=region):
                        _begin_adjustment(bpy.context, path, "curves", "curve", view=view)
                    return


def _curve_drag(context,key,x,fine):
    dx=x-ui.press_at_xy[0]
    if not ui.press_moved and abs(dx)<=2:return
    if not _curve_valid(context.scene,key):return
    _,index,(_,_,ch,i,count),axis=key
    edit=ui.curve_edit
    if not ui.press_moved:
        ui.press_moved=True
        ui.curve_data,ui.press_value,ui.curve_stored=edit["data"],edit["original"],edit["stored"]
        ui.curve_owner,ui.curve_scene,ui.curve_fallback=index,None,False
        _curve_begin_preview(context,index)
    width=design.SLIDER_WIDTH*ui.overlay_scale
    raw=edit["value"]+dx/width*(.1 if fine else 1.)
    low,high,_=edit["limits"]
    value=max(low,min(high,raw))
    ui.gesture.resist((raw-value)*width)
    point=ui.curve_data[ch][i]
    if point[axis]!=value:
        point[axis]=value
        _curve_update(context.scene)


def _curve_release(scene,key,cancel):
    if ui.press_moved:
        _finish_curve(scene,cancel or not _curve_valid(scene,key))
    elif not cancel and _curve_valid(scene,key) and _find(*ui.mouse)[0]==key:
        _entry("%.3f"%ui.curve_edit["value"],"curve_field",ui.curve_edit,key)
    ui.curve_edit=None


def _curve_remove(scene,index,data,scope,i):
    points=data[scope[2]]
    if not 0 < i < len(points)-1:return
    point=points.pop(i)
    grade.set_curve(scene,json.dumps(data),index=index)
    selected=getattr(ui,"curve_selection",None)
    if selected and selected[:3]==scope:
        if selected[3]==i:
            # Keep only the two display values while the row folds away.
            ui.removed_point=selected,point[:2]
            ui.curve_selection=None
        else:
            # Deleting a neighbour must keep the same point selected.
            ui.curve_selection=(*scope,selected[3]-int(i<selected[3]),len(points))
    _undo_step()


def _change_curve(scene,coords,x,y,begin=False,remove=False):
    ui.tip=ui.tip_due=None
    ui.graph_rest=(x,y)
    x0,y0,w,h,ch=coords[:5]
    px=min(1.,max(0.,(x-x0)/w))
    py=min(1.,max(0.,(y-y0)/h))
    if begin:
        index=coords[5] if len(coords)>5 else None
        owner=_curve_owner(scene,index)
        if owner is None:return False
        scope=scene.session_uid,owner.as_pointer(),ch
        if len(coords)>6 and coords[6]!=(scope,ui.channel):return False
        node=grade.curve_node(scene,index)
        if not node:return False
        data=_curve_points(node)
        points=data[ch]
        dist=[math.hypot((p[0]-px)*w,(p[1]-py)*h) for p in points]
        i=dist.index(min(dist))
        near=dist[i]<=w*10/312
        if remove:
            if near:_curve_remove(scene,index,data,scope,i)
            return False
        ui.curve_owner=index
        ui.curve_scene=None
        ui.curve_fallback=False
        ui.curve_data=data
        ui.press_value=json.dumps(data)
        ui.curve_stored=owner.curves
        ui.curve_previous=getattr(ui,"curve_selection",None)
        if not near and .003<px<.997:
            i=next((j for j,p in enumerate(points) if p[0]>=px),len(points)-1)
            if min(abs(p[0]-px) for p in points)>.002:
                points.insert(i,[px,py,"AUTO"])
            else:i=min(range(len(points)),key=lambda j:abs(points[j][0]-px))
        ui.curve_index=i
        ui.curve_selection=(*scope,i,len(points))
        if near:return True
    points=ui.curve_data[ch]
    i=ui.curve_index
    low,high,_=_curve_limits(points,i,0)
    px=max(low,min(high,px))
    if not begin and points[i][0]==px and points[i][1]==py:return True
    points[i][:2]=[px,py]
    _curve_update(scene)
    return True


def _curve_update(scene):
    if bpy.app.background or not ui.press or ui.press[0] not in {"graph","curve_field"}:
        grade.set_curve(scene,json.dumps(ui.curve_data),index=ui.curve_owner)
        ui.curve_fallback=True
    else:
        # One replaceable position per view. Build Blender's private curve
        # outside draw and never queue intermediate input samples.
        if ui.curve_scene is None:
            ui.curve_scene=(scene.name,scene.session_uid)
            _schedule(_curve_tick,0.)

def _curve_tick():
    pending=False
    for v in tuple(_views.values()):
        token=getattr(v,"curve_scene",None)
        if not token:continue
        name,uid=token
        scene=bpy.data.scenes.get(name)
        if not scene or scene.session_uid!=uid or not v.press or v.press[0] not in {"graph","curve_field"} or not v.curve_data:
            v.curve_scene=None
            continue
        value=json.dumps(v.curve_data)
        had_preview = v.drag_preview is not None
        updated = drag_preview.adjust(scene,v,curve=value)
        if not updated and not v.curve_fallback and (had_preview or v.curve_retry_until):
            # Keep just the latest pose. A graph write here starts another job
            # and can strand the whole gesture on the compositor path.
            if had_preview and not v.curve_retry_until:
                v.curve_retry_until=time.perf_counter()+.25
            if grade.busy() and time.perf_counter() < v.curve_retry_until:
                pending=True
                continue
            v.curve_retry_until=0.
            if not grade.busy():
                _curve_retry_preview(scene,v)
                updated=drag_preview.adjust(scene,v,curve=value)
        if not updated:
            if grade._compositing["running"] and not grade._free():
                pending=True
                continue
            v.curve_fallback=True
            grade.set_curve(scene,value,index=v.curve_owner)
            grade.tree_of(scene).update_tag()
        v.curve_scene=None
        _request_redraw(v,time.perf_counter())
    return .016 if pending else None


def _finish_curve(scene,cancel):
    pending=ui.curve_scene
    ui.curve_scene=None
    ui.curve_retry_until=0.
    if cancel:
        owner=_curve_owner(scene,ui.curve_owner)
        if ui.curve_fallback and owner and owner.as_pointer()==ui.curve_selection[1]:
            grade.set_curve(scene,ui.press_value,index=ui.curve_owner)
            owner.curves=ui.curve_stored
        ui.drag_preview=None
    else:
        value=json.dumps(ui.curve_data)
        # A release can precede the timer. Bridge with the final pose.
        if pending and ui.drag_preview:
            drag_preview.adjust(scene,ui,curve=value)
        if value!=ui.press_value or ui.curve_fallback:
            grade.set_curve(scene,value,index=ui.curve_owner)
        drag_preview.finish(scene,ui,request=False)
        if value!=ui.press_value:_undo_step()
    ui.curve_data=None
    ui.curve_stored=None


def _level_cell(c,column,label):
    u=c.u
    width=(design.CONTENT_WIDTH-2*design.FIELD_GAP)/3
    x=c.x0+column*(width+design.FIELD_GAP)*u
    c.text(x,c.y+design.LEVEL_LABEL_OFFSET*u,label,MUTED,design.TYPE_BODY)
    return x,c.y+design.LEVEL_INSET*u,width*u,design.FIELD_HEIGHT*u


def _curve_fields(c,index,selection,points):
    closing=selection is None
    for _ in _reveal(c,"curve_coordinates",selection is not None):
        _gap(c,design.CURVE_COORD_ROW)
        if c.dry:continue
        if closing:
            if not getattr(ui,"removed_point",None):continue
            selection,values=ui.removed_point
        else:
            values=points[selection[3]]
        i=selection[3]
        gap=design.CURVE_COORD_GAP*c.u
        width=(c.x1-c.x0-gap)/2
        for axis,label in enumerate(("In","Out")):
            box=(c.x0+axis*(width+gap),c.y+8*c.u,width,design.CURVE_COORD_HEIGHT*c.u)
            value=values[axis]
            key=("curve_field",index,selection,axis)
            if not closing:
                low,high,_=_curve_limits(points,i,axis)
                if high>low:
                    _scrub_cell(c,key,box,value,"%.3f"%value,prefix=label)
                    continue
            _scrub_capsule(c,key,box,value,"%.3f"%value,design.TYPE_BODY,closing,prefix=label)


def _levels(c,st,scene,owner_index=None):
    u=c.u
    _setting_row(c,"Channel",ui.channel,("channel",))
    _gap(c,136)
    channel={"RGB":3,"Red":0,"Green":1,"Blue":2}[ui.channel]
    selection=getattr(ui,"curve_selection",None)
    scope=scene.session_uid,st.as_pointer(),channel
    if selection and selection[:3]!=scope:selection=None
    removed=getattr(ui,"removed_point",None)
    if removed and (selection or removed[0][:3]!=scope):ui.removed_point=None
    node=grade.curve_node(scene,owner_index) if selection or not c.dry else None
    curve=node.mapping.curves[channel] if node else None
    points=None
    if curve:
        dragging=(selection and ui.press and ui.press[0] in {"graph","curve_field"}
                  and getattr(ui,"curve_data",None))
        points=ui.curve_data[channel] if dragging else [point.location for point in curve.points]
    if selection and (not points or len(points)!=selection[4]):selection=None
    if not c.dry:
        x,y,w,h=c.x0,c.y,320*u,124*u
        c.shape(x,y,w,h,FIELD,12*u)
        for i in (1,2,3):
            c.shape(x+w*i/4,y,1,h,PILL)
            c.shape(x,y+h*i/4,w,1,PILL)
        last=None
        ink=CHANNEL_INK[ui.channel]
        current=getattr(ui,'drag_preview',None)
        target=st.name if owner_index is not None else None
        live=(current.get('curve_draw') if current and current.get('adjustment')=='curves'
              and current.get('curve_target')==target else None)
        for i in range(65):
            t=i/64
            v=live[channel][i] if live is not None else node.mapping.evaluate(curve,t) if node else t
            pt=(x+4*u+(w-8*u)*t,y+4*u+(h-8*u)*max(0,min(1,v)))
            if c.squeeze:pt=(pt[0],pt[1]+(c.anchor-pt[1])*c.squeeze)
            if last:_line(last,pt,(*ink[:3],c.alpha*c.chrome*(1-c.squeeze)),1.6*u)
            last=pt
        if curve:
            for index,point in enumerate(points):
                a,b=point[:2]
                active=selection and index==selection[3]
                box=_flex(c,("graph",) if active else (),x+(w-8*u)*a,y+(h-8*u)*b,8*u,8*u)
                if active:c.shape(box[0]-2*u,box[1]-2*u,box[2]+4*u,box[3]+4*u,ACCENT_HOT,6*u)
                c.shape(*box,TEXT,4*u)
        if curve:
            data=(x+4*u,y+4*u,w-8*u,h-8*u,channel,owner_index,(scope,ui.channel))
            c.hit(("graph",),x,y,w,h,data)
    _gap(c,8)
    _curve_fields(c,owner_index,selection,points)
    if removed and not c.ranges["curve_coordinates"][0]:ui.removed_point=None
    _level_row(c,st,owner_index)
    _gap(c,12)


def _level_text(prop, value):
    return "%.2f" % value if prop == "level_middle" else str(round(value * 2.55))


def _level_row(c,st,owner_index=None):
    _gap(c,design.LEVEL_ROW)
    if c.dry:return
    for i,(prop,label) in enumerate((("level_black","Black"),("level_middle","Midtone"),("level_white","White"))):
        k=("level",prop) if owner_index is None else ("level","mask",owner_index,prop)
        box=_level_cell(c,i,label)
        v=getattr(st,prop)
        amount=_unit(v,.1,5.,1.) if i==1 else v*.01
        _scrub_cell(c,k,box,amount,_level_text(prop, v))

class CCB_PreviewColor(bpy.types.PropertyGroup):
    color_a:bpy.props.FloatVectorProperty(size=3,subtype="COLOR_GAMMA",min=0,max=1,default=(.15,.17,.22))

class CCB_PreviewBG(bpy.types.PropertyGroup):
    shadow_strength:bpy.props.FloatProperty(name="Shadow Catcher", default=0., min=0., max=100.,
        description="Blend the supplied Cycles receiver factor into this background")
    enabled:bpy.props.BoolProperty(default=False)
    include_output:bpy.props.BoolProperty(name="Include in Output",default=False,
        description="Place the enabled background behind Copy Image and Save")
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
    _switch(c,"Enable Override",("bg_enable",),bg.enabled)
    _switch(c,"Include in Output",("bg_output",),bg.include_output)
    _gap(c,design.GROUP_INSET)
    _setting_row(c,"Type",bg.paint.title(),("bg_type",),icon="custom_equalizer")
    inset=design.SETTING_INSET
    if bg.paint=="IMAGE":
        _setting_row(c,"Image",bg.image.name if bg.image else "Choose Image",("image","bg"),icon="upload")
        if ui.upload_error==("bg",):
            _warning(c,"Image Unavailable","Choose another file",("notice_action","browse","bg"),"Browse")
            inset=0
    elif bg.paint=="GRADIENT":
        _gradient(c,context.scene.crypto_color,(),"bg",0)
    else:
        _color_row(c,("solidpick","bg",0),bg.color_a)

    session=_frame_lighting(c,context.scene)
    if session and session.shadow:
        _slider(c,("bg",),("shadow_strength","Shadow Catcher",0.,100.,"%.1f%%"))
        inset=design.OPTION_GAP
    _gap(c,design.SECTION_BOTTOM-inset)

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
    info.sampler(4,"FLOAT_2D","receiver")
    info.push_constant("FLOAT","receiverAmount")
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
    if(receiverAmount>0.){
        bg*=mix(vec3(1.),texture(receiver,uv).rgb,receiverAmount);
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
    static=(im.type=="COMPOSITING" and not scene.crypto_color.glare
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
    from . import output
    shadow=output.shadow_factor(bg,w,h)
    if shadow:
        if _gpu.get("receiver_version")!=ops.mask_map_version:
            rgba=np.ones((h,w,4),np.float32)
            for i,channel in enumerate(shadow):rgba[...,i]=channel[::-1]
            receiver=drag_preview._texture(rgba)
            receiver.filter_mode(True)
            receiver.extend_mode("EXTEND")
            _gpu["receiver"]=receiver
            _gpu["receiver_version"]=ops.mask_map_version
    elif _gpu.get("receiver_version")!=ops.mask_map_version:
        _gpu.pop("receiver",None)
        _gpu.pop("receiver_version",None)
    sh.uniform_sampler("receiver",_gpu["receiver"] if shadow else front)
    sh.uniform_float("receiverAmount",bg.shadow_strength*.01 if shadow else 0.)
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
    _sliders(c,"light","Light & Color",path,SECTION_SLIDERS["light"])
    has_layers=bool(settings.layers or settings.grad1.enabled or settings.grad2.enabled)
    for _ in _section(c,"gradients","Global Layers",reset=has_layers):
        _gradients(c,settings,"legacy",path)
    curve = grade.curve_node(context.scene)
    bent = curve is not None and not grade.curve_is_flat(curve)
    for _ in _section(c, "levels", "Curves & Levels", reset=bent or _is_set(settings, SECTION_SLIDERS["levels"])):
        _levels(c,settings,context.scene)
        for spec in LEVEL_ADJUSTMENTS:_slider(c,path,spec)
        _gap(c,12)
    for _ in _section(c,"effects","Effects",reset=_changed(settings,FX_FIELDS)):
        _slider(c,path,("grain","Grain",0.,100.,"%.1f"))
        _gap(c,design.HEADER_INSET)
        _switch(c,"Vignette",("vignette_enabled",),settings.vignette_enabled)
        for _ in _reveal(c,"vignette_body",settings.vignette_enabled):
            for spec in VIGNETTE_SLIDERS:_slider(c,path,spec)
            _gap(c,design.GROUP_INSET)
        _switch(c,"Bloom",("glare",),settings.glare)
        for _ in _reveal(c,"glow_body",settings.glare):
            for spec in GLARE_SLIDERS:_slider(c,path,spec)
            _color_row(c,("glarepick",),settings.glare_tint)
        # Measure to the visible bottom edge, including the row's own inset.
        reveal=c.ranges["glow_body"][0]
        inset=design.SWITCH_INSET+(design.SETTING_INSET-design.SWITCH_INSET)*reveal
        _gap(c,design.SECTION_BOTTOM-inset)
    bg=context.scene.ccb_preview
    for _ in _section(c,"background","BG Override",reset=bool(bg.image or bg.stops or _changed(bg,BG_FIELDS))):
        _background_controls(c,context)
    _tool_button(c,"Settings",("open_settings",),ui.settings_open)
    _gap(c,design.HEADER_INSET)


def _editor_settings(c,settings,context):
    prefs=_preferences(context)
    changed=(prefs.interface_scale!=DEFAULT_SCALE or prefs.animation_speed!="1"
             or not prefs.compare_magnet or not prefs.show_tooltips or prefs.reduce_motion)
    for _ in _section(c,"preferences","Interface",reset=changed):
        _setting_row(c,"Interface Scale",f"{prefs.interface_scale}%",("interface_scale",))
        _setting_row(c,"Animation Speed",f"{prefs.animation_speed}×",("animation_speed",))
        _gap(c,design.GROUP_INSET)
        _switch(c,"Compare Magnet",("compare_magnet",),prefs.compare_magnet)
        _switch(c,"Show Tooltips",("show_tooltips",),prefs.show_tooltips)
        _switch(c,"Reduce Motion",("reduce_motion",),prefs.reduce_motion)
        _gap(c,design.SECTION_BOTTOM-design.SWITCH_INSET)

    changed=settings.light_pass or settings.layer!="CryptoObject" or settings.min_pixels!=1
    for _ in _section(c,"render_passes","Render & Passes",reset=changed):
        _render_settings(c,settings,context)
    for _ in _section(c,"color_management","Color Management",reset=ui.clip or _changed(settings,CONFIG_FIELDS)):
        views=settings.bl_rna.properties["grade_view"].enum_items
        _setting_row(c,"View Transform",views[settings.grade_view].name,("view",))
        _gap(c,design.GROUP_INSET)
        _switch(c,"Show Clipping",("clip",),ui.clip)
        _gap(c,design.SECTION_BOTTOM-design.SWITCH_INSET)
    changed=_changed(settings,("out_dir","previous_count"))
    for _ in _section(c,"storage","Files & Storage",reset=changed):
        _storage_settings(c,settings)


def _render_settings(c,settings,context):
    scene=context.scene
    layer=grade.view_layer(scene,context.view_layer)
    _switch(c,"UV Pass",("uv_pass",),layer.use_pass_uv)
    message=None
    if scene.render.engine=="CYCLES":
        _switch(c,"Light Passes",("light_setup",),settings.light_pass)
        for _ in _reveal(c,"light_options",settings.light_pass):
            _switch(c,"Shadow Catcher",("shadow_pass",),layer.cycles.use_pass_shadow_catcher)
        if settings.light_pass:
            session=_frame_lighting(c,scene)
            message=_light_notice(settings,session,setup=True)
            if not message and layer.cycles.use_pass_shadow_catcher and not session.shadow:
                message=("Render Required","Capture Shadow Catcher",("notice_action","render_now"),"Render","render")
    else:
        message=_light_notice(settings,None)
    if not message and layer.use_pass_uv and ops.uv_pass is None and not ops.rendering() and not ops.reading:
        message=("Render Required","Capture UV coordinates",("notice_action","render_now"),"Render","render")
    for _ in _reveal(c,"pass_notice",bool(message)):
        _gap(c,design.GROUP_INSET)
        if message:_inline(c,*message)
        else:_gap(c,design.ACTION_HEIGHT)
    _divider(c)
    masks=settings.bl_rna.properties["layer"].enum_items
    _setting_row(c,"Mask Source",masks[settings.layer].name,("matte_type",))
    custom=ui.custom_mask_size or settings.min_pixels not in MASK_SIZES
    label="Custom" if custom else MASK_SIZES[settings.min_pixels]
    _setting_row(c,"Minimum Mask Size",label,("mask_size",))
    for _ in _reveal(c,"custom_pixels",custom):
        u=c.u
        _gap(c,design.SETTING_STEP)
        if not c.dry:
            width=design.SETTING_WIDTH*u
            x,y=c.x1-width,c.y+design.SETTING_INSET*u
            key=("area_px",)
            c.text(c.x0,c.y+design.SETTING_BASELINE*u,"Pixels",MUTED)
            _field_shell(c,key,x,y,width,_hover(c,key,PANEL,PILL),EDGE,motion.Button.PRIMARY)
            c.text(x+design.HEADER_INSET*u,c.y+design.SETTING_BASELINE*u,str(settings.min_pixels)+" px")
            c.hit(key,x,y,width,design.FIELD_HEIGHT*u)
    if settings.mask_read_size!=settings.min_pixels and ops.has_render(scene) and not ops.rendering() and not ops.reading:
        _gap(c,design.GROUP_INSET)
        _inline(c,"Mask Size Changed","Refresh the object list",("notice_action","read_masks"),"Apply","stacks")
        _gap(c,design.SECTION_BOTTOM)
    else:_gap(c,design.SECTION_BOTTOM-design.SETTING_INSET)


def _byte_size(size):
    for unit in ("B","KB","MB","GB","TB"):
        if size<1024 or unit=="TB":
            return f"{size:.0f} B" if unit=="B" else f"{size:.1f} {unit}"
        size/=1024


def _storage_buttons(c,actions):
    u=c.u
    _gap(c,design.ACTION_HEIGHT)
    if c.dry:return
    gap=design.GROUP_INSET*u
    x=c.px+design.HEADER_INSET*u
    width=(c.pw-2*design.HEADER_INSET*u-(len(actions)-1)*gap)/len(actions)
    for name,label in actions:
        _button(c,x,width,c.y,label,(name,))
        x+=width+gap


def _storage_settings(c,settings):
    u=c.u
    root=ops.working_root(settings)
    project=ops.working_path(settings)==settings.bl_rna.properties["out_dir"].default
    label=("Project Folder" if bpy.data.filepath else "Temporary") if project else "Custom"
    _setting_row(c,"Working Files",label,("storage_location",))
    _gap(c,design.GROUP_INSET)
    _inline(c,"Render Data & Masks","Saved images go to a separate folder")
    _gap(c,design.HEADER_INSET)
    _gap(c,design.FIELD_HEIGHT)
    if not c.dry:
        key=("dir_text",)
        width=c.x1-c.x0
        _field_shell(c,key,c.x0,c.y,width,_hover(c,key,PANEL,PILL),EDGE,motion.Button.PRIMARY)
        c.text(c.x0+design.HEADER_INSET*u,c.y+15*u,c.fit(root,width-2*design.HEADER_INSET*u),TEXT)
        c.hit(key,c.x0,c.y,width,design.FIELD_HEIGHT*u)
    _gap(c,design.GROUP_INSET)
    _storage_buttons(c,(("open_working","Open Folder"),("browse_dir","Change…")))
    _divider(c)
    _setting_row(c,"Keep Previous",str(settings.previous_count),("history_count",))
    stamp=(settings.id_data.session_uid,root,ops.read_count,ops.working_owner(settings))
    if ui.storage_stamp!=stamp and not c.dry:
        _scan_storage(ui,stamp)
    snapshot=ui.storage_snapshot if ui.storage_stamp==stamp else None
    size=_byte_size(snapshot[0]) if snapshot else "Unavailable" if ui.storage_error else "…"
    _setting_row(c,"Storage Used",size)
    _gap(c,design.GROUP_INSET)
    if ui.storage_confirm and snapshot and snapshot[1]:
        amount=sum(identity[2] for _,identity in snapshot[1])
        _inline(c,"Free "+_byte_size(amount)+"?","Only unused previous renders")
        _gap(c,design.GROUP_INSET)
        _storage_buttons(c,(("cancel_cleanup","Cancel"),("confirm_cleanup","Clear")))
    elif snapshot and snapshot[1]:
        _storage_buttons(c,(("clear_unused","Clear Unused Files"),))
    else:
        _storage_buttons(c,(("refresh_storage","Refresh Storage"),))
    _gap(c,design.SECTION_BOTTOM)


def _scan_storage(view,stamp,remove=()):
    # Capture Blender references once on the main thread. The worker only
    # sees ordinary paths and the exact identities shown for confirmation.
    view.storage_stamp=stamp
    view.storage_snapshot=view.storage_error=None
    view.storage_confirm=False
    token=view.storage_request=object()
    root=stamp[1]
    job=None
    def tick():
        nonlocal job
        if view.storage_request is not token or _views.get(view.region) is not view:return
        if job is None:
            if ops.rendering() or ops.reading:return .2
            protected=ops.working_protected()
            def scan():
                if remove:managed_files.clear_renders(root,remove,protected,stamp[3])
                return ops.storage_snapshot(root,protected,stamp[3])
            job=ops._aside(scan)
            return .05
        if job[0].is_alive():return .05
        try:view.storage_snapshot=ops._waited(job[1])
        except (OSError,ValueError) as exc:view.storage_error=str(exc)
        _redraw()
    _schedule(tick,0.)


def _marked(st):
    return [it for it in st.items if it.marked]

def _adjustments(item):
    return {prop:getattr(item,prop) for prop in (*TUNE_FIELDS, "curves", "level_black", "level_white", "level_middle")}

def _apply_adjustments(scene,targets,values):
    with props.mute_updates():
        for item in targets:
            for prop,value in values.items():setattr(item,prop,value)
    grade.request(scene)

def _mixed(st,prop):
    if prop not in TUNE_FIELDS:return False
    values={round(getattr(it,prop),5) for it in st.items if it.marked}
    return len(values)>1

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
            with props.mute_updates():
                for k in self.active^active:
                    item=self.target(settings,k)
                    pointer,old=self.original[k]
                    if item is None or item.as_pointer()!=pointer:continue
                    value=self.value if k in active else old
                    if item.enabled!=value:
                        item.enabled=value
                        changed=True
            if changed and not props.muted:grade.request(settings.id_data)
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
    if ui.no_active and value:
        _select_mask(settings,first)
        ui.no_active=False


def _mask_tab(c, settings, context):
    u = c.u
    available=getattr(grade.view_layer(context.scene,context.view_layer),PASS_PROPS[settings.layer])
    # Pass switches configure the next render. Already loaded items stay editable.
    n=len(settings.items)
    _gap(c,design.OBJECT_STEP)
    if not c.dry:
        x=c.x0
        if n:
            key=("mark_all",)
            _checkbox(c,key,x+6*u,c.y+20*u,_mark_state(settings.items))
            c.hit(key,x-10*u,c.y,32*u,design.OBJECT_STEP*u)
            x+=26*u
        c.text(x,c.y+14*u,"Scene Objects",TEXT,design.TYPE_TITLE)
        right=x+_width("Scene Objects",design.TYPE_TITLE*u)+design.GROUP_INSET*u
        c.text(right,c.y+14*u,str(n),MUTED,design.TYPE_TITLE)
        marked=sum(_row_mark(i,it) for i,it in enumerate(settings.items))
        if marked:
            c.text(c.x1,c.y+14*u,f"{marked} marked",TEXT,design.TYPE_VALUE,right=True)
    if n:
        if n>100 and settings.min_pixels==1:
            _gap(c,design.GROUP_INSET)
            _inline(c,"Large Object List","Hide small masks",("filter_masks",),"Filter","stacks")
            _gap(c,design.GROUP_INSET)
        _mask_list(c,settings)
        _gap(c,4)
        if ui.no_active or not 0<=settings.index<n:
            _gap(c,design.GROUP_INSET)
            _inline(c,"No Object Selected","Select an object to edit its settings")
        else:_mask_detail(c,settings)
    else:
        empty=not any(ob.type not in {"CAMERA","LIGHT","EMPTY"} for ob in context.scene.objects)
        _gap(c,design.GROUP_INSET)
        if empty:
            _inline(c,"No Objects in the Scene","Add a mesh to start",("notice_action","add_mesh"),"Add")
        elif available:
            _inline(c,"No Cryptomatte Data","Waiting for render data",glyph="stacks")
        else:
            _inline(c,"No Cryptomatte Data","Enable missing passes",("passes",),"Enable","stacks")


def _add_button(c,base):
    u=c.u
    action=("addlayer",)+base
    x=c.px+design.HEADER_INSET*u
    _action_atom(c,action,x,c.y,(WIDTH-2*design.HEADER_INSET)*u,
                 "Add Effect" if base[0]=="mask" else "Add Layer",_hover(c,action),
                 size=design.TYPE_BODY,pop=getattr(c,"add_wave",0.),icon="add")

def _copy_shimmer(now):
    start = getattr(ui, "copy_start", None)
    if start is None:
        return (0., 0.)
    pose=motion.copy_shimmer(now,start,getattr(ui,"copy_end",None))
    if pose is None:
        ui.copy_start=None
        return (0.,0.)
    _wake_region(ui.anim.now() + motion.WAKE_INTERVAL)
    return pose


def _finish_action(view, action):
    if action:
        view.pending_actions.discard(action)
        if action == "copy_image":
            view.copy_end = view.anim.motion_time()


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
    inset=design.HEADER_INSET*u
    x=c.px+inset
    width=c.pw-2*inset
    gap=8*u
    amount=max(0.,c.progress)
    if amount>0:
        c.y-=56*u*amount
        if not c.dry and (c.add or ui.tab=="mask"):
            inherited=c.alpha
            c.alpha=inherited*min(1.,amount)
            bottom=c.y
            c.y=bottom+inset
            if c.add:
                _add_button(c,("mask",settings.index))
            else:
                w=(width-gap)/2
                for i,label in enumerate(("Copy Adjustments","Paste Adjustments")):
                    k=("paste_adj" if i else "copy_adj",)
                    if i:
                        count=sum(it.marked for it in settings.items)
                        if count:label=f"Paste to {count} object"+("s" if count!=1 else "")
                    enabled=c.apply and (not i or bool(getattr(ui,"adjustments",None)))
                    bx=x+(w+gap)*i
                    fill=_hover(c,k,FILLED if i else PILL,ACCENT_HOT if i else ROW) if enabled else PILL
                    _action_atom(c,k,bx,c.y,w,label,fill,TEXT if enabled else FAINT,
                                 design.TYPE_BODY,hit=enabled,pop=c.wave)
            c.y=bottom
            c.alpha=inherited
    _gap(c,design.OPTION_GAP)
    h=design.FOOTER_HEIGHT*u
    c.shape(c.px,c.y-h,c.pw,h,PANEL,design.PANEL_RADIUS*u)
    _gap(c,design.HEADER_INSET)
    _gap(c,design.ACTION_HEIGHT)
    w=(width-2*gap)/3
    for i,(label,key) in enumerate((("Compare","compare"),("Copy","copy_image"),("Save","save"))):
        a=x+i*(w+gap)
        on=i==0 and ui.wipe is not None
        fill=_hover(c,(key,),TEXT,TEXT_DOWN) if i==2 else _hover(c,(key,),FILLED if on else PILL)
        shimmer = _copy_shimmer(ui.anim.motion_time()) if i == 1 and not c.dry else (0.,0.)
        _action_atom(c,(key,),a,c.y,w,label,fill,ON_WHITE if i==2 else TEXT,shimmer=shimmer)
    _gap(c,38)
    key=("tophotoshop",)
    _text_button(c,key,x+80*u,c.y+11*u,"Send to Photoshop",center=True)
    c.hit(key,x,c.y,160*u,32*u)
    _text_button(c,("open_dir","footer"),x+248*u,c.y+11*u,"Open Folder",center=True)
    c.hit(("open_dir","footer"),x+168*u,c.y,160*u,32*u)
    _gap(c,16)

def _notice_copy(message,detail=""):
    # Blender may append compositor and view-layer context to the scene name.
    if message.startswith("No camera found in scene"):
        scene=re.search(r'No camera found in scene "(.+?)"(?: \(|$)',message)
        return "No active camera",("Set a camera for scene “"+scene[1]+"”." if scene else "Set the scene’s active camera.")
    if message=="Could not move masks. Original paths retained.":
        return "Could not move masks","Original paths kept."
    return message,detail


def _notice_lines(c,message,detail,limit):
    # Measure against the final width so the lines stay put during the spring.
    if not detail and "\n" in message:
        message,_,detail=message.partition("\n")
    title=c.fit(message,limit,design.TYPE_VALUE)
    if not detail and title!=message:
        prefix=title.removesuffix("…")
        cut=prefix.rfind(" ")
        if cut<=0:cut=len(prefix)
        if cut:
            # Prefer a complete clause when the remainder fits on line two.
            stop=max(prefix.rfind(". "),prefix.rfind(": "))
            if stop>0:
                tail=message[stop+1:].strip()
                if c.fit(tail,limit,design.TYPE_CAPTION)==tail:cut=stop+1
            title,detail=message[:cut].rstrip(),message[cut:].strip()
    if not detail:return title,""
    detail=" ".join(detail.splitlines())
    line=c.fit(detail,limit,design.TYPE_CAPTION)
    if line!=detail and message=="No active camera":
        line=c.fit("Set the scene’s active camera.",limit,design.TYPE_CAPTION)
    elif line!=detail and message.lower() in {"image saved","preset saved","preset applied","preset deleted","selection copied","adjustments copied","adjustments pasted"}:
        # Preserve distinguishing suffixes, including file extensions and .001.
        tail=detail[-min(12,len(line)//3):]
        if tail and len(line)>=6:
            head=line[:-len(tail)-1]
            while head and c.fit(head+"…"+tail,limit,design.TYPE_CAPTION)!=head+"…"+tail:
                head=head[:-1]
            if head:line=head+"…"+tail
    return title,line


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
    state,reason=ops.pass_status(context)
    if state=="UNSUPPORTED":
        yield "Render Passes Unavailable",reason,True,None,None
        return
    missing=ops.missing_passes(context,offer_uv=True) if state=="MISSING" else []
    if missing:
        yield "Missing render passes"," · ".join(missing),False,"passes",None
    elif status.startswith(("Render missing ","Enable the «","Missing «")):
        name=settings.layer.removeprefix("Crypto")
        detail="Press F12 to refresh "+name+" masks."
        yield "Cryptomatte missing",detail,True,None,None
    elif status and "F12" not in status:
        text,detail=_notice_copy(status)
        if all(text!=m[0] for m in getattr(ui,"feedback",())):
            if text in notices.MESSAGES:yield text,detail,True,None,None
            else:yield "Mask Extraction Failed",detail or text,True,None,None
    elif state=="STALE":
        yield "Press F12 to refresh the masks.","",False,None,None
    if version:=updates.offer(context):
        yield "Update available","CryptoFiner "+version,False,"install_update",version
    # A previous enable/read can leave F12 in status while the live
    # compositor already has an editable image. Trust the current source.
    if not missing and state!="STALE" and not status.startswith(("Render missing ","Enable the «","Missing «")) and ops.no_render(scene):
        space=getattr(context,"space_data",None)
        image=getattr(space,"image",None)
        if not (image and image.type=="COMPOSITING" and image.has_data and grade.is_on(scene)):
            yield ops.NO_RENDER,"",False,"render_now",None


def _notice_slots(messages,now):
    """New rows push older ones down. A closing row never accepts clicks."""
    if bpy.app.background:
        for msg in messages:yield msg,1.,True
        return
    yield from ui.anim.notice_slots(messages,now,_PASS_NAMES)


_PASS_NAMES=("Combined",)+tuple(kind[6:] for kind in PASS_PROPS)+("UV",)


def _pass_line(c,detail,now,limit):
    # Use one layout at rest and in flight. Changing from a shaped line
    # to clipped glyphs used to blink the unchanged labels at both ends.
    u=c.u
    x=c.x0
    right=x+min(limit,c.pw-168*u)
    y=c.y+15*u
    ink=NOTICE_DETAIL
    names=detail.split(" · ")
    weights=(ui.anim.pass_frame(detail,now) if ui.anim.pass_weights is not None
             else [float(name in names) for name in _PASS_NAMES])
    prior=0.
    gap=_width(" · ",design.TYPE_CAPTION*u)
    for name,p in zip(_PASS_NAMES,weights):
        if p<=0.:continue
        sep=prior*p
        if sep>.5 and x+gap<=right:
            c.text(x+gap*sep/2,y,"·",(*ink[:3],ink[3]*motion.smooth_unit(2*sep-1)),design.TYPE_CAPTION,center=True)
        x+=gap*sep
        width=_width(name,design.TYPE_CAPTION*u)
        # Fade within the allocated slot without clipping the first or last
        # antialiased pixel of a neighbouring glyph.
        alpha=motion.smooth_unit((p-.55)/.45)
        if alpha>0 and x<right:
            label=name if x+width<=right else c.fit(name,right-x,design.TYPE_CAPTION)
            c.text(x,y,label,(*ink[:3],ink[3]*alpha),design.TYPE_CAPTION)
        x+=width*p
        prior=max(prior,p)


def _badge(c,glyph,x,y,d,bright=False,opacity=1.,scale=1.,squash=0.):
    c.shape(x-d/2,y-d/2,d,d,design.NOTICE_BADGE if bright else PILL,d/2)
    _icon(c,glyph,x,y,.56*d*scale/c.u,alpha=opacity,squash=squash,ink=design.NOTICE_TEXT)


def _notice_opacity(rect,u):
    # Fade with penetration depth so reversing a drag reverses the fade immediately.
    x,y,w,h=rect
    depth=0.
    for box in (ui.box,ui.side_box,ui.advanced_box,ui.settings_box,ui.sheet_box):
        if box:
            bx,by,bw,bh=box
            depth=max(depth,min(x+w-bx,bx+bw-x,y+h-by,by+bh-y))
    return 1.-.75*motion.smooth_unit(depth/(12*u))


def _notice(c,context):
    u=c.u
    x=EDITOR_MARGIN*u
    top=c.height-EDITOR_MARGIN*u
    ui.notice_boxes=[]
    # A persistent action owns its slot, even if a recent click also reported it.
    pinned=list(_notices(context))
    messages=[]
    seen=set()
    for msg in [*pinned,*getattr(ui,"feedback",())]:
        title,_,_,action=notices.present(*msg)
        if action=="render_now":title=action
        if title not in seen:
            messages.append(msg)
            seen.add(title)
    w=min(WIDTH*u,c.width-2*x)
    h=design.NOTICE_HEIGHT*u
    now=ui.anim.motion_time() if not bpy.app.background else time.perf_counter()
    cards=[]
    for slot,(msg,p,live) in enumerate(_notice_slots(messages,now)):
        span,diameter,bend=motion.notice_pose(p,w,h)
        row_top=top-bend
        top=row_top-diameter-design.NOTICE_GAP*u*p
        if p<motion.NOTICE_VISIBLE:continue
        cards.append(_notice_card(c,msg,p,live,now,x,row_top,span,diameter,w,h,slot))
    return cards


def _resolve_notices(cards,u):
    # Windows are painted last. Resolve capture against their current layout
    # and retarget the sampled spring without advancing the frame clock.
    for rect,key,actions in cards:
        target=_notice_opacity(rect,u)
        ui.anim.track(key,target,motion.NOTICE_OCCLUSION,initial=1.)
        if target==1.:
            ui.notice_boxes.append(rect)
            ui.hits.extend(actions)


def _message_text(c,x,center,message,detail,ink,*,pass_line=False,now=None,limit=None):
    """The notice and hover surfaces share their baseline grid and text roles."""
    u=c.u
    c.text(x,center+(4 if detail else -5)*u,message,ink,design.TYPE_VALUE)
    if pass_line:_pass_line(c,detail,now,limit)
    elif detail:c.text(x,center-17*u,detail,NOTICE_DETAIL,design.TYPE_CAPTION)


def _notice_card(c,msg,p,live,now,x,row_top,span,diameter,w,h,slot=0):
    u=c.u
    scale,squash=motion.notice_rebound(p)
    badge=diameter*design.NOTICE_BADGE_RATIO  # 40 in a 64-unit notice, concentric with the end cap.
    scale*=1.2  # Preserve the glyph size as the backing shrinks.
    message,detail,error,offer,version=msg
    dismissible=offer=="install_update"
    bright=bool(offer and offer!="render_now")
    message,detail,glyph,action=notices.present(*msg)
    if not offer and action:
        offer=("notice_action",action)
    elif not offer and message in {"Render Changed","Preview Still Updating"} and version in {"copy_image","save","compare"}:
        offer=("notice_action","retry",version)
    elif dismissible:glyph="download"
    rect=(x,row_top-diameter,span,diameter)
    key=("notice_alpha",offer or slot)
    spring=ui.anim.channels.get(key)
    opacity=spring.sample(now) if spring else 1.
    c.alpha=opacity*motion.smooth_unit(p/.30)
    c.shape(*rect,ALERT if bright else PANEL,diameter/2)
    cy=row_top-diameter/2
    # The badge stays circular. Fade the labels in at their native font size.
    reserved=(226 if dismissible else 168 if offer else 88)*u
    if p<=.60 or span<=reserved:
        _badge(c,glyph,x+diameter/2,cy,badge,bright,1.,scale,squash)
        c.alpha=1.
        return rect,key,()
    c.px,c.pw=x,span
    c.x0,c.x1=x+68*u,x+span-12*u
    c.y=cy-h/2
    surface_alpha=motion.smooth_unit((p-.60)/.40)
    c.alpha=opacity*surface_alpha
    limit=w-reserved
    ink=ERROR if error and not bright else design.NOTICE_TEXT
    if offer!="passes":message,detail=_notice_lines(c,message,detail,limit)
    if span<w:
        blf.clipping(0,c.x0,c.y,c.x0+max(0.,span-reserved),c.y+h)
        blf.enable(0,blf.CLIPPING)
    try:
        _message_text(c,c.x0,c.y+design.NOTICE_HEIGHT*u/2,message,detail,ink,
                      pass_line=offer=="passes",now=now,limit=limit)
    finally:
        if span<w:blf.disable(0,blf.CLIPPING)
    actions=()
    if offer:
        start=len(ui.hits)
        _notice_actions(c,offer,version,live and surface_alpha>.5)
        actions=ui.hits[start:]
        del ui.hits[start:]
    c.alpha=opacity
    _badge(c,glyph,x+diameter/2,cy,badge,bright,1.,scale,squash)
    c.alpha=1.
    return rect,key,actions


def _notice_actions(c,offer,version,interactive):
    u=c.u
    dismissible=offer=="install_update"
    key=offer if isinstance(offer,tuple) else (offer,version) if dismissible else (offer,)
    bx=c.x1-80*u
    by=c.y+12*u
    label=notices.ACTIONS[offer[1] if isinstance(offer,tuple) else offer]
    fill,fg=_hover(c,key,design.NOTICE_TEXT,TEXT_DOWN),ON_WHITE
    _action_atom(c,key,bx,by,80*u,label,fill,fg,design.TYPE_CAPTION,hit=interactive)
    if dismissible:
        dismiss=("dismiss_version",version)
        left=bx-62*u
        shade=_hover(c,dismiss,(0.,0.,0.,.13),(0.,0.,0.,.22))
        _action_atom(c,dismiss,left,by,56*u,"Skip",shade,design.NOTICE_TEXT,design.TYPE_CAPTION,hit=interactive)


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


def _dot(c, key, x, y, rgb, r, selected):
    """Keep the original drag target while the stop follows the selection spring."""
    u = c.u
    focus=_ease((ui.region,"checked",key),float(selected))
    radius=r+1.5*u*focus
    box=_grip_box(c,key,x-radius,y-radius,2*radius,2*radius)
    bx,by,w,h=box
    radius=min(w,h)/2
    c.shape(bx,by-u,w,h,(*INK[:3],.5),radius,soft=4*u)
    _swatch_shape(c,box,(*rgb,1.),focus,viewer=True)
    if selected:r+=1.5*u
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
    _line(a, b, (*INK[:3],.55), 4.5 * u)
    _line(a, b, (*TEXT[:3],.9), 2.5 * u)
    chosen = _chosen(gradient)
    if middle:
        x, y = _to_region(context, middle)
        r = (6 if ui.press == ("hmiddle",) or ui.hover == ("hmiddle",) else 4.5) * u
        c.shape(*_flex(c,("hmiddle",),x-r,y-r,2*r,2*r), TEXT, r, edge=(*INK[:3], .55), edge_w=1.5*u)
        c.hit(("hmiddle",), x - 9 * u, y - 9 * u, 18 * u, 18 * u)
    for key, (x, y), rgb, which in (("hstart", a, gradient.color_a, "color_a"), ("hend", b, gradient.color_b, "color_b")):
        _dot(c, (key,), x, y, rgb, 8.5*u, chosen==which)
    for which, place, rgb, _alpha in grade.gradient_points(gradient):
        if not isinstance(which,int): continue
        key = ("hstop", which)
        _dot(c, key, a[0] + (b[0] - a[0]) * place, a[1] + (b[1] - a[1]) * place, rgb,
             7.5*u, chosen==which)
    if ui.hover == ("hline",) and len(gradient.stops) < grade.MAX_STOPS:  # where a click would put a point
        x, y = a[0] + (b[0] - a[0]) * ui.line_t, a[1] + (b[1] - a[1]) * ui.line_t
        r = 5 * u
        _swatch_shape(c,(x-r,y-r,2*r,2*r),(*grade.color_at(gradient,ui.line_t)[0],1.),viewer=True)


def _uv_basis(uv,owners,owner,fx,fy,coverage=None):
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
    if coverage is not None:
        alpha=coverage[ys,xs]
        valid &= np.isfinite(alpha) & (alpha>0)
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

def _uv_anchor(uv,owners,owner,coverage,box):
    """Fit once near UV (0.5, 0.5). Never choose an island from the pointer or offset."""
    h,w=owners.shape
    l,b,r,t=box
    x0,y0=max(0,int(l*w)),max(0,int(b*h))
    x1,y1=min(w,math.ceil(r*w)),min(h,math.ceil(t*h))
    step=max(1,math.ceil(max(x1-x0,y1-y0)/220))
    ids=owners[y0:y1:step,x0:x1:step]
    if owner:
        eligible=ids==owner
    elif coverage is not None:
        eligible=coverage[y0:y1:step,x0:x1:step]>0
    else:
        eligible=ids>0
    yy,xx=np.where(eligible)
    xx=x0+xx*step
    yy=y0+yy*step
    samples=uv[yy,xx].astype(np.float64)
    ok=np.isfinite(samples).all(axis=1)
    if coverage is not None:
        alpha=coverage[yy,xx]
        ok &= np.isfinite(alpha) & (alpha>0)
    else:
        ok &= (samples!=0).any(axis=1)
    score=((samples-.5)**2).sum(axis=1)
    score+=1e-5*(((xx+.5)/w-(l+r)*.5)**2+((yy+.5)/h-(b+t)*.5)**2)
    score[~ok]=np.inf
    # Keep the original nearest-first fit. If all twelve samples are singular,
    # screen the rest of the bounded grid for local two-dimensional variation.
    for attempt in range(min(len(score),24)):
        if attempt==12:
            candidates=np.flatnonzero(np.isfinite(score))
            if not candidates.size:break
            x,y=xx[candidates],yy[candidates]
            nx,ny=np.minimum(x+1,w-1),np.minimum(y+1,h-1)
            ids=owners[y,x]
            usable=(owners[y,nx]==ids)&(owners[ny,x]==ids)
            if coverage is not None:
                usable &= (coverage[y,nx]>0)&(coverage[ny,x]>0)
            dx=uv[y,nx]-samples[candidates]
            dy=uv[ny,x]-samples[candidates]
            usable &= (np.abs(dx)<.15).all(axis=1)&(np.abs(dy)<.15).all(axis=1)
            with np.errstate(invalid="ignore"):
                dx*=w
                dy*=h
                area=np.abs(dx[:,0]*dy[:,1]-dx[:,1]*dy[:,0])
                # Squared Frobenius norm / |det| = condition + 1/condition.
                usable &= (area>=1e-6)&((dx*dx+dy*dy).sum(axis=1)<(12+1/12)*area)
            score[candidates[~usable]]=np.inf
        i=score.argmin()
        if not np.isfinite(score[i]):break
        score[i]=np.inf
        anchor=np.array(((xx[i]+.5)/w,(yy[i]+.5)/h))
        basis=_uv_basis(uv,owners,owner,*anchor,coverage)
        if basis is not None and np.linalg.cond(basis)<12:
            inv=np.linalg.inv(basis)
            return inv,anchor+inv@(.5-samples[i])
    return None


def _uv_frame(context,settings,path):
    """Return a fixed UV-to-render map for this layer and render generation."""
    if not path or path!=ui.inspector or not context.view_layer.use_pass_uv:return None
    if path[0]=="mask" and path[1]!=settings.index:return None
    if path[0]=="picture" and (ui.tab!="picture" or not ui.open["gradients"]):return None
    g=_owner(settings,path)
    if not g or g.paint!="IMAGE" or not g.enabled or not g.image or not all(g.image.size) or ops.rendering():return None
    uv,coverage=ops.uv_pass,ops.uv_valid
    owners=ops.owners_of(context.scene)
    if owners is None or uv is None or uv.shape!=(*owners.shape,2):return None
    if coverage is not None and coverage.shape!=owners.shape:return None
    name=settings.items[path[1]].name if path[0]=="mask" else None
    box=_box(settings,path)
    token=(context.scene.as_pointer(),ops.mask_map_version,id(uv),id(owners),id(coverage),
           path,name,g.as_pointer(),box)
    old=getattr(ui,"uv_frame",None)
    if old is None or old[0]!=token:
        if name is not None and name not in ops.mask_owners:return None
        owner=ops.mask_owners.index(name)+1 if name is not None else 0
        ui.uv_frame=(token,_uv_anchor(uv,owners,owner,coverage,box))
    return ui.uv_frame[1]


def _uv_geometry(frame,screen,g):
    """Project the same transform as grade._sync_layers, including shear and reflection."""
    x0,y0,x1,y1=screen
    if x1<=x0 or y1<=y0:return None
    inv,origin=frame
    wh=np.array((x1-x0,y1-y0))
    center=(x0,y0)+wh*(origin+inv@np.array((g.image_x*.01,g.image_y*.01)))
    angle=math.radians(g.image_rotation)
    cs,sn=math.cos(angle),math.sin(angle)
    plane=wh[:,None]*inv
    rotation=np.array(((cs,-sn),(sn,cs)))
    axes=plane@rotation
    corners=np.array(((-.5,-.5),(.5,-.5),(.5,.5),(-.5,.5)))
    matrix=np.linalg.inv(plane)
    return (center,matrix),rotation.T@matrix,center+(corners@axes.T)*(g.image_scale*.01)


def _uv_interior(x,y):
    # The projected border can cover other objects and empty canvas. Leave
    # their ordinary click, hold and dismissal behavior intact.
    data,inverse,scale,screen,owner,version=ui.uv_hit
    if version!=ops.mask_map_version:return None
    x0,y0,x1,y1=screen
    if not (x0<=x<x1 and y0<=y<y1):return None
    if owner:
        ids=ops.mask_map
        if ids is None:return None
        h,w=ids.shape
        if ids[int((y-y0)*h/(y1-y0)),int((x-x0)*w/(x1-x0))]!=owner:return None
    if np.max(np.abs(inverse@((x,y)-data[0])))<=scale*.5:return data


def _image_handles(c,context,settings):
    path=ui.image_move
    if not path:return
    g=_owner(settings,path)
    screen=_frame_on_screen(context)
    geometry=_uv_geometry(ui.uv_frame[1],screen,g)
    if geometry is None:return
    data,inverse,points=geometry
    center=data[0]
    owner=ops.mask_owners.index(settings.items[path[1]].name)+1 if path[0]=="mask" else 0
    ui.uv_hit=(data,inverse,g.image_scale*.01,screen,owner,ops.mask_map_version)
    u=c.u
    def guide(a,b):
        _line(tuple(a),tuple(b),(*INK[:3],.55),3*u)
        _line(tuple(a),tuple(b),GUIDE,1.3*u)
    for i,point in enumerate(points):guide(points[i-1],point)
    mid=(points[2]+points[3])*.5
    delta=mid-center
    arm=delta*(25*u/max(.001,np.linalg.norm(delta)))
    knob=mid+arm
    guide(mid,knob)
    for kind,point,r in (("uvdrag",center,5),("uvrotate",knob,6)):
        x,y=point
        key=(kind,)+path
        radius=r*u
        c.shape(x-radius,y-radius,2*radius,2*radius,TEXT,radius,edge=ACCENT_DOWN,edge_w=2*u)
        c.hit(key,x-10*u,y-10*u,20*u,20*u,data)
    for x,y in points:
        key=("uvscale",)+path
        c.shape(x-5*u,y-5*u,10*u,10*u,TEXT,2*u,edge=ACCENT_DOWN,edge_w=1.5*u)
        c.hit(key,x-9*u,y-9*u,18*u,18*u,data)


def _move_uv(context,settings,key,x,y):
    path=key[1:]
    if (path!=ui.image_move or path!=ui.inspector or ui.press_version!=ops.mask_map_version
            or ops.rendering() or not context.view_layer.use_pass_uv or ops.uv_pass is None
            or (path[0]=="mask" and path[1]!=settings.index)):return
    g=_owner(settings,path)
    if not g or g.as_pointer()!=ui.uv_layer or not g.enabled or g.paint!="IMAGE" or not g.image:return
    if not ui.press_moved:
        if math.dist(ui.press_at_xy,(x,y))<=2*ui.overlay_scale:return
        ui.press_moved=True
    center,matrix=ui.press_data
    if key[0]=="uvdrag":
        du,dv=matrix@(np.array((x,y))-ui.press_at_xy)
        dx,dy=ui.press_value
        with props.mute_updates():
            g.image_x=dx+100*du
            g.image_y=dy+100*dv
        if not drag_preview.move(context.scene,ui,g):
            if str(key[-1]).startswith("layer:"):grade.request_fill(context.scene,path)
            else:grade.request(context.scene)
        return
    start=matrix@(ui.press_at_xy-center)
    vector=matrix@((x,y)-center)
    scale,angle=ui.press_value
    if key[0]=="uvscale":
        ratio=math.hypot(*vector)/max(1e-7,math.hypot(*start))
        _set_fill_value(settings,path,g,"image_scale",max(1.,min(2000.,scale*ratio)))
    elif math.dist((x,y),center)>2*ui.overlay_scale:
        delta=math.degrees(math.atan2(vector[1],vector[0])-math.atan2(start[1],start[0]))
        value=angle+delta
        if not -180<=value<=180:value=(value+180)%360-180
        _set_fill_value(settings,path,g,"image_rotation",value)


def _begin_fill_control(context, settings, key):
    if not key:
        return
    if len(key)>1 and key[1] in {"light","selection"} and key[0] in {"slider","sv","number"}:
        if ops.lighting_for(context.scene) is None:return
        _begin_adjustment(context, ("picture",), "light", "light")
        return
    if key[0] == 'slider' and key[1] in {'mask','picture'} and len(key)==(4 if key[1]=='mask' else 3):
        path=key[1:-1]
        targets=_targets(settings,key)
        _begin_adjustment(context, path, key[-1], "adjustment", targets)
        return
    if key[0] == 'level':
        _begin_adjustment(context, key[1:-1] or ("picture",), key[-1], "adjustment")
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
        _begin_drag_preview(context,settings,g,path)


def _set_fill_value(settings,path,owner,prop,value):
    state = getattr(ui,"drag_preview",None)
    stack_control = (len(path) in (2,3) and path[0] in {"mask","picture"}
                     and str(path[-1]).startswith("layer:")
                     and prop in {"opacity","alpha","alpha_a","alpha_b","position","pos_a","pos_b",
                                  "color","color_a","color_b","image_x","image_y","image_scale",
                                  "image_rotation","scale","angle","offset"})
    preview = (state and state.get("control") and "released" not in state and
               (state["path"]==path or path[0] in {"light","selection"} and state.get("adjustment")=="light"))
    if not preview and not stack_control:
        setattr(owner,prop,value)
        return
    if getattr(owner,prop)==value:
        return
    with props.mute_updates():
        setattr(owner,prop,value)
    if props.muted:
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
        with props.mute_updates():
            gradient.angle = angle
            base = grade.gradient_line(gradient, box, size)[5]
            gradient.scale = min(max(reach * (2.0 if radial else 1.0) / base * 100.0, 1.0), 1000.0)
        if gradient.kind == "RADIAL" and key == "hstart":
            radius = base * gradient.scale / 200
            centre = (anchor[0] - cos * radius, anchor[1] - sin * radius)
        elif not radial:
            sign = 1.0 if key == "hend" else -1.0
            centre = (anchor[0] + sign * cos * reach / 2, anchor[1] + sign * sin * reach / 2)
    if centre:
        left, bottom, right, top = box
        with props.mute_updates():
            gradient.offset = (centre[0] / size[0] - (left + right) / 2, centre[1] / size[1] - (bottom + top) / 2)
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
    px, py = math.floor(u * width), math.floor(v * height)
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
    if ui.hover and ui.hover[0] in ("mask", "mark", "eye", "object_tool"):
        return ui.hover[1], 1.0, 0.14
    now = time.time()
    if ui.over is not None and (getattr(ui,"entry",None) or now - ui.over_time < HOVER_REST):
        return ui.over, 1.0, 0.08
    index, since = ui.flash
    if index is not None and now - since < FLASH:
        return index, min(1.0, (FLASH - (now - since)) / 0.5), 0.0
    return None


def _selection_texture(name):
    """Use fractional coverage when extraction retained the compact ROI."""
    stored=ops.preview_masks.get(name)
    if stored is None:
        return _mask_texture(),(0.,0.,0.,0.)
    src,(rows,cols)=stored
    height,width=ops.mask_map.shape
    h,w=src.shape
    if (h,w)==(height,width):
        left=top=0
    else:
        left,top=cols.start,rows.start
    key=(ops.mask_map_version,name)
    cache=_gpu.setdefault("selection_masks",{})
    if key not in cache:
        # Two slots bound memory across rapid selection and repeated draws.
        if len(cache)>=2:cache.pop(next(iter(cache)))
        data=gpu.types.Buffer("FLOAT",w*h,np.ascontiguousarray(src,dtype=np.float32).ravel())
        cache[key]=gpu.types.GPUTexture((w,h),format="R32F",data=data)
    return cache[key],(left,top,width,height)


def _draw_mask(c, context, settings):
    shown = _shown_mask()
    # A click sweep owns its original mask independently of hover/drag.
    if getattr(ui,"sweeps",None):
        active=[]
        for sweep in ui.sweeps:
            i=sweep.index
            age=ui.anim.sweep_phase(sweep.start)
            elapsed=None if sweep.interrupted is None else ui.anim.motion_time()-sweep.interrupted
            if (age>=1 or (elapsed is not None and elapsed>=motion.SELECTION_FADE)
                    or sweep.version!=ops.mask_map_version or i>=len(settings.items)
                    or settings.items[i].name!=sweep.name):
                continue
            active.append(sweep)
            if ui.region:
                _paint_mask(c,context,settings,(i,0.,0.),0.,motion.selection_pose(age,elapsed))
        ui.sweeps=tuple(active)
    if (ui.press and ui.press[0] not in ("pick","mask","object_tool","mark","eye")) or not ui.region:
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
    _paint_mask(c,context,settings,shown or old,fade)


def _paint_mask(c,context,settings,shown,fade,pose=None):
    if shown[0]>=len(settings.items) or ops.owners_of(context.scene) is None:return
    name = settings.items[shown[0]].name
    if name not in ops.mask_owners:
        return
    if pose is None:
        texture,coverage=_mask_texture(),(0.,0.,0.,0.)
        pose=(0.,0.,0.)
    else:
        texture,coverage=_selection_texture(name)
    if texture is None:return
    _index, strength, tint = shown
    x0,y0,x1,y1=_frame_on_screen(context)
    shader = _mask_shader()
    gpu.state.blend_set("ALPHA")
    shader.bind()
    shader.uniform_float("size", (c.width, c.height))
    shader.uniform_float("rect", (x0, y0, x1 - x0, y1 - y0))
    width = max(.88 * c.u * texture.width / max(x1 - x0, 1.0), .42)
    owner=ops.mask_owners.index(name)+1
    if not coverage[2]:
        # No compact ROI. Its unused X offset carries the high owner word.
        coverage=(owner>>16,0.,0.,0.)
    shader.uniform_float("params", (owner & 0xffff, tint*.34, float(width), strength*.43*fade))
    left,bottom,right,top=settings.items[_index].bbox
    shader.uniform_float("sweep",(left,bottom,1./max(.001,.65*(right-left)+.35*(top-bottom)),pose[0]))
    shader.uniform_float("wave",pose[1:])
    shader.uniform_float("coverageRect",coverage)
    shader.uniform_sampler("owners", texture)
    _gpu["mask_quad"].draw(shader)


def _tag(c,at,text,alpha):
    """A shared, screen-clamped label for masks and control help."""
    u=c.u
    margin=design.HEADER_INSET*u
    limit=min(design.WIDTH*u,c.width-2*margin)-2*design.PAD*u
    title,_,detail=text.partition(" · ")
    title,detail=_notice_lines(c,title,detail,limit)
    pad=design.PAD*u if detail else margin
    width=max(_width(title,design.TYPE_VALUE*u),_width(detail,design.TYPE_CAPTION*u))+2*pad
    height=(design.NOTICE_HEIGHT if detail else design.BUTTON_HEIGHT)*u
    x=at[0]+margin
    if x+width>c.width-margin:x=at[0]-width-margin
    x=max(margin,min(x,c.width-width-margin))
    y=at[1]+margin
    if y+height>c.height-margin:y=at[1]-margin-height
    y=max(margin,min(c.height-height-margin,y-design.SETTING_INSET*u*(1-alpha)))
    inherited=c.alpha
    c.alpha*=alpha
    c.shape(x,y,width,height,PANEL,design.BUTTON_RADIUS*u,edge=EDGE,edge_w=u)
    _message_text(c,x+pad,y+height/2,title,detail,TEXT)
    c.alpha=inherited


def _name_tag(c, settings):
    """Which mask this is, next to the mouse."""
    shown = _shown_mask()
    if (ui.press and ui.press[0]!="pick") or shown is None or shown[0] != ui.over or ui.over >= len(settings.items):
        return
    _tag(c,ui.over_at,settings.items[ui.over].name,getattr(ui,"highlight_alpha",0.))


_TIPS={
    "mark_all":"Mark or clear all objects for Light & Color and Paste Adjustments",
    "copy_adj":"Copy the active object’s Light & Color and Curves & Levels",
    "paste_adj":"Paste to marked objects, or to the active object if none are marked",
    "open_settings":"Interface, render passes, color management and working files",
    "settings_fold":"Collapse or expand settings",
    "advanced":"Adjust highlights, reflections and light on this object",
    "advanced_fold":"Collapse or expand lighting controls",
    "light_reset":"Reset lighting on this object",
    "visible":"Show or hide this layer · Drag across rows to change several",
    "selectlayer":"Click to edit · Drag the grip to reorder",
    "selection_show":"Click to toggle the mask · Hold for a temporary view",
    "selection_pick":"Sample the surface color inside this object",
    "selection_color":"Change the selected color while keeping light and texture",
    "wheel_reset":"Reset this pass tint to white · Keep intensity and mute",
    "compare":"Compare with the original · Hold H to hide panels",
    "open_dir":"Open the last export folder",
    "clip":"Show clipped highlights and shadows · Shift J",
    "view":"Display transform · Calculations stay in scene linear",
    "light_setup":"Capture lighting, glass and emission · Larger EXR files",
    "uv_pass":"Capture UV coordinates for image fills",
    "shadow_pass":"Capture shadows for BG Override · Requires a shadow catcher",
    "mask_size":"Skip masks smaller than this number of visible pixels",
    "history_count":"Older working renders are removed after the next render",
    "storage_location":"Store render data and masks separately from exports",
    "main_drag":"Drag to move · Hold H to hide panels",
    "curve_field":"Click to type · Drag to adjust · Shift for fine steps",
}


def _control_tip(key,settings):
    if not key:return
    kind=key[0]
    if kind=="graph":return "Click to add · Drag to move · Right-click a point to remove"
    if kind in {"mask","mark","eye","object_tool"} and 0<=key[1]<len(settings.items):
        prefix={"mask":"Edit","mark":"Mark for group adjustments","eye":"Show or hide",
                "object_tool":"Edit top visible fill"}
        return prefix[kind]+" · "+settings.items[key[1]].name
    if kind=="selection_swatch":return "Source color · "+_hex(selection_colors.display(key[-1]))
    if kind in {"slider","slider_number"} and key[-1]=="g_offset":
        return "Add the same amount to all RGB channels, including shadows"
    return _light_tip(key,settings) or _TIPS.get(kind)


def _tip_tick():
    now=time.perf_counter()
    waiting=[]
    for view in _views.values():
        due=getattr(view,"tip_due",None)
        if due is None:continue
        if due>now:waiting.append(due-now)
        else:
            view.tip_due=None
            _redraw()
    return min(waiting) if waiting else None


def _draw_tip(c):
    tip=getattr(ui,"tip",None)
    visible=bool(tip and tip[0]==ui.hover and not ui.press and not ui.entry and not ui.pick and
                 not ui.inspecting and ui.tip_due is None)
    if not visible and not getattr(ui,"last_tip",None):return
    if visible:ui.last_tip=(ui.pointer,tip[1])
    alpha=ui.anim.visibility("control_tip",visible,motion.MENU,initial=0.)
    if alpha>0:_tag(c,*ui.last_tip,min(1.,alpha))
    elif not visible:ui.last_tip=None


def _pick_coords(context,x,y):
    pixels = ui.pick["pixels"]
    u, v = context.region.view2d.region_to_view(x, y)
    height, width = pixels.shape[:2]
    px, py = math.floor(u * width), math.floor(v * height)
    return px,py


def _pick_pixel(context,x,y):
    px,py=_pick_coords(context,x,y)
    pixels=ui.pick["pixels"]
    if "sample" in ui.pick:
        mixer,mask=ui.pick["sample"]
        if mixer.sample(mask,px,py) is not None:return px,py
        return None
    if 0<=px<pixels.shape[1] and 0<=py<pixels.shape[0] and pixels[py,px,3]>.5/65535:
        return px,py


def _picked(context,x,y):
    point=_pick_pixel(context,x,y)
    if point is None:return None
    px,py=point
    return _pick_rgb(ui.pick,px,py)


def _pick_rgb(pick,px,py):
    if "sample" in pick:
        mixer,mask=pick["sample"]
        source=mixer.sample(mask,px,py)
        return selection_colors.display(source) if source is not None else None
    pixel=pick["pixels"][py,px]
    if not pick["premul"]:return tuple(map(float,pixel[:3]))
    alpha=float(pixel[3])
    return tuple(round(min(1.,max(0.,float(v)/alpha))*65535)/65535 for v in pixel[:3])


@lru_cache(1)
def _loupe_cells():
    corners=np.array([(0,0),(1,0),(1,1),(0,0),(1,1),(0,1)],np.float32)
    grid=np.indices((9,9))[::-1].reshape(2,-1).T
    return (grid[:,None,:]+corners).reshape(-1,2).astype(np.float32)


def _loupe_shader():
    if "loupe" in _gpu:return _gpu["loupe"]
    iface=gpu.types.GPUStageInterfaceInfo("ccb_loupe_iface")
    iface.smooth("VEC2","cell")
    iface.flat("VEC4","tint")
    info=gpu.types.GPUShaderCreateInfo()
    info.push_constant("VEC2","size")
    info.push_constant("VEC3","grid")
    info.vertex_in(0,"VEC2","pos")
    info.vertex_in(1,"VEC4","color")
    info.vertex_out(iface)
    info.fragment_out(0,"VEC4","fragColor")
    info.vertex_source("""
void main(){
    cell=pos;
    tint=color;
    gl_Position=vec4((grid.xy+pos*grid.z)/size*2.-1.,0.,1.);
}
""")
    info.fragment_source("""
void main(){
    float dist=length(cell-4.5);
    float cover=1.-smoothstep(4.-fwidth(dist)*.5,4.+fwidth(dist)*.5,dist);
    vec2 gap=abs(fract(cell)-.5);
    float shade=1.-.28*smoothstep(.5-fwidth(cell.x),.5,max(gap.x,gap.y));
    float checker=mix(.10,.22,mod(floor(cell.x)+floor(cell.y),2.));
    vec3 rgb=mix(vec3(checker),pow(max(tint.rgb,vec3(0.)),vec3(2.2)),tint.a);
    fragColor=vec4(rgb*shade,cover);
}
""")
    _gpu["loupe_iface"]=iface
    _gpu["loupe"]=gpu.shader.create_from_info(info)
    return _gpu["loupe"]


def _loupe(c,px,py,x,y,step):
    pick=ui.pick
    shader=_loupe_shader()
    if pick.get("cell")!=(px,py):
        pixels=pick["pixels"]
        rows=np.arange(py-4,py+5)
        cols=np.arange(px-4,px+5)
        h,w=pixels.shape[:2]
        if "sample" in pick:
            tile=np.zeros((9,9,4),np.float32)
            for iy,row in enumerate(rows):
                for ix,col in enumerate(cols):
                    rgb=_pick_rgb(pick,int(col),int(row))
                    if rgb is not None:tile[iy,ix]=(*rgb,1.)
        else:
            tile=pixels[np.ix_(rows.clip(0,h-1),cols.clip(0,w-1))]
        if pick["premul"]:
            alpha=tile[:,:,3:]
            np.divide(tile[:,:,:3],alpha,out=tile[:,:,:3],where=alpha>0.)
            np.clip(tile,0.,1.,out=tile)
        tile[(rows<0)|(rows>=h),:,3]=0.
        tile[:,(cols<0)|(cols>=w),3]=0.
        colors=np.repeat(tile.reshape(-1,4),6,axis=0)
        pick["batch"]=batch_for_shader(shader,"TRIS",{"pos":_loupe_cells(),"color":colors})
        pick["cell"]=(px,py)
    shader.bind()
    shader.uniform_float("size",(c.width,c.height))
    shader.uniform_float("grid",(x-.5*step,y-.5*step,step))
    pick["batch"].draw(shader)
    for pad,ink in ((1.5,INK),(.5,TEXT)):
        d=pad*c.u
        c.shape(x+3.5*step-d,y+3.5*step-d,step+2*d,step+2*d,(0,0,0,0),2*c.u,
                edge=ink,edge_w=c.u)


def _draw_pick(c, context):
    """The colour under the eyedropper, next to it."""
    if ui.pick is None or ui.pick["at"] is None:
        return
    x, y = ui.pick["at"]
    px,py=_pick_coords(context,x,y)
    pixels=ui.pick["pixels"]
    inside=0<=px<pixels.shape[1] and 0<=py<pixels.shape[0]
    rgb=_pick_rgb(ui.pick,px,py) if inside and pixels[py,px,3]>.5/65535 else None
    u=c.u
    width,height=204*u,68*u
    # Only the readout follows the spring. Sample at the real pointer.
    gap=18*u
    x=x+gap if x+width+gap+8*u<c.width else x-width-gap
    y=y-height-gap if y>height+gap+8*u else y+gap
    x=max(4*u,min(c.width-width-4*u,ui.anim.track("pick_x",x,motion.PICK_FOLLOW)))
    y=max(4*u,min(c.height-height-4*u,ui.anim.track("pick_y",y,motion.PICK_FOLLOW)))
    c.shape(x,y,width,height,PANEL,height/2)
    _loupe(c,px,py,x+8*u,y+8*u,6.5*u)
    if rgb is None:
        empty="Pick on this object" if "sample" in ui.pick else "Transparent"
        c.text(x+70*u,y+29*u,empty if inside else "Outside image",MUTED,design.TYPE_VALUE)
        return
    values="RGB "+" ".join(str(round(float(ch)*255)) for ch in rgb)
    _swatch_shape(c,(x+70*u,y+35*u,17*u,17*u),(*rgb,1.))
    c.text(x+93*u,y+39*u,_hex(rgb),TEXT,design.TYPE_VALUE)
    c.text(x+70*u,y+16*u,values,MUTED,design.TYPE_VALUE)


def _stop_pick():
    if ui.pick is not None:
        ui.pick["window"].cursor_modal_restore()
        ui.pick = None


def _activate_pick(scene,target):
    # A ready Viewer can be sampled on the original release event. Only the
    # file fallback needs a timer outside Blender's gizmo callback.
    if not (grade.busy() or ops.reading or ops.rendering()) and _start_pick(scene,target,ready_only=True):
        return
    _later(lambda: _start_pick(scene,target),wait_for_grade=True)


def _start_pick(scene, target, *, ready_only=False):
    # The grading compositor already baked the display transform into the Viewer.
    # Share its immutable snapshot and unpremultiply only the 9x9 loupe and sample.
    image=ops.graded_image()
    view=scene.view_settings
    direct=(image is not None and image==ops.viewer_image() and image.has_data
            and view.view_transform=="Raw" and view.look=="None"
            and view.exposure==0. and view.gamma==1.
            and not view.use_curve_mapping and not getattr(view,"use_white_balance",False))
    if ready_only and not direct:return False
    try:
        if direct:
            pixels=drag_preview._viewer_pixels(scene,image)
        else:
            pixels=ops._output_display(scene,image)[::-1]
    except (RuntimeError, KeyError, AttributeError):
        _say("Render first (F12)")
        return
    window=bpy.context.window
    ui.anim.reset_track("pick_x")
    ui.anim.reset_track("pick_y")
    ui.pick={"target":target,"pixels":pixels,"premul":direct,"at":None,"window":window}
    window.cursor_modal_set("EYEDROPPER")
    return True


def _take_pick(context, x, y):
    rgb = _picked(context, x, y)
    if rgb is None:
        return False
    target=ui.pick["target"]
    if target[0]=="selection_pick":
        settings=context.scene.crypto_color
        session=ops.lighting_for(context.scene)
        mixer,mask=ui.pick["sample"]
        source=mixer.sample(mask,*_pick_coords(context,x,y))
        _stop_pick()
        if (session and session.mixer is mixer and source is not None
                and 0<=settings.index<len(settings.items)
                and target[1:]==(settings.layer,settings.items[settings.index].name)):
            _select_source(settings.items[settings.index],source)
        return True
    edit=ui.sheet[3]["target"] if target[0]=="colorwheel" and _wheel_active(ui) else target
    settings=context.scene.crypto_color
    if edit:
        path=edit[0]
        if path[-2:-1]==("stop",):path=path[:-2]
        if str(path[-1]).startswith("layer:"):
            drag_preview.mark_picked_fill(context.scene,path,_owner(settings,path))
    if _wheel_active(ui) and (target[0]=="colorwheel" or ui.sheet[3]["target"]==target):
        _stop_pick()
        state=ui.sheet[3]
        _wheel_write(context.scene.crypto_color,state,rgb)
        drag_preview.commit_picked_fill(context.scene)
        if state["target"]:_undo_step()
        _redraw()
        return True
    place, prop = target
    owner = _owner(context.scene.crypto_color, place)
    _stop_pick()
    if owner is not None:
        setattr(owner, prop, rgb)
        drag_preview.commit_picked_fill(context.scene)
        _undo_step()
    return True


def _reset(scene, owner, names):
    with props.mute_updates():
        for name in names:
            prop=owner.bl_rna.properties[name]
            setattr(owner,name,tuple(prop.default_array) if getattr(prop,"is_array",False) else prop.default)
    grade.request(scene)
    _undo_step()


def _clear_background_cache():
    for key in ("bg_plan", "bg_front", "bg_buffer", "bg_stamp"):
        _gpu.pop(key, None)


def _factory_reset(scene):
    st=scene.crypto_color
    with props.mute_updates():
        # Only reset edits. Never change which pass, layer or mask generation
        # the editor is attached to, or discard a missing object's saved edits.
        st.layers.clear()
        for prop in st.bl_rna.properties:
            key=prop.identifier
            if key.startswith(("g_","level_")) or key in FX_FIELDS or key in {
                    "look","curves","grad1","grad2","stack_mode","stack_opacity","layer_index"}:
                st.property_unset(key)
        sampled={"rna_type","name","hash","pixels","mask_file","source","typical","neutral",
                 "bbox","glow","material","has_material","layers","marked"}
        for item in st.items:
            item.layers.clear()
            for prop in item.bl_rna.properties:
                if prop.identifier not in sampled:item.property_unset(prop.identifier)
            item.color=item.source
        scene.property_unset("ccb_preview")
    for v in _views.values():
        v.preset_base=v.sheet=None
        _clear_compare(v)
        v.fading_sheet=v.last_sheet=v.highlight=v.swap_state=None
        v.adjustments=None
        v.edit=v.image_move=v.inspector=v.closing_side=v.reveal=None
        v.clip=v.no_active=False
        v.clip_codes=v.clip_seen=v.clip_timer=None
        v.upload_error=v.side_box=v.sheet_box=None
        v.side_folded=False
        v.window_flights={}
        v.side_scroll=0
        v.channel="RGB"
        v.unmatched=set()
    _clear_background_cache()
    _gpu.pop("wipe_texture", None)
    _gpu.pop("wipe_version", None)
    grade.set_curve(scene,"")
    _redraw()

def _reset_section(context, section, item):
    scene = context.scene
    settings = scene.crypto_color
    place = ("mask", settings.index) if section=="mask_tune" else ("picture",)
    if section=="gradients":
        return _act(context,("clearstack","picture"))
    if section=="background":
        scene.property_unset("ccb_preview")
        if ui.edit==("bg",):ui.edit=None
        _clear_background_cache()
        _undo_step()
        _redraw()
        return
    if section=="mask_selection":
        if item is not None:
            _close_selection_wheel()
            item.selections.clear()
            item.selection_index=0
            _commit_selection(scene)
        return
    if section=="mask_levels":
        if item is not None:
            grade.set_curve(scene,"",refresh=False,index=settings.index)
            _reset(scene,item,[spec[0] for spec in LEVEL_SLIDERS])
        return
    if section=="levels":grade.set_curve(scene,"")
    if section=="preferences":
        _set_scale(context,DEFAULT_SCALE)
        for name,value in (("animation_speed","1"),("compare_magnet",True),("show_tooltips",True),("reduce_motion",False)):
            _set_preference(context,name,value)
        return
    if section=="render_passes":
        if ops.rendering() or ops.reading:return
        # A section reset must never disable passes configured by the artist.
        settings.light_pass=False
        settings.property_unset("min_pixels")
        ui.custom_mask_size=False
        _select_mask_source(context,"CryptoObject")
        _undo_step()
        return
    if section=="storage":
        if ops.rendering() or ops.reading:return
        settings.property_unset("out_dir")
        settings.property_unset("previous_count")
        ui.storage_confirm=False
        _undo_step()
        return
    if section in ("effects","color_management"):
        if section=="color_management":
            ui.clip=False
            ui.clip_codes=ui.clip_seen=ui.clip_timer=None
            if not _changed(settings,CONFIG_FIELDS):return
        for name in FX_FIELDS if section=="effects" else CONFIG_FIELDS:
            settings.property_unset(name)
        grade.request(scene)
        _undo_step()
        return
    group=_marked(settings) if place[0]=="mask" else ()
    if group:
        if _batch_adjust(settings,((obj,k,obj.bl_rna.properties[k].default) for obj in group
                                    for k,*_ in SECTION_SLIDERS[section])):_undo_step()
    else:_reset(scene,_owner(settings,place),[spec[0] for spec in SECTION_SLIDERS[section]])


def _reset_mask(scene, item):
    """Back to how the render came: its colour and nothing on it. The list stays."""
    with props.mute_updates():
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
        item.selections.clear()
        item.selection_index=0
        item.property_unset("feather")
        for field in (*grade.LIGHT_FIELDS,"curves","level_black","level_white","level_middle"):
            item.property_unset(field)
        item.stack_mode="PASS"
        item.stack_opacity=100
        ui.edit = None
        item.grad1.enabled = item.grad2.enabled = False
    _reset(scene, item, ("fill", "keep_light", "exposure", "highlights", "shadows", "hue", "saturation", "temperature","contrast","tint"))


def _select_mask(settings, index, resume=False):
    settings.index = index
    ui.image_move=None
    _close_inspector()
    chosen=settings.items[index]
    ui.selection_mask=None
    _close_selection_wheel()
    if ui.advanced and ui.advanced!=(settings.layer,chosen.name):
        # Both canvas picks and row clicks arrive here. Keep window position
        # and visibility, but never direct a colour edit to the previous mask.
        if _wheel_active(ui) and ui.sheet[0][1:2]==("light_color",):
            _retire_sheet()
        ui.advanced=(settings.layer,chosen.name)
        ui.hover=None
    # A canvas pick changes the inspector target, not the main panel.
    if resume and chosen.layers:
        n=max(0,min(chosen.layer_index,len(chosen.layers)-1))
        path=("mask",index,"layer:%d"%n)
        _inspect(settings,path)
    else:
        if not resume and ui.tab!="mask":ui.tab,ui.scroll="mask",0.
        if chosen.fill_type=="GRADIENT":ui.edit=("mask",index,"ramp")
    ui.flash = (index, time.time())
    ui.sweeps=motion.selection_start(getattr(ui,"sweeps",()),index,chosen.name,
                                     ui.anim.sweep(),ops.mask_map_version)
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
    # Leave a scroll viewport below the header and above the pinned actions.
    minimum_height=design.EDITOR_HEAD+design.FOOTER_HEIGHT+design.OPTION_GAP+design.ACTION_OFFSET+28+98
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
    if width<span*minimum+margin or height<minimum_height*minimum+margin:
        return None
    return min(scale*min(context.preferences.system.ui_scale,max(1.,height/812)),width/span,height/minimum_height)


def _panel_ready(context):
    # Events can arrive after a resize but before the first new draw.
    frame=ui.presented
    return (frame is not None and ui.anim.frame_time is None and not ui.size_hidden and not getattr(ui,"inspecting",False)
            and frame.generation==ui.anim.generation and frame.drawn_size==_panel_size(context))


_PRESENTED_FIELDS=("hits","notice_boxes","overlay_scale","box","side_box","advanced_box","sheet_box","sheet_hits",
                   "side_hits","advanced_hits","settings_box","settings_hits","settings_scroll_max","advanced_width","handle_hits","uv_hit","tab_limits","closing_sheet_box",
                   "tab_visual","line","drawn_size","size_hidden","wipe_zone","button_keys",
                   "scroll_max","side_scroll_max","sheet_scroll_max","sheet_row_height")
PresentedFrame=namedtuple("PresentedFrame",("generation","at",*_PRESENTED_FIELDS))


def draw(context):
    global ui
    current=ui
    _here(context)
    view=ui
    previous=view.presented
    prefs=_preferences(context)
    view.anim.reduced=prefs.reduce_motion
    view.anim.set_speed(prefs.animation_speed)
    view.anim.begin()
    presented=False
    try:
        ui.line=None
        if ui.drawn_size!=_panel_size(context):
            ui.anim.reset_track((ui.region,"height"))
        ui.drawn_size=None
        _draw_panel(context)
        if not ui.size_hidden:
            ui.drawn_size=_panel_size(context)
        ui.hits=tuple(ui.hits)
        if ui.slider_focus and (ui.size_hidden or not any(h[0]==ui.slider_focus for h in ui.hits)):
            ui.slider_focus=None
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


def _retire_hits(span):
    if not span:return
    start,end=span
    ui.hits=ui.hits[:start]+ui.hits[end:]
    # Removing a lower window shifts every hit span above it.
    for name in ("side_hits","advanced_hits","settings_hits","sheet_hits"):
        later=getattr(ui,name,None)
        if later and later[0]>=end:
            a,b=later
            setattr(ui,name,(a-(end-start),b-(end-start)))


def _retire_editor_hits():
    _retire_hits(ui.side_hits)
    _retire_hits(ui.handle_hits)
    ui.side_hits=ui.handle_hits=ui.line=ui.uv_hit=None


def _close_inspector():
    _retire_editor_hits()
    if ui.inspector:
        ui.closing_side=(ui.inspector,ui.side_scroll)
        ui.anim.visibility("inspector",False,motion.INSPECTOR)
    ui.clear_selection=True
    ui.upload_error=None
    ui.inspector=ui.edit=ui.image_move=None
    ui.side_box=None
    ui.side_scroll=0


def _has_auxiliary_tool():
    return ui.inspector is not None or ui.image_move is not None or ui.edit==("bg",)


def _dismiss_empty_tool(context,x,y):
    if ui.inspector is not None or ui.image_move is not None:
        _close_inspector()
    elif ui.edit==("bg",):
        # Unmasked pixels inside the image are the background's editing surface.
        u,v=context.region.view2d.region_to_view(x,y)
        if 0<=u<1 and 0<=v<1:return
        _retire_editor_hits()
        ui.edit=None
        _set_section_open("background",False)


def _set_section_open(section,opened):
    ui.open[section]=opened
    if section=="storage":
        ui.storage_confirm=False
        if opened:ui.storage_stamp=None
    if section=="mask_selection" and not opened:
        ui.selection_mask=None
        _close_selection_wheel()
    _ease((ui.region,"reveal",section),float(opened))
    if section in {"preferences","render_passes","color_management","storage"}:
        ui.settings_reveal=section if opened else None
    else:
        ui.reveal=section if opened else None


def _inspect(settings,path):
    if path[0]=="bg":
        ui.upload_error=None
        _redraw()
        return
    g=_owner(settings,path)
    if not g:return
    ui.clear_selection=False
    ui.upload_error=None
    if not ui.inspector:
        ui.side_folded=False
        _show_inspector("inspector",getattr(ui,"closing_side",None))
    ui.closing_side=None
    ui.inspector=path
    if path[0]=="mask":
        settings.items[path[1]].layer_index=int(path[-1][6:])
    ui.side_scroll=0
    ui.stop="color_a"
    ui.edit=path if g.paint=="GRADIENT" else None
    ui.image_move=ui.uv_hit=None  # Revalidate against the current pass in the next draw.


def _prepare_menu_frame():
    if getattr(ui,"image_choices",None) is not None and not any(
            sheet and sheet[0][0]=="image" for sheet in (ui.sheet,getattr(ui,"fading_sheet",None),getattr(ui,"last_sheet",None))):
        _release_image_choices(ui)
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
        profile=motion.INSPECTOR if ui.fading_sheet[0][0]=="colorwheel" else motion.MENU
        ui.menu_progress=ui.anim.visibility("menu",False,profile,initial=ui.menu_close_from)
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


def _window_bounds(area,u,x,y,w,h):
    margin=8*u
    return max(margin,min(x,area.width-w-margin)),max(margin,min(y,area.height-h-margin))


def _window_trail(samples,now,u):
    # Accumulate actual travel, never project the first delta behind the grab.
    if len(samples)<2:return 0.,0.
    t,x,y=samples[-1]
    age=max(0.,now-t-.012)
    if age>=.075:return 0.,0.
    dx=dy=0.
    for i in range(len(samples)-2,max(-1,len(samples)-18),-1):
        t0,x0,y0=samples[i]
        if t-t0>.09:break
        sx,sy=x-x0,y-y0
        if sx*dx+sy*dy<0.:break
        weight=.68*math.exp(-(t-samples[i+1][0])/.028)
        dx+=sx*weight
        dy+=sy*weight
        x,y=x0,y0
    gain=min(1.,48*u/max(1.,math.hypot(dx,dy)))
    gain*=1.-motion.smooth_unit(age/.075)
    return dx*gain,dy*gain


def _throw_velocity(samples,now,u):
    if len(samples)<2:return 0.,0.
    t,x,y=samples[-1]
    age=now-t
    if age>=.05:return 0.,0.
    # Measure the last stroke only. A reversal cancels older momentum.
    first,px,py=t,x,y
    for i in range(len(samples)-2,max(-1,len(samples)-18),-1):
        t0,x0,y0=samples[i]
        if t-t0>.080 or (px-x0)*(x-px)+(py-y0)*(y-py)<0.:break
        first,px,py=t0,x0,y0
        if t-first>=.035:break
    # Same-tick placement has no measured velocity.
    dt=t-first
    if dt<.006:return 0.,0.
    vx,vy=(x-px)/dt,(y-py)/dt
    speed=math.hypot(vx,vy)
    if speed<=650*u:return 0.,0.
    gain=motion.smooth_unit((speed/u-650.)/750.)*(1.-motion.smooth_unit((age-.022)/.028))
    return vx*gain,vy*gain


def _throw_path(vx,vy):
    speed=math.hypot(vx,vy)
    if not speed:return 0.,0.,0.
    scale=min(.24,800./speed)
    return vx*scale,vy*scale,.72+.56*motion.smooth_unit((speed-1400.)/2200.)


def _coast_offset(distance,velocity,duration,t):
    # Match the release derivative even when the editor clips the destination.
    # The squared numerator brings velocity to zero at the end of the tail.
    if not distance or t>=1.:return 0.
    return distance*(1.-t)**2/(1.+(duration*abs(velocity/distance)-2.)*t)


def _place_window(key,x,y,w,h,u):
    # Folding trims the left edge. Store the expanded origin relative to
    # the fixed right edge, including Edit Lighting's font-dependent width.
    full_width=WIDTH*u
    if key==("advanced_drag",):
        full_width=getattr(ui,"advanced_width",None) or w
    left=x+w-full_width
    if key==("main_drag",):ui.main_position=(left,y+h)
    elif key==("side_drag",):ui.side_position=(left,y+h)
    elif key==("advanced_drag",):ui.advanced_position=(left,y+h)
    elif key==("settings_drag",):ui.settings_position=(left,y+h)
    elif _wheel_active(ui):ui.sheet[3]["position"]=(left,y+h-design.PICKER_HEIGHT*u)


def _window_position(key):
    if key==("main_drag",):return getattr(ui,"main_position",None)
    if key==("side_drag",):return getattr(ui,"side_position",None)
    if key==("advanced_drag",):return getattr(ui,"advanced_position",None)
    if key==("settings_drag",):return ui.settings_position
    if _wheel_active(ui):return ui.sheet[3].get("position")


def _visible_windows(exclude=None):
    """Snapshot neighbours once. Only the newly opened tool uses this list."""
    return tuple(box for key,box in (("main",ui.box), ("inspector",ui.side_box),
                                     ("advanced",ui.advanced_box),("settings",ui.settings_box)) if box and key != exclude)


def _inspector_at(x,y):
    boxes={"advanced":ui.advanced_box,"inspector":ui.side_box,"settings":ui.settings_box}
    return next((boxes[key] for key in reversed(ui.tool_order) if _inside(boxes[key],x,y)),None)


def _window_release(area,key):
    wheel=key==("wheel_drag",)
    state=ui.sheet[3] if wheel else None
    box=(ui.sheet_box if wheel else ui.box if key==("main_drag",)
         else ui.advanced_box if key==("advanced_drag",)
         else ui.settings_box if key==("settings_drag",) else ui.side_box)
    if not box:return
    if len(ui.window_samples)<2:
        if wheel and "position" in state:ui.color_position=state["position"]
        return
    _,_,w,h,u=ui.press_data
    x,y=ui.window_samples[-1][1:]
    vx,vy=_throw_velocity(ui.window_samples,ui.anim.now(),u)
    now=ui.anim.motion_time()
    rx,ry,duration=_throw_path(vx,vy)
    tx,ty=_window_bounds(area,u,x+rx,y+ry,w,h)
    _place_window(key,tx,ty,w,h,u)
    if wheel:ui.color_position=state["position"]
    # Settle the pointer lag separately from the free flight.
    dx=motion.Spring(box[0]-x,now,motion.REVEAL)
    dy=motion.Spring(box[1]-y,now,motion.REVEAL)
    dx.target=dy.target=0.
    ui.window_flights[key]=(dx,dy,now,duration,x-tx,y-ty,vx,vy)


def _free_window(c,x,y,w,h,slots):
    """Pack against destinations, never against last frame's moving edges."""
    gap=8*c.u
    def overlap(a,b):
        return sum(max(0.,min(a+w+gap,l+width+gap)-max(a,l))*
                   max(0.,min(b+h+gap,t+height+gap)-max(b,t))
                   for l,t,width,height in slots)
    if overlap(x,y)<.001:return x,y
    xs,ys=[x],[y]
    for l,t,width,height in slots:
        xs.extend((l-w-gap,l+width+gap))
        ys.extend((t-h-gap,t+height+gap))
    # Prefer the nearest open space. At minimum panel size even a second
    # row may not fit, so keep the controls onscreen and minimize overlap.
    def cost(point):
        a,b=point
        return round(overlap(a,b),3),(a-x)**2+(b-y)**2
    return min((_window_bounds(c,c.u,a,b,w,h) for b in ys for a in xs),key=cost)


def _window_pose(c,key,x,y,w,h):
    # Capture the resting origin so re-grabbing a moving tool never adds
    # the spring offset to the next drag. Content and hits move together.
    u=c.u
    x,y=_window_bounds(c,u,x,y,w,h)
    gesture=getattr(ui,"gesture",None)
    flights=getattr(ui,"window_flights",None)
    flight=flights and flights.get(key)
    held=gesture and gesture.key==key and gesture.held
    if held and len(ui.window_samples)==1:x,y=ui.window_samples[0][1:]
    target=(x,y,w,h,u)
    if flight:
        now=ui.anim.motion_time()
        dx,dy,start,duration,ox,oy,vx,vy=flight
        t=max(0.,(now-start)/duration) if duration else 1.
        dx.sample(now)
        dy.sample(now)
        remaining_x=_coast_offset(ox,vx,duration,t)
        remaining_y=_coast_offset(oy,vy,duration,t)
        if (math.hypot(remaining_x,remaining_y)<.75 and
                max(abs(dx.x),abs(dy.x))<.04*u and max(abs(dx.v),abs(dy.v))<u):
            del ui.window_flights[key]
        else:
            x,y=_window_bounds(c,u,x+dx.x+remaining_x,y+dy.x+remaining_y,w,h)
            ui.anim.request(ui.anim.now()+motion.WAKE_INTERVAL,sampled=True)
        target=(x,y,w,h,u)
    elif held:
        dx,dy=_window_trail(ui.window_samples,ui.anim.now(),u)
        x,y=_window_bounds(c,u,x-dx,y-dy,w,h)
    return (x,y,w,h),x,target


def _surface(c,x,y,w,h,radius):
    c.shape(x,y,w,h,PANEL,radius,edge=EDGE,edge_w=1)


def _tool_fold(name,folded,title,actions,u,opening=1.,width=None):
    phase=ui.anim.track(name,float(folded),motion.INSPECTOR_OPEN)
    if opening!=1.:phase=1.-opening*(1.-phase)
    if phase==0.:return 0.,0.,0.
    height=phase if phase>=0. else .03*math.tanh(phase/.03)
    if title is None:return height,0.,0.  # Fixed-width tab strip.
    # Follow the notice arc in both directions at native font size.
    reserve=design.TITLE_INSET+20+design.ACTION_OFFSET+(actions-1)*design.TOOL_ACTION_STEP
    travel=max(0.,(WIDTH*u if width is None else width)-reserve*u-_width(title,design.TYPE_TITLE*u))
    cap=design.HEADER_HEIGHT*u
    if phase<.5:
        # Preserve the spring's return through the full-size endpoint.
        # Limit the vertical excursion on tall tools without scaling text.
        span,diameter,bend=motion.notice_pose(1.-phase,cap+travel,cap)
        trim=travel-(span-diameter)
        blend=motion.smooth_unit(phase*2.)
        if not blend:return height,trim,0.
        span,diameter,bend=motion.notice_pose(phase,cap+travel,cap)
        return height,trim+(span-diameter-trim)*blend,2.5*bend
    span,diameter,bend=motion.notice_pose(min(1.,phase),cap+travel,cap)
    return phase,span-diameter,2.5*bend


def _body_visibility(fold):
    return 1.-motion.smooth_unit(fold/.65) if fold>0. else 1.


def _fold_height(full,u,fold):
    return full+(design.HEADER_HEIGHT*u-full)*min(1.,fold)


def _capsule_rebound(box,fold):
    # Keep text, hit bounds and the resting anchor stable through the pulse.
    x,y,w,h=box
    pulse=min(.065,fold-1.)
    dx,dy=w*pulse*.5,h*pulse
    return x-dx,y-dy,w+2*dx,h+2*dy


def _tool_alpha(channel,progress,closing):
    key=(ui.region,"tool_fade",channel)
    if closing and progress<.34:
        if key not in ui.anim.states:ui.anim.snap(key,1.)
        return _ease(key,0.,motion.TOOL_FADE_SECONDS)
    if key not in ui.anim.states:return 1.
    return _ease(key,1.,motion.TOOL_FADE_SECONDS)


def _tool_window(c,box,x,target,title,drag,close,fold=0.,opening=1.):
    # Grow the complete header about its action end before revealing body rows.
    scale=motion.header_scale(opening)
    if scale<=.001:return None
    if scale==1.:
        _tool_shell(c,box,x,target,title,drag,close,fold)
        return box
    left,bottom,w,h=box
    radius=design.PANEL_RADIUS*c.u
    c.menu_transform=(scale,scale,(left+w-radius)*(1.-scale),(bottom+h-radius)*(1.-scale))
    try:
        _tool_shell(c,box,x,target,title,drag,close,fold)
        return c.transformed_rect(*box)
    finally:
        c.menu_transform=None


def _tool_shell(c,box,x,target,title,drag,close,fold):
    """The surface, header and all controls follow the same translation."""
    y=box[1]
    _,_,w,h,u=target
    fold=max(0.,fold)
    if fold>1.:
        outline=_capsule_rebound(box,fold)
        _surface(c,*outline,outline[3]*.5)
        fold=1.
    else:
        _surface(c,*box,design.PANEL_RADIUS*u)
    c.hit(("background",),*box)
    head=design.TOOL_HEADER_HEIGHT*u
    c.hit(drag,x,y+h-head,w,head,target)
    lighting=drag==("advanced_drag",)
    wheel=drag==("wheel_drag",)
    _tool_header(c,x,y+h,w,title,close,actions=4 if lighting else 3 if wheel else 2)
    step=design.TOOL_ACTION_STEP*u
    left=x+w-design.ACTION_OFFSET*u-step
    action_y=y+h-design.ACTION_OFFSET*u
    fold_key=drag[0].removesuffix("_drag")+"_fold"
    _circle_action(c,(fold_key,),left,action_y,"subtract",20,fold)
    if lighting:
        target,available,on,changed=c.light_actions
        _circle_action(c,("light_toggle",*target),left-step,action_y,"eye",24,
                       enabled=available,active=not on,alternate="eye_closed")
        reset=("light_reset",*target)
        _circle_action(c,reset,left-2*step,action_y,"update",24,
                       enabled=available and _reset_visible(reset,changed))
    if wheel:
        pick_x=left-step
        reset=_wheel_active(ui) and ui.sheet[0][1:2]==("light_color",)
        if title=="Add Color" or reset:
            # Use available header space, not a fold threshold. An opening
            # spring crosses that threshold repeatedly during its rebound.
            label="Reset" if reset else "Add"
            width=_width(label,design.TYPE_CAPTION*u)+2*design.PAD*u
            bx=pick_x-(step-design.ACTION_HEIGHT*u)-width
            gap=bx-x-design.TITLE_INSET*u-_width(title,design.TYPE_TITLE*u)
            alpha=motion.smooth_unit(gap/(design.HEADER_INSET*u))
            if alpha>0.:
                action=("wheel_reset",) if reset else ("wheel_add",)
                inherited=c.alpha
                c.alpha*=alpha
                fill=_hover(c,action,PILL) if reset else _hover(c,action,TEXT,TEXT_DOWN)
                _action_atom(c,action,bx,action_y,width,label,fill,TEXT if reset else ON_WHITE,hit=alpha>.8)
                c.alpha=inherited
        _circle_action(c,("wheel_pick",),pick_x,action_y,"dropper",design.ICON_ACTION,
                       active=ui.pick is not None)


def _tool_header(c,x,top,w,title,close,*,actions=1):
    u=c.u
    label_width=w-(design.TITLE_INSET+design.ACTION_OFFSET+8+(actions-1)*design.TOOL_ACTION_STEP)*u
    c.text(x+design.TITLE_INSET*u,top-41*u,c.fit(title,max(0,label_width),design.TYPE_TITLE),TEXT,design.TYPE_TITLE)
    left=x+w-design.ACTION_OFFSET*u
    _circle_action(c,close,left,top-design.ACTION_OFFSET*u,"close",24)


_LIGHT_LABELS = (("glossy_direct","Highlights"),("glossy_indirect","Reflections"),
                 ("diffuse_direct","Direct Light"),("diffuse_indirect","Bounce"),
                 ("transmission_direct","Glass Direct"),("transmission_indirect","Glass Indirect"),
                 ("emission","Emission"))


def _show_inspector(channel,closing):
    # Reopening an exiting window must preserve both position and velocity.
    ui.tool_order=tuple(key for key in ui.tool_order if key!=channel)+(channel,)
    if not closing:
        if not hasattr(ui,"opening_slots"):ui.opening_slots={}
        ui.opening_slots[channel]=dict(neighbours=_visible_windows(channel))
        ui.anim.reset_track((channel,"height"))
    ui.anim.visibility(channel,True,motion.INSPECTOR,restart=not closing)


def _inspector_progress(channel,visible):
    progress=ui.anim.visibility(channel,visible,motion.INSPECTOR,initial=float(visible))
    if not visible and not ui.anim.moving(channel):
        ui.anim.discard((ui.region,"tool_fade",channel))
        ui.anim.reset_track((channel,"height"))
        getattr(ui,"opening_slots",{}).pop(channel,None)
        return None
    return progress


def _inspector_window(c,channel,title,origin,w,full_h,progress,closing,*,folded=False,revealing=False):
    """Shared floating header, reveal, body clipping and retiring hit lifetime."""
    advanced=channel=="advanced"
    prefix="side" if channel=="inspector" else channel
    drag,close=(prefix+"_drag",),("close_"+channel,)
    u=c.u
    fold,trim,bend=_tool_fold(prefix+"_fold",folded,title,
                              4 if advanced else 2,u,progress,w)
    x0,t0=origin
    placement=getattr(ui,"opening_slots",{}).get(channel)
    if placement and placement["neighbours"] and _window_position(drag) is None:
        # Pack only on first open. Growing the body must not choose a different
        # column or change the user's saved position.
        if "offset" not in placement:
            left,bottom=_free_window(c,x0,t0-full_h,w,full_h,placement["neighbours"])
            placement["offset"]=((left-x0)/u,(bottom+full_h-t0)/u)
        dx,dy=placement["offset"]
        x0+=dx*u
        t0+=dy*u
    # The same spring as tab changes, independent for each inspector. Animate
    # the clip and the hit viewport together, keeping the controls at native size.
    if revealing:
        # A disclosure already supplies the animated height, including reversals.
        ui.anim.reset_track((channel,"height"))
        extent=full_h/u
    else:
        extent=ui.anim.track((channel,"height"),full_h/u,motion.INSPECTOR_OPEN)
    full_h=max(design.HEADER_HEIGHT*u,min(extent*u,c.height-16*u))
    t0,h=_fold_geometry(c,t0,full_h,fold)
    box,x,rest=_window_pose(c,drag,x0+trim,t0-h-bend,w-trim,h)
    bottom=box[1]
    head=design.TOOL_HEADER_HEIGHT*u
    c.px,c.pw=x-trim,w
    c.x0,c.x1=c.px+design.TITLE_INSET*u,c.px+w-design.TITLE_INSET*u
    before=len(ui.hits)
    c.alpha*=_tool_alpha(channel,progress,closing)
    visible=_tool_window(c,box,x,rest,title,drag,close,fold,progress)
    body_start=len(ui.hits)
    try:
        if fold>=.65 or not visible:return
        c.alpha*=_body_visibility(fold)
        c.y=bottom+h-head
        c.clip=(bottom,c.y)
        gpu.state.scissor_test_set(True)
        try:
            gpu.state.scissor_set(int(x),int(bottom),int(box[2]),max(1,int(h-head)))
            yield None
        finally:
            gpu.state.scissor_test_set(False)
            c.clip=None
        if folded:del ui.hits[body_start:]
    finally:
        if closing or not visible:
            del ui.hits[before:]
            visible=None
        span=(before,len(ui.hits)) if len(ui.hits)>before else None
        if advanced:
            ui.advanced_width=w
        setattr(ui,prefix+"_box",visible)
        setattr(ui,prefix+"_hits",span)


def _light_tip(key,settings=None):
    if not key:return None
    if key[0]=="light_toggle":
        item=_owner(settings,("light",*key[1:3])) if settings is not None else None
        return "Hide lighting edits" if getattr(item,"light_enabled",True) else "Show lighting edits"
    if key[0]=="light_list":
        if ui.all_passes==key[1:]:return "Show main passes and your adjustments"
        return "Show all passes · Includes faint light and shared edges"
    if key[0] in {"slider","slider_number"} and key[1:2]==("light",):
        k=key[-1].removeprefix("light_")
    elif key[0] in {"light_solo","light_color"}:
        k=key[-1]
    else:return None
    if k not in grade.LIGHT_PASSES:return None
    source=" × ".join(filter(None,grade.LIGHT_PASSES[k]))
    if key[0]=="light_solo":
        item=_owner(settings,("light",*key[1:3])) if settings is not None else None
        action="unmute" if getattr(item,"light_muted_"+k,False) else "mute"
        return f"Click to {action} · Hold to solo and drag across passes"
    if key[0]=="light_color":return f"{source} · White keeps the original color"
    return f"{source} · 0% off · 100% original · 200% double"


class _PassGesture:
    """Capture one visible stack. Only a short release on its anchor edits the grade."""
    def __init__(self,view,scene,key):
        self.anchor=key
        self.scene=scene.session_uid
        item=_owner(scene.crypto_color,("light",*key[1:3]))
        self.owner=item.as_pointer() if item is not None else None
        self.due=time.perf_counter()+motion.HOLD_DELAY
        self.solo=False
        # Capture centers once. Like the layer checkboxes, follow Y even when
        # the mouse drifts horizontally, and skip passes absent on this object.
        self.rows=tuple((y+h/2,k) for k,_,y,_,h,data in view.hits
                        if k[:-1]==key[:-1] and data==view.press_data)

    def move(self,view,y):
        if not self.rows:return
        _,key=min(self.rows,key=lambda row:abs(row[0]-y))
        if key!=self.anchor:self.solo=True
        if key!=view.press:
            view.press=view.hover=key

    def valid(self,view,scene):
        if (scene.session_uid!=self.scene or self.anchor[1:3]!=view.advanced
                or view.size_hidden or ops.rendering() or ops.reading
                or view.press_version!=ops.mask_map_version):return False
        session=ops.lighting_for(scene)
        if session is None or view.press_data!=(ops.mask_map_version,id(session)):return False
        item=_owner(scene.crypto_color,("light",*view.advanced))
        return item is not None and item.as_pointer()==self.owner

    def release(self,context,key,cancel):
        scene=context.scene
        if (cancel or self.solo or key!=self.anchor or time.perf_counter()>=self.due
                or not scene.is_editable or not self.valid(ui,scene) or _find(*ui.mouse)[0]!=key):
            return
        item=_owner(scene.crypto_color,("light",*ui.advanced))
        prop="light_muted_"+key[-1]
        setattr(item,prop,not getattr(item,prop))
        _kick_bubble(key)
        _undo_step()


def _pass_hold_tick():
    # Wake a stationary press without redrawing continuously during the delay.
    now=time.perf_counter()
    waiting=[]
    for view in _views.values():
        gesture=view.pass_gesture
        if not gesture or gesture.solo or view.press!=gesture.anchor:continue
        if gesture.due>now:
            waiting.append(gesture.due-now)
        else:
            gesture.solo=True
            _redraw()
    return min(waiting) if waiting else None


def _solo_pass(settings,session):
    key=ui.press
    if (not key or key[0]!="light_solo" or key[1:3]!=ui.advanced or session is None
            or ui.press_data!=(ops.mask_map_version,id(session)) or ops.reading
            or key[1]!=session.layer or key[2] not in session.names):
        return None
    index=session.names.index(key[2])
    k=key[3]
    if k not in session.profiles[index].available:return None
    item=_owner(settings,("light",*ui.advanced))
    if item is None:return None
    gain=(1.,)*3
    if item.enabled and item.light_enabled:
        scale=getattr(item,"light_"+k)/100.
        gain=tuple(scale*grade._linear(v) for v in getattr(item,"light_color_"+k))
    return index,k,gain


def _draw_light_solo(c,context,settings):
    # The press owns this diagnostic. Never write into a grade, Viewer or
    # replay texture, even when Compare or another overlay was already on.
    ui.solo_status=None
    gesture=ui.pass_gesture
    if (not gesture or not gesture.solo or not ui.press or ui.press[0]!="light_solo"
            or not gesture.valid(ui,context.scene)):return False
    session=ops.lighting_for(context.scene)
    held=_solo_pass(settings,session)
    if not held:return False
    if context.space_data.image!=ops.viewer_image():
        ui.solo_status="Open Viewer for Solo"
        return False
    index,k,gain=held
    from . import light_preview
    try:
        light_preview.draw_solo(_gpu,session,ops.mask_map_version,index,k,gain,
                                context.scene,_frame_on_screen(context),(c.width,c.height))
    except (RuntimeError,ValueError,BufferError,MemoryError,ImportError) as exc:
        ui.solo_status="Solo unavailable"
        if getattr(ui,"solo_error",None)!=str(exc):
            print("CryptoFiner Solo unavailable:",exc)
            ui.solo_error=str(exc)
        return False
    ui.solo_status=dict(_LIGHT_LABELS)[k]+"  ·  Solo"
    if not any(gain):ui.solo_status+="  ·  0%"
    ui.uv_hit=ui.image_move=None
    return True


def _draw_advanced(c,settings,px,top):
    # Follow explicit mask selections. Tabs, empty clicks and the fill editor
    # do not change this window's target or close it.
    target=ui.advanced or ui.closing_advanced
    if not target:return
    progress=_inspector_progress("advanced",bool(ui.advanced))
    if progress is None:
        ui.closing_advanced=None
        return
    path=("light",*target)
    item=_owner(settings,path)
    session=_frame_lighting(c,settings.id_data)
    rows=[]
    more=False
    message=_light_notice(settings,session)
    if not message and (item is None or item.name not in session.names):
        message=("Object Unavailable","Select an object in this mask set")
    if not message:
        profile=session.profiles[session.names.index(item.name)]
        keys=profile.visible(item,ui.all_passes==target)
        more=profile.main!=profile.available
        rows=[(k,label) for k,label in _LIGHT_LABELS if k in keys]
        if not rows:
            message=(("No Main Passes","Show all passes to see faint or shared light") if more
                     else ("No Light Contribution","Select another object to edit its lighting"))
    u=c.u
    # Grow only if the active Blender font makes the longest pass label wider.
    widest=max(_width(label,design.TYPE_BODY*u) for _,label in _LIGHT_LABELS)
    w=design.LIGHT_WIDTH*u+max(0.,widest-99*u)
    available=bool(rows)
    c.light_actions=(target,available,not available or item.light_enabled,
                     available and _changed(item,grade.LIGHT_FIELDS[1:]))
    body=len(rows)*design.SLIDER_STEP-design.OPTION_GAP if rows else design.ACTION_HEIGHT
    h=(design.HEADER_HEIGHT+design.LIGHT_SCOPE+body+design.HEADER_INSET)*u
    origin=ui.advanced_position or (px-w-8*u,top)
    for _ in _inspector_window(c,"advanced","Edit Lighting",origin,w,h,progress,ui.closing_advanced,
                               folded=ui.advanced_folded):
        _gap(c,design.HEADER_HEIGHT-design.TOOL_HEADER_HEIGHT+design.LIGHT_SCOPE)
        _advanced_body(c,target,path,item,rows,message,session,more)


def _advanced_body(c,target,path,item,rows,message,session,more):
    u=c.u
    status="Hidden" if item and not item.enabled else ""
    if rows and getattr(ui,"solo_status",None):status=ui.solo_status
    name_width=c.x1-c.x0
    baseline=c.y+21*u
    if more and not getattr(ui,"solo_status",None):
        key=("light_list",*target)
        label="Return To Main Passes" if ui.all_passes==target else "Show All Passes"
        space=_width(label,design.TYPE_BODY*u)+design.HEADER_INSET*u
        _text_button(c,key,c.x1,baseline,label,right=True)
        c.hit(key,c.x1-space,c.y+8*u,space,design.SLIDER_STEP*u)
        name_width-=space
    if status:
        right=c.x0+name_width
        state=c.fit(status,name_width-72*u,design.TYPE_VALUE)
        name_width-=_width(state,design.TYPE_VALUE*u)+12*u
        c.text(right,baseline,state,MUTED,design.TYPE_VALUE,right=True)
    c.text(c.x0,baseline-u,c.fit(target[1],name_width,design.TYPE_TITLE),TEXT,design.TYPE_TITLE)
    if message:
        _inline(c,*message)
        return
    _gap(c,-design.OPTION_GAP)
    left,right=c.x0,c.x1
    enabled=item.light_enabled
    first=len(ui.hits)
    soloing=bool(ui.pass_gesture and ui.pass_gesture.solo and ui.press and ui.press[0]=="light_solo")
    for k,label in rows:
        solo=("light_solo",*target,k)
        audible=ui.press==solo if soloing else not getattr(item,"light_muted_"+k)
        t=_ease((ui.region,"checked",solo),float(audible))
        inherited=c.alpha
        c.alpha*=(.5+.5*min(1.,max(0.,t))) if enabled else .4
        c.x0,c.x1=left+26*u,right-28*u
        _slider(c,path,("light_"+k,label,0.,400.,"%.1f%%"))
        c.x0,c.x1=left,right
        swatch=("light_color",*target,k)
        rgb=tuple(getattr(item,"light_color_"+k))
        cy=c.y+design.SLIDER_HEIGHT*u/2
        _color_chip(c,swatch,rgb,left,cy-9*u,18*u,selected=_field_open(swatch))
        c.hit(swatch,left-4*u,c.y,26*u,design.SLIDER_HEIGHT*u)
        c.alpha=inherited if enabled else inherited*.4
        ink=_hover(c,solo,MUTED,TEXT)
        _indicator_pair(c,solo,right-10*u,cy,design.ICON_ACTION,
                        "radio_empty","radio_filled",t,ink,active_ink=ACCENT_HOT if soloing else ink)
        c.hit(solo,right-24*u,c.y,28*u,design.SLIDER_HEIGHT*u,(ops.mask_map_version,id(session)))
        c.alpha=inherited
    if not enabled:
        del ui.hits[first:]


def _open_settings():
    if not ui.settings_open:
        _show_inspector("settings",ui.closing_settings)
        ui.storage_stamp=None
        ui.settings_open=True
        ui.closing_settings=False
    else:
        ui.tool_order=tuple(key for key in ui.tool_order if key!="settings")+("settings",)
    ui.settings_folded=False


def _draw_settings(c,settings,context,px,top):
    progress=_inspector_progress("settings",ui.settings_open)
    if progress is None:
        ui.closing_settings=False
        return
    u=c.u
    w=WIDTH*u
    origin=ui.settings_position or (px-w-design.GROUP_INSET*u,top)
    c.sections={}
    c.in_motion=False
    c.px,c.pw=origin[0],w
    c.x0,c.x1=c.px+design.TITLE_INSET*u,c.px+w-design.TITLE_INSET*u
    c.y=0.
    c.dry=True
    _editor_settings(c,settings,context)
    c.finish_measure()
    # Storage's expanded body supplies its own bottom inset.
    full=-c.y+design.OPTION_GAP*u*(1.-c.ranges["storage"][0])
    head=design.TOOL_HEADER_HEIGHT*u
    height=min(full+head,c.height-design.HEADER_INSET*u)
    ui.settings_room=max(1.,height-head)
    ui.settings_scroll_max=max(0.,full-ui.settings_room)
    offset=ui.settings_scroll
    focus=ui.settings_reveal
    if focus in c.sections:
        start=c.sections[focus]
        end=next((z for z in c.sections.values() if z>start),full)
        offset=min(start,max(offset,end-ui.settings_room))
        if not c.in_motion and c.ranges[focus][0]>=1:ui.settings_reveal=None
    ui.settings_scroll=min(max(0.,offset),ui.settings_scroll_max)
    for _ in _inspector_window(c,"settings","Settings",origin,w,height,progress,ui.closing_settings,
                               folded=ui.settings_folded,revealing=c.in_motion):
        c.y+=_scroll_offset("settings",ui.settings_scroll,ui.settings_scroll_max,None)
        _editor_settings(c,settings,context)


def _draw_inspector(c,settings,px,top):
    closing=getattr(ui,"closing_side",None)
    if not ui.inspector and not closing:return
    path=ui.inspector or closing[0]
    global_layer=path[0]=="picture"
    if ui.inspector and ((global_layer and (ui.tab!="picture" or not ui.open["gradients"])) or (
        not global_layer and path[1]!=settings.index)):
        _close_inspector()
        closing=ui.closing_side
    progress=_inspector_progress("inspector",bool(ui.inspector))
    if progress is None:
        ui.closing_side=None
        return
    g=_owner(settings,path)
    if g is None:
        _close_inspector()
        ui.closing_side=None
        return
    u=c.u
    w=WIDTH*u
    # The measurement pass uses local widths only.
    layout_x=max(8*u,px-8*u-w)
    if closing:ui.side_scroll=closing[1]
    c.px,c.pw=layout_x,w
    c.x0,c.x1=layout_x+design.TITLE_INSET*u,layout_x+w-design.TITLE_INSET*u
    c.y=0
    c.dry=True
    _gradient(c,settings,path[:-1],path[-1],0)
    c.finish_measure()
    # Keep one bottom gutter, including when the last row is a warning.
    full=-c.y+(design.GROUP_INSET+design.HEADER_INSET)*u
    head=design.TOOL_HEADER_HEIGHT*u
    full_h=min(full+head,top-12*u)
    origin=getattr(ui,"side_position",None) or (layout_x,top)
    ui.side_room=max(1,full_h-head)
    ui.side_scroll_max=max(0,full-ui.side_room)
    ui.side_scroll=min(max(ui.side_scroll,0),ui.side_scroll_max)
    for _ in _inspector_window(c,"inspector",_layer_name(g),origin,w,full_h,progress,closing,
                               folded=getattr(ui,"side_folded",False)):
        c.y+=_scroll_offset("side",ui.side_scroll,ui.side_scroll_max,path)-design.GROUP_INSET*u
        _gradient(c,settings,path[:-1],path[-1],0)
    if closing:ui.side_scroll=0


def _menu(key,title,items,selected=None,*,opening=None,anchor=None):
    ui.image_cursor=None
    if anchor is None:
        choices=[h[1:5] for h in ui.hits if h[0]==key]
        anchor=next((b for b in choices if _inside(b,*ui.pointer)),choices[-1] if choices else ui.box)
    sheet=(key,title,items,selected,anchor)
    restart=getattr(ui,"fading_sheet",None)!=sheet
    if opening is motion.INSPECTOR_OPEN and any(v and v[0][0]=="colorwheel" for v in (ui.sheet,getattr(ui,"fading_sheet",None),getattr(ui,"last_sheet",None))):
        restart=False
    if restart:
        ui.anim.discard((ui.region,"tool_fade","menu"))
        preset=motion.menu_open_preset(max(0.,38.*(len(items)-1)))
    else:preset=getattr(ui,"menu_open_preset",motion.MENU_OPEN)
    if opening is not None:preset=opening
    ui.menu_progress=ui.anim.visibility("menu",True,motion.MENU,opening=preset,restart=restart)
    ui.fading_sheet=None
    ui.preset_confirm=None
    ui.sheet=sheet
    if _blend_key(key):
        ui.hover=None
        ui.blend_failed=False
    ui.sheet_scroll=0
    ui.wheel_menu=None
    if _blend_key(key):ui.sheet_scroll=-1


def _wheel_open(settings,key,target,adding=False,*,refresh=False):
    current=ui.sheet[3] if _wheel_active(ui) else None
    if current is not None and not refresh:
        if adding and ui.sheet[0]==("colorwheel",)+key:return
        if not adding and current["target"]==target:return
    if adding and target is None:
        rgb,alpha=getattr(ui,"palette_retry",((1.,1.,1.),None))
        alpha_prop=None
    else:
        path,prop=target
        owner=_owner(settings,path)
        if owner is None:return
        rgb=tuple(getattr(owner,prop))
        ui.target=target
        alpha_prop={"color_a":"alpha_a","color_b":"alpha_b","color":"alpha"}.get(prop)
        if prop=="color_a" and getattr(owner,"paint",None)=="SOLID":
            alpha_prop="opacity" if hasattr(owner,"opacity") else None
        alpha=getattr(owner,alpha_prop) if alpha_prop else None
    title="Add Color" if adding else "Color"
    state=dict(target=None if adding else target,rgb=rgb,hsv=colorsys.rgb_to_hsv(*rgb),
               alpha=alpha,alpha_prop=alpha_prop,initial=(rgb,alpha),options=False)
    if current is not None:
        # Keep the original anchor, placement, mode and running springs. Only
        # the edited property and its controls change, even between windows.
        current.update(state)
        ui.sheet=(("colorwheel",)+key,title,ui.sheet[2],current,ui.sheet[4])
        ui.last_sheet=ui.sheet
        _redraw()
        return
    state.update(fixed=_visible_windows(),mode=getattr(ui,"color_mode","HSV"))
    ui.anim.channels.pop("wheel_fold",None)
    if getattr(ui,"color_position",None) is not None:
        state["position"]=ui.color_position
    _menu(key,title,[],state,opening=motion.INSPECTOR_OPEN)
    ax,ay,aw,ah=ui.sheet[4]
    cx,cy=ax+aw/2,ay+ah/2
    state["source"]=_inspector_at(cx,cy) or (ui.box if _inside(ui.box,cx,cy) else ui.sheet[4])
    ui.sheet=(("colorwheel",)+key,*ui.sheet[1:])
    ui.hover=None
    _redraw()


def _wheel_write(settings,state,rgb,hsv=None):
    rgb=tuple(rgb)
    if hsv is None:
        h,s,v=colorsys.rgb_to_hsv(*rgb)
        hsv=(h if s else state["hsv"][0],s if v else state["hsv"][1],v)
    state["hsv"]=hsv
    if state["rgb"]==rgb:return
    state["rgb"]=rgb
    if state["target"]:
        path,prop=state["target"]
        owner=_owner(settings,path)
        if owner is not None:
            _set_fill_value(settings,path[:-2] if path[-2:-1]==("stop",) else path,owner,prop,rgb)


def _wheel_channels(state):
    mode=state["mode"]
    if mode=="RGB":return state["rgb"]
    if mode=="HSV":return state["hsv"]
    h,l,s=colorsys.rgb_to_hls(*state["rgb"])
    return (h if s else state["hsv"][0],s,l)


def _wheel_limit(mode,i):
    if i==3:return 100
    return 255 if mode=="RGB" else 360 if i==0 else 100


def _wheel_channel(settings,state,i,value):
    if i==3:
        state["alpha"]=value*100
        if state["target"]:
            path=state["target"][0]
            owner=_owner(settings,path)
            if owner is not None:
                _set_fill_value(settings,path[:-2] if path[-2:-1]==("stop",) else path,
                                owner,state["alpha_prop"],state["alpha"])
        return
    channels=list(_wheel_channels(state))
    channels[i]=value
    if state["mode"]=="RGB":_wheel_write(settings,state,channels)
    elif state["mode"]=="HSV":_wheel_write(settings,state,colorsys.hsv_to_rgb(*channels),tuple(channels))
    else:
        h,s,l=channels
        rgb=colorsys.hls_to_rgb(h,l,s)
        _wheel_write(settings,state,rgb,(h,*colorsys.rgb_to_hsv(*rgb)[1:]))


def _wheel_action(scene, key):
    settings = scene.crypto_color
    kind = key[0]
    state=ui.sheet[3]
    if kind=="wheel_reset":
        if ui.sheet[0][1:2]!=("light_color",) or not state["target"]:return
        path,prop=state["target"]
        if path[0]!="light" or path[1:]!=ui.advanced or prop!="light_color_"+ui.sheet[0][-1]:return
        owner=_owner(settings,path)
        if owner is None:return
        default=tuple(owner.bl_rna.properties[prop].default_array)
        state["rgb"]=tuple(getattr(owner,prop))
        changed=state["rgb"]!=default
        _wheel_write(settings,state,default)
        if changed:_undo_step()
    elif kind=="wheel_add":
        if state["target"] is None and _edit_palette(settings,"add",rgb=state["rgb"],alpha=state["alpha"]):
            _undo_step()
            _redraw()
    elif kind=="wheel_fold":
        state["folded"]=not state.get("folded",False)
        state["options"]=False
    elif kind=="wheel_mode":
        state["options"]=not state["options"]
    elif kind=="wheel_type":
        ui.color_mode=state["mode"]=key[1]
        state["options"]=False
    elif kind=="wheel_pick":
        if ui.pick is not None:_stop_pick()
        else:_activate_pick(scene,("colorwheel",))
    elif kind=="wheel_hex":
        _entry(_hex(state["rgb"]),"wheel",(state,None),key)
    elif kind=="wheel_channel":
        i=key[1]
        mode=state["mode"]
        limit=_wheel_limit(mode,i)
        value=state["alpha"] if i==3 else _wheel_channels(state)[i]*limit
        _entry(str(round(value,2)),"wheel",(state,i),key)


def _wheel_move(settings,key,x,y):
    if not _wheel_active(ui):return
    state=ui.sheet[3]
    cx,cy,r=ui.press_data
    h,s,v=state["hsv"]
    if key[1]=="hs":
        dx=max(-1.,min(1.,(x-cx)/r))
        dy=max(-1.,min(1.,(y-cy)/r))
        s=max(abs(dx),abs(dy))**1.5
        if s>.001:h=(math.atan2(dx,dy)/math.tau-.04)%1.
    else:v=max(0.,min(1.,.5+(y-cy)/(2*r)))
    _wheel_write(settings,state,colorsys.hsv_to_rgb(h,s,v),(h,s,v))


def _wheel_active(view):
    return bool(view.sheet and view.sheet[0][0]=="colorwheel")


def _wheel_slot(c,state,anchor):
    """Reserve the final footprint from the trigger's window, not the swatch."""
    u=min(c.u,c.width/(WIDTH+16),c.height/(design.PICKER_HEIGHT+16))
    w,full=WIDTH*u,design.PICKER_HEIGHT*u
    ax,_,aw,_=state.get("source",anchor)
    _,ay,_,ah=anchor
    x=ax-w-8*u if ax>=w+16*u else ax+aw+8*u
    position=state.get("position")
    if position is not None:x,y=position
    else:
        x,y=_window_bounds(c,u,x,ay+ah/2-full/2,w,full)
        if state.get("fixed"):x,y=_free_window(c,x,y,w,full,state["fixed"])
    return x,y,w,full


def _wheel_draw(c,title,state,anchor):
    u=c.u
    x,y,w,full=_wheel_slot(c,state,anchor)
    folded=state.get("folded",False)
    fold,trim,bend=_tool_fold("wheel_fold",folded,title,3,u,ui.menu_progress)
    top,h=_fold_geometry(c,y+full,full,fold)
    ui.sheet_box,x,rest=_window_pose(c,("wheel_drag",),x+trim,top-h-bend,w-trim,h)
    bottom=ui.sheet_box[1]
    c.alpha*=_tool_alpha("menu",ui.menu_progress,ui.sheet is getattr(ui,"fading_sheet",None))
    ui.sheet_box=_tool_window(c,ui.sheet_box,x,rest,title,("wheel_drag",),("dismiss",),fold,ui.menu_progress)
    if fold>=.65:return
    start=len(ui.hits)
    if fold:
        c.alpha*=_body_visibility(fold)
        c.clip=(bottom,bottom+h)
        gpu.state.scissor_test_set(True)
        gpu.state.scissor_set(int(x),int(bottom),int(w-trim),int(h))
    _wheel_body(c,state,x-trim,bottom+h-full)
    if folded:del ui.hits[start:]


def _wheel_body(c,state,x,y):
    u=c.u
    hue,sat,val=state["hsv"]
    rgb=state["rgb"]
    cx,cy,r=x+152*u,y+304*u,128*u
    vx=x+324*u
    # The shader multiplies its unit-value hue/saturation map by this tint.
    c.shape(cx-r,cy-r,2*r,2*r,(val,val,val,1.),22*u,dash=-6.)
    c.shape(vx-12*u,cy-126*u,24*u,252*u,(*colorsys.hsv_to_rgb(hue,sat,1.),1.),12*u,dash=-7.)
    angle=(hue+.04)*math.tau
    dx,dy=math.sin(angle),math.cos(angle)
    reach=sat**(2/3)*r/max(abs(dx),abs(dy))
    for part,px,py,left,width,span,d in (
            ("hs",cx+reach*dx,cy+reach*dy,cx-r,2*r,r,16*u),
            ("v",vx,cy+114*u*(2*val-1),vx-18*u,36*u,126*u,20*u)):
        offset=(px-cx,py-cy)
        key=("wheel",part)
        box=_grip_box(c,key,px-d/2,py-d/2,d,d,owner=key)
        focus=_ease((ui.region,"checked",key),float(ui.press==key))
        _swatch_shape(c,box,(*rgb,1.),focus,handle=True)
        data=(cx,cy,span-12*u if part=="v" else span,px,py,d/2,offset)
        # Keep the exposed part of the grip clickable at full saturation.
        if part=="hs":c.hit(key,px-d/2,py-d/2,d,d,data)
        c.hit(key,left,cy-span-4*u,width,2*span+8*u,data)
    mode=state["mode"]
    values=_wheel_channels(state)
    alpha=state["alpha"]
    for i in range(4 if alpha is not None else 3):
        k=("wheel_channel",i)
        step=84 if alpha is not None else 109
        left=x+(24+step*i)*u
        width=(68 if i==3 else step-7)*u
        box=(left,y+114*u,width,design.FIELD_HEIGHT*u)
        fraction=alpha/100 if i==3 else values[i]
        label=f"{alpha:.0f}%" if i==3 else str(round(fraction*_wheel_limit(mode,i)))
        _scrub_cell(c,k,box,fraction,label,prefix=None if i==3 else mode[i],data=width)
    for label,icon,offset in (("Type","custom_equalizer",60),("Color","bucket",16)):
        yy=y+offset*u
        _icon(c,icon,x+36*u,yy+19*u,design.ICON_LARGE,ink=MUTED)
        c.text(x+54*u,yy+14*u,label,MUTED)
    _setting_field(c,x+344*u,y+60*u,mode,("wheel_mode",))
    _setting_field(c,x+344*u,y+16*u,_hex(rgb),("wheel_hex",),rgb)
    phase=ui.anim.visibility("wheel_types",state["options"],motion.MENU,initial=0.)
    if phase>.005:
        old=c.alpha
        c.alpha*=min(1.,phase)
        left=x+174*u
        bottom=y+(102-5*(1-phase))*u
        c.shape(left,bottom,170*u,126*u,PILL,18*u)
        if state["options"]:c.hit(("wheel_back",),left,bottom,170*u,126*u)
        for j,name in enumerate(("RGB","HSV","HSL")):
            key=("wheel_type",name)
            yy=bottom+(82-38*j)*u
            _option_cell(c,key,left,yy,170*u,name,name==mode,hot=TRACK,wheel=True,enabled=state["options"])
        c.alpha=old


def _number_entry(settings,key):
    path,prop=ui.target
    owner=_owner(settings,path)
    if owner:
        _,fmt=ui.number
        _entry("%.*f"%(_digits(fmt),_get_slider(settings,("slider",)+path+(prop,))),"number",(path,prop,fmt),key)


def _field_default(kind,target):
    if kind not in ("number","level","pixels","hex"):return None
    path,prop,*fmt=target
    owner=_owner(bpy.context.scene.crypto_color,path)
    if owner is None:return None
    spec=owner.bl_rna.properties[prop]
    if kind=="hex":return _hex(spec.default_array)
    value=spec.default
    if kind=="level":return _level_text(prop, value)
    if kind=="number":return "%.*f"%(_digits(fmt[0]),_display(prop,value))
    return str(value)


def _entry(value,kind,target,key):
    ui.exiting=None
    _schedule(_blink,.5)
    _kick_bubble(("input",key),42.)
    ui.entry=dict(key=key,original=value,text=value,kind=kind,target=target,default=_field_default(kind,target),all=True,pos=len(value),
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
    v.exiting=v.entry if v.entry and v.entry.get("confirm") else None
    v.entry=None
    if v.exiting:
        v.anim.visibility("entry_popup",False,motion.MENU)
    _redraw()

def _draw_input(c,e,box,size=design.TYPE_BODY):
    u=c.u
    x,y,w,h=e["field"]=box
    # Only the shell moves. Keep selection, caret and click geometry at rest.
    pulse=_bubble(("input",e["key"])) if "key" in e and not e["confirm"] else 0.
    rx,ry=motion.compare_radii(1.,0.,0.,pulse,0.)
    dx,dy=(rx-motion.GRIP_RADIUS)*u,(ry-motion.GRIP_RADIUS)*u
    c.shape(x-dx,y-dy,w+2*dx,h+2*dy,FIELD,h/2+dy,
            edge=ERROR if e["error"] else FILLED,edge_w=1.5*u)
    txt,pos=e["text"],e["pos"]
    anchor=e.setdefault("anchor",0 if e["all"] else pos)
    if e.get("cache")!=(txt,u,size):
        e["widths"]=[_width(txt[:i],size*u) for i in range(len(txt)+1)]
        e["cache"]=(txt,u,size)
    widths=e["widths"]
    # Inscribe the selection inside the capsule, including the stroke and AA margin.
    mark=min(h*.60,size*u*1.35)
    radius=min(w,h)/2
    inner=max(0.,radius-2.5*u)
    pad=max(min(14*u,w*.11,h*.31),radius-math.sqrt(max(0.,inner**2-(mark/2)**2)))
    caret=max(1.,u)
    room=max(1.,w-2*pad-caret)
    offset=max(0,min(e.get("offset",0),widths[pos],max(0,widths[-1]-room)),widths[pos]-room)
    tx=x+pad-offset
    if w<115*u:tx+=max(0.,(room-widths[-1])/2)
    e.update(offset=offset,tx=tx)
    mid=y+h/2
    gpu.state.scissor_test_set(True)
    try:
        left,right=x+pad,x+pad+room
        gpu.state.scissor_set(math.floor(left),math.floor(mid-mark/2),max(1,math.ceil(right+caret)-math.floor(left)),math.ceil(mark)+1)
        a,b=sorted((pos,anchor))
        if a!=b:
            start,end=max(left,tx+widths[a]),min(right,tx+widths[b])
            if end>start:
                c.shape(start,mid-mark/2,end-start,mark,ACCENT_DOWN,min(3*u,(end-start)/2))
        c.text(tx,mid-_percent_height(size*u)/2,txt,TEXT,size)
        if a==b and e.get("blink",True):
            height=min(mark,size*u*1.08)
            c.shape(min(right,max(left,tx+widths[pos])),mid-height/2,caret,height,TEXT,caret/2)
    finally:gpu.state.scissor_test_set(False)


def _input_box(hit,u):
    """Resolve the resting editor bounds, independent of hover and grip stretch."""
    key,x,y,w,h,_=hit
    size=design.TYPE_BODY
    if key[0]=="selectlayer":
        x+=56*u;y+=23*u;w-=210*u;h=24*u
    elif key[0]=="amount":
        y+=4*u;h-=8*u;size=design.TYPE_BODY
    elif key[0]=="slider_number":size=design.TYPE_VALUE
    elif key[0] in ("stophex","number"):
        size=design.TYPE_SMALL
    return (x,y,w,h),size


def _draw_entry(c,e):
    if not e["confirm"]:
        key=e["key"]
        hit=next((hit for hit in reversed(ui.hits) if hit[0]==key and
                  not (key[0]=="selectlayer" and hit[-1] and hit[-1][-1]=="grip")),None)
        if hit is None:
            ui.entry=None
            return
        u=c.u
        e["box"],size=_input_box(hit,u)
        old=c.u
        try:
            if key[0].startswith("wheel"):c.u=min(old,c.width/376,c.height/520)
            _draw_input(c,e,e["box"],size)
            if e["error"]:
                x,y,_,h=e["box"]
                title,hint=notices.validation(e["error"])
                width=min(design.WIDTH*u,c.width-8*u)
                left=max(4*u,min(x,c.width-width-4*u))
                height=design.HEADER_HEIGHT*u
                bottom=y-height-4*u if y>height+8*u else y+h+4*u
                c.shape(left,bottom,width,height,PANEL,design.SIDE_RADIUS*u)
                _inline_row(c,left,bottom+design.HEADER_INSET*u,width,title,hint,glyph="error")
        finally:c.u=old
        return
    u=c.u
    w,h=328*u,(212 if e["error"] else 184)*u
    x=min(max(8*u,e["at"][0]-w/2),c.width-w-8*u)
    y=min(max(8*u,e["at"][1]-h/2),c.height-h-8*u)
    closing=e is ui.exiting
    progress=ui.anim.visibility("entry_popup",not closing,motion.MENU)
    if closing and not ui.anim.moving("entry_popup"):
        ui.exiting=None
        return
    anchor=(e["at"][0]-20*u,e["at"][1]-12*u,40*u,24*u)
    transform,alpha,radius,_=motion.menu_pose(x,y,w,h,anchor,c.width,c.height,u,
                                              progress,1.-progress,closing)
    sx,sy,tx,ty=transform
    mx,my,mw,mh=e["box"]=(x*sx+tx,y*sy+ty,w*sx,h*sy)
    c.alpha=alpha
    c.shape(mx,my,mw,mh,PANEL,radius+min(1.,progress)*(16+20)*u,edge=EDGE,edge_w=u)
    c.alpha=alpha*motion.smooth_unit((progress-.84)/.15)
    if c.alpha<=.001:return
    # Natural-size text and hit bounds travel with the popup center.
    x,y=mx+(mw-w)/2,my+(mh-h)/2
    c.text(x+18*u,y+h-30*u,"Replace preset?",TEXT,design.TYPE_BODY)
    _draw_input(c,e,(x+16*u,y+h-84*u,w-32*u,38*u))
    if e["error"]:
        _inline_row(c,x,y+72*u,w,*notices.validation(e["error"]),glyph="error")
    for i,label in enumerate(("Cancel","Replace")):
        name="OK" if i else "Cancel"
        bx=x+(16+152*i)*u
        e[name]=(bx,y+16*u,144*u,design.ACTION_HEIGHT*u)
        hover=_ease((ui.region,"hot","dialog",name),float(e.get("hover")==name))
        base,hot=(FILLED,ACCENT_HOT) if i else (PILL,ROW)
        fill=tuple(a+(b-a)*hover for a,b in zip(base,hot))
        _action_atom(c,("dialog",name),bx,y+16*u,144*u,label,fill,size=design.TYPE_VALUE,
                     hit=False,hovered=e.get("hover")==name,pressed=e.get("down")==name)

def _entry_step_spec(e,view):
    """Keep the editor in display units, including 8-bit Levels."""
    kind=e["kind"]
    if kind=="curve_field":return _curve_step_spec(e)
    if kind=="wheel":
        state,i=e["target"]
        if i is None:return None
        if not _wheel_active(view) or view.sheet[3] is not state:raise ValueError("Picker closed")
        return "channel",(0,_wheel_limit(state["mode"],i),2)
    if kind not in {"level","pixels","number"}:return None
    path,prop,*fmt=e["target"]
    if kind=="pixels":return prop,(1,2147483647,0)
    if kind=="level":return prop,_key_limits(e["key"],None)
    rail=("slider",)+path+(prop,)
    data=next((h[-1] for h in view.hits if h[0]==rail),None)
    low,high=data[2:4] if data else (0.,100.)
    return prop,(low,high,_digits(fmt[0]))


def _entry_step_text(text,prop,limits,direction,fine,coarse):
    value = _entry_number(text.strip().rstrip("%°"))
    if prop=="min_pixels" and not value.is_integer():raise ValueError("Enter a positive integer")
    value=_nudge_value(prop,value,limits,direction,fine,coarse)
    value=min(limits[1],max(limits[0],value))
    return f"{value:.{limits[2]}f}"


def _preview_entry_step(context,view,e,direction,fine,coarse):
    spec=_entry_step_spec(e,view)
    if not spec:return
    prop,limits=spec
    text=_entry_step_text(e["text"],prop,limits,direction,fine,coarse)
    value=float(text)
    settings=context.scene.crypto_color
    kind=e["kind"]
    if kind=="curve_field":
        _curve_preview(context.scene,e,value)
    elif kind=="wheel":
        state,i=e["target"]
        if "before_step" not in e:
            e["before_step"]=(state["rgb"],state["hsv"],state["alpha"])
        _wheel_channel(settings,state,i,value/limits[1])
    else:
        path=e["target"][0]
        owner=_owner(settings,path)
        if owner is None:raise ValueError("Layer unavailable")
        key=("slider",)+path+(prop,)
        if "before_step" not in e:
            targets=_targets(settings,key) or [owner]
            # The displayed value can be rounded or represent a mixed group.
            e["before_step"]=[(obj,getattr(obj,prop)) for obj in targets]
            if kind!="pixels":
                _begin_fill_control(context,settings,e["key"] if kind=="level" else key)
        if kind=="pixels":owner.min_pixels=int(text)
        else:
            if kind=="level" and prop!="level_middle":value/=2.55
            _set_slider(settings,key,value)
    pos,anchor=e["pos"],e["anchor"]
    def moved(index):
        return len(text) if index==len(e["text"]) else min(index,len(text))
    e.update(text=text,pos=moved(pos),anchor=moved(anchor),error="",blink=True)


def _end_entry_steps(view,e,restore):
    before=e.pop("before_step",None)
    if before is None:return
    scene=e["step_scene"]
    if e["kind"]=="curve_field":
        if restore:_curve_restore(scene,before)
        return
    settings=scene.crypto_color
    if e["kind"]=="wheel":
        state,i=e["target"]
        if restore:
            rgb,hsv,alpha=before
            if i==3:_wheel_channel(settings,state,3,alpha/100.)
            else:_wheel_write(settings,state,rgb,hsv)
        return
    if restore:
        path,prop=e["target"][:2]
        if len(before)>1:_batch_adjust(settings,((obj,prop,val) for obj,val in before))
        else:
            owner,value=before[0]
            if e["kind"]=="pixels":owner.min_pixels=value
            else:_set_fill_value(settings,path[:-2] if path[-2:-1]==("stop",) else path,owner,prop,value)
    preview=getattr(view,"drag_preview",None)
    if preview and preview.get("control") and "released" not in preview:
        drag_preview.finish(scene,view)


def _reserved_arrow(event):
    return event.ctrl if sys.platform == "darwin" else event.oskey


def _control_modifier(event):
    return event.ctrl or (sys.platform == "darwin" and getattr(event, "oskey", False))


class CCB_OT_edit_field(bpy.types.Operator):
    bl_idname="crypto_color.edit_field"
    bl_label="Edit value"
    bl_options={"INTERNAL"}

    def invoke(self,context,event):
        self.state=ui
        self.edit=ui.entry
        if not self.edit:return {"CANCELLED"}
        self.edit["step_scene"]=context.scene
        self.area_id=context.area.as_pointer()
        self.scene_id=context.scene.as_pointer()
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def cancel(self,context):
        try:_end_entry_steps(self.state,self.edit,True)
        except ReferenceError:pass  # Document or target removed.
        if self.state.entry is self.edit:_finish_entry(self.state)

    def modal(self,context,event):
        global ui
        v=self.state
        e=v.entry
        if (e is not self.edit or context.scene.as_pointer()!=self.scene_id or not context.area
                or context.area.as_pointer()!=self.area_id):
            self.cancel(context)
            return {"CANCELLED"}
        ui=v
        k=event.type
        if sys.platform == "darwin" and k.endswith("_ARROW") and event.ctrl:
            return {"PASS_THROUGH"}
        context.area.tag_redraw()
        e.setdefault("anchor",0 if e["all"] else e["pos"])
        if k in ("LEFTMOUSE","MOUSEMOVE","INBETWEEN_MOUSEMOVE"):
            xy=event.mouse_region_x,event.mouse_region_y
            if not e["confirm"] and not e.get("drag") and k!="LEFTMOUSE":
                x,y=xy
                v.pointer=xy
                inside=0<=x<context.region.width and 0<=y<context.region.height
                key=_find(x,y)[0] if inside else None
                v.hover=key if key and key[0] in ("mask","mark","eye","object_tool") else None
                v.over=_mask_at(context,x,y) if inside and key in (None,("outside_sheet",)) and not _in_panel(x,y) else None
                v.over_at=xy
                v.over_time=time.time()
            e["hover"]=next((n for n in ("OK","Cancel") if _inside(e.get(n),*xy)),None)
            if k=="LEFTMOUSE" and event.value=="PRESS":
                e["down"]=e["hover"]
                e["drag"]=_inside(e.get("field"),*xy)
                if not _inside(e.get("box"),*xy):
                    k="ESC" if e["confirm"] or e["error"] else "RET"
            if e.get("drag") and e.get("widths"):
                pos=min(range(len(e["widths"])),key=lambda i:abs(e["tx"]+e["widths"][i]-xy[0]))
                if k=="LEFTMOUSE" and event.value=="PRESS" and not event.shift:e["anchor"]=pos
                e.update(pos=pos,all=False,blink=True)
            if k=="LEFTMOUSE" and event.value=="RELEASE":
                e["drag"]=False
                button=e.pop("down",None)
                if button and button==e["hover"]:_kick_bubble(("dialog",button),view=v)
                if button and button==e["hover"]:k="RET" if button=="OK" else "ESC"
            if k not in ("RET","ESC"):return {"RUNNING_MODAL"}
        elif event.value!="PRESS":return {"RUNNING_MODAL"}
        e["blink"]=True
        if k in {"ESC","RIGHTMOUSE"}:
            self.cancel(context)
            return {"CANCELLED"}
        if k in {"UP_ARROW","DOWN_ARROW"} and not event.alt and not _reserved_arrow(event):
            try:_preview_entry_step(context,v,e,1 if k=="UP_ARROW" else -1,event.shift,_control_modifier(event))
            except (ValueError,RuntimeError) as exc:e["error"]=str(exc)
            return {"RUNNING_MODAL"}
        if k=="BACK_SPACE" and _control_modifier(event) and e.get("default") is not None:
            default=e["default"]
            e.update(text=default,pos=len(default),anchor=0,all=True,error="")
            return {"RUNNING_MODAL"}
        if k in {"RET","NUMPAD_ENTER"}:
            try:
                value=e["text"].strip()
                if value==e["original"] and e["kind"]!="preset":
                    _end_entry_steps(v,e,True)
                    _finish_entry(v)
                    return {"FINISHED"}
                if e["kind"]=="wheel":
                    state,i=e["target"]
                    if not _wheel_active(v) or v.sheet[3] is not state:raise ValueError("Picker closed")
                    if i is None:
                        _wheel_write(context.scene.crypto_color,state,_entry_hex(value))
                    else:
                        mode=state["mode"]
                        limit=_wheel_limit(mode,i)
                        n=float(value.rstrip("%°").replace(",","."))
                        if not 0<=n<=limit:raise ValueError(f"Enter 0 to {limit}")
                        _wheel_channel(context.scene.crypto_color,state,i,n/limit)
                    if state["target"]:_undo_step()
                elif e["kind"]=="curve_field":
                    _curve_commit(context.scene,e,value)
                elif e["kind"]=="preset":
                    from . import presets
                    if not value:raise ValueError("Enter a preset name")
                    if os.path.exists(presets.path_of(e["target"],value)) and e["confirm"]!=value:
                        e["confirm"]=value
                        v.anim.visibility("entry_popup",True,motion.MENU,restart=True)
                        raise ValueError("This preset already exists")
                    if "FINISHED" not in bpy.ops.crypto_color.save_preset(kind=e["target"],name=value):raise ValueError("Could not save preset")
                    if e["target"]=="LOOK":_remember(context.scene.crypto_color)
                    _feedback("G15",detail=value)
                else:
                    path,prop,*fmt=e["target"]
                    owner=_owner(context.scene.crypto_color,path)
                    if owner is None:raise ValueError("Layer unavailable")
                    if e["kind"]=="hex":
                        value=_entry_hex(value)
                    if e["kind"]=="pixels":
                        if not value.isdecimal() or not 1<=int(value)<=2147483647:raise ValueError("Enter a positive integer")
                        value=int(value)
                    if e["kind"]=="level":
                        value=float(value.replace(",","."))
                        if not math.isfinite(value):raise ValueError("Enter a finite number")
                        if prop!="level_middle":value=value*100/255.
                    if e["kind"]=="number":
                        value = _entry_number(value.rstrip("%°"))
                        _set_slider(context.scene.crypto_color,("slider",)+path+(prop,),_snap(value,fmt[0]))
                    else:setattr(owner,prop,value)
                    _undo_step()
            except (ValueError,RuntimeError,OSError) as exc:
                e["error"]=str(exc)
                return {"RUNNING_MODAL"}
            _end_entry_steps(v,e,False)
            _finish_entry(v)
            return {"FINISHED"}
        t,pos=e["text"],e["pos"]
        a,b=sorted((pos,e["anchor"]))
        if (event.ctrl or event.oskey) and k=="A":
            e.update(anchor=0,pos=len(t),all=True)
            return {"RUNNING_MODAL"}
        if (event.ctrl or event.oskey) and k in ("C","X"):
            if a<b:context.window_manager.clipboard=t[a:b]
            if k=="C" or a==b:return {"RUNNING_MODAL"}
            k="DEL"
        if k in ("LEFT_ARROW","RIGHT_ARROW","HOME","END"):
            pos={"LEFT_ARROW":max(0,pos-1),"RIGHT_ARROW":min(len(t),pos+1),"HOME":0,"END":len(t)}[k]
            if not event.shift:
                if a<b and k in ("LEFT_ARROW","RIGHT_ARROW"):pos=a if k=="LEFT_ARROW" else b
                e["anchor"]=pos
        else:
            ch=context.window_manager.clipboard if (event.ctrl or event.oskey) and k=="V" else event.unicode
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
        if e["confirm"]:
            for name in ("OK","Cancel","down","hover"):e.pop(name,None)
        e.update(text=t,pos=pos,all=False,error="",confirm=None,blink=True)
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


_pending_images={}
_menu_textures={}


def _release_image_choices(view):
    # Keep only the bounded GPU previews warm across menu openings.
    view.image_rows=view.image_choices=view.image_cursor=None
    view.image_requested=set()
    view.image_wait={}
    view.image_choice=None


def _open_image_picker(settings,key):
    _release_image_choices(ui)
    ui.target=(key[1:],"image")
    owner=_owner(settings,key[1:])
    selected=None
    items=[(None,"Open image…")]
    choices=ui.image_choices={}
    live=set()
    for image in bpy.data.images:
        if image.type not in {"IMAGE","UV_TEST"} or image.name.startswith("."):continue
        uid=image.session_uid
        live.add(uid)
        # Linked libraries can supply different images under the same name.
        value=(image.name,uid) if image.library else image.name
        choices[value]=(uid,image)
        items.append((value,image.name_full))
        if owner and image==owner.image:selected=value
    for uid in _menu_textures.keys()-live:_menu_textures.pop(uid)
    _menu(key,"Background Image" if key[1]=="bg" else "UV Image",items,selected)
    ui.sheet_scroll_max=len(items)-1


def _picker_image(value):
    uid,image=ui.image_choices[value]
    try:
        if image.session_uid==uid:return image
    except ReferenceError:
        pass
    _menu_textures.pop(uid,None)
    return None


def _image_key(context,key):
    _,_,items,selected,_=ui.sheet
    index=ui.image_cursor
    if index is None:
        index=next((i for i,(value,_) in enumerate(items) if value==selected),0)
    if key=="ESC":
        _retire_sheet()
    elif key in {"RET","NUMPAD_ENTER"}:
        _dispatch(context,index)
    else:
        count=max(1,len(items)-ui.sheet_scroll_max)
        if key=="HOME":index=0
        elif key=="END":index=len(items)-1
        else:index=max(0,min(len(items)-1,index+(1 if key=="DOWN_ARROW" else -1)))
        ui.image_cursor=index
        ui.hover=("option",index)
        ui.sheet_scroll=max(index-count+1,min(index,ui.sheet_scroll))
        ui.wheel_menu=None
        if ui.scroll_position and ui.scroll_position.key[2]=="menu":ui.scroll_position=None
    context.area.tag_redraw()


class CCB_OT_inspect(bpy.types.Operator):
    """Temporarily clear this Viewer without changing any editor's layout."""
    bl_idname="crypto_color.inspect"
    bl_label="Hold to Hide Panels"
    bl_options={"INTERNAL"}

    @classmethod
    def poll(cls,context):
        if not context.area or context.area.type!="IMAGE_EDITOR":return False
        if not context.region or context.region.type!="WINDOW" or not CCB_GGT_panel.poll(context):return False
        view=_views.get(context.region.as_pointer())
        return bool(view and view.box and not (view.inspecting or view.press or view.entry or view.pick
                    or view.size_hidden or _preset_confirmation(view)))

    def invoke(self,context,event):
        self.view=_views[context.region.as_pointer()]
        self.view.inspecting=True
        self.view.tip=self.view.hover=self.view.over=None
        context.window_manager.modal_handler_add(self)
        context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def cancel(self,context):
        self.view.inspecting=False
        _redraw()

    def modal(self,context,event):
        if ((event.type=="H" and event.value=="RELEASE") or event.type in {"ESC","WINDOW_DEACTIVATE","RIGHTMOUSE"}
                or not context.region or _views.get(context.region.as_pointer()) is not self.view
                or not CCB_GGT_panel.poll(context)):
            self.cancel(context)
            return {"FINISHED"}
        return {"RUNNING_MODAL"}


class CCB_OT_clipping(bpy.types.Operator):
    bl_idname="crypto_color.toggle_clipping"
    bl_label="Toggle Clipping"
    bl_options={"INTERNAL"}

    @classmethod
    def poll(cls,context):
        if not CCB_OT_inspect.poll(context):return False
        view=_views[context.region.as_pointer()]
        return not view.sheet and grade.is_on(context.scene)

    def invoke(self,context,event):
        if event.is_repeat:return {"CANCELLED"}
        _here(context)
        _toggle_clip(context.scene)
        context.area.tag_redraw()
        return {"FINISHED"}


class CCB_OT_image_key(bpy.types.Operator):
    bl_idname="crypto_color.image_key"
    bl_label="Navigate Menu"
    bl_options={"INTERNAL"}

    @classmethod
    def poll(cls,context):
        if not context.area or context.area.type!="IMAGE_EDITOR":return False
        if not context.region or context.region.type!="WINDOW":return False
        view=_views.get(context.region.as_pointer())
        return bool(view and view.sheet and view.sheet[0][0]!="colorwheel" and view.sheet[2]
                    and not view.press and not view.entry and not view.inspecting and not _preset_confirmation(view))

    def invoke(self,context,event):
        _here(context)
        _image_key(context,event.type)
        return {"FINISHED"}


def _wait_image_preview(image,requested):
    """Let Blender decode a cold file without taking its image lock in input."""
    if image.source!="FILE":return False
    uid=image.session_uid
    if uid in _pending_images or bpy.app.is_job_running("RENDER_PREVIEW"):
        return True
    if uid in requested or image.has_data:return False
    preview=image.preview
    if preview and (preview.is_image_custom or any(preview.image_size)):return False
    requested.add(uid)
    _pending_images[uid]=image
    _schedule(_start_image_previews,.001)
    return True


def _start_image_previews():
    pending=_pending_images.copy()
    _pending_images.clear()
    for uid,image in pending.items():
        try:
            if image.session_uid!=uid:continue
            preview=image.preview_ensure()
            if preview and not preview.is_image_custom and not any(preview.image_size):
                image.asset_generate_preview()
        except (RuntimeError,ValueError,ReferenceError):
            continue


def _menu_texture(image):
    """Keep the centered square of Blender's letterboxed preview on the GPU."""
    preview=image.preview
    if not preview or not all(preview.image_size):
        return None
    w,h=preview.image_size
    if w!=h or w>256:return None
    pixels=np.empty(w*h,np.int32)
    preview.image_pixels.foreach_get(pixels)
    rgba=pixels.view(np.uint8).astype(np.float32)/255.
    buf=gpu.types.Buffer("FLOAT",rgba.size,rgba)
    tex=gpu.types.GPUTexture((w,h),format="RGBA8",data=buf)
    crop=1.
    if not preview.is_image_custom and image.has_data and all(image.size):
        crop=min(image.size)/max(image.size)
    if len(_menu_textures)>=32:_menu_textures.pop(next(iter(_menu_textures)))
    _menu_textures[image.session_uid]=(tex,crop)
    return tex,crop


def _image_option(c,image,x,y,ready,visible,radius):
    """Borrow Blender's textures, warming at most one new visible row per draw."""
    u=c.u
    size=40*u
    uid=image.session_uid if image else None
    if image and c.alpha>.01:
        preview=_menu_textures.get(uid)
        # Even has_data and size take the image lock during decoding.
        cold=not preview and uid not in ready and image.source=="FILE"
        busy=cold and bpy.app.is_job_running("RENDER_PREVIEW")
        if cold and (busy or not image.has_data and not (image.preview and all(image.preview.image_size))):
            now=ui.anim.now()
            waiting=ui.image_wait
            deadline=waiting.setdefault(uid,now+5.)
            if not busy and not c.dry and ui.sheet:
                _wait_image_preview(image,ui.image_requested)
            c.shape(x,y,size,size,TRACK,radius)
            if now<deadline and ui.sheet:
                _wake_region(now+motion.WAKE_INTERVAL)
            else:
                _icon(c,"error",x+size/2,y+size/2,design.ICON_INLINE,ink=MUTED)
            return
        if uid in ready or not c.image_started:
            if uid not in ready:
                c.image_started=True
            visible.add(uid)
            try:
                if cold and not image.is_dirty:
                    preview=_menu_texture(image)
                if preview or (image.source!="FILE" or image.has_data) and all(image.size):
                    _image_thumb(c,image,x,y,size,size,radius,checker=True,cover=True,preview=preview)
                    return
            except (RuntimeError,ValueError,ReferenceError):
                pass
        elif ui.sheet is not getattr(ui,"fading_sheet",None):
            _wake_region(ui.anim.now()+motion.WAKE_INTERVAL)
    c.shape(x,y,size,size,TRACK,radius)
    if image is None or uid in visible:
        _icon(c,"error",x+size/2,y+size/2,design.ICON_INLINE,ink=MUTED)


def _menu_frame(c,x,y,w,h,anchor,key,*,outlined=False):
    """One animated surface, clip and background target for each popup."""
    _menu_geometry(c,x,y,w,h,anchor,key)
    u=c.u
    radius=design.MENU_RADIUS_SMALL*u
    if outlined:
        if w>=250*u:radius=(design.MENU_RADIUS_MEDIUM if w<350*u else design.SIDE_RADIUS)*u
        _menu_surface(c,x,y,w,h,PANEL,radius,edge=EDGE,edge_w=1)
    else:
        _menu_surface(c,x,y,w,h,PILL,radius)
    c.hit(("background",),x,y,w,h)
    return radius


def _option_cell(c,k,x,y,w,label,checked=False,*,hot=PILL_ON,continuous=False,
                 wheel=False,enabled=True,leading=False,ink=TEXT,remove=None):
    """A menu item owns its hover, check, label and unclipped logical target."""
    u=c.u
    pad=(design.OPTION_DENSE_INSET if wheel else design.OPTION_INSET)*u
    h=(design.OPTION_DENSE_HEIGHT if wheel else design.OPTION_HEIGHT)*u
    base=PANEL if leading else PILL
    focused=k==("option",getattr(ui,"image_cursor",None))
    fill=hot if focused else _hover(c,k,ROW if checked else base,hot)
    if not leading or fill!=PANEL:
        c.shape(x+pad,y,w-2*pad,h,fill,design.MENU_RADIUS_SMALL*u-pad,
                edge=TEXT if focused else None,edge_w=u)
    if leading:
        if checked:_icon(c,"check",x+21*u,y+h/2,design.ICON_SMALL)
        c.text(x+34*u,y+12*u,c.fit(label,w-52*u),ink)
    else:
        if not wheel:label=c.fit(label,w-46*u)
        c.text(x+16*u,y+h/2-5*u,label,ink)
        if remove:
            ink=_hover(c,remove,(*TEXT[:3],.42),TEXT)
            _icon(c,"close",x+w-20*u,y+h/2,design.ICON_SMALL,ink=ink)
        elif checked:_icon(c,"check",x+w-(22 if wheel else 20)*u,y+h/2,18 if wheel else 16)
    if enabled:
        # Keep blend preview live even between the painted rows.
        gap=design.OPTION_GAP*u if continuous else 0.
        cut=26*u if remove else 0.
        c.hit(k,x+pad,y-gap/2,w-2*pad-cut,h+gap)
        if remove:c.hit(remove,x+w-pad-cut,y,cut,h)


def _draw_sheet_content(c,settings):
    if not ui.sheet:return
    ui.sheet_scroll_max=0
    key,title,items,selected,anchor=ui.sheet
    if key[0]=="colorwheel":
        scale=c.u
        try:
            c.u=min(scale,c.width/(WIDTH+16),c.height/(design.PICKER_HEIGHT+16))
            _wheel_draw(c,title,selected,anchor)
        finally:c.u=scale
        return
    if key[0] in ("bg_type","looks","recipes","choice","inspector_choice","more","mask_size","history_count","storage_location","channel","view","matte_type","interface_scale","animation_speed","gcolor","gpick"):
        _choice_menu(c,key,anchor,items,selected)
    elif key[0]=="addlayer":
        _add_menu(c,key,anchor,items)
    else:
        _browser_menu(c,key,anchor,items,selected,title)


def _menu_rows(c,key,top,row,count,total):
    """Keep scrolling, clipping and pointer targets on the same presented frame."""
    ui.menu_room=row*count
    ui.sheet_row_height=row
    limit=ui.sheet_scroll_max=total-count
    cursor=getattr(ui,"image_cursor",None)
    if cursor is not None:
        ui.sheet_scroll=max(cursor-count+1,min(cursor,ui.sheet_scroll))
    ui.sheet_scroll=max(0,min(limit,ui.sheet_scroll))
    offset=_scroll_offset("menu",ui.sheet_scroll,limit,key)
    return _visible_rows(c,top,row,count,total,offset)


def _choice_menu(c,key,anchor,items,selected):
    u=c.u
    ax,ay,aw,ah=anchor
    preset=key[0] in ("looks","recipes")
    w=aw if preset or (aw>=162*u and key[0]!="more") else 170*u
    x=min(c.width-w-8*u,max(8*u,ax+aw-w))
    extra=8 if preset and len(items)>2 else 0
    row=design.OPTION_STEP*u
    blend=_blend_key(key)
    cap=max(2,int((max(ay,c.height-ay-ah)-50*u)/row))
    beside=blend and (ax>w+16*u or c.width-ax-aw>w+16*u)
    if beside:cap=max(1,int((c.height-32*u)/row))
    n=min(len(items),cap)
    h=(12+extra)*u+row*n
    y=ay-h-4*u if ay-h>8*u else ay+ah+4*u
    if beside and h>max(ay,c.height-ay-ah)-12*u:
        x=ax-w-8*u if ax>w+16*u else ax+aw+8*u
        y=ay+(ah-h)*.5
    y=min(c.height-h-8*u,max(8*u,y))
    _menu_frame(c,x,y,w,h,anchor,key)
    top=y+h-6*u
    if blend and ui.sheet_scroll<0:
        ui.sheet_scroll=next((i for i,(value,_) in enumerate(items) if value==selected),0)-n//2
    for i,top in _menu_rows(c,key,top,row,n,len(items)):
        value,label=items[i]
        if preset and i>=len(items)-2:top-=extra*u
        top-=row-2*u
        k=("option",i)
        if preset:label={0:"Save As…",1:"Open Folder"}.get(value,label)
        if key[:2]==("choice","paint"):label={"SOLID":"Solid","GRADIENT":"Gradient","IMAGE":"UV Image"}.get(value,label)
        remove=("delete_preset",key[0],value) if preset and isinstance(value,str) else None
        _option_cell(c,k,x,top,w,label,value==selected,continuous=blend,remove=remove,
                     ink=ERROR if (key[0]=="more" and value=="delete") else TEXT)


def _add_menu(c,key,anchor,items):
    u=c.u
    ax,ay,aw,ah=anchor
    w=min(aw,c.width-16*u)
    row=design.OPTION_STEP*u
    count=min(len(items),max(1,int((c.height-28*u)/row)))
    h=12*u+row*count
    x=ax
    y=ay+ah+4*u
    if y+h>c.height-8*u:y=max(8*u,ay-h-4*u)
    if not aw:
        w=min(178*u,c.width-16*u)
        x=ax+6*u if ax+6*u+w<=c.width-8*u else max(8*u,ax-w-6*u)
        y=ay-h-6*u if ay>=h+14*u else min(c.height-h-8*u,ay+6*u)
    x=max(8*u,min(x,c.width-w-8*u))
    y=max(8*u,min(y,c.height-h-8*u))
    _menu_frame(c,x,y,w,h,anchor,key)
    for i,edge in _menu_rows(c,key,y+h-4*u,row,count,len(items)):
        name=items[i][1]
        k=("option",i)
        yy=edge-row
        _option_cell(c,k,x,yy,w,name,hot=ROW)


def _browser_menu(c,key,anchor,items,selected,title):
    u=c.u
    ax,ay,aw,ah=anchor
    images=key[0]=="image"
    w=min(c.width-16*u,(320 if images else 222)*u)
    row=(52 if images else design.OPTION_STEP)*u
    header=(64 if images else 42)*u
    cap=max(1,int((c.height-header-32*u)/row))
    count=min(cap,len(items))
    h=header+6*u+count*row
    x=ax+aw-w
    x=max(8*u,min(x,c.width-w-8*u))
    y=ay-h-4*u
    if y<8*u and ay+ah+h+6*u<c.height:y=ay+ah+5*u
    y=max(8*u,min(y,c.height-h-8*u))
    radius=_menu_frame(c,x,y,w,h,anchor,key,outlined=True)
    if images:
        _tool_header(c,x,y+h,w,title,("dismiss",))
    else:
        c.text(x+15*u,y+h-24*u,title,MUTED,design.TYPE_SMALL)
        _icon(c,"close",x+w-20*u,y+h-20*u,design.ICON_INLINE,ink=_hover(c,("dismiss",),MUTED,TEXT))
        c.hit(("dismiss",),x+w-40*u,y+h-36*u,40*u,36*u)
        c.shape(x+10*u,y+h-36*u,w-20*u,1,LINE)
    if images:
        ready=getattr(ui,"image_rows",None) or ()
        visible=set()
        c.image_started=False
    for i,edge in _menu_rows(c,key,y+h-header,row,count,len(items)):
        value,label=items[i]
        k=("option",i)
        yy=edge-row+2*u
        checked=value==selected and (not images or value is not None)
        if images:
            ink=TRACK if ui.image_cursor==i else _hover(c,k,ROW if checked else PANEL,TRACK)
            if ink!=PANEL:c.shape(x+8*u,yy,w-16*u,48*u,ink,radius-8*u,
                                  edge=TEXT if ui.image_cursor==i else None,edge_w=u)
            if value is None:
                _icon(c,"upload",x+32*u,yy+24*u,design.ICON_ACTION,ink=MUTED)
            else:
                _image_option(c,_picker_image(value),x+12*u,yy+4*u,ready,visible,radius-12*u)
            c.text(x+64*u,yy+19*u,c.fit(label,w-104*u))
            if checked:_icon(c,"check",x+w-24*u,yy+24*u,design.ICON_INLINE)
            c.hit(k,x+8*u,yy,w-16*u,48*u)
            continue
        _option_cell(c,k,x,yy,w,label,checked,hot=TRACK,leading=True)
    if images:ui.image_rows=visible


def _clear_sheet_hits():
    # Input can arrive before the first closing frame. Keep underlying controls.
    if ui.sheet_hits:
        start,end=ui.sheet_hits
        ui.hits=ui.hits[:start]+ui.hits[end:]
        ui.sheet_hits=None


def _retire_sheet():
    _clear_sheet_hits()
    ui.image_cursor=None
    ui.preset_confirm=None
    ui.sheet=ui.sheet_box=ui.hover=ui.blend_shown=None


def _dispatch(context,index):
    key,title,items,selected,anchor=ui.sheet
    value=items[index][0]
    if key[0]=="image" and value is not None:
        image=_picker_image(value)
        if image and image.session_uid not in (ui.image_rows or ()) and _wait_image_preview(image,ui.image_requested):
            # Keep the sheet cancelable. A new pick, a different scene or
            # even reopening the same menu must invalidate the old click.
            origin,sheet,scene=ui,ui.sheet,context.scene.session_uid
            owner=_owner(context.scene.crypto_color,key[1:])
            if owner is None:return
            target=owner.as_pointer()
            choice=origin.image_choice=object()
            def waiting():
                if origin.sheet is not sheet or origin.image_choice is not choice:return None
                return _wait_image_preview(image,origin.image_requested)
            def select():
                if bpy.context.scene.session_uid!=scene:return
                current=_owner(bpy.context.scene.crypto_color,key[1:])
                if current and current.as_pointer()==target and _picker_image(value)==image:
                    _dispatch(bpy.context,index)
            _later(select,wait_for_image=waiting)
            return
    shown=getattr(ui,"blend_shown",None)
    _retire_sheet()
    kind=key[0]
    settings=context.scene.crypto_color
    if kind in {"gcolor","gpick"}:
        if _edit_palette(settings,value,key[-1] if kind=="gcolor" else None):
            _undo_step()
            _redraw()
    elif kind=="interface_scale":
        _set_scale(context,value)
    elif kind=="animation_speed":
        _set_preference(context,kind,value)
    elif kind=="matte_type":
        if not ops.reading and not ops.rendering():_select_mask_source(context,value)
    elif kind=="mask_size":
        ui.custom_mask_size=value is None
        if value is not None and settings.min_pixels!=value:
            settings.min_pixels=value
            _undo_step()
        ui.settings_reveal="render_passes"
    elif kind=="history_count":
        if settings.previous_count!=value:
            settings.previous_count=value
            _undo_step()
    elif kind=="storage_location":
        if ops.reading or ops.rendering():return
        if value=="custom":_act(context,("browse_dir",))
        else:
            settings.property_unset("out_dir")
            ui.storage_confirm=False
            _undo_step()
    elif kind=="bg_type":
        _close_inspector()
        context.scene.ccb_preview.paint=value
        _redraw()
    elif kind=="channel":ui.channel=value
    elif kind=="addlayer":
        ui.layer_base=key[1:]
        _later(lambda:bpy.ops.crypto_color.choose(value=value,add=True))
    elif kind=="more":
        base=key[1:-1]
        owner=_owner(settings,base)
        owner.layer_index=int(key[-1][6:])
        if value=="toggle":_act(context,("visible",)+key[1:])
        else:_act(context,("layerop",value)+base)
    elif _blend_key(key):
        fill=_owner(settings,key[2:])
        if fill and fill.mode==selected and value!=selected:
            if shown and shown[:2]==(key,value):
                ui.blend_bridge=shown[2:]
            # The RNA update callback queues the only compositor request.
            fill.mode=value
            _undo_step()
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
            image=_picker_image(value)
            if g and image is not None:
                g.image=image
                _inspect(settings,key[1:])
                _undo_step()
    elif kind in {"looks","recipes"}:
        preset="LOOK" if kind=="looks" else "RECIPE"
        if value==0:_entry(selected or "","preset",preset,key)
        elif value==1:_later(lambda:bpy.ops.crypto_color.open_presets(kind=preset))
        else:
            _close_inspector()
            def use():
                if "FINISHED" in bpy.ops.crypto_color.apply_preset(kind=preset,name=value):
                    if preset=="LOOK":_remember(settings)
                    _feedback("G09",detail=value)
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
    viewer=ops.viewer_image()
    if viewer is None or context.space_data.image!=viewer:return False
    live={region.as_pointer() for window in context.window_manager.windows for area in window.screen.areas
          if area.type=="IMAGE_EDITOR" and area.spaces.active.image==viewer
          for region in area.regions if region.type=="WINDOW"}
    if _preview_focus_region not in live:
        _preview_focus_region=view.region
    for region in live:
        other=_views.get(region)
        if other is None:continue
        preview=getattr(other,"drag_preview",None)
        if preview and "released" in preview and not grade.busy():
            other.drag_preview=None
        if other.press or getattr(other,"pick",None) is not None or (preview and "released" not in preview):
            return False
    # A spring requests 35 ms of redraws at a time. Its last sample may
    # already be settled while the timer still has a few ticks queued.
    # A mode menu can request its own replay during hover motion, but
    # must still defer to edits, tab transitions and other active views.
    demand=getattr(view,"sheet",None) and _blend_menu(view)
    if (not demand and not view.anim.settled()) or any(
            region!=view.region and region in _active_regions for region in live):
        _schedule(_preview_idle_tick,.025)
        return False
    if _tab_motion_active(view):
        _wake_region(ui.anim.now()+motion.WAKE_INTERVAL)
        return False
    return True


def _warm_after_layout(context):
    if (ui.press and ui.press[0] in {"graph","curve_field"} and getattr(ui,"curve_scene",None)
            and ui.curve_retry_until and ui.curve_retry_until!=getattr(ui,"curve_primed",None)
            and not ui.drag_preview and grade.busy()
            and ui.curve_scene==(context.scene.name,context.scene.session_uid)):
        ui.curve_primed=ui.curve_retry_until
        try:
            if drag_preview.prime_curve_light(context.scene,ui.curve_owner,_gpu):
                ui.curve_primed=None
        except (RuntimeError,ValueError,ImportError,MemoryError,BufferError) as exc:
            print("CryptoFiner curve preparation unavailable:",exc)
    if ui.press or getattr(ui,"drag_preview",None) or not grade.is_on(context.scene):
        return
    if not _preview_can_warm(context,ui):
        return
    try:
        if _blend_menu(ui):
            path=ui.sheet[0][2:]
            fill=_owner(context.scene.crypto_color,path)
            if not fill or drag_preview.mode_replay(context.scene,path,fill,fill.mode):return
            if drag_preview.warmup(context,ui,_gpu,blend_path=path):
                _wake_region(ui.anim.now()+motion.WAKE_INTERVAL)
        elif drag_preview.warmup(context,ui,_gpu,global_only=ui.region!=_preview_focus_region):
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


def _preset_confirmation(view):
    return bool(view.sheet and view.sheet[0][0] in {"looks","recipes"} and getattr(view,"preset_confirm",None))


def _cancel_preset_confirmation():
    ui.preset_confirm=ui.hover=None
    if ui.sheet_hits:
        start,end=ui.sheet_hits
        if end>start and ui.hits[end-1][0]==("confirm_preset",):
            ui.hits=ui.hits[:end-1]+ui.hits[end:]
            ui.sheet_hits=(start,end-1)


def _draw_preset_confirmation(c):
    # Keep the dropdown's geometry, scroll position and animation intact.
    anchor=ui.preset_confirm[-1]
    _,ay,_,ah=anchor
    left,bottom,width,height=ui.sheet_box
    u=c.u
    w=min(148*u,width-8*u)
    h=min(50*u,height-4*u)
    if w<=0 or h<=0:return
    x=left+width-w-4*u
    y=ay-h-4*u if ay-bottom>=h+6*u else ay+ah+4*u
    y=max(bottom+2*u,min(y,bottom+height-h-2*u))
    progress=ui.anim.visibility("preset_confirm",True,motion.MENU,opening=motion.menu_open_preset(122.))
    transform,alpha,radius,_=motion.menu_pose(x,y,w,h,anchor,c.width,c.height,u,progress,0.,False)
    sx,sy,tx,ty=transform
    x,y,w,h=x*sx+tx,y*sy+ty,w*sx,h*sy
    c.shape(x,y,w,h,PANEL,radius+min(1.,progress)*design.MENU_RADIUS_SMALL*u,edge=EDGE,edge_w=u)
    if progress>.88:
        saved=c.alpha
        c.alpha*=alpha*motion.smooth_unit((progress-.88)/.1)
        _option_cell(c,("confirm_preset",),x,y+(h-design.OPTION_HEIGHT*u)/2,w,"Delete Preset",
                     ink=ERROR,enabled=progress>=.97)
        c.alpha=saved


def _blend_menu(view):
    return bool(view.sheet and _blend_key(view.sheet[0]))


def _draw_blend(context,c):
    """Sample the latest pointer once per draw. No queue of intermediate modes."""
    scene=context.scene
    ui.blend_shown=None
    bridge=getattr(ui,"blend_bridge",None)
    if bridge and not grade.busy():
        ui.blend_bridge=bridge=None
    if not (_blend_menu(ui) or bridge):return
    if (ops.rendering()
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
        focus=("option",ui.image_cursor) if ui.image_cursor is not None else ui.hover
        if not focus or focus[0]!="option" or not 0<=focus[1]<len(items):return
        value=items[focus[1]][0]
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
        ui.sweeps = ()
        if ui.hover and ui.hover[0] in ("mask", "mark", "eye", "object_tool"):
            ui.hover = None
    if grade.is_on(context.scene):
        ops.read_if_missing(context.scene)
        _follow_render(context)
    u=_panel_scale(context,*_panel_size(context))
    ui.size_hidden=u is None
    if ui.size_hidden:
        ui.hits=[]
        ui.side_hits=ui.advanced_hits=ui.settings_hits=ui.handle_hits=ui.sheet_hits=None
        ui.button_keys=set()
        ui.anim.hovered.clear()
        ui.box=ui.side_box=ui.advanced_box=ui.settings_box=ui.sheet_box=ui.uv_hit=None
        ui.hover=ui.over=None
        ui.sheet=ui.last_sheet=ui.fading_sheet=None
        if getattr(ui,"image_choices",None) is not None:_release_image_choices(ui)
        ui.entry=ui.exiting=None
        return
    ui.overlay_scale=u
    _prepare_menu_frame()
    _advance_stops()
    gesture=getattr(ui,"gesture",None)
    if gesture and gesture.key:gesture.update()
    c = Canvas(region, u)
    c.owner = lambda path: _owner(settings, path)
    right = region.width - _sidebar_width(area) - (48 if getattr(context.space_data,"show_gizmo_navigate",False) else EDITOR_MARGIN)*u
    top = region.height - EDITOR_MARGIN * u
    ui.hits = []
    ui.notice_boxes=[]
    ui.side_box=ui.advanced_box=ui.settings_box=ui.sheet_box=ui.sheet_hits=ui.closing_sheet_box=None
    ui.side_hits=ui.advanced_hits=ui.settings_hits=ui.handle_hits=None
    c.dry = False
    _canvas_overlays(c,context,settings)
    c.chrome=min(1.,max(0.,ui.anim.visibility("panels",not ui.inspecting,motion.INSPECTOR,initial=1.)))
    if c.chrome>0:
        _panel_stack(c,context,settings,right,top)
        _draw_tip(c)
    if ui.inspecting:ui.hits=[]
    ui.button_keys=c.button_keys
    ui.anim.hovered.intersection_update(c.button_keys)
    _warm_after_layout(context)
    gpu.state.blend_set("NONE")


def _selection_mask_path():
    latched=getattr(ui,"selection_mask",None)
    if ui.press and ui.press[0]=="selection_show":
        held=("selection",*ui.press[1:])
        return None if held==latched else held
    return latched


def _show_selection_mask(c,context,settings):
    """Transient mask inspection. Never write the mask into a Viewer or export."""
    path=_selection_mask_path()
    if not path:return
    rule=_owner(settings,path)
    session=_frame_lighting(c,context.scene)
    if (ui.tab!="mask" or rule is None or session is None or ui.folded
            or context.space_data.image!=ops.viewer_image()):
        ui.selection_mask=None
        return
    coverage,(ys,xs)=session.masks[settings.index]
    h,w=session.mixer.base.shape[:2]
    tag=(ops.mask_map_version,settings.index,path[2],id(session))
    cached=_gpu.get("selection_coverage")
    if cached is None or cached[0]!=tag:
        window=slice(h-ys.stop,h-ys.start),xs
        data=session.mixer.diffuse("Diffuse Color",window)
        selection_colors.straighten(data[...,:3],data[...,3])
        data[...,3]=np.where(data[...,3]>selection_colors.MIN_ALPHA,coverage[::-1],0.)
        cached=_gpu["selection_coverage"]=(tag,drag_preview._texture(data))
    if "selection_mask_shader" not in _gpu:
        info=gpu.types.GPUShaderCreateInfo()
        info.push_constant("VEC2","canvas")
        info.push_constant("VEC4","rect")
        info.push_constant("VEC4","windowRect")
        info.push_constant("VEC3","swatch")
        info.push_constant("VEC2","limits")
        info.sampler(0,"FLOAT_2D","albedo")
        info.vertex_in(0,"VEC2","pos")
        info.fragment_out(0,"VEC4","frag")
        info.vertex_source("""
            void main(){gl_Position=vec4((rect.xy+pos*rect.zw)/canvas*2.-1.,0.,1.);}
        """)
        info.fragment_source("""
            void main(){
                vec2 uv=(gl_FragCoord.xy-rect.xy)/rect.zw;
                vec2 p=uv*windowRect.xy-windowRect.zw;
                float maskValue=0.;
                if(all(greaterThanEqual(p,vec2(0.))) && all(lessThan(p,vec2(textureSize(albedo,0))))){
                    vec4 a=texelFetch(albedo,ivec2(p),0);
                    float d=distance(sqrt(max(a.rgb,vec3(0.))),sqrt(swatch));
                    maskValue=a.a*clamp((limits.x+limits.y-d)/limits.y,0.,1.);
                }
                frag=vec4(vec3(maskValue),1.);
            }
        """)
        shader=gpu.shader.create_from_info(info)
        batch=batch_for_shader(shader,"TRIS",{"pos":((0,0),(1,0),(1,1),(0,0),(1,1),(0,1))})
        _gpu["selection_mask_shader"]=shader,batch
    shader,batch=_gpu["selection_mask_shader"]
    x,y,x1,y1=_frame_on_screen(context)
    shader.bind()
    shader.uniform_float("canvas",(c.width,c.height))
    shader.uniform_float("rect",(x,y,x1-x,y1-y))
    shader.uniform_float("windowRect",(w,h,xs.start,h-ys.stop))
    shader.uniform_float("swatch",tuple(rule.source_color))
    shader.uniform_float("limits",selection_colors.bounds(rule))
    shader.uniform_sampler("albedo",cached[1])
    batch.draw(shader)
    return True


def _canvas_overlays(c,context,settings):
    u=c.u
    if _draw_light_solo(c,context,settings):return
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
    ui.uv_hit=ui.image_move=None
    _draw_wipe(c,context)
    if drawn is None:_draw_clip(c, context)
    if _show_selection_mask(c,context,settings) or ui.inspecting:return
    ui.image_move=ui.inspector if _uv_frame(context,settings,ui.inspector) is not None else None
    ui.uv_hit=None
    if ui.image_move and (not ui.folded or ui.inspector):
        if getattr(ui,"highlight",None) or getattr(ui,"sweeps",None):_draw_mask(c,context,settings)
        if ui.press and ui.press[0] in {"uvdrag","uvrotate","uvscale"} and ui.press_moved:
            image_layer=_owner(settings,ui.image_move)
            if ui.press[0]=="uvdrag":
                label=f"X {image_layer.image_x:+.1f}%   Y {image_layer.image_y:+.1f}%"
            elif ui.press[0]=="uvrotate":label=f"Rotation {image_layer.image_rotation:.1f}°"
            else:label=f"Scale {image_layer.image_scale:.1f}%"
            tx=c.width/2
            half=_width(label,design.TYPE_CAPTION*u)/2+16*u
            c.shape(tx-half,22*u,2*half,32*u,PANEL,16*u,edge=EDGE,edge_w=1)
            c.text(tx,33*u,label,TEXT,design.TYPE_CAPTION,center=True)
    else:
        _draw_mask(c, context, settings)
    if _bg_editable(settings):
        ui.edit=("bg",)
    elif ui.edit==("bg",):
        ui.edit=None
    start=len(ui.hits)
    _draw_handles(c, context, settings)
    _image_handles(c,context,settings)
    if len(ui.hits)>start:ui.handle_hits=(start,len(ui.hits))
    _draw_wipe_line(c, context)


def _fold_geometry(c,anchor,full,phase):
    # Interpolate two valid end poses. Clamping a growing window each frame
    # would suddenly switch the fixed edge halfway through the gesture.
    u=c.u
    cap=design.HEADER_HEIGHT*u
    margin=8*u
    high=c.height-margin
    closed=min(high,max(anchor,cap+margin))
    opened=min(high,max(anchor,full+margin))
    fold=min(1.,max(0.,phase))
    top=opened+(closed-opened)*fold
    height=_fold_height(full,u,fold)
    if phase<0.:
        # Share the rebound between available margins without reversing the
        # header or pushing the action card outside the editor.
        extra=-phase*(full-cap)
        above=max(0.,high-opened)
        below=max(0.,opened-full-margin)
        room=above+below
        if room:
            extra=room*math.tanh(extra/room)
            top+=extra*above/room
            height+=extra
    return top,height


def _main_frame(c,right,top,full,phase):
    u=c.u
    w=WIDTH*u
    origin=getattr(ui,"main_position",None)
    x,anchor=origin or (right-w,top)
    anchor,height=_fold_geometry(c,anchor,full,phase)
    key=("main_drag",)
    ui.box,x,target=_window_pose(c,key,x,anchor-height,w,height)
    anchor=ui.box[1]+height
    c.px,c.pw=x,w
    c.x0,c.x1=x+PAD*u,x+w-PAD*u
    c.anchor=anchor-design.HEADER_HEIGHT*u
    c.dry=False
    # Tabs and the fold button register later and retain capture priority.
    c.hit(key,x,c.anchor,w,design.HEADER_HEIGHT*u,target)
    return x,anchor


def _panel_stack(c,context,settings,right,top):
    """Keep the pinned notice layer behind every window."""
    u=c.u
    cards=_notice(c,context)
    phase,_,_=_tool_fold("main_fold",ui.folded,None,1,u)
    fold=c.fold=min(1.,max(0.,phase))
    if ui.folded:
        # Compress the painted rail on approach, then follow the capsule's spring.
        c.tab_pulse=.68*min(.065,max(0.,phase-1.))-.018*(4*fold*(1-fold))**2
    compact_h=design.HEADER_HEIGHT*u
    compact=fold>=1.
    if compact:
        _,c.y=_main_frame(c,right,top,compact_h,phase)
        outline=_capsule_rebound(ui.box,phase) if phase>1. else ui.box
        c.shape(*outline,PANEL,outline[3]*.5)
        _header(c,settings,compact=True)
    else:
        _expanded_panel(c,context,settings,right,top,fold,compact_h,phase)
    if ops.owners_of(context.scene) is not None:_name_tag(c,settings)
    _floating_tools(c,settings,right-WIDTH*u,top,context)
    _resolve_notices(cards,u)
    _draw_pick(c,context)


def _expanded_panel(c,context,settings,right,top,fold,compact_h,phase):
    u=c.u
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
    # A nested reveal starts on the next frame. Its first measurement
    # still has the old height even though the section itself is open.
    pending_detail = any(key[-1] == "selection_detail" for key, _ in c.pending_reveals)
    c.finish_measure()
    foot = -c.y
    rendering=ops.rendering()
    head=(design.EDITOR_HEAD+design.INLINE_STEP*rendering)*u
    # Limit the main card independently of the render size. Leave room
    # for the last control to scroll clear of the floating action.
    # Section headers already include their closing padding. Keep clearance
    # before the pinned action row without adding a second bottom gutter.
    inset=(12*min(1.,max(0.,c.progress)) if c.apply else design.HEADER_INSET if ui.tab!="picture" else 0)*u
    # Interpolate the complete card on tab changes. A moving section or
    # footer already owns its height, including its exact final frame.
    # Keep the original Objects controls visible below the additional action
    # when the editor has enough height. Shorter editors still scroll.
    extra=design.ACTION_HEIGHT+14 if ui.tab=="mask" and settings.items and not ui.no_active else 0
    limit=min(top,(780+design.FOOTER_HEIGHT+design.OPTION_GAP+12+extra)*u)
    wanted=min(full+inset+foot,max(foot+inset,limit-12*u-head))
    moving=c.in_motion or (0<c.progress<1)
    if moving and not ui.anim.resizing:
        ui.resize_origin=ui.box[3] if ui.box else head+wanted
        ui.resize_started=ui.anim.motion_time()
    extent=max(0.,ui.anim.panel_extent(height_key,wanted,u,moving)-inset-foot)
    at_target=abs(wanted-extent-inset-foot)<.25
    # A long tab is already limited by wanted. Feeding its full content here
    # would pin the rebound to the ceiling, then pop back by 6 px at rest.
    if at_target:extent=max(0.,wanted-inset-foot)
    ceiling=limit if moving else limit+6*u
    excess=extent+inset+foot+head-(limit-12*u)
    if excess>0. and not moving:
        extent+=6*u*math.tanh(excess/(6*u))-excess
    height,room,_,sw,sh=native.layout(u,ceiling,extent+inset,foot,head,ui.scroll,fold)
    bounce=0.
    if moving:
        duration=motion.REVEAL_TIME if c.in_motion else motion.ACTION_TIME
        resize_phase=(ui.anim.motion_time()-ui.resize_started)/duration
        bounce=motion.height_pulse(height-ui.resize_origin,resize_phase,u)
        height+=bounce
    # Decorative shell travel must never create overflow. Ramp the gutter
    # with real overflow so the first clipped pixel cannot light up a full fade.
    overflow=full+inset-room
    if overflow<=.1:overflow=0.
    action=min(1.,max(0.,c.progress))
    gutter=(1.-action)*min(design.HEADER_INSET*u,room*.25)
    edge=min(gutter,overflow)
    # The lower scissor takes space away from a scrolling body. Let the
    # final row clear it with the same padding it has in an uncut panel.
    scroll_max=overflow+edge
    ui.main_room=room
    ui.scroll_max=scroll_max
    ui.scroll=min(scroll_max,max(0.,ui.scroll))
    focus=getattr(ui,"reveal",None)
    if focus in c.sections:
        start=c.sections[focus]
        end=next((z for z in c.sections.values() if z>start),full)
        target=max(0.,min(start,max(ui.scroll,end+inset+8*u-room)))
        ui.scroll=min(target,scroll_max)
        if (not c.in_motion and c.ranges[focus][0]>=1 and at_target
                and not (focus=="mask_selection" and pending_detail)):
            ui.reveal=None
    px,top=_main_frame(c,right,top,height,phase)
    opacity=_body_visibility(fold)
    # The card and tray share one spring. Opacity must never change their travel.
    tray=(design.FOOTER_HEIGHT+design.OPTION_GAP)*u
    main_h=ui.box[3]-tray*(1.-fold)
    y=ui.box[1]
    c.shape(px,top-main_h,w,main_h,PANEL,min(main_h,compact_h)/2)
    c.y=top
    first=len(ui.hits)
    _header(c,settings,compact=not opacity)
    if not opacity:return
    if rendering:
        _gap(c,design.GROUP_INSET)
        _inline(c,*notices.RENDER,glyph="render")
    top-=head
    # Keep one shared fade anchored to the scissor edge. The floating
    # actions already reserve their full height below this edge.
    lower=y+(foot+bounce)*(1.-fold)+max(edge,gutter*fold)
    clip = bool(fold) or scroll_max>0
    if clip:
        gpu.state.scissor_test_set(True)
        gpu.state.scissor_set(int(px),int(lower),int(w),max(1,int(top-lower)))
    c.alpha=opacity
    if clip and ui.press and ui.press[0]=="selectlayer" and ui.press_moved:
        now=ui.anim.now()
        dt=min(.032,now-ui.drag_time)
        ui.drag_time=now
        cursor=ui.mouse[1]
        drag_lower=y+foot+16*u
        speed=min(1.,max(0.,(drag_lower+28*u-cursor)/(28*u)))-min(1.,max(0.,(cursor-top+28*u)/(28*u)))
        if speed:
            ui.scroll=max(0.,min(scroll_max,ui.scroll+speed*420*u*dt))
            _wake_region(now+.03)
    offset=_scroll_offset("main",ui.scroll,scroll_max,ui.tab)
    c.y = top+offset
    c.clip=(lower,top) if clip else None
    _content(c, settings, context)
    c.clip = None
    c.alpha=1.
    if clip:
        gpu.state.scissor_test_set(False)
    if top>lower and (scroll_max>0 or action>0 or fold>0):
        depth=(18+22*action)*u
        # A non-scrolling panel must enter its fade continuously as it
        # contracts. Ongoing fades follow the body through both directions.
        remaining=motion.smooth_unit((scroll_max-offset)/depth) if scroll_max>0 else 0.
        amount=max(action,remaining,motion.smooth_unit(fold/.12))
        c.alpha=amount*opacity
        c.shape(px+8*u,lower-2*u,w-16*u,min(depth,max(0.,top-lower+2*u)),PANEL,dash=-3)
        c.alpha=1.

    c.y = y + foot
    c.alpha=opacity
    anchor=c.anchor
    c.anchor,c.squeeze=y,fold
    _footer(c, settings)
    c.anchor,c.squeeze=anchor,0.
    c.alpha=1.
    if fold:ui.hits[first:]=[hit for hit in ui.hits[first:] if hit[0][0] in {"tab","fold"}]


def _floating_tools(c,settings,px,top,context=None):
    u=c.u
    if ui.press and ui.press[0]=="selectlayer" and ui.press_moved:
        target=_drop_base(settings,ui.press)
        if target:
            tx,ty=ui.mouse
            label="Copy to Global" if target[0]=="picture" else "Copy to Layers"
            ty-=45*u
            c.shape(*_flex(c,ui.press,tx-68*u,ty,136*u,32*u),FILLED,16*u)
            c.text(tx,ty+11*u,label,TEXT,design.TYPE_CAPTION,center=True)
    # The last tool opened is painted last and owns the first hit in overlaps.
    for channel in ui.tool_order:
        if channel=="settings":
            if ui.settings_open or ui.closing_settings:
                _draw_settings(c,settings,context,px,top)
        elif channel=="advanced":
            _draw_advanced(c,settings,px,top)
        else:
            _draw_inspector(c,settings,px,top)
        c.alpha=1.
    if ui.sheet:
        start=len(ui.hits)
        _draw_sheet(c,settings)
        if _preset_confirmation(ui):_draw_preset_confirmation(c)
        ui.sheet_hits=(start,len(ui.hits))
        if _blend_menu(ui) and ui.image_cursor is None and ui.hover and not ui.press and _inside(ui.sheet_box,*ui.pointer):
            # Wheel scrolling can change the row beneath a stationary pointer.
            current=_find(*ui.pointer)[0]
            if current!=ui.hover:
                ui.hover=current
                _wake_region(ui.anim.now()+motion.WAKE_INTERVAL)
    elif getattr(ui,"fading_sheet",None):
        fade=ui.menu_close_progress
        if ui.fading_sheet[0][0]!="colorwheel":c.alpha=1.-motion.smooth_unit((fade-.82)/.18)
        count=len(ui.hits)
        ui.sheet=ui.fading_sheet
        try:_draw_sheet(c,settings)
        finally:
            ui.closing_sheet_box=ui.sheet_box
            ui.sheet=ui.sheet_box=None
            del ui.hits[count:]
    c.alpha=1.
    if ui.entry or getattr(ui,"exiting",None):
        _draw_entry(c,ui.entry or ui.exiting)
    c.alpha=1.


def _redraw(context=None):
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "IMAGE_EDITOR":
                area.tag_redraw()


def _later(fn,*,wait_for_grade=False,action=None,wait_for_image=None):
    """Operators can't run from inside the gizmo's own handling of a click."""
    window, area, region = bpy.context.window, bpy.context.area, bpy.context.region
    origin=ui
    if action:
        if action in getattr(origin,"pending_actions",()):return
        origin.pending_actions = {*getattr(origin,"pending_actions",()), action}
        if action == "copy_image":
            if getattr(origin, "copy_start", None) is None:
                origin.copy_start = origin.anim.motion_time()
            origin.copy_end = None
        area.tag_redraw()
    scene_id=bpy.context.scene.as_pointer() if action else None
    read_id=ops.read_count
    deadline=time.perf_counter()+(30. if action else 5.)
    copy_job=None
    def run():
        global ui
        nonlocal copy_job
        if wait_for_image:
            try:
                pending=wait_for_image()
                if pending is None:return None
                if pending:
                    if time.perf_counter()<deadline:return .02
                    ui=origin
                    _say("Image still loading","Try again shortly.",error=True)
                    return None
            except ReferenceError:
                return None
        if copy_job and copy_job[0].is_alive():
            _request_redraw(origin,origin.anim.now()+motion.WAKE_INTERVAL)
            return .012
        if not copy_job and wait_for_grade and (grade.busy() or ops.reading or (action and ops.rendering())):
            if time.perf_counter()<deadline:return .02
            ui=origin
            _finish_action(origin, action)
            _say("Preview still updating","Try again shortly.",error=True,code=action or "")
            return None
        ui=origin
        deferred=False
        try:
            with bpy.context.temp_override(window=window, area=area, region=region):
                if action and (scene_id!=bpy.context.scene.as_pointer() or read_id!=ops.read_count):
                    _say("Render changed","Try again.",error=True,code=action)
                elif copy_job:
                    _complete_copy(*copy_job[1:])
                else:
                    result=fn()
                    if action=="copy_image" and result is not None:
                        copy_job=result
                        deferred=True
                        return .012
        except (RuntimeError, ReferenceError, OSError) as e:
            _say(str(e).replace("Error: ", "", 1).strip())
        finally:
            if not deferred:_finish_action(origin, action)
            _redraw()
        return None

    bpy.app.timers.register(run, first_interval=.02 if action else 0.0)


def _undo_step():
    _later(lambda: bpy.ops.ed.undo_push(message="CryptoFiner"))


def _feedback(code,message=None,detail=None):
    title, _, icon, _ = notices.EVENTS[code]
    if code == "O09" and detail is None:
        detail = "Some objects matched."
    _say(message or title, detail or "", icon == "error", code)

def _say(text,detail="",error=False,code=""):
    v=ui
    row=(*_notice_copy(text,detail),error,None,code)
    # Keep each result and its icon until its own timer expires. Repeated
    # copies and toggles cannot create an unbounded column of duplicates.
    previous=(m for m in v.feedback if m!=row)
    v.feedback=(row,*previous)[:3]
    def clear():
        if any(m is row for m in v.feedback):
            v.feedback=tuple(m for m in v.feedback if m is not row)
            _redraw()
    if not bpy.app.background:bpy.app.timers.register(clear,first_interval=4.)
    _redraw()

def _selection_image(scene,image,selection):
    from . import output
    rgba=ops._output_display(scene,image)
    h,w=rgba.shape[:2]
    if selection:
        # Mask files are unassociated coverage, not the binary hover owner map.
        owners = ops.owners_of(scene)
        cached = ops.preview_masks if owners is not None else {}
        if not all(name in cached for name, _ in selection):
            ops.masks_written()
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
    if output.active(scene):
        output.composite(rgba,scene.ccb_preview)
    # Blender's byte-backed clipboard image takes straight display RGB.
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
    if os.name!="nt" or not _raw_viewer(scene,image):return None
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
    from . import output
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
            include=output.active(scene)
            job=None if include else _viewer_copy(scene,image,selection)
            if job is not None:return job
            if selection or include:
                temp=_selection_image(scene,image,selection)
                image=temp
            if original!=image:space.image=image
            ok=bpy.ops.image.clipboard_copy.poll() and "FINISHED" in bpy.ops.image.clipboard_copy()
    except (RuntimeError,OSError,ValueError,MemoryError) as exc:error=str(exc)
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
        _feedback("A03","Selection copied",who)
    else:_feedback("A03")

def _save():
    return bpy.ops.crypto_color.save_as("INVOKE_DEFAULT")


def _photoshop():
    if sys.platform=="darwin":
        try:
            if "FINISHED" in bpy.ops.crypto_color.send_graded():
                _say("Sending to Photoshop…","Waiting for Photoshop to reply.")
        except (RuntimeError,OSError) as exc:
            message=str(exc).removeprefix("Error: ").strip()
            if message in notices.MESSAGES:
                _say(message,error=True)
            else:
                _say("Couldn’t Send to Photoshop",message,error=True)
        return
    try:ok="FINISHED" in bpy.ops.crypto_color.send_graded()
    except (RuntimeError,OSError):ok=False
    _feedback("A07" if ok else "A08")

def _add_effect_menu(base,anchor=None):
    ui.layer_base=base
    _menu(("addlayer",)+base,"Add Effect",[("SOLID","Solid Fill"),("GRADIENT","Gradient Fill"),
                                          ("IMAGE","UV Image")],anchor=anchor)


def _notice_action(context,key):
    """Reuse the editor commands. Do not retain operator contexts across frames."""
    scene=context.scene
    action=key[1]
    if action=="retry":
        action=key[2]
    if action=="objects":
        return _act(context,("tab",1))
    if ops.rendering() or ops.reading:
        return
    if action in {"copy_image","save","compare","render_now","passes","match","light_setup"}:
        _act(context,(action,))
    elif action=="add_mesh":
        bpy.ops.wm.call_menu(name="VIEW3D_MT_mesh_add")
    elif action=="browse":
        _act(context,("image",)+key[2:])
    elif action=="camera":
        _later(lambda:bpy.ops.crypto_color.choose_camera("INVOKE_DEFAULT"))
    elif action=="save_as":
        _act(context,("save",))
    elif action=="duplicate":
        _act(context,("tab",0))
        _entry(scene.crypto_color.look,"preset","LOOK",("looks",))
    elif action=="review":
        _act(context,("tab",1))
        ui.reveal="objects"
    elif action=="pick":
        _wheel_open(scene.crypto_color,key,None,adding=True)
    elif action=="read_masks":
        _later(bpy.ops.crypto_color.read_masks)
    elif action=="settings":
        _later(lambda:bpy.ops.screen.userpref_show("INVOKE_DEFAULT",section="SYSTEM"))
    elif action=="refresh":
        _later(lambda:bpy.ops.screen.userpref_show("INVOKE_DEFAULT",section="EXTENSIONS"))
    elif action in {"open_ps","view_ps"}:
        def open_app():
            from . import photoshop
            import subprocess
            if sys.platform=="darwin":
                subprocess.Popen(["/usr/bin/open","-b","com.adobe.Photoshop"])
                return
            targets=photoshop.windows_targets() if os.name=="nt" else []
            path=ops.photoshop_path(bpy.context) or (targets[0][1] if targets else "")
            if os.name=="nt" and os.path.isfile(path) and os.path.basename(path).lower()=="photoshop.exe":
                os.startfile(path)
            else:
                bpy.ops.screen.userpref_show("INVOKE_DEFAULT",section="ADDONS")
        _later(open_app)
    elif action=="uv_render":
        _act(context,("render_now",))
    elif action=="uv_add":
        obj=scene.objects.get(key[2])
        if obj and obj.type=="MESH" and obj.data.is_editable and not obj.data.uv_layers:
            obj.data.uv_layers.new()
            _undo_step()
            _redraw()


def _layer_action(scene, key):
    settings = scene.crypto_color
    base=key[2:]
    owner=_owner(settings,base)
    i=min(max(owner.layer_index,0),len(owner.layers)-1)
    if i<0:return
    action=key[1]
    if action=="rename":
        ui.target=(base+("layer:%d"%i,),"label")
        _entry(owner.layers[i].label or owner.layers[i].paint.title(),"name",ui.target,("selectlayer",)+ui.target[0])
        return
    with props.mute_updates():
        if action=="delete":
            previous=drag_preview.before_delete(scene,owner,i)
            layer=owner.layers[i]
            removed=(base[1] if base[0]=="mask" else -1,i,layer.paint,layer.image.name if layer.image else "")
            owner.layers.remove(i)
            drag_preview.after_delete(scene,owner,previous)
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
    if action=="delete":_close_inspector()
    else:_inspect(settings,base+("layer:%d"%i,))
    ui.stop="color_a"
    grade.request(scene,("delete",removed) if action=="delete" else None)
    _undo_step()


def _select_mask_source(context,value):
    settings=context.scene.crypto_color
    if settings.layer==value:return
    settings.layer=value
    _close_inspector()
    if not getattr(grade.view_layer(context.scene,context.view_layer),PASS_PROPS[value]):
        # Changing the selected matte never changes a user's pass flags.
        _redraw()
    elif ops.has_render(context.scene):_later(bpy.ops.crypto_color.read_masks)
    else:_say("Press F12 to refresh the masks.")


def _toggle_pass(context,kind):
    scene=context.scene
    if ops.rendering() or ops.reading:return
    layer=grade.view_layer(scene,context.view_layer)
    if kind=="uv_pass":
        layer.use_pass_uv=not layer.use_pass_uv
        layer.update_render_passes()
    elif scene.render.engine!="CYCLES":return
    elif kind=="shadow_pass":
        if not scene.crypto_color.light_pass:return
        cycles=layer.cycles
        cycles.use_pass_shadow_catcher=not cycles.use_pass_shadow_catcher
        layer.update_render_passes()
    else:
        settings=scene.crypto_color
        settings.light_pass=not settings.light_pass
    _undo_step()
    _redraw()


def _storage_action(settings,kind):
    if ops.reading or ops.rendering():return
    stamp=(settings.id_data.session_uid,ops.working_root(settings),ops.read_count,ops.working_owner(settings))
    snapshot=ui.storage_snapshot
    if ui.storage_stamp!=stamp or kind=="refresh_storage":
        _scan_storage(ui,stamp)
    elif kind=="confirm_cleanup" and ui.storage_confirm and snapshot:
        _scan_storage(ui,stamp,snapshot[1])
    else:
        ui.storage_confirm=bool(kind=="clear_unused" and snapshot and snapshot[1])
        ui.settings_reveal="storage"
    _redraw()


def _act(context, key):
    """A click finished on `key`."""
    scene = context.scene
    settings = scene.crypto_color
    kind = key[0]
    if kind=="light_solo":return
    item = None
    if settings.index < len(settings.items):
        item = settings.items[settings.index]
    if kind.startswith("selection_"):
        if item is not None and key[1:3]==(settings.layer,item.name):
            _selection_action(context,settings,item,key)
        return
    if kind=="open_settings":
        _open_settings()
        return
    if kind=="close_settings":
        if ui.settings_open:
            _retire_hits(ui.settings_hits)
            ui.settings_box=ui.settings_hits=ui.settings_reveal=None
            ui.settings_open=ui.storage_confirm=False
            ui.closing_settings=True
            ui.anim.visibility("settings",False,motion.INSPECTOR)
        return
    if kind=="settings_fold":
        ui.settings_folded=not ui.settings_folded
        ui.hover=ui.tip=None
        return
    if kind=="advanced":
        if item is not None and key[1:]==(settings.layer,item.name):
            if not ui.advanced:_show_inspector("advanced",ui.closing_advanced)
            ui.closing_advanced=None
            ui.advanced=key[1:]
        return
    if kind=="close_advanced":
        if ui.advanced:
            _retire_hits(ui.advanced_hits)
            ui.closing_advanced=ui.advanced
            ui.advanced=ui.advanced_box=ui.advanced_hits=None
            ui.advanced_folded=False
            ui.anim.visibility("advanced",False,motion.INSPECTOR)
        return
    if kind=="light_list":
        if ui.advanced==key[1:]:
            ui.all_passes=None if ui.all_passes==ui.advanced else ui.advanced
            ui.hover=ui.tip=None
        return
    if kind in {"light_setup","uv_pass","shadow_pass"}:
        _toggle_pass(context,kind)
        return
    if kind in {"light_reset","light_toggle","light_color"}:
        path=("light",*key[1:3])
        target=_owner(settings,path)
        if target is None or ui.advanced!=key[1:3]:return
        if kind=="light_reset":_reset(scene,target,grade.LIGHT_FIELDS)
        elif kind=="light_toggle":
            if _wheel_active(ui) and ui.sheet[0][1:2]==("light_color",):_retire_sheet()
            target.light_enabled=not target.light_enabled
            _undo_step()
        else:_wheel_open(settings,key,(path,"light_color_"+key[3]))
        return
    if kind=="notice_action":
        return _notice_action(context,key)
    if (kind=="bg_enable" or key==("section","background") or (len(key)>1 and key[1]=="bg")) and ui.inspector:
        _close_inspector()
    if kind=="bg_output":
        scene.ccb_preview.include_output=not scene.ccb_preview.include_output
        _redraw()
        return
    if kind=="bg_enable":
        scene.ccb_preview.enabled=not scene.ccb_preview.enabled
        if not scene.ccb_preview.enabled:
            _clear_background_cache()
        _redraw()
        return
    if kind=="bg_type":
        _menu(key,"Type",[(i.identifier,i.name) for i in scene.ccb_preview.bl_rna.properties["paint"].enum_items],scene.ccb_preview.paint)
        return
    if kind=="channel":
        _menu(key,"Channel",[(q,q) for q in ("RGB","Red","Green","Blue")],ui.channel)
        return
    if kind=="level":
        path=key[1:-1] or ("picture",)
        val=getattr(_owner(settings,path),key[-1])
        _entry(_level_text(key[-1], val),"level",(path,key[-1]),key)
        return
    if kind=="area_px":
        _entry(str(settings.min_pixels),"pixels",(("picture",),"min_pixels"),key)
        return
    if kind=="open_dir":
        _later(bpy.ops.crypto_color.open_folder)
        return
    if kind in {"dir_text","browse_dir"}:
        if not ops.rendering() and not ops.reading:
            _later(lambda:bpy.ops.crypto_color.browse_output("INVOKE_DEFAULT"))
        return
    if kind in {"compare_magnet","show_tooltips","reduce_motion"}:
        _set_preference(context,kind,not getattr(_preferences(context),kind))
        return
    if kind=="mask_size":
        selected=settings.min_pixels if settings.min_pixels in MASK_SIZES and not ui.custom_mask_size else None
        _menu(key,"Minimum Mask Size",[*MASK_SIZES.items(),(None,"Custom")],selected)
        return
    if kind=="history_count":
        _menu(key,"Keep Previous Renders",[(n,str(n)) for n in range(3)],settings.previous_count)
        return
    if kind=="storage_location":
        default=settings.bl_rna.properties["out_dir"].default
        label="Project Folder" if bpy.data.filepath else "Temporary"
        _menu(key,"Working Files",[("project",label),("custom","Custom…")],
              "project" if ops.working_path(settings)==default else "custom")
        return
    if kind=="open_working":
        _later(bpy.ops.crypto_color.open_working_folder)
        return
    if kind in {"refresh_storage","clear_unused","cancel_cleanup","confirm_cleanup"}:
        _storage_action(settings,kind)
        return
    if kind=="filter_masks":
        _open_settings()
        _set_section_open("render_passes",True)
        return
    if kind=="interface_scale":
        _menu(key,"Interface Scale",[(v,f"{v}%") for v in SCALE_OPTIONS],_scale_percent(context))
        return
    if kind=="animation_speed":
        _menu(key,"Animation Speed",SPEED_OPTIONS,_preferences(context).animation_speed)
        return
    if kind=="matte_type":
        _menu(key,"Mask Source",[(e.identifier,e.name) for e in settings.bl_rna.properties["layer"].enum_items],settings.layer)
        return
    if kind=="resetall":
        _factory_reset(scene)
        _undo_step()
        _feedback("G13")
        return
    if kind=="clearstack":
        owner=_owner(settings,key[1:])
        _close_inspector()
        # Reuse the incremental deletion path. Remove from the tail so no
        # surviving node needs renaming. Never sync a half-cleared stack.
        index=key[2] if key[1]=="mask" else -1
        removed=tuple((index,i,g.paint,g.image.name if g.image else "")
                      for i,g in reversed(list(enumerate(owner.layers))))
        with props.mute_updates():
            owner.layers.clear()
            owner.layer_index=0
            owner.stack_mode="PASS"
            owner.stack_opacity=100
            for slot in ("grad1","grad2"):owner.property_unset(slot)
            if key[1]=="mask":
                owner.fill=0
                owner.recipe=""
        grade.request(scene,("delete",*removed) if removed else None)
        _undo_step()
        return
    if kind=="advanced_fold":
        if _wheel_active(ui) and ui.sheet[0][1:2]==("light_color",):_retire_sheet()
        ui.advanced_folded=not ui.advanced_folded
        ui.hover=ui.tip=None
        return
    if kind=="side_fold":
        ui.side_folded=not getattr(ui,"side_folded",False)
        return
    if kind.startswith("wheel_") and _wheel_active(ui):
        return _wheel_action(scene, key)
    if kind=="dismiss":
        _retire_sheet()
        return
    if kind=="confirm_preset":
        from . import presets
        if not _preset_confirmation(ui):return
        group,name,value,_=ui.preset_confirm
        _cancel_preset_confirmation()
        try:presets.remove_preset(group,name,value)
        except (ValueError,OSError) as exc:
            _say("Cannot delete preset",str(exc),error=True)
            return
        if group=="LOOK":
            if settings.look==name:settings.look=""
        else:
            for owner in settings.items:
                if owner.recipe==name:owner.recipe=""
        menu,title,items,selected,anchor=ui.sheet
        ui.sheet=(menu,title,[row for row in items if row[0]!=name],"" if selected==name else selected,anchor)
        _clear_sheet_hits()
        _say("Preset deleted",name)
        return
    if kind=="delete_preset":
        from . import presets
        if not ui.sheet or ui.sheet[0]!=(key[1],) or (key[2],key[2]) not in ui.sheet[2]:return
        group="LOOK" if key[1]=="looks" else "RECIPE"
        name=key[2]
        anchor=next((h[1:5] for h in ui.hits if h[0]==key),None)
        if not anchor:return
        try:expected=presets.deletion_target(group,name)
        except (ValueError,OSError) as exc:
            _say("Cannot delete preset",str(exc),error=True)
            return
        ui.preset_confirm=(group,name,expected,anchor)
        ui.anim.visibility("preset_confirm",True,motion.MENU,opening=motion.menu_open_preset(122.),restart=True)
        return
    if kind=="option":
        if ui.sheet:_dispatch(context,key[1])
        return
    if kind=="close_inspector":
        _close_inspector()
        return
    if kind=="tab" and not ui.folded and ui.tab==("picture","mask","layers")[key[1]]:return
    if kind in {"tab","resetmask"}:
        _close_inspector()
    if kind in {"layerop","addlayer","scope","tab"}:
        ui.image_move=None
    if kind in {"stoprow","stopcolor","stophex","stopdel"}:
        ui.edit=key[1:-1]
        ui.stop=key[-1]
        if kind=="stopcolor":
            _wheel_open(settings,key,_point(ui.edit,ui.stop)[:2])
        elif kind=="stophex":
            path,prop,_=_point(ui.edit,ui.stop)
            _entry(_hex(getattr(_owner(settings,path),prop)),"hex",(path,prop),key)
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
            with props.mute_updates():
                g.image_x,g.image_y,g.image_scale,g.image_rotation=0.,0.,100.,0.
            grade.request(scene)
            _undo_step()
    elif kind in {"choice","inspector_choice"}:
        ui.target=(key[2:],key[1])
        owner=_owner(settings,key[2:])
        if owner:
            prop=owner.bl_rna.properties[key[1]]
            _menu(key,prop.name,_choices(prop),getattr(owner,key[1]))
    elif kind=="solidpick":
        _wheel_open(settings,key,(key[1:],"color_a"))
    elif kind=="image":
        _open_image_picker(settings,key)
    elif kind=="enableuv":
        if ops.enable_required(context,uv=True):_redraw()
    elif kind=="addlayer":
        _add_effect_menu(key[1:])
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
        _layer_action(scene, key)
    elif kind == "fold":
        ui.folded = not ui.folded
        ui.anim.track("main_fold",float(ui.folded),motion.INSPECTOR_OPEN)
    elif kind == "tab":
        if ui.folded:ui.anim.track("main_fold",0.,motion.INSPECTOR_OPEN)
        ui.folded=False
        ui.reveal=None
        ui.tab,ui.scroll=("picture","mask","layers")[key[1]],0.0
        ui.image_move=None
        if ui.tab=="layers":
            ui.edit=None
        elif ui.tab=="mask" and item and item.fill_type=="GRADIENT":
            ui.edit=("mask",settings.index,"ramp")
    elif kind == "section":
        _set_section_open(key[1],not ui.open.get(key[1],False))
        if context.area:context.area.tag_redraw()
    elif kind == "reset":
        return _reset_section(context, key[1], item)
    elif kind == "clip":
        _toggle_clip(scene)
    elif kind in {"glare","vignette_enabled"}:
        # Reuse the full frame across the switch and the first slider grab.
        # A cold switch must never allocate a new full-resolution replay here.
        drag_preview.begin(context,ui,None,("picture",),adjustment=kind,ready_only=True)
        if ui.drag_preview:
            with props.mute_updates():
                setattr(settings,kind,not getattr(settings,kind))
            if drag_preview.adjust(scene,ui):
                drag_preview.finish(scene,ui)
            else:
                ui.drag_preview=None
                grade.request(scene)
        else:
            setattr(settings,kind,not getattr(settings,kind))
        _undo_step()
    elif kind=="glarepick":
        _wheel_open(settings,key,(("picture",),"glare_tint"))
    elif kind == "resetmask" and item:
        _reset_mask(scene, item)
        ui.clear_selection=True
    elif kind == "pipette":
        if ui.pick is not None:
            _stop_pick()
        else:
            target = (("mask", settings.index), "color")
            if len(key) > 1:
                target = _palette_target(settings,key[1:])[:2]
            _activate_pick(scene,target)
    elif kind=="object_tool":
        index=key[1]
        if not 0<=index<len(settings.items):return
        item=settings.items[index]
        top=next((i for i in reversed(range(len(item.layers))) if item.layers[i].enabled),None)
        if top is None:return
        ui.no_active=False
        item.layer_index=top
        _select_mask(settings,index,resume=True)
    elif kind in ("mask", "pick"):
        ui.no_active=False
        if kind=="pick" and not settings.items[key[1]].layers:
            x,y=ui.mouse
            token=(ops.mask_map_version,key[1],settings.items[key[1]].name)
            last,at,lx,ly=getattr(ui,"canvas_click",(None,0.,0,0))
            now=time.monotonic()
            ui.canvas_click=None,0.,0,0
            if math.dist(ui.press_at_xy,(x,y))<10*ui.overlay_scale:
                if last==token and now-at<.36 and math.hypot(x-lx,y-ly)<10*ui.overlay_scale:
                    _add_effect_menu(("mask",key[1]),(x,y,0.,0.))
                    return
                ui.canvas_click=token,now,x,y
        _select_mask(settings,key[1],resume=kind=="pick")
    elif kind=="mark_all" and settings.items:
        _commit_marks(settings,range(len(settings.items)),_mark_state(settings.items) is not True,0)
    elif kind == "eye":
        settings.items[key[1]].enabled = not settings.items[key[1]].enabled
        _undo_step()
    elif kind in {"number","slider_number"}:
        ui.target, ui.number = (key[1:-1], key[-1]), ui.press_data
        _number_entry(settings,key)
    elif kind == "gswap":
        gradient = _owner(settings, key[1:])
        if not hasattr(ui,"swap_turns"):ui.swap_turns={}
        turn=(ui.region,"swap_turn",key[1:])
        prev=ui.swap_turns.get(key[1:],0.)
        _ease(turn,prev,.25)
        ui.swap_turns[key[1:]]=prev+1.
        _ease(turn,prev+1.,.25)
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
        path=key[1:-1]
        place, color, _alpha = _palette_target(settings,path)
        owner=_owner(settings,place)
        setattr(owner,color,_colors(settings)[key[-1]])
        palette=settings.id_data.ccb_palette
        if palette.custom and palette.colors[key[-1]].alpha>=0:
            setattr(owner,_alpha,palette.colors[key[-1]].alpha)
        if _wheel_active(ui):
            fill=_owner(settings,path)
            trigger=("solidpick",*path) if fill.paint=="SOLID" else ("stopcolor",*path,_chosen(fill))
            _wheel_open(settings,trigger,(place,color),refresh=True)
        _undo_step()
    elif kind == "gpick":
        path,prop,_=_palette_target(settings,key[1:])
        _wheel_open(settings,key,(path,prop),adding=True)
    elif kind in {"looks","recipes"}:
        from . import presets
        preset="LOOK" if kind=="looks" else "RECIPE"
        names=presets.names(preset)
        selected=settings.look if kind=="looks" else (item.recipe if item else "")
        _menu(key,"Look" if kind=="looks" else "Object preset",[(n,n) for n in names]+[(0,"Save as…"),(1,"Open folder")],selected)
    elif kind == "tophotoshop":
        _later(_photoshop,wait_for_grade=True,action=kind)
    elif kind == "view":
        _menu(key,"View transform",[(e.identifier,e.name) for e in settings.bl_rna.properties["grade_view"].enum_items],settings.grade_view)
    elif kind == "compare":
        if ui.wipe is not None or (ops.preview_source is not None and ops.owners_of(scene) is not None):
            _toggle_wipe(scene)
        else:
            _later(lambda:_toggle_wipe(scene),action=kind)
    elif kind == "save":
        _later(_save,wait_for_grade=True,action=kind)
    elif kind=="copy_adj" and item:
        ui.adjustments=_adjustments(item)
        _say("Adjustments copied",item.name)
    elif kind=="paste_adj" and item and getattr(ui,"adjustments",None):
        targets=_marked(settings) or [item]
        _apply_adjustments(scene,targets,ui.adjustments)
        _undo_step()
        _say("Adjustments pasted",targets[0].name if len(targets)==1 else str(len(targets))+" objects")
    elif kind == "match":
        def match():
            count=ops.match_rules(settings)
            ui.unmatched=set(ops.last_unmatched) if settings.rules else {it.name for it in settings.items}
            _feedback("O08" if count==len(settings.items) else "O09" if count else "O10",
                      detail="%d of %d objects matched."%(count,len(settings.items)) if count else "No matching objects.")
            if count:_undo_step()
        _later(match)
    elif kind == "render_now":
        def render():
            if bpy.context.scene==scene and not ops.rendering() and not ops.reading:
                if ops.missing_passes(bpy.context):
                    _say("Missing render passes","Enable them before rendering.")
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
        include_uv="UV" in ops.missing_passes(context,offer_uv=True)
        def enable():
            if bpy.context.scene==scene:
                # The settings alone say nothing about the current EXR.
                # _notices reads pass_status on the next frame.
                bpy.ops.crypto_color.enable_passes(include_uv=include_uv)
                _redraw()
        _later(enable)


def _display(prop,value):
    return round((value-1)*100,4) if prop in {"saturation","g_saturation"} else value

def _stored(prop,value):
    return 1+value/100 if prop in {"saturation","g_saturation"} else value

def _batch_adjust(settings,changes):
    # Apply one RNA transaction per pointer event. Let the compositor coalesce
    # consecutive updates rather than scheduling a render per object.
    changed=False
    with props.mute_updates():
        for obj,prop,value in changes:
            if abs(getattr(obj,prop)-value)>1.e-7:
                setattr(obj,prop,value)
                changed=True
    if changed and not props.muted and not drag_preview.adjust(settings.id_data,ui):grade.request(settings.id_data)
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


def _press_slider(context,settings,key,x):
    tx,tw,low,high,_=ui.press_data
    d=_axis(_owner(settings,key[1:-1]),key[-1],low,high)
    ui.press_value=_get_slider(settings,key)
    ui.original_values={it.name:getattr(it,key[-1]) for it in _targets(settings,key)}
    ui.press_at,ui.press_moved=x,False
    ui.slider_grab=None
    ui.slider_t=_unit(ui.press_value,low,high,d)
    start=min(1.,max(0.,ui.slider_t))
    track=(ui.region,"slider_track",key)
    item=ui.anim.controls.get(track)
    if item and item[1].target==start:
        # Catch the last painted thumb, even between two animation frames.
        shown=min(1.,max(0.,item[1].x))
        if abs(x-(tx+tw*shown))<=8*context.preferences.system.ui_scale:
            ui.slider_t=ui.slider_grab=shown
            ui.anim.snap(track,shown)
            return
    else:
        ui.anim.snap(track,start)
    _click_slider(context,settings,key)
    ui.slider_t=_unit(_get_slider(settings,key),low,high,d)
    _ease(track,min(1.,max(0.,ui.slider_t)))


def _drag_slider(settings,key,x,fine):
    _tx, tw, low, high, fmt = ui.press_data
    previous=ui.mouse[0] if ui.press_moved else ui.press_at
    if not ui.press_moved and abs(x-ui.press_at)>2:
        ui.press_moved=True
        ui.slider_grab=None
        ui.anim.discard((ui.region,"slider_track",key))
    if ui.press_moved:
        # Past the end the handle waits for the mouse to come back to it.
        d=_axis(_owner(settings,key[1:-1]),key[-1],low,high)
        ui.slider_t+=(x-previous)/tw*(FINE if fine else 1.)
        ui.gesture.resist((ui.slider_t-min(1.,max(0.,ui.slider_t)))*tw)
        ui.gesture.edge_x=max(-1.,min(1.,2*ui.slider_t-1))
        value=_ununit(ui.slider_t,low,high,d,fine,dragging=True)
        # A typed value may lie past the track, it doesn't jump back at the first move.
        low, high = min(low, ui.press_value), max(high, ui.press_value)
        _set_slider(settings, key, min(max(_snap(value, fmt), low), high))


def _release_slider(settings,key,cancel):
    track=(ui.region,"slider_track",key)
    if ui.slider_grab is not None:
        _,_,low,high,_=ui.press_data
        d=_axis(_owner(settings,key[1:-1]),key[-1],low,high)
        _ease(track,min(1.,max(0.,_unit(ui.press_value,low,high,d))))
        ui.slider_grab=None
    if cancel:
        ui.anim.discard(track)
        old=getattr(ui,"original_values",{})
        if old:_batch_adjust(settings,((it,key[-1],old[it.name]) for it in settings.items if it.name in old))
        else:_set_slider(settings,key,ui.press_value)
    else:
        old=getattr(ui,"original_values",{})
        if _get_slider(settings,key)!=ui.press_value or any(
                it.name in old and getattr(it,key[-1])!=old[it.name] for it in settings.items):
            _undo_step()
    ui.original_values={}


def _click_slider(context, settings, key):
    """A click without a drag puts the slider there, unless it was on the handle itself."""
    tx, tw, low, high, fmt = ui.press_data
    d=_axis(_owner(settings,key[1:-1]),key[-1],low,high)
    now=_unit(_get_slider(settings,key),low,high,d)
    if (len(key)==4 and key[1]=="mask" and _mixed(settings,key[-1])) or abs(ui.press_at - (tx + tw * min(max(now, 0.0), 1.0))) > 8 * context.preferences.system.ui_scale:
        place = min(max((ui.press_at - tx) / tw, 0.0), 1.0)
        _set_slider(settings, key, _snap(_ununit(place,low,high,d),fmt))


def _scrub_number(key):
    return key[0] in {"number","slider_number"} and key[-1] in {
        "alpha","alpha_a","alpha_b","pos_a","pos_b","position"}


def _begin_panel_edit(context, key):
    # A default or legacy scene may have no compositor yet. Drawing the
    # editor must never change scene data or touch a running render.
    if not key or key[0] in WINDOW_DRAGS or key[0] in {"advanced_fold","side_fold","wheel_fold","settings_fold","open_settings","close_settings","filter_masks","fold","passes","install_update","dismiss_version","render_now","notice_action","section",
                              "open_dir","tophotoshop","copy_image","save","compare","selection_show","light_solo"}:
        return True
    scene=context.scene
    if grade.is_on(scene):
        return True
    if ops.rendering() or not scene.is_editable:
        return False
    grade.enter(scene)
    ops.read_if_missing(scene)
    return True


def _key_slider(key):
    if key[0]=="amount":return ("slider",)+key[1:]+("opacity",)
    if key[0]=="level":return ("slider",)+(key[1:-1] or ("picture",))+(key[-1],)
    return ("slider",)+key[1:]


def _key_limits(key,data):
    if key[0]=="slider":
        low,high,fmt=data[2:]
        return low,high,2 if key[-1] in {"exposure","g_exposure"} else _digits(fmt)
    if key[0]=="level":
        return (.1,5.,2) if key[-1]=="level_middle" else (0.,255.,0)
    return 0.,100.,1 if key[0]=="amount" else _digits(data[1])


def _nudge_value(prop,value,limits,direction,fine,coarse):
    low,high,digits=limits
    step={"exposure":.1,"gamma":.05,"level_middle":.05,"offset":.01,"curve_field":.01,
          "hue":.01,"feather":.1,"glare_threshold":.01}.get(prop.removeprefix("g_"),1.)
    quantum=10**-digits
    if fine:step=max(quantum,round(step*.1/quantum)*quantum)
    elif coarse:step*=10
    # Typed values may exceed soft limits. Walk back without jumping to the rail.
    bounded=max(min(low,value),min(max(high,value),round(value+direction*step,digits)))
    return bounded or 0.


def _focused_slider(context):
    key=ui.slider_focus
    if (not key or ui.press or ui.entry or ui.sheet or ui.pick is not None
            or not _panel_ready(context) or ops.rendering() or not context.scene.is_editable
            or not CCB_GGT_panel.poll(context) or not context.space_data.show_gizmo):
        return None
    hit=next((h for h in reversed(ui.hits) if h[0]==key),None)
    if not hit:return None
    target=_key_slider(key)
    owner=_owner(context.scene.crypto_color,target[1:-1])
    if owner is None or ui.slider_owner!=(context.scene.session_uid,owner.as_pointer(),ops.mask_map_version):
        return None
    if key[0]=="amount" and not owner.enabled:return None
    return key,target,hit[-1]


class CCB_OT_slider_key(bpy.types.Operator):
    """Only capture the held arrow. Idle focus needs no modal handler or timer."""
    bl_idname="crypto_color.slider_key"
    bl_label="Adjust focused slider"
    bl_options={"INTERNAL"}

    @classmethod
    def poll(cls,context):
        return bool(context.region and context.region.type=="WINDOW" and context.area
                    and context.area.type=="IMAGE_EDITOR" and
                    getattr(_views.get(context.region.as_pointer()),"slider_focus",None))

    def invoke(self,context,event):
        _here(context)
        focus=_focused_slider(context)
        if not focus or event.type in {"LEFTMOUSE","RIGHTMOUSE","ESC"}:
            ui.slider_focus=None
            context.area.tag_redraw()
            return {"FINISHED"} if focus and event.type=="ESC" else {"PASS_THROUGH"}
        key,target,data=focus
        settings=context.scene.crypto_color
        if event.type in {"RET","NUMPAD_ENTER"}:
            ui.slider_focus=None
            if key[0]=="level":_act(context,key)
            else:
                number=("slider_number",)+key[1:] if key[0]=="slider" else key
                ui.target=target[1:-1],target[-1]
                ui.number=("", "%%.%df"%_key_limits(key,data)[2])
                _number_entry(settings,number)
            return {"FINISHED"}
        self.view=ui
        self.key=key
        self.arrow=event.type
        self.changed=False
        self.scene_id=context.scene.session_uid
        self.step(context,event,focus)
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def step(self,context,event,focus):
        key,target,data=focus
        settings=context.scene.crypto_color
        direction=1 if self.arrow=="RIGHT_ARROW" else -1
        factor=2.55 if key[0]=="level" and key[-1]!="level_middle" else 1.
        old=_get_slider(settings,target)*factor
        new=_nudge_value(target[-1],old,_key_limits(key,data),direction,event.shift,_control_modifier(event))
        changed=abs(new-old)>1.e-5 or (len(target)==4 and target[1]=="mask" and _mixed(settings,target[-1]))
        if changed:
            if not self.changed:
                _begin_fill_control(context,settings,key)
                self.changed=True
            _set_slider(settings,target,new/factor)
        if changed or not event.is_repeat:
            _kick_bubble(("nudge",key),direction*(35. if changed else 60.))
            context.area.tag_redraw()

    def finish(self,context):
        if self.changed and context.scene.session_uid==self.scene_id:
            state=getattr(self.view,"drag_preview",None)
            if state and state.get("control") and "released" not in state:
                drag_preview.finish(context.scene,self.view)
            bpy.ops.ed.undo_push(message="CryptoFiner slider")
        self.changed=False

    def cancel(self,context):
        self.finish(context)

    def modal(self,context,event):
        if sys.platform == "darwin" and event.type.endswith("_ARROW") and event.ctrl:
            self.finish(context)
            return {"FINISHED","PASS_THROUGH"}
        if event.type==self.arrow and event.value=="RELEASE":
            self.finish(context)
            return {"FINISHED"}
        if event.type in {"WINDOW_DEACTIVATE","LEFTMOUSE","RIGHTMOUSE","ESC"}:
            self.finish(context)
            self.view.slider_focus=None
            if context.area:context.area.tag_redraw()
            return {"FINISHED"} if event.type=="ESC" else {"FINISHED","PASS_THROUGH"}
        if event.type in {"LEFT_ARROW","RIGHT_ARROW"} and event.value=="PRESS":
            if event.type!=self.arrow:
                self.finish(context)
                return {"FINISHED","PASS_THROUGH"}
            if context.region and context.region.as_pointer()==self.view.region:
                _here(context)
                focus=_focused_slider(context)
                if focus and focus[0]==self.key and not event.alt and not _reserved_arrow(event):
                    self.step(context,event,focus)
                    return {"RUNNING_MODAL"}
            self.finish(context)
            return {"FINISHED","PASS_THROUGH"}
        if (event.value=="PRESS" and event.type not in {"LEFT_SHIFT","RIGHT_SHIFT","LEFT_CTRL","RIGHT_CTRL"}
                and not (sys.platform=="darwin" and event.type=="OSKEY")):
            self.finish(context)
            return {"FINISHED","PASS_THROUGH"}
        return {"PASS_THROUGH"}


class CCB_GT_panel(bpy.types.Gizmo):
    bl_idname = "CCB_GT_panel"

    def draw(self, context):
        # test_select only runs inside the region. When the mouse leaves it Blender
        # takes the highlight off and redraws, and this is how the panel learns.
        view=_views.get(context.region.as_pointer())
        if view and not self.is_highlight and not view.press and not view.entry and time.perf_counter()>getattr(view,"keep_hover",0.):
            view.over = view.hover = None
        draw(context)

    def test_select(self, context, location):
        _here(context)
        if not _panel_ready(context):return -1
        x, y = location
        if ui.pointer!=(x,y):ui.image_cursor=None
        if (ui.wipe is not None and ui.pointer!=(x,y) and
                (_inside(ui.wipe_zone,x,y) or _inside(ui.wipe_zone,*ui.pointer))):
            context.area.tag_redraw()
        ui.pointer=(x,y)
        if ui.pick is not None and not _in_panel(x, y):
            if ui.pick["at"]!=(x,y):
                ui.pick["at"] = (x, y)
                context.area.tag_redraw()
            ui.over = ui.hover = None
            return 0
        key, data = _find(x, y)
        if ui.image_cursor is not None and ui.sheet:key=("option",ui.image_cursor)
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
        # A graph spans many pointer positions under a single hit key. Only
        # offer help at rest, and retire it as soon as the user starts aiming.
        moved_on_graph=(key==ui.hover==("graph",) and not ui.press and
                        math.dist(ui.pointer,ui.graph_rest)>3*ui.overlay_scale)
        if key != ui.hover or moved_on_graph:
            ui.hover = key
            if key==("graph",):ui.graph_rest=ui.pointer
            tip=_control_tip(key,context.scene.crypto_color) if not ui.press and _preferences(context).show_tooltips else None
            waiting=getattr(ui,"tip_due",None) is not None
            ui.tip=(key,tip) if tip else None
            ui.tip_due=time.perf_counter()+motion.TIP_DELAY if tip else None
            if tip:_schedule(_tip_tick,motion.TIP_DELAY)
            if not (moved_on_graph and waiting):context.area.tag_redraw()
        elif key and key[0]=="wheel" and not ui.press:
            # The entire pad shares the grip key. Wake the spring only when
            # the pointer crosses the resting grip bounds used by _grip_box.
            _,_,_,px,py,radius,_=data
            over=abs(x-px)<=radius and abs(y-py)<=radius
            if over!=(key in ui.anim.hovered):
                context.area.tag_redraw()
        if key or _in_panel(x,y) or over is not None:_focus_preview(ui)
        return 0 if _in_panel(x, y) or key or over is not None or _has_auxiliary_tool() or ui.slider_focus else -1

    def invoke(self, context, event):
        _here(context)
        if not _panel_ready(context):return {"PASS_THROUGH"}
        _focus_preview(ui)
        had_focus=ui.slider_focus is not None
        ui.slider_focus=None
        settings = context.scene.crypto_color
        x, y = event.mouse_region_x, event.mouse_region_y
        if ui.pick or ui.sheet or _in_panel(x,y):
            ui.canvas_click=None,0.,0,0
        if ui.pick is not None and not _in_panel(x, y):
            if not _take_pick(context, x, y):
                ui.pick["at"]=(x,y)
            ui.press = None
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}
        if ui.pick is not None and (_find(x,y)[0] or ("",))[0] not in {"pipette","wheel_pick","selection_pick"}:
            _stop_pick()
        if _wheel_active(ui) and ui.sheet[3]["options"] and _find(x,y)[0] not in {
                ("fold",),("wheel_mode",),("wheel_type","RGB"),("wheel_type","HSV"),("wheel_type","HSL")}:
            ui.sheet[3]["options"]=False
            context.area.tag_redraw()
            if _inside(ui.sheet_box,x,y):
                ui.press=None
                return {"RUNNING_MODAL"}
        if _preset_confirmation(ui) and _find(x,y)[0]!=("confirm_preset",):
            _cancel_preset_confirmation()
            ui.press=None
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}
        if ui.sheet and not _inside(ui.sheet_box,x,y) and _find(x,y)[0]!=("fold",):
            if _wheel_active(ui):
                hit=_find(x,y)[0]
                if not hit or hit[0] not in {
                        *WINDOW_DRAGS,"advanced_fold","side_fold","settings_fold","pipette",
                        "light_color","selection_color","selection_swatch","glarepick","solidpick",
                        "stopcolor","gcolor","gpick","gpoint","hstart","hend","hstop"}:
                    _retire_sheet()
                    ui.press=None
                    ui.stop_click=None,0,0,0
                    context.area.tag_redraw()
                    # Let the same press start the underlying gesture.
                    if hit==("outside_sheet",) and _mask_at(context,x,y) is None:
                        _dismiss_empty_tool(context,x,y)
                        return {"RUNNING_MODAL"}
            else:
                _retire_sheet()
                ui.press=None
                if (not _in_panel(x,y) and _find(x,y)[0] is None
                        and _mask_at(context,x,y) is None):
                    _dismiss_empty_tool(context,x,y)
                context.area.tag_redraw()
                return {"RUNNING_MODAL"}
        key, data = _find(x, y)
        if key is None and not _in_panel(x, y):
            over = _mask_at(context, x, y)
            key = ("pick", over) if over is not None else None
            if had_focus and key is None and not _has_auxiliary_tool():
                context.area.tag_redraw()
                return {"PASS_THROUGH"}
            if key is None and _has_auxiliary_tool():
                _dismiss_empty_tool(context,x,y)
                ui.press=None
                context.area.tag_redraw()
                return {"RUNNING_MODAL"}
        if key and key[0] in ("uvscale","uvrotate","uvdrag"):
            if (not ui.uv_hit or data is not ui.uv_hit[0] or ops.rendering()
                    or ui.uv_hit[-1]!=ops.mask_map_version or _uv_frame(context,settings,key[1:]) is None):
                return {"CANCELLED"}
        if not _begin_panel_edit(context,key):
            return {"CANCELLED"}
        ui.drop_at=None
        ui.press_version = ops.mask_map_version
        ui.press, ui.press_data, ui.mouse = key, data, (x, y)
        ui.pass_gesture=None
        if key and key[0]=="light_solo":
            ui.pass_gesture=_PassGesture(ui,context.scene,key)
            _schedule(_pass_hold_tick,motion.HOLD_DELAY)
        if key and key[0]=="selection_show":ui.mask_pressed_at=time.perf_counter()
        if key and key[0]=="wheel":
            ui.pointer=ui.mouse
            ui.hover=key
        ui.reset_latch=({h[0] for h in ui.hits if h[0][0] in {"reset","light_reset"}}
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
            _kick_bubble(key,motion.SWITCH_GRAB_KICK,preset=motion.SWITCH_IMPULSE)
        if key and (key[0] in {"gpoint","hstart","hend","hstop","gcolor","gpick","stopcolor","stoprow","amount",
                               "selection_swatch","light_color"}
                    or _scrub_number(key)):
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
            if key[0] in WINDOW_DRAGS:ui.gesture.key=None
            ui.gesture.grab(key,x,y,ui.overlay_scale,ui.hits)
        if key and key[0] in ("gpoint","hstop","hstart","hend"):
            path=key[1:-1] if key[0]=="gpoint" else ui.edit
            which={"hstart":"color_a","hend":"color_b"}.get(key[0],key[-1])
            token=(path,which)
            last,at,lx,ly=getattr(ui,"stop_click",(None,0,0,0))
            now=time.monotonic()
            ui.stop_click=(token,now,x,y)
            if _wheel_active(ui):
                _wheel_open(settings,key,_point(path,which)[:2])
            elif token==last and now-at<0.36 and abs(x-lx)+abs(y-ly)<10:
                ui.stop_click=(None,0,0,0)
                ui.press=None
                ui.stop=which
                _wheel_open(settings,key,_point(path,which)[:2])
                return {"RUNNING_MODAL"}
        if key==("graph",):
            remove=_control_modifier(event) or event.alt
            if not remove:_curve_begin_preview(context,data[5] if len(data)>5 else None)
            if not _change_curve(context.scene,data,x,y,True,remove):ui.press=None
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}
        # Separate hover identities still address the same preview property.
        control=("number",)+key[1:] if key and key[0]=="slider_number" else key
        if key and key[0]=="number" and key[-1]=="position":
            # Intermediate stops are children of the fill, unlike its endpoints.
            path=key[1:-3]
            _begin_drag_preview(context,settings,_owner(settings,path),path)
        else:_begin_fill_control(context,settings,control)
        if key and key[0] in WINDOW_DRAGS:
            ui.press_value=_window_position(key)
            if not hasattr(ui,"window_flights"):ui.window_flights={}
            if ui.window_flights.pop(key,None) is not None:_place_window(key,*data)
            ui.window_samples=[(ui.anim.now(),data[0],data[1])]
        elif key and key[0] in {"wheel","wheel_channel"} and _wheel_active(ui):
            state=ui.sheet[3]
            ui.press_value=(state["rgb"],state["hsv"],state["alpha"])
            ui.press_moved=False
            if key[0]=="wheel_channel":
                ui.channel_start=state["alpha"]/100 if key[1]==3 else _wheel_channels(state)[key[1]]
            if state["target"]:
                path=state["target"][0]
                _begin_fill_control(context,settings,("sv",)+(path[:-2] if path[-2:-1]==("stop",) else path))
            _kick_bubble(key,42.)
            if key[0]=="wheel":
                cx,cy,r,px,py,radius,offset=data
                if math.hypot(x-px,y-py)<=radius:
                    # Grabbing the rim must not change the selected color.
                    ui.press_data=(x-offset[0],y-offset[1],r)
                else:
                    ui.press_data=(cx,cy,r)
                    _wheel_move(settings,key,x,y)
        elif key and key[0] in ("uvscale","uvrotate","uvdrag"):
            g=_owner(settings,key[1:])
            ui.press_moved=False
            ui.uv_layer=g.as_pointer()
            ui.press_value=(g.image_x,g.image_y) if key[0]=="uvdrag" else (g.image_scale,g.image_rotation)
        elif key and key[0]=="curve_field":
            _curve_press(context.scene,key)
        elif key and (key[0]=="level" or _scrub_number(key)):
            ui.scrub_owner=key[1:-1] or ("picture",)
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
            _press_slider(context,settings,key,x)
        context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def modal(self, context, event, tweak):
        _here(context)
        if ui.size_hidden:
            if ui.pass_gesture:ui.press=ui.pass_gesture=ui.solo_status=None
            return {"CANCELLED"}
        settings = context.scene.crypto_color
        x, y = event.mouse_region_x, event.mouse_region_y
        key = ui.press
        if key and key[0] in {"light_solo","selection_show"} and event.type in {"ESC","WINDOW_DEACTIVATE","RIGHTMOUSE"}:
            ui.press=ui.pass_gesture=ui.solo_status=None
            context.area.tag_redraw()
            return {"CANCELLED"}
        if key and key[0]=="light_solo":
            if ui.pass_gesture and event.type in {"MOUSEMOVE","INBETWEEN_MOUSEMOVE"}:
                ui.pass_gesture.move(ui,y)
            ui.mouse=(x,y)
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}
        if key and key[0] in DRAG_KEYS and getattr(ui,"gesture",None) and (x,y)!=ui.mouse:
            ui.gesture.sample(key,x,y)
        if key and key[0]=="graph":
            x0,y0,w,h=ui.press_data[:4]
            ui.gesture.resist(x-max(x0,min(x0+w,x)),y-max(y0,min(y0+h,y)))
        if ui.row_drag:
            if ui.press_version==ops.mask_map_version and not ops.rendering():
                ui.row_drag.move(settings,y)
        elif key==("graph",):
            if event.type in {"MOUSEMOVE","INBETWEEN_MOUSEMOVE"}:
                _change_curve(context.scene,ui.press_data,x,y)
        elif key and key[0] in SWITCH_KEYS and getattr(ui,"switch_drag",None):
            original,_,moved=ui.switch_drag
            dx=x-ui.press_at_xy[0]
            moved=moved or abs(dx)>motion.SWITCH_DRAG_THRESHOLD*ui.overlay_scale
            travel=ui.press_data[1]
            position=_switch_position(original,dx,travel)
            ui.switch_drag=(original,position,moved)
            ui.gesture.resist((original-position)*travel+dx)
            ui.gesture.edge_x=2*position-1
        elif key and key[0] in WINDOW_DRAGS:
            left,bottom,w,h,u=ui.press_data
            tx,ty=_window_bounds(context.region,u,left+x-ui.press_at_xy[0],bottom+y-ui.press_at_xy[1],w,h)
            if (tx,ty)!=ui.window_samples[-1][1:]:
                ui.window_samples.append((ui.anim.now(),tx,ty))
                if len(ui.window_samples)>96:del ui.window_samples[:16]
                _place_window(key,tx,ty,w,h,u)
        elif key and key[0]=="wheel_channel" and _wheel_active(ui):
            dx=x-ui.press_at_xy[0]
            ui.press_moved|=abs(dx)>2
            if ui.press_moved:
                width=ui.press_data*(10 if event.shift else 1)
                raw=ui.channel_start+dx/width
                value=max(0.,min(1.,raw))
                ui.gesture.resist((raw-value)*width)
                _wheel_channel(settings,ui.sheet[3],key[1],value)
        elif key and key[0]=="wheel":_wheel_move(settings,key,x,y)
        elif key and key[0] in ("uvscale","uvrotate","uvdrag"):
            _move_uv(context,settings,key,x,y)
        elif key and key[0]=="curve_field":
            _curve_drag(context,key,x,event.shift)
        elif key and (key[0]=="level" or _scrub_number(key)):
            dx=x-ui.press_at_xy[0]
            ui.press_moved|=abs(dx)>2
            if ui.press_moved:
                lo,hi=(.1,5.) if key[-1]=="level_middle" else (0.,100.)
                delta=dx/(design.SLIDER_WIDTH*ui.overlay_scale)*(.1 if event.shift else 1.)
                if key[-1]=="level_middle":
                    val=_ununit(_unit(ui.press_value,lo,hi,1.)+delta,lo,hi,1.,event.shift)
                else:val=ui.press_value+delta*(hi-lo)
                raw=delta+_unit(ui.press_value,lo,hi,1. if key[-1]=="level_middle" else None)
                ui.gesture.resist((raw-min(1.,max(0.,raw)))*design.SLIDER_WIDTH*ui.overlay_scale)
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
            if ui.press_data[-1]=="grip" and abs(y-ui.press_at_xy[1])>max(3.,ui.press_data[1]*.07):
                ui.press_moved=True
            if ui.press_moved:
                slot=_drag_target(y)
                ui.gesture.resist(x-ui.press_at_xy[0],(slot-max(0,min(ui.drag_count-1,slot)))*ui.press_data[1])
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
            _drag_slider(settings,key,x,event.shift)
        ui.mouse = (x, y)
        if key and key[0]=="wheel":
            ui.pointer=ui.mouse
        context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def exit(self, context, cancel):
        _here(context)
        key, ui.press = ui.press, None
        gesture,ui.pass_gesture=ui.pass_gesture,None
        if gesture:
            ui.solo_status=None
            gesture.release(context,key,cancel)
            context.area.tag_redraw()
            return
        drag,ui.row_drag=ui.row_drag,None
        switch_drag=getattr(ui,"switch_drag",None)
        ui.switch_drag=None
        state = getattr(ui,"drag_preview",None)
        if state and state.get("control") and "released" not in state and (not key or key[0] not in {"graph","curve_field","light_solo","selection_show"}):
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
        if key and key[0] in ("pick","mask","object_tool","mark_all","eye") and not _object_input_valid(context,key):
            return
        if key and key[0] in DRAG_KEYS and getattr(ui,"gesture",None):
            ui.gesture.sample(key,*ui.mouse,release=True)
        if key is None:
            return
        if key[0]=="light_solo" or (key[0]=="selection_show" and
                (cancel or time.perf_counter()-ui.mask_pressed_at>=motion.HOLD_DELAY)):
            context.area.tag_redraw()
            return
        if not cancel and ("thumb",)+key in ui.anim.hovered:
            _kick_bubble(("thumb",)+key,54.)
        if key[0]=="tab":
            _kick_bubble(("tab",))
        elif key[0] in SWITCH_KEYS and switch_drag:
            _kick_bubble(key,motion.SWITCH_RELEASE_KICK,preset=motion.SWITCH_IMPULSE)
        elif key[0]=="wipe":
            if not cancel:_kick_bubble(key,54.)
        elif key[0]=="slider":
            _kick_bubble(key)
        elif not cancel and key in getattr(ui,"button_keys",()) and _find(*ui.mouse)[0]==key:
            _kick_bubble(key)
        _here(context)
        settings = context.scene.crypto_color
        if key==("graph",):
            _finish_curve(context.scene,cancel)
            if cancel:ui.curve_selection=ui.curve_previous
        elif key and key[0] in WINDOW_DRAGS and key!=("wheel_drag",):
            if cancel:
                if key==("main_drag",):ui.main_position=ui.press_value
                elif key==("advanced_drag",):ui.advanced_position=ui.press_value
                elif key==("settings_drag",):ui.settings_position=ui.press_value
                else:ui.side_position=ui.press_value
            else:_window_release(context.region,key)
        elif key==("wheel_drag",) and _wheel_active(ui):
            if cancel:
                if ui.press_value is None:ui.sheet[3].pop("position",None)
                else:ui.sheet[3]["position"]=ui.press_value
            else:_window_release(context.region,key)
        elif key[0] in {"wheel","wheel_channel"} and _wheel_active(ui):
            state=ui.sheet[3]
            rgb,hsv,alpha=ui.press_value
            if cancel:
                if state["alpha"]!=alpha:_wheel_channel(settings,state,3,alpha/100)
                _wheel_write(settings,state,rgb,hsv)
            elif key[0]=="wheel_channel" and not ui.press_moved:_act(context,key)
            elif state["target"] and (rgb,alpha)!=(state["rgb"],state["alpha"]):_undo_step()
        elif key[0] in ("uvscale","uvrotate","uvdrag"):
            g=_owner(settings,key[1:])
            if g and g.as_pointer()==ui.uv_layer:
                drag_uv=key[0]=="uvdrag"
                values=(g.image_x,g.image_y) if drag_uv else (g.image_scale,g.image_rotation)
                if values!=ui.press_value:
                    if not cancel:_undo_step()
                    elif drag_uv:g.image_x,g.image_y=ui.press_value
                    else:g.image_scale,g.image_rotation=ui.press_value
        elif key[0]=="curve_field":
            _curve_release(context.scene,key,cancel)
        elif getattr(ui,"press_moved",False) and (key[0]=="level" or _scrub_number(key)):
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
                _number_entry(settings,key)
        elif key[0]=="selectlayer" and ui.press_moved:
            _finish_reorder(context,key,cancel)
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
            _release_slider(settings,key,cancel)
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
        if not cancel and not ui.entry and (key[0]=="slider" or
                (getattr(ui,"press_moved",False) and (key[0] in {"amount","level"} or _scrub_number(key)))):
            target=_key_slider(key)
            owner=_owner(settings,target[1:-1])
            if owner is not None:
                ui.slider_focus=key
                ui.slider_owner=(context.scene.session_uid,owner.as_pointer(),ops.mask_map_version)
        # A release can be the last UI event. Also wake when the compositor
        # coalesces this request without sending another completion callback.
        if ui.drag_preview and "released" in ui.drag_preview:
            _schedule(_preview_idle_tick,.025)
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


_SCROLL_FIELDS={"main":"scroll","side":"side_scroll","settings":"settings_scroll","menu":"sheet_scroll","objects":"list_top"}


def _scroll_target(channel,scope,current,limit,step,pixels,row=1.):
    key=(ui.region,"wheel",channel,scope)
    if native.ScrollView.api and not ui.press and limit>0:
        pos=ui.scroll_position
        if (not pos or pos.key!=key or pos.limit!=limit or pos.row!=row or pos.target!=current):
            room={"main":ui.main_room,"side":ui.side_room,"settings":ui.settings_room,"menu":ui.menu_room,
                  "objects":MASK_ROWS*row}[channel]
            pos=native.ScrollView(key,current,limit,row,max(1.,room))
        if pos.route():
            ui.scroll_position=pos
            setattr(ui,"wheel_"+channel,None)
            return current
    # Windows, synthetic operators, or an unavailable AppKit bridge.
    ui.scroll_position=None
    setattr(ui,"wheel_"+channel,None if pixels else key)
    return min(limit,max(0.,current+(pixels/row if pixels else step)))


def _scroll_offset(channel,target,limit,scope):
    target=min(limit,max(0.,target))
    key=(ui.region,"wheel",channel,scope)
    pos=ui.scroll_position
    if pos and pos.key==key:
        reveal=ui.settings_reveal if channel=="settings" else ui.reveal
        if pos.target!=target or pos.limit!=limit or ui.press or reveal:
            ui.scroll_position=None
        else:
            # Draw and hit-test the exact clip bounds, including elastic travel.
            # Store only the legal document position in Blender.
            offset=pos.sample()
            setattr(ui,_SCROLL_FIELDS[channel],pos.target)
            if pos.moving:
                ui.anim.request(ui.anim.now()+motion.WAKE_INTERVAL,sampled=True)
            return offset
    if getattr(ui,"wheel_"+channel,None)!=key:
        ui.anim.snap(key,target)
        return target
    value=_ease(key,target)
    if value==target:setattr(ui,"wheel_"+channel,None)
    return min(limit,max(0.,value))


def _scroll_blocked():
    # Claim even a stationary surface so the rest of the gesture, including
    # AppKit momentum, cannot fall through to Image Editor navigation.
    if native.ScrollView.api:native.ScrollView.api.cf_scroll_route(None)
    return {"FINISHED"}


def _scroll_overlay(x,y):
    entry=ui.entry or getattr(ui,"exiting",None)
    return bool((entry and _inside(entry.get("box"),x,y)) or
                _inside(getattr(ui,"closing_sheet_box",None),x,y) or
                any(_inside(box,x,y) for box in getattr(ui,"notice_boxes",())))


class CCB_OT_panel_scroll(bpy.types.Operator):
    bl_idname = "crypto_color.panel_scroll"
    bl_label = "Scroll Panel"
    bl_options = {"INTERNAL"}

    step: bpy.props.IntProperty()
    pan_pixels: bpy.props.IntProperty(options={"SKIP_SAVE","HIDDEN"})

    @classmethod
    def poll(cls,context):
        return (context.region is not None and context.region.type=="WINDOW"
                and context.area is not None and context.area.type=="IMAGE_EDITOR"
                and context.space_data.show_gizmo and CCB_GGT_panel.poll(context))

    def invoke(self,context,event):
        _here(context)
        x,y=event.mouse_region_x,event.mouse_region_y
        ui.pointer=(x,y)
        inside=not ui.size_hidden and (_in_panel(x,y) or _scroll_overlay(x,y))
        api=native.ScrollView.api
        routing=api.cf_scroll_claimed() if api else 0
        if routing>0:
            if ui.scroll_position:context.area.tag_redraw()
            return {"FINISHED"}
        if not inside:
            if api:api.cf_scroll_outside()
            return {"PASS_THROUGH"}
        if routing<0 or not _panel_ready(context):return _scroll_blocked()
        if event.type=="TRACKPADPAN":
            # Blender already applies the macOS scroll direction and backing scale.
            self.pan_pixels=event.mouse_y-event.mouse_prev_y
            if not self.pan_pixels and not api:return {"FINISHED"}
        return self.execute(context)

    def execute(self, context):
        _here(context)
        if ui.size_hidden:return {"PASS_THROUGH"}
        if _scroll_overlay(*ui.pointer):return _scroll_blocked()
        if not _in_panel(*ui.pointer):return {"PASS_THROUGH"}
        if not _panel_ready(context):return _scroll_blocked()
        pixels=self.pan_pixels
        if ui.sheet and _inside(ui.sheet_box,*ui.pointer):
            if _preset_confirmation(ui) or not ui.sheet_scroll_max:return _scroll_blocked()
            ui.image_cursor=None
            ui.sheet_scroll=_scroll_target("menu",ui.sheet[0],ui.sheet_scroll,ui.sheet_scroll_max,
                                          self.step*3,pixels,ui.sheet_row_height or 1)
        elif ui.sheet and not _wheel_active(ui):
            return _scroll_blocked()
        elif (tool:=_inspector_at(*ui.pointer)):
            if tool is ui.advanced_box:return _scroll_blocked()
            if tool is ui.settings_box:
                if ui.settings_folded or not ui.settings_scroll_max:return _scroll_blocked()
                ui.settings_reveal=None
                ui.settings_scroll=_scroll_target("settings",None,ui.settings_scroll,ui.settings_scroll_max,
                                                  self.step*42*ui.overlay_scale,pixels)
            else:
                if getattr(ui,"side_folded",False) or not ui.side_scroll_max:return _scroll_blocked()
                ui.side_scroll=_scroll_target("side",ui.inspector,ui.side_scroll,ui.side_scroll_max,
                                             self.step*42*ui.overlay_scale,pixels)
        elif ui.folded:return _scroll_blocked()
        elif (ui.tab=="mask" and len(context.scene.crypto_color.items)>MASK_ROWS
              and (hit:=_find(*ui.pointer)[0]) and hit[0] in ("mask", "mark", "eye", "object_tool", "list")):
            ui.list_top=_scroll_target("objects","mask",ui.list_top,len(context.scene.crypto_color.items)-MASK_ROWS,
                                      self.step,pixels,design.OBJECT_STEP*ui.overlay_scale)
        elif ui.scroll_max:
            ui.reveal=None
            ui.scroll=_scroll_target("main",ui.tab,ui.scroll,ui.scroll_max,self.step*40*ui.overlay_scale,pixels)
        else:return _scroll_blocked()
        context.area.tag_redraw()
        return {"FINISHED"}


def _selected(context):
    settings = context.scene.crypto_color
    return settings.items[settings.index] if settings.index < len(settings.items) else None


class CCB_OT_enter_hex(bpy.types.Operator):
    bl_idname = "crypto_color.enter_hex"
    bl_label = "Mask Color"
    bl_description = "Enter a hexadecimal color value"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    value: bpy.props.StringProperty(name="Hex", description="Example: #FF0032")

    def invoke(self, context, event):
        if not context.region or not context.area or context.area.type!="IMAGE_EDITOR":return {"CANCELLED"}
        _here(context)
        if not _wheel_active(ui) or ui.entry:return {"CANCELLED"}
        _act(context,("wheel_hex",))
        return {"FINISHED"}

    def execute(self, context):
        code = self.value.strip().lstrip("#")
        target=getattr(ui,"target",None)
        if not target or len(target)!=2:return {"CANCELLED"}
        path,prop=target
        owner=_owner(context.scene.crypto_color,path)
        field=owner.bl_rna.properties.get(prop) if owner is not None else None
        if not field or field.subtype not in {"COLOR","COLOR_GAMMA"} or field.array_length!=3:
            return {"CANCELLED"}
        try:
            rgb = ops.hex_color(code)
            if len(code) != 6:
                raise ValueError
        except ValueError:
            self.report({"ERROR"}, "Enter six hexadecimal digits, e.g. #FF0032")
            return {"CANCELLED"}
        setattr(owner, prop, rgb)
        return {"FINISHED"}


class CCB_Swatch(bpy.types.PropertyGroup):
    alpha:bpy.props.FloatProperty(default=-1.,min=-1.,max=100.)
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
        if not context.area or context.area.type!="IMAGE_EDITOR" or not context.region:return {"CANCELLED"}
        _here(context)
        if not ui.box:return {"CANCELLED"}
        _wheel_open(context.scene.crypto_color,("gpick",),None,adding=True)
        return {"FINISHED"}

    def execute(self,context):
        if not _edit_palette(context.scene.crypto_color,"add",rgb=tuple(self.color)):
            return {"CANCELLED"}
        _redraw()
        return {"FINISHED"}


class CCB_OT_swatch_menu(bpy.types.Operator):
    bl_idname="crypto_color.swatch_menu"
    bl_label="Curve and Palette Actions"
    bl_options={"INTERNAL"}

    @classmethod
    def poll(cls,context):
        return CCB_OT_panel_scroll.poll(context)

    def invoke(self,context,event):
        _here(context)
        if not _panel_ready(context) or ui.press or ui.sheet or ui.entry or ui.pick is not None:
            return {"PASS_THROUGH"}
        x,y=event.mouse_region_x,event.mouse_region_y
        key,data=_find(x,y)
        if key==("graph",):
            _change_curve(context.scene,data,x,y,begin=True,remove=True)
            context.area.tag_redraw()
            return {"FINISHED"}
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
    bl_label = "Cancel Eyedropper, Preview or Preset Deletion"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        if not context.region or context.region.type!="WINDOW":return False
        view=_views.get(context.region.as_pointer())
        return bool(view and (view.pick is not None or _blend_menu(view) or _preset_confirmation(view) or
                              (_wheel_active(view) and not view.entry and not view.press)))

    def execute(self, context):
        _here(context)
        if ui.pick is not None:_stop_pick()
        elif _wheel_active(ui) and ui.sheet[3]["options"]:
            ui.sheet[3]["options"]=False
        elif _preset_confirmation(ui):_cancel_preset_confirmation()
        elif _blend_menu(ui) or _wheel_active(ui):
            _retire_sheet()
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
        if not targets or any(_mixed(settings,k) for k in TUNE_FIELDS):
            return {"CANCELLED"}
        _apply_adjustments(context.scene,targets,_adjustments(source))
        _feedback("O07","Settings applied"," and ".join(it.name for it in targets) if len(targets)<=2 else str(len(targets))+" objects")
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
            with props.mute_updates():
                g=owner.layers.add()
                g.paint=self.value
                g.enabled=True
                g.opacity=100
                g.mode="NORMAL"
                owner.layer_index=len(owner.layers)-1
                path=base+("layer:%d"%owner.layer_index,)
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
                with props.mute_updates():
                    owner.paint = self.value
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


class CCB_OT_choose_camera(bpy.types.Operator):
    bl_idname="crypto_color.choose_camera"
    bl_label="Choose Active Camera"
    bl_options={"UNDO","INTERNAL"}
    camera:bpy.props.StringProperty(name="Camera",options={"SKIP_SAVE"})

    def invoke(self,context,event):
        cameras=[o for o in context.scene.objects if o.type=="CAMERA"]
        if not cameras:
            self.report({"INFO"},"Add a camera to the scene first.")
            return {"CANCELLED"}
        self.camera=cameras[0].name
        return context.window_manager.invoke_props_dialog(self)

    def draw(self,context):
        self.layout.prop_search(self,"camera",context.scene,"objects",icon="NONE")

    def execute(self,context):
        camera=context.scene.objects.get(self.camera)
        if not camera or camera.type!="CAMERA":
            self.report({"ERROR"},"Choose a camera in this scene.")
            return {"CANCELLED"}
        context.scene.camera=camera
        _redraw()
        return {"FINISHED"}


def _format_items(prop,formats=None):
    items=bpy.types.ImageFormatSettings.bl_rna.properties[prop].enum_items
    names=formats if formats is not None else items.keys()
    return [(key,items[key].name,items[key].description) for key in names if key in items]


_IMAGE_FORMATS=_format_items("file_format",ops.EXPORT_EXTENSIONS)
_IMAGE_MODES=(("BW","BW","Grayscale",1),("RGB","RGB","Color",2),("RGBA","RGBA","Color with alpha",3))
_IMAGE_DEPTHS=(("8","8","8 bits per channel",8),("16","16","16 bits per channel",16))
_EXR_DEPTHS=(("16","Float (Half)","16-bit floating point",16),("32","Float (Full)","32-bit floating point",32))
_TIFF_CODECS=_format_items("tiff_codec")
_EXR_CODECS=_format_items("exr_codec",("NONE","ZIP","PIZ","ZIPS","RLE"))


class CCB_OT_save_as(bpy.types.Operator):
    """Use Blender's file browser without editing the project's Render Output."""
    bl_idname="crypto_color.save_as"
    bl_label="Save As Image"
    filepath:bpy.props.StringProperty(subtype="FILE_PATH",options={"SKIP_SAVE"})
    filter_image:bpy.props.BoolProperty(default=True,options={"HIDDEN"})
    check_existing:bpy.props.BoolProperty(default=True,options={"HIDDEN"})
    hide_props_region:bpy.props.BoolProperty(default=False,options={"HIDDEN"})

    def _format_changed(self,context):
        self.color_depth="32" if self.file_format in ops.LINEAR_FORMATS else (
            "16" if self.file_format in {"TIFF","PNG"} else "8")
        self.color_mode="RGB" if self.file_format in {"JPEG","HDR","BMP"} else "RGBA"

    def _depths(self,context):
        if self.file_format=="OPEN_EXR":return _EXR_DEPTHS
        if self.file_format=="HDR":return _EXR_DEPTHS[1:]
        if self.file_format in {"PNG","TIFF"}:return _IMAGE_DEPTHS
        return _IMAGE_DEPTHS[:1]

    def _modes(self,context):
        return _IMAGE_MODES[:2] if self.file_format in {"JPEG","HDR","BMP"} else _IMAGE_MODES

    file_format:bpy.props.EnumProperty(name="File Format",items=_IMAGE_FORMATS,default="PNG",
                                        update=_format_changed,options={"SKIP_SAVE"})
    color_mode:bpy.props.EnumProperty(name="Color",items=_modes,default=3,options={"SKIP_SAVE"})
    color_depth:bpy.props.EnumProperty(name="Color Depth",items=_depths,default=16,options={"SKIP_SAVE"})
    compression:bpy.props.IntProperty(name="Compression",default=10,min=0,max=100,subtype="PERCENTAGE")
    quality:bpy.props.IntProperty(name="Quality",default=95,min=0,max=100,subtype="PERCENTAGE")
    tiff_codec:bpy.props.EnumProperty(name="Compression",items=_TIFF_CODECS,default="DEFLATE")
    exr_codec:bpy.props.EnumProperty(name="Codec",items=_EXR_CODECS,default="ZIP")
    omit_background:bpy.props.BoolProperty(name="Save without BG Override",default=False,options={"SKIP_SAVE"})

    def draw(self,context):
        layout=self.layout
        layout.use_property_split=True
        layout.use_property_decorate=False
        layout.prop(self,"file_format")
        layout.prop(self,"color_mode",expand=True)
        if len(self._depths(context))>1:
            layout.prop(self,"color_depth",expand=True)
        setting={"PNG":"compression","JPEG":"quality","WEBP":"quality",
                 "TIFF":"tiff_codec","OPEN_EXR":"exr_codec"}.get(self.file_format)
        if setting:layout.prop(self,setting)
        if self.file_format in ops.LINEAR_FORMATS:
            layout.label(text="Scene-linear image",icon="INFO")
            if output.active(context.scene):
                layout.label(text="BG Override uses display colors")
                layout.prop(self,"omit_background")

    def invoke(self,context,event):
        self.filepath=ops._graded_path(context.scene)
        try:
            os.makedirs(os.path.dirname(self.filepath),exist_ok=True)
        except OSError:
            self.filepath=os.path.join(os.path.expanduser("~"),os.path.basename(self.filepath))
        self.origin=ui
        self.source=(context.scene.session_uid,ops.read_count)
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def check(self,context):
        if not self.filepath or not os.path.basename(self.filepath):return False
        path=ops.export_path(self.filepath,self.file_format)
        if path==self.filepath:return False
        self.filepath=path
        return True

    def execute(self,context):
        global ui
        if not self.filepath or not os.path.basename(self.filepath):return {"CANCELLED"}
        previous=ui
        ui=getattr(self,"origin",ui)
        try:
            if hasattr(self,"source") and self.source!=(context.scene.session_uid,ops.read_count):
                _say("Render changed","Try again.",error=True,code="save")
                return {"CANCELLED"}
            if ops.rendering() or ops.reading or grade.busy():
                _say("Preview still updating","Try again shortly.",error=True,code="save")
                return {"CANCELLED"}
            try:
                path=ops.save_graded(context.scene,self.filepath,self)
            except (RuntimeError,OSError,TypeError,ValueError,MemoryError) as error:
                _feedback("A06",detail=str(error) or None)
                return {"CANCELLED"}
            _feedback("A05",detail=os.path.basename(path))
            return {"FINISHED"}
        finally:
            ui=previous


class CCB_OT_open_working_folder(bpy.types.Operator):
    bl_idname="crypto_color.open_working_folder"
    bl_label="Open Working Folder"
    bl_options={"INTERNAL"}

    def execute(self,context):
        folder=ops.working_root(context.scene.crypto_color)
        try:
            os.makedirs(folder,exist_ok=True)
            return bpy.ops.wm.path_open(filepath=folder)
        except (OSError,RuntimeError) as error:
            self.report({"ERROR"},str(error))
            return {"CANCELLED"}


class CCB_OT_browse_output(bpy.types.Operator):
    bl_idname="crypto_color.browse_output"
    bl_label="Choose Working Folder"
    directory:bpy.props.StringProperty(subtype="DIR_PATH")
    filter_folder:bpy.props.BoolProperty(default=True,options={"HIDDEN"})
    def invoke(self,context,event):
        self.directory=ops.working_root(context.scene.crypto_color)
        self.scene_id=context.scene.session_uid
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}
    def execute(self,context):
        if (not self.directory or ops.rendering() or ops.reading
                or getattr(self,"scene_id",context.scene.session_uid)!=context.scene.session_uid):
            return {"CANCELLED"}
        context.scene.crypto_color.out_dir=self.directory
        _undo_step()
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
        except (RuntimeError,ValueError,OSError):
            ui.upload_error=getattr(self,"target_path",ui.target[0])
            _redraw()
            return {"CANCELLED"}
        _redraw()
        return {"FINISHED"}


classes = (CCB_OT_slider_key,CCB_Swatch,CCB_Palette,CCB_OT_add_swatch,CCB_OT_swatch_menu,CCB_PreviewColor,CCB_PreviewBG,CCB_OT_choose_camera,CCB_OT_save_as,CCB_OT_browse_output,CCB_OT_edit_field,CCB_OT_load_image,CCB_OT_choose,CCB_GT_panel, CCB_GGT_panel, CCB_OT_panel_scroll, CCB_OT_enter_hex,
           CCB_OT_stop_remove, CCB_OT_pick_cancel, CCB_OT_apply_to_marked, CCB_OT_image_key,CCB_OT_inspect,
           CCB_OT_clipping,CCB_OT_open_working_folder)


def _clear_mask_textures():
    # Keep reusable programs, discard textures and keys tied to the old render.
    for key in ("mask_texture", "mask_version", "selection_masks", "selection_coverage", "light_inputs"):
        _gpu.pop(key, None)


@persistent
def _on_load(*_):
    """What the panel remembers is about the file before."""
    global _preview_focus_region
    _clear_mask_textures()
    ui.sweeps=()
    _preview_focus_region=None
    ui.slider_focus=None
    ui.edit = ui.over = ui.hover = ui.press = ui.pick = ui.clip_codes = None
    ui.pass_gesture=ui.solo_status=None
    _clear_compare(ui)
    ui.clip = False
    ui.custom_mask_size=ui.storage_confirm=False
    ui.storage_request=ui.storage_stamp=ui.storage_snapshot=None
    _sleep_animation()
    ui.scroll_position=None
    if native.ScrollView.api:native.ScrollView.api.cf_scroll_clear()
    ui.anim.reset()
    ui.row_springs={}
    ui.button_keys=set()
    _clear_background_cache()
    ui.uv_frame=None
    ui.tab = "picture"
    ui.drag_preview = None
    ui.pending_actions = set()
    ui.copy_start = ui.copy_end = None
    drag_preview.clear_cache()
    _views.clear()
    _release_image_choices(ui)
    _pending_images.clear()
    _menu_textures.clear()
    ui.size_hidden=False
    ui.drawn_size=None
    ui.presented=None
    _close_inspector()
    ui.advanced=ui.closing_advanced=ui.advanced_box=ui.advanced_hits=None
    ui.advanced_folded=False
    ui.settings_open=ui.closing_settings=ui.settings_folded=False
    ui.settings_box=ui.settings_hits=ui.settings_reveal=None
    ui.settings_scroll=ui.settings_scroll_max=0.
    ui.closing_side=ui.highlight=ui.last_sheet=ui.fading_sheet=ui.swap_state=None
    ui.entry=ui.exiting=ui.gesture=ui.adjustments=None
    ui.sheet=ui.blend_bridge=ui.blend_shown=None
    ui.image_move=None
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
        _menu_textures.clear()
        for view in _views.values():
            view.image_rows=None
            view.image_wait={}
            view.image_requested=set()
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
        _keys.append((keymap,keymap.keymap_items.new("crypto_color.inspect","H","PRESS",head=True)))
        _keys.append((keymap,keymap.keymap_items.new("crypto_color.toggle_clipping","J","PRESS",shift=True,head=True)))
        # Frames runs before Image. Poll restricts this override to the focused editor.
        frames=keyconfig.keymaps.new(name="Frames")
        for key in ("LEFT_ARROW","RIGHT_ARROW","RET","NUMPAD_ENTER","ESC","LEFTMOUSE","RIGHTMOUSE"):
            coarse = "oskey" if sys.platform == "darwin" else "ctrl"
            modifiers=({},{"shift":True},{coarse:True}) if key.endswith("_ARROW") else ({},)
            for mod in modifiers:
                km=frames if key.endswith("_ARROW") else keymap
                item=km.keymap_items.new("crypto_color.slider_key",key,"PRESS",head=True,**mod)
                _keys.append((km,item))
        for key in ("UP_ARROW","DOWN_ARROW","HOME","END","RET","NUMPAD_ENTER","ESC"):
            km=frames if key.endswith("_ARROW") else keymap
            _keys.append((km,km.keymap_items.new("crypto_color.image_key",key,"PRESS",head=True)))
        # Image Editor dispatch must work even while Blender has no highlighted
        # gizmo. The operator passes through outside the card to normal zoom.
        if sys.platform=="darwin":
            if not bpy.app.background:native.ScrollView.start()
            item=keymap.keymap_items.new("crypto_color.panel_scroll","TRACKPADPAN","ANY",any=True,head=True)
            _keys.append((keymap,item))
        for wheel, step in (("WHEELUPMOUSE", -1), ("WHEELDOWNMOUSE", 1)):
            item=keymap.keymap_items.new("crypto_color.panel_scroll",wheel,"PRESS",any=True,head=True)
            item.properties.step=step
            _keys.append((keymap,item))
        _keys.append((keymap,keymap.keymap_items.new("crypto_color.swatch_menu","RIGHTMOUSE","PRESS",head=True)))
        for key in ("DEL", "BACK_SPACE"):
            _keys.append((keymap, keymap.keymap_items.new("crypto_color.stop_remove", key, "PRESS")))
        _keys.append((keymap, keymap.keymap_items.new("crypto_color.pick_cancel", "ESC", "PRESS")))


def unregister():
    global _preview_focus_region
    native.ScrollView.stop()
    _clear_mask_textures()
    _preview_focus_region=None
    _pending_images.clear()
    _menu_textures.clear()
    for tick in (_fade_tick, _hover_tick, _tip_tick, _pass_hold_tick, _animate,_blink,_curve_tick,_preview_idle_tick,_start_image_previews):
        if bpy.app.timers.is_registered(tick):
            bpy.app.timers.unregister(tick)
    _sleep_animation()
    ui.scroll_position=None
    if native.ScrollView.api:native.ScrollView.api.cf_scroll_clear()
    ui.anim.reset()
    for view in _views.values():
        view.clip=False
        view.clip_codes=view.clip_timer=None
        view.drag_preview = view.blend_bridge = view.blend_shown = None
        _release_image_choices(view)
        view.scroll_position=None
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

