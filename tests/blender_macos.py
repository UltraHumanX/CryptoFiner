"""Run in GUI Blender with the local extension enabled, passing -- path/to/archive.zip."""
from hashlib import sha256
from pathlib import Path
import platform
import sys
from zipfile import ZipFile

import bpy
import gpu

addon = sys.modules["bl_ext.user_default.crypto_color_bridge"]
assert platform.machine() == "arm64" and gpu.platform.backend_type_get() == "METAL"
panel = addon.panel
lib = Path(panel.native.lib._name)
assert lib.samefile(Path(addon.__file__).with_name("cf310.dylib"))
with ZipFile(sys.argv[-1]) as archive:
    for name in archive.namelist():
        assert archive.read(name) == (lib.parent / name).read_bytes(), name
print(bpy.app.version_string, lib, sha256(lib.read_bytes()).hexdigest())
for shader in (panel._shader, panel._mask_shader, panel._wipe_shader, panel._clip_shader,
               panel._bg_shader, panel._loupe_shader):
    shader()
for display, uv in ((True, False), (False, False), (False, True)):
    panel.drag_preview._shader(display, uv)
print("PASS installed Apple Silicon package and Metal shaders", flush=True)

# Exercise the active add-on without editing the open scene or user keymaps.
from types import SimpleNamespace
from unittest.mock import patch

# The native clip view only exists while a trackpad event is queued.
bridge = panel.native.ScrollView.api
assert bridge and Path(bridge._name).samefile(lib.with_name("cf_scroll.dylib"))
assert bridge.cf_scroll_start()

cmd = SimpleNamespace(oskey=True, ctrl=False)
ctrl = SimpleNamespace(oskey=False, ctrl=True)
assert panel._control_modifier(cmd) and not panel._reserved_arrow(cmd)
assert panel._reserved_arrow(ctrl)
assert panel.drag_preview.LIMIT == 1024 * 1024**2
with patch.object(panel, "sys", SimpleNamespace(platform="win32")):
    assert not panel._control_modifier(cmd) and panel._reserved_arrow(cmd)
    assert panel._control_modifier(ctrl) and not panel._reserved_arrow(ctrl)

grade = addon.grade
tree = bpy.data.node_groups.new("Preview input test", "CompositorNodeTree")
try:
    for side in ("INPUT", "OUTPUT"):
        tree.interface.new_socket(name="Image", in_out=side, socket_type="NodeSocketColor")
    src = tree.nodes.new("NodeGroupInput")
    dst = tree.nodes.new("NodeGroupOutput")
    direct = tree.links.new(src.outputs[0], dst.inputs[0])
    own = SimpleNamespace(node_group={grade.EFFECT_KEY: True})
    stack = SimpleNamespace(compositor_effects=[SimpleNamespace(node_group=tree), own])
    assert grade.preview_stack_supported(stack)
    with patch.object(grade, "sys", SimpleNamespace(platform="win32")):
        assert not grade.preview_stack_supported(stack)
        assert grade.preview_stack_supported(SimpleNamespace(compositor_effects=[own]))
    tree.links.remove(direct)
    assert not grade.preview_stack_supported(stack)
    tree.links.new(tree.nodes.new("CompositorNodeRLayers").outputs[0], dst.inputs[0])
    assert not grade.preview_stack_supported(stack)
finally:
    bpy.data.node_groups.remove(tree)
print("PASS AppKit initialization, shortcut policy and preview stack guards", flush=True)

# Simulate delivery even when macOS would normally consume Control+Arrow.
ctx = SimpleNamespace(scene=bpy.context.scene, area=bpy.context.window_manager.windows[0].screen.areas[0])
entry = {"text": "12", "pos": 1}
state = panel.ui
with patch.object(state, "entry", entry):
    edit = SimpleNamespace(state=state, edit=entry, area_id=ctx.area.as_pointer(),
                           scene_id=ctx.scene.as_pointer())
    for key in ("LEFT_ARROW", "RIGHT_ARROW", "UP_ARROW", "DOWN_ARROW"):
        event = SimpleNamespace(type=key, ctrl=True, oskey=False, value="PRESS")
        assert panel.CCB_OT_edit_field.modal(edit, ctx, event) == {"PASS_THROUGH"}
    assert entry == {"text": "12", "pos": 1}
print("PASS reserved Control+Arrow events leave the field untouched", flush=True)
