"""Looks and recipes: saved slider values in JSON files, so a team can share them.

A look is the whole picture's sliders and gradients. A recipe is everything set
on one mask, ready to put on another mask or in another scene. Each is one file
in a folder from the add-on's preferences."""

import json
import math
import os
import re
import tempfile

import bpy
from . import icons

from . import grade, ops, props

DEFAULT_FOLDER = os.path.expanduser("~/Desktop/Development/color presets")
LOOK_VALUES = ("grain","g_exposure", "g_temperature", "g_tint", "g_brightness", "g_contrast", "g_gamma",
               "g_offset", "g_hue", "g_saturation", "g_highlights", "g_shadows", "g_whites", "g_blacks",
               "level_black", "level_white", "level_middle", "vignette_enabled",
               "vignette", "vignette_size", "vignette_soft",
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
    temp = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                       dir=os.path.dirname(path), delete=False)
    try:
        with temp as f:
            json.dump(values, f, ensure_ascii=False, indent=1, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp.name, path)
    finally:
        if os.path.exists(temp.name):
            os.unlink(temp.name)


def file_name(name):
    return re.sub(r'[\\/:*?"<>|]+', "_", name).strip() or "Untitled"


def names(kind):
    return sorted(f[:-5] for f in os.listdir(folder(kind)) if f.endswith(".json"))


def path_of(kind, name):
    return os.path.join(folder(kind), file_name(name) + ".json")


def deletion_target(kind,name):
    """Bind the confirmation to this exact listed file, even in a shared folder."""
    if kind not in {"LOOK","RECIPE"} or not name or os.path.basename(name)!=name or name not in names(kind):
        raise ValueError("Preset unavailable")
    path=os.path.abspath(os.path.join(folder(kind),name+".json"))
    if os.path.islink(path) or not os.path.isfile(path):
        raise ValueError("Not a regular preset file")
    info=os.stat(path)
    return path,info.st_dev,info.st_ino,info.st_mtime_ns,info.st_size


def remove_preset(kind,name,expected):
    if deletion_target(kind,name)!=expected:
        raise ValueError("Preset changed. Open the menu again.")
    os.remove(expected[0])


def _plain(values):
    """JSON has no tuples; property values come as tuples or vectors."""
    out = {}
    for key, value in values.items():
        if isinstance(value, dict):
            out[key] = _plain(value)
        elif key in ("stops", "layers", "selections"):
            out[key] = [_plain(record) for record in value]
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


def _validate_field(owner, key, value):
    prop = owner.bl_rna.properties[key]
    if prop.type == "ENUM":
        valid = isinstance(value, str) and value in prop.enum_items
    elif prop.type == "BOOLEAN":
        valid = type(value) is bool
    elif prop.type == "STRING":
        valid = isinstance(value, str) and "\0" not in value
    else:
        values = value if prop.is_array else [value]
        valid = (isinstance(values, list) and len(values) == (prop.array_length or 1)
                 and all(type(v) in (int, float) and math.isfinite(v)
                         and (prop.type != "INT" or type(v) is int)
                         and prop.hard_min <= v <= prop.hard_max for v in values))
    if not valid:
        raise ValueError("Invalid " + key)


def _validate_gradient(data):
    if not isinstance(data, dict):
        raise ValueError("Expected a fill")
    for key, value in data.items():
        if key == "tint_source":
            if type(value) is not bool:
                raise ValueError("Invalid " + key)
        elif key in ops.GRADIENT_VALUES or key == "fade":
            _validate_field(props.CCB_Gradient, key, value)
        elif key in ("image_path", "image_name"):
            if not isinstance(value, str) or "\0" in value:
                raise ValueError("Invalid image reference")
        elif key == "stops":
            if not isinstance(value, list) or len(value) > grade.MAX_STOPS:
                raise ValueError("Invalid gradient stops")
            for stop in value:
                if not isinstance(stop, dict) or set(stop) != {"color", "alpha", "position"}:
                    raise ValueError("Incomplete gradient stop")
                for field, part in stop.items():
                    _validate_field(props.CCB_Stop, field, part)
        else:
            raise ValueError("Unknown fill setting " + key)


