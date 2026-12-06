# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
#
# General editing tools of DMT for the tool groups of the DayZ tab, only where DZOB had nothing:
#
#   Asset Collections (35)       one collection per P3D, batch export with a result list and a log
#   Selections & Memory (45)     several named selections at once, Memory axes, empty LODs
#   Animations & Config (65)     model.cfg animations, door wizard, selections an asset type needs,
#                                model.cfg / config.cpp (written by utilities.configgen)
#   Validation > Whole Model     DayZ rules over all LODs (utilities.asset + fit.validation)
#   Materials > Favorites        materials kept in the scene and put on faces in one click
#
# What DZOB already had stays where it is: proxies (Proxies panel, Object properties), vertex and
# face flags, named properties (Object properties), RVMAT paths (Material properties).
#
# Settings live on Scene.dzob_tools and Collection.dzob_asset (new in this fork: dzob_ prefix). The
# logic is in fit/rv_tools.py and fit/validation.py.


import os
import traceback

import bpy
from bpy_extras.io_utils import ExportHelper

from .. import get_prefs
from ..props import project as project_props
from ..utilities import data
from ..utilities import generic as utils


CATEGORY = "DayZ"

ICON_DONE = 'CHECKMARK' if bpy.app.version >= (4, 0, 0) else 'FILE_TICK'


def _tools():
    from ..fit import rv_tools
    return rv_tools


def _hint(layout, text):
    row = layout.row()
    row.alignment = 'LEFT'
    row.label(text=text, icon='INFO')


def _fail(operator, ex):
    traceback.print_exc()
    utils.op_report(operator, {'ERROR'}, str(ex))
    return {'CANCELLED'}


# ----------------------------------------------------------------------------
# Properties
# ----------------------------------------------------------------------------

class DZOB_PG_tools_animation(bpy.types.PropertyGroup):
    name: bpy.props.StringProperty(
        name = "Name",
        description = "Class name of the animation in model.cfg (letters, digits, underscores)",
        default = "Door1"
    )
    anim_type: bpy.props.EnumProperty(
        name = "Type",
        description = "What the animation does to its selection",
        items = (
            ('rotation', "Rotation", "Turns the selection around the axis (doors, hatches, levers)"),
            ('translation', "Translation", "Moves the selection along the axis (drawers, sliding doors)"),
            ('hide', "Hide", "Hides the selection when the source passes the hide value (lights, broken glass)")
        ),
        default = 'rotation'
    )
    selection: bpy.props.StringProperty(
        name = "Selection",
        description = "Named selection that moves. Must exist in the visual LODs and the Geometry",
        default = "door1"
    )
    source: bpy.props.StringProperty(
        name = "Source",
        description = "Animation source driving it. For buildings: the class of the door in config.cpp Doors",
        default = "door1"
    )
    axis: bpy.props.StringProperty(
        name = "Axis",
        description = "Memory selection with the two points of the axis",
        default = "door1_axis"
    )
    memory: bpy.props.BoolProperty(
        name = "Axis in Memory",
        description = "The axis is taken from the Memory LOD (off: from the selection's own LOD)",
        default = True
    )
    min_value: bpy.props.FloatProperty(
        name = "Min Value",
        description = "Source value where the animation starts",
        default = 0.0
    )
    max_value: bpy.props.FloatProperty(
        name = "Max Value",
        description = "Source value where the animation ends",
        default = 1.0
    )
    angle0: bpy.props.FloatProperty(
        name = "Angle Start",
        description = "Angle at the min value",
        default = 0.0,
        subtype = 'ANGLE'
    )
    angle1: bpy.props.FloatProperty(
        name = "Angle End",
        description = "Angle at the max value (the open door)",
        default = 1.57079632679,
        subtype = 'ANGLE'
    )
    offset0: bpy.props.FloatProperty(
        name = "Offset Start",
        description = "Offset along the axis at the min value, in axis lengths",
        default = 0.0
    )
    offset1: bpy.props.FloatProperty(
        name = "Offset End",
        description = "Offset along the axis at the max value, in axis lengths",
        default = 1.0
    )
    hide_value: bpy.props.FloatProperty(
        name = "Hide Value",
        description = "Source value from which the selection is hidden",
        default = 0.5
    )


class DZOB_PG_tools_favorite(bpy.types.PropertyGroup):
    name: bpy.props.StringProperty(
        name = "Name",
        description = "Name of the material made from this favorite",
        default = "Material"
    )
    texture: bpy.props.StringProperty(
        name = "Texture",
        description = "Texture path (P:\\ relative), or a procedural texture such as #(argb,8,8,3)color(1,1,1,1,CO). Empty for collision materials"
    )
    rvmat: bpy.props.StringProperty(
        name = "RVMAT",
        description = "Material path (P:\\ relative), eg. dz\\data\\data\\penetration\\wood.rvmat"
    )


class DZOB_PG_tools_batch_result(bpy.types.PropertyGroup):
    status: bpy.props.EnumProperty(
        items = (
            ('DONE', "Done", ""),
            ('WARNING', "Warning", ""),
            ('SKIPPED', "Skipped", ""),
            ('ERROR', "Error", "")
        ),
        default = 'DONE'
    )
    asset_name: bpy.props.StringProperty()
    filepath: bpy.props.StringProperty()
    lod_count: bpy.props.IntProperty()
    detail: bpy.props.StringProperty()


class DZOB_PG_asset_collection(bpy.types.PropertyGroup):
    is_asset: bpy.props.BoolProperty(
        name = "Asset",
        description = "This collection holds the LODs of one P3D for the batch export"
    )
    asset_name: bpy.props.StringProperty(
        name = "Name",
        description = "Name of the asset. Also the file name when File is empty"
    )
    subfolder: bpy.props.StringProperty(
        name = "Subfolder",
        description = "Folder of the P3D inside the output folder, eg. MyMod\\items\\can. Empty: the output folder itself"
    )
    filename: bpy.props.StringProperty(
        name = "File",
        description = "P3D file name. Empty: <name>.p3d"
    )
    weapon: bpy.props.BoolProperty(
        name = "Weapon",
        description = "Weapon rules: Geometry, Memory, View and Fire Geometry are required, a LandContact LOD is left out"
    )


