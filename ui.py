"""Sidebar panels (Image Editor and 3D View, tab "CryptoFiner").

The main panel holds the everyday path: is the scene ready, send, masks and
their colours. Everything set up once lives in collapsed sub-panels."""

import bpy

from . import grade, props, tokens
from .ops import missing_passes, enable_required, NO_RENDER, PASS_PROPS, _file_output_nodes, no_render, scene_checks


class CCB_UL_masks(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_prop, index):
        row = layout.row(align=True)
        row.prop(item, "enabled", text="")
        row.label(text=item.name, icon="LIGHT_POINT" if item.glow else "NONE")
        sw = row.row(align=True)
        sw.scale_x = 0.45
        sw.prop(item, "source", text="")
        row.label(icon="FORWARD")
        sw = row.row(align=True)
        sw.scale_x = 0.7
        sw.prop(item, "color", text="")


class CCB_UL_rules(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_prop, index):
        row = layout.row(align=True)
        row.prop(item, "name", text="", emboss=False, icon="LIGHT_POINT" if item.glow else "NONE")
        sw = row.row(align=True)
        sw.scale_x = 0.5
        sw.prop(item, "source", text="")
        row.label(icon="FORWARD")
        sw = row.row(align=True)
        sw.scale_x = 0.5
        sw.prop(item, "target", text="")


class CCB_UL_grade(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_prop, index):
        row = layout.row(align=True)
        row.prop(item, "enabled", text="")
        row.label(text=item.name, icon="LIGHT_POINT" if item.glow else "NONE")


def _shape_buttons(layout, gradient):
    row = layout.row(align=True)
    for identifier, label, _ in props.SHAPES:
        row.prop_enum(gradient, "kind", identifier, text=label)


def draw_gradients(layout, owner):
    if owner.layers:
        layout.label(text="Layers")
        layout.prop(owner,"stack_mode")
        layout.prop(owner,"stack_opacity",slider=True)
        for g in reversed(owner.layers):
            box=layout.box()
            row=box.row(align=True)
            row.prop(g,"enabled",text="")
            row.prop(g,"label",text="")
            box.prop(g,"paint")
            box.prop(g,"mode")
            box.prop(g,"opacity",slider=True)
            if g.paint=="IMAGE":
                box.template_ID(g,"image",open="image.open")
                for name in ("image_x","image_y","image_scale","image_rotation"):
                    box.prop(g,name)
            else:
                box.prop(g,"color_a")
                if g.paint=="GRADIENT":
                    box.prop(g,"color_b")
                    _shape_buttons(box, g)

    for i, name in enumerate(("grad1", "grad2")):
        gradient = getattr(owner, name)
        layout.prop(gradient, "enabled", text="Gradient %d" % (i + 1))
        if gradient.enabled:
            col = layout.column(align=True)
            col.use_property_split = True
            col.use_property_decorate = False
            row = col.row(align=True)
            row.prop(gradient, "color_a", text="Colors")
            row.prop(gradient, "color_b", text="")
            _shape_buttons(col, gradient)
            col.prop(gradient, "mode")
            col.prop(gradient, "offset")
            for prop in ("opacity", "angle", "scale", "alpha_a", "alpha_b"):
                col.prop(gradient, prop, slider=True)