def _validate_curves(stored):
    if not stored:
        return
    curves = json.loads(stored)
    handles = bpy.types.CurveMapPoint.bl_rna.properties["handle_type"].enum_items
    if not isinstance(curves, list) or len(curves) != 4:
        raise ValueError("Invalid curves")
    for curve in curves:
        if not isinstance(curve, list) or len(curve) < 2:
            raise ValueError("Invalid curve")
        for x, y, handle in curve:
            if (not all(type(v) in (int, float) and math.isfinite(v) for v in (x, y))
                    or not isinstance(handle, str) or handle not in handles):
                raise ValueError("Invalid curve point")


def _validate(values, look):
    """Only allow preset fields. Validate nested data before clearing live layers."""
    if not isinstance(values, dict):
        raise ValueError("Expected a preset object")
    values.pop("g_vibrance", None)
    values.pop("vibrance", None)
    if not look:
        # Older recipes supplied gains without a separate mute flag.
        for key in grade.LIGHT_PASSES:
            if "light_" + key in values:
                values.setdefault("light_muted_" + key, False)
    owner = props.CCB_Settings if look else props.CCB_Mask
    gradients = []
    for key, value in values.items():
        if key == "layers":
            if not isinstance(value, list):
                raise ValueError("Expected a list of layers")
            gradients.extend(value)
        elif not look and key == "selection_index":
            _validate_field(owner, key, value)
        elif not look and key == "selections":
            from . import selection_colors
            if not isinstance(value, list) or len(value) > selection_colors.LIMIT:
                raise ValueError("Invalid selection colors")
            for rule in value:
                if not isinstance(rule, dict) or set(rule) != set(selection_colors.FIELDS):
                    raise ValueError("Incomplete selection color")
                for field, part in rule.items():
                    _validate_field(props.CCB_SelectionColor, field, part)
        elif key in ("grad1", "grad2") or (not look and key == "ramp"):
            gradients.append(value)
        elif key in (LOOK_VALUES if look else ops.MASK_VALUES) or key in (
                "stack_mode", "stack_opacity", "layer_index"):
            _validate_field(owner, key, value)
            if key == "curves":
                _validate_curves(value)
        else:
            raise ValueError("Unknown preset setting " + key)
    for g in gradients:
        _validate_gradient(g)
    for g in gradients:
        name, path = g.get("image_name", ""), g.get("image_path", "")
        if (name or path) and ops._gradient_image(name, path) is None:
            raise ValueError("Image unavailable: " + (path or name))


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
            self.layout.label(text="This preset will be replaced", icon_value=icons.value("INFO"))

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
        except (OSError, ValueError, TypeError) as e:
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
        muted = props.muted
        props.muted = True
        snapshots = []
        try:
            _validate(values, self.kind == "LOOK")
            if self.kind == "LOOK":
                values.setdefault("grain",0.)
                if "vignette" in values:
                    values.setdefault("vignette_enabled", values["vignette"] != 0)
                curves = values.pop("curves", "")
                snapshots.append((settings, dict(_plain(_look_values(settings)), look=settings.look)))
                ops._set_mask_values(settings, values)
                grade.set_curve(context.scene, curves, refresh=False)
                settings.look = self.name
            else:
                targets = [it for it in settings.items if it.marked]
                if settings.index < len(settings.items) and not settings.items[settings.index].marked:
                    targets.append(settings.items[settings.index])
                if not targets:
                    raise ValueError("Select a mask first")
                values.setdefault("fill_type", "SOLID")
                for name in ("grad1", "grad2"):  # hand-made files may have just one
                    values.setdefault(name, {"enabled": False})
                for item in targets:
                    snapshots.append((item, dict(ops._mask_values(item), recipe=item.recipe, marked=item.marked)))
                    ops._set_mask_values(item, values)
                    item.recipe = self.name
                    item.marked = False
            props.muted = muted
            grade.sync(context.scene)
        except (TypeError, AttributeError, ValueError, KeyError, RuntimeError, OSError, OverflowError) as e:
            props.muted = True
            for target, original in snapshots:
                curve = original.pop("curves", None) if target == settings else None
                ops._set_mask_values(target, original)
                if curve is not None:
                    grade.set_curve(context.scene, curve, refresh=False)
            if snapshots:
                props.muted = muted
                try:
                    grade.sync(context.scene)
                except RuntimeError as err:
                    self.report({"ERROR"}, "Settings restored. Preview refresh failed: %s" % err)
                    return {"CANCELLED"}
            self.report({"ERROR"}, "Invalid preset %s: %s" % (self.name, e))
            return {"CANCELLED"}
        finally:
            props.muted = muted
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


classes = (CCB_OT_save_preset, CCB_OT_apply_preset, CCB_OT_open_presets)


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
