"""Run with Blender --background --factory-startup --python-exit-code 1 --python."""
import importlib
from pathlib import Path
import sys
from types import SimpleNamespace

import bpy
import gpu
from gpu_extras.batch import batch_for_shader
import numpy as np


root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root.parent))
preview = importlib.import_module(root.name + ".uv_preview")
gpu.init()
aces = "--acescg" in sys.argv
if aces:
    assert bpy.ops.wm.set_working_color_space(working_space="ACEScg") == {'FINISHED'}
    assert bpy.data.colorspace.working_space == "ACEScg"

# 4K byte sources occupy 64 MiB after upload. The old 16-byte estimate
# rejected even a tiny ROI. Float sources still require the larger budget.
large = bpy.data.images.new("4K byte budget", 4096, 4096, alpha=True)
large.colorspace_settings.name = "sRGB"
preview.ops.uv_pass = np.zeros((8, 8, 2), np.float32)
preview.ops.uv_valid = np.ones((8, 8), np.float32)
budget_state = dict(size=(8, 8), weight=np.ones((8, 8), np.float32), offset=(0, 0))
assert preview.prepare(budget_state, SimpleNamespace(image=large))
large.colorspace_settings.name = "Non-Color"
assert preview.prepare(budget_state, SimpleNamespace(image=large))
assert budget_state["fill_byte"] == 3
# Preserve both UV components bit for bit through cropped, unaligned rows
# and check non-contiguous fallback and the last partial strip.
rng=np.random.default_rng(42)
uv=rng.standard_normal((47,23,2),dtype=np.float32)
uv[2,3]=(-0.,np.finfo(np.float32).smallest_subnormal)
coverage=preview.ops.uv_valid=rng.random((47,23),dtype=np.float32)
for coords in (uv,uv[...,::-1]):
    preview.ops.uv_pass=coords
    state=dict(size=(23,47),weight=coverage[2:45,3:20],offset=(3,2))
    assert preview.prepare(state,SimpleNamespace(image=large))
    packed=state["fill_window"]["data"]
    assert np.array_equal(packed[...,:2].view(np.uint32),coords[2:45,3:20].view(np.uint32))
    assert np.array_equal(packed[...,2],state["weight"]) and not packed[...,3].any()
preview.ops.uv_pass=uv.copy()
preview.ops.uv_pass[44,19,1]=np.inf
assert not preview.prepare(state,SimpleNamespace(image=large))
preview.ops.uv_pass=np.zeros((8,8,2),np.float32)
preview.ops.uv_valid=np.ones((8,8),np.float32)
bpy.data.images.remove(large)
large_float = bpy.data.images.new("4K float budget", 4096, 4096, alpha=True, float_buffer=True)
large_float.colorspace_settings.name = "Linear Rec.709"
assert preview.prepare(budget_state, SimpleNamespace(image=large_float))
assert budget_state["fill_proxy"] == (256,256)
# The 384 MiB bound covers source, proxy and actual destination together.
preview.ops.uv_pass = np.broadcast_to(np.float32(0), (2048,2048,2))
preview.ops.uv_valid = np.broadcast_to(np.float32(1), (2048,2048))
assert not preview.prepare(dict(size=(2048,2048), weight=preview.ops.uv_valid, offset=(0,0)),
                           SimpleNamespace(image=large_float))
bpy.data.images.remove(large_float)

# Transparent green must not bleed into the filtered red texels.
test_image = bpy.data.images.new("UV proxy", 1024, 512, alpha=True)
test_image.alpha_mode = "STRAIGHT"
data = np.empty((512,1024,4),np.float32)
data[:,::2] = (1,0,0,.5)
data[:,1::2] = (0,1,0,0)
test_image.pixels.foreach_set(data.ravel())
test_image.update()
filtered = preview._downscale(test_image,(256,128))
sample = np.array(filtered.read(),dtype=np.float32).reshape(-1,4)
np.testing.assert_allclose(sample[:,3],128/255/2,atol=.001)
red = (.61309737,.07019365,.02061560) if aces else (1.,0.,0.)
np.testing.assert_allclose(sample[:,:3],sample[:,3:]*np.array(red),atol=.001)
assert tuple(test_image.size)==(1024,512)
bpy.data.images.remove(test_image)

