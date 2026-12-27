from contextlib import contextmanager
import sys

import bpy
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, FloatProperty,
                       FloatVectorProperty, IntProperty, StringProperty)

from . import grade

_live_updates = {}  # scene session UID -> (PSD path, pending timer)
muted = False  # set while operators rewrite colours in bulk


@contextmanager
def mute_updates():
    """Suppress RNA callbacks until the outermost batch completes."""
    global muted
    previous = muted
    muted = True
    try:
        yield
    finally:
        muted = previous


def _cancel_live_update(uid):
    pending = _live_updates.pop(uid, None)
    if pending and bpy.app.timers.is_registered(pending[1]):
        bpy.app.timers.unregister(pending[1])


@bpy.app.handlers.persistent
def _clear_live_updates(*_):
    for uid in tuple(_live_updates):
        _cancel_live_update(uid)


def _live_target_changed(self, context):
    # Even switching off and back on before the timer fires cancels the edit.
    uid = self.id_data.session_uid
    pending = _live_updates.get(uid)
    if pending and (not self.live or self.psd_path != pending[0]):
        _cancel_live_update(uid)


def _live_update(self, context):
    """Coalesce edits per owning scene without retaining an RNA reference."""
    if muted:
        return
    uid = self.id_data.session_uid
    settings = self.id_data.crypto_color
    path = settings.psd_path
    _live_target_changed(settings, context)
    if not settings.live or not path or uid in _live_updates:
        return

    def fire():
        if _live_updates.get(uid) != (path, fire):
            return None
        del _live_updates[uid]
        scene = next((s for s in bpy.data.scenes if s.session_uid == uid), None)
        if scene is None or not scene.crypto_color.live or scene.crypto_color.psd_path != path:
            return None
        from . import ops
        try:
            ops.update_photoshop(scene, bpy.context)
        except Exception as exc:
            print("CryptoFiner Live Sync failed:", exc)
        return None

    bpy.app.timers.register(fire, first_interval=0.6)
    _live_updates[uid] = path, fire


def _grade_update(self, context):
    if not muted:
        grade.request(self.id_data)


def _vignette_enabled(self, value, is_set):
    # Older scenes used the amount alone. Keep that behavior until the first
    # explicit switch edit, including when the amount is animated.
    return value if is_set else self.vignette != 0


def _configure_light_pass(self, context):
    if not muted:
        from . import ops
        # AUTO on Metal rounds intermediate Selection Colors passes to half.
        # Choose precision before rendering so the unedited plate, selection
        # and reset all use the same precision. Respect an existing FULL.
        render = self.id_data.render
        if not self.light_pass and self.light_restore_auto:
            if render.compositor_precision == "FULL":
                render.compositor_precision = "AUTO"
            self.light_restore_auto = False
        elif (self.light_pass and sys.platform == "darwin" and render.engine == "CYCLES"
              and render.compositor_precision == "AUTO"):
            render.compositor_precision = "FULL"
            self.light_restore_auto = True
        ops.configure_lighting(context)
        grade.request(self.id_data)


def _light_gain(label):
    return FloatProperty(name=label, default=100., min=0., max=400., precision=1,
                         description="Contribution in percent, 100 preserves the original light",
                         update=_grade_update)


def _color_update(self, context):
    """A colour picked for a mask should show at once, so an unused fill turns on."""
    _live_update(self, context)
    if not muted:
        if self.fill == 0 and grade.is_on(self.id_data):
            self.fill = 100.0  # its own update syncs
        else:
            grade.request(self.id_data)


def _enabled_update(self, context):
    _live_update(self, context)
    _grade_update(self, context)


def _gamma_color(name, value):
    return FloatVectorProperty(name=name, subtype="COLOR_GAMMA", size=3, min=0.0, max=1.0, default=value,
                               description="Hex color value", update=_grade_update)


class CCB_Stop(bpy.types.PropertyGroup):
    """A point between the two ends of a gradient."""
    color: _gamma_color("Color", (0.5, 0.5, 0.5))
    alpha: FloatProperty(name="Opacity", default=100.0, min=0.0, max=100.0, subtype="PERCENTAGE",
                         update=_grade_update)
    position: FloatProperty(name="Position", default=50.0, min=0.0, max=100.0, subtype="PERCENTAGE",
                            description="Distance along the gradient", update=_grade_update)


