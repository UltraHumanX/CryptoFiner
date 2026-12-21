bl_info = {
    "name": "CryptoFiner",
    "author": "UltraHumanX",
    "version": (0, 6, 2),
    "blender": (5, 3, 0),
    "location": "Image Editor / 3D View > Sidebar > CryptoFiner; Output Properties > Output",
    "description": "Colour correction by Cryptomatte masks right in Blender, or a Photoshop "
                   "file with a Color fill per mask. C4D-style $tokens in output paths",
    "category": "Render",
}

import bpy

from . import grade, ops, panel, presets, props, tokens, ui


class CCB_Preferences(bpy.types.AddonPreferences):
    bl_idname = __package__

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


def register():
    bpy.utils.register_class(CCB_Preferences)
    grade.register()
    props.register()
    ops.register()
    tokens.register()
    ui.register()
    presets.register()
    panel.register()


def unregister():
    panel.unregister()
    presets.unregister()
    ui.unregister()
    tokens.unregister()
    ops.unregister()
    grade.suspend()
    props.unregister()
    grade.unregister()
    bpy.utils.unregister_class(CCB_Preferences)
