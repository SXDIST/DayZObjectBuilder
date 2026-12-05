# The CLOTHING kind of the DayZ tab: a downloaded jacket, trousers, boots, gloves, helmet, mask or glasses
# fitted onto the DayZ body, skinned to the DayZ skeleton and written into the mod with one button.
#
# Ported from DayZ Model Tools (MIT, see data/CREDITS.md): modules/clothing_ui.py, clothing_oneclick.py
# and the clothing settings of its scene properties. The work is done by fit/clothing_fit.py (garments),
# fit/clothing_gear.py (gloves, boots, head gear), fit/clothing_package.py (the P3Ds, model.cfg and
# config.cpp) and fit/clothing_blender.py (the older fit, sleeves, weights, rig and preview). The expert
# operators and the collapsed "Clothing Tools" panel are in ui/kind_clothing_tools.py.


import traceback

import bpy

from ..utilities import generic as utils
from . import kinds


KIND = 'CLOTHING'

GARMENT_ITEMS = (
    ('JACKET', "Jacket", "Torso, shoulders and long sleeves", 'MOD_CLOTH', 0),
    ('SHIRT', "Shirt / Hoodie", "A lighter top: torso and sleeves", 'MOD_CLOTH', 1),
    ('VEST', "Vest", "Torso without sleeves: plate carriers, chest rigs", 'MOD_CLOTH', 2),
    ('PANTS', "Pants", "Pelvis, thighs and calves", 'MOD_CLOTH', 3),
    ('BOOTS', "Boots", "Feet and ankles", 'MOD_CLOTH', 4),
    ('GLOVES', "Gloves", "Hands and fingers", 'MOD_CLOTH', 5),
    ('HEADGEAR', "Helmet / Cap", "Head", 'MOD_CLOTH', 6),
    ('MASK', "Mask / Balaclava / Scarf", "Head, face and neck", 'MOD_CLOTH', 7),
    ('GLASSES', "Glasses / Goggles", "Eyes", 'MOD_CLOTH', 8),
)

SLEEVE_METHOD_ITEMS = (
    ('SAFE_CHAIN', "Safe Chain (recommended)", "Maps only the marked sleeve through shoulder, elbow and wrist in the REST pose"),
    ('VOLUME_RIG', "Preserve Volume Rig", "The older temporary rig; use it only when the purple helper axis sits exactly on the sleeve"),
)


def _test_animation_items(_self, _context):
    from ..fit import clothing_blender
    return clothing_blender.TEST_ANIMATION_ITEMS


