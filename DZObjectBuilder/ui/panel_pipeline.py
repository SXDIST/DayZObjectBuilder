# The "DayZ Asset" panel: the whole way from a downloaded model to a packed PBO, step by step.
#
# Each step is a sub-panel whose header shows its number and whether it is done, so the order of
# work reads top to bottom. The draw code only looks at cheap state (LOD objects, material
# properties, files on disk); anything slow happens in the operators of ui/tool_asset.py.


import os

import bpy

from .. import get_prefs
from ..utilities import asset
from ..utilities import configgen
from ..utilities import data
from ..utilities import dayz_tools
from . import tool_asset


CATEGORY = "DayZ"

ICON_DONE = 'CHECKMARK'
ICON_TODO = 'RADIOBUT_OFF'
ICON_WARN = 'ERROR'


def _status_header(layout, number, label, state):
    """Step number and state in front of the panel title: done, to do, or done with problems."""

    icon = {True: ICON_DONE, False: ICON_TODO, None: ICON_WARN}[state]
    layout.label(text="%d." % number, icon=icon)


def _lods(context):
    return [obj for _label, lods, _suffix in tool_asset.asset_models(context) for obj in lods]


def _hint(layout, text, icon='INFO'):
    row = layout.row()
    row.alignment = 'LEFT'
    row.label(text=text, icon=icon)


def _wrapped(layout, text, width=48, icon='NONE'):
    """Word-wrapped label lines (Blender labels do not wrap)."""

    words = text.split()
    lines = []
    current = ""
    for word in words:
        if current and len(current) + len(word) + 1 > width:
            lines.append(current)
            current = word
        else:
            current = (current + " " + word).strip()
    if current:
        lines.append(current)

    col = layout.column(align=True)
    for i, line in enumerate(lines):
        col.label(text=line, icon=icon if i == 0 else 'BLANK1')