def draw_grade(layout, context):
    """The Blender workflow: sliders on the picture, then on the selected mask."""
    scene = context.scene
    settings = scene.crypto_color
    if settings.status:
        layout.label(text=settings.status, icon="ERROR")
    if settings.items and no_render(scene):
        layout.label(text=NO_RENDER, icon="INFO")
    if not getattr(grade.view_layer(scene, context.view_layer), PASS_PROPS[settings.layer]):
        box = layout.box()
        box.alert = True
        box.label(text="Cryptomatte disabled", icon="ERROR")
        row = box.row(align=True)
        row.prop(settings, "layer", text="")
        row.operator("crypto_color.enable_passes", text="Enable")

    layout.menu("CCB_MT_looks", text=settings.look or "Look Preset", icon="PRESET")
    col = layout.column(align=True)
    col.use_property_split = True
    col.use_property_decorate = False
    for name in ("g_exposure", "g_temperature", "g_tint"):
        col.prop(settings, name, slider=name != "g_exposure")
    col.separator()
    for name in ("g_brightness", "g_contrast", "g_gamma", "g_offset", "g_hue", "g_saturation",
                 "g_highlights", "g_shadows", "g_whites", "g_blacks"):
        col.prop(settings, name, slider=True)
    draw_gradients(layout, settings)

    if settings.items:
        head = layout.row(align=True)
        head.label(text="Masks (%d)" % len(settings.items))
        head.operator("crypto_color.read_masks", text="", icon="FILE_REFRESH")
        layout.template_list("CCB_UL_grade", "", settings, "items", settings, "index", rows=6)
        if settings.index < len(settings.items):
            item = settings.items[settings.index]
            layout.menu("CCB_MT_recipes", text=item.recipe or "Mask Preset", icon="PRESET")
            col = layout.column(align=True)
            col.use_property_split = True
            col.use_property_decorate = False
            col.prop(item,"feather",slider=True)
            col.prop(item, "exposure")
            col.prop(item, "hue", slider=True)
            col.prop(item, "saturation", slider=True)
            col.prop(item, "highlights", slider=True)
            col.prop(item, "shadows", slider=True)
            draw_gradients(layout, item)
        row = layout.row(align=True)
        row.operator("crypto_color.palette_default", icon="COLOR")
        row.operator("crypto_color.reset_colors", text="", icon="LOOP_BACK")
    else:
        layout.label(text="Press F12 to extract masks", icon="INFO")

    if _file_output_nodes(scene):
        layout.label(text="File Output bypasses grading", icon="INFO")
    row = layout.row(align=True)
    row.scale_y = 1.4
    row.prop(settings, "compare", toggle=True)
    row.operator("crypto_color.save_graded", icon="EXPORT")
    layout.operator("crypto_color.send_graded", icon="IMAGE_DATA")


class Main:
    bl_label = "CryptoFiner"

    def draw(self, context):
        layout = self.layout
        settings = context.scene.crypto_color

        from . import native
        layout.label(text="0.25   /   " + ("Rust CPU" if native.lib else "NumPy CPU"), icon="INFO")
        row = layout.row(align=True)
        blender = settings.workflow == "BLENDER"
        row.operator("crypto_color.set_workflow", text="Blender", depress=blender).workflow = "BLENDER"
        row.operator("crypto_color.set_workflow", text="Photoshop", depress=not blender).workflow = "PHOTOSHOP"
        if blender:
            draw_grade(layout, context)
            return

        # Only speak up when something blocks a correct result.
        if settings.color_mode == "ACES":
            todo = [label for label, ok in scene_checks(context) if not ok]
            if todo:
                box = layout.box()
                box.alert = True
                box.label(text="ACES 2.0 setup incomplete", icon="ERROR")
                box.operator("crypto_color.setup_aces", text="Configure Scene (%d)" % len(todo),
                             icon="SHADING_RENDERED")
        elif not getattr(context.view_layer, PASS_PROPS[settings.layer]):
            # Either pick the Cryptomatte the scene already renders or turn this one on.
            box = layout.box()
            box.alert = True
            box.label(text="Cryptomatte disabled", icon="ERROR")
            row = box.row(align=True)
            row.prop(settings, "layer", text="")
            row.operator("crypto_color.enable_passes", text="Enable")

        row = layout.row(align=True)
        row.scale_y = 1.6
        if settings.psd_path:
            # A PSD exists: rebuild it from scratch, or add only what is new.
            row.operator("crypto_color.send_photoshop", text="New PSD", icon="EXPORT")
            row.operator("crypto_color.append_photoshop", text="Update", icon="ADD")
        else:
            row.operator("crypto_color.send_photoshop", icon="EXPORT")
        layout.operator("crypto_color.masks_photoshop", icon="MOD_MASK")

        if not settings.items:
            layout.label(text="Render first, then send", icon="INFO")
            return

        head = layout.row(align=True)
        head.label(text="Masks (%d)" % len(settings.items))
        head.operator("crypto_color.read_masks", text="", icon="FILE_REFRESH")
        layout.template_list("CCB_UL_masks", "", settings, "items", settings, "index", rows=6)

        row = layout.row(align=True)
        row.operator("crypto_color.palette_default", icon="COLOR")
        row.operator("crypto_color.reset_colors", text="", icon="LOOP_BACK")

        row = layout.row(align=True)
        row.operator("crypto_color.update_photoshop", text="Update Photoshop Colors", icon="COLOR")
        row.prop(settings, "live", text="", icon="LINKED")


