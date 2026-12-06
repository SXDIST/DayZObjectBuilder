# The BUILDING kind of the DayZ tab: a downloaded building into a mod with one button.
#
# Ported from DayZ Model Tools (MIT, see data/CREDITS.md): modules/building_ui.py and the building part
# of modules/model_check.py. The work is done by fit/building_fit.py: doors and glass are found by
# name or shape (or marked by hand here), Geometry is built from boxes of a voxel model, Roadway from
# the floors and stair ramps, View and Fire Geometry with penetration materials, Memory with the door
# hinges, the doors open as animated parts (model.cfg + class Doors in config.cpp).


import os
import traceback

import bpy

from ..utilities import generic as utils
from . import kinds


KIND = 'BUILDING'


class DZOB_PG_building(bpy.types.PropertyGroup):
    """What the last check found in the building (shown in step 2)."""

    checked: bpy.props.BoolProperty(default=False)
    doors: bpy.props.IntProperty(default=0)
    doors_marked: bpy.props.BoolProperty(default=False)
    glass_faces: bpy.props.IntProperty(default=0)
    buildings_in_file: bpy.props.IntProperty(default=1)
    ignored_objects: bpy.props.IntProperty(default=0)
    door_share: bpy.props.FloatProperty(default=0.0)
    size: bpy.props.FloatVectorProperty(size=3, default=(0.0, 0.0, 0.0))
    source_name: bpy.props.StringProperty(default="")


def _object_mode(context):
    if context.mode != 'OBJECT' and bpy.ops.object.mode_set.poll():
        bpy.ops.object.mode_set(mode='OBJECT')


def _remember_findings(context, log, size=None):
    settings = context.scene.dzob_building
    settings.checked = True
    settings.doors = int(log.get('doors', 0))
    settings.doors_marked = bool(log.get('doors_marked', False))
    settings.glass_faces = int(log.get('glass_faces', 0))
    settings.buildings_in_file = int(log.get('buildings_in_file', 1))
    settings.ignored_objects = len(log.get('ignored_objects', []))
    settings.door_share = float(log.get('door_share', 0.0))
    if size is not None:
        settings.size = size
    source = context.scene.dzob_project.source
    settings.source_name = source.name if source else ""


# ------------------------------------------------------------------------------------ operators

class DZOB_OT_building_mark_door(bpy.types.Operator):
    """Mark what is selected as a door: whole objects in Object Mode, or faces in Edit Mode. Each marked door gets its own hinge, opening animation, collision and Memory points. Once anything is marked by hand, nothing else is detected as a door"""

    bl_idname = "dzob.building_mark_door"
    bl_label = "Mark as Door"
    bl_options = {'REGISTER', 'UNDO'}

    value: bpy.props.IntProperty(default=1, options={'HIDDEN'})  # 1 door, -1 not a door, 0 clear

    @classmethod
    def description(cls, context, properties):
        if properties.value == -1:
            return "Mark the selected objects or faces as NOT a door, so the automatic detection leaves them alone (a wardrobe, a gate that should not open)"
        if properties.value == 0:
            return "Clear the door marks of the selected objects or faces: the plugin decides again"
        return cls.__doc__

    def execute(self, context):
        from ..fit import model_check

        try:
            _count, message = model_check.mark_door(context, self.value)
        except RuntimeError as ex:
            utils.op_report(self, {'WARNING'}, str(ex))
            return {'CANCELLED'}
        except Exception as ex:
            traceback.print_exc()
            utils.op_report(self, {'ERROR'}, "Marking failed: %s" % ex)
            return {'CANCELLED'}

        context.scene.dzob_building.checked = False
        utils.op_report(self, {'INFO'}, message + ". Press Check Model to see the doors")
        return {'FINISHED'}


class DZOB_OT_building_create(bpy.types.Operator):
    """Make the building: finds the doors and the glass, writes the textures, the model with its collision (Geometry from boxes), Roadway (floors and stairs you can walk on), View and Fire Geometry, Memory, the opening doors (model.cfg) and config.cpp into the mod folder"""

    bl_idname = "dzob.building_create"
    bl_label = "Create Building"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        from ..fit import host
        from ..fit import buldozer
        from ..fit import building_fit
        from .tool_dayz import source_parts, set_result

        _object_mode(context)
        project = context.scene.dzob_project
        log = {}
        try:
            parts = source_parts(context)
            root = host.mod_root(context)
            if not root:
                raise RuntimeError("Set the project root (P:\\) in Paths & Vanilla Library")

            mod = host.safe_name(project.mod_name)
            name = project.class_name.strip() or project.model_name.strip()
            if not name or name == "my_item":
                name = "%s_%s" % (mod, parts[0].name)
            display = project.display_name.strip() or name
            item, files, info = building_fit.build(context, parts, root, name, display, log, source=project.source)
        except Exception as ex:
            traceback.print_exc()
            message = "The building failed: %s" % ex
            set_result(context, message)
            utils.op_report(self, {'ERROR'}, message)
            return {'CANCELLED'}

        _remember_findings(context, log, info.get('size'))
        buldozer.remember(context, KIND, files['building'])
        message = "%s: %d door(s), %d collision boxes, %d floor areas | %s" % (
            os.path.basename(item), log.get('doors', 0), log.get('boxes', 0), log.get('roadway', 0), item)
        if log.get('ignored_objects'):
            message += " | the file has %d buildings, %d objects of the others were left out (pick another part in the Model field)" % (
                log.get('buildings_in_file', 2), len(log['ignored_objects']))
        warning = log.get('door_share', 0) > 0.5
        if warning:
            message += " | WARNING: doors take %d %% of the building, probably the whole building is marked. Clear the marks and mark only the door faces" % int(log['door_share'] * 100)

        set_result(context, message)
        utils.op_report(self, {'WARNING'} if warning else {'INFO'}, message)
        return {'FINISHED'}