class DZOB_PG_clothing(bpy.types.PropertyGroup):
    garment: bpy.props.EnumProperty(
        name = "Garment",
        description = "What the model is. It decides which part of the body it is fitted to, which bones move it and which vanilla piece it is based on in game",
        items = GARMENT_ITEMS,
        default = 'JACKET'
    )
    target: bpy.props.PointerProperty(
        name = "Fitted Garment",
        description = "The result of Fit to Body + Weights (a new object, the imported model stays untouched). Create writes this one",
        type = bpy.types.Object
    )
    ease_mm: bpy.props.FloatProperty(
        name = "Looseness (mm)",
        description = "Space between the body and the cloth. 0 = tight on the body, 10 = like vanilla jackets",
        default = 0.0,
        min = 0.0,
        max = 30.0
    )
    flip: bpy.props.BoolProperty(
        name = "Model Faces Backwards",
        description = "Turn the model by 180 degrees before fitting (when its front looks the wrong way)",
        default = False
    )

    # game values
    hitpoints: bpy.props.IntProperty(
        name = "Hitpoints",
        description = "Health of the piece before it is ruined",
        default = 400,
        min = 1
    )
    quickbar_bonus: bpy.props.IntProperty(
        name = "Quickbar Bonus",
        description = "Extra quickbar slots the piece gives",
        default = 0,
        min = 0,
        max = 10
    )
    heat_isolation: bpy.props.FloatProperty(
        name = "Heat Isolation",
        description = "How warm the piece keeps the player",
        default = 0.3,
        min = 0.0,
        max = 2.0
    )
    absorbency: bpy.props.FloatProperty(
        name = "Absorbency",
        description = "How much water the piece soaks up (0 = waterproof)",
        default = 0.1,
        min = 0.0,
        max = 1.0
    )
    visibility: bpy.props.FloatProperty(
        name = "Visibility",
        description = "visibilityModifier: below 1 makes the player harder to notice",
        default = 0.95,
        min = 0.0,
        max = 2.0
    )

    # reference body and rig
    use_builtin_reference: bpy.props.BoolProperty(
        name = "Vanilla Reference Body",
        description = "Fit onto the vanilla male body and take its skin weights (built from your P:\\DZ in the vanilla library)",
        default = True
    )
    reference: bpy.props.PointerProperty(
        name = "Custom Reference",
        description = "A weighted mesh to fit onto and take the weights from instead of the vanilla body (eg. a vanilla clothing mesh)",
        type = bpy.types.Object
    )
    armature: bpy.props.PointerProperty(
        name = "DayZ Armature",
        description = "The DayZ player rig the garment is bound to for the preview (loaded by the tools when empty)",
        type = bpy.types.Object
    )

    # the older fit (AUTO FIT + WEIGHT)
    make_copy: bpy.props.BoolProperty(name="Make a _DAYZ Working Copy", default=True)
    join_selected: bpy.props.BoolProperty(name="Join the Parts", description="For downloaded OBJ files made of many objects", default=True)
    auto_fit: bpy.props.BoolProperty(name="Fit onto the DayZ Body", default=True)
    fit_by_preset: bpy.props.BoolProperty(name="Fit by Garment Type", description="Use only the part of the DayZ body the garment covers: torso and sleeves, legs, head...", default=True)
    fit_strength: bpy.props.FloatProperty(name="Shape Fit", description="0 = uniform scale only, 1 = the exact size of the reference on every axis", default=1.0, min=0.0, max=1.0)
    fit_margin: bpy.props.FloatProperty(name="Size Margin", description="Size factor after the fit; 1.06 = about 6 % room around the torso and the sleeves", default=1.06, min=0.8, max=1.3)
    rest_forward_offset: bpy.props.FloatProperty(name="REST Forward Offset", description="Positive moves the clothing forward against the DayZ body, negative backwards. The weights do not change", default=0.035, min=-0.25, max=0.25, subtype='DISTANCE')
    fit_sleeves: bpy.props.BoolProperty(name="Align the Sleeves to the DayZ Arms", description="After the global scale, turn the sleeves around the shoulders into the direction of the DayZ arms", default=True)
    sleeve_fit_strength: bpy.props.FloatProperty(name="Sleeve Fit", description="0 = unchanged, 1 = fully aligned to the DayZ arms", default=1.0, min=0.0, max=1.0)
    shoulder_smooth_strength: bpy.props.FloatProperty(name="Shoulder Smoothness", description="Local smoothing only at the sleeve to shoulder transition of the _DAYZ working copy", default=0.45, min=0.0, max=1.0)
    sleeve_fit_method: bpy.props.EnumProperty(name="Sleeve Method", description="The safe chain keeps the source rest mesh stable; Preserve Volume is for simple, checked models", items=SLEEVE_METHOD_ITEMS, default='SAFE_CHAIN')
    sleeve_non_destructive_preview: bpy.props.BoolProperty(name="Non-destructive Sleeve Preview", description="Auto fit makes only a temporary Armature modifier with Preserve Volume; the mesh data do not change", default=True)
    sleeve_helper_scale: bpy.props.FloatProperty(name="Helper Zone Width", description="Width of the automatic helper zone that finds a sleeve. 1.0 = narrow, higher takes a wider sleeve", default=1.25, min=0.7, max=2.5)
    sleeve_clearance: bpy.props.FloatProperty(name="Sleeve Clearance", description="How much room stays between the DayZ arm and the inside of the sleeve", default=1.08, min=1.0, max=1.35)
    helper_arm_fit: bpy.props.BoolProperty(name="Helper Arm Cage Fit", description="Show diagnostic arms and fit with a temporary neck-shoulder-elbow-wrist rig with Preserve Volume", default=True)
    helper_arm_overlap: bpy.props.FloatProperty(name="Helper Arm Overlap", description="Width of the helper envelope around the DayZ arm. Higher catches wider sleeves and small parts at the cuff", default=1.15, min=0.8, max=2.0)
    helper_wrist_extension: bpy.props.FloatProperty(name="Past the Wrist", description="How far the helper arm goes past the wrist, for cuffs, zips and small parts", default=0.28, min=0.05, max=0.65)
    debug_colors: bpy.props.BoolProperty(name="Colour Diagnostics", description="DayZ reference blue, the clothing orange, the helper zones green and purple", default=True)
    transfer_weights: bpy.props.BoolProperty(name="Transfer the Weight Paint", default=True)
    clear_existing_weights: bpy.props.BoolProperty(name="Replace Old Skin Weights", description="Remove DayZ and source bone groups before the transfer. Named selections like camo stay", default=True)
    weight_clean: bpy.props.FloatProperty(name="Remove Weights Below", default=0.005, min=0.0, max=0.25)
    max_influences: bpy.props.IntProperty(name="Max. Bones per Vertex", default=4, min=1, max=8)
    add_armature: bpy.props.BoolProperty(name="Attach the DayZ Rig", default=True)

    # preview
    test_animation: bpy.props.EnumProperty(name="Test Animation", items=_test_animation_items)

    # what the panel shows
    show_sleeves: bpy.props.BoolProperty(name="Sleeves", default=False)
    show_preview: bpy.props.BoolProperty(name="Preview in Motion", default=False)


