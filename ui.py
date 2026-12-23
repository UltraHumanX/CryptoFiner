"""3D Viewport entry point, render preflight and color management note."""

import bpy
from . import grade, icons
from .ops import missing_passes, enable_required


def _note_view(self, context):
    """The scene's View Transform says Raw on purpose, don't let it look like a mistake."""
    settings = context.scene.crypto_color
    if grade.is_on(context.scene):
        self.layout.label(text="CryptoFiner applies %s in the compositor. Keep Raw here" % settings.grade_view,
                          icon_value=icons.value("INFO"))


class CCB_OT_open_editor(bpy.types.Operator):
    bl_idname="crypto_color.open_editor"
    bl_label="Open Editor"
    bl_description="Open CryptoFiner in this area. Shift F5 returns to 3D Viewport"

    def execute(self,context):
        from . import ops
        area=context.area
        image=ops.viewer_image() if grade.is_on(context.scene) else None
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
    all_types: bpy.props.BoolProperty(name="Include all Cryptomatte types",default=True)

    def invoke(self,context,event):
        if not grade.is_on(context.scene) or bpy.app.is_job_running("RENDER") or not missing_passes(context):
            return {"PASS_THROUGH"}
        self.enable=True
        self.all_types=True
        return context.window_manager.invoke_props_dialog(self,width=340,confirm_text="Render")

    def draw(self,context):
        layer=grade.view_layer(context.scene,context.view_layer)
        self.layout.label(text=layer.name+" · Missing passes",icon_value=icons.value("INFO"))
        self.layout.label(text=" + ".join(missing_passes(context)))
        self.layout.prop(self,"enable")
        row=self.layout.row()
        row.enabled=self.enable
        row.prop(self,"all_types")

    def execute(self,context):
        if self.enable:
            enable_required(context,self.all_types)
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
        row.operator("crypto_color.open_editor")
        layer=grade.view_layer(context.scene,context.view_layer)
        self.layout.prop(layer,"ccb_all_passes",text="All Cryptomatte + UV")
        missing=missing_passes(context)
        if missing:
            box=self.layout.box()
            box.label(text="Missing: "+" + ".join(missing),icon_value=icons.value("INFO"))
            box.operator("crypto_color.enable_passes",text="Enable Missing Passes")
        else:self.layout.label(text="Required passes enabled",icon_value=icons.value("CHECKMARK"))


classes = (CCB_OT_preflight, CCB_OT_open_editor, CCB_PT_view3d_main)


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