# Keep the original three RNA enum numbers for existing projects.
MODES = [(k, label, "", ident) for ident, k, label in [
    (3,"NORMAL","Normal"), (4,"DARKEN","Darken"), (5,"MULTIPLY","Multiply"),
    (6,"PLUS_DARK","Plus darker"), (7,"BURN","Color burn"),
    (8,"LIGHTEN","Lighten"), (9,"SCREEN","Screen"), (10,"ADD","Plus lighter"),
    (11,"DODGE","Color dodge"), (0,"OVERLAY","Overlay"), (12,"SOFT_LIGHT","Soft light"),
    (1,"HARD","Hard light"), (13,"DIFFERENCE","Difference"), (14,"EXCLUSION","Exclusion"),
    (15,"HUE","Hue"), (16,"SATURATION","Saturation"), (17,"COLOR","Color"),
    (18,"LUM","Luminosity"), (2,"VIVID","Vivid light")]]
SHAPES = (("LINEAR", "Linear", ""), ("RADIAL", "Radial", ""))
# Retain the saved enum ordinals and identifiers for old scenes and presets.
SAVED_SHAPES = SHAPES + (("ANGULAR", "Angular", ""), ("DIAMOND", "Diamond", ""))


class CCB_Gradient(bpy.types.PropertyGroup):
    """A fill of colours in a blend mode, as a Gradient Fill layer in Photoshop:
    the two ends of the line and up to three points between them."""
    enabled: BoolProperty(name="Enable", update=_grade_update)
    color_a: _gamma_color("Start", (176 / 255, 180 / 255, 202 / 255))
    color_b: _gamma_color("End", (72 / 255, 78 / 255, 98 / 255))
    alpha_a: FloatProperty(name="Start Opacity", default=100.0, min=0.0, max=100.0, subtype="PERCENTAGE",
                           update=_grade_update)
    alpha_b: FloatProperty(name="End Opacity", default=100.0, min=0.0, max=100.0, subtype="PERCENTAGE",
                           update=_grade_update)
    pos_a: FloatProperty(name="Position", min=0, max=100, default=0, update=_grade_update)
    pos_b: FloatProperty(name="Position", min=0, max=100, default=100, update=_grade_update)
    image_x: FloatProperty(name="Offset X",min=-1000,max=1000,default=0,update=_grade_update)
    image_y: FloatProperty(name="Offset Y",min=-1000,max=1000,default=0,update=_grade_update)
    image_scale: FloatProperty(name="Scale",min=1,max=2000,default=100,update=_grade_update)
    image_rotation: FloatProperty(name="Rotation",min=-180,max=180,default=0,update=_grade_update)
    stops: CollectionProperty(type=CCB_Stop)
    kind: EnumProperty(name="Gradient", default="LINEAR", update=_grade_update, items=SAVED_SHAPES, options={"HIDDEN"})
    mode: EnumProperty(name="Blend mode", default="NORMAL", update=_grade_update, items=MODES)
    paint: EnumProperty(name="Fill", default="GRADIENT", update=_grade_update,
        items=[("SOLID","Solid",""),("GRADIENT","Gradient",""),("IMAGE","Image","Use the active render UV map")])
    image: bpy.props.PointerProperty(type=bpy.types.Image, name="Image", update=_grade_update)
    label: StringProperty(name="Layer name", default="")
    opacity: FloatProperty(name="Strength", default=50.0, min=0.0, max=100.0, subtype="PERCENTAGE",
                           update=_grade_update)
    angle: FloatProperty(name="Angle", default=90.0, min=-180.0, max=180.0, update=_grade_update,
                         description="Degrees from horizontal, 90 points up")
    scale: FloatProperty(name="Scale", default=100.0, min=1.0, max=1000.0, soft_max=400.0, subtype="PERCENTAGE",
                         description="100% spans the mask", update=_grade_update)
    offset: FloatVectorProperty(name="Offset", size=2, default=(0.0, 0.0), soft_min=-1.0, soft_max=1.0,
                                description="Center offset in frame units",
                                update=_grade_update)
    fade: FloatProperty(default=0.0, min=0.0, max=100.0)  # in old files only, becomes alpha_b on opening


def _selection_update(self, context):
    if not muted:
        grade.request(self.id_data, ("light",))