# A single bright corner next to black exposes rounded bilinear weights
# after the linear-to-sRGB transfer. Probe all four corners and clip edges.
image = bpy.data.images.new("UV filter", 2, 2, alpha=True)
image.pixels.foreach_set(np.array([
    1,0,0,1, 0,1,0,1,
    0,0,1,1, 0,0,0,1,
], np.float32))
image.update()
coords = np.array([[.6015625,.03515625], [.875,.35546875],
                   [.9765625,.8828125], [.8515625,.984375],
                   [-.25,.5], [1.5,.75], [2.,.5]], np.float32)
uv = np.ones((1,len(coords),4),np.float32)
uv[0,:,:2] = (coords+.5)/2
state = dict(fill_window={"data":uv}, fill_source=image, fill_byte=1, half_coords=True)

info = gpu.types.GPUShaderCreateInfo()
info.vertex_in(0,"VEC2","pos")
info.fragment_out(0,"VEC4","frag")
preview.configure(info)
info.vertex_source("void main() { gl_Position=vec4(pos,0.,1.); }")
info.fragment_source(preview.SOURCE + """
void main() {
    ivec2 at = ivec2(gl_FragCoord.xy);
    vec4 actual = sampleFill(at,vec4(1.,0.,0.,0.));
    vec4 ref = textureLod(fillImage,texelFetch(fillUV,at,0).xy,0.);
    vec3 rgb = ref.a == 0. ? vec3(0.) : ref.rgb/ref.a;
    vec3 srgb = mix(rgb*12.92,1.055*pow(rgb,vec3(1./2.4))-.055,
                    step(vec3(.0031308),rgb));
    frag = abs(actual-vec4(srgb,ref.a));
}
""")
shader = gpu.shader.create_from_info(info)
batch = batch_for_shader(shader,"TRIS",{"pos":((-1,-1),(3,-1),(-1,3))})
output = gpu.types.GPUTexture((len(coords),1),format="RGBA32F")
fb = gpu.types.GPUFrameBuffer(color_slots=(output,))
with fb.bind():
    fb.clear(color=(1.,1.,1.,1.))
    gpu.state.viewport_set(0,0,len(coords),1)
    gpu.state.blend_set("NONE")
    shader.bind()
    preview.bind(shader,state)
    state["fill_image_tex"].filter_mode(True)
    state["fill_image_tex"].extend_mode("CLAMP_TO_BORDER")
    shader.uniform_sampler("fillImage",state["fill_image_tex"])
    batch.draw(shader)
delta = np.array(output.read(),dtype=np.float32)
if not aces:
    assert delta.max() <= 2**-9, delta
    print("M01 UV FILTER PASS",delta.max())

# Non-Color byte sampling must preserve data before conversion to display RGB.
# Use non-binary texels so incorrectly treating data as sRGB is observable.
image.colorspace_settings.name = "Non-Color"
image.pixels.foreach_set(np.array([.1,.2,.3,1, .7,.4,.8,1, .9,.1,.4,1, .2,.7,.5,1],np.float32))
image.update()
state=dict(fill_window={"data":uv},fill_source=image,fill_byte=3,half_coords=True)
with fb.bind():
    fb.clear(color=(1.,1.,1.,1.))
    gpu.state.viewport_set(0,0,len(coords),1)
    shader.bind()
    preview.bind(shader,state)
    state["fill_image_tex"].filter_mode(True)
    state["fill_image_tex"].extend_mode("CLAMP_TO_BORDER")
    shader.uniform_sampler("fillImage",state["fill_image_tex"])
    batch.draw(shader)
delta=np.array(output.read(),dtype=np.float32)
if not aces:
    assert delta.max() <= 2**-9,delta
    print("M01 UV NON-COLOR FILTER PASS",delta.max())

