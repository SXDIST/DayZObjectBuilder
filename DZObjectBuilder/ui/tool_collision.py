# Collision and special LODs for any model, in the Object Builder tab: "Collision & Special LODs".
#
# Ported from DayZ Model Tools (MIT, see data/CREDITS.md): the panel "LOD správce a generátory" and its
# operators (generate_geometry, copy_special_lod, generate_memory, generate_landcontact,
# generate_res_lods, mass and the closed-mesh check). The work is done by fit/collision.py, which
# reuses DZOB's Auto LODs Generator (utilities/lodgen) for the box and the standard Memory points.


import traceback

import bpy

from ..utilities import generic as utils


MODES = (
    ('OBJECT', "Object", "Any object: an item, a prop, furniture, a building part. Shapes from a box or from the model", 'MESH_CUBE', 0),
    ('WEAPON', "Weapon", "Weapon collision, View/Fire Geometry and Memory (muzzle, bolt, eye...) from a vanilla weapon, fitted to your model. Needs the vanilla library", 'MOD_SIMPLEDEFORM', 1),
    ('INFECTED', "Infected", "Humanoid collision (class=man with the body part selections) and Memory from a vanilla infected, fitted to your model. Needs the vanilla library", 'ARMATURE_DATA', 2),
    ('ANIMAL', "Animal", "A collision box with the animal selections (Component01, 1a-34a) and the animal Memory points (head, camera, aim point)", 'MONKEY', 3),
)

SHAPES = (
    ('BOX', "Box", "One simple box around the whole model. Cheap and safe"),
    ('MODEL', "Model Shape", "A simplified copy of the model (about 30 % of the detail), one component per separate part"),
)

FORWARD_AXES = (
    ('X+', "+X", "The head is on the +X side"),
    ('X-', "-X", "The head is on the -X side"),
    ('Y+', "+Y", "The head is on the +Y side"),
    ('Y-', "-Y", "The head is on the -Y side"),
)


try:
    from ..fit.materials import FIRE_PRESET_ITEMS
except Exception as _ex:  # keep the panel registering whatever happens in fit
    print("DZOB: fire material presets not loaded:", _ex)
    FIRE_PRESET_ITEMS = (('PLASTIC', "Plastic", ""), ('CUSTOM', "Custom", ""))


class DZOB_PG_collision(bpy.types.PropertyGroup):
    mode: bpy.props.EnumProperty(
        name = "What Is It",
        description = "Decides how the collision and Memory are made",
        items = MODES,
        default = 'OBJECT'
    )
    geometry_shape: bpy.props.EnumProperty(
        name = "Geometry Shape",
        description = "Shape of the collision players and vehicles bump into",
        items = SHAPES,
        default = 'BOX'
    )
    view_shape: bpy.props.EnumProperty(
        name = "View Geometry Shape",
        description = "Shape of what blocks the view of AI and players",
        items = SHAPES,
        default = 'MODEL'
    )
    fire_shape: bpy.props.EnumProperty(
        name = "Fire Geometry Shape",
        description = "Shape of what bullets hit",
        items = SHAPES,
        default = 'MODEL'
    )
    fire_material_preset: bpy.props.EnumProperty(
        name = "Bullets Hit",
        description = "What the Fire Geometry is made of: decides whether bullets go through it (a penetration rvmat of the game)",
        items = FIRE_PRESET_ITEMS,
        default = 'PLASTIC'
    )
    fire_custom_material: bpy.props.PointerProperty(
        name = "Material",
        description = "Optional: a Blender material with a DayZ rvmat. When it has none, the rvmat path below is used",
        type = bpy.types.Material
    )
    penetration_rvmat: bpy.props.StringProperty(
        name = "rvmat",
        description = "Penetration rvmat of the Fire Geometry, eg. dz\\data\\data\\penetration\\plastic.rvmat",
        default = "dz\\data\\data\\penetration\\plastic.rvmat"
    )
    total_mass: bpy.props.FloatProperty(
        name = "Mass",
        description = "Weight of the object in kg, spread over the points of the Geometry. It decides how physics move it",
        default = 40.0,
        min = 0.0,
        soft_max = 100000.0,
        unit = 'MASS'
    )
    add_mass_special: bpy.props.BoolProperty(
        name = "Mass in View/Fire Too",
        description = "Also spread the mass over the View and Fire Geometry points (harmless, some vanilla models have it)",
        default = True
    )
    check_closed: bpy.props.BoolProperty(
        name = "Check Closed",
        description = "After making View/Fire Geometry, report open and non-manifold edges (open collision lets bullets and sight through)",
        default = True
    )
    animal_forward_axis: bpy.props.EnumProperty(
        name = "Head Points To",
        description = "Which side of the model the head is on; places the animal Memory points",
        items = FORWARD_AXES,
        default = 'X+'
    )
    visual_levels: bpy.props.BoolVectorProperty(
        name = "Visual LODs",
        description = "Which visual LODs to make: 0 = full detail, then 80, 60, 40, 25 and 12 % of it",
        size = 6,
        default = (True, True, True, True, True, True)
    )
    show_more: bpy.props.BoolProperty(
        name = "More",
        description = "Visual LODs, mass and checks",
        default = False
    )


