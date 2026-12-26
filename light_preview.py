"""Cycles light deltas in Blender's draw context, before the display transform."""

from collections import OrderedDict
import math
import weakref

import gpu
from gpu_extras.batch import batch_for_shader

from .selection_colors import LIMIT as _MAX_RULES, MIN_ALPHA


_INPUT_BYTES = 256 << 20
_TARGET_BYTES = 288 << 20
SELECTION_PLANES = ("Diffuse Color", "Diffuse Direct", "Diffuse Indirect")


def _program(cache, selection=False):
    key = "selection_program" if selection else "light_program"
    if key not in cache:
        info = gpu.types.GPUShaderCreateInfo()
        info.vertex_in(0, "VEC2", "pos")
        info.fragment_out(0, "VEC4", "frag")
        info.sampler(0, "FLOAT_2D", "previousImage")
        info.sampler(2, "FLOAT_2D", "coverageMap")
        info.push_constant("IVEC2", "cropOrigin")
        if selection:
            info.sampler(1, "FLOAT_2D", "albedoMap")
            info.sampler(3, "FLOAT_2D", "directMap")
            info.sampler(4, "FLOAT_2D", "indirectMap")
            info.push_constant("VEC3", "directGain")
            info.push_constant("VEC3", "indirectGain")
            info.push_constant("INT", "ruleCount")
            info.typedef_source("struct SelectionRules { vec4 data[%d]; };" % (3*_MAX_RULES))
            info.uniform_buf(0, "SelectionRules", "rules")
            contribution = """
                float peak(vec3 c){ return max(c.r,max(c.g,c.b)); }
                vec3 contribution(ivec2 p){
                    vec4 film=texelFetch(albedoMap,p,0);
                    if(film.a<=%s) return vec3(0.);
                    vec3 a=film.rgb;
                    vec3 root=sqrt(max(a,vec3(0.))/film.a);
                    float scale=max(peak(a),0.);
                    vec3 delta=vec3(0.);
                    for(int i=0;i<ruleCount;i++){
                        vec4 center=rules.data[3*i];
                        vec4 shift=rules.data[3*i+1];
                        float amount=rules.data[3*i+2].x;
                        float d=distance(root,center.rgb);
                        float w=clamp((center.w-d)/shift.w,0.,1.)*amount;
                        delta=mix(delta,max(-a,shift.rgb*scale),w);
                    }
                    return delta*(texelFetch(directMap,p,0).rgb*directGain
                                 +texelFetch(indirectMap,p,0).rgb*indirectGain);
                }""" % MIN_ALPHA
        else:
            info.sampler(1, "FLOAT_2D", "contributionMap")
            info.push_constant("VEC3", "gainDelta")
            contribution = """
                vec3 contribution(ivec2 p){
                    return texelFetch(contributionMap,p,0).rgb*gainDelta;
                }"""
        info.vertex_source("void main(){ gl_Position=vec4(pos*2.-1.,0.,1.); }")
        info.fragment_source(contribution + """
            void main(){
                ivec2 pixel=ivec2(gl_FragCoord.xy);
                frag=texelFetch(previousImage,pixel,0);
                ivec2 p=pixel-cropOrigin;
                if(any(lessThan(p,ivec2(0))) || any(greaterThanEqual(p,textureSize(coverageMap,0)))) return;
                float coverage=texelFetch(coverageMap,p,0).r;
                if(coverage>0.) frag.rgb+=contribution(p)*coverage;
            }""")
        shader = gpu.shader.create_from_info(info)
        quad = batch_for_shader(shader, "TRIS", {"pos": ((0, 0), (1, 0), (1, 1),
                                                        (0, 0), (1, 1), (0, 1))})
        cache[key] = shader, quad
    return cache[key]