class DZOB_PT_pipeline(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = CATEGORY
    bl_label = "Manual Steps"
    bl_parent_id = "DZOB_PT_dayz"
    bl_order = 1

    @classmethod
    def poll(cls, context):
        return context.scene.dzob_project.kind == 'CUSTOM'

    def draw_header(self, context):
        self.layout.label(icon='EXPORT')

    def draw(self, context):
        layout = self.layout
        project = context.scene.dzob_project

        layout.prop(project, "asset_type", text="")

        row = layout.row(align=True)
        row.prop(project, "mod_name", text="", icon='PACKAGE')
        row.prop(project, "model_name", text="", icon='MESH_DATA')

        if not tool_asset.project_root():
            box = layout.box()
            _wrapped(box, "The project root (P:\\) is not set or does not exist. Set it in the add-on preferences, Paths tab.", icon='ERROR')
            box.operator("screen.userpref_show", text="Open Preferences", icon='PREFERENCES')

        if project.last_message:
            box = layout.box()
            _wrapped(box, project.last_message, icon='INFO')


class DZOB_PT_pipeline_project(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = CATEGORY
    bl_label = "Project"
    bl_parent_id = "DZOB_PT_pipeline"
    bl_options = {'DEFAULT_CLOSED'}

    def draw_header(self, context):
        spec = tool_asset.spec_of(context)
        _status_header(self.layout, 1, "Project", not configgen.validate(spec) or None)

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        project = context.scene.dzob_project
        spec = tool_asset.spec_of(context)
        typ = project.asset_type

        col = layout.column(align=True)
        col.prop(project, "addon_path", placeholder=configgen.addon_path(spec))
        col.prop(project, "class_name", placeholder=configgen.class_name(spec))
        col.prop(project, "parent_class", placeholder=configgen.parent_class(spec))

        col = layout.column(align=True)
        if typ in ('ITEM', 'CONTAINER', 'CLOTHING', 'CUSTOM'):
            col.prop(project, "display_name", placeholder=project.model_name)
            col.prop(project, "description")

        if typ in ('ITEM', 'CONTAINER', 'CLOTHING', 'CUSTOM'):
            col = layout.column(align=True)
            col.prop(project, "weight", text="Weight (g)")
            col.prop(project, "item_size")
            if typ in ('CONTAINER', 'CLOTHING'):
                col.prop(project, "cargo_size")
            col.prop(project, "hitpoints")

        if typ == 'CLOTHING':
            layout.prop(project, "clothing_slot")

        col = layout.column(align=True)
        col.prop(project, "hidden_selections")
        col.prop(project, "required_addons")

        col = layout.column(align=True)
        col.prop(project, "collection")
        if typ == 'CLOTHING':
            col.prop(project, "ground_collection")

        for problem in configgen.validate(spec):
            _wrapped(layout, problem, icon='ERROR')

        folder = tool_asset.addon_dir(context)
        if folder:
            col = layout.column(align=True)
            col.use_property_split = False
            col.label(text="Asset folder:", icon='FILE_FOLDER')
            col.label(text=folder)


class DZOB_PT_pipeline_source(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = CATEGORY
    bl_label = "Source Model"
    bl_parent_id = "DZOB_PT_pipeline"

    def draw_header(self, context):
        summary = asset.lod_summary(_lods(context))
        _status_header(self.layout, 2, "Source Model", summary['visual'] > 0)

    def draw(self, context):
        layout = self.layout
        project = context.scene.dzob_project
        summary = asset.lod_summary(_lods(context))

        row = layout.row(align=True)
        row.scale_y = 1.4
        row.operator("dzob.asset_import", icon='IMPORT')

        row = layout.row(align=True)
        row.operator("dzob.asset_place_on_ground", icon='ANCHOR_BOTTOM')

        row = layout.row(align=True)
        row.scale_y = 1.2
        row.operator("dzob.asset_make_visual_lod", icon='MOD_REMESH')
        row.prop(project, "fix_normals", text="", icon='NORMALS_FACE')

        if summary['visual']:
            _hint(layout, "%d visual LOD(s) in the asset" % summary['visual'], ICON_DONE)
        else:
            _wrapped(layout, "Import a model, select its parts and make the visual LOD. Or import a P3D: its LODs are used as they are.")


class DZOB_PT_pipeline_lods(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = CATEGORY
    bl_label = "LODs"
    bl_parent_id = "DZOB_PT_pipeline"
    bl_options = {'DEFAULT_CLOSED'}

    def draw_header(self, context):
        summary = asset.lod_summary(_lods(context))
        typ = context.scene.dzob_project.asset_type
        needed = summary['geometry'] > 0 or typ == 'CLOTHING'
        _status_header(self.layout, 3, "LODs", needed and summary['visual'] > 0)

    def draw(self, context):
        layout = self.layout
        project = context.scene.dzob_project
        lods = _lods(context)
        summary = asset.lod_summary(lods)

        grid = layout.grid_flow(columns=2, even_columns=True, align=True)
        for key, label in (('visual', "Visual"), ('geometry', "Geometry"), ('memory', "Memory"),
                           ('fire', "Fire Geometry"), ('view', "View Geometry"), ('other', "Other")):
            count = summary[key]
            grid.label(text="%s: %d" % (label, count), icon=ICON_DONE if count else ICON_TODO)

        row = layout.row(align=True)
        row.scale_y = 1.2
        row.operator("dzob.asset_generate_lods", icon='PLAY')
        _hint(layout, "Which LODs: Auto LODs Generator panel below")

        if project.asset_type in ('ITEM', 'CONTAINER', 'CLOTHING', 'CUSTOM'):
            masses = [asset.geometry_mass(obj) for obj in asset.lods_of_type(lods, data.LOD.GEOMETRY)]
            row = layout.row(align=True)
            row.operator("dzob.asset_set_mass", icon='MOD_PHYSICS')
            row.label(text=("%.3f kg" % masses[0]) if masses else "no Geometry")


class DZOB_PT_pipeline_materials(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = CATEGORY
    bl_label = "Materials"
    bl_parent_id = "DZOB_PT_pipeline"
    bl_options = {'DEFAULT_CLOSED'}

    def draw_header(self, context):
        materials = tool_asset.visual_materials(context)
        done = bool(materials) and all(m.a3ob_properties_material.material_path for m in materials)
        _status_header(self.layout, 4, "Materials", done)

    def draw(self, context):
        layout = self.layout
        project = context.scene.dzob_project
        materials = tool_asset.visual_materials(context)

        if not materials:
            _hint(layout, "The visual LODs have no materials")
        else:
            col = layout.column(align=True)
            for material in materials[:16]:
                props = material.a3ob_properties_material
                row = col.row(align=True)
                done = bool(props.material_path)
                row.label(text=material.name, icon=ICON_DONE if done else ICON_TODO)
                row.prop(material, "dzob_surface", text="")
            if len(materials) > 16:
                col.label(text="... and %d more" % (len(materials) - 16))

        col = layout.column(align=True)
        col.use_property_split = True
        col.use_property_decorate = False
        col.prop(project, "default_surface")
        col.prop(project, "texture_size")
        col.prop(project, "damage_materials")
        col.prop(project, "convert_paa")

        row = layout.row(align=True)
        row.scale_y = 1.2
        row.operator("dzob.asset_textures", icon='TEXTURE')


class DZOB_UL_check_lines(bpy.types.UIList):
    ICONS = {'OK': ICON_DONE, 'INFO': 'INFO', 'WARNING': 'ERROR', 'ERROR': 'CANCEL'}

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.label(text=item.text, icon=self.ICONS.get(item.level, 'DOT'))
        if item.object:
            row.operator("dzob.asset_check_select", text="", icon='RESTRICT_SELECT_OFF', emboss=False).name = item.object


class DZOB_PT_pipeline_check(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = CATEGORY
    bl_label = "Check"
    bl_parent_id = "DZOB_PT_pipeline"
    bl_options = {'DEFAULT_CLOSED'}

    def draw_header(self, context):
        project = context.scene.dzob_project
        state = False
        if project.check_done:
            errors = any(line.level == 'ERROR' for line in project.check_lines)
            state = None if errors else True
        _status_header(self.layout, 5, "Check", state)

    def draw(self, context):
        layout = self.layout
        project = context.scene.dzob_project

        row = layout.row(align=True)
        row.scale_y = 1.2
        row.operator("dzob.asset_check", icon='CHECKBOX_HLT')

        row = layout.row(align=True)
        row.operator("dzob.asset_show_problems", icon='OVERLAY')
        row.operator("dzob.asset_clear_problems", text="", icon='X')

        if project.check_done:
            errors = sum(1 for line in project.check_lines if line.level == 'ERROR')
            warnings = sum(1 for line in project.check_lines if line.level == 'WARNING')
            layout.label(text="%d error(s), %d warning(s)" % (errors, warnings), icon='CANCEL' if errors else ('ERROR' if warnings else ICON_DONE))
            layout.template_list("DZOB_UL_check_lines", "", project, "check_lines", project, "check_index", rows=4)


class DZOB_PT_pipeline_build(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = CATEGORY
    bl_label = "Export & Build"
    bl_parent_id = "DZOB_PT_pipeline"
    bl_options = {'DEFAULT_CLOSED'}

    def draw_header(self, context):
        project = context.scene.dzob_project
        built = bool(project.last_build) and os.path.isfile(project.last_build)
        _status_header(self.layout, 6, "Export & Build", built)

    def draw(self, context):
        layout = self.layout
        project = context.scene.dzob_project
        prefs = get_prefs()

        folder = tool_asset.addon_dir(context)
        exported = bool(folder) and os.path.isfile(os.path.join(folder, "config.cpp"))

        col = layout.column(align=True)
        col.prop(project, "write_configs")
        row = col.row(align=True)
        row.scale_y = 1.2
        row.operator("dzob.asset_export", icon='EXPORT')
        row.operator("dzob.asset_open_folder", text="", icon='FILE_FOLDER').target = 'ASSET'

        # DayZ Tools
        box = layout.box()
        tools = dayz_tools.tools_dir(prefs)
        row = box.row(align=True)
        row.label(text="DayZ Tools" if tools else "DayZ Tools not found", icon=ICON_DONE if tools else 'ERROR')
        row.operator("dzob.find_dayz", text="", icon='VIEWZOOM')
        if tools and os.name != "nt":
            box.label(text="Runs through: %s" % (prefs.tools_launcher or "wine"), icon='CONSOLE')

        col = layout.column(align=True)
        col.use_property_split = True
        col.use_property_decorate = False
        col.prop(project, "binarize")
        root = tool_asset.project_root()
        if project.binarize and tools and root and not dayz_tools.is_drive_root(prefs, root):
            _wrapped(col, "The project root is not a drive root (P:\\): AddonBuilder will pack the model unbinarized", icon=ICON_WARN)
        col.prop(project, "sign_key")
        col.prop(project, "pbo_output")

        output = tool_asset.output_dir(context)
        if output:
            _hint(layout, output, 'FOLDER_REDIRECT')

        row = layout.row(align=True)
        row.scale_y = 1.4
        row.enabled = exported and bool(tools)
        row.operator("dzob.asset_build", icon='PACKAGE')
        row.operator("dzob.asset_open_folder", text="", icon='FILE_FOLDER').target = 'OUTPUT'

        if not exported:
            _hint(layout, "Export the asset first")

        if project.last_build:
            _hint(layout, os.path.basename(project.last_build), ICON_DONE if os.path.isfile(project.last_build) else ICON_WARN)


classes = (
    DZOB_UL_check_lines,
    DZOB_PT_pipeline,
    DZOB_PT_pipeline_project,
    DZOB_PT_pipeline_source,
    DZOB_PT_pipeline_lods,
    DZOB_PT_pipeline_materials,
    DZOB_PT_pipeline_check,
    DZOB_PT_pipeline_build,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)

    print("\t" + "UI: Pipeline Panel")


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)

    print("\t" + "UI: Pipeline Panel")
