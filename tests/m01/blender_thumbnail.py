"""Run with interactive factory Blender. Check the actual thumbnail shader."""
import importlib
from pathlib import Path
import sys
from types import SimpleNamespace

import bpy
import gpu
import numpy as np

assert not bpy.app.background and bpy.app.factory_startup
root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root.parent))
addon = importlib.import_module(root.name)
panel = addon.panel
real = "--" in sys.argv
if real:
    addon.register()
    bpy.ops.wm.open_mainfile(filepath=sys.argv[-1],load_ui=False,use_scripts=False)

canvas = SimpleNamespace(width=64, height=64, squeeze=0, alpha=1, dry=False)
target = gpu.types.GPUOffScreen(64, 64, format='RGBA16F')
try:
    with target.bind():
        frame = gpu.state.active_framebuffer_get()
        for mode, red in [('STRAIGHT', .4), ('PREMUL', .2)]:
            image = bpy.data.images.new(mode, 16, 8, alpha=True, float_buffer=True)
            image.alpha_mode = mode
            image.pixels[:] = [red, 0, 0, .5] * 128
            image.update()
            frame.clear(color=(0, 0, 0, 0))
            panel._thumb(canvas, SimpleNamespace(paint='IMAGE', image=image), 0, 0, 64, 64, 4)
            middle = frame.read_color(32, 32, 1, 1, 4, 0, 'FLOAT')[0][0][0]
            edge = frame.read_color(32, 8, 1, 1, 4, 0, 'FLOAT')[0][0][0]
            assert abs(middle-.207)<.001, (mode, middle)
            assert abs(edge-.014)<.001, (mode, edge)
            bpy.data.images.remove(image)
        if real:
            item=next(i for i in bpy.context.scene.crypto_color.items if i.name=="card_face_debit")
            assert [g.mode for g in item.layers]==["COLOR","SCREEN","SCREEN"]
            for layer in item.layers:
                def read(g):
                    frame.clear(color=(0,0,0,0))
                    panel._thumb(canvas,g,0,0,64,64,4)
                    return np.array(frame.read_color(0,0,64,64,4,0,"FLOAT"),np.float32)
                source=read(layer)
                altered=SimpleNamespace(paint="IMAGE",image=layer.image,mode="NORMAL",
                                        opacity=10,image_x=100,image_y=-100,image_scale=5,image_rotation=80)
                np.testing.assert_array_equal(source,read(altered))
                assert np.ptp(source[..., :3])>.05
                print("REAL THUMB",layer.mode,tuple(layer.image.size),flush=True)
    print('M01 THUMBNAIL PASS', flush=True)
finally:
    target.free()
    bpy.context.preferences.view.use_save_prompt = False
    def quit_test():
        bpy.ops.wm.quit_blender()
    bpy.app.timers.register(quit_test, first_interval=.2)
