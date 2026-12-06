# The ITEM kind of the DayZ tab: any model as a pick-up item (food, drink, medicine, a generic item) or a container
# with cargo space (case, crate, chest / cabinet / shelf, tent), with its server types.xml entry. Ported from the
# items panel of DayZ Model Tools (modules/item_ui.py); the work is done by fit/item_fit.py.
# DayZ Model Tools is MIT licensed, Copyright (c) 2026 the DMT authors; see data/CREDITS.md.
#
#   2. What It Is     category (decides the vanilla class it behaves like), hand grip, cargo space with a live
#                     preview, weight, how many on the map
#   4. Into the Game  "Create Item": model, LODs, Geometry, Memory, textures, model.cfg, config.cpp, the grip script,
#                     the types.xml entry
#
# The hand grip and DZOB's Item Grip tool (DayZ tab, Rigging & Animation) work on the same engine fact: a held item is drawn at
# RightHand_Dummy with one fixed, measured matrix (utilities/grip.py). The grip choice here moves the new model into
# the frame of a vanilla item and borrows that item's hand pose, so nothing has to be derived; "Show in Hand" then
# previews the result with the Item Grip tool's measured matrix on the DayZ rig.


import os
import tempfile
import traceback

import bpy

from ..utilities import generic as utils
from . import kinds


CATEGORIES = (
    ('GENERIC', "Generic Item", "Collectible, key, card, trophy, quest item: no use action (Inventory_Base)"),
    ('FOOD', "Food", "Eaten like a box of cereal (BoxCerealCrunchin)"),
    ('DRINK', "Drink (Bottle)", "Drunk and refilled with water like a water bottle (WaterBottle)"),
    ('BANDAGE', "Bandage", "Stops bleeding like a bandage (BandageDressing)"),
    ('PILLS', "Pills", "Taken like painkillers (PainkillerTablets)"),
    ('CASE', "Case / Small Box", "Carried in the inventory with cargo space inside (SmallProtectorCase)"),
    ('CRATE', "Crate", "Placed on the ground with a hologram, cargo space inside (WoodenCrate)"),
    ('CABINET', "Chest / Cabinet / Shelf", "Large container placed on the ground, cargo space inside (SeaChest)"),
    ('TENT', "Tent / Shelter", "Placed like a crate with cargo space inside; it does not pack up (SeaChest)"),
)

# Hand pose clip the "Show in Hand" preview plays the grip on (vanilla one-handed idle)
IDLE_CLIP = r"dz\anims\anm\player\moves\1handed\p_1hd_erc_idle_low.anm"


# ------------------------------------------------------------------------------------------ choices

_GRIP_ITEMS = {}


def grip_items(self, context):
    """Automatic + the vanilla grips of the category + No Rotation. Blender keeps references to the strings: cached."""

    from ..fit import item_fit

    category = getattr(self, "category", 'GENERIC')
    lib = item_fit.load_grips()
    key = (category, len(lib))
    if key not in _GRIP_ITEMS:
        rows = [('AUTO', "Automatic", "The vanilla item most similar in shape and size")]
        for name in sorted(item_fit.grip_names(category)):
            grip = lib[name]
            dims = grip['dims']
            rows.append((name, name, "Held like %s (%s), %.0f x %.0f x %.0f cm" % (
                name, os.path.splitext(os.path.basename(grip['anm']))[0], dims[0] * 100, dims[1] * 100, dims[2] * 100)))
        rows.append(('NONE', "No Rotation", "The model stays as it is; the hand pose is the one of the category's vanilla class"))
        _GRIP_ITEMS[key] = rows

    return _GRIP_ITEMS[key]


def _category_changed(self, context):
    try:
        self.grip = 'AUTO'
    except Exception:
        pass


class DZOB_PG_item(bpy.types.PropertyGroup):
    category: bpy.props.EnumProperty(
        name = "Category",
        description = "What the item is. It inherits the vanilla class it behaves like, so eating, drinking, bandaging, placing and cargo all work as in vanilla",
        items = CATEGORIES,
        default = 'GENERIC',
        update = _category_changed
    )
    grip: bpy.props.EnumProperty(
        name = "Hand Grip",
        description = "How the hand holds it: the model is turned and moved like this vanilla item and gets its hand pose. Automatic picks the most similar shape and size",
        items = grip_items
    )
    cargo_w: bpy.props.IntProperty(
        name = "Columns",
        description = "Cargo space: number of columns (at most 10). 0 = automatic, from the size of the model",
        default = 0,
        min = 0,
        max = 10
    )
    cargo_h: bpy.props.IntProperty(
        name = "Rows",
        description = "Cargo space: number of rows. 0 = automatic, from the size of the model",
        default = 0,
        min = 0,
        max = 100
    )
    nominal: bpy.props.IntProperty(
        name = "On the Map",
        description = "How many the server keeps on the map (types.xml nominal). 0 = 10 items / 4 containers",
        default = 0,
        min = 0,
        max = 1000
    )