def _settings(context):
    return context.scene.dzob_collision


def _object_mode(context):
    if context.mode != 'OBJECT' and bpy.ops.object.mode_set.poll():
        bpy.ops.object.mode_set(mode='OBJECT')


def _focus(context, obj):
    if obj is None or obj.name not in context.view_layer.objects:
        return
    for other in context.selected_objects:
        other.select_set(False)
    obj.hide_set(False)
    obj.select_set(True)
    context.view_layer.objects.active = obj


def _fail(operator, what, ex):
    from ..fit import library
    if not isinstance(ex, (library.LibraryMissing, RuntimeError)):
        traceback.print_exc()
    utils.op_report(operator, {'ERROR'}, "%s: %s" % (what, ex))
    return {'CANCELLED'}


class DZOB_OT_collision_geometry(bpy.types.Operator):
    """Make the Geometry LOD: the collision players, vehicles and physics bump into, with the mass spread over its points. Made from the selected mesh (or the most detailed visual LOD)"""

    bl_idname = "dzob.collision_geometry"
    bl_label = "Make Geometry"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        from ..fit import collision

        _object_mode(context)
        settings = _settings(context)
        try:
            obj, label, note = collision.generate_geometry(context, settings.mode, settings.geometry_shape, settings.total_mass)
        except Exception as ex:
            return _fail(self, "Geometry was not made", ex)

        if label is None:
            utils.op_report(self, {'INFO'}, note)
            return {'FINISHED'}

        _focus(context, obj)
        utils.op_report(self, {'INFO'}, "Geometry made as %s, %.1f kg" % (label, settings.total_mass))
        return {'FINISHED'}


class DZOB_OT_collision_special(bpy.types.Operator):
    """Make a View or Fire Geometry. An existing one is replaced with the current settings"""

    bl_idname = "dzob.collision_special"
    bl_label = "Make Special Geometry"
    bl_options = {'REGISTER', 'UNDO'}

    target: bpy.props.EnumProperty(
        items = (
            ('VIEW_GEOMETRY', "View Geometry", ""),
            ('FIRE_GEOMETRY', "Fire Geometry", "")
        ),
        default = 'VIEW_GEOMETRY',
        options = {'HIDDEN'}
    )

    @classmethod
    def description(cls, context, properties):
        if properties.target == 'FIRE_GEOMETRY':
            return "Make the Fire Geometry: what bullets hit, with the material that decides if they go through. An existing one is replaced"
        return "Make the View Geometry: what blocks the view of AI and players (they cannot see through it). An existing one is replaced"

    def execute(self, context):
        from ..fit import collision

        _object_mode(context)
        settings = _settings(context)
        shape = settings.fire_shape if self.target == 'FIRE_GEOMETRY' else settings.view_shape
        try:
            obj, message, closed = collision.generate_special(context, self.target, settings.mode, shape, settings)
        except Exception as ex:
            return _fail(self, "%s was not made" % self.target.replace('_', ' ').title(), ex)

        _focus(context, obj)
        utils.op_report(self, {'INFO'} if closed else {'WARNING'}, message)
        return {'FINISHED'}


