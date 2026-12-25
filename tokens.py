"""Cinema 4D-style $tokens in render output paths.

Type them straight into Output Properties > Output (or a File Output node):
    R:\\render\\$DD_$MM\\$camera\\$prj_$hh_$mm_$ss
When a render starts the tokens are replaced and the path with tokens is
kept aside; when it ends (or is cancelled) the path with tokens comes back.
Tokens are case-sensitive, as in C4D: $MM is the month, $mm the minute."""

import getpass
import os
import platform
import re
import time

import bpy
from . import icons
from bpy.app.handlers import persistent

from . import grade

ENGINE_NAMES = {"CYCLES": "Cycles", "BLENDER_EEVEE": "EEVEE", "BLENDER_EEVEE_NEXT": "EEVEE",
                "BLENDER_WORKBENCH": "Workbench"}
BAD_CHARS = re.compile(r'[\\/:*?"<>|]+')


def _blend_name():
    return os.path.splitext(bpy.path.basename(bpy.data.filepath))[0] or "untitled"


def _working_space():
    cs = getattr(bpy.data, "colorspace", None)
    return cs.working_space if cs else "Linear Rec.709"


def _engine(scene):
    e = scene.render.engine
    return ENGINE_NAMES.get(e, e.replace("BLENDER_", "").replace("_", " ").title())


def _resolution(scene):
    r = scene.render
    k = r.resolution_percentage / 100.0
    return int(r.resolution_x * k), int(r.resolution_y * k)


def _author(scene):
    return scene.crypto_color.author or getpass.getuser()


def _pass_name(scene, _now):
    active = bpy.context.view_layer
    if active and active.id_data == scene and active.use:
        return active.name
    return next((layer.name for layer in scene.view_layers if layer.use), scene.view_layers[0].name)


# (token, label, value(scene, now)) in the order of the C4D token menu.
# Blender has no takes, render-setting presets or user pass names: those map
# to the closest thing (scene, view layer).
TOKENS = (
    ("$prj", "Project name", lambda s, t: _blend_name()),
    ("$camera", "Camera", lambda s, t: s.camera.name if s.camera else "camera"),
    ("$take", "Scene", lambda s, t: s.name),
    ("$pass", "View Layer", _pass_name),
    ("$userpass", "View Layer (same as $pass)", _pass_name),
    ("$frame", "Frame number, 0001", None),
    ("$rs", "Scene name", lambda s, t: s.name),
    ("$res", "Resolution, 1920X1080", lambda s, t: "%dX%d" % _resolution(s)),
    ("$height", "Frame height", lambda s, t: str(_resolution(s)[1])),
    ("$range", "Frame range, 1_250", lambda s, t: "%d_%d" % (s.frame_start, s.frame_end)),
    ("$fps", "Frame rate", lambda s, t: ("%g" % (s.render.fps / s.render.fps_base))),
    ("$computer", "Computer name", lambda s, t: platform.node()),
    ("$username", "OS user", lambda s, t: getpass.getuser()),
    ("$author", "Author from preferences", lambda s, t: _author(s)),
    ("$renderer", "Render engine", lambda s, t: _engine(s)),
    ("$dcs", "Display color space", lambda s, t: s.display_settings.display_device),
    ("$rcs", "Render color space", lambda s, t: _working_space()),
    ("$YYYY", "Year, 2026", lambda s, t: time.strftime("%Y", t)),
    ("$YY", "Year, 26", lambda s, t: time.strftime("%y", t)),
    ("$MM", "Month", lambda s, t: time.strftime("%m", t)),
    ("$DD", "Day", lambda s, t: time.strftime("%d", t)),
    ("$hh", "Hour", lambda s, t: time.strftime("%H", t)),
    ("$mm", "Minute", lambda s, t: time.strftime("%M", t)),
    ("$ss", "Second", lambda s, t: time.strftime("%S", t)),
)
_BY_LENGTH = sorted(TOKENS, key=lambda tok: -len(tok[0]))  # $YYYY before $YY, $userpass before ...


def has_tokens(path):
    return any(tok in path for tok, _, _ in TOKENS)


def resolve(path, scene, now=None, frame_hashes=False):
    """Replace the tokens in `path`. $frame becomes the current frame as
    0001, or #### with `frame_hashes` (Blender then numbers each frame of an
    animation itself and doesn't add a second number)."""
    now = now or time.localtime()
    out, i = [], 0
    while i < len(path):
        if path[i] == "$":
            for tok, _, value in _BY_LENGTH:
                if path.startswith(tok, i):
                    if tok == "$frame":
                        out.append("####" if frame_hashes else "%04d" % scene.frame_current)
                    else:
                        out.append(BAD_CHARS.sub("_", str(value(scene, now))))
                    i += len(tok)
                    break
            else:
                out.append("$")
                i += 1
        else:
            out.append(path[i])
            i += 1
    return "".join(out)


