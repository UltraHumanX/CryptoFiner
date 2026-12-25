"""Cycles light deltas in Blender's draw context, before the display transform."""

from collections import OrderedDict
import weakref

import gpu
from gpu_extras.batch import batch_for_shader


_INPUT_BYTES = 256 << 20
_TARGET_BYTES = 288 << 20


def _program(cache):
    if "light_program" not in cache:
        info = gpu.types.GPUShaderCreateInfo()
        info.vertex_in(0, "VEC2", "pos")
        info.fragment_out(0, "VEC4", "frag")
        info.sampler(0, "FLOAT_2D", "previousImage")
        info.sampler(1, "FLOAT_2D", "contributionMap")
        info.sampler(2, "FLOAT_2D", "coverageMap")
        info.push_constant("IVEC2", "cropOrigin")
        info.push_constant("VEC3", "gainDelta")
        info.vertex_source("void main(){ gl_Position=vec4(pos*2.-1.,0.,1.); }")
        info.fragment_source("""
            void main(){
                ivec2 pixel=ivec2(gl_FragCoord.xy);
                frag=texelFetch(previousImage,pixel,0);
                ivec2 p=pixel-cropOrigin;
                if(any(lessThan(p,ivec2(0))) || any(greaterThanEqual(p,textureSize(coverageMap,0)))) return;
                float coverage=texelFetch(coverageMap,p,0).r;
                if(coverage>0.){
                    vec3 weighted=texelFetch(contributionMap,p,0).rgb*gainDelta;
                    frag.rgb+=weighted*coverage;
                }
            }""")
        shader = gpu.shader.create_from_info(info)
        quad = batch_for_shader(shader, "TRIS", {"pos": ((0, 0), (1, 0), (1, 1),
                                                        (0, 0), (1, 1), (0, 1))})
        cache["light_program"] = shader, quad
    return cache["light_program"]


def _resources(state, cache, session):
    base = state["light_base_tex"]
    x, y = state["offset"]
    w, h = base.width, base.height
    width, height = state["size"]
    if (session is None or session.mixer.base.shape != (height, width, 4)
            or x < 0 or y < 0 or x+w > width or y+h > height):
        raise ValueError("Light preview source and viewport do not match")
    # Do not keep a previous render's CPU planes alive through the draw cache.
    generation = state.get("version"), id(session)
    pool = cache.get("light_inputs")
    if pool is None or pool["mixer"]() is not session.mixer or pool["generation"] != generation:
        pool = dict(mixer=weakref.ref(session.mixer), generation=generation, token=object(),
                    inputs=OrderedDict(), used=0)
        cache["light_inputs"] = pool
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
        sizes[key, box] = 16*pixels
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
            texture = _texture(session.mixer.contribution(identity, (slice(y0, y1), slice(x0, x1))))
        else:
            mask, (ys, xs) = session.masks[identity]
            bottom = session.mixer.base.shape[0] - ys.stop
            texture = _texture(mask[::-1][y0-bottom:y1-bottom, x0-xs.start:x1-xs.start], "R32F")
        inputs[tag] = size, texture
        pool["used"] += size
    return inputs


def _targets(work, count):
    base = work["base"]
    size = base.width, base.height
    if count * size[0] * size[1] * 16 > _TARGET_BYTES:
        raise MemoryError("Light preview framebuffer budget exceeded")
    while len(work["targets"]) < count:
        texture = gpu.types.GPUTexture(size, format="RGBA32F")
        work["targets"].append((texture, gpu.types.GPUFrameBuffer(color_slots=(texture,))))
    return work["targets"]


def warm(state, cache, session, index, key):
    """Prime one visible term without changing the last mixed result."""
    pool, work = _resources(state, cache, session)
    box = _crop(state, session, index)
    if box is None:
        return
    _program(cache)
    _targets(work, 1)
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
    shader, quad = _program(cache)
    x, y = work["origin"]
    viewport = gpu.state.viewport_get()
    work["edits"] = work["visible"] = ()
    try:
        gpu.state.blend_set("NONE")
        for n in range(start, len(visible)):
            index, key, delta, box = visible[n]
            target, fb = targets[n % 2]
            with fb.bind():
                gpu.state.viewport_set(0, 0, base.width, base.height)
                shader.bind()
                shader.uniform_sampler("previousImage", source)
                shader.uniform_sampler("contributionMap", inputs[key, box][1])
                shader.uniform_sampler("coverageMap", inputs[index, box][1])
                shader.uniform_int("cropOrigin", (box[0]-x, box[1]-y))
                shader.uniform_float("gainDelta", delta)
                quad.draw(shader)
            source = target
    finally:
        gpu.state.viewport_set(*viewport)
    work["edits"], work["visible"] = edits, visible
    return source