class DZOB_OT_collision_memory(bpy.types.Operator):
    """Make the Memory LOD: the named points the game reads (bounding box, centre, inventory camera; for weapons the muzzle, bolt and eye; for creatures the head and aim point)"""

    bl_idname = "dzob.collision_memory"
    bl_label = "Make Memory"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        from ..fit import collision

        _object_mode(context)
        settings = _settings(context)
        try:
            obj, message = collision.generate_memory(context, settings.mode, settings.animal_forward_axis)
        except Exception as ex:
            return _fail(self, "Memory was not made", ex)

        _focus(context, obj)
        utils.op_report(self, {'INFO'}, message)
        return {'FINISHED'}


class DZOB_OT_collision_landcontact(bpy.types.Operator):
    """Make the LandContact LOD: four points under the corners of the model where it touches the ground"""

    bl_idname = "dzob.collision_landcontact"
    bl_label = "Make LandContact"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        from ..fit import collision

        _object_mode(context)
        try:
            obj, message = collision.generate_landcontact(context)
        except Exception as ex:
            return _fail(self, "LandContact was not made", ex)

        _focus(context, obj)
        utils.op_report(self, {'INFO'}, message)
        return {'FINISHED'}


class DZOB_OT_collision_visual_lods(bpy.types.Operator):
    """Make the ticked visual LODs from the selected mesh, each with less detail (0 = 100 %, 1 = 80 %, 2 = 60 %, 3 = 40 %, 4 = 25 %, 5 = 12 %). A LOD that already exists is never made twice"""

    bl_idname = "dzob.collision_visual_lods"
    bl_label = "Make Visual LODs"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        from ..fit import collision
        from ..fit import host

        _object_mode(context)
        source = context.object
        if source is None or source.type != 'MESH' or (host.is_lod(source) and host.lod_type_of(source) != 'RESOLUTION'):
            utils.op_report(self, {'ERROR'}, "Select the mesh the visual LODs 0-5 are made from")
            return {'CANCELLED'}

        levels = [index for index, enabled in enumerate(_settings(context).visual_levels) if enabled]
        if not levels:
            utils.op_report(self, {'WARNING'}, "Tick at least one LOD to make")
            return {'CANCELLED'}

        try:
            made, skipped = collision.generate_visual_lods(context, source, levels)
        except Exception as ex:
            return _fail(self, "Visual LODs were not made", ex)

        _focus(context, source)
        message = "Visual LODs: " + ("made %s" % ", ".join(str(obj['dayz_lod_level']) for obj in made) if made else "nothing new made")
        if skipped:
            message += "; already there: " + ", ".join(map(str, skipped))
        utils.op_report(self, {'INFO'}, message)
        return {'FINISHED'}


class DZOB_OT_collision_apply_mass(bpy.types.Operator):
    """Spread the mass evenly over the points of the existing Geometry (and View/Fire Geometry when that option is on)"""

    bl_idname = "dzob.collision_apply_mass"
    bl_label = "Set Mass"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        from ..fit import collision
        from ..fit import host

        _object_mode(context)
        settings = _settings(context)
        wanted = ('GEOMETRY', 'VIEW_GEOMETRY', 'FIRE_GEOMETRY') if settings.add_mass_special else ('GEOMETRY',)
        targets = [obj for obj in context.scene.objects if host.lod_type_of(obj) in wanted]
        if not targets:
            utils.op_report(self, {'ERROR'}, "There is no Geometry LOD yet: make one first")
            return {'CANCELLED'}

        for obj in targets:
            collision.apply_mass(obj, settings.total_mass)

        utils.op_report(self, {'INFO'}, "%.1f kg set on %s" % (settings.total_mass, ", ".join(obj.name for obj in targets)))
        return {'FINISHED'}


class DZOB_OT_collision_check_closed(bpy.types.Operator):
    """Check that the Geometry, View and Fire Geometry are closed: an open edge lets bullets, sight and players through. Problem places are colored on the model"""

    bl_idname = "dzob.collision_check_closed"
    bl_label = "Check Closed"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        from ..fit import collision
        from ..fit import model_check

        _object_mode(context)
        objects = collision.collision_lods(context.scene)
        if not objects:
            utils.op_report(self, {'ERROR'}, "There is no Geometry, View or Fire Geometry to check")
            return {'CANCELLED'}

        problems = []
        items = []
        for index, obj in enumerate(objects):
            closed, boundary, nonmanifold, loose = collision.mesh_closed_info(obj)
            obj['dayz_mesh_closed'] = bool(closed)
            obj['dayz_boundary_edges'] = int(boundary)
            obj['dayz_nonmanifold_edges'] = int(nonmanifold)
            obj['dayz_loose_edges'] = int(loose)
            if not closed:
                problems.append("%s: %d open edge(s)" % (obj.name, nonmanifold))
                items.append((obj, obj.name + " open", collision.open_faces(obj), model_check.COLORS[index % 6]))

        model_check.clear_preview()
        if items:
            model_check.preview_objects(context, items)
            utils.op_report(self, {'WARNING'}, "Open meshes (colored on the model): " + "; ".join(problems))
        else:
            utils.op_report(self, {'INFO'}, "All closed: " + ", ".join(obj.name for obj in objects))
        return {'FINISHED'}