class Rules:
    bl_label = "Color Rules"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        settings = context.scene.crypto_color
        layout.operator("crypto_color.palette_default", text="Load Default Palette", icon="COLOR")
        layout.label(text="Source → Target")
        row = layout.row()
        row.template_list("CCB_UL_rules", "", settings, "rules", settings, "rule_index", rows=4)
        side = row.column(align=True)
        side.operator("crypto_color.rule_add", text="", icon="ADD")
        side.operator("crypto_color.rule_remove", text="", icon="REMOVE")
        side.separator()
        side.operator("crypto_color.rule_add", text="", icon="EYEDROPPER").from_mask = True
        if settings.rules and settings.rule_index < len(settings.rules):
            rule = settings.rules[settings.rule_index]
            col = layout.column(align=True)
            col.prop(rule, "keywords", icon="VIEWZOOM")
            col.prop(rule, "glow", icon="LIGHT_POINT")
        col = layout.column(align=True)
        col.prop(settings, "tolerance", slider=True)


class Output:
    bl_label = "Render Output"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        layout.prop(scene.render, "filepath", text="")
        tokens.draw_output_tokens(layout, scene)
        layout.prop(scene.crypto_color, "author")


class Share:
    bl_label = "Color Consistency"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return context.scene.crypto_color.workflow == "PHOTOSHOP"

    def draw(self, context):
        layout = self.layout
        layout.operator("crypto_color.ps_tag", icon="COLOR")
        row = layout.row(align=True)
        row.operator("crypto_color.ps_export", icon="EXPORT")
        row.prop(context.scene.crypto_color, "export_format", text="")


class Settings:
    bl_label = "Settings"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        settings = context.scene.crypto_color
        col = layout.column()
        if settings.workflow == "BLENDER":
            col.prop(settings, "grade_view")
        else:
            # The colour pipeline: each half also switches the scene over to it.
            row = col.row(align=True)
            row.operator("crypto_color.setup_agx", text="AgX", depress=settings.color_mode == "DISPLAY")
            row.operator("crypto_color.setup_aces", text="ACES 2.0", depress=settings.color_mode == "ACES")
        col.prop(settings, "layer")
        col.prop(settings, "opacity", slider=True)
        col.prop(settings, "min_pixels")
        col.prop(settings, "out_dir")
        layout.operator("crypto_color.open_folder", icon="FILE_FOLDER")


def _note_view(self, context):
    """The scene's View Transform says Raw on purpose, don't let it look like a mistake."""
    settings = context.scene.crypto_color
    if settings.workflow == "BLENDER":
        self.layout.label(text="CryptoFiner applies %s in the compositor. Keep Raw here" % settings.grade_view,
                          icon="INFO")


def _panels(space, prefix):
    """The same panel set for one editor's sidebar."""
    main_id = "CCB_PT_%s_main" % prefix
    common = {"bl_space_type": space, "bl_region_type": "UI", "bl_category": "CryptoFiner"}
    out = [type(main_id, (Main, bpy.types.Panel), dict(common, bl_idname=main_id))]
    for name, base in (("rules", Rules), ("output", Output), ("share", Share), ("settings", Settings)):
        idname = "CCB_PT_%s_%s" % (prefix, name)
        out.append(type(idname, (base, bpy.types.Panel),
                        dict(common, bl_idname=idname, bl_parent_id=main_id)))
    return out


class CCB_OT_open_editor(bpy.types.Operator):
    bl_idname="crypto_color.open_editor"
    bl_label="Open Editor"
    bl_description="Open CryptoFiner in this area. Shift F5 returns to 3D Viewport"

    def execute(self,context):
        from . import ops
        area=context.area
        image=ops.viewer_image() if context.scene.crypto_color.workflow=="BLENDER" else None
        image=image or bpy.data.images.get("Render Result")
        if not image:
            self.report({"WARNING"},"Render first (F12)")
            return {"CANCELLED"}
        area.type="IMAGE_EDITOR"
        space=area.spaces.active
        space.mode="VIEW"
        space.image=image
        space.show_gizmo=True
        space.show_region_ui=False
        if hasattr(space,"show_gizmo_navigate"):space.show_gizmo_navigate=False
        area.tag_redraw()
        return {"FINISHED"}