def _settings(context):
    return context.scene.dzob_clothing


def _object_mode(context):
    if context.mode != 'OBJECT' and bpy.ops.object.mode_set.poll():
        bpy.ops.object.mode_set(mode='OBJECT')


def game_values(context):
    settings = _settings(context)
    project = context.scene.dzob_project
    return {
        'hitpoints': settings.hitpoints,
        'quickbar_bonus': settings.quickbar_bonus,
        'heat_isolation': settings.heat_isolation,
        'absorbency': settings.absorbency,
        'visibility': settings.visibility,
        'weight': project.weight,
        'description': project.description.strip(),
    }


def fitted_target(context):
    """The fitted garment if there is one (made by Fit to Body + Weights or the older fit)."""
    target = _settings(context).target
    if target is not None and target.name in context.scene.objects and target.type == 'MESH' and target.get('dayz_clothing_working', False):
        return target
    return None


# ------------------------------------------------------------------------------------ operators

class DZOB_OT_clothing_fit(bpy.types.Operator):
    """Fit the whole imported model onto the DayZ body without clipping and give it the DayZ skin weights. Makes a new object (<model>_DAYZ); the import stays untouched. Run it again after changing the garment type or the looseness"""

    bl_idname = "dzob.clothing_fit"
    bl_label = "Fit to Body + Weights"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        from ..fit import clothing_blender as CB
        from .tool_dayz import set_result

        try:
            _target, message, warning = CB.fit_to_body(context, _settings(context))
        except Exception as ex:
            traceback.print_exc()
            message = "The fit failed: %s" % ex
            set_result(context, message)
            utils.op_report(self, {'ERROR'}, message)
            return {'CANCELLED'}

        set_result(context, message)
        utils.op_report(self, {'WARNING'} if warning else {'INFO'}, message)
        return {'FINISHED'}


class DZOB_OT_clothing_create(bpy.types.Operator):
    """Make the clothing: fits it first if that was not done, then writes the textures, the worn model (skinned to the DayZ skeleton), the folded model lying on the ground, model.cfg and config.cpp into the mod folder"""

    bl_idname = "dzob.clothing_create"
    bl_label = "Create Clothing"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        import os
        from ..fit import host
        from ..fit import buldozer
        from ..fit import clothing_blender as CB
        from ..fit import clothing_package as package
        from .tool_dayz import set_result

        _object_mode(context)
        settings = _settings(context)
        project = context.scene.dzob_project
        notes = []
        try:
            root = host.mod_root(context)
            if not root:
                raise RuntimeError("Set the project root (P:\\) in Paths & Vanilla Library")

            target = fitted_target(context)
            if target is None:
                target, fit_message, _warning = CB.fit_to_body(context, settings)
                notes.append(fit_message)

            garment = target.get('dayz_clothing_type', settings.garment)
            mod = host.safe_name(project.mod_name)
            name = project.class_name.strip() or project.model_name.strip()
            if not name or name == "my_item":
                name = target.name.replace('_DAYZ', '')
            name = package.safe_name(name)
            display = project.display_name.strip() or name

            # The piece is written under the object's name: an other object with that name would make it "<name>.001"
            other = bpy.data.objects.get(name)
            if other is not None and other is not target:
                other.name = name + "_source"

            result = package.package_item(context, target, root, mod, garment, name, display=display, values=game_values(context))
        except Exception as ex:
            traceback.print_exc()
            message = "Create failed: %s" % ex
            set_result(context, message)
            utils.op_report(self, {'ERROR'}, message)
            return {'CANCELLED'}

        # The LOD copies are only what was exported: out of the way of the working garment
        collection = bpy.data.collections.get(result['collection'])
        if collection is not None:
            for obj in collection.objects:
                obj.hide_set(True)

        buldozer.remember(context, KIND, result['p3d'])
        message = "%s: worn model (%s) and ground model (%s) | %s" % (
            result['name'], ", ".join(result['lods']), ", ".join(result['ground_lods']), os.path.dirname(result['p3d']))
        if notes:
            message = notes[0] + " | " + message
        set_result(context, message)
        utils.op_report(self, {'INFO'}, message)
        return {'FINISHED'}


