"""Factory GUI Blender -- <addon-folder>. Compare the unmodified and packed OCIO GPU results."""
import importlib
from pathlib import Path
import sys
from unittest.mock import patch

import bpy
import gpu
from gpu_extras.batch import batch_for_shader
import numpy as np

root = Path(sys.argv[-1])
sys.path.insert(0, str(root.parent))
raw = importlib.import_module(root.name + ".raw_preview")
assert gpu.platform.backend_type_get() == "METAL"
space = ("Linear Rec.709", "sRGB", "ACES 2.0", "None", "ACEScct")
size = 512
rng = np.random.default_rng(5080)
samples = rng.uniform(-.02, 1, (size, size, 4)).astype(np.float32)
samples[..., :3] *= np.exp2(rng.uniform(-14, 12, (size, size, 1)))
samples[..., 3] = 1
samples[0, :, :3] = np.linspace(0, 1, size)[:, None]
samples[1:4, :, :3] = np.eye(3)[:, None, :] * np.linspace(0, 2, size)[None, :, None]
source = gpu.types.GPUTexture((size, size), format="RGBA32F",
    data=gpu.types.Buffer("FLOAT", samples.size, samples.ravel()))


def render(packed):
    info = gpu.types.GPUShaderCreateInfo()
    info.vertex_in(0, "VEC2", "pos")
    info.fragment_out(0, "VEC4", "frag")
    info.sampler(0, "FLOAT_2D", "picture")
    info.vertex_source("void main(){gl_Position=vec4(pos,0.,1.);}")
    code, tables = raw.shader_source(info, space)
    assert len(tables) == (1 if packed else 2)
    info.fragment_source(code + """
    void main(){frag=cfView(texelFetch(picture,ivec2(gl_FragCoord.xy),0));}
    """)
    shader = gpu.shader.create_from_info(info)
    quad = batch_for_shader(shader, "TRIS", {"pos": ((-1,-1), (3,-1), (-1,3))})
    target = gpu.types.GPUTexture((size, size), format="RGBA32F")
    framebuffer = gpu.types.GPUFrameBuffer(color_slots=(target,))
    resources = raw.gpu_resources(tables)
    with framebuffer.bind():
        gpu.state.viewport_set(0, 0, size, size)
        gpu.state.blend_set("NONE")
        shader.bind()
        shader.uniform_sampler("picture", source)
        for name, tex in resources.items():
            shader.uniform_sampler(name, tex)
        quad.draw(shader)
        return np.array(framebuffer.read_color(0, 0, size, size, 4, 0, "FLOAT"),
                        dtype=np.float32, copy=True).reshape(samples.shape)


viewport = gpu.state.viewport_get()
blend = gpu.state.blend_get()
try:
    with patch.object(raw, "_metal_aces_tables", return_value=None):
        reference = render(False)
    result = render(True)
finally:
    gpu.state.viewport_set(*viewport)
    gpu.state.blend_set(blend)
assert np.isfinite(result).all() and np.ptp(result[..., 0]) > .5
print("ACES RGBA", size * size, "max error", np.max(np.abs(reference-result)), flush=True)
np.testing.assert_array_equal(result, reference)
print("Metal ACES parity PASS", flush=True)
bpy.ops.wm.quit_blender()