class DZOB_OT_collision_clear_check(bpy.types.Operator):
    """Remove the colored check overlay"""

    bl_idname = "dzob.collision_clear_check"
    bl_label = "Clear Check Colors"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        from ..fit import model_check
        model_check.clear_preview()
        return {'FINISHED'}


# ------------------------------------------------------------------------------------------ panel

HINTS = {
    'OBJECT': "Geometry is what players bump into, View Geometry blocks sight, Fire Geometry is what bullets hit",
    'WEAPON': "Weapon Geometry, View/Fire Geometry and Memory (muzzle, bolt, trigger, eye, magazine) come from a vanilla weapon fitted to your model. Proxies are left as they are",
    'INFECTED': "Geometry (class=man with the body part selections), View/Fire Geometry and Memory come from a vanilla infected fitted to your model",
    'ANIMAL': "Geometry is a collision box with Component01 and the selections 1a-34a; Memory gets aimpoint, camera, head, pilot, spine2. Model Shape is best for View/Fire",
}


def _wrapped(layout, text, icon='NONE', width=46):
    from .tool_dayz import wrap_text
    col = layout.column(align=True)
    for index, line in enumerate(wrap_text(text, width)):
        col.label(text=line, icon=icon if index == 0 else 'BLANK1')


_LOADED = {}


def _library_ready(mode):
    from ..fit import collision, library
    if mode not in collision.TEMPLATE_LIBRARY:
        return True, ""
    key, label = collision.TEMPLATE_LIBRARY[mode]
    try:
        if not _LOADED.get("builders") or key not in library.BUILDERS:
            library.load_builders()
            _LOADED["builders"] = True
        if key not in library.BUILDERS:
            return False, "%s are not available in this version" % label
        if not library.is_built(key):
            return False, "Build \"%s\" first: DayZ tab > Paths & Vanilla Library" % library.BUILDERS[key].label
    except Exception as ex:
        return False, str(ex)
    return True, ""