# ------------------------------------------------------------------------------------------ helpers

def _settings(context):
    return context.scene.dzob_item


def _kind(category):
    from ..fit import item_fit
    return item_fit.KINDS[category]


def _cargo_preview(context):
    """Cargo space as it will come out of the model and the fields (nothing is built), for the panel."""

    from ..fit import item_fit
    from ..utilities import asset
    from . import tool_dayz

    parts = tool_dayz.source_parts(context, required=False)
    bounds = asset.world_bounds(parts) if parts else None
    if not bounds:
        return None
    settings = _settings(context)
    return item_fit.cargo_size(settings.category, tuple(bounds[1] - bounds[0]), (settings.cargo_w, settings.cargo_h))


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
    return root, mod, name, project.display_name or name


def _grip_choice(settings, category):
    from ..fit import item_fit

    grip = settings.grip
    if grip in ('AUTO', 'NONE') or grip in item_fit.grip_names(category):
        return grip
    return 'AUTO'


def build(context, objs, root, mod, name, display, log):
    """Everything Create writes. Returns (item folder, p3d path, info, types.xml path)."""

    from ..fit import host
    from ..fit import item_fit
    from ..fit import weapon_fit

    settings = _settings(context)
    project = context.scene.dzob_project
    category = settings.category
    item = os.path.join(root, name)
    prefix = "%s\\%s" % (mod, name)
    os.makedirs(utils.long_path(item), exist_ok=True)

    folder = bpy.path.abspath(objs[0].get('dayz_source_folder', '')) or ''
    for obj in objs:
        for material in obj.data.materials:
            if material:
                weapon_fit.attach_textures(material, [folder, os.path.join(folder, 'textures'), os.path.join(os.path.dirname(folder), 'textures')])

    holder = bpy.data.objects.new(name, bpy.data.meshes.new(name))
    context.scene.collection.objects.link(holder)
    for obj in objs:  # the order weapon_fit.gather uses
        for material in (list(obj.data.materials) or [None]):
            holder.data.materials.append(material)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            slots = host.write_materials(holder, item, prefix, host.tools_dir(), tmp, 'item')
    finally:
        mesh = holder.data
        bpy.data.objects.remove(holder)
        bpy.data.meshes.remove(mesh)

    single = len(set(slots)) == 1
    texture, rvmat = slots[0] if single else (None, None)
    path, info = item_fit.build_item(context, objs, category, name, item, prefix, slots, log,
                                     (settings.cargo_w, settings.cargo_h), _grip_choice(settings, category))
    if not item_fit.KINDS[category]['ground']:
        item_fit.write_grip_script(root, mod, name, info.get('grip'))

    with utils.open_long(os.path.join(item, 'config.cpp'), 'w', encoding='utf-8', newline='\n') as handle:
        handle.write(item_fit.config_cpp(name, display, category, prefix, info, texture, rvmat, project.weight, project.description,
                                         slots, project.damage_materials))
    with utils.open_long(os.path.join(item, 'model.cfg'), 'w', encoding='ascii', newline='\n') as handle:
        handle.write(item_fit.model_cfg(name))
    types = item_fit.write_server_files(root, mod, name, category, settings.nominal)
    return item, path, info, types


# ------------------------------------------------------------------------------------------ operators

class DZOB_OT_item_create(bpy.types.Operator):
    """Places the model like a vanilla item and writes the model with its LODs, Geometry, Memory, textures, model.cfg, config.cpp, the hand grip script and the server types.xml entry"""

    bl_idname = "dzob.item_create"
    bl_label = "Create Item"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        from ..fit import buldozer
        from . import tool_dayz

        if context.mode != 'OBJECT' and bpy.ops.object.mode_set.poll():
            bpy.ops.object.mode_set(mode='OBJECT')

        log = {}
        try:
            objs = [obj for obj in tool_dayz.source_parts(context) if obj.type == 'MESH']
            if not objs:
                raise RuntimeError("The model has no mesh")
            root, mod, name, display = _names(context, objs)
            _item, path, info, types = build(context, objs, root, mod, name, display, log)
        except Exception as ex:
            traceback.print_exc()
            tool_dayz.set_result(context, "ERROR: %s" % ex)
            utils.op_report(self, {'ERROR'}, "The item could not be made: %s" % ex)
            return {'CANCELLED'}

        buldozer.remember(context, 'ITEM', path)
        context.scene["dzob_item_lod1"] = info.get('lod1', '')
        context.scene["dzob_item_grip"] = info.get('grip') or ''

        text = "%s: %s m, %dx%d in the inventory" % (name, " x ".join("%.2f" % x for x in info['dims']), *info['item_size'])
        if info.get('grip'):
            text += " | held like %s" % info['grip']
        if info.get('cargo'):
            cargo = info['cargo']
            text += " | cargo %dx%d (%d slots)" % (cargo[0], cargo[1], cargo[0] * cargo[1])
        text += " | types.xml: %s" % types
        for warning in log.get('warnings', []):
            text += " | " + warning
        tool_dayz.set_result(context, text)
        utils.op_report(self, {'WARNING'} if log.get('warnings') else {'INFO'}, text)
        return {'FINISHED'}


