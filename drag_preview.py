"""Full-resolution Image Editor overlay for an affine gradient edit.

The Viewer already contains all stationary layers. For normal blends with
constant opacity the difference of two gradient positions is independent
of the source color. Later fills attenuate that difference in layer order.
Only the compositor writes the actual image, including on release.
"""
import numpy as np
import gpu
from gpu_extras.batch import batch_for_shader
from . import grade, ops, gradient_mask

draws = 0


def _opacity(g):
    if not g.enabled or g.opacity == 0 or (g.paint == "IMAGE" and g.image is None):
        return 0.
    if (g.mode != "NORMAL" or g.paint not in {"GRADIENT", "SOLID"}
            or (g.paint == "GRADIENT" and (g.alpha_a != g.alpha_b
                or any(stop.alpha != g.alpha_a for stop in g.stops)))):
        return None
    return g.opacity * g.alpha_a / 10000.


def _coverage(item, alpha):
    stored = ops.preview_masks.get(item.name)
    if stored is not None:
        return gradient_mask.factor(*stored, alpha, item.feather)


def _weight(settings, index, layer, alpha):
    item = settings.items[index]
    g = item.layers[layer]
    strength = _opacity(g)
    if not strength or not item.enabled or not item.stack_opacity or item.stack_mode != "PASS":
        return None
    result = _coverage(item, alpha)
    if result is None:
        return None
    mask, window = result
    weight = mask * (strength * item.stack_opacity / 100)
    for after in list(item.layers)[layer+1:]:
        opacity = _opacity(after)
        if opacity is None:
            return None
        weight *= 1 - mask * opacity

    y, x = window
    for other in list(settings.items)[index+1:]:
        if not other.enabled:
            continue
        nonlinear = (other.fill_type == "GRADIENT" or other.grad1.enabled or other.grad2.enabled
                     or (other.mix_mode != "RAW" and (other.fill or other.hue or other.saturation != 1)))
        layers = [a for a in other.layers if a.enabled and a.opacity]
        if not nonlinear and (not layers or not other.stack_opacity):
            continue
        stored = ops.preview_masks.get(other.name)
        if stored is None:
            return None
        yy, xx = stored[1]
        radius = int(np.ceil(other.feather))
        if (yy.start-radius >= y.stop or yy.stop+radius <= y.start
                or xx.start-radius >= x.stop or xx.stop+radius <= x.start):
            continue
        opacities = [_opacity(a) for a in layers]
        if nonlinear or other.stack_mode != "PASS" or None in opacities or grade._material_tint(other):
            return None
        result = _coverage(other, alpha)
        if result is None:
            return None
        factor, (yy, xx) = result
        top, bottom = max(y.start,yy.start), min(y.stop,yy.stop)
        left, right = max(x.start,xx.start), min(x.stop,xx.stop)
        part = factor[top-yy.start:bottom-yy.start,left-xx.start:right-xx.start]
        transmission = np.ones_like(part)
        for opacity in opacities:
            transmission *= 1 - part * opacity
        weight[top-y.start:bottom-y.start,left-x.start:right-x.start] *= (
            1 - (1 - transmission) * (other.stack_opacity / 100))
    return weight, window


def _line(g, box, size):
    x,y,cs,sn,length,_ = grade.gradient_line(g, box, size)
    length = max(length,1.)
    return (x,y,cs/length,sn/length)


def _ramp(g):
    # Store control points, not a sampled LUT: preserve exact stop positions.
    return tuple((*color, position) for _, position, color, _ in grade.gradient_points(g))