def _bind_selection(cache, shader, inputs, box, payload):
    direct, indirect, rules = payload
    if len(rules) > _MAX_RULES:
        raise ValueError("Too many selection rules")
    # Three std140 vec4s per rule, independent of render and mask dimensions.
    values = []
    for source, target, tolerance, softness, amount in rules:
        peak = max(.001, *source)
        values.extend(math.sqrt(c) for c in source)
        values.append(tolerance + softness)
        values.extend((b-a)/peak for a, b in zip(source, target))
        values.extend((softness, amount, 0., 0., 0.))
    values.extend([0.] * (12*_MAX_RULES-len(values)))
    data = gpu.types.Buffer("FLOAT", len(values), values)
    if "selection_buffer" in cache:
        cache["selection_buffer"].update(data)
    else:
        cache["selection_buffer"] = gpu.types.GPUUniformBuf(data)
    shader.uniform_block("rules", cache["selection_buffer"])
    shader.uniform_int("ruleCount", len(rules))
    shader.uniform_float("directGain", direct)
    shader.uniform_float("indirectGain", indirect)
    for sampler, name in zip(("albedoMap", "directMap", "indirectMap"), SELECTION_PLANES):
        shader.uniform_sampler(sampler, inputs[name, box][1])


def _input_pool(cache, session, version):
    # Do not keep a previous render's CPU planes alive through the draw cache.
    generation = version, id(session)
    pool = cache.get("light_inputs")
    if pool is None or pool["mixer"]() is not session.mixer or pool["generation"] != generation:
        pool = dict(mixer=weakref.ref(session.mixer), generation=generation, token=object(),
                    inputs=OrderedDict(), used=0)
        cache["light_inputs"] = pool
    return pool


def _resources(state, cache, session):
    base = state["light_base_tex"]
    x, y = state["offset"]
    w, h = base.width, base.height
    width, height = state["size"]
    if (session is None or session.mixer.base.shape != (height, width, 4)
            or x < 0 or y < 0 or x+w > width or y+h > height):
        raise ValueError("Light preview source and viewport do not match")
    pool = _input_pool(cache, session, state.get("version"))
    work = state.get("light_work")
    if (work is None or work["token"] is not pool["token"] or work["base"] is not base
            or work["origin"] != (x, y)):
        work = dict(token=pool["token"], base=base, origin=(x, y), targets=[], edits=())
        state["light_work"] = work
    return pool, work


def _crop(state, session, index):
    if not 0 <= index < len(session.masks):
        raise ValueError("Invalid light mask index")
    _, (ys, xs) = session.masks[index]
    x, y = state["offset"]
    base = state["light_base_tex"]
    height = state["size"][1]
    x0, x1 = max(x, xs.start), min(x+base.width, xs.stop)
    y0, y1 = max(y, height-ys.stop), min(y+base.height, height-ys.start)
    return (x0, y0, x1, y1) if x0 < x1 and y0 < y1 else None


def _inputs(pool, session, requests):
    """Reserve the complete working set before upload to prevent eviction loops."""
    sizes = {}
    for index, key, box in requests:
        x0, y0, x1, y1 = box
        pixels = (x1-x0)*(y1-y0)
        if key is not None:
            for plane in SELECTION_PLANES if key == "selection" else (key,):
                sizes[plane, box] = 16*pixels
        sizes[index, box] = 4*pixels
    if sum(sizes.values()) > _INPUT_BYTES:
        raise MemoryError("Light preview input budget exceeded")
    inputs = pool["inputs"]
    needed = 0
    for tag, size in sizes.items():
        if tag in inputs:
            inputs.move_to_end(tag)
        else:
            needed += size
    while pool["used"] + needed > _INPUT_BYTES:
        _, (size, _) = inputs.popitem(last=False)
        pool["used"] -= size
    for tag, size in sizes.items():
        if tag in inputs:
            continue
        from .drag_preview import _texture
        identity, (x0, y0, x1, y1) = tag
        if isinstance(identity, str):
            pack = session.mixer.diffuse if identity in SELECTION_PLANES else session.mixer.contribution
            window = slice(y0, y1), slice(x0, x1)
            pixels = pack(identity, window)
            if identity not in SELECTION_PLANES:
                # The delta shader uses only RGB. Solo also needs the original
                # film alpha to apply the view transform in straight color.
                pixels[..., 3] = session.mixer.base[window][..., 3]
            texture = _texture(pixels)
        else:
            mask, (ys, xs) = session.masks[identity]
            bottom = session.mixer.base.shape[0] - ys.stop
            texture = _texture(mask[::-1][y0-bottom:y1-bottom, x0-xs.start:x1-xs.start], "R32F")
        inputs[tag] = size, texture
        pool["used"] += size
    return inputs


