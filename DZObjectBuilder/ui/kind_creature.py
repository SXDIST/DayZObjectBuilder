# The CREATURE kind of the DayZ tab: a model with a skeleton (or an animal without one) fitted onto the skeleton of a
# vanilla infected or animal, so it walks, attacks and dies with the vanilla animations and AI. Ported from the
# creatures panel of DayZ Model Tools (modules/creature_ui.py); the work is done by fit/creature_fit.py.
# DayZ Model Tools is MIT licensed, Copyright (c) 2026 the DMT authors; see data/CREDITS.md.
#
#   2. Vanilla Template   template, "Fit to Skeleton" (pose, proportions and weights of the template), "Try Pose"
#   4. Into the Game      "Create Creature": P3D with the visual LOD and the template's collision and damage zones,
#                         textures, rvmats, model.cfg with the vanilla skeleton, config.cpp


import math
import os
import traceback

import bpy

from ..utilities import generic as utils
from . import kinds


_TEMPLATE_ITEMS = []


def template_items(self, context):
    # Built once: Blender keeps references to the strings of a dynamic enum
    if not _TEMPLATE_ITEMS:
        from ..fit import creature_templates as CT
        for key, kind, cls, _model in CT.VANILLA:
            what = "Infected: walks, attacks and dies like a vanilla infected" if kind == 'infected' else "Animal: behaviour, attacks and AI of the vanilla animal"
            _TEMPLATE_ITEMS.append((key, CT.LABELS.get(key, key), "%s (%s)" % (what, cls)))
    return _TEMPLATE_ITEMS


class DZOB_PG_creature(bpy.types.PropertyGroup):
    template: bpy.props.EnumProperty(
        name = "Template",
        description = "The vanilla infected or animal: the new creature gets its skeleton, animations, AI and damage zones",
        items = template_items
    )
    fitted: bpy.props.PointerProperty(
        name = "Fitted Creature",
        description = "The model fitted onto the vanilla skeleton (made by Fit to Skeleton)",
        type = bpy.types.Object
    )


def _settings(context):
    return context.scene.dzob_creature


def _source(context):
    from . import tool_dayz

    parts = tool_dayz.source_parts(context)
    return context.scene.dzob_project.source or parts[0]


def _names(context, src):
    from ..fit import host

    root = host.mod_root(context)
    if not root:
        raise RuntimeError("Set the project root (P:\\) in Paths & Vanilla Library")
    project = context.scene.dzob_project
    mod = host.safe_name(os.path.basename(root))
    model = project.model_name if project.model_name not in ("", "my_item") else ""
    name = host.safe_name(project.class_name or model or "%s_%s" % (mod, src.name if src else "Creature"))
    return root, mod, name, project.display_name or name


def _fitted(context):
    obj = _settings(context).fitted
    return obj if obj is not None and obj.name in bpy.data.objects else None


def _fit_summary(name, fit):
    parts = sorted(fit['pairs'])
    legs = sum(1 for key in parts if 'leg' in key)
    fingers = sum(1 for key in parts if key.startswith('finger'))
    text = "%s: %d legs" % (name, legs)
    if any(key.startswith('arm') for key in parts):
        text += ", arms"
    if fingers:
        text += ", %d fingers" % fingers
    if 'tail' in parts:
        text += ", tail"
    text += " | scale %.3g" % fit['scale']
    missing = [key for key in fit['tpl']['chains'] if key not in fit['pairs'].values() and not key.startswith('finger')]
    if missing:
        text += " | missing in the model: %s" % ", ".join(missing)
    return text