# ---------------------------------------------------------------------------------- kind hooks

def _wrapped(layout, text, icon='NONE'):
    from .tool_dayz import wrap_text
    col = layout.column(align=True)
    for index, line in enumerate(wrap_text(text, 44)):
        col.label(text=line, icon=icon if index == 0 else 'BLANK1')


def _draw_mark_tools(layout, context):
    box = layout.box()
    box.label(text="Doors by hand", icon='MOD_EDGESPLIT')
    if context.mode == 'EDIT_MESH':
        _wrapped(box, "Select the faces of one door (L picks a connected piece), then mark them", icon='INFO')
        label = "Mark Selected Faces as Door"
    else:
        _wrapped(box, "Select the door objects, or go to Edit Mode and select the door faces", icon='INFO')
        label = "Mark Selected as Door"
    col = box.column(align=True)
    col.scale_y = 1.15
    col.operator("dzob.building_mark_door", text=label, icon='ADD').value = 1
    row = col.row(align=True)
    row.operator("dzob.building_mark_door", text="Not a Door", icon='REMOVE').value = -1
    row.operator("dzob.building_mark_door", text="Clear Mark", icon='LOOP_BACK').value = 0


def draw_setup(layout, context):
    settings = context.scene.dzob_building
    project = context.scene.dzob_project

    box = layout.box()
    box.label(text="What the plugin found", icon='VIEWZOOM')
    fresh = settings.checked and project.source is not None and settings.source_name == project.source.name
    if not fresh:
        _wrapped(box, "Press Check Model (step 3) to find the doors and the glass and see them colored on the model. Create also finds them by itself", icon='INFO')
    else:
        col = box.column(align=True)
        size = settings.size
        if any(size):
            col.label(text="Size: %.1f x %.1f m, %.1f m high" % (size[0], size[2], size[1]), icon='FULLSCREEN_ENTER')
        how = "marked by hand" if settings.doors_marked else "found by name or shape"
        col.label(text="Doors: %d (%s)" % (settings.doors, how) if settings.doors else "Doors: none (the building stays closed)",
                  icon='CHECKMARK' if settings.doors else 'DOT')
        col.label(text="Glass: %d faces" % settings.glass_faces if settings.glass_faces else "Glass: none", icon='CHECKMARK' if settings.glass_faces else 'DOT')
        if settings.ignored_objects:
            _wrapped(box, "The file has %d buildings. The one of the Model field is used, %d objects of the others are left out" % (settings.buildings_in_file, settings.ignored_objects), icon='ERROR')
        if settings.door_share > 0.5:
            _wrapped(box, "Doors take %d %% of the building: probably the whole building is marked. Clear the marks and mark only the door faces" % int(settings.door_share * 100), icon='ERROR')

    _draw_mark_tools(layout, context)

    _wrapped(layout, "Create makes everything else by itself: collision, floors and stairs to walk on, what bullets and sight hit, the door hinges and animations", icon='HOME')


def check(context, report):
    from ..fit import model_check
    from .tool_dayz import source_parts

    _object_mode(context)
    log = {}
    parts = source_parts(context)
    findings = model_check.building_findings(context, parts, log)
    size = log.get('pose', {}).get('size')
    _remember_findings(context, log, size)
    for level, text in findings:
        report.add(level, text)
    report.info("The doors (colors) and the glass (blue) are shown on the model. The X button removes the colors")


kinds.register_kind(kinds.Kind(
    key = KIND,
    setup_label = "2. Building",
    create_operator = "dzob.building_create",
    create_text = "Create Building",
    create_icon = 'HOME',
    center = 'GROUND',
    draw_setup = draw_setup,
    check = check,
    help_text = "Doors and glass are found by their names or shape. If a door is missed, mark it below",
))


classes = (
    DZOB_PG_building,
    DZOB_OT_building_mark_door,
    DZOB_OT_building_create,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)

    bpy.types.Scene.dzob_building = bpy.props.PointerProperty(type=DZOB_PG_building)


def unregister():
    del bpy.types.Scene.dzob_building

    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