def _solo_program(cache, colorspace):
    from . import raw_preview
    from .drag_preview import _compile_preview
    if cache.get("solo_space") != colorspace:
        info = gpu.types.GPUShaderCreateInfo()
        info.vertex_in(0, "VEC2", "pos")
        info.fragment_out(0, "VEC4", "frag")
        info.sampler(0, "FLOAT_2D", "passMap")
        info.sampler(1, "FLOAT_2D", "coverageMap")
        info.push_constant("VEC4", "rect")
        info.push_constant("VEC4", "mapping")
        info.push_constant("VEC4", "gainGamma")
        info.vertex_source("void main(){ gl_Position=vec4(rect.xy+pos*rect.zw,0.,1.); }")
        code, textures = raw_preview.shader_source(info, colorspace)
        info.fragment_source(code + """
            void main(){
                // Match the Image Editor texel centres. Show the weighted
                // contribution over black, without changing the Viewer.
                ivec2 p=ivec2(floor((gl_FragCoord.xy-mapping.xy)/mapping.zw));
                frag=vec4(0.,0.,0.,1.);
                if(any(lessThan(p,ivec2(0))) || any(greaterThanEqual(p,textureSize(passMap,0)))) return;
                float coverage=texelFetch(coverageMap,p,0).r;
                vec4 film=texelFetch(passMap,p,0);
                if(coverage<=0. || film.a<=0.) return;
                vec3 rgb=film.rgb*gainGamma.rgb*coverage/film.a;
                vec3 viewed=cfView(vec4(rgb,1.)).rgb;
                vec3 displayRGB=pow(max(viewed,vec3(0.)),vec3(gainGamma.a))*film.a;
                frag.rgb=pow(displayRGB,vec3(2.2));
            }""")
        shader = _compile_preview(info)
        quad = batch_for_shader(shader, "TRIS", {"pos": ((0, 0), (1, 0), (1, 1),
                                                         (0, 0), (1, 1), (0, 1))})
        cache["solo_program"] = shader, quad, raw_preview.gpu_resources(textures)
        cache["solo_space"] = colorspace
    return cache["solo_program"]


def draw_solo(cache, session, version, index, key, gain, scene, frame, size):
    """Draw only the held object's pass using the same immutable planes as mix."""
    from . import raw_preview
    colorspace = raw_preview.key(scene)
    if colorspace is None:
        raise ValueError("Missing display transform")
    h, w = session.mixer.base.shape[:2]
    _, (ys, xs) = session.masks[index]
    box = xs.start, h-ys.stop, xs.stop, h-ys.start
    l, b, r, t = frame
    sx, sy = (r-l)/w, (t-b)/h
    if sx <= 0 or sy <= 0:
        return
    pool = _input_pool(cache, session, version)
    inputs = _inputs(pool, session, [(index, key, box)])
    shader, quad, resources = _solo_program(cache, colorspace)
    settings = scene.crypto_color
    exposure = 2. ** settings.scene_exposure
    dx, dy = 2/size[0], 2/size[1]
    shader.bind()
    shader.uniform_float("rect", ((l+.5)*dx-1, (b+.5)*dy-1, (r-l)*dx, (t-b)*dy))
    shader.uniform_float("mapping", (l+.5+box[0]*sx, b+.5+box[1]*sy, sx, sy))
    shader.uniform_float("gainGamma", (*(v*exposure for v in gain), 1./settings.scene_gamma))
    shader.uniform_sampler("passMap", inputs[key, box][1])
    shader.uniform_sampler("coverageMap", inputs[index, box][1])
    for name, texture in resources.items():
        shader.uniform_sampler(name, texture)
    quad.draw(shader)


def _targets(work, count):
    base = work["base"]
    size = base.width, base.height
    if count * size[0] * size[1] * 16 > _TARGET_BYTES:
        raise MemoryError("Light preview framebuffer budget exceeded")
    while len(work["targets"]) < count:
        texture = gpu.types.GPUTexture(size, format="RGBA32F")
        work["targets"].append((texture, gpu.types.GPUFrameBuffer(color_slots=(texture,))))
    return work["targets"]


