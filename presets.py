"""Looks and recipes: saved slider values in JSON files, so a team can share them.

A look is the whole picture's sliders and gradients. A recipe is everything set
on one mask, ready to put on another mask or in another scene. Each is one file
in a folder from the add-on's preferences."""

import json
import os
import re

import bpy

from . import grade, ops, props

DEFAULT_FOLDER = os.path.expanduser("~/Desktop/Development/color presets")
LOOK_VALUES = ("grain","g_exposure", "g_temperature", "g_tint", "g_brightness", "g_contrast", "g_gamma",
               "g_offset", "g_hue", "g_saturation", "g_highlights", "g_shadows", "g_whites", "g_blacks",
               "level_black", "level_white", "level_middle", "vignette", "vignette_size", "vignette_soft",
               "glare", "glare_strength", "glare_threshold", "glare_size", "glare_saturation", "glare_tint",
               "curves")


def root():
    """The presets folder, or a local one when it can't be reached, like the
    disk of another machine."""
    from . import updates
    addon = bpy.context.preferences.addons.get(__package__)
    path = (updates.pending[1] if updates.pending else
            addon.preferences.presets_path if addon else "") or DEFAULT_FOLDER
    try:
        os.makedirs(path, exist_ok=True)
        return path
    except OSError:
        local = bpy.utils.user_resource("CONFIG", path="crypto_color_presets", create=True)
        return local


def folder(kind):
    path = os.path.join(root(), "looks" if kind == "LOOK" else "recipes")
    os.makedirs(path, exist_ok=True)
    return path


def _write(path, values):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(values, f, ensure_ascii=False, indent=1)


def file_name(name):
    return re.sub(r'[\\/:*?"<>|]+', "_", name).strip() or "Untitled"


def names(kind):
    return sorted(f[:-5] for f in os.listdir(folder(kind)) if f.endswith(".json"))


def path_of(kind, name):
    return os.path.join(folder(kind), file_name(name) + ".json")


def _plain(values):
    """JSON has no tuples; property values come as tuples or vectors."""
    out = {}
    for key, value in values.items():
        if isinstance(value, dict):
            out[key] = _plain(value)
        elif key in ("stops","layers"):
            out[key] = [_plain(stop) for stop in value]
        elif isinstance(value, (str, bool, int, float)):
            out[key] = value
        else:
            out[key] = [float(v) for v in value]
    return out


def _look_values(settings):
    grade.keep_curve(settings.id_data)
    values = {k: getattr(settings, k) for k in LOOK_VALUES}
    values.update(ops.stack_values(settings))
    for which in ("grad1", "grad2"):
        values[which] = ops.gradient_values(getattr(settings, which))
    return values


def _recipe_values(item):
    values = ops._mask_values(item)
    values.pop("enabled")  # that is the state of one mask, not part of its look
    values.pop("vibrance", None)  # retired, retained only in scene data
    return values


class CCB_OT_save_preset(bpy.types.Operator):
    bl_idname = "crypto_color.save_preset"
    bl_label = "Save"
    bl_description = "Save the current settings as a preset"
    bl_options = {"INTERNAL"}

    kind: bpy.props.EnumProperty(items=[("LOOK", "View Transform", ""), ("RECIPE", "Mask Preset", "")])
    name: bpy.props.StringProperty(name="Name")

    def invoke(self, context, event):
        settings = context.scene.crypto_color
        if self.kind == "RECIPE":
            if settings.index >= len(settings.items):
                self.report({"WARNING"}, "Select a mask first")
                return {"CANCELLED"}
            self.name = settings.items[settings.index].recipe
        else:
            self.name = settings.look
        return context.window_manager.invoke_props_dialog(self, width=280)

    def draw(self, context):
        self.layout.activate_init = True  # the name can be typed right away
        self.layout.prop(self, "name")
        if self.name and os.path.exists(path_of(self.kind, self.name)):
            self.layout.label(text="This preset will be replaced", icon="INFO")

    def execute(self, context):
        settings = context.scene.crypto_color
        if not self.name.strip():
            self.report({"WARNING"}, "Enter a name")
            return {"CANCELLED"}
        name = file_name(self.name)
        if self.kind == "LOOK":
            values = _look_values(settings)
        else:
            item = settings.items[settings.index]
            values = _recipe_values(item)
        try:
            _write(path_of(self.kind, name), _plain(values))
        except OSError as e:
            self.report({"ERROR"}, "Save failed: %s" % e)
            return {"CANCELLED"}
        if self.kind=="LOOK":settings.look=name
        else:item.recipe=name
        self.report({"INFO"}, "Saved %s" % name)
        return {"FINISHED"}


