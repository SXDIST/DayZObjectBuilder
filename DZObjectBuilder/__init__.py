bl_info = {
    "name": "DayZ Object Builder",
    "description": "Collection of tools for editing DayZ content",
    "author": "SXDIST (DZOB fork), MrClock (Arma 3 Object Builder add-on), Hans-Joerg \"Alwarren\" Frieden (original ArmaToolbox add-on)",
    "version": (5, 2, 0),
    "blender": (4, 4, 0),
    "location": "Object Builder panels",
    "warning": "Development",
    "doc_url": "https://mrcmodding.gitbook.io/arma-3-object-builder/home",
    "tracker_url": "https://github.com/SXDIST/DayZObjectBuilder/issues",
    "category": "Import-Export"
}


import os

if "bpy" in locals():
    from importlib import reload
    
    if "utilities" in locals():
        reload(utilities)
    if "io" in locals():
        reload(io)
    if "props" in locals():
        reload(props)
    if "ui" in locals():
        reload(ui)
    if "fit" in locals():
        fit.reload_loaded()

import bpy


addon_prefs = None
addon_dir = os.path.abspath(os.path.dirname(os.path.realpath(__file__)))
addon_icons = {}


def get_icon(name):
    try:
        return addon_icons[addon_prefs.icon_theme.lower()][name].icon_id
    except Exception:
        return 0


def get_prefs():
    return addon_prefs


from . import utilities
from . import io
from . import props
from . import ui
from . import fit


def outliner_enable_update(self, context):
    if self.outliner == 'ENABLED' and ui.tool_outliner.depsgraph_update_post_handler not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(ui.tool_outliner.depsgraph_update_post_handler)
        ui.tool_outliner.depsgraph_update_post_handler(context.scene, None)
    elif self.outliner == 'DISABLED' and ui.tool_outliner.depsgraph_update_post_handler in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(ui.tool_outliner.depsgraph_update_post_handler)
        context.scene.a3ob_outliner.clear()


class DZOB_OT_prefs_find_dayz_tools(bpy.types.Operator):
    """Find the DayZ Tools installation: Windows registry, then the Steam libraries"""

    bl_idname = "dzob.prefs_find_dayz_tools"
    bl_label = "Find DayZ Tools"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return True

    def execute(self, context):
        found = utilities.dayz_tools.find_tools_dir()
        if found:
            addon_prefs.dayz_tools = found
        else:
            self.report({'ERROR'}, "The DayZ Tools installation could not be found, it has to be set manually")

        return {'FINISHED'}


class DZOB_OT_prefs_edit_flag_vertex(bpy.types.Operator):
    """Set the default vertex flag value"""

    bl_idname = "dzob.prefs_edit_flag_vertex"
    bl_label = "Edit"
    bl_options = {'REGISTER', 'UNDO'}

    surface: bpy.props.EnumProperty(
        name = "Surface",
        items = (
            ('NORMAL', "Normal", ""),
            ('SURFACE_ON', "On Surface", ""),
            ('SURFACE_ABOVE', "Above Surface", ""),
            ('SURFACE_UNDER', "Under Surface", ""),
            ('KEEP_HEIGHT', "Keep Height", "")
        ),
        default = 'NORMAL'
    )
    fog: bpy.props.EnumProperty(
        name = "Fog",
        items = (
            ('NORMAL', "Normal", ""),
            ('SKY', "Sky", ""),
            ('NONE', "None", "")
        ),
        default = 'NORMAL'
    )
    decal: bpy.props.EnumProperty(
        name = "Decal",
        items = (
            ('NORMAL', "Normal", ""),
            ('DECAL', "Decal", "")
        ),
        default = 'NORMAL'
    )
    lighting: bpy.props.EnumProperty(
        name = "Lighting",
        items = (
            ('NORMAL', "Normal", ""),
            ('SHINING', "Shining", ""),
            ('SHADOW', "Always in Shadow", ""),
            ('LIGHTED_HALF', "Half Lighted", ""),
            ('LIGHTED_FULL', "Fully Lighted", ""),
        ),
        default = 'NORMAL'
    )
    normals: bpy.props.EnumProperty(
        name = "Normals",
        items = (
            ('AREA', "Face Dimension", ""),
            ('ANGLE', "Impedance Angle", ""),
            ('FIXED', "Fixed", ""),
        ),
        default = 'AREA'
    )
    hidden: bpy.props.BoolProperty(name="Hidden Vertex") # True: 0x00000000 False: 0x01000000
    
    @classmethod
    def poll(cls, context):
        return True
    
    def invoke(self, context, event):
        prefs = context.preferences.addons[__package__].preferences
        utilities.flags.set_flag_vertex(self, prefs.flag_vertex)

        return context.window_manager.invoke_props_dialog(self)
    
    def execute(self, context):
        prefs = context.preferences.addons[__package__].preferences
        prefs.flag_vertex = utilities.flags.get_flag_vertex(self)

        return {'FINISHED'}