def _master_rig(context):
    """The DayZ rig of the scene (armature with RightHand_Dummy), appended from the add-on's master rig when missing."""

    from ..utilities import grip
    from . import tool_item_grip

    arm, _error = tool_item_grip.find_armature(context, grip.GRIP_BONE)
    if arm is not None:
        return arm

    blend = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "dayz_master_rig.blend")
    with bpy.data.libraries.load(blend, link=False) as (src, dst):
        dst.objects = list(src.objects)
    collection = bpy.data.collections.new("DayZ Hand Preview")
    context.scene.collection.children.link(collection)
    loaded = [obj for obj in dst.objects if obj is not None]
    for obj in loaded:
        collection.objects.link(obj)
    armatures = sorted([obj for obj in loaded if obj.type == 'ARMATURE' and tool_item_grip.find_bone(obj, grip.GRIP_BONE)],
                       key=lambda obj: -len(obj.data.bones))
    if not armatures:
        raise RuntimeError("The master rig has no %s bone" % grip.GRIP_BONE)
    return armatures[0]


class DZOB_OT_item_show_in_hand(bpy.types.Operator):
    """Show the created item in the character's hand as the game draws it: the DayZ rig plays the vanilla one-handed idle with the hand pose of the chosen grip, and the item hangs off the grip bone with the measured engine grip matrix (Item Grip tool)"""

    bl_idname = "dzob.item_show_in_hand"
    bl_label = "Show in Hand"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return bool(context.scene.get("dzob_item_grip")) and context.scene.get("dzob_item_lod1", "") in bpy.data.objects

    def execute(self, context):
        from ..fit import item_fit
        from ..fit import library

        try:
            if context.mode != 'OBJECT' and bpy.ops.object.mode_set.poll():
                bpy.ops.object.mode_set(mode='OBJECT')

            lod1 = bpy.data.objects[context.scene["dzob_item_lod1"]]
            grip = item_fit.load_grips().get(context.scene["dzob_item_grip"])
            if not grip:
                raise RuntimeError("The grip %s is not in the vanilla library" % context.scene["dzob_item_grip"])
            idle = library.resolve(IDLE_CLIP)
            gear = library.resolve(grip['anm'])
            if not idle or not gear:
                raise RuntimeError("The vanilla animations are not under the project root (%s)" % (IDLE_CLIP if not idle else grip['anm']))

            arm = _master_rig(context)
            for obj in context.selected_objects:
                obj.select_set(False)
            arm.hide_set(False)
            arm.select_set(True)
            context.view_layer.objects.active = arm
            bpy.ops.dzob.import_anm(filepath=idle, gear_ik_filepath=gear)
            context.scene.frame_set(0)
            if context.mode != 'OBJECT':
                bpy.ops.object.mode_set(mode='OBJECT')

            name = lod1.name + " (in hand)"
            old = bpy.data.objects.get(name)
            if old is not None:
                bpy.data.objects.remove(old)
            held = lod1.copy()
            held.name = name
            held.a3ob_properties_object.is_a3_lod = False  # a preview, never exported
            held.matrix_world = lod1.matrix_world.copy()
            for collection in lod1.users_collection:
                collection.objects.link(held)
            held.hide_set(False)
            arm.select_set(False)
            held.select_set(True)
            context.view_layer.objects.active = held
            bpy.ops.dzob.item_grip_attach()
        except Exception as ex:
            traceback.print_exc()
            utils.op_report(self, {'ERROR'}, "Show in Hand: %s" % ex)
            return {'CANCELLED'}

        utils.op_report(self, {'INFO'}, "%s held like %s (%s)" % (lod1.name, context.scene["dzob_item_grip"], os.path.basename(grip['anm'])))
        return {'FINISHED'}


# ------------------------------------------------------------------------------------------ panel parts

