bl_info = {
    "name": "CryptoFiner",
    "author": "UltraHumanX",
    "version": (0, 8, 5),
    "blender": (5, 3, 0),
    "location": "Image Editor / 3D View > Sidebar > CryptoFiner; Output Properties > Output",
    "description": "Colour correction by Cryptomatte masks right in Blender, or a Photoshop "
                   "file with a Color fill per mask. C4D-style $tokens in output paths",
    "category": "Render",
}

import bpy
from . import icons

from . import grade, ops, panel, presets, props, tokens, ui, updates


class CCB_Preferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    dismissed_version: bpy.props.StringProperty(default="", options={"HIDDEN"})
    compare_magnet: bpy.props.BoolProperty(name="Compare Grip Magnet", default=True)
    show_tooltips: bpy.props.BoolProperty(name="Show Tooltips", default=True)
    reduce_motion: bpy.props.BoolProperty(name="Reduce Motion", default=False)
    animation_speed: bpy.props.EnumProperty(
        name="Animation Speed", items=[(value,label,"") for value,label in panel.SPEED_OPTIONS], default="1")
    interface_scale: bpy.props.IntProperty(
        name="Interface Scale", default=panel.DEFAULT_SCALE,
        min=min(panel.SCALE_OPTIONS), max=max(panel.SCALE_OPTIONS), subtype="PERCENTAGE")
    photoshop_path: bpy.props.StringProperty(
        name="Photoshop",
        subtype="FILE_PATH",
        description="Optional Photoshop executable on Windows or application name on macOS")
    presets_path: bpy.props.StringProperty(
        name="Preset Directory",
        subtype="DIR_PATH",
        default=presets.DEFAULT_FOLDER,
        description="Shared folder for looks and mask presets")

    def draw(self, context):
        self.layout.prop(self, "photoshop_path")
        self.layout.prop(self, "presets_path")
        if updates.local_preferences(context) and not updates.managed_copy(context):
            self.layout.operator("crypto_color.connect_updates", icon_value=icons.value("FILE_REFRESH"))


_registered = False


def register():
    global _registered
    # A second ZIP installation must not register the same handlers and gizmos.
    if updates.duplicate():
        raise RuntimeError("CryptoFiner is already enabled. Use Get Extensions to update it.")
    bpy.utils.register_class(CCB_Preferences)
    bpy.utils.register_class(updates.CCB_OT_connect_updates)
    icons.register()
    grade.register()
    props.register()
    ops.register()
    tokens.register()
    ui.register()
    presets.register()
    panel.register()
    _registered = True
    updates.start_checks()


def unregister():
    global _registered
    if not _registered:
        return
    _registered = False
    updates.stop_checks()
    panel.unregister()
    presets.unregister()
    ui.unregister()
    tokens.unregister()
    ops.unregister()
    grade.suspend()
    props.unregister()
    grade.unregister()
    icons.unregister()
    bpy.utils.unregister_class(updates.CCB_OT_connect_updates)
    bpy.utils.unregister_class(CCB_Preferences)