class DZOB_OT_prefs_edit_flag_face(bpy.types.Operator):
    """Set the default face flag value"""

    bl_idname = "dzob.prefs_edit_flag_face"
    bl_label = "Edit"
    bl_options = {'REGISTER', 'UNDO'}
    
    lighting: bpy.props.EnumProperty(
        name = "Lighting & Shadows",
        items = (
            ('NORMAL', "Normal", ""),
            ('BOTH', "Both Sides", ""),
            ('POSITION', "Position", ""),
            ('FLAT', "Flat", ""),
            ('REVERSED', "Reversed", "")
        ),
        default = 'NORMAL'
    )
    zbias: bpy.props.EnumProperty(
        name = "Z Bias",
        items = (
            ('NONE', "None", ""),
            ('LOW', "Low", ""),
            ('MIDDLE', "Middle", ""),
            ('HIGH', "High", "")
        )
    )
    shadow: bpy.props.BoolProperty(name = "Enable Shadow", default = True) # True: 0x00000000 False: 0x00000010
    merging: bpy.props.BoolProperty(name = "Enable Texture Merging", default = True) # True: 0x00000000 False: 0x01000000
    user: bpy.props.IntProperty(
        name = "User Value",
        min = 0,
        max = 127
    )

    @classmethod
    def poll(cls, context):
        return True
    
    def invoke(self, context, event):
        prefs = context.preferences.addons[__package__].preferences
        utilities.flags.set_flag_face(self, prefs.flag_face)

        return context.window_manager.invoke_props_dialog(self)
    
    def execute(self, context):
        prefs = context.preferences.addons[__package__].preferences
        prefs.flag_face = utilities.flags.get_flag_face(self)

        return {'FINISHED'}


class DZOB_OT_prefs_grip_matrix_from_log(bpy.types.Operator):
    """Read the item grip matrix out of a line printed by the in-game probe"""

    bl_idname = "dzob.prefs_grip_matrix_from_log"
    bl_label = "Update From Log"
    bl_options = {'REGISTER', 'UNDO'}

    log: bpy.props.StringProperty(
        name = "Probe Output",
        description = ("Paste the line the in-game probe printed. Every number in it is read in "
                       "order: 9 for a right/up/forward basis, or 12 for a full 4x3 transform"),
        default = ""
    )

    @classmethod
    def poll(cls, context):
        return True

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=500)

    def execute(self, context):
        prefs = context.preferences.addons[__package__].preferences

        try:
            rows = utilities.grip.parse_grip_log(self.log)
        except ValueError as ex:
            self.report({'ERROR'}, "Could not read a grip matrix: %s" % ex)
            return {'CANCELLED'}

        prefs.grip_matrix = utilities.grip.flat_from_rows(rows)

        self.report({'INFO'}, "Grip matrix updated from the probe output")

        return {'FINISHED'}