def draw_setup(layout, context):
    from ..fit import item_fit

    settings = _settings(context)
    project = context.scene.dzob_project
    kind = item_fit.KINDS[settings.category]

    col = layout.column()
    col.scale_y = 1.2
    col.prop(settings, "category", text="")
    layout.label(text="Like vanilla %s" % kind['cls'], icon='INFO')

    if not kind['ground']:
        box = layout.box()
        box.label(text="Hand Grip:", icon='VIEW_PAN')
        if item_fit.grips_available():
            box.prop(settings, "grip", text="")
            row = box.row()
            row.operator("dzob.item_show_in_hand", icon='ARMATURE_DATA')
        else:
            box.label(text="Needs the vanilla item grips", icon='ERROR')
            op = box.operator("dzob.library_build", text="Build Item Grips", icon='IMPORT')
            op.key = "item_grips"

    if kind['container']:
        box = layout.box()
        box.label(text="Cargo Space (0 = automatic):", icon='PACKAGE')
        row = box.row(align=True)
        row.prop(settings, "cargo_w")
        row.prop(settings, "cargo_h")
        size = _cargo_preview(context)
        if size:
            box.label(text="Will be %d x %d = %d slots" % (size[0], size[1], size[0] * size[1]), icon='CHECKMARK')
        else:
            box.label(text="Import a model to see the size", icon='BLANK1')

    col = layout.column()
    col.use_property_split = True
    col.use_property_decorate = False
    col.prop(project, "weight", text="Weight (g)")
    if project.weight == 0:
        col.label(text="0: like the vanilla item" if settings.category != 'GENERIC' else "0: from the size of the model", icon='BLANK1')
    col.prop(settings, "nominal")
    if settings.category == 'TENT':
        kinds.note(layout, "A tent is placed like a crate and does not pack up")


def check(context, report):
    from ..fit import host
    from ..fit import item_fit
    from . import tool_dayz

    settings = _settings(context)
    category = settings.category
    kind = item_fit.KINDS[category]

    if not host.project_root():
        report.error("Set the project root (P:\\) in Paths & Vanilla Library")
    else:
        report.ok("Goes into %s" % host.mod_root(context))

    objs = [obj for obj in tool_dayz.source_parts(context) if obj.type == 'MESH']
    if not objs:
        report.error("The model has no mesh")
        return

    info = item_fit.analyze_item(objs, category, (settings.cargo_w, settings.cargo_h))
    dims = info['dims']
    log = {}
    for warning in item_fit.check_size(category, dims, log):
        report.warning(warning)
    report.ok("%s, behaves like %s" % (dict((key, label) for key, label, _d in CATEGORIES)[category], kind['cls']))
    report.info("Size %s m, %d x %d in the inventory" % (" x ".join("%.2f" % x for x in dims), *info['item_size']))
    if info['cargo']:
        cargo = info['cargo']
        report.info("Cargo space %d x %d = %d slots" % (cargo[0], cargo[1], cargo[0] * cargo[1]))

    triangles = sum(len(obj.data.loop_triangles) for obj in objs)
    if triangles > item_fit.LOD_FACE_BUDGET[kind['container']] * 4:
        report.warning("%d triangles: a lot for an item (vanilla items have a few thousand)" % triangles)

    if not kind['ground']:
        grip = _grip_choice(settings, category)
        if grip == 'NONE':
            report.info("Hand grip: no rotation, the hand pose of %s" % kind['cls'])
        elif not item_fit.grips_available():
            report.warning("Hand grip: the vanilla item grips are not built (Paths & Vanilla Library), the model will only be centred")
        else:
            import numpy as np
            from ..fit import weapon_fit
            me = weapon_fit.gather(objs)
            try:
                V = np.array([v.co for v in me.vertices])
                tris = [(p.vertices[0], p.vertices[j], p.vertices[j + 1]) for p in me.polygons for j in range(1, len(p.vertices) - 1)]
            finally:
                bpy.data.meshes.remove(me)
            picked, _move, error = item_fit.fit_grip(item_fit._p3d(V), tris, category, '' if grip == 'AUTO' else grip)
            if picked:
                report.ok("Hand grip: held like %s (the shapes differ by %.0f mm on average)" % (picked, error * 1000))

    if context.scene.dzob_project.weight == 0 and category == 'GENERIC':
        report.info("Weight from the size of the model")


kinds.register_kind(kinds.Kind(
    key = 'ITEM',
    setup_label = "2. What It Is",
    create_operator = "dzob.item_create",
    create_text = "Create Item",
    create_icon = 'PACKAGE',
    center = 'GROUND',
    draw_setup = draw_setup,
    check = check,
))


classes = (
    DZOB_PG_item,
    DZOB_OT_item_create,
    DZOB_OT_item_show_in_hand,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)

    bpy.types.Scene.dzob_item = bpy.props.PointerProperty(type=DZOB_PG_item)


def unregister():
    del bpy.types.Scene.dzob_item

    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
