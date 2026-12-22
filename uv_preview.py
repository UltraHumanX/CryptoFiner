"""MapUV sampling for the full-resolution affine drag preview."""
import math
import weakref
from collections import OrderedDict

import bpy
import gpu
import numpy as np

from . import ops

# Keep a crop and a full-frame window within the original shared memory budget.
# Stationary fills are prepared together before the first GPU bind.
_uv_window=None
_full_window=None
_sources=OrderedDict()
_source_version=None
_SOURCE_LIMIT=256*1024**2


def clear_sources():
    global _source_version,_uv_window,_full_window
    _uv_window=_full_window=None
    _sources.clear()
    _source_version=None


def _trim_sources(extra):
    used=sum(v[1] for v in _sources.values())+extra
    if _full_window is not None:used+=_full_window[4]
    while _sources and used>_SOURCE_LIMIT:
        used-=_sources.popitem(last=False)[1][1]
    return used<=_SOURCE_LIMIT


def _source_texture(image,byte):
    global _source_version
    if _source_version!=ops.mask_map_version:
        clear_sources()
        _source_version=ops.mask_map_version
    if not byte:
        return gpu.texture.from_image(image)
    key=(image.as_pointer(),tuple(image.size),image.colorspace_settings.name,image.alpha_mode,image.filepath,byte)
    if image.is_dirty:
        _sources.pop(key,None)
    if not image.is_dirty and key in _sources:
        _sources.move_to_end(key)
        return _sources[key][0]
    pixels=np.empty(len(image.pixels),np.float32)
    image.pixels.foreach_get(pixels)
    buf=gpu.types.Buffer('FLOAT',pixels.size,pixels)
    texture=gpu.types.GPUTexture(tuple(image.size),format='RGBA8',data=buf)
    if not image.is_dirty:
        size=int(image.size[0])*int(image.size[1])*4
        if _trim_sources(size):
            _sources[key]=(texture,size)
    return texture


def image_updates(depsgraph):
    changed={(update.id.original or update.id).as_pointer() for update in depsgraph.updates
             if isinstance(update.id,bpy.types.Image) and update.id.type not in {'COMPOSITING','RENDER_RESULT'}}
    if changed:
        for key in list(_sources):
            if key[0] in changed:
                _sources.pop(key,None)
    return bool(changed)


def transform(g):
    angle = math.radians(g.image_rotation)
    k = 100.0 / g.image_scale
    a, b = math.cos(angle) * k, math.sin(angle) * k
    x, y = 0.5 + g.image_x / 100, 0.5 + g.image_y / 100
    return a, b, 0.5-a*x-b*y, 0.5+b*x-a*y


def configure(info):
    info.sampler(3, "FLOAT_2D", "fillUV")
    info.sampler(4, "FLOAT_2D", "fillImage")
    info.sampler(6, "FLOAT_2D", "fillKernel")
    info.push_constant("FLOAT", "fillHalf")
    info.push_constant("FLOAT", "fillByte")
    info.push_constant("FLOAT", "acesCG")


