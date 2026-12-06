# "LODs & Collision" in the DayZ tab: every LOD a model needs from one panel. Pick what the model is,
# tick the LODs, press Make Ticked LODs (or make a single one with its own button).
#
# It joins two tools that did the same job: DZOB's Auto LODs Generator (visual LOD presets, the
# convex hull, the Memory point choice, View Pilot, named properties: utilities/lodgen) and the
# collision tools of DayZ Model Tools (what the model is, vanilla templates, Box / Model Shape,
# fire materials, LandContact, mass, closed check: fit/collision.py). The old operators stay
# registered for scripts and the Manual pipeline (dzob.lodgen_generate, dzob.collision_*).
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
    ('HULL', "Hull", "One convex shell around the whole model: closer to its shape than a box, still one convex component"),
    ('MODEL', "Model", "A simplified copy of the model (about 30 % of the detail), one component per separate part"),
)

# (key, tick property, label, what it is for, icon, LOD type found in the scene)
STEPS = (
    ('GEOMETRY', "make_geometry", "Geometry", "What players bump into, holds the mass", 'MESH_CUBE', 'GEOMETRY'),
    ('VIEW', "make_view", "View Geometry", "What blocks sight", 'HIDE_OFF', 'VIEW_GEOMETRY'),
    ('FIRE', "make_fire", "Fire Geometry", "What bullets hit", 'LIGHT_SUN', 'FIRE_GEOMETRY'),
    ('MEMORY', "make_memory", "Memory", "Named points the game reads", 'EMPTY_AXIS', 'MEMORY'),
    ('LANDCONTACT', "make_landcontact", "LandContact", "Where it touches the ground", 'TRIA_DOWN_BAR', 'LANDCONTACT'),
    ('VIEW_PILOT', "make_view_pilot", "View Pilot", "First person view inside a vehicle", 'VIEW_CAMERA', 'VIEW'),
    ('VISUAL', "make_visual", "Visual LODs", "Less detail further away", 'MOD_DECIM', None),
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
        description = "Visual LOD ratios, Memory points, named properties, mass and checks",
        default = False
    )
    hull_quality: bpy.props.IntProperty(
        name = "Hull Detail",
        description = "How many points a convex hull keeps: 10 = all of them, lower = a simpler shell (still convex)",
        default = 10,
        min = 1,
        max = 10
    )
    make_visual: bpy.props.BoolProperty(name="Visual LODs", description="Make the visual LODs: the model renamed to LOD 0 (or 1) and decimated copies after it", default=True)
    make_geometry: bpy.props.BoolProperty(name="Geometry", description="Make the Geometry: the collision players and vehicles bump into, with the mass", default=True)
    make_view: bpy.props.BoolProperty(name="View Geometry", description="Make the View Geometry: what blocks the view of AI and players", default=True)
    make_fire: bpy.props.BoolProperty(name="Fire Geometry", description="Make the Fire Geometry: what bullets hit, with the material that decides if they go through", default=True)
    make_memory: bpy.props.BoolProperty(name="Memory", description="Make the Memory: bounding box, centre and inventory camera points (for weapons and creatures the template points)", default=True)
    make_landcontact: bpy.props.BoolProperty(name="LandContact", description="Make the LandContact: four points under the corners, where the model touches the ground", default=False)
    make_view_pilot: bpy.props.BoolProperty(name="View Pilot", description="Make the View Pilot LOD: the first person view from inside a vehicle", default=False)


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
            obj, label, note = collision.generate_geometry(context, settings.mode, settings.geometry_shape, settings.total_mass, settings.hull_quality)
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
            obj, message = collision.generate_memory(context, settings.mode, settings.animal_forward_axis, context.scene.dzob_memory_lod)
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
    'OBJECT': "Any static or carried object: every LOD is made from your own model, no vanilla data needed",
    'WEAPON': "Weapon Geometry, View/Fire Geometry and Memory (muzzle, bolt, trigger, eye, magazine) come from a vanilla weapon fitted to your model. Proxies are left as they are",
    'INFECTED': "Geometry (class=man with the body part selections), View/Fire Geometry and Memory come from a vanilla infected fitted to your model",
    'ANIMAL': "Geometry is a collision box with Component01 and the selections 1a-34a; Memory gets aimpoint, camera, head, pilot, spine2. Model Shape is best for View/Fire",
}