class DZOB_OT_prefs_grip_matrix_reset(bpy.types.Operator):
    """Restore the grip matrix that shipped with the add-on"""

    bl_idname = "dzob.prefs_grip_matrix_reset"
    bl_label = "Reset To Measured"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return True

    def execute(self, context):
        prefs = context.preferences.addons[__package__].preferences
        prefs.grip_matrix = utilities.grip.flat_from_rows(utilities.grip.GRIP_MATRIX_MEASURED)

        self.report({'INFO'}, "Grip matrix reset to the shipped measurement")

        return {'FINISHED'}


class DZOB_AT_preferences(bpy.types.AddonPreferences):
    bl_idname = __package__
    
    tabs: bpy.props.EnumProperty(
        name = "Tabs",
        default = 'GENERAL',
        items = (
            ('GENERAL', "General", "General and misc settings", 'PREFERENCES', 0),
            ('PATHS', "Paths", "File path related settings", 'FILE_TICK', 1),
            ('DEFAULTS', "Defaults", "Default fallback values", 'RECOVER_LAST', 2),
            ('GRIP', "Item Grip", "Placement of a held item in the character's hand", 'CONSTRAINT_BONE', 3),
            ('DEBUG', "Debug", "Debug options", 'ERROR', 4)
        )
    )
    # General
    show_info_links: bpy.props.BoolProperty(
        name = "Show Help Links",
        description = "Display links to the addon documentation in the headers of panels",
        default = True
    )
    create_backups: bpy.props.BoolProperty(
        name = "Create Backups",
        description = "When overwriting an existing output file, create a backup copy (.bak) of the original"
    )
    icon_theme: bpy.props.EnumProperty(
        name = "Icon Theme",
        description = "Color theme of custom icons",
        items = (
            ('DARK', "Dark", "Icons with light main color, ideal for dark themes in Blender"),
            ('LIGHT', "Light", "Icons with dark main color, ideal for light themes in Blender")
        ),
        default = 'DARK'
    )
    outliner: bpy.props.EnumProperty(
        name = "Outliner",
        description = "Enable or disable LOD object outliner panel",
        items = (
            ('ENABLED', "Enabled", ""),
            ('DISABLED', "Disabled", "")
        ),
        default = 'ENABLED',
        update = outliner_enable_update
    )
    # Paths
    dayz_tools: bpy.props.StringProperty(
        name = "DayZ Tools",
        description = "Install directory of the official DayZ Tools",
        subtype = 'DIR_PATH'
    )
    game_dir: bpy.props.StringProperty(
        name = "DayZ",
        description = "Install directory of the game. Built PBOs go to @<Mod>/Addons inside it unless the asset sets another output",
        subtype = 'DIR_PATH'
    )
    tools_launcher: bpy.props.StringProperty(
        name = "Launcher",
        description = ("Outside Windows: command that runs the DayZ Tools programs (ImageToPAA, AddonBuilder).\n"
                       "Paths are passed on Wine's Z: drive. Examples: wine, umu-run"),
        default = "wine"
    )
    wine_prefix: bpy.props.StringProperty(
        name = "Wine Prefix",
        description = "Outside Windows: WINEPREFIX for the DayZ Tools programs. Empty: the Proton prefix Steam made for DayZ Tools",
        subtype = 'DIR_PATH'
    )
    project_root: bpy.props.StringProperty(
        name = "Project Root",
        description = "Root directory of the project (should be P:\\ for most cases)",
        default = "P:\\",
        subtype = 'DIR_PATH'
    )
    custom_data: bpy.props.StringProperty(
        name = "Custom Data",
        description = "Path to JSON file containing data for custom preset list items (common named properties and proxies)",
        subtype = 'FILE_PATH'
    )
    # Defaults
    flag_vertex: bpy.props.IntProperty(name="Vertex Flag", default=0x02000000)
    flag_face: bpy.props.IntProperty(name="Face Flag")
    flag_vertex_display: bpy.props.StringProperty(
        name = "Vertex Flag",
        description = "Default vertex flag",
        default = "02000000",
        get = lambda self: "%08x" % self.flag_vertex
    )
    flag_face_display: bpy.props.StringProperty(
        name = "Face Flag",
        description = "Default face flag",
        default = "00000000",
        get = lambda self: "%08x" % self.flag_face
    )
    # Item grip
    grip_matrix: bpy.props.FloatVectorProperty(
        name = "Grip Matrix",
        description = ("Orientation of a held item relative to the RightHand_Dummy bone, as the "
                       "engine applies it. Rows are the item's right, up and forward axes in "
                       "DayZ's own convention"),
        size = 9,
        default = utilities.grip.flat_from_rows(utilities.grip.GRIP_MATRIX_MEASURED)
    )
    grip_right_display: bpy.props.StringProperty(
        name = "Right",
        get = lambda self: "%.6f, %.6f, %.6f" % tuple(self.grip_matrix[0:3])
    )
    grip_up_display: bpy.props.StringProperty(
        name = "Up",
        get = lambda self: "%.6f, %.6f, %.6f" % tuple(self.grip_matrix[3:6])
    )
    grip_forward_display: bpy.props.StringProperty(
        name = "Forward",
        get = lambda self: "%.6f, %.6f, %.6f" % tuple(self.grip_matrix[6:9])
    )
    # Debug
    preserve_faulty_output: bpy.props.BoolProperty(
        name = "Preserve Faulty Output",
        description = "Preserve the .temp files if an export failed (could be useful to attach to a bug report)"
    )
    preserve_preprocessed_lods: bpy.props.BoolProperty(
        name = "Preserve Preprocessed LOD Objects",
        description = "Preserve the preprocessed LOD meshes that were generated during P3D export"
    )

    def draw(self, context):
        layout = self.layout
        
        col = layout.column(align=True)
        row = col.row(align=True)
        row.prop_tabs_enum(self, "tabs")
        box = col.box()
        box.use_property_split = True
        box.use_property_decorate = False
        
        if self.tabs == 'GENERAL':
            box.prop(self, "show_info_links")
            box.prop(self, "create_backups")
            row_theme = box.row(align=True)
            row_theme.prop(self, "icon_theme", expand=True)
            row_outliner = box.row(align=True)
            row_outliner.prop(self, "outliner", expand=True)
            
        elif self.tabs == 'PATHS':
            row_dayz_tools = box.row(align=True)
            row_dayz_tools.prop(self, "dayz_tools", icon='TOOL_SETTINGS')
            row_dayz_tools.operator("dzob.prefs_find_dayz_tools", text="", icon='VIEWZOOM')
            box.prop(self, "game_dir", icon='FILE_FOLDER')
            if os.name != "nt":
                box.prop(self, "tools_launcher", icon='CONSOLE')
                box.prop(self, "wine_prefix", icon='FILE_FOLDER')
            box.operator("dzob.find_dayz", icon='VIEWZOOM')
            box.prop(self, "project_root", icon='DISK_DRIVE')
            box.prop(self, "custom_data", icon='PRESET')
        
        elif self.tabs == 'DEFAULTS':
            row_vertex = box.row(align=True)
            row_vertex.prop(self, "flag_vertex_display")
            row_vertex.operator("dzob.prefs_edit_flag_vertex", text="", icon='GREASEPENCIL')

            row_face = box.row(align=True)
            row_face.prop(self, "flag_face_display")
            row_face.operator("dzob.prefs_edit_flag_face", text="", icon='GREASEPENCIL')
        
        elif self.tabs == 'GRIP':
            col_matrix = box.column(align=True)
            col_matrix.enabled = False
            col_matrix.prop(self, "grip_right_display")
            col_matrix.prop(self, "grip_up_display")
            col_matrix.prop(self, "grip_forward_display")

            row_edit = box.row(align=True)
            row_edit.operator("dzob.prefs_grip_matrix_from_log", icon='GREASEPENCIL')
            row_edit.operator("dzob.prefs_grip_matrix_reset", icon='LOOP_BACK')

            col_note = box.column(align=True)
            col_note.use_property_split = False
            col_note.label(text="Measured in a running game, not derived.", icon='INFO')
            col_note.label(text="DayZ draws a held item at RightHand_Dummy * this matrix.")
            col_note.label(text="Deriving it means guessing an axis convention and a")
            col_note.label(text="transposition at once, and a wrong guess still looks")
            col_note.label(text="plausible in the viewport. Replace it only with another")
            col_note.label(text="measurement.")

        elif self.tabs == 'DEBUG':
            box.prop(self, "preserve_faulty_output")
            box.prop(self, "preserve_preprocessed_lods")