class DZOB_OT_creature_fit(bpy.types.Operator):
    """Finds the legs, spine, head, arms and tail of the model, fits it into the pose and proportions of the vanilla template and moves its weights onto the vanilla bones. Try the result by posing the skeleton"""

    bl_idname = "dzob.creature_fit"
    bl_label = "Fit to Skeleton"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        from ..fit import creature_fit
        from . import tool_dayz

        if context.mode != 'OBJECT' and bpy.ops.object.mode_set.poll():
            bpy.ops.object.mode_set(mode='OBJECT')

        settings = _settings(context)
        try:
            src = _source(context)
            _root, _mod, name, _display = _names(context, src)
            obj, arm, fit = creature_fit.fit_into_scene(context, src, settings.template, name)
        except Exception as ex:
            traceback.print_exc()
            tool_dayz.set_result(context, "ERROR: %s" % ex)
            utils.op_report(self, {'ERROR'}, "Fitting failed: %s" % ex)
            return {'CANCELLED'}

        settings.fitted = obj
        text = _fit_summary(name, fit)
        tool_dayz.set_result(context, text)
        utils.op_report(self, {'INFO'}, text)
        for selected in context.selected_objects:
            selected.select_set(False)
        arm.select_set(True)
        context.view_layer.objects.active = arm
        return {'FINISHED'}


class DZOB_OT_creature_pose(bpy.types.Operator):
    """Bends the arms, legs, head and tail of the vanilla skeleton to check the weights; press again for the rest pose"""

    bl_idname = "dzob.creature_pose"
    bl_label = "Try Pose"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return _fitted(context) is not None

    def execute(self, context):
        obj = _fitted(context)
        arm = obj.parent if obj and obj.parent and obj.parent.type == 'ARMATURE' else None
        if arm is None:
            utils.op_report(self, {'ERROR'}, "Fit the model to the skeleton first")
            return {'CANCELLED'}

        posed = any(any(abs(x) > 1e-6 for x in bone.rotation_euler) for bone in arm.pose.bones)
        for bone in arm.pose.bones:
            bone.rotation_mode = 'XYZ'
            bone.rotation_euler = (0.0, 0.0, 0.0)
        if not posed:
            names = {bone.name for bone in arm.pose.bones}

            def bend(candidates, rotation):
                for name in candidates:
                    if name in names:
                        arm.pose.bones[name].rotation_euler = tuple(math.radians(r) for r in rotation)
                        return

            bend(('leftarm',), (0, 0, 50)); bend(('rightforearm',), (-70, 0, 0)); bend(('leftupleg',), (-45, 0, 0)); bend(('leftleg',), (60, 0, 0))
            bend(('spine2',), (20, 0, 0)); bend(('lfleg1', 'frontlleg1'), (-40, 0, 0)); bend(('rbleg1', 'backrleg1'), (35, 0, 0))
            bend(('head',), (25, 0, 0)); bend(('tail1',), (-35, 0, 0))
        return {'FINISHED'}


class DZOB_OT_creature_create(bpy.types.Operator):
    """Makes the P3D from the fitted model with the LODs, collision and damage zones of the vanilla template, the textures and rvmats, model.cfg with the vanilla skeleton and config.cpp. Fits the model first when that was not done"""

    bl_idname = "dzob.creature_create"
    bl_label = "Create Creature"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        from ..fit import buldozer
        from ..fit import creature_fit
        from . import tool_dayz

        if context.mode != 'OBJECT' and bpy.ops.object.mode_set.poll():
            bpy.ops.object.mode_set(mode='OBJECT')

        settings = _settings(context)
        project = context.scene.dzob_project
        try:
            src = _source(context) if _fitted(context) is None else project.source
            root, _mod, name, display = _names(context, src)
            fitted = _fitted(context)
            if fitted is None:
                fitted, _arm, _fit = creature_fit.fit_into_scene(context, src, settings.template, name)
                settings.fitted = fitted
            key = fitted.get('dayz_creature_key', settings.template)
            info = creature_fit.build_creature(context, fitted, key, root, name, display, description=project.description)
        except Exception as ex:
            traceback.print_exc()
            tool_dayz.set_result(context, "ERROR: %s" % ex)
            utils.op_report(self, {'ERROR'}, "The creature could not be made: %s" % ex)
            return {'CANCELLED'}

        buldozer.remember(context, 'CREATURE', info['p3d'])
        text = "%s: %d LOD(s), inherits %s | %s" % (info['name'], info['lods'], info['class'], info['dir'])
        tool_dayz.set_result(context, text)
        utils.op_report(self, {'INFO'}, text)
        return {'FINISHED'}