SOURCE = """
float fillQuantize(float x) {
    if (fillHalf == 0.) return x;
    // AUTO stores the UV result and intermediate colors at half precision.
    if (abs(x) < 0.00006103515625) {
        return sign(x)*floor(abs(x)*16777216.)/16777216.;
    }
    return uintBitsToFloat(floatBitsToUint(x) & 0xffffe000u);
}
vec4 fillQuantize4(vec4 p) {
    return vec4(fillQuantize(p.r), fillQuantize(p.g),
                fillQuantize(p.b), fillQuantize(p.a));
}
vec4 fillTexel(ivec2 p) {
    if (any(lessThan(p,ivec2(0))) ||
        any(greaterThanEqual(p,textureSize(fillImage,0)))) return vec4(0.);
    vec4 value = texelFetch(fillImage,p,0);
    // Read byte sRGB exactly. Display textures can have a second rounding
    // in a non-Rec709 working space, particularly visible in dark colors.
    if (fillByte != 0.) {
        vec3 rgb = value.rgb;
        if (fillByte==1.) rgb = mix(rgb/12.92,pow((rgb+.055)/1.055,vec3(2.4)),step(vec3(.04045),rgb));
        // Non-Color values are already data in the working-space channels.
        if (acesCG>0. && fillByte!=3.) rgb = mat3(.61309737,.07019365,.02061560,
                                  .33952257,.91635388,.10956997,
                                  .04737889,.01345195,.86981446)*rgb;
        value.rgb = rgb*value.a;
    }
    value = fillQuantize4(value);
    return value;
}
vec4 sampleFill(ivec2 texel, vec4 transform) {
    vec3 v = texelFetch(fillUV,texel,0).xyz;
    vec2 coord = vec2(fillQuantize(dot(v.xy,transform.xy)+transform.z),
                      fillQuantize(dot(v.xy,vec2(-transform.y,transform.x))+transform.w));
    vec2 pos = coord*vec2(textureSize(fillImage,0))-.5;
    // Bilinear sampler with transparent extension on both axes.
    if (any(lessThanEqual(pos,vec2(-1.))) ||
        any(greaterThanEqual(pos,vec2(textureSize(fillImage,0))))) return vec4(0.);
    ivec2 i = ivec2(floor(pos));
    // MapUV uses native filtering. Some GPUs round the four combined
    // weights even when both axis fractions are exact. Sample one basis
    // vector per corner to recover this device's actual bilinear weights.
    vec2 f = fract(pos);
    vec4 a = fillTexel(i), b = fillTexel(i+ivec2(1,0));
    vec4 c = fillTexel(i+ivec2(0,1)), d = fillTexel(i+ivec2(1,1));
    vec4 p;
    if (fillHalf != 0.) {
        vec4 t = textureLod(fillKernel,(f+.5)*.5,0.);
        p = a*t.x + b*t.y + c*t.z + d*t.w;
    } else {
        p = mix(mix(a,b,f.x),mix(c,d,f.x),f.y);
    }
    p = fillQuantize4(p*fillQuantize(v.z));
    if (p.a == 0.) return vec4(0.);
    // The compositor unpremultiplies after MapUV and then converts to sRGB.
    vec3 linear = vec3(fillQuantize(p.r/p.a),fillQuantize(p.g/p.a),fillQuantize(p.b/p.a));
    // Blender 5.3 Color.from_scene_linear_to_rec709_linear basis in ACEScg.
    if (acesCG>0.) linear = mat3(1.70505095,-.13025630,-.02400335,
                                -.62179118,1.14080465,-.12896927,
                                -.08325812,-.01054782,1.15297246)*linear;
    vec3 magnitude = abs(linear);
    vec3 color = sign(linear)*mix(magnitude*12.92,
                                1.055*pow(magnitude,vec3(1./2.4))-.055,
                                step(vec3(.0031308), magnitude));
    return fillQuantize4(vec4(color,p.a));
}
"""


def prepare(state, g):
    """Keep only the ROI UVs and static source texture for this drag."""
    uv, valid = ops.uv_pass, getattr(ops, "uv_valid", None)
    image = g.image
    width, height = state["size"]
    if uv is None or uv.shape != (height, width, 2) or valid is None or valid.shape != (height, width):
        return False
    if (image is None or image.source not in {"FILE", "GENERATED"}
            or image.type not in {"IMAGE", "UV_TEST"} or image.is_multiview
            or bpy.data.colorspace.working_space not in {"Linear Rec.709","ACEScg"}):
        return False
    # GPU image textures convert byte sRGB to linear as sampled. Float image
    # buffers are already premultiplied in Blender's working color space.
    space = image.colorspace_settings.name
    non_color = space in {"Non-Color", "Non-Color Data"}
    if (space not in {"sRGB", "Linear Rec.709"} and not non_color
            or image.is_float and space != "Linear Rec.709"
            or image.alpha_mode == "CHANNEL_PACKED"):
        return False
    iw, ih = image.size
    h, w = state["weight"].shape
    # Byte images are uploaded as RGBA8, not RGBA32F. Budget the actual
    # resident texture separately from the transient float upload buffer.
    # A full 4K RGBA byte image needs 64 MiB on the GPU and 256 MiB staging.
    image_bytes = iw * ih * (16 if image.is_float else 4)
    staging_bytes = 0 if image.is_float else iw * ih * 16
    if (not iw or not ih or image.channels != 4
            or state["weight"].size*52 + image_bytes > 384*1024**2
            or staging_bytes > 256*1024**2):
        return False
    global _uv_window,_full_window,_source_version
    if _source_version!=ops.mask_map_version:
        clear_sources()
        _source_version=ops.mask_map_version
    x, y = state["offset"]
    key=(x,y,w,h)
    full=key==(0,0,width,height)
    cached=_full_window if full else _uv_window
    if (cached is not None and cached[0]==key
            and cached[1]() is uv and cached[2]() is valid):
        window=cached[3]
    else:
        roi = np.empty((h, w, 4), np.float32)
        roi[..., :2] = uv[y:y+h, x:x+w]
        roi[..., 2] = valid[y:y+h, x:x+w]
        roi[..., 3] = 0.
        if not np.isfinite(roi).all():
            return False
        window={"data":roi}
        if full and roi.nbytes<=64*1024**2:
            _full_window=(key,weakref.ref(uv),weakref.ref(valid),window,roi.nbytes)
            _trim_sources(0)
        elif not full and roi.nbytes<=32*1024**2:
            _uv_window=(key,weakref.ref(uv),weakref.ref(valid),window)
    state["fill_source"] = image
    state["fill_byte"] = 0 if image.is_float else (3 if non_color else 1 if space=="sRGB" else 2)
    state["fill_window"] = window
    return True


