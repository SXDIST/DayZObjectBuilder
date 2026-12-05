# The VEHICLE kind of the DayZ tab: a car or a motorbike fitted to a vanilla vehicle. Ported from the vehicles panel
# of DayZ Model Tools (modules/vehicle_ui.py); the work is done by fit/vehicle_fit.py (cars), fit/moto_fit.py
# (motorbikes) and fit/vehicle_check.py (the check).
#
#   2. Vanilla Template  which vanilla car or motorbike it drives like (driving, engine, sounds, crew are inherited);
#                        the wheels must be separate mesh pieces; what the last check found
#   3. Check             wheels, steering wheel / handlebar, seats, lights, doors, colored on the model
#   4. Into the Game     "Create Vehicle" / "Create Motorbike": model with LODs, Geometry, View / Fire Geometry,
#                        Memory, the wheels and doors as separate parts, model.cfg animations, config.cpp, the
#                        vehicle script in scripts/4_World; "Show Rider" seats the vanilla rider on a motorbike
#
# The vanilla templates come from the vanilla library (Paths & Vanilla Library: "Car templates", "Motorbike
# templates"), built from the user's own unpacked game data.


import os
import traceback

import bpy

from ..utilities import generic as utils
from . import kinds


# ------------------------------------------------------------------------------------------ choices

_TEMPLATE_ITEMS = {}


def _libraries():
    """(cars, motorbikes) of the vanilla library; {} for a part that is not built."""

    from ..fit import moto_templates
    from ..fit import vehicle_templates

    return vehicle_templates.available(), moto_templates.available()


def template_items(self, context):
    """The vanilla cars, then the motorbikes. Blender keeps references to the strings: cached."""

    cars, motos = _libraries()
    key = (tuple(sorted(cars)), tuple(sorted(motos)))
    if key not in _TEMPLATE_ITEMS:
        rows = []
        for name, entry in sorted(cars.items(), key=lambda item: item[1].get('label', item[0])):
            rows.append((name, entry.get('label', name),
                         "Drives like the vanilla %s: driving, engine, sounds, crew and doors as vanilla" % name))
        for name, entry in sorted(motos.items(), key=lambda item: item[1].get('label', item[0])):
            rows.append((name, entry.get('label', name),
                         "Rides like the vanilla %s: the rider pose, steering, wheel and damper animations are set up automatically" % name))
        if not rows:
            rows.append(('NONE', "Build the vanilla templates first", "The vanilla car and motorbike templates are built from your game data in Paths & Vanilla Library"))
        _TEMPLATE_ITEMS[key] = rows

    return _TEMPLATE_ITEMS[key]


def _template_changed(self, context):
    self.found = ""


class DZOB_PG_vehicle(bpy.types.PropertyGroup):
    template: bpy.props.EnumProperty(
        name = "Vanilla Template",
        description = "The vanilla vehicle it drives like. Driving, engine, gearbox, sounds and crew are inherited from it, and the model is fitted to its wheels, seats and rider",
        items = template_items,
        update = _template_changed
    )
    found: bpy.props.StringProperty(
        name = "Found",
        description = "What the last check found in the model",
        default = ""
    )


# ------------------------------------------------------------------------------------------ helpers

def _settings(context):
    return context.scene.dzob_vehicle


def _is_moto(template):
    from ..fit import moto_templates

    return template in moto_templates.available()


def _template(context):
    """The chosen template, or a readable error."""

    template = _settings(context).template
    cars, motos = _libraries()
    if template in cars or template in motos:
        return template
    if not cars and not motos:
        raise RuntimeError("The vanilla car and motorbike templates are not built yet (Paths & Vanilla Library)")
    raise RuntimeError("Pick a vanilla template in step 2")


def _clean(text):
    return (text or "").replace('"', "'").strip()


def _names(context, objs):
    """(mod root, mod, class name, display name)."""

    from ..fit import host

    root = host.mod_root(context)
    if not root:
        raise RuntimeError("Set the project root (P:\\) in Paths & Vanilla Library")
    project = context.scene.dzob_project
    mod = host.safe_name(os.path.basename(root))
    model = project.model_name if project.model_name not in ("", "my_item") else ""
    name = host.safe_name(project.class_name or model or "%s_%s" % (mod, objs[0].name))
    return root, mod, name, _clean(project.display_name) or name


def _summary(name, item, info, log, moto):
    found = log.get('found', {})
    if moto:
        rider = log.get('rider', {})
        return "%s: 2 wheels, scale %.2f, hands %+.0f cm, seat %+.0f cm, %d steering parts | %s" % (
            name, rider.get('scale', 1.0), rider.get('hands_cm', 0.0), rider.get('seat_cm', 0.0), found.get('steer_parts', 0), item)
    yes = lambda value: "yes" if value else "no"
    return "%s: 4 wheels, steering wheel %s, %d seats, lights %s | %s" % (
        name, yes(found.get('steering')), len(found.get('seats', [])), yes(found.get('lights')), item)


# ------------------------------------------------------------------------------------------ operators