# ---------------------------------------------------------------------------------- kind hooks

def _wrapped(layout, text, icon='NONE'):
    from .tool_dayz import wrap_text
    col = layout.column(align=True)
    for index, line in enumerate(wrap_text(text, 44)):
        col.label(text=line, icon=icon if index == 0 else 'BLANK1')


def _foldout(layout, settings, prop, text, icon):
    box = layout.box()
    shown = getattr(settings, prop)
    box.prop(settings, prop, text=text, icon='TRIA_DOWN' if shown else 'TRIA_RIGHT', emboss=False)
    return box if shown else None


def _draw_sleeves(layout, settings):
    box = _foldout(layout, settings, "show_sleeves", "Sleeves (if they come out wrong)", 'MOD_CLOTH')
    if box is None:
        return
    _wrapped(box, "Fit to Body + Weights handles the sleeves itself. These are for the older fit (Clothing Tools) and sleeves it missed", icon='INFO')
    col = box.column(align=True)
    col.operator("dzob.clothing_auto_sleeves", text="Find Sleeves Automatically", icon='VIEWZOOM')
    col.operator("dzob.clothing_toggle_sleeve_helpers", text="Show / Hide Helper Zones", icon='HIDE_OFF')
    col.prop(settings, "sleeve_helper_scale")

    col = box.column(align=True)
    col.label(text="By hand (Edit Mode, select one sleeve):")
    row = col.row(align=True)
    row.operator("dzob.clothing_assign_sleeve", text="Left Sleeve").side = 'L'
    row.operator("dzob.clothing_assign_sleeve", text="Right Sleeve").side = 'R'
    row = col.row(align=True)
    row.operator("dzob.clothing_make_sleeve_markers", text="Markers", icon='EMPTY_AXIS')
    row.operator("dzob.clothing_clear_sleeve_groups", text="Clear", icon='X')
    col.prop(settings, "sleeve_clearance")
    col.operator("dzob.clothing_fit_manual_sleeves", text="Fit Marked Sleeves", icon='MOD_ARMATURE')

    col = box.column(align=True)
    col.label(text="Helper arms:")
    row = col.row(align=True)
    row.operator("dzob.clothing_helper_arm", text="Show", icon='OUTLINER_OB_CURVE')
    row.operator("dzob.clothing_helper_arm_fit", text="Fit Sleeves", icon='MOD_ARMATURE')
    col.prop(settings, "sleeve_fit_method", text="")
    col.prop(settings, "helper_arm_overlap")
    col.prop(settings, "helper_wrist_extension")
    col.prop(settings, "sleeve_fit_strength")
    col.prop(settings, "shoulder_smooth_strength")
    row = col.row(align=True)
    row.operator("dzob.clothing_restore_sleeve_fit", text="Undo Sleeve Fit", icon='LOOP_BACK')
    row.operator("dzob.clothing_debug_colors", text="Colours", icon='COLOR')


def _draw_preview(layout, settings):
    from ..fit import clothing_blender as CB

    box = _foldout(layout, settings, "show_preview", "Preview in Motion", 'PLAY')
    if box is None:
        return
    _wrapped(box, "Plays vanilla animations of your game data on the DayZ player rig with the fitted garment bound to it", icon='INFO')
    box.operator("dzob.clothing_prepare_preview", text="Load Rig + Vanilla Animations", icon='IMPORT')
    grid = box.grid_flow(row_major=True, columns=2, even_columns=True, align=True)
    for key, (label, _path) in CB.VANILLA_DAYZ_CLIPS.items():
        grid.operator("dzob.clothing_play_preview", text=label).clip = key
    box.operator("dzob.clothing_import_anm", text="Other .anm...", icon='ACTION')

    col = box.column(align=True)
    col.label(text="Without game data:")
    row = col.row(align=True)
    row.prop(settings, "test_animation", text="")
    row.operator("dzob.clothing_test_animation", text="", icon='PLAY')
    row.operator("dzob.clothing_clear_test_animation", text="", icon='X')

    col = box.column(align=True)
    col.operator("dzob.clothing_show_rig_overlay", text="White Garment + Red Rig", icon='ARMATURE_DATA')
    row = col.row(align=True)
    row.operator("dzob.clothing_pose_controls", text="Pose", icon='POSE_HLT')
    row.operator("dzob.clothing_bake_pose_to_rest", text="Keep Pose", icon='CHECKMARK')
    row.operator("dzob.clothing_restore_rig_rest", text="Rest", icon='LOOP_BACK')