class DZOB_OT_lods_make(bpy.types.Operator):
    """Make the ticked LODs of the model (or only the one this button belongs to). A Geometry, Memory or LandContact that is already there is kept, View and Fire Geometry are made again, visual LODs are never made twice"""

    bl_idname = "dzob.lods_make"
    bl_label = "Make Ticked LODs"
    bl_options = {'REGISTER', 'UNDO'}

    only: bpy.props.EnumProperty(
        items = [('ALL', "All Ticked", "")] + [(step[0], step[2], "") for step in STEPS],
        default = 'ALL',
        options = {'HIDDEN', 'SKIP_SAVE'}
    )

    @classmethod
    def description(cls, context, properties):
        for key, _prop, label, what, _icon, _lod in STEPS:
            if properties.only == key:
                return "Make only the %s: %s" % (label, what[0].lower() + what[1:])
        return cls.__doc__

    def execute(self, context):
        from ..fit import collision
        from ..fit import dayz_lod
        from ..fit import host
        from ..props.lod_generator import ensure_default_properties
        from ..utilities import lodgen

        _object_mode(context)
        settings = _settings(context)
        scene = context.scene
        ensure_default_properties(scene)

        source = collision.resolve_source(context)
        if source is None:
            utils.op_report(self, {'ERROR'}, "Select the model the LODs are made from")
            return {'CANCELLED'}

        wanted = [step for step in STEPS if (self.only == step[0]) or (self.only == 'ALL' and getattr(settings, step[1]))]
        if not wanted:
            utils.op_report(self, {'WARNING'}, "Tick at least one LOD to make")
            return {'CANCELLED'}

        user_props = {
            'GEOMETRY': scene.dzob_geometry_lod, 'VIEW': scene.dzob_view_geometry_lod, 'FIRE': scene.dzob_fire_geometry_lod,
            'MEMORY': scene.dzob_memory_lod,
        }

        def named(obj, key):
            group = user_props.get(key)
            if obj is not None and group is not None:
                collision.add_properties(obj, [(item.name.lower(), item.value) for item in group.named_properties if item.name])

        done = []
        problems = []
        for key, _prop, label, _what, _icon, _lod in wanted:
            _focus(context, source)
            try:
                if key == 'GEOMETRY':
                    obj, made, note = collision.generate_geometry(context, settings.mode, settings.geometry_shape, settings.total_mass, settings.hull_quality)
                    named(obj, key)
                    done.append("Geometry (%s)" % made if made else note)
                elif key in ('VIEW', 'FIRE'):
                    target = 'VIEW_GEOMETRY' if key == 'VIEW' else 'FIRE_GEOMETRY'
                    shape = settings.view_shape if key == 'VIEW' else settings.fire_shape
                    obj, message, closed = collision.generate_special(context, target, settings.mode, shape, settings)
                    named(obj, key)
                    (done if closed else problems).append(message)
                elif key == 'MEMORY':
                    obj, message = collision.generate_memory(context, settings.mode, settings.animal_forward_axis, scene.dzob_memory_lod)
                    named(obj, key)
                    done.append(message)
                elif key == 'LANDCONTACT':
                    _obj, message = collision.generate_landcontact(context)
                    done.append(message)
                elif key == 'VIEW_PILOT':
                    if dayz_lod.find_existing_lod(scene, lod_type_name='VIEW') is not None:
                        done.append("A View Pilot LOD already exists, nothing new was made")
                    elif lodgen.generate_view_pilot_lod(context, source):
                        done.append("View Pilot made")
                elif key == 'VISUAL':
                    if host.is_lod(source) and host.lod_type_of(source) != 'RESOLUTION':
                        raise RuntimeError("visual LODs are made from the model or its LOD 0, not from %s" % source.name)
                    others = [obj for obj in scene.objects if obj is not source and host.is_lod(obj) and host.lod_type_of(obj) == 'RESOLUTION']
                    if others:
                        done.append("Visual LODs are already there (%s), nothing new was made" % ", ".join(sorted(obj.name for obj in others)[:4]))
                    elif lodgen.generate_resolution_lods(context, source):
                        done.append("Visual LODs made: %s and %d decimated copies" % (source.name, 4))
            except Exception as ex:
                from ..fit import library
                if not isinstance(ex, (library.LibraryMissing, RuntimeError)):
                    traceback.print_exc()
                problems.append("%s: %s" % (label, ex))

        lodgen.utils.organize_collections(context)
        _focus(context, source)

        message = "; ".join(done + problems)
        if problems:
            utils.op_report(self, {'WARNING'}, message)
        else:
            utils.op_report(self, {'INFO'}, message)
        return {'FINISHED'} if done else {'CANCELLED'}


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
    bl_category = "DayZ"
    bl_label = "LODs & Collision"
    bl_order = 10
    bl_options = {'DEFAULT_CLOSED'}

    def draw_header(self, context):
        self.layout.label(icon='MOD_DECIM')

    def draw(self, context):
        from ..fit import collision
        from ..fit import dayz_lod

        layout = self.layout
        settings = _settings(context)
        scene = context.scene

        source = collision.resolve_source(context)
        if source is None:
            layout.label(text="Select the model first", icon='ERROR')
        else:
            layout.label(text="Made from: %s" % source.name, icon='OBJECT_DATA')

        # 1. what it is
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

        # 2. what to make
        layout.label(text="LODs to make:")
        templated = settings.mode != 'OBJECT'
        for key, prop, label, what, icon, lod_type in STEPS:
            box = layout.box()
            row = box.row(align=True)
            row.prop(settings, prop, text=label)
            if lod_type and dayz_lod.find_existing_lod(scene, lod_type_name=lod_type) is not None:
                row.label(text="", icon='CHECKMARK')
            sub = row.row(align=True)
            sub.enabled = ready or key in ('LANDCONTACT', 'VIEW_PILOT', 'VISUAL')
            sub.operator("dzob.lods_make", text="", icon='PLAY').only = key
            if not getattr(settings, prop):
                continue

            body = box.column(align=True)
            _wrapped(body, what, icon='BLANK1', width=40)
            if key == 'GEOMETRY':
                if templated:
                    body.label(text="From the vanilla %s template" % settings.mode.lower(), icon='BLANK1')
                else:
                    body.row(align=True).prop(settings, "geometry_shape", expand=True)
            elif key in ('VIEW', 'FIRE'):
                body.row(align=True).prop(settings, "view_shape" if key == 'VIEW' else "fire_shape", expand=True)
                if templated and getattr(settings, "view_shape" if key == 'VIEW' else "fire_shape") == 'MODEL' and settings.mode in collision.TEMPLATE_LIBRARY:
                    body.label(text="Model = the vanilla %s template" % settings.mode.lower(), icon='BLANK1')
                if key == 'FIRE':
                    body.prop(settings, "fire_material_preset", text="Material")
                    if settings.fire_material_preset == 'CUSTOM':
                        body.prop(settings, "fire_custom_material")
                        body.prop(settings, "penetration_rvmat")
            elif key == 'VISUAL':
                body.row(align=True).prop(scene.dzob_resolution_lods, "preset", expand=True)
            elif key == 'VIEW_PILOT':
                body.row(align=True).prop(scene.dzob_view_pilot_lod, "mesh_type", expand=True)

        if any(shape == 'HULL' for shape in (settings.view_shape if settings.make_view else '', settings.fire_shape if settings.make_fire else '',
                                             settings.geometry_shape if (settings.make_geometry and not templated) else '')):
            layout.prop(settings, "hull_quality", slider=True)

        row = layout.row()
        row.scale_y = 1.5
        row.operator("dzob.lods_make", text="Make Ticked LODs", icon='PLAY').only = 'ALL'

        # 3. everything else, folded
        box = layout.box()
        box.prop(settings, "show_more", text="More Settings", icon='TRIA_DOWN' if settings.show_more else 'TRIA_RIGHT', emboss=False)
        if not settings.show_more:
            return

        from .tool_lod_generator import _draw_named_properties

        resolution = scene.dzob_resolution_lods
        sub = box.column()
        sub.label(text="Visual LODs", icon='MOD_DECIM')
        sub.prop(resolution, "lod_prefix")
        sub.row(align=True).prop(resolution, "first_lod", expand=True)
        values = "custom_decimate_values" if resolution.preset == 'CUSTOM' else "tris_decimate_values" if resolution.preset == 'TRIS' else "quads_decimate_values"
        first = 1 if resolution.first_lod == 'LOD1' else 0
        ratios = sub.column(align=True)
        ratios.enabled = resolution.preset == 'CUSTOM'
        for index in range(4):
            ratios.prop(resolution, values, index=index, text="LOD %d" % (first + index + 1))

        memory = scene.dzob_memory_lod
        sub = box.column(align=True)
        sub.label(text="Memory points (plain objects)", icon='EMPTY_AXIS')
        sub.prop(memory, "invview_point")
        sub.prop(memory, "bounding_box_points")
        sub.prop(memory, "radius_point")
        sub.prop(memory, "center_point")

        sub = box.column(align=True)
        sub.label(text="Mass and checks", icon='FAKE_USER_ON')
        sub.prop(settings, "add_mass_special")
        sub.prop(settings, "check_closed")
        row = sub.row(align=True)
        row.operator("dzob.collision_apply_mass", text="Set Mass", icon='FAKE_USER_ON')
        row.operator("dzob.collision_check_closed", text="Check Closed", icon='VIEWZOOM')
        row.operator("dzob.collision_clear_check", text="", icon='X')

        box.label(text="Named properties each LOD gets:", icon='PROPERTIES')
        for group, target, title in ((resolution, 'RESOLUTION', "Visual LODs"), (scene.dzob_geometry_lod, 'GEOMETRY', "Geometry"),
                                     (scene.dzob_view_geometry_lod, 'VIEW_GEOMETRY', "View Geometry"), (scene.dzob_fire_geometry_lod, 'FIRE_GEOMETRY', "Fire Geometry"),
                                     (memory, 'MEMORY', "Memory"), (scene.dzob_view_pilot_lod, 'VIEW_PILOT', "View Pilot")):
            _draw_named_properties(box, group, target, title)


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
    DZOB_OT_lods_make,
    DZOB_PT_collision,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)

    bpy.types.Scene.dzob_collision = bpy.props.PointerProperty(type=DZOB_PG_collision)

    print("\t" + "UI: LODs & Collision")


def unregister():
    del bpy.types.Scene.dzob_collision

    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)

    print("\t" + "UI: LODs & Collision")