def begin(context, ui, g):
    ui.drag_preview = None
    scene = context.scene
    settings = scene.crypto_color
    path = ui.edit
    if (not path or path[0] != "mask" or not isinstance(path[-1], str) or not path[-1].startswith("layer:")
            or g.paint != "GRADIENT" or g.kind not in {"LINEAR","RADIAL"}
            or settings.grain or settings.compare or settings.scene_gamma != 1
            or ui.wipe is not None or ui.clip
            or grade.busy() or ops.owners_of(scene) is None
            or scene.view_settings.view_transform != "Raw" or scene.view_settings.exposure != 0
            or scene.view_settings.gamma != 1 or scene.render.use_border
            or len(scene.compositor_effects) != 1
            or context.space_data.display_channels != "COLOR_ALPHA"):
        return
    viewer = ops.viewer_image()
    alpha = ops.preview_masks.get(None)
    if viewer is None or not viewer.has_data or context.space_data.image != viewer or alpha is None:
        return
    size = tuple(viewer.size)
    if (size != alpha.shape[::-1] or size != (scene.render.resolution_x,scene.render.resolution_y)
            or alpha.size > 4096**2):
        return
    index, layer = path[1], int(path[-1][6:])
    result = _weight(settings,index,layer,alpha)
    if result is None:
        return
    weight, (y,x) = result
    # Two RGBA32F textures and one R32F texture. Bound per-drag GPU memory.
    if weight.size * 36 > 192 * 1024**2:
        return
    ramp = _ramp(g)
    box = tuple(settings.items[index].bbox)
    pixels = np.empty((size[1],size[0],4),np.float32)
    viewer.pixels.foreach_get(pixels.ravel())
    rows = slice(size[1]-y.stop,size[1]-y.start)
    base = pixels[rows,x].copy()
    ui.drag_preview = dict(path=tuple(path), version=ops.mask_map_version,
        scene=scene.session_uid, revision=grade._compositing["started"],
        # Match the normalized coordinate buffer used by the GPU AUTO Viewer.
        half_coords=(scene.render.compositor_precision == "AUTO"
                     and scene.render.compositor_device == "GPU"),
        box=box, size=size, offset=(x.start,rows.start), base=base,
        weight=np.ascontiguousarray(weight[::-1]), origin=_line(g,box,size),
        shape=int(g.kind == "RADIAL"),
        original_ramp=ramp, ramp=ramp, current=None)


def move(scene, ui, g, *, stop=False):
    state = getattr(ui,"drag_preview",None)
    if state is None:
        return False
    if ("released" in state or state["path"] != ui.edit or state["scene"] != scene.session_uid
            or state["version"] != ops.mask_map_version or grade.busy()
            or state["revision"] != grade._compositing["started"]):
        ui.drag_preview = None
        return False
    if stop:
        state["ramp"] = _ramp(g)
    state["current"] = _line(g,state["box"],state["size"])
    return True


def finish(scene, ui):
    state = getattr(ui,"drag_preview",None)
    ui.drag_preview = None
    if state and "released" not in state and state["current"] is not None and state["scene"] == scene.session_uid:
        if state["original_ramp"] != state["ramp"]:
            grade.request(scene)
        else:
            grade.request_handle(scene,state["path"])
        # Bridge the first compositor job after release without flashing the old frame.
        if grade.busy():
            state["released"] = grade._compositing["finished"]
            ui.drag_preview = state


def _shader(display):
    info = gpu.types.GPUShaderCreateInfo()
    info.vertex_in(0,"VEC2","pos")
    iface = gpu.types.GPUStageInterfaceInfo("cf_drag_display" if display else "cf_drag_roi")
    iface.smooth("VEC2","uv")
    info.vertex_out(iface)
    info.fragment_out(0,"VEC4","frag")
    info.push_constant("VEC4","rect")
    info.sampler(0,"FLOAT_2D","picture")
    info.vertex_source("""
    void main() {
        uv = pos;
        gl_Position = vec4(rect.xy + pos * rect.zw, 0., 1.);
    }""")
    if display:
        info.push_constant("VEC4","mapping")
        info.push_constant("VEC4","dark")
        info.push_constant("VEC4","light")
        info.fragment_source("""
        void main() {
            // Rasterized quad vertices can round to the next texel on thin
            // crops. Use the same full-image transform as the Image Editor.
            ivec2 at = ivec2(floor((gl_FragCoord.xy-mapping.xy)/mapping.zw));
            if (any(lessThan(at,ivec2(0))) || any(greaterThanEqual(at,textureSize(picture,0)))) discard;
            vec4 p = texelFetch(picture,at,0);
            if (p.a <= 0.) discard;
            vec2 cell = floor(gl_FragCoord.xy / dark.a);
            vec3 bg = mod(cell.x + cell.y, 2.) < 0.5 ? dark.rgb : light.rgb;
            vec3 behind = mix(bg/12.92,pow((bg+.055)/1.055,vec3(2.4)),step(.04045,bg));
            // The Raw Viewer displays premultiplied RGB over its checker.
            vec3 fg = pow(max(p.rgb,vec3(0.)),vec3(2.2));
            frag = vec4(fg + behind * (1.-clamp(p.a,0.,1.)),1.);
        }""")
    else:
        info.sampler(1,"FLOAT_2D","weightMap")
        info.sampler(2,"FLOAT_2D","ramps")
        info.push_constant("VEC2","imageSize")
        for key in ("firstLine","lastLine","params"):
            info.push_constant("VEC4",key)
        info.fragment_source("""
        vec3 ramp(vec2 pixel, vec4 line, int row, int count) {
            vec2 q = pixel-line.xy;
            float u = dot(q,line.zw);
            float t = clamp(u+0.5,0.,1.);
            if (params.z == 1.) t = clamp(length(q)*length(line.zw)*2.,0.,1.);
            vec4 a = texelFetch(ramps, ivec2(0,row), 0);
            vec3 color = a.rgb;
            for (int i=1; i<count; ++i) {
                vec4 b = texelFetch(ramps, ivec2(i,row), 0);
                float part = clamp((t-a.a)/max(b.a-a.a,0.0001),0.,1.);
                color = mix(color,b.rgb,part);
                a = b;
            }
            return color;
        }
        void main() {
            ivec2 texel = ivec2(gl_FragCoord.xy);
            vec2 pixel = gl_FragCoord.xy + params.xy;
            if (imageSize.x > 0.) {
                // Normalized image coordinates are positive. AUTO stores their
                // top ten mantissa bits before evaluating the gradient group.
                vec2 normalized = pixel/imageSize;
                pixel = uintBitsToFloat(floatBitsToUint(normalized) & uvec2(0xffffe000u))*imageSize;
            }
            vec4 p = texelFetch(picture,texel,0);
            float w = texelFetch(weightMap,texel,0).r;
            vec3 diff = ramp(pixel,lastLine,1,textureSize(ramps,0).x)
                      - ramp(pixel,firstLine,0,int(params.w));
            frag = vec4(p.rgb + p.a*w*diff,p.a);
        }""")
    sh = gpu.shader.create_from_info(info)
    quad = batch_for_shader(sh,"TRIS",{"pos":((0,0),(1,0),(1,1),(0,0),(1,1),(0,1))})
    return sh,quad