def _get_asset_index(self):
    # The list shows bpy.data.collections, whose order changes with every new or renamed
    # collection, so the active asset is kept as a pointer and the index derived from it
    collection = self.active_asset
    if collection is None:
        return -1

    for index, item in enumerate(bpy.data.collections):
        if item == collection:
            return index

    return -1


def _set_asset_index(self, value):
    collections = bpy.data.collections
    self.active_asset = collections[value] if 0 <= value < len(collections) else None


class DZOB_PG_tools(bpy.types.PropertyGroup):
    # Asset collections
    active_asset: bpy.props.PointerProperty(
        name = "Active Asset",
        type = bpy.types.Collection
    )
    collection_index: bpy.props.IntProperty(
        name = "Active Asset",
        get = _get_asset_index,
        set = _set_asset_index
    )
    batch_directory: bpy.props.StringProperty(
        name = "Output Folder",
        description = "Folder the P3Ds are written into (each in its asset's subfolder). Empty: the project root (P:\\)",
        subtype = 'DIR_PATH'
    )
    batch_overwrite: bpy.props.BoolProperty(
        name = "Overwrite",
        description = "Replace P3Ds that exist (off: skip those assets)",
        default = False
    )
    batch_log_filename: bpy.props.StringProperty(
        name = "Log File",
        description = "Log of the batch export, written into the output folder. Empty: no log",
        default = "dzob_batch_export.log"
    )
    batch_results: bpy.props.CollectionProperty(type=DZOB_PG_tools_batch_result)
    batch_results_index: bpy.props.IntProperty()
    batch_last_result: bpy.props.StringProperty()

    # Selections & Memory
    bulk_names: bpy.props.StringProperty(
        name = "Selections",
        description = "Comma separated names of the selections to put the selected vertices into, eg. camo, door1",
        default = ""
    )
    axis_name: bpy.props.StringProperty(
        name = "Name",
        description = "Name of the Memory selection",
        default = "door1_axis"
    )
    axis_direction: bpy.props.EnumProperty(
        name = "Direction",
        description = "Direction of the axis in the world",
        items = (
            ('X', "X", "Along X"),
            ('Y', "Y", "Along Y"),
            ('Z', "Z", "Vertical: door hinges")
        ),
        default = 'X'
    )
    axis_length: bpy.props.FloatProperty(
        name = "Length",
        description = "Distance of the two points",
        default = 1.0,
        min = 0.001,
        soft_max = 10.0,
        subtype = 'DISTANCE',
        unit = 'LENGTH'
    )
    new_lod_type: bpy.props.EnumProperty(
        name = "LOD Type",
        description = "Type of the new LOD",
        items = data.enum_lod_types,
        default = str(data.LOD.MEMORY)
    )
    new_lod_resolution: bpy.props.IntProperty(
        name = "Resolution",
        description = "Resolution or index of the new LOD",
        default = 0,
        min = 0
    )

    # Animations & config
    animations: bpy.props.CollectionProperty(type=DZOB_PG_tools_animation)
    animations_index: bpy.props.IntProperty()
    skeleton_name: bpy.props.StringProperty(
        name = "Skeleton",
        description = "CfgSkeletons class with the animated selections as bones. Empty: <model>_skeleton",
        default = ""
    )
    sections: bpy.props.StringProperty(
        name = "Extra Sections",
        description = "Comma separated model.cfg sections on top of the hidden selections and those found in the visual LODs",
        default = ""
    )
    hidden_textures: bpy.props.StringProperty(
        name = "Hidden Textures",
        description = "Comma separated hiddenSelectionsTextures[], one per hidden selection",
        default = ""
    )
    hidden_materials: bpy.props.StringProperty(
        name = "Hidden Materials",
        description = "Comma separated hiddenSelectionsMaterials[], one per hidden selection",
        default = ""
    )
    door_sound: bpy.props.EnumProperty(
        name = "Door Sounds",
        description = "Sound set of the doors written into config.cpp",
        items = (
            ('SMALL_METAL', "Small Metal", "doorMetalSmall sounds"),
            ('BIG_METAL', "Big Metal", "doorMetalTwinBig sounds")
        ),
        default = 'SMALL_METAL'
    )
    ladders: bpy.props.IntProperty(
        name = "Ladders",
        description = "Number of ladders of the building (ladder1, ladder2, ...). Prepare Selections adds their View Geometry and Memory selections",
        default = 0,
        min = 0,
        max = 99
    )
    show_config: bpy.props.BoolProperty(
        name = "Config Details",
        description = "Skeleton, sections and hidden selection textures",
        default = False
    )

    # Whole model check
    check_profile: bpy.props.EnumProperty(
        name = "Rules",
        description = "Which DayZ rules the model is checked against",
        items = (
            ('AUTO', "Automatic", "From the DayZ tab: weapon for weapons, building for buildings and props, else general"),
            ('GENERIC', "General", "What every model needs"),
            ('BUILDING', "Building", "class=house, door selections, ladder points"),
            ('WEAPON', "Weapon", "The weapon LODs and Memory points"),
            ('INFECTED', "Infected", "Humanoid Geometry, Memory and damage zones"),
            ('ANIMAL', "Animal", "Animal Geometry and Memory points")
        ),
        default = 'AUTO'
    )
    # The line type of the pipeline's checks, so the results show in the same list (DZOB_UL_check_lines)
    check_lines: bpy.props.CollectionProperty(type=project_props.DZOB_PG_check_line)
    check_index: bpy.props.IntProperty()
    check_done: bpy.props.BoolProperty()

    # Material favorites
    favorites: bpy.props.CollectionProperty(type=DZOB_PG_tools_favorite)
    favorites_index: bpy.props.IntProperty()