class CCB_SelectionColor(bpy.types.PropertyGroup):
    source_color: FloatVectorProperty(name="Diffuse Color", size=3, min=0.)
    replacement: FloatVectorProperty(name="Replace Color", subtype="COLOR_GAMMA", size=3,
                                     min=0., max=1., update=_selection_update)
    strength: FloatProperty(name="Amount", default=100., min=0., max=100., update=_selection_update)
    tolerance: FloatProperty(name="Tolerance", default=11., min=0., max=100., update=_selection_update)
    softness: FloatProperty(name="Feather", default=10., min=0., max=100., update=_selection_update)
    hue_shift: FloatProperty(name="Hue", min=-180., max=180., update=_selection_update)
    chroma: FloatProperty(name="Saturation", min=-100., max=100., update=_selection_update)
    lightness: FloatProperty(name="Lightness", min=-100., max=100., update=_selection_update)


class CCB_Mask(bpy.types.PropertyGroup):
    selections: CollectionProperty(type=CCB_SelectionColor)
    selection_index: IntProperty(default=0, min=0, max=7)
    level_black: FloatProperty(name="Black Point", min=0.0, max=100.0, update=_grade_update)
    level_white: FloatProperty(name="White Point", default=100.0, min=0.0, max=100.0, update=_grade_update)
    level_middle: FloatProperty(name="Midtones", default=1.0, min=0.1, max=5.0, update=_grade_update,
                                description="Values above one brighten the image")
    curves: StringProperty()  # Four RGB mapping curves, carried with the object across mask reordering.
    light_enabled: BoolProperty(name="Light Pass", default=True, update=_grade_update)
    light_muted_diffuse_direct: BoolProperty(name="Mute Direct Light", default=False, update=_grade_update)
    light_muted_diffuse_indirect: BoolProperty(name="Mute Bounce Light", default=False, update=_grade_update)
    light_muted_glossy_direct: BoolProperty(name="Mute Highlights", default=False, update=_grade_update)
    light_muted_glossy_indirect: BoolProperty(name="Mute Reflections", default=False, update=_grade_update)
    light_muted_transmission_direct: BoolProperty(name="Mute Transmission Direct", default=False, update=_grade_update)
    light_muted_transmission_indirect: BoolProperty(name="Mute Transmission Indirect", default=False, update=_grade_update)
    light_muted_emission: BoolProperty(name="Mute Emission", default=False, update=_grade_update)
    light_diffuse_direct: _light_gain("Direct Light")
    light_diffuse_indirect: _light_gain("Bounce Light")
    light_glossy_direct: _light_gain("Highlights")
    light_glossy_indirect: _light_gain("Reflections")
    light_transmission_direct: _light_gain("Transmission Direct")
    light_transmission_indirect: _light_gain("Transmission Indirect")
    light_emission: _light_gain("Emission")
    light_color_diffuse_direct: _gamma_color("Light Tint", (1., 1., 1.))
    light_color_diffuse_indirect: _gamma_color("Bounce Tint", (1., 1., 1.))
    light_color_glossy_direct: _gamma_color("Highlight Tint", (1., 1., 1.))
    light_color_glossy_indirect: _gamma_color("Reflection Tint", (1., 1., 1.))
    light_color_transmission_direct: _gamma_color("Transmission Direct Tint", (1., 1., 1.))
    light_color_transmission_indirect: _gamma_color("Transmission Indirect Tint", (1., 1., 1.))
    light_color_emission: _gamma_color("Emission Tint", (1., 1., 1.))
    name: StringProperty()
    hash: StringProperty()
    pixels: IntProperty()
    mask_file: StringProperty()  # Project-relative paths are resolved by bpy.path.abspath.
    # All colours here are display sRGB (COLOR_GAMMA): the hex in Blender's
    # picker is the hex of the Photoshop fill and of the brand guide.
    source: FloatVectorProperty(name="Sampled Color", subtype="COLOR_GAMMA", size=3,
                                min=0.0, max=1.0, default=(0.5, 0.5, 0.5),
                                description="Average display color of the object")
    color: FloatVectorProperty(name="Mask Color", subtype="COLOR_GAMMA", size=3,
                               min=0.0, max=1.0, default=(0.5, 0.5, 0.5),
                               description="Hex color value",
                               update=_color_update)
    marked: BoolProperty(description="Include in batch edits")
    recipe: StringProperty()  # the recipe last put on this mask
    enabled: BoolProperty(name="Enable", default=True,
                          description="Toggle mask adjustments and Photoshop layer visibility",
                          update=_enabled_update)
    fill: FloatProperty(name="Color", default=0.0, min=0.0, max=100.0, subtype="PERCENTAGE",
                        description="Mix the original and target colors",
                        update=_grade_update)
    feather: FloatProperty(name="Edge feather", min=0, max=12, default=2.0, subtype="PIXEL", update=_grade_update)
    fill_type: EnumProperty(name="Fill Type", items=[
        ("SOLID", "Solid", "Use a single color"),
        ("GRADIENT", "Gradient", "Apply an editable gradient in display space")],
        default="SOLID", update=_grade_update)
    ramp: bpy.props.PointerProperty(type=CCB_Gradient)
    mix_mode: EnumProperty(
        name="Blend Mode",
        items=[("RAW", "Scene Linear", "Tint in scene-linear space before the view transform"),
               ("COLOR", "Color", "Apply color after the view transform while preserving luminance")],
        default="RAW", update=_grade_update)
    keep_light: FloatProperty(name="Preserve Light", default=100.0, min=0.0, max=100.0, subtype="PERCENTAGE",
                              description="Retain colored lighting",
                              update=_grade_update)
    typical: FloatVectorProperty(size=3)  # usual colour in scene light, measured by each read
    neutral: FloatVectorProperty(size=3)  # usual colour minus its lightness, on display values
    bbox: FloatVectorProperty(size=4, default=(0.0, 0.0, 1.0, 1.0))  # left, bottom, right, top of the frame
    layers: CollectionProperty(type=CCB_Gradient)
    layer_index: IntProperty(default=0)
    stack_mode: EnumProperty(name="Layer blend", items=[("PASS","Pass through","Blend each fill directly",19)]+MODES,default="PASS",update=_grade_update)
    stack_opacity: FloatProperty(name="Layer opacity",min=0,max=100,default=100,update=_grade_update)
    grad1: bpy.props.PointerProperty(type=CCB_Gradient)
    grad2: bpy.props.PointerProperty(type=CCB_Gradient)
    exposure: FloatProperty(name="Exposure", default=0.0, soft_min=-3.0, soft_max=3.0,
                            description="Exposure in stops before the view transform",
                            update=_grade_update)
    hue: FloatProperty(name="Hue", default=0.0, min=-0.5, max=0.5, update=_grade_update)
    saturation: FloatProperty(name="Saturation", default=1.0, min=0.0, max=2.0, update=_grade_update)
    contrast: FloatProperty(name="Contrast", min=-100., max=100., update=_grade_update)
    temperature: FloatProperty(name="Temperature", min=-100., max=100., update=_grade_update)
    tint: FloatProperty(name="Tint", min=-100., max=100., update=_grade_update)
    highlights: FloatProperty(name="Highlights", min=-100.0, max=100.0, update=_grade_update)
    shadows: FloatProperty(name="Shadows", min=-100.0, max=100.0, update=_grade_update)
    vibrance: FloatProperty(min=-100.0, max=100.0, options={'HIDDEN'},
                            description="Legacy saved value, no longer applied")
    glow: BoolProperty(description="Material has emission")
    material: FloatVectorProperty(name="Material Color", subtype="COLOR_GAMMA", size=3,
                                  min=0.0, max=1.0, default=(0.5, 0.5, 0.5),
                                  description="Material base color")
    has_material: BoolProperty(description="A material color is available")