# Native Map UV parity, beyond the hardware sampler comparison above.
from tempfile import TemporaryDirectory
grade = importlib.import_module(root.name + ".grade")
image.alpha_mode="STRAIGHT"
image.pixels.foreach_set(np.array([.1,.2,.3,.4, .7,.4,.8,.7, .9,.1,.4,1, .2,.7,.5,0],np.float32))
image.update()
state=dict(fill_window={"data":uv},fill_source=image,fill_byte=3,half_coords=True)
actual_info=gpu.types.GPUShaderCreateInfo()
actual_info.vertex_in(0,"VEC2","pos")
actual_info.fragment_out(0,"VEC4","frag")
preview.configure(actual_info)
actual_info.vertex_source("void main() { gl_Position=vec4(pos,0.,1.); }")
actual_info.fragment_source(preview.SOURCE + """
void main() { frag=sampleFill(ivec2(gl_FragCoord.xy),vec4(1.,0.,0.,0.)); }
""")
actual_shader=gpu.shader.create_from_info(actual_info)
actual_batch=batch_for_shader(actual_shader,"TRIS",{"pos":((-1,-1),(3,-1),(-1,3))})
with fb.bind():
    fb.clear(color=(0.,0.,0.,0.))
    gpu.state.viewport_set(0,0,len(coords),1)
    gpu.state.blend_set("NONE")
    actual_shader.bind()
    preview.bind(actual_shader,state)
    actual_batch.draw(actual_shader)
actual=np.array(output.read(),dtype=np.float32).reshape(-1,4)

scene=bpy.context.scene
scene.render.resolution_x=len(coords)
scene.render.resolution_y=8
scene.render.resolution_percentage=100
scene.render.engine="CYCLES"
scene.cycles.samples=1
scene.cycles.use_denoising=False
scene.render.compositor_device="GPU"
scene.render.compositor_precision="AUTO"
scene.view_settings.view_transform="Raw"
scene.render.image_settings.file_format="OPEN_EXR"
scene.render.image_settings.color_depth="32"
tree,_,end=grade._group("Non-Color UV parity",())
scene.compositor_effects.new("UV parity").node_group=tree
source=tree.nodes.new("CompositorNodeImage")
source.image=image
uv_image=bpy.data.images.new("UV input",len(coords),8,float_buffer=True)
uv_image.colorspace_settings.name="Non-Color"
uv_image.pixels.foreach_set(np.broadcast_to(uv,(8,len(coords),4)).copy().ravel())
uv_image.update()
uv_node=tree.nodes.new("CompositorNodeImage")
uv_node.image=uv_image
mapping=tree.nodes.new("CompositorNodeMapUV")
tree.links.new(source.outputs["Image"],mapping.inputs["Image"])
tree.links.new(uv_node.outputs["Image"],mapping.inputs["UV"])
straight=grade._alpha_convert(tree,"Straight","To Straight",mapping.outputs[0])
convert=tree.nodes.new("CompositorNodeConvertColorSpace")
grade._set_space(convert,bpy.data.colorspace.working_space,"sRGB")
tree.links.new(straight.outputs[0],convert.inputs[0])
tree.links.new(convert.outputs[0],end.inputs[0])
bpy.ops.render.render()
with TemporaryDirectory() as folder:
    path=str(Path(folder)/"uv.exr")
    bpy.data.images["Render Result"].save_render(path,scene=scene)
    result=bpy.data.images.load(path,check_existing=False)
    data=np.empty(len(result.pixels),np.float32)
    result.pixels.foreach_get(data)
    expected=data.reshape(8,len(coords),4)[4]
    bpy.data.images.remove(result)
np.testing.assert_allclose(actual,expected,atol=2**-9,rtol=0)
print("M01 UV NON-COLOR COMPOSITOR PASS",bpy.data.colorspace.working_space,np.max(np.abs(actual-expected)),flush=True)