def bind(shader, state):
    if "fill_uv_tex" not in state:
        basis = gpu.types.Buffer("FLOAT",16,np.eye(4,dtype=np.float32).ravel())
        kernel = gpu.types.GPUTexture((2,2),format="RGBA16F",data=basis)
        kernel.filter_mode(True)
        state["fill_kernel"] = kernel
        window=state.pop("fill_window")
        if "texture" not in window:
            data=window["data"]
            h, w = data.shape[:2]
            buffer = gpu.types.Buffer("FLOAT",data.size,data.ravel())
            window["texture"]=gpu.types.GPUTexture((w,h),format="RGBA32F",data=buffer)
            del window["data"]
        state["fill_uv_tex"]=window["texture"]
        src = state.pop("fill_source")
        state["fill_image_tex"] = _source_texture(src,state["fill_byte"])
    shader.uniform_float("acesCG",float(bpy.data.colorspace.working_space=="ACEScg"))
    shader.uniform_float("fillByte", float(state["fill_byte"]))
    shader.uniform_float("fillHalf", float(state["half_coords"]))
    shader.uniform_sampler("fillUV", state["fill_uv_tex"])
    shader.uniform_sampler("fillImage", state["fill_image_tex"])
    shader.uniform_sampler("fillKernel", state["fill_kernel"])


def sample_stationary(state, cache, target, position):
    """Evaluate a stationary Map UV once, with the same sampler as the edit."""
    if 'uv_stationary' not in cache:
        from gpu_extras.batch import batch_for_shader
        info = gpu.types.GPUShaderCreateInfo()
        info.vertex_in(0,'VEC2','pos')
        info.fragment_out(0,'VEC4','frag')
        info.push_constant('VEC4','transform')
        info.push_constant('FLOAT','amount')
        info.sampler(7,'FLOAT_2D','maskMap')
        info.push_constant('INT','hasMask')
        info.push_constant('IVEC2','atlasOrigin')
        configure(info)
        info.vertex_source('void main(){ gl_Position=vec4(pos*2.-1.,0.,1.); }')
        info.fragment_source(SOURCE + '''void main(){
            ivec2 pixel=ivec2(gl_FragCoord.xy)-atlasOrigin;
            frag=sampleFill(pixel,transform);
            frag.a*=amount*(hasMask!=0 ? texelFetch(maskMap,pixel,0).r : 1.);
        }''')
        shader = gpu.shader.create_from_info(info)
        quad = batch_for_shader(shader,'TRIS',{'pos':((0,0),(1,0),(1,1),(0,0),(1,1),(0,1))})
        cache['uv_stationary'] = shader,quad
    shader,quad = cache['uv_stationary']
    h,w = state['weight'].shape
    fb = gpu.types.GPUFrameBuffer(color_slots=(target,))
    mask = state.pop('mask',None)
    mask_tex = gpu.types.GPUTexture((w,h),format='R32F',
        data=gpu.types.Buffer('FLOAT',mask.size,mask.ravel())) if mask is not None else None
    with fb.bind():
        gpu.state.viewport_set(*position,w,h)
        gpu.state.blend_set('NONE')
        shader.bind()
        bind(shader,state)
        shader.uniform_float('transform',state['uv'])
        shader.uniform_float('amount',state['amount'])
        shader.uniform_int('hasMask',int(mask is not None))
        shader.uniform_int('atlasOrigin',position)
        shader.uniform_sampler('maskMap',mask_tex if mask_tex is not None else state['fill_uv_tex'])
        quad.draw(shader)