def active_asset(context):
    collection = context.scene.dzob_tools.active_asset
    if collection is not None and collection.dzob_asset.is_asset:
        return collection

    return None


def set_active_asset(context, collection):
    context.scene.dzob_tools.active_asset = collection


def active_animation(tools):
    if 0 <= tools.animations_index < len(tools.animations):
        return tools.animations[tools.animations_index]

    return None


def active_favorite(tools):
    if 0 <= tools.favorites_index < len(tools.favorites):
        return tools.favorites[tools.favorites_index]

    return None


# ----------------------------------------------------------------------------
# Asset collections
# ----------------------------------------------------------------------------

class DZOB_OT_tools_asset_new(bpy.types.Operator):
    """Make a new asset collection and put the selected LODs (with their proxies) into it. The LODs keep their other collections"""

    bl_idname = "dzob.tools_asset_new"
    bl_label = "New Asset From Selection"
    bl_options = {'REGISTER', 'UNDO'}

    name: bpy.props.StringProperty(
        name = "Name",
        description = "Name of the asset, also its P3D file name"
    )

    def invoke(self, context, event):
        if not self.name:
            self.name = context.scene.dzob_project.model_name if hasattr(context.scene, "dzob_project") else "asset"
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        try:
            rv = _tools()
            if not rv.lods_in(context.selected_objects):
                utils.op_report(self, {'ERROR'}, "Select the LOD objects of the asset first")
                return {'CANCELLED'}

            collection = rv.make_asset_collection(context, self.name or "asset")
            count, _linked = rv.add_lods_to_collection(collection, context.selected_objects)
            set_active_asset(context, collection)
        except Exception as ex:
            return _fail(self, ex)

        utils.op_report(self, {'INFO'}, "%s: %d LODs" % (collection.name, count))
        return {'FINISHED'}


class DZOB_OT_tools_asset_add(bpy.types.Operator):
    """Add the selected LODs (with their proxies) to the active asset. They keep their other collections"""

    bl_idname = "dzob.tools_asset_add"
    bl_label = "Add Selected LODs"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return active_asset(context) is not None

    def execute(self, context):
        try:
            rv = _tools()
            collection = active_asset(context)
            count, linked = rv.add_lods_to_collection(collection, context.selected_objects)
            if not count:
                utils.op_report(self, {'ERROR'}, "Select at least one LOD object")
                return {'CANCELLED'}
        except Exception as ex:
            return _fail(self, ex)

        utils.op_report(self, {'INFO'}, "%d LODs in %s (%d newly added)" % (len(rv.collection_lods(collection)), collection.name, linked))
        return {'FINISHED'}


class DZOB_OT_tools_asset_remove(bpy.types.Operator):
    """Take the active collection off the asset list. The collection and its objects stay"""

    bl_idname = "dzob.tools_asset_remove"
    bl_label = "Remove From List"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return active_asset(context) is not None

    def execute(self, context):
        active_asset(context).dzob_asset.is_asset = False
        return {'FINISHED'}


class DZOB_OT_tools_asset_select(bpy.types.Operator):
    """Select the LODs of the active asset"""

    bl_idname = "dzob.tools_asset_select"
    bl_label = "Select LODs"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return active_asset(context) is not None

    def execute(self, context):
        lods = _tools().collection_lods(active_asset(context))
        if context.object and context.object.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        for obj in context.view_layer.objects:
            obj.select_set(False)
        visible = [obj for obj in lods if obj.name in context.view_layer.objects and obj.visible_get()]
        for obj in visible:
            obj.select_set(True)
        if visible:
            context.view_layer.objects.active = visible[0]
        if len(visible) < len(lods):
            utils.op_report(self, {'WARNING'}, "%d of %d LODs are hidden and were not selected" % (len(lods) - len(visible), len(lods)))
        return {'FINISHED'}


class DZOB_OT_tools_batch_export(bpy.types.Operator):
    """Export every asset of the list to its own P3D with the P3D exporter (hidden assets too). The result of each asset is listed below"""

    bl_idname = "dzob.tools_batch_export"
    bl_label = "Export All Assets"
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        return any(collection.dzob_asset.is_asset for collection in bpy.data.collections)

    def execute(self, context):
        tools = context.scene.dzob_tools
        directory = utils.abspath(tools.batch_directory) if tools.batch_directory else utils.abspath(get_prefs().project_root or "")
        if not directory or not os.path.isdir(utils.long_path(directory)):
            utils.op_report(self, {'ERROR'}, "Set an existing output folder (or the project root in the add-on preferences)")
            return {'CANCELLED'}

        try:
            results, summary, _log = _tools().batch_export(context, directory, tools.batch_overwrite, tools.batch_log_filename)
        except Exception as ex:
            return _fail(self, ex)

        tools.batch_results.clear()
        for result in results:
            item = tools.batch_results.add()
            item.status = result["status"]
            item.asset_name = result["asset"]
            item.filepath = result["path"]
            item.lod_count = result["lods"]
            item.detail = result["detail"]
        tools.batch_last_result = summary

        # A failed asset is a result of the run, listed below, not a failure of the operator
        failed = any(result["status"] in ('ERROR', 'WARNING') for result in results)
        utils.op_report(self, {'WARNING'} if failed else {'INFO'}, summary)
        return {'FINISHED'}


