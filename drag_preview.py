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


def _weight(settings, index, layer, alpha, *, unit=False):
    item = settings.items[index]
    g = item.layers[layer]
    strength = 1. if unit else _opacity(g)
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
    # RGB, position and per-point opacity. Never resample to a fixed LUT.
    if g.paint == "IMAGE":
        return ((0.,0.,0.,0.,g.opacity/100),)
    points = grade.gradient_points(g)
    if g.paint == "SOLID":
        points = points[:1]
    return tuple((*color, position, opacity*g.opacity/100)
                 for _, position, color, opacity in points)


def _paint_below(rgb, g, mask, box, size, x, y, half):
    """Evaluate a stationary Normal fill once, in its intersection with the edit."""
    if g.mode != "NORMAL" or g.paint not in {"SOLID","GRADIENT"}:
        return False
    ramp = _ramp(g)
    color = np.array(ramp[0][:3],np.float32)
    opacity = ramp[0][4]
    if len(ramp)>1:
        if g.kind not in {"LINEAR","RADIAL"}:
            return False
        cx,cy,dx,dy = _line(g,box,size)
        u = np.arange(x.start,x.stop,dtype=np.float32)+.5
        v = size[1]-.5-np.arange(y.start,y.stop,dtype=np.float32)[:,None]
        if half:
            for coord,length in ((u,size[0]),(v,size[1])):
                coord /= length
                coord.view(np.uint32)[:] &= np.uint32(0xffffe000)
                coord *= length
        u -= cx
        v -= cy
        t = (np.hypot(u,v)*(2*np.hypot(dx,dy)) if g.kind=="RADIAL" else u*dx+v*dy+.5)
        np.clip(t,0,1,out=t)
        for start,end in zip(ramp,ramp[1:]):
            part = np.clip((t-start[3])/max(end[3]-start[3],1e-4),0,1)
            color = color + part[...,None]*(np.array(end[:3],np.float32)-color)
            opacity = opacity + part*(end[4]-start[4])
    rgb += (color-rgb)*(mask*opacity)[...,None]
    return True


def _under(settings,index,layer,alpha,window,half):
    """Recover the layer input from the clean display and preceding fills.
    Reject any correction not represented by this model, including off-ROI
    light edits that may feed globally sampled effects.
    """
    src = ops.preview_source
    if (src is None or src[0] != (settings.grade_view,settings.grade_look,settings.scene_exposure,settings.scene_gamma)
            or settings.g_temperature or settings.g_tint or settings.g_exposure or settings.g_hue
            or settings.g_saturation != 1 or settings.vignette or settings.glare or grade._tones_in_use(settings)
            or settings.grad1.enabled or settings.grad2.enabled or any(g.enabled for g in settings.layers)):
        return None
    for item in settings.items:
        if item.enabled and (item.temperature or item.tint or item.exposure or grade._material_tint(item)
                             or item.fill or item.hue or item.saturation!=1):
            return None
    y,x = window
    size = alpha.shape[::-1]
    under = src[1][window].copy()
    for i,item in enumerate(settings.items):
        if i>index:
            break
        layers = list(item.layers)
        if i==index:
            layers = layers[:layer]
        if not item.enabled or not item.stack_opacity:
            continue
        if item.fill_type=="GRADIENT" or item.grad1.enabled or item.grad2.enabled:
            return None
        layers = [g for g in layers if g.enabled and g.opacity and (g.paint!="IMAGE" or g.image)]
        if not layers:
            continue
        result = _coverage(item,alpha)
        if result is None:
            return None
        factor,(yy,xx) = result
        rows = slice(max(y.start,yy.start),min(y.stop,yy.stop))
        cols = slice(max(x.start,xx.start),min(x.stop,xx.stop))
        if rows.start>=rows.stop or cols.start>=cols.stop:
            continue
        mask = factor[rows.start-yy.start:rows.stop-yy.start,cols.start-xx.start:cols.stop-xx.start]
        if not mask.any():
            continue
        if item.stack_mode != "PASS":
            return None
        rgb = under[rows.start-y.start:rows.stop-y.start,cols.start-x.start:cols.stop-x.start,:3]
        before = rgb.copy() if i!=index and item.stack_opacity!=100 else None
        for g in layers:
            if not _paint_below(rgb,g,mask,item.bbox,size,cols,rows,half):
                return None
        if before is not None:
            rgb[:] = before+(rgb-before)*(item.stack_opacity/100)
    return np.ascontiguousarray(under[::-1])