def _upload(state):
    h,w = state["weight"].shape
    for key,fmt in (("base","RGBA32F"),("weight","R32F")):
        data = state.pop(key)
        buf = gpu.types.Buffer("FLOAT",data.size,data.ravel())
        state[key+"_tex"] = gpu.types.GPUTexture((w,h),format=fmt,data=buf)
    state["output"] = gpu.types.GPUTexture((w,h),format="RGBA32F")
    state["fb"] = gpu.types.GPUFrameBuffer(color_slots=(state["output"],))


def draw(state, cache, frame, size, theme):
    global draws
    if "drag_roi" not in cache:
        cache["drag_display"] = _shader(True)
        cache["drag_roi"] = _shader(False)
    if "output" not in state:
        _upload(state)
    w,h = state["output"].width,state["output"].height
    x,y = state["offset"]
    if state.get("uploaded") != state["ramp"]:
        # During a geometry drag this upload happens just once. Point edits
        # update at most two rows of 17 RGBA32F texels, including crossings.
        ramp = state["ramp"]
        original = state["original_ramp"]
        data = np.zeros((2,len(ramp),4),np.float32)
        data[0,:len(original)] = original
        data[1] = ramp
        buf = gpu.types.Buffer("FLOAT",data.size,data.ravel())
        state["ramp_tex"] = gpu.types.GPUTexture((len(ramp),2),format="RGBA32F",data=buf)
        state["uploaded"] = ramp
    revision = (state["current"],state["ramp"])
    if state.get("shown") != revision:
        sh,quad = cache["drag_roi"]
        with state["fb"].bind():
            gpu.state.viewport_set(0,0,w,h)
            gpu.state.blend_set("NONE")
            sh.bind()
            sh.uniform_float("rect",(-1,-1,2,2))
            sh.uniform_float("imageSize",state["size"] if state["half_coords"] else (0.,0.))
            sh.uniform_float("firstLine",state["origin"])
            sh.uniform_float("lastLine",state["current"])
            sh.uniform_float("params",(x,y,state["shape"],len(state["original_ramp"])))
            sh.uniform_sampler("ramps",state["ramp_tex"])
            sh.uniform_sampler("picture",state["base_tex"])
            sh.uniform_sampler("weightMap",state["weight_tex"])
            quad.draw(sh)
        state["shown"] = revision
        draws += 1
    sh,quad = cache["drag_display"]
    l,b,r,t = frame
    # Same texel-centre convention as the Image Editor background overlay.
    l0,b0 = l+.5,b+.5
    sx,sy = (r-l)/state["size"][0],(t-b)/state["size"][1]
    dx,dy = 2/size[0],2/size[1]
    sh.bind()
    sh.uniform_float("rect",((l0+x*sx)*dx-1,(b0+y*sy)*dy-1,w*sx*dx,h*sy*dy))
    sh.uniform_float("mapping",(l0+x*sx,b0+y*sy,sx,sy))
    sh.uniform_sampler("picture",state["output"])
    sh.uniform_float("dark", (*theme.transparent_checker_primary, theme.transparent_checker_size))
    sh.uniform_float("light", (*theme.transparent_checker_secondary, 1.))
    gpu.state.blend_set("ALPHA")
    quad.draw(sh)