class DZOB_OT_vehicle_create(bpy.types.Operator):
    """Finds the wheels, steering wheel or handlebar, seats and lights, and writes the vehicle fitted to the vanilla template: model with LODs, Geometry, View and Fire Geometry, Memory, the wheels (and doors) as separate parts, model.cfg animations, config.cpp and the vehicle script"""

    bl_idname = "dzob.vehicle_create"
    bl_label = "Create Vehicle"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        from ..fit import buldozer
        from ..fit import vehicle_fit
        from . import tool_dayz

        if context.mode != 'OBJECT' and bpy.ops.object.mode_set.poll():
            bpy.ops.object.mode_set(mode='OBJECT')

        log = {}
        try:
            template = _template(context)
            moto = _is_moto(template)
            objs = [obj for obj in tool_dayz.source_parts(context) if obj.type == 'MESH']
            if not objs:
                raise RuntimeError("The model has no mesh")
            root, mod, name, display = _names(context, objs)
            item = os.path.join(root, name)
            prefix = "%s\\%s" % (mod, name)
            description = _clean(context.scene.dzob_project.description)
            files, _info = vehicle_fit.build(context, objs, template, item, prefix, name, display, log, description)
        except Exception as ex:
            traceback.print_exc()
            tool_dayz.set_result(context, "ERROR: %s" % ex)
            utils.op_report(self, {'ERROR'}, "The vehicle could not be made: %s" % ex)
            return {'CANCELLED'}

        buldozer.remember(context, 'VEHICLE', files['vehicle'])
        text = _summary(name, item, _info, log, moto)
        tool_dayz.set_result(context, text)
        utils.op_report(self, {'INFO'}, text)
        return {'FINISHED'}


class DZOB_OT_vehicle_rider(bpy.types.Operator):
    """Seats the vanilla rider with the vanilla steering animation on the created motorbike. Frames 0 to 20 of the timeline: full lock left, straight (10), right"""

    bl_idname = "dzob.vehicle_rider"
    bl_label = "Show Rider"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return any(collection.get('dzob_moto_origin') for collection in bpy.data.collections)

    def execute(self, context):
        from ..fit import moto_fit

        try:
            moto_fit.rider_preview(context)
        except Exception as ex:
            traceback.print_exc()
            utils.op_report(self, {'ERROR'}, "Show Rider: %s" % ex)
            return {'CANCELLED'}

        utils.op_report(self, {'INFO'}, "The rider sits on the motorbike. Frames 0 to 20 of the timeline show the steering")
        return {'FINISHED'}


# ------------------------------------------------------------------------------------------ panel parts

def _moto(context):
    try:
        return _is_moto(_settings(context).template)
    except Exception:
        return False


def create_text(context):
    """The Create button says Motorbike for a motorbike template."""

    return "Create Motorbike" if _moto(context) else "Create Vehicle"


def draw_setup(layout, context):
    settings = _settings(context)
    cars, motos = _libraries()

    if cars or motos:
        col = layout.column()
        col.scale_y = 1.2
        col.prop(settings, "template", text="")
        template = settings.template
        if template in motos:
            layout.label(text="Rides like the vanilla %s" % template, icon='INFO')
        elif template in cars:
            layout.label(text="Drives like the vanilla %s" % template, icon='INFO')

    missing = [(key, text) for key, text, lib in (("vehicles", "Build Car Templates", cars), ("motorbikes", "Build Motorbike Templates", motos))
               if not lib]
    if missing:
        box = layout.box()
        kinds.note(box, "Needs the vanilla templates, read once from your game data (P:\\DZ)", icon='ERROR' if not (cars or motos) else 'INFO')
        for key, text in missing:
            op = box.operator("dzob.library_build", text=text, icon='IMPORT')
            op.key = key

    kinds.note(layout, "The wheels must be separate mesh pieces, not merged with the body or frame")

    if settings.found:
        box = layout.box()
        box.label(text="Last check found:", icon='VIEWZOOM')
        text = settings.found
        for part in text.split(", "):
            box.label(text=part)


def draw_after_create(layout, context):
    if _moto(context):
        row = layout.row(align=True)
        row.scale_y = 1.2
        row.operator("dzob.vehicle_rider", icon='ARMATURE_DATA')


def check(context, report):
    from ..fit import host
    from ..fit import vehicle_check
    from . import tool_dayz

    settings = _settings(context)
    if not host.project_root():
        report.error("Set the project root (P:\\) in Paths & Vanilla Library")
    else:
        report.ok("Goes into %s" % host.mod_root(context))

    settings.found = ""
    template = _template(context)
    objs = [obj for obj in tool_dayz.source_parts(context) if obj.type == 'MESH']
    if not objs:
        report.error("The model has no mesh")
        return

    if context.mode != 'OBJECT' and bpy.ops.object.mode_set.poll():
        bpy.ops.object.mode_set(mode='OBJECT')
    settings.found = vehicle_check.check(context, objs, template, report) or ""


KIND = kinds.register_kind(kinds.Kind(
    key = 'VEHICLE',
    setup_label = "2. Vanilla Template",
    create_operator = "dzob.vehicle_create",
    create_text = create_text,
    create_icon = 'AUTO',
    center = 'GROUND',
    draw_setup = draw_setup,
    check = check,
    draw_after_create = draw_after_create,
))


classes = (
    DZOB_PG_vehicle,
    DZOB_OT_vehicle_create,
    DZOB_OT_vehicle_rider,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)

    bpy.types.Scene.dzob_vehicle = bpy.props.PointerProperty(type=DZOB_PG_vehicle)


def unregister():
    del bpy.types.Scene.dzob_vehicle

    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