def draw_setup(layout, context):
    from ..fit import library

    settings = _settings(context)

    col = layout.column(align=True)
    col.label(text="What is it?")
    col.prop(settings, "garment", text="")

    library.load_builders()
    if "clothing_reference" in library.BUILDERS and not library.is_built("clothing_reference"):
        box = layout.box()
        _wrapped(box, "The DayZ body the clothing is fitted to is read from your game data (P:\\DZ) once, a few seconds", icon='INFO')
        op = box.operator("dzob.library_build", text="Build Reference Body", icon='IMPORT')
        op.key = "clothing_reference"
        return

    col = layout.column()
    col.prop(settings, "ease_mm")
    col.prop(settings, "flip")

    row = layout.row()
    row.scale_y = 1.5
    row.operator("dzob.clothing_fit", text="Fit to Body + Weights", icon='MOD_ARMATURE')

    target = fitted_target(context)
    if target is not None:
        layout.label(text="Fitted: %s" % target.name, icon='CHECKMARK')
    else:
        _wrapped(layout, "Makes a fitted, weighted copy of the model. Create Clothing also does it when you skip it", icon='BLANK1')

    if settings.garment in {'JACKET', 'SHIRT'}:
        _draw_sleeves(layout, settings)
    _draw_preview(layout, settings)


def draw_game(layout, context):
    settings = _settings(context)
    col = layout.column(align=True)
    col.use_property_split = True
    col.use_property_decorate = False
    col.prop(settings, "hitpoints")
    col.prop(settings, "heat_isolation")
    col.prop(settings, "absorbency")
    col.prop(settings, "visibility")
    col.prop(settings, "quickbar_bonus")


def check(context, report):
    from mathutils import Matrix
    from ..fit import clothing_blender as CB
    from ..fit import library

    settings = _settings(context)
    library.load_builders()
    if not library.is_built("clothing_reference"):
        report.error("The reference body is not built: build it in step 2 (read from P:\\DZ)")

    try:
        source = CB.source_object(context, settings)
    except Exception:
        source = None
    if source is None:
        report.error("No model: import one in step 1")
    else:
        report.ok("Model: %s, garment type %s" % (source.name, settings.garment))

    target = fitted_target(context)
    if target is None:
        report.info("Not fitted yet: Fit to Body + Weights (or Create does it)")
    else:
        if target.get('dayz_clothing_type', settings.garment) != settings.garment:
            report.warning("The fitted copy was made as %s, the garment type is now %s: fit again" % (target.get('dayz_clothing_type'), settings.garment), target.name)
        message, problem = CB.validate_weights(target)
        if problem:
            report.warning("Weight paint: " + message, target.name)
        else:
            report.ok("Weight paint: " + message, target.name)
        if len(target.data.vertices) > 65535:
            report.warning("%d vertices: over the binarize limit, the model will be split" % len(target.data.vertices), target.name)
        if not target.data.materials:
            report.warning("The fitted garment has no material: it gets a plain texture", target.name)

    arm = settings.armature
    if arm is not None and arm.type == 'ARMATURE':
        try:
            message, complete = CB.validate_armature(context, settings)
            (report.ok if complete else report.warning)(message, arm.name)
            if arm.data.pose_position != 'REST' and any(pose_bone.matrix_basis != Matrix.Identity(4) for pose_bone in arm.pose.bones):
                report.info("The rig is posed: Create always writes the REST shape of the garment", arm.name)
        except Exception as ex:
            report.warning(str(ex))


kinds.register_kind(kinds.Kind(
    key = KIND,
    setup_label = "2. Garment",
    create_operator = "dzob.clothing_create",
    create_text = "Create Clothing",
    create_icon = 'MOD_CLOTH',
    center = 'NONE',
    draw_setup = draw_setup,
    check = check,
    draw_game = draw_game,
))


classes = (
    DZOB_PG_clothing,
    DZOB_OT_clothing_fit,
    DZOB_OT_clothing_create,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)

    bpy.types.Scene.dzob_clothing = bpy.props.PointerProperty(type=DZOB_PG_clothing)


def unregister():
    del bpy.types.Scene.dzob_clothing

    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