# ------------------------------------------------------------------------------------------ panel parts

def draw_model(layout, context):
    layout.label(text="A model with a skeleton. An animal", icon='INFO')
    layout.label(text="without one gets a skeleton by itself", icon='BLANK1')


def draw_setup(layout, context):
    from ..fit import library

    settings = _settings(context)
    col = layout.column()
    col.scale_y = 1.2
    col.prop(settings, "template", text="")

    try:
        library.require("creature_templates")
    except Exception:
        box = layout.box()
        box.label(text="Needs the vanilla creature templates", icon='ERROR')
        op = box.operator("dzob.library_build", text="Build Creature Templates", icon='IMPORT')
        op.key = "creature_templates"
        return

    layout.label(text="The model is fitted into the pose and", icon='INFO')
    layout.label(text="proportions of the template", icon='BLANK1')
    row = layout.row()
    row.scale_y = 1.3
    row.operator("dzob.creature_fit", icon='MOD_ARMATURE')
    fitted = _fitted(context)
    if fitted is not None:
        row = layout.row(align=True)
        row.operator("dzob.creature_pose", icon='POSE_HLT')
        row.label(text=fitted.name, icon='CHECKMARK')


def check(context, report):
    from ..fit import creature_fit
    from ..fit import creature_templates as CT
    from ..fit import host
    from ..fit import library

    settings = _settings(context)
    key = settings.template
    if not host.project_root():
        report.error("Set the project root (P:\\) in Paths & Vanilla Library")
    else:
        report.ok("Goes into %s" % host.mod_root(context))

    try:
        entry = CT.library()[key]
    except library.LibraryMissing as ex:
        report.error(str(ex))
        return
    except KeyError:
        report.error("%s is not in the vanilla library (its model is missing under P:\\DZ)" % CT.LABELS.get(key, key))
        return
    report.ok("Template: %s, inherits %s" % (CT.LABELS.get(key, key), entry['class']))

    src = _source(context)
    try:
        objs = creature_fit.source_objects(src, None)
    except Exception:
        if entry['kind'] == 'animal':
            report.info("The model has no skeleton: Fit to Skeleton makes one automatically (four legs on the ground)")
        else:
            report.error("The model has no skeleton (Armature). An infected can only be made from a model with a skeleton")
        return

    meshes = [obj for obj in objs if obj.type == 'MESH']
    report.ok("Skeleton %s with %d bones, %d skinned part(s)" % (objs[0].name, len(objs[0].data.bones), len(meshes)))
    if not meshes:
        report.error("No mesh is skinned to the skeleton")
        return

    fit = creature_fit.fit_source(objs, key)
    report.ok(_fit_summary(src.name, fit))
    missing = [chain for chain in fit['tpl']['chains'] if chain not in fit['pairs'].values() and not chain.startswith('finger')]
    if missing:
        report.warning("The template has parts the model lacks (%s): those vanilla bones get no weights" % ", ".join(missing))
    if not 0.1 < fit['scale'] < 10.0:
        report.warning("The model is scaled by %.3g to the template: is it in metres?" % fit['scale'])

    fitted = _fitted(context)
    if fitted is None:
        report.info("Not fitted yet: Create fits it first (or press Fit to Skeleton to check the weights)")
    elif fitted.get('dayz_creature_key', key) != key:
        report.warning("The fitted model was made for another template (%s): fit it again" % fitted.get('dayz_creature_key'))


kinds.register_kind(kinds.Kind(
    key = 'CREATURE',
    setup_label = "2. Vanilla Template",
    create_operator = "dzob.creature_create",
    create_text = "Create Creature",
    create_icon = 'PACKAGE',
    center = 'NONE',
    draw_setup = draw_setup,
    draw_model = draw_model,
    check = check,
))


classes = (
    DZOB_PG_creature,
    DZOB_OT_creature_fit,
    DZOB_OT_creature_pose,
    DZOB_OT_creature_create,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)

    bpy.types.Scene.dzob_creature = bpy.props.PointerProperty(type=DZOB_PG_creature)


def unregister():
    del bpy.types.Scene.dzob_creature

    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