_passes=("use_pass_cryptomatte_object","use_pass_cryptomatte_asset","use_pass_cryptomatte_material","use_pass_uv")

def _all_enabled(layer):
    return all(getattr(layer,name) for name in _passes)

def _toggle_passes(layer,enabled):
    # Remember which flags were already on before the first click.
    key="_cf_prior_passes"
    if enabled:
        layer[key]=sum((1<<i) for i,name in enumerate(_passes) if getattr(layer,name))
    prior=layer.get(key,0)
    for i,name in enumerate(_passes):
        setattr(layer,name,enabled or bool(prior & (1<<i)))
    if not enabled and key in layer:del layer[key]
    layer.update_render_passes()


class CCB_OT_preflight(bpy.types.Operator):
    bl_idname="crypto_color.preflight"
    bl_label="CryptoFiner · Render Passes"
    bl_options={"INTERNAL"}
    enable: bpy.props.BoolProperty(name="Enable missing passes",default=True)
    all_types: bpy.props.BoolProperty(name="Include all Cryptomatte types",default=False)

    def invoke(self,context,event):
        if not grade.is_on(context.scene) or bpy.app.is_job_running("RENDER") or not missing_passes(context):
            return {"PASS_THROUGH"}
        self.enable=True
        self.all_types=False
        return context.window_manager.invoke_props_dialog(self,width=340,confirm_text="Render")

    def draw(self,context):
        layer=grade.view_layer(context.scene,context.view_layer)
        self.layout.label(text=layer.name+" · Missing passes",icon="INFO")
        self.layout.label(text=" + ".join(missing_passes(context)))
        self.layout.prop(self,"enable")
        row=self.layout.row()
        row.enabled=self.enable
        row.prop(self,"all_types")

    def execute(self,context):
        if self.enable:
            if self.all_types:
                grade.view_layer(context.scene,context.view_layer).ccb_all_passes=True
            else:enable_required(context)
        bpy.ops.render.render("INVOKE_DEFAULT")
        return {"FINISHED"}

_preflight_keys=[]

class CCB_PT_view3d_main(bpy.types.Panel):
    bl_space_type="VIEW_3D"
    bl_region_type="UI"
    bl_category="CryptoFiner"
    bl_label="CryptoFiner"

    def draw(self,context):
        row=self.layout.row()
        row.scale_y=1.6
        row.operator("crypto_color.open_editor",icon="IMAGE")
        layer=grade.view_layer(context.scene,context.view_layer)
        self.layout.prop(layer,"ccb_all_passes",text="All Cryptomatte + UV")
        missing=missing_passes(context)
        if missing:
            box=self.layout.box()
            box.label(text="Missing: "+" + ".join(missing),icon="INFO")
            box.operator("crypto_color.enable_passes",text="Enable Missing Passes")
        else:self.layout.label(text="Required passes enabled",icon="CHECKMARK")


classes = [CCB_UL_masks, CCB_UL_rules, CCB_UL_grade,CCB_OT_preflight,CCB_OT_open_editor,CCB_PT_view3d_main] + _panels("IMAGE_EDITOR", "image")


def register():
    bpy.types.ViewLayer.ccb_all_passes=bpy.props.BoolProperty(
        name="All Cryptomatte + UV",description="Enable Object, Asset, Material and UV on the render layer. Render again to update masks",
        get=_all_enabled,set=_toggle_passes)
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.RENDER_PT_color_management.append(_note_view)
    config=bpy.context.window_manager.keyconfigs.addon
    if config:
        km=config.keymaps.new(name="Screen",space_type="EMPTY")
        _preflight_keys.append((km,km.keymap_items.new("crypto_color.preflight","F12","PRESS",head=True)))


def unregister():
    for km,k in _preflight_keys:km.keymap_items.remove(k)
    _preflight_keys.clear()
    del bpy.types.ViewLayer.ccb_all_passes
    bpy.types.RENDER_PT_color_management.remove(_note_view)
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