class DZOB_PT_collision(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Object Builder"
    bl_label = "Collision & Special LODs"
    bl_order = 15
    bl_options = {'DEFAULT_CLOSED'}

    def draw_header(self, context):
        self.layout.label(icon='MOD_PHYSICS')

    def draw(self, context):
        from ..fit import collision
        from ..fit import dayz_lod

        layout = self.layout
        settings = _settings(context)
        scene = context.scene

        source = collision.resolve_source(context)
        row = layout.row()
        if source is None:
            row.label(text="Select the model first", icon='ERROR')
        else:
            row.label(text="Made from: %s" % source.name, icon='OBJECT_DATA')

        layout.label(text="What is it?")
        grid = layout.grid_flow(row_major=True, columns=2, even_columns=True, align=True)
        for item in MODES:
            grid.prop_enum(settings, "mode", item[0], icon=item[3])
        _wrapped(layout.box(), HINTS[settings.mode], icon='INFO')

        ready, why = _library_ready(settings.mode)
        if not ready:
            _wrapped(layout, why, icon='ERROR')

        col = layout.column()
        col.use_property_split = True
        col.use_property_decorate = False
        col.prop(settings, "total_mass", text="Mass")
        if settings.mode == 'ANIMAL':
            col.prop(settings, "animal_forward_axis")

        def exists(lod_type):
            return dayz_lod.find_existing_lod(scene, lod_type_name=lod_type) is not None

        # Geometry
        box = layout.box()
        row = box.row()
        row.label(text="Geometry: what players bump into", icon='MESH_CUBE')
        if exists('GEOMETRY'):
            row.label(text="", icon='CHECKMARK')
        if settings.mode == 'OBJECT':
            box.row(align=True).prop(settings, "geometry_shape", expand=True)
        row = box.row()
        row.scale_y = 1.2
        row.enabled = ready
        row.operator("dzob.collision_geometry", text="Make Geometry", icon='MESH_CUBE')

        # View Geometry
        box = layout.box()
        row = box.row()
        row.label(text="View Geometry: blocks sight", icon='HIDE_OFF')
        if exists('VIEW_GEOMETRY'):
            row.label(text="", icon='CHECKMARK')
        box.row(align=True).prop(settings, "view_shape", expand=True)
        row = box.row()
        row.scale_y = 1.2
        row.enabled = ready or settings.view_shape == 'BOX'
        row.operator("dzob.collision_special", text="Make View Geometry", icon='HIDE_OFF').target = 'VIEW_GEOMETRY'

        # Fire Geometry
        box = layout.box()
        row = box.row()
        row.label(text="Fire Geometry: what bullets hit", icon='LIGHT_SUN')
        if exists('FIRE_GEOMETRY'):
            row.label(text="", icon='CHECKMARK')
        box.row(align=True).prop(settings, "fire_shape", expand=True)
        col = box.column()
        col.use_property_split = True
        col.use_property_decorate = False
        col.prop(settings, "fire_material_preset")
        if settings.fire_material_preset == 'CUSTOM':
            col.prop(settings, "fire_custom_material")
            col.prop(settings, "penetration_rvmat")
        row = box.row()
        row.scale_y = 1.2
        row.enabled = ready or settings.fire_shape == 'BOX'
        row.operator("dzob.collision_special", text="Make Fire Geometry", icon='LIGHT_SUN').target = 'FIRE_GEOMETRY'

        # Memory and LandContact
        box = layout.box()
        row = box.row()
        row.label(text="Points: Memory and ground contact", icon='EMPTY_AXIS')
        row = box.row(align=True)
        sub = row.row(align=True)
        sub.enabled = ready
        sub.operator("dzob.collision_memory", text="Memory", icon='CHECKMARK' if exists('MEMORY') else 'EMPTY_AXIS')
        row.operator("dzob.collision_landcontact", text="LandContact", icon='CHECKMARK' if exists('LANDCONTACT') else 'TRIA_DOWN_BAR')

        # More: visual LODs, mass, checks
        box = layout.box()
        box.prop(settings, "show_more", text="Visual LODs, Mass and Checks", icon='TRIA_DOWN' if settings.show_more else 'TRIA_RIGHT', emboss=False)
        if settings.show_more:
            box.label(text="Visual LODs (detail kept):")
            grid = box.grid_flow(row_major=True, columns=3, even_columns=True, align=True)
            for index, percent in enumerate((100, 80, 60, 40, 25, 12)):
                grid.prop(settings, "visual_levels", index=index, text="%d: %d %%" % (index, percent), toggle=True)
            box.operator("dzob.collision_visual_lods", text="Make Visual LODs", icon='MOD_DECIM')
            _wrapped(box, "A LOD that already exists is never made twice", icon='INFO')

            col = box.column(align=True)
            col.prop(settings, "add_mass_special")
            col.prop(settings, "check_closed")
            row = box.row(align=True)
            row.operator("dzob.collision_apply_mass", text="Set Mass", icon='FAKE_USER_ON')
            row.operator("dzob.collision_check_closed", text="Check Closed", icon='VIEWZOOM')
            row.operator("dzob.collision_clear_check", text="", icon='X')


classes = (
    DZOB_PG_collision,
    DZOB_OT_collision_geometry,
    DZOB_OT_collision_special,
    DZOB_OT_collision_memory,
    DZOB_OT_collision_landcontact,
    DZOB_OT_collision_visual_lods,
    DZOB_OT_collision_apply_mass,
    DZOB_OT_collision_check_closed,
    DZOB_OT_collision_clear_check,
    DZOB_PT_collision,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)

    bpy.types.Scene.dzob_collision = bpy.props.PointerProperty(type=DZOB_PG_collision)

    print("\t" + "UI: Collision & Special LODs")


def unregister():
    del bpy.types.Scene.dzob_collision

    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)

    print("\t" + "UI: Collision & Special LODs")