def warm_next(state, cache, session, index, keys):
    """Prime one missing plane in the largest resident priority prefix."""
    cache.pop("light_warming", None)
    pool, work = _resources(state, cache, session)
    box = _crop(state, session, index)
    if box is None:
        return False
    x0, y0, x1, y1 = box
    pixels = (x1-x0)*(y1-y0)
    # One shared R32F mask plus RGBA32F planes. Touch higher priorities
    # before inserting so a lower priority never evicts a preferred plane.
    capacity = (_INPUT_BYTES // pixels - 4) // 16
    inputs = pool["inputs"]
    missing = None
    pending = 0
    for key in keys[:max(0, capacity)]:
        if not work["targets"] or (index, box) not in inputs or (key, box) not in inputs:
            pending += 1
            if missing is None:
                missing = key
        if (key, box) in inputs:
            inputs.move_to_end((key, box))
    if missing is None:
        return False
    warm(state, cache, session, index, missing)
    if pending > 1:
        cache["light_warming"] = id(session), index
    return True


def warm(state, cache, session, index, key, *, split=False):
    """Prime one term, returning True if its RGB plane still needs a draw."""
    pool, work = _resources(state, cache, session)
    box = _crop(state, session, index)
    if box is None:
        return
    _program(cache, key in SELECTION_PLANES or key == "selection")
    _targets(work, 1)
    if split and (index, box) not in pool["inputs"]:
        # A curve grab may coincide with Blender starting a composite. Keep
        # the large RGBA upload off that first frame, even on a cold GPU.
        _inputs(pool, session, [(index, None, box)])
        return True
    _inputs(pool, session, [(index, key, box)])


def mix(state, cache, session, edits):
    """Return a bottom-up RGBA32F underlay. The base is never a draw target."""
    base = state["light_base_tex"]
    if not edits:
        return base
    pool, work = _resources(state, cache, session)
    previous = work["edits"]
    if edits == previous:
        return work["targets"][(len(work["visible"])-1) % 2][0]
    visible = tuple((index, key, delta, box) for index, key, delta in edits
                    if any(delta) and (box := _crop(state, session, index)) is not None)
    if not visible:
        return base
    # The last two prefixes survive ping-pong. Moving the final slider usually
    # needs just one draw, even when many other objects have adjustments.
    old = work.get("visible", ())
    start = 0
    for n in (len(old), len(old)-1):
        if n > 0 and visible[:n] == old[:n]:
            start = n
            break
    targets = _targets(work, min(2, len(visible)))
    source = targets[(start-1) % 2][0] if start else base
    if start == len(visible):
        return source
    inputs = _inputs(pool, session, [(i, k, box) for i, k, _, box in visible[start:]])
    x, y = work["origin"]
    viewport = gpu.state.viewport_get()
    work["edits"] = work["visible"] = ()
    try:
        gpu.state.blend_set("NONE")
        for n in range(start, len(visible)):
            index, key, delta, box = visible[n]
            shader, quad = _program(cache, key == "selection")
            target, fb = targets[n % 2]
            with fb.bind():
                # Only the last term changed. Its previous target still holds
                # the identical prefix outside this box. The shader fetches by
                # absolute fragment coordinates, including in an offset viewport.
                if (n == start == len(visible) - 1 and len(old) == len(visible)
                        and old[n][3] == box and gpu.platform.backend_type_get() == "VULKAN"):
                    gpu.state.viewport_set(box[0]-x, box[1]-y, box[2]-box[0], box[3]-box[1])
                else:
                    gpu.state.viewport_set(0, 0, base.width, base.height)
                shader.bind()
                shader.uniform_sampler("previousImage", source)
                shader.uniform_sampler("coverageMap", inputs[index, box][1])
                shader.uniform_int("cropOrigin", (box[0]-x, box[1]-y))
                if key == "selection":
                    _bind_selection(cache, shader, inputs, box, delta)
                else:
                    shader.uniform_sampler("contributionMap", inputs[key, box][1])
                    shader.uniform_float("gainDelta", delta)
                quad.draw(shader)
            source = target
    finally:
        gpu.state.viewport_set(*viewport)
    work["edits"], work["visible"] = edits, visible
    return source