classes = (
    DZOB_OT_prefs_find_dayz_tools,
    DZOB_OT_prefs_edit_flag_vertex,
    DZOB_OT_prefs_edit_flag_face,
    DZOB_OT_prefs_grip_matrix_from_log,
    DZOB_OT_prefs_grip_matrix_reset,
    DZOB_AT_preferences
)


modules = (
    props.object,
    props.material,
    props.scene,
    props.lod_generator,
    props.project,
    ui.props_object_mesh,
    ui.props_material,
    ui.import_export_menu,
    ui.import_export_p3d,
    ui.import_export_xob,
    ui.import_export_anm,
    ui.import_export_mcfg,
    ui.import_export_armature,
    ui.import_export_tbcsv,
    ui.import_export_asc,
    ui.import_export_paa,
    ui.tool_lod_generator,
    ui.tool_outliner,
    ui.tool_mass,
    ui.tool_materials,
    ui.tool_hitpoint,
    ui.tool_paths,
    ui.tool_proxies,
    ui.tool_validation,
    ui.tool_rigging,
    ui.tool_utilities,
    ui.tool_scripts,
    ui.tool_character_rig,
    ui.tool_item_grip,
    ui.tool_asset,
    ui.tool_dayz,
    ui.kind_item,
    ui.kind_weapon,
    ui.kind_vehicle,
    ui.kind_building,
    ui.kind_creature,
    ui.kind_clothing,
    ui.panel_dayz,
    ui.tool_dmt_extras,
    ui.tool_collision,
    ui.kind_clothing_tools,
    ui.panel_pipeline
)