class CCB_Rule(bpy.types.PropertyGroup):
    name: StringProperty(name="Name")
    keywords: StringProperty(
        name="Name Keywords",
        description="Comma-separated substrings in object or material names")
    glow: BoolProperty(
        name="Match Emission",
        description="Use this color on emissive materials")
    source: FloatVectorProperty(name="Source Color", subtype="COLOR_GAMMA", size=3,
                                min=0.0, max=1.0, default=(0.8, 0.1, 0.1))
    target: FloatVectorProperty(name="Target Color", subtype="COLOR_GAMMA", size=3,
                                min=0.0, max=1.0, default=(0.8, 0.1, 0.1))


VIEWS = [(v, v, "") for v in ("AgX", "ACES 2.0", "ACES 1.3", "Filmic", "Khronos PBR Neutral", "Standard")]


class CCB_Settings(bpy.types.PropertyGroup):
    light_restore_auto: BoolProperty(default=False, options={"HIDDEN"})
    light_pass: BoolProperty(name="Cycles Light Passes", default=False, update=_configure_light_pass,
        description="Enable light passes. On Mac this uses full compositor precision until disabled")
    # Persistent graph ownership survives disable/re-enable and file reloads.
    grade_initialized: BoolProperty(default=False, options={"HIDDEN"})
    grade_view: EnumProperty(name="View Transform", items=VIEWS, default="ACES 2.0", update=_grade_update,
                             description="View transform applied by the compositor")
    grade_look: StringProperty()
    scene_exposure: FloatProperty()  # the scene's own view settings, back when leaving
    scene_gamma: FloatProperty(default=1.0)
    scene_device: StringProperty()
    scene_viewports: StringProperty()
    status: StringProperty()
    look: StringProperty()  # the look last applied
    g_exposure: FloatProperty(name="Exposure", soft_min=-3.0, soft_max=3.0, update=_grade_update,
                              description="Exposure in stops")
    g_temperature: FloatProperty(name="Temperature", min=-100.0, max=100.0, update=_grade_update,
                                 description="Adjust warm and cool balance")
    g_tint: FloatProperty(name="Tint", min=-100.0, max=100.0, update=_grade_update,
                          description="Adjust green and magenta balance")
    g_brightness: FloatProperty(name="Brightness", min=-100.0, max=100.0, update=_grade_update,
                                description="Adjust midtones while preserving endpoints")
    g_contrast: FloatProperty(name="Contrast", min=-100.0, max=100.0, update=_grade_update,
                              description="Adjust contrast around middle gray")
    g_gamma: FloatProperty(name="Gamma", default=1.0, min=0.1, max=5.0, update=_grade_update,
                           description="Values above one brighten the image")
    g_offset: FloatProperty(name="Offset", min=-0.5, max=0.5, update=_grade_update,
                            description="Adjust the black level while preserving white")
    g_hue: FloatProperty(name="Hue", min=-0.5, max=0.5, update=_grade_update)
    g_saturation: FloatProperty(name="Saturation", default=1.0, min=0.0, max=2.0, update=_grade_update)
    g_vibrance: FloatProperty(min=-100.0, max=100.0, options={'HIDDEN'},
                              description="Legacy saved value, no longer applied")
    g_highlights: FloatProperty(name="Highlights", min=-100.0, max=100.0, update=_grade_update,
                                description="Adjust highlights before the view transform")
    g_shadows: FloatProperty(name="Shadows", min=-100.0, max=100.0, update=_grade_update)
    g_whites: FloatProperty(name="Whites", min=-100.0, max=100.0, update=_grade_update)
    g_blacks: FloatProperty(name="Blacks", min=-100.0, max=100.0, update=_grade_update)
    level_black: FloatProperty(name="Black Point", min=0.0, max=100.0, update=_grade_update)
    level_white: FloatProperty(name="White Point", default=100.0, min=0.0, max=100.0, update=_grade_update)
    level_middle: FloatProperty(name="Midtones", default=1.0, min=0.1, max=5.0, update=_grade_update,
                                description="Values above one brighten the image")
    curves: StringProperty()  # the curve while its node is gone: points of the four curves, as JSON
    grain: FloatProperty(name="Grain",min=0,max=100,default=0,update=_grade_update)
    vignette_enabled: BoolProperty(name="Vignette", default=False, get_transform=_vignette_enabled,
                                   update=_grade_update)
    vignette: FloatProperty(name="Vignette", min=-100.0, max=100.0, update=_grade_update,
                            description="Negative values darken the edges")
    vignette_size: FloatProperty(name="Size", default=60.0, min=0.0, max=140.0, update=_grade_update,
                                 description="100% starts at the frame edge")
    vignette_soft: FloatProperty(name="Feather", default=60.0, min=1.0, max=100.0, update=_grade_update)
    glare: BoolProperty(name="Bloom", update=_grade_update,
                        description="Diffuse bright areas before the view transform")
    glare_strength: FloatProperty(name="Strength", default=50.0, min=0.0, max=100.0, update=_grade_update)
    glare_threshold: FloatProperty(name="Threshold", default=0.4, min=0.0, max=10.0, update=_grade_update,
                                   description="Minimum brightness for bloom")
    glare_size: FloatProperty(name="Size", default=50.0, min=0.0, max=100.0, update=_grade_update)
    glare_saturation: FloatProperty(name="Saturation", default=100.0, min=0.0, max=100.0, update=_grade_update,
                                    description="0% gives white bloom, 100% preserves source color")
    glare_tint: FloatVectorProperty(name="Color", subtype="COLOR_GAMMA", size=3, min=0.0, max=1.0,
                                    default=(1.0, 1.0, 1.0), update=_grade_update,
                                    description="White preserves the original bloom color")
    layers: CollectionProperty(type=CCB_Gradient)
    layer_index: IntProperty(default=0)
    stack_mode: EnumProperty(name="Layer blend", items=[("PASS","Pass through","Blend each fill directly",19)]+MODES,default="PASS",update=_grade_update)
    stack_opacity: FloatProperty(name="Layer opacity",min=0,max=100,default=100,update=_grade_update)
    grad1: bpy.props.PointerProperty(type=CCB_Gradient)
    grad2: bpy.props.PointerProperty(type=CCB_Gradient)
    layer: EnumProperty(
        name="Cryptomatte",
        items=[("CryptoObject", "Object", "One mask per object"),
               ("CryptoMaterial", "Material", "One mask per material"),
               ("CryptoAsset", "Asset", "One mask per hierarchy")],
        default="CryptoObject")
    color_mode: EnumProperty(
        name="Color",
        items=[("ACES", "ACES + LUT",
                "Send ACEScct with a display LUT for grading beneath the Color Lookup layer"),
               ("DISPLAY", "Display sRGB",
                "Send the display transform baked into the image")],
        default="ACES")
    export_format: EnumProperty(
        name="Export Format",
        items=[("PNG", "PNG", "Lossless with transparency"),
               ("JPEG", "JPEG", "JPEG quality 11")],
        default="PNG")
    out_dir: StringProperty(name="Working Files", subtype="DIR_PATH", default="//CryptoFiner/",
                            description="Render data and masks, separate from saved images")
    previous_count: IntProperty(name="Keep Previous Renders", default=1, min=0, max=2)
    export_dir: StringProperty(name="Last Export Folder", subtype="DIR_PATH", options={"HIDDEN"})
    min_pixels: IntProperty(name="Minimum Mask Size", default=1, min=1,
                            description="Exclude masks below this pixel count")
    mask_read_size: IntProperty(default=1, min=1, options={"HIDDEN","SKIP_SAVE"})
    opacity: FloatProperty(name="Fill Opacity", default=100.0, min=0.0, max=100.0,
                           subtype="PERCENTAGE", description="Solid Color layer opacity")
    tolerance: FloatProperty(name="Tolerance", default=0.3, min=0.0, max=1.0,
                             description="Hue or lightness matching threshold. Zero allows any distance")
    auto_match: BoolProperty(name="Auto Match", default=True)
    live: BoolProperty(name="Live Sync", default=False, update=_live_target_changed,
                       description="Sync fill colors to Photoshop as you edit")
    items: CollectionProperty(type=CCB_Mask)
    stash: CollectionProperty(type=CCB_Mask)  # masks gone from the render, until they come back
    index: IntProperty()
    rules: CollectionProperty(type=CCB_Rule)
    rule_index: IntProperty()
    show_rules: BoolProperty(default=True)
    psd_path: StringProperty(subtype="FILE_PATH", update=_live_target_changed)
    data_version: IntProperty(default=0)
    author: StringProperty(name="Author",
                           description="Value for $author, defaults to the OS user")


classes = (CCB_Stop, CCB_Gradient, CCB_SelectionColor, CCB_Mask, CCB_Rule, CCB_Settings)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.Scene.crypto_color = bpy.props.PointerProperty(type=CCB_Settings)
    bpy.app.handlers.load_pre.append(_clear_live_updates)


def unregister():
    bpy.app.handlers.load_pre.remove(_clear_live_updates)
    _clear_live_updates()
    del bpy.types.Scene.crypto_color
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