class CCB_OT_apply_preset(bpy.types.Operator):
    bl_idname = "crypto_color.apply_preset"
    bl_label = "Apply"
    bl_description = "Apply this look or mask preset"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    kind: bpy.props.EnumProperty(items=[("LOOK", "View Transform", ""), ("RECIPE", "Mask Preset", "")])
    name: bpy.props.StringProperty()

    def execute(self, context):
        settings = context.scene.crypto_color
        try:
            with open(path_of(self.kind, self.name), encoding="utf-8") as f:
                values = json.load(f)
        except (OSError, ValueError) as e:
            self.report({"ERROR"}, "Cannot read %s: %s" % (self.name, e))
            return {"CANCELLED"}
        props.muted = True
        try:
            # Old presets remain readable. Vibrance is a retired adjustment.
            values.pop("g_vibrance", None)
            values.pop("vibrance", None)
            if self.kind == "LOOK":
                values.setdefault("grain",0.)
                curves = values.pop("curves", "")
                ops._set_mask_values(settings, values)
                grade.set_curve(context.scene, curves)
                settings.look = self.name
            else:
                targets = [it for it in settings.items if it.marked]
                if settings.index < len(settings.items):
                    targets.append(settings.items[settings.index])
                values.setdefault("fill_type", "SOLID")
                for name in ("grad1", "grad2"):  # hand-made files may have just one
                    values.setdefault(name, {"enabled": False})
                for item in targets:
                    ops._set_mask_values(item, values)
                    item.recipe = self.name
                    item.marked = False
        except (TypeError, AttributeError, ValueError, KeyError) as e:
            self.report({"ERROR"}, "Invalid preset %s: %s" % (self.name, e))
            return {"CANCELLED"}
        finally:
            props.muted = False
        grade.sync(context.scene)
        return {"FINISHED"}


class CCB_OT_open_presets(bpy.types.Operator):
    bl_idname = "crypto_color.open_presets"
    bl_label = "Open Folder"
    bl_description = "Manage preset files"
    bl_options = {"INTERNAL"}

    kind: bpy.props.EnumProperty(items=[("LOOK", "View Transform", ""), ("RECIPE", "Mask Preset", "")])

    def execute(self, context):
        bpy.ops.wm.path_open(filepath=folder(self.kind))
        return {"FINISHED"}


def _draw_menu(layout, kind):
    available=names(kind)
    for name in available:
        op = layout.operator("crypto_color.apply_preset", text=name)
        op.kind, op.name = kind, name
    if available: layout.separator()
    layout.operator("crypto_color.save_preset", text="Save As…", icon="ADD").kind = kind
    layout.operator("crypto_color.open_presets", icon="FILE_FOLDER").kind = kind


class CCB_MT_looks(bpy.types.Menu):
    bl_idname = "CCB_MT_looks"
    bl_label = "Look Preset"

    def draw(self, context):
        self.layout.operator_context = "INVOKE_DEFAULT"
        _draw_menu(self.layout, "LOOK")


class CCB_MT_recipes(bpy.types.Menu):
    bl_idname = "CCB_MT_recipes"
    bl_label = "Mask Preset"

    def draw(self, context):
        self.layout.operator_context = "INVOKE_DEFAULT"
        _draw_menu(self.layout, "RECIPE")


classes = (CCB_OT_save_preset, CCB_OT_apply_preset, CCB_OT_open_presets, CCB_MT_looks, CCB_MT_recipes)


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