def register_icons():
    import bpy.utils.previews
    
    themes_dir = os.path.join(addon_dir, "icons")
    for theme in os.listdir(themes_dir):
        theme_icons = bpy.utils.previews.new()
        
        icons_dir = os.path.join(themes_dir, theme)
        for filename in os.listdir(icons_dir):
            theme_icons.load(os.path.splitext(os.path.basename(filename))[0].lower(), os.path.join(icons_dir, filename), 'IMAGE')
        
        addon_icons[theme.lower()] = theme_icons
    

def unregister_icons():
    import bpy.utils.previews
    
    for icon in addon_icons.values():
        bpy.utils.previews.remove(icon)
    
    addon_icons.clear()


def register():
    from bpy.utils import register_class
    
    print("Registering DayZ Object Builder ( '" + __package__ + "' )")
    
    for cls in classes:
        register_class(cls)
    
    global addon_prefs
    addon_prefs = bpy.context.preferences.addons[__package__].preferences
    
    for mod in modules:
        mod.register()
    
    register_icons()

    print("Register done")


def unregister():
    from bpy.utils import unregister_class

    print("Unregistering DayZ Object Builder ( '" + __package__ + "' )")
    
    unregister_icons()
    
    for mod in reversed(modules):
        mod.unregister()
    
    for cls in reversed(classes):
        unregister_class(cls)
    
    print("Unregister done")