def begin(context, ui, g, path=None):
    ui.drag_preview = None
    scene = context.scene
    settings = scene.crypto_color
    control = path is not None
    path = path if control else ui.edit
    if (not path or path[0] != "mask" or not isinstance(path[-1], str) or not path[-1].startswith("layer:")
            or not g.enabled or g.mode!="NORMAL" or (g.paint=="GRADIENT" and g.kind not in {"LINEAR","RADIAL"})
            or (not control and g.paint!="GRADIENT")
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
    needs_under = control or _opacity(g) is None
    if grade._material_tint(settings.items[index]) == g:
        return
    result = _weight(settings,index,layer,alpha,unit=True)
    if result is None:
        return
    weight, (y,x) = result
    # Two RGBA32F textures and one R32F texture. Bound per-drag GPU memory.
    if weight.size * (52 if needs_under else 36) > 192 * 1024**2:
        return
    half = scene.render.compositor_precision == "AUTO" and scene.render.compositor_device == "GPU"
    under = _under(settings,index,layer,alpha,(y,x),half) if needs_under else None
    if needs_under and under is None:
        return
    ramp = _ramp(g)
    box = tuple(settings.items[index].bbox)
    pixels = np.empty((size[1],size[0],4),np.float32)
    viewer.pixels.foreach_get(pixels.ravel())
    rows = slice(size[1]-y.stop,size[1]-y.start)
    base = pixels[rows,x].copy()
    state = dict(control=control,under=under,path=tuple(path), version=ops.mask_map_version,
        scene=scene.session_uid, revision=grade._compositing["started"],
        # Match the normalized coordinate buffer used by the GPU AUTO Viewer.
        half_coords=(scene.render.compositor_precision == "AUTO"
                     and scene.render.compositor_device == "GPU"),
        box=box, size=size, offset=(x.start,rows.start), base=base,
        weight=np.ascontiguousarray(weight[::-1]), origin=_line(g,box,size),
        shape=int(g.kind == "RADIAL"),
        original_ramp=ramp, ramp=ramp, current=None)
    if g.paint=="IMAGE":
        from . import uv_preview
        if not g.image or not uv_preview.prepare(state,g):
            return
        state["uv"] = state["original_uv"] = uv_preview.transform(g)
    ui.drag_preview = state


def move(scene, ui, g, *, stop=False):
    state = getattr(ui,"drag_preview",None)
    if state is None:
        return False
    if ("released" in state or (not state["control"] and state["path"] != ui.edit) or state["scene"] != scene.session_uid
            or state["version"] != ops.mask_map_version or grade.busy()
            or state["revision"] != grade._compositing["started"]):
        ui.drag_preview = None
        return False
    if stop or state["control"]:
        state["ramp"] = _ramp(g)
    if "uv" in state:
        from . import uv_preview
        state["uv"] = uv_preview.transform(g)
    state["current"] = _line(g,state["box"],state["size"])
    return True


def finish(scene, ui):
    state = getattr(ui,"drag_preview",None)
    ui.drag_preview = None
    if state and "released" not in state and state["current"] is not None and state["scene"] == scene.session_uid:
        if state["control"] or state["original_ramp"] != state["ramp"]:
            grade.request(scene)
        else:
            grade.request_handle(scene,state["path"])
        # Bridge the first compositor job after release without flashing the old frame.
        if grade.busy():
            state["released"] = grade._compositing["finished"]
            ui.drag_preview = state


def _shader(display, uv=False):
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
        info.sampler(5,"FLOAT_2D","underlay")
        if uv:
            from . import uv_preview
            uv_preview.configure(info)
        info.push_constant("VEC2","imageSize")
        for key in ("firstLine","lastLine","params"):
            info.push_constant("VEC4",key)
        ramp_source = """
        vec4 ramp(vec2 pixel, vec4 line, int row, int count) {
            vec2 q = pixel-line.xy;
            float u = dot(q,line.zw);
            float t = clamp(u+0.5,0.,1.);
            if (params.z == 1.) t = clamp(length(q)*length(line.zw)*2.,0.,1.);
            vec4 a = texelFetch(ramps, ivec2(0,row), 0);
            vec3 color = a.rgb;
            float alpha = texelFetch(ramps,ivec2(0,row+2),0).r;
            float prev = alpha;
            for (int i=1; i<count; ++i) {
                vec4 b = texelFetch(ramps, ivec2(i,row), 0);
                float part = clamp((t-a.a)/max(b.a-a.a,0.0001),0.,1.);
                color = mix(color,b.rgb,part);
                float nextAlpha = texelFetch(ramps,ivec2(i,row+2),0).r;
                alpha += part*(nextAlpha-prev);
                prev = nextAlpha;
                a = b;
            }
            return vec4(color,alpha);
        }
        """
        if uv:
            ramp_source = uv_preview.SOURCE + """
            vec4 ramp(vec2 pixel, vec4 line, int row, int count) {
                vec4 p = sampleFill(ivec2(gl_FragCoord.xy),line);
                p.a *= texelFetch(ramps,ivec2(0,row+2),0).r;
                return p;
            }
            """
        info.fragment_source(ramp_source + """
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
            vec4 now = ramp(pixel,lastLine,1,textureSize(ramps,0).x);
            vec4 old = ramp(pixel,firstLine,0,int(params.w));
            vec3 below = texelFetch(underlay,texel,0).rgb;
            vec3 diff = now.a*(now.rgb-below) - old.a*(old.rgb-below);
            // At full coverage there is no downstream attenuation. Compose
            // directly to avoid subtracting two independently rounded samples.
            frag = vec4(p.rgb + p.a*w*diff,p.a);
            if (params.z == 2. && w == 1.)
                frag.rgb = p.a*mix(below,now.rgb,now.a);
        }""")
    sh = gpu.shader.create_from_info(info)
    quad = batch_for_shader(sh,"TRIS",{"pos":((0,0),(1,0),(1,1),(0,0),(1,1),(0,1))})
    return sh,quad


def _upload(state):
    h,w = state["weight"].shape
    for key,fmt in (("base","RGBA32F"),("weight","R32F"),("under","RGBA32F")):
        if state[key] is None:
            continue
        data = state.pop(key)
        buf = gpu.types.Buffer("FLOAT",data.size,data.ravel())
        state[key+"_tex"] = gpu.types.GPUTexture((w,h),format=fmt,data=buf)
    state["output"] = gpu.types.GPUTexture((w,h),format="RGBA32F")
    state["fb"] = gpu.types.GPUFrameBuffer(color_slots=(state["output"],))


def draw(state, cache, frame, size, theme):
    global draws
    uv = "uv" in state
    program = "drag_uv" if uv else "drag_roi"
    if "drag_display" not in cache:
        cache["drag_display"] = _shader(True)
    if program not in cache:
        cache[program] = _shader(False,uv)
    if "output" not in state:
        _upload(state)
    w,h = state["output"].width,state["output"].height
    x,y = state["offset"]
    if state.get("uploaded") != state["ramp"]:
        # During a geometry drag this upload happens just once. Point edits
        # update at most four rows of 17 RGBA32F texels, including crossings.
        ramp = state["ramp"]
        original = state["original_ramp"]
        data = np.zeros((4,len(ramp),4),np.float32)
        for row,points in enumerate((original,ramp)):
            values = np.asarray(points,np.float32)
            data[row,:len(points)] = values[:,:4]
            data[row+2,:len(points),0] = values[:,4]
        buf = gpu.types.Buffer("FLOAT",data.size,data.ravel())
        state["ramp_tex"] = gpu.types.GPUTexture((len(ramp),4),format="RGBA32F",data=buf)
        state["uploaded"] = ramp
    revision = (state["current"],state["ramp"],state.get("uv"))
    if state.get("shown") != revision:
        sh,quad = cache[program]
        with state["fb"].bind():
            gpu.state.viewport_set(0,0,w,h)
            gpu.state.blend_set("NONE")
            sh.bind()
            sh.uniform_float("rect",(-1,-1,2,2))
            sh.uniform_float("imageSize",state["size"] if state["half_coords"] else (0.,0.))
            sh.uniform_float("firstLine",state.get("original_uv",state["origin"]))
            sh.uniform_float("lastLine",state.get("uv",state["current"]))
            sh.uniform_sampler("underlay",state.get("under_tex",state["base_tex"]))
            if uv:
                from . import uv_preview
                uv_preview.bind(sh,state)
            sh.uniform_float("params",(x,y,2 if uv else state["shape"],len(state["original_ramp"])))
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