# --- render handlers ------------------------------------------------------------

KEY = "ccb_token_path"


def _file_output_nodes(scene):
    return [n for tree in grade.compositor_trees(scene) for n in tree.nodes
            if n.bl_idname == "CompositorNodeOutputFile"]


def _node_fields(node):
    # Blender 5: directory + file_name; older: base_path
    return [f for f in ("directory", "file_name", "base_path") if hasattr(node, f)]


_started = None  # local time of the render start: one date/time for all frames


def _apply(scene, frame_hashes):
    """Resolve the paths with tokens, keeping the originals on the scene/nodes."""
    r = scene.render
    template = scene.get(KEY) or (r.filepath if has_tokens(r.filepath) else None)
    if template:
        scene[KEY] = template
        r.filepath = resolve(template, scene, _started, frame_hashes)
    for node in _file_output_nodes(scene):
        for field in _node_fields(node):
            key = KEY + "_" + field
            template = node.get(key) or (getattr(node, field) if has_tokens(getattr(node, field)) else None)
            if template:
                node[key] = template
                setattr(node, field, resolve(template, scene, _started, frame_hashes))


# A still takes its path when the render starts; an animation re-reads it
# before every frame. So: resolve at start with the frame number in digits
# (right for F12), and again before each frame with $frame as #### and the
# camera of that frame (markers can switch it).
@persistent
def _on_render_init(scene, *_):
    global _started
    _started = time.localtime()
    _apply(scene, frame_hashes=False)


@persistent
def _on_render_pre(scene, *_):
    if KEY in scene or any(k.startswith(KEY) for n in _file_output_nodes(scene) for k in n.keys()):
        _apply(scene, frame_hashes=True)


@persistent
def _restore(scene, *_):
    """Put the paths with tokens back (after a render, or on load after a crash)."""
    scenes = [scene] if isinstance(scene, bpy.types.Scene) else bpy.data.scenes
    for sc in scenes:
        if KEY in sc:
            sc.render.filepath = sc[KEY]
            del sc[KEY]
        for node in _file_output_nodes(sc):
            for field in _node_fields(node):
                key = KEY + "_" + field
                if key in node:
                    setattr(node, field, node[key])
                    del node[key]


HANDLERS = ((bpy.app.handlers.render_init, _on_render_init),
            (bpy.app.handlers.render_pre, _on_render_pre),
            (bpy.app.handlers.render_complete, _restore),
            (bpy.app.handlers.render_cancel, _restore),
            (bpy.app.handlers.load_post, _restore))


# --- UI --------------------------------------------------------------------------

class CCB_OT_insert_token(bpy.types.Operator):
    bl_idname = "crypto_color.insert_token"
    bl_label = "Insert Token"
    bl_description = "Append a token to the output path"
    bl_options = {"REGISTER", "UNDO"}

    token: bpy.props.StringProperty()

    def execute(self, context):
        context.scene.render.filepath += self.token
        return {"FINISHED"}


class CCB_MT_tokens(bpy.types.Menu):
    bl_idname = "CCB_MT_tokens"
    bl_label = "Path Tokens"

    def draw(self, context):
        col = self.layout.column()
        for tok, label, _ in TOKENS:
            col.operator("crypto_color.insert_token", text="%s  —  %s" % (tok, label)).token = tok


def draw_output_tokens(layout, scene):
    """Token menu and the path the next render would get."""
    row = layout.row(align=True)
    row.menu("CCB_MT_tokens", text="Tokens", icon_value=icons.value("ADD"))
    path = scene.render.filepath
    if has_tokens(path):
        full = bpy.path.abspath(resolve(path, scene))
        col = layout.column(align=True)
        col.scale_y = 0.8
        col.label(text=os.path.dirname(full))
        col.label(text=os.path.basename(full))


def _append_to_output_panel(self, context):
    draw_output_tokens(self.layout, context.scene)


classes = (CCB_OT_insert_token, CCB_MT_tokens)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    for handlers, fn in HANDLERS:
        if fn not in handlers:
            handlers.append(fn)
    bpy.types.RENDER_PT_output.append(_append_to_output_panel)


def unregister():
    _restore(None)
    bpy.types.RENDER_PT_output.remove(_append_to_output_panel)
    for handlers, fn in HANDLERS:
        if fn in handlers:
            handlers.remove(fn)
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