class DZOB_UL_tools_assets(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.label(text=item.dzob_asset.asset_name.strip() or item.name, icon='OUTLINER_COLLECTION')
        sub = row.row()
        sub.alignment = 'RIGHT'
        count = len(_tools().collection_lods(item))
        sub.label(text="%d LOD%s" % (count, "" if count == 1 else "s"))

    def filter_items(self, context, data, propname):
        collections = getattr(data, propname)
        flags = [self.bitflag_filter_item if collection.dzob_asset.is_asset else 0 for collection in collections]
        order = bpy.types.UI_UL_list.sort_items_by_name(collections, "name")
        return flags, order


class DZOB_UL_tools_batch_results(bpy.types.UIList):
    ICONS = {'DONE': ICON_DONE, 'WARNING': 'ERROR', 'SKIPPED': 'FORWARD', 'ERROR': 'CANCEL'}

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.label(text=item.asset_name, icon=self.ICONS.get(item.status, 'DOT'))
        sub = row.row()
        sub.alignment = 'RIGHT'
        sub.label(text=("%d LODs" % item.lod_count) if item.status in ('DONE', 'WARNING') else item.status.title())


class DZOB_PT_tools_assets(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = CATEGORY
    bl_label = "Asset Collections"
    bl_parent_id = "DZOB_PT_group_scene"
    bl_order = 1
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        tools = context.scene.dzob_tools
        _hint(layout, "One collection per P3D, then export them all")

        row = layout.row()
        row.template_list("DZOB_UL_tools_assets", "", bpy.data, "collections", tools, "collection_index", rows=3)
        col = row.column(align=True)
        col.operator("dzob.tools_asset_new", text="", icon='ADD')
        col.operator("dzob.tools_asset_remove", text="", icon='REMOVE')
        col.separator()
        col.operator("dzob.tools_asset_add", text="", icon='OUTLINER_OB_MESH')
        col.operator("dzob.tools_asset_select", text="", icon='RESTRICT_SELECT_OFF')

        collection = active_asset(context)
        if collection is not None:
            settings = collection.dzob_asset
            col = layout.column(align=True)
            col.prop(settings, "asset_name", placeholder=collection.name)
            col.prop(settings, "subfolder")
            rv = _tools()
            col.prop(settings, "filename", placeholder=rv.batch_export_filename(rv.asset_name(collection)))
            col.prop(settings, "weapon")
        elif not any(item.dzob_asset.is_asset for item in bpy.data.collections):
            layout.label(text="Select the LODs of a model and press +", icon='BLANK1')

        box = layout.box()
        box.label(text="Batch Export", icon='EXPORT')
        col = box.column(align=True)
        col.prop(tools, "batch_directory", text="", placeholder=get_prefs().project_root or "Output folder")
        col.prop(tools, "batch_log_filename")
        box.prop(tools, "batch_overwrite")
        row = box.row()
        row.scale_y = 1.2
        row.operator("dzob.tools_batch_export", icon='EXPORT')

        if tools.batch_results:
            box.label(text=tools.batch_last_result.split(". ")[0])
            box.template_list("DZOB_UL_tools_batch_results", "", tools, "batch_results", tools, "batch_results_index", rows=3)
            if 0 <= tools.batch_results_index < len(tools.batch_results):
                item = tools.batch_results[tools.batch_results_index]
                col = box.column(align=True)
                if item.filepath:
                    col.label(text=os.path.basename(item.filepath), icon='FILE')
                for line in _wrap(item.detail, 50)[:4]:
                    col.label(text=line)


def _wrap(text, width):
    import textwrap
    return textwrap.wrap(text or "", width) or [""]


# ----------------------------------------------------------------------------
# Selections & Memory
# ----------------------------------------------------------------------------

class DZOB_OT_tools_assign_selections(bpy.types.Operator):
    """Put the selected vertices of the active mesh into each of the named selections (created when missing)"""

    bl_idname = "dzob.tools_assign_selections"
    bl_label = "Assign Selections"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.object is not None and context.object.type == 'MESH'

    def execute(self, context):
        rv = _tools()
        names = rv.csv_names(context.scene.dzob_tools.bulk_names)
        if not names:
            utils.op_report(self, {'ERROR'}, "Type at least one selection name")
            return {'CANCELLED'}

        try:
            count = rv.assign_selections(context.object, names)
        except Exception as ex:
            return _fail(self, ex)

        if not count:
            utils.op_report(self, {'WARNING'}, "No vertices selected: the selections were created empty")
        else:
            utils.op_report(self, {'INFO'}, "%d vertices assigned to %s" % (count, ", ".join(names)))
        return {'FINISHED'}


class DZOB_OT_tools_add_axis(bpy.types.Operator):
    """Add two points named as the axis to the Memory LOD, centred on the 3D cursor (the Memory LOD is made when there is none)"""

    bl_idname = "dzob.tools_add_axis"
    bl_label = "Add Axis at Cursor"
    bl_options = {'REGISTER', 'UNDO'}

    axis_name: bpy.props.StringProperty(name="Name", default="door1_axis")
    direction: bpy.props.EnumProperty(
        name = "Direction",
        items = (('X', "X", ""), ('Y', "Y", ""), ('Z', "Z", "")),
        default = 'X'
    )
    length: bpy.props.FloatProperty(name="Length", default=1.0, min=0.001, subtype='DISTANCE', unit='LENGTH')

    def execute(self, context):
        name = self.axis_name.strip()
        if not name:
            utils.op_report(self, {'ERROR'}, "The axis has no name")
            return {'CANCELLED'}

        try:
            memory, added = _tools().add_axis(context, name, self.direction, self.length)
        except Exception as ex:
            return _fail(self, ex)

        if not added:
            utils.op_report(self, {'INFO'}, "%s already exists in %s" % (name, memory.name))
        else:
            utils.op_report(self, {'INFO'}, "Axis %s added to %s" % (name, memory.name))
        return {'FINISHED'}


class DZOB_OT_tools_add_lod(bpy.types.Operator):
    """Add an empty mesh object marked as a LOD of the chosen type, in the active collection"""

    bl_idname = "dzob.tools_add_lod"
    bl_label = "Add Empty LOD"
    bl_options = {'REGISTER', 'UNDO'}

    lod_type: bpy.props.EnumProperty(name="LOD Type", items=data.enum_lod_types, default=str(data.LOD.MEMORY))
    resolution: bpy.props.IntProperty(name="Resolution", default=0, min=0)

    def execute(self, context):
        from ..utilities import lod as lodutils

        lod = int(self.lod_type)
        resolution = self.resolution if lod in data.lod_has_resolution else 0
        try:
            if context.object and context.object.mode != 'OBJECT':
                bpy.ops.object.mode_set(mode='OBJECT')
            obj = _tools().new_lod(context, lodutils.format_lod_name(lod, resolution), lod, resolution)
            for item in context.selected_objects:
                item.select_set(False)
            obj.select_set(True)
            context.view_layer.objects.active = obj
        except Exception as ex:
            return _fail(self, ex)

        return {'FINISHED'}


class DZOB_PT_tools_selections(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = CATEGORY
    bl_label = "Selections & Memory"
    bl_parent_id = "DZOB_PT_group_model"
    bl_order = 1
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        tools = context.scene.dzob_tools
        _hint(layout, "Named selections, Memory axes and empty LODs")

        box = layout.box()
        box.label(text="Several Selections at Once", icon='GROUP_VERTEX')
        box.prop(tools, "bulk_names", text="", placeholder="camo, door1, ...")
        box.operator("dzob.tools_assign_selections", icon='ADD')

        box = layout.box()
        box.label(text="Memory Axis", icon='EMPTY_ARROWS')
        col = box.column(align=True)
        col.prop(tools, "axis_name")
        row = col.row(align=True)
        row.prop(tools, "axis_direction", expand=True)
        col.prop(tools, "axis_length")
        op = box.operator("dzob.tools_add_axis", icon='PIVOT_CURSOR')
        op.axis_name = tools.axis_name
        op.direction = tools.axis_direction
        op.length = tools.axis_length

        box = layout.box()
        box.label(text="Empty LOD", icon='MESH_DATA')
        col = box.column(align=True)
        col.prop(tools, "new_lod_type", text="")
        has_resolution = int(tools.new_lod_type) in data.lod_has_resolution
        if has_resolution:
            col.prop(tools, "new_lod_resolution")
        op = box.operator("dzob.tools_add_lod", icon='ADD')
        op.lod_type = tools.new_lod_type
        op.resolution = tools.new_lod_resolution if has_resolution else 0


# ----------------------------------------------------------------------------
# Animations & config
# ----------------------------------------------------------------------------

class DZOB_OT_tools_animation_add(bpy.types.Operator):
    """Add a model.cfg animation"""

    bl_idname = "dzob.tools_animation_add"
    bl_label = "Add Animation"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        tools = context.scene.dzob_tools
        item = tools.animations.add()
        number = len(tools.animations)
        item.name = "Door%d" % number
        item.selection = item.source = "door%d" % number
        item.axis = "door%d_axis" % number
        tools.animations_index = len(tools.animations) - 1
        return {'FINISHED'}


class DZOB_OT_tools_animation_remove(bpy.types.Operator):
    """Remove the active animation"""

    bl_idname = "dzob.tools_animation_remove"
    bl_label = "Remove Animation"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return active_animation(context.scene.dzob_tools) is not None

    def execute(self, context):
        tools = context.scene.dzob_tools
        tools.animations.remove(tools.animations_index)
        tools.animations_index = max(0, min(tools.animations_index, len(tools.animations) - 1))
        return {'FINISHED'}


class DZOB_OT_tools_door_wizard(bpy.types.Operator):
    """Set up a door: a rotation animation, its vertical hinge axis in Memory at the 3D cursor (move the points onto the hinge), and for buildings the Doors class in config.cpp"""

    bl_idname = "dzob.tools_door_wizard"
    bl_label = "Door Wizard"
    bl_options = {'REGISTER', 'UNDO'}

    door_name: bpy.props.StringProperty(
        name = "Selection",
        description = "Named selection of the door wing",
        default = "door1"
    )
    source: bpy.props.StringProperty(
        name = "Source",
        description = "Door class in config.cpp (double doors: the same source for both wings)",
        default = "door1"
    )
    angle: bpy.props.FloatProperty(
        name = "Open Angle",
        description = "How far the door opens (negative: the other way)",
        default = 1.57079632679,
        subtype = 'ANGLE'
    )

    def invoke(self, context, event):
        tools = context.scene.dzob_tools
        number = 1
        names = {item.selection.lower() for item in tools.animations}
        while "door%d" % number in names:
            number += 1
        self.door_name = self.source = "door%d" % number
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        tools = context.scene.dzob_tools
        selection = self.door_name.strip()
        if not selection:
            utils.op_report(self, {'ERROR'}, "The door has no selection name")
            return {'CANCELLED'}

        for item in tools.animations:
            if item.selection.lower() == selection.lower() or item.name.lower() == selection.title().lower():
                utils.op_report(self, {'INFO'}, "The animation of %s already exists: nothing added" % selection)
                return {'FINISHED'}

        try:
            axis = selection + "_axis"
            memory, _added = _tools().add_axis(context, axis, 'Z', 1.0)
        except Exception as ex:
            return _fail(self, ex)

        item = tools.animations.add()
        item.name = selection.title()
        item.anim_type = 'rotation'
        item.selection = selection
        item.source = self.source.strip() or selection
        item.axis = axis
        item.angle1 = self.angle
        tools.animations_index = len(tools.animations) - 1
        tools.bulk_names = selection

        utils.op_report(self, {'INFO'}, "Door %s: animation added, axis %s in %s. Move its points onto the hinge and assign the door faces to %s" % (selection, axis, memory.name, selection))
        return {'FINISHED'}


class DZOB_OT_tools_prepare_selections(bpy.types.Operator):
    """Add the selections the asset type needs, empty, without touching those that exist: hidden selections in the visual LODs; for buildings class=house, the door selections in every LOD, their axes and action points in Memory, and the ladder selections"""

    bl_idname = "dzob.tools_prepare_selections"
    bl_label = "Prepare Selections"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        tools = context.scene.dzob_tools
        project = context.scene.dzob_project
        try:
            rv = _tools()
            lods = rv.scope_lods(context)
            if not lods:
                utils.op_report(self, {'ERROR'}, "There are no LOD objects")
                return {'CANCELLED'}
            changed = rv.prepare_selections(lods, project.asset_type, tools.animations, project.hidden_selections, tools.ladders)
        except Exception as ex:
            return _fail(self, ex)

        for line in changed:
            print("DZOB: prepared", line)
        utils.op_report(self, {'INFO'}, "Prepared %d selection(s); existing ones were left as they are" % len(changed))
        return {'FINISHED'}


def _default_config_path(context, name):
    try:
        from . import tool_asset
        folder = tool_asset.addon_dir(context)
    except Exception:
        folder = ""

    if not folder:
        folder = os.path.dirname(bpy.data.filepath) if bpy.data.filepath else os.path.expanduser("~")

    return os.path.join(folder, name)


def _spec(context, lods):
    from ..utilities import configgen, asset
    return configgen.AssetSpec.from_project(context.scene.dzob_project, sections=asset.visual_sections(lods))


class DZOB_OT_tools_write_model_cfg(bpy.types.Operator, ExportHelper):
    """Write model.cfg of the model: skeleton and animations from this panel, sections from the visual LODs. Names from the DayZ tab (Project)"""

    bl_idname = "dzob.tools_write_model_cfg"
    bl_label = "Write model.cfg"
    bl_options = {'REGISTER'}

    filename_ext = ".cfg"
    filter_glob: bpy.props.StringProperty(default="*.cfg", options={'HIDDEN'})

    def invoke(self, context, event):
        self.filepath = _default_config_path(context, "model.cfg")
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        try:
            from ..utilities import configgen
            spec = _spec(context, _tools().scope_lods(context))
            skeleton = list(data.dayz_temporary_skeleton.items()) if spec.asset_type == 'CLOTHING' else ()
            with utils.ExportFileHandler(self.filepath, "wb") as file:
                file.write(configgen.model_cfg(spec, skeleton).encode("utf-8"))
        except Exception as ex:
            return _fail(self, ex)

        utils.op_report(self, {'INFO'}, "Written %s" % self.filepath)
        return {'FINISHED'}


class DZOB_OT_tools_write_config_cpp(bpy.types.Operator, ExportHelper):
    """Write config.cpp of the model: class, names and inventory from the DayZ tab (Project); for buildings the Doors class of the rotation animations"""

    bl_idname = "dzob.tools_write_config_cpp"
    bl_label = "Write config.cpp"
    bl_options = {'REGISTER'}

    filename_ext = ".cpp"
    filter_glob: bpy.props.StringProperty(default="*.cpp", options={'HIDDEN'})

    def invoke(self, context, event):
        self.filepath = _default_config_path(context, "config.cpp")
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        try:
            from ..utilities import configgen
            spec = _spec(context, _tools().scope_lods(context))
            problems = configgen.validate(spec)
            if problems:
                utils.op_report(self, {'ERROR'}, problems[0])
                return {'CANCELLED'}
            with utils.ExportFileHandler(self.filepath, "wb") as file:
                file.write(configgen.config_cpp(spec).encode("utf-8"))
        except Exception as ex:
            return _fail(self, ex)

        utils.op_report(self, {'INFO'}, "Written %s" % self.filepath)
        return {'FINISHED'}


class DZOB_UL_tools_animations(bpy.types.UIList):
    ICONS = {'rotation': 'DRIVER_ROTATIONAL_DIFFERENCE', 'translation': 'ORIENTATION_GLOBAL', 'hide': 'HIDE_ON'}

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.prop(item, "name", text="", emboss=False, icon=self.ICONS.get(item.anim_type, 'ANIM'))
        sub = row.row()
        sub.alignment = 'RIGHT'
        sub.label(text=item.selection)


class DZOB_PT_tools_animations(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = CATEGORY
    bl_label = "Animations & Config"
    bl_parent_id = "DZOB_PT_group_rigging"
    bl_order = 3
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        tools = context.scene.dzob_tools
        project = context.scene.dzob_project
        _hint(layout, "Doors, hatches, levers: model.cfg and config.cpp")

        col = layout.column(align=True)
        col.prop(project, "model_name")
        col.prop(project, "asset_type", text="Type")

        row = layout.row()
        row.template_list("DZOB_UL_tools_animations", "", tools, "animations", tools, "animations_index", rows=3)
        side = row.column(align=True)
        side.operator("dzob.tools_animation_add", text="", icon='ADD')
        side.operator("dzob.tools_animation_remove", text="", icon='REMOVE')

        item = active_animation(tools)
        if item is not None:
            box = layout.box()
            box.row().prop(item, "anim_type", expand=True)
            col = box.column(align=True)
            col.prop(item, "selection")
            col.prop(item, "source")
            if item.anim_type in ('rotation', 'translation'):
                row = box.row(align=True)
                memory = _memory(context) if item.memory else None
                if memory is not None:
                    row.prop_search(item, "axis", memory, "vertex_groups", icon='EMPTY_ARROWS')
                else:
                    row.prop(item, "axis", icon='EMPTY_ARROWS')
                if not memory or memory.vertex_groups.get(item.axis) is None:
                    op = row.operator("dzob.tools_add_axis", text="", icon='ADD')
                    op.axis_name = item.axis
                    op.direction = 'Z' if item.anim_type == 'rotation' else 'X'
                    op.length = 1.0
                box.prop(item, "memory")
            col = box.column(align=True)
            col.prop(item, "min_value")
            col.prop(item, "max_value")
            col = box.column(align=True)
            if item.anim_type == 'rotation':
                col.prop(item, "angle0")
                col.prop(item, "angle1")
            elif item.anim_type == 'translation':
                col.prop(item, "offset0")
                col.prop(item, "offset1")
            else:
                col.prop(item, "hide_value")

        row = layout.row(align=True)
        row.operator("dzob.tools_door_wizard", icon='HOME')
        row.operator("dzob.tools_prepare_selections", icon='GROUP_VERTEX')

        if project.asset_type in ('BUILDING', 'PROP'):
            box = layout.box()
            box.label(text="Building", icon='HOME')
            col = box.column(align=True)
            col.prop(tools, "door_sound")
            col.prop(tools, "ladders")

        box = layout.box()
        box.prop(tools, "show_config", icon='TRIA_DOWN' if tools.show_config else 'TRIA_RIGHT', emboss=False)
        if tools.show_config:
            col = box.column(align=True)
            col.prop(project, "hidden_selections")
            col.prop(tools, "hidden_textures")
            col.prop(tools, "hidden_materials")
            col = box.column(align=True)
            col.prop(tools, "skeleton_name", placeholder=(project.model_name or "model") + "_skeleton")
            col.prop(tools, "sections")
            box.label(text="Names and classes: DayZ tab, Manual > Project", icon='BLANK1')

        row = layout.row(align=True)
        row.operator("dzob.tools_write_model_cfg", text="model.cfg", icon='EXPORT')
        row.operator("dzob.tools_write_config_cpp", text="config.cpp", icon='EXPORT')


def _memory(context):
    try:
        return _tools().memory_lod(context)
    except Exception:
        return None


# ----------------------------------------------------------------------------
# Validation > Whole model
# ----------------------------------------------------------------------------

class DZOB_OT_tools_check_model(bpy.types.Operator):
    """Check all LODs of the model against the DayZ rules: what every model needs, the animation axes, and the rules of its type"""

    bl_idname = "dzob.tools_check_model"
    bl_label = "Check Model"
    bl_options = {'REGISTER'}

    def execute(self, context):
        tools = context.scene.dzob_tools
        try:
            from ..fit import validation
            from ..utilities import asset

            if context.object and context.object.mode != 'OBJECT':
                bpy.ops.object.mode_set(mode='OBJECT')

            lods = _tools().scope_lods(context)
            profile = validation.auto_profile(context.scene) if tools.check_profile == 'AUTO' else tools.check_profile

            report = asset.Report()
            if not lods:
                report.error("There are no LOD objects")
            else:
                asset.check_model(context, lods, _spec(context, lods), report)
                for level, text, obj in validation.model_rules(lods, profile, tools.animations, tools.ladders, include_generic=False):
                    report.add(level, text, obj)
        except Exception as ex:
            return _fail(self, ex)

        tools.check_lines.clear()
        order = {'ERROR': 0, 'WARNING': 1, 'INFO': 2, 'OK': 3}
        for level, text, obj in sorted(report.lines, key=lambda line: order.get(line[0], 4)):
            line = tools.check_lines.add()
            line.level = level
            line.text = text
            line.object = obj
        tools.check_done = True

        message = "%d error(s), %d warning(s)" % (report.errors, report.warnings)
        utils.op_report(self, {'WARNING'} if report.errors or report.warnings else {'INFO'}, message)
        return {'FINISHED'}


class DZOB_PT_tools_check(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = CATEGORY
    bl_label = "Whole Model"
    bl_parent_id = "DZOB_PT_validation"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        tools = context.scene.dzob_tools
        _hint(layout, "All LODs against the DayZ rules of the type")

        col = layout.column(align=True)
        col.prop(context.scene.dzob_project, "collection", text="LODs")
        col.prop(tools, "check_profile")
        row = layout.row()
        row.scale_y = 1.2
        row.operator("dzob.tools_check_model", icon='CHECKBOX_HLT')

        if tools.check_done:
            errors = sum(1 for line in tools.check_lines if line.level == 'ERROR')
            warnings = sum(1 for line in tools.check_lines if line.level == 'WARNING')
            layout.label(text="%d error(s), %d warning(s)" % (errors, warnings), icon='CANCEL' if errors else ('ERROR' if warnings else ICON_DONE))
            layout.template_list("DZOB_UL_check_lines", "dzob_tools", tools, "check_lines", tools, "check_index", rows=4)


# ----------------------------------------------------------------------------
# Materials > Favorites
# ----------------------------------------------------------------------------

class DZOB_OT_tools_favorite_add(bpy.types.Operator):
    """Keep the active material (its texture and RVMAT) as a favorite. A favorite with the same paths is updated"""

    bl_idname = "dzob.tools_favorite_add"
    bl_label = "Add Active Material"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.object is not None and context.object.active_material is not None

    def execute(self, context):
        from ..fit import host

        tools = context.scene.dzob_tools
        material = context.object.active_material
        texture, rvmat = host.material_paths(material)
        if not texture and not rvmat:
            utils.op_report(self, {'ERROR'}, "%s has no texture or RVMAT path (Material properties > DayZ Material)" % material.name)
            return {'CANCELLED'}

        for index, item in enumerate(tools.favorites):
            if item.texture.lower() == texture.lower() and item.rvmat.lower() == rvmat.lower():
                item.name = material.name
                tools.favorites_index = index
                utils.op_report(self, {'INFO'}, "Favorite %s updated" % item.name)
                return {'FINISHED'}

        item = tools.favorites.add()
        item.name = material.name
        item.texture = texture
        item.rvmat = rvmat
        tools.favorites_index = len(tools.favorites) - 1
        utils.op_report(self, {'INFO'}, "Added to favorites: %s" % item.name)
        return {'FINISHED'}


class DZOB_OT_tools_favorite_remove(bpy.types.Operator):
    """Remove the active favorite (materials made from it stay)"""

    bl_idname = "dzob.tools_favorite_remove"
    bl_label = "Remove Favorite"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return active_favorite(context.scene.dzob_tools) is not None

    def execute(self, context):
        tools = context.scene.dzob_tools
        tools.favorites.remove(tools.favorites_index)
        tools.favorites_index = max(0, min(tools.favorites_index, len(tools.favorites) - 1))
        return {'FINISHED'}


class DZOB_OT_tools_favorite_apply(bpy.types.Operator):
    """Put the favorite on the selected faces of the active mesh (all faces when none are selected). The material is reused when one with the same paths exists"""

    bl_idname = "dzob.tools_favorite_apply"
    bl_label = "Apply Favorite"
    bl_options = {'REGISTER', 'UNDO'}

    whole_object: bpy.props.BoolProperty(
        name = "Whole Object",
        description = "Every face of the object, not only the selected ones"
    )

    @classmethod
    def poll(cls, context):
        return context.object is not None and context.object.type == 'MESH' and active_favorite(context.scene.dzob_tools) is not None

    def execute(self, context):
        item = active_favorite(context.scene.dzob_tools)
        try:
            rv = _tools()
            material = rv.find_or_create_material(item.name, item.texture, item.rvmat)
            count = rv.apply_material(context.object, material, self.whole_object)
        except Exception as ex:
            return _fail(self, ex)

        utils.op_report(self, {'INFO'}, "%s: %d faces" % (material.name, count))
        return {'FINISHED'}


class DZOB_OT_tools_favorite_fire(bpy.types.Operator):
    """Make the favorite the penetration material of the Fire Geometry: every face of the active Fire Geometry LOD, or of all Fire Geometry LODs of the model"""

    bl_idname = "dzob.tools_favorite_fire"
    bl_label = "Use for Fire Geometry"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return active_favorite(context.scene.dzob_tools) is not None

    def execute(self, context):
        item = active_favorite(context.scene.dzob_tools)
        try:
            rv = _tools()
            targets = rv.fire_geometry_targets(context)
            if not targets:
                utils.op_report(self, {'ERROR'}, "There is no Fire Geometry LOD")
                return {'CANCELLED'}
            material = rv.find_or_create_material(item.name, item.texture, item.rvmat)
            faces = sum(rv.apply_material(obj, material, True) for obj in targets)
        except Exception as ex:
            return _fail(self, ex)

        utils.op_report(self, {'INFO'}, "Fire Geometry material %s: %d LOD(s), %d faces" % (material.name, len(targets), faces))
        return {'FINISHED'}


class DZOB_UL_tools_favorites(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.prop(item, "name", text="", emboss=False, icon='MATERIAL')
        sub = row.row()
        sub.alignment = 'RIGHT'
        sub.label(text=os.path.basename((item.rvmat or item.texture).replace("\\", "/")))


class DZOB_PT_tools_favorites(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = CATEGORY
    bl_label = "Favorites"
    bl_parent_id = "DZOB_PT_materials"
    bl_order = 4
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        tools = context.scene.dzob_tools
        _hint(layout, "Materials you use often, saved in the .blend")

        row = layout.row()
        row.template_list("DZOB_UL_tools_favorites", "", tools, "favorites", tools, "favorites_index", rows=3)
        side = row.column(align=True)
        side.operator("dzob.tools_favorite_add", text="", icon='ADD')
        side.operator("dzob.tools_favorite_remove", text="", icon='REMOVE')

        item = active_favorite(tools)
        if item is None:
            return

        col = layout.column(align=True)
        col.prop(item, "texture")
        col.prop(item, "rvmat")
        row = layout.row(align=True)
        row.operator("dzob.tools_favorite_apply", text="Selected Faces").whole_object = False
        row.operator("dzob.tools_favorite_apply", text="Whole Object").whole_object = True
        layout.operator("dzob.tools_favorite_fire", icon='SHADING_RENDERED')


# ----------------------------------------------------------------------------

classes = (
    DZOB_PG_tools_animation,
    DZOB_PG_tools_favorite,
    DZOB_PG_tools_batch_result,
    DZOB_PG_asset_collection,
    DZOB_OT_tools_asset_new,
    DZOB_OT_tools_asset_add,
    DZOB_OT_tools_asset_remove,
    DZOB_OT_tools_asset_select,
    DZOB_OT_tools_batch_export,
    DZOB_UL_tools_assets,
    DZOB_UL_tools_batch_results,
    DZOB_PT_tools_assets,
    DZOB_OT_tools_assign_selections,
    DZOB_OT_tools_add_axis,
    DZOB_OT_tools_add_lod,
    DZOB_PT_tools_selections,
    DZOB_OT_tools_animation_add,
    DZOB_OT_tools_animation_remove,
    DZOB_OT_tools_door_wizard,
    DZOB_OT_tools_prepare_selections,
    DZOB_OT_tools_write_model_cfg,
    DZOB_OT_tools_write_config_cpp,
    DZOB_UL_tools_animations,
    DZOB_PT_tools_animations,
    DZOB_OT_tools_check_model,
    DZOB_PT_tools_check,
    DZOB_OT_tools_favorite_add,
    DZOB_OT_tools_favorite_remove,
    DZOB_OT_tools_favorite_apply,
    DZOB_OT_tools_favorite_fire,
    DZOB_UL_tools_favorites,
    DZOB_PT_tools_favorites,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.utils.register_class(DZOB_PG_tools)

    bpy.types.Scene.dzob_tools = bpy.props.PointerProperty(type=DZOB_PG_tools)
    bpy.types.Collection.dzob_asset = bpy.props.PointerProperty(type=DZOB_PG_asset_collection)

    print("\t" + "UI: DayZ Model Tools extras")


def unregister():
    del bpy.types.Collection.dzob_asset
    del bpy.types.Scene.dzob_tools

    bpy.utils.unregister_class(DZOB_PG_tools)
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)

    print("\t" + "UI: DayZ Model Tools extras")
