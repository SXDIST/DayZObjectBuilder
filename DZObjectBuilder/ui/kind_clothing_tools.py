# Expert tools of the CLOTHING kind: the older step by step fit, sleeves, the weight transfer, the DayZ
# player rig, posing, the motion preview, the folded ground model and the whole-soldier split.
#
# Ported from DayZ Model Tools (MIT, see data/CREDITS.md): the operators of modules/clothing_blender.py and
# modules/clothing_split.py. The main path (Fit to Body + Weights, Create Clothing) is in ui/kind_clothing.py;
# these sit in the collapsed "Clothing Tools" panel under "2. Garment" and in its foldouts.


import traceback

import bpy

from ..utilities import generic as utils


def _settings(context):
    return context.scene.dzob_clothing


def _result(context, text):
    from .tool_dayz import set_result
    set_result(context, text)


class _ClothingStep():
    """execute() runs self.run(context, settings), which returns the message (or (message, level)) and
    raises for anything the user has to fix."""

    bl_options = {'REGISTER', 'UNDO'}
    failure = "Failed"

    def execute(self, context):
        try:
            outcome = self.run(context, _settings(context))
        except _Cancel as ex:
            utils.op_report(self, {'WARNING'}, str(ex))
            _result(context, str(ex))
            return {'CANCELLED'}
        except Exception as ex:
            traceback.print_exc()
            message = "%s: %s" % (self.failure, ex)
            _result(context, message)
            utils.op_report(self, {'ERROR'}, message)
            return {'CANCELLED'}

        if outcome is None:
            return {'FINISHED'}
        message, level = outcome if isinstance(outcome, tuple) else (outcome, 'INFO')
        _result(context, message)
        utils.op_report(self, {level}, message[:240])
        return {'FINISHED'}


class _Cancel(Exception):
    """A step that found nothing to do: a warning, not an error."""


def _CB():
    from ..fit import clothing_blender
    return clothing_blender


def _parts(context, d, required=True):
    CB = _CB()
    target = CB.working_target(context, d)
    if target is None or target.type != 'MESH':
        if required:
            raise RuntimeError("Import the clothing model first (step 1)")
        return []
    return CB._clothing_source_group(target)


def _reference(context, d, visible=True):
    return _CB()._resolved_clothing_reference(context, d, visible=visible)


# ------------------------------------------------------------------------------------- sleeves

class DZOB_OT_clothing_helper_arm(_ClothingStep, bpy.types.Operator):
    """Show the coloured helper envelope from the neck over the shoulder, elbow and wrist, reaching past the cuff. Green = the DayZ target, purple = the axis found in the source sleeve"""

    bl_idname = "dzob.clothing_helper_arm"
    bl_label = "Show Helper Arms"

    def run(self, context, d):
        ref = _reference(context, d)
        parts = _parts(context, d)
        _main, chains = _CB()._show_helper_arm_cages(context, parts, ref, d)
        if not chains:
            raise RuntimeError("The sleeve axis could not be found. Scale the model roughly onto the DayZ body first")
        return "DayZ helper arms made: %d side(s). Green = DayZ target, purple = the axis found in the source sleeve" % len(chains)


class DZOB_OT_clothing_helper_arm_fit(_ClothingStep, bpy.types.Operator):
    """In the REST pose fit only the marked sleeves onto the shoulder-elbow-wrist chain; a backup to undo is kept first"""

    bl_idname = "dzob.clothing_helper_arm_fit"
    bl_label = "Fit Sleeves to Helper Arms"

    def run(self, context, d):
        ref = _reference(context, d)
        parts = _parts(context, d)
        moved, count = _CB()._helper_cage_fit(parts, ref, d, context, True)
        if moved <= 0:
            raise _Cancel("The helper arm fit was stopped: the sleeve axis or cuff does not look safe. Check the purple helper arms or use the sleeve markers")
        method = "REST chain deformation" if d.sleeve_fit_method == 'SAFE_CHAIN' else "temporary Preserve Volume rig"
        return "Helper arm sleeve fit: %d vertices | %d arm(s) | %s. The backup is in DayZ Sleeve Fit Backup" % (moved, count, method)


class DZOB_OT_clothing_restore_sleeve_fit(_ClothingStep, bpy.types.Operator):
    """Restore the vertex positions saved before the last automatic or manual sleeve fit; the global DayZ scale stays"""

    bl_idname = "dzob.clothing_restore_sleeve_fit"
    bl_label = "Undo Sleeve Fit"

    def run(self, context, d):
        restored = _CB()._restore_sleeve_fit_backup(_parts(context, d, required=False))
        if not restored:
            raise _Cancel("No sleeve fit backup matches the current clothing")
        return "Sleeve fit undone on %d part(s). The global DayZ fit stays" % restored


class DZOB_OT_clothing_debug_colors(_ClothingStep, bpy.types.Operator):
    """Viewport in Object Color: the DayZ reference blue, the clothing orange, the helper cages green and purple"""

    bl_idname = "dzob.clothing_debug_colors"
    bl_label = "Colour Diagnostics"

    def run(self, context, d):
        ref = _reference(context, d)
        parts = _parts(context, d, required=False)
        _CB()._set_debug_colors(context, parts, ref, True)
        for obj in bpy.data.objects:
            role = obj.get('dayz_fit_helper_role', '')
            if role.startswith('TARGET'):
                obj.color = (0.05, 1.0, 0.18, 1.0)
            elif role.startswith('SOURCE'):
                obj.color = (0.72, 0.08, 1.0, 1.0)
        return None


class DZOB_OT_clothing_auto_sleeves(_ClothingStep, bpy.types.Operator):
    """Make the helper zones, mark the left and the right sleeve and place the shoulder-elbow-wrist markers, without selecting vertices by hand"""

    bl_idname = "dzob.clothing_auto_sleeves"
    bl_label = "Find Sleeves Automatically"

    def run(self, context, d):
        ref = _reference(context, d)
        parts = _parts(context, d)
        _main, left, right = _CB()._auto_assign_both_sleeves(parts, ref, d.sleeve_helper_scale)
        if not left and not right:
            raise RuntimeError("No sleeves were found. Try a larger helper zone width")
        return "Sleeves: left %d vertices, right %d vertices. The helper zones are shown" % (
            left["count"] if left else 0, right["count"] if right else 0)


class DZOB_OT_clothing_toggle_sleeve_helpers(bpy.types.Operator):
    """Hide or show the sleeve helper zones"""

    bl_idname = "dzob.clothing_toggle_sleeve_helpers"
    bl_label = "Show / Hide Helper Zones"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        CB = _CB()
        helpers = [bpy.data.objects.get(name) for name in CB.SLEEVE_HELPERS.values()]
        helpers = [obj for obj in helpers if obj]
        if not helpers:
            utils.op_report(self, {'WARNING'}, "There are no helper zones: find the sleeves first")
            return {'CANCELLED'}
        hide = not all(obj.hide_get() for obj in helpers)
        for obj in helpers:
            obj.hide_set(hide)
        return {'FINISHED'}


class DZOB_OT_clothing_make_sleeve_markers(_ClothingStep, bpy.types.Operator):
    """Make Shoulder / Elbow / Wrist markers for both arms. Move them onto the real centre of the sleeve"""

    bl_idname = "dzob.clothing_make_sleeve_markers"
    bl_label = "Sleeve Markers"

    def run(self, context, d):
        ref = _reference(context, d)
        parts = _parts(context, d)
        if not _CB()._ensure_sleeve_markers(parts, ref):
            raise RuntimeError("The markers could not be placed")
        return "Shoulder / Elbow / Wrist markers made for both arms. Move them onto the real centre of the sleeve"


class DZOB_OT_clothing_assign_sleeve(bpy.types.Operator):
    """Mark the selected vertices (Edit Mode) as the left or the right sleeve"""

    bl_idname = "dzob.clothing_assign_sleeve"
    bl_label = "Assign Sleeve"
    bl_options = {'REGISTER', 'UNDO'}

    side: bpy.props.StringProperty(default='L', options={'HIDDEN'})

    def execute(self, context):
        import bmesh

        CB = _CB()
        obj = context.object
        if not obj or obj.type != 'MESH':
            utils.op_report(self, {'ERROR'}, "The active object must be the clothing mesh")
            return {'CANCELLED'}
        try:
            was_edit = obj.mode == 'EDIT'
            if was_edit:
                bm = bmesh.from_edit_mesh(obj.data)
                ids = [v.index for v in bm.verts if v.select]
                bpy.ops.object.mode_set(mode='OBJECT')
            else:
                ids = [v.index for v in obj.data.vertices if v.select]
            if not ids:
                if was_edit:
                    bpy.ops.object.mode_set(mode='EDIT')
                utils.op_report(self, {'ERROR'}, "Select the vertices of one sleeve in Edit Mode")
                return {'CANCELLED'}
            name = CB.SLEEVE_GROUPS['L' if self.side == 'L' else 'R']
            # Remove these vertices from the other sleeve group so the groups never overlap
            other = obj.vertex_groups.get(CB.SLEEVE_GROUPS['R' if self.side == 'L' else 'L'])
            if other:
                try:
                    other.remove(ids)
                except Exception:
                    pass
            group = obj.vertex_groups.get(name) or obj.vertex_groups.new(name=name)
            group.add(ids, 1.0, 'REPLACE')
            if was_edit:
                bpy.ops.object.mode_set(mode='EDIT')
        except Exception as ex:
            traceback.print_exc()
            utils.op_report(self, {'ERROR'}, "Assigning failed: %s" % ex)
            return {'CANCELLED'}
        message = "%s: %d vertices assigned" % (name, len(ids))
        _result(context, message)
        utils.op_report(self, {'INFO'}, message)
        return {'FINISHED'}


class DZOB_OT_clothing_clear_sleeve_groups(bpy.types.Operator):
    """Remove the left / right sleeve marks of the active clothing mesh"""

    bl_idname = "dzob.clothing_clear_sleeve_groups"
    bl_label = "Clear Sleeve Marks"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        CB = _CB()
        obj = context.object if context.object and context.object.type == 'MESH' else CB.working_target(context, _settings(context))
        if not obj or obj.type != 'MESH':
            return {'CANCELLED'}
        for name in CB.SLEEVE_GROUPS.values():
            group = obj.vertex_groups.get(name)
            if group:
                obj.vertex_groups.remove(group)
        return {'FINISHED'}


class DZOB_OT_clothing_fit_manual_sleeves(_ClothingStep, bpy.types.Operator):
    """Fit the sleeves marked by hand onto the DayZ arms; the torso is not part of the sleeve groups and stays"""

    bl_idname = "dzob.clothing_fit_manual_sleeves"
    bl_label = "Fit Marked Sleeves"

    def run(self, context, d):
        CB = _CB()
        ref = _reference(context, d)
        parts = _parts(context, d)
        meshes = [obj for obj in parts if obj.type == 'MESH']
        main = max(meshes, key=lambda obj: (len(obj.data.polygons), len(obj.data.vertices)))
        if any(CB._marker(name) is None for names in CB.SLEEVE_MARKERS.values() for name in names):
            CB._ensure_sleeve_markers(parts, ref)
        CB._save_sleeve_fit_backup(parts)
        left = CB._fit_explicit_sleeve(main, ref, 'L', d.sleeve_fit_strength, d.sleeve_clearance)
        right = CB._fit_explicit_sleeve(main, ref, 'R', d.sleeve_fit_strength, d.sleeve_clearance)
        if left + right == 0:
            raise RuntimeError("No sleeve vertices are marked. Select the left / right sleeve in Edit Mode and assign it")
        return "Safe sleeve fit: left %d vertices, right %d vertices. The torso was not part of the sleeve groups" % (left, right)


class DZOB_OT_clothing_fit_sleeves(_ClothingStep, bpy.types.Operator):
    """Turn the sleeves into the direction of the DayZ arms (rigid pose fit over all mesh parts)"""

    bl_idname = "dzob.clothing_fit_sleeves"
    bl_label = "Align Sleeves to the DayZ Arms"

    def run(self, context, d):
        CB = _CB()
        ref = _reference(context, d)
        parts = _parts(context, d)
        main, fields = CB._collect_arm_sources(parts, ref, d.sleeve_helper_scale)
        moved = CB._fit_arm_pose_rigid_v4(parts, ref, main, fields, d.sleeve_fit_strength)
        if moved <= 0:
            raise _Cancel("The sleeve field could not be found reliably")
        return "Sleeve pose fit: %d vertices over all mesh parts | %d field(s)" % (moved, len(fields))


class DZOB_OT_clothing_cleanup_helpers(_ClothingStep, bpy.types.Operator):
    """Remove only the temporary auto fit rig and the helper objects; the DayZ player rig and the reference stay"""

    bl_idname = "dzob.clothing_cleanup_helpers"
    bl_label = "Remove Old Fit Helpers"

    def run(self, context, d):
        return _CB().cleanup_helpers(context)


# ----------------------------------------------------------------------------- reference and rig

class DZOB_OT_clothing_show_reference(_ClothingStep, bpy.types.Operator):
    """Load and select the DayZ reference body (the vanilla male body with its skin weights, built from your P:\\DZ). Used again every time, never duplicated"""

    bl_idname = "dzob.clothing_show_reference"
    bl_label = "Show Reference Body"

    def run(self, context, d):
        ref = _CB()._ensure_builtin_reference(context, visible=True)
        bpy.ops.object.select_all(action='DESELECT')
        ref.select_set(True)
        context.view_layer.objects.active = ref
        return "The DayZ reference body is ready"


class DZOB_OT_clothing_toggle_reference(_ClothingStep, bpy.types.Operator):
    """Hide or show the DayZ reference body"""

    bl_idname = "dzob.clothing_toggle_reference"
    bl_label = "Hide / Show Reference Body"

    def run(self, context, d):
        ref = _CB()._ensure_builtin_reference(context, visible=True)
        hidden = ref.hide_get() or ref.hide_viewport
        ref.hide_viewport = not hidden
        ref.hide_set(not hidden)
        return None


class DZOB_OT_clothing_import_player_rig(_ClothingStep, bpy.types.Operator):
    """Load the real DayZ player rig (the bundled DayZ character rig, the joints of the vanilla player) and put it into the DayZ Armature field"""

    bl_idname = "dzob.clothing_import_player_rig"
    bl_label = "Load DayZ Player Rig"
    failure = "The DayZ player rig could not be loaded"

    def run(self, context, d):
        _arm, message = _CB().load_player_rig(context, d)
        return message


class DZOB_OT_clothing_create_weight_armature(_ClothingStep, bpy.types.Operator):
    """Fallback: build a Blender armature from the weight groups of the DayZ reference, for weight paint, binding and a safe shoulder preview"""

    bl_idname = "dzob.clothing_create_weight_armature"
    bl_label = "Create Fallback Weight Armature"
    failure = "The armature could not be made"

    def run(self, context, d):
        CB = _CB()
        ref = _reference(context, d)
        arm = CB._create_dayz_weight_armature(context, ref)
        d.armature = arm
        matches, _missing = CB.bone_match_stats(CB._reference_weight_names(ref), CB._armature_bone_names(arm))
        return "DayZ weight armature ready: %d bones, %d matching weight paint groups. Set as the DayZ Armature" % (len(arm.data.bones), matches)


class DZOB_OT_clothing_validate_armature(_ClothingStep, bpy.types.Operator):
    """Check that the rig has the bone names of the DayZ reference, and whether it is posed"""

    bl_idname = "dzob.clothing_validate_armature"
    bl_label = "Check DayZ Rig"
    bl_options = {'REGISTER'}

    def run(self, context, d):
        message, complete = _CB().validate_armature(context, d)
        return message, 'INFO' if complete else 'WARNING'


# ------------------------------------------------------------------------- the older step by step fit

class DZOB_OT_clothing_autofit_only(_ClothingStep, bpy.types.Operator):
    """On a fresh working copy scale and move the clothing onto the DayZ reference, without transferring weights"""

    bl_idname = "dzob.clothing_autofit_only"
    bl_label = "Fit Model to DayZ Body (REST)"
    failure = "The fit failed"

    def run(self, context, d):
        return _CB().autofit_only(context, d)


class DZOB_OT_clothing_prepare(_ClothingStep, bpy.types.Operator):
    """The older fit: working copy, optionally joined, fitted onto the DayZ reference, with the weight paint transferred and the DayZ rig attached"""

    bl_idname = "dzob.clothing_prepare"
    bl_label = "Auto Fit + Weights"
    failure = "The fit failed"

    def run(self, context, d):
        return _CB().prepare(context, d)


class DZOB_OT_clothing_set_rest_forward_offset(_ClothingStep, bpy.types.Operator):
    """Move the whole working clothing forward / backwards against the DayZ body, without changing the skin weights"""

    bl_idname = "dzob.clothing_set_rest_forward_offset"
    bl_label = "Apply REST Offset"

    def run(self, context, d):
        CB = _CB()
        ref = _reference(context, d, visible=False)
        target = CB.working_target(context, d)
        if not target or target.type != 'MESH':
            raise RuntimeError("Fit the clothing first")
        batch = target.get('dayz_clothing_working_batch', '')
        parts = [obj for obj in bpy.data.objects if obj.type == 'MESH' and batch and obj.get('dayz_clothing_working_batch', '') == batch] or [target]
        count = CB._set_clothing_rest_forward_offset(parts, ref, d.rest_forward_offset)
        return "REST offset of the clothing: %+.3f m forward (%d part(s))" % (d.rest_forward_offset, count)


class DZOB_OT_clothing_transfer_weights(_ClothingStep, bpy.types.Operator):
    """Load / check the DayZ player rig, transfer the bone weights from the reference and bind the garment to the rig in the REST pose"""

    bl_idname = "dzob.clothing_transfer_weights"
    bl_label = "Transfer DayZ Bones + Weights"
    failure = "The weight transfer failed"

    def run(self, context, d):
        return _CB().transfer_weights(context, d)


class DZOB_OT_clothing_validate(_ClothingStep, bpy.types.Operator):
    """Count the vertices without any weight and those moved by more than four bones"""

    bl_idname = "dzob.clothing_validate"
    bl_label = "Check Weight Paint"
    bl_options = {'REGISTER'}

    def run(self, context, d):
        CB = _CB()
        target = CB.working_target(context, d)
        if not target or target.type != 'MESH':
            raise RuntimeError("Fit the clothing first")
        message, problem = CB.validate_weights(target)
        return message, 'WARNING' if problem else 'INFO'


class DZOB_OT_clothing_create_ground_model(_ClothingStep, bpy.types.Operator):
    """A separate, static, folded copy of the clothing to lie on the ground, made from its real geometry and material (Create makes its own folded ground model; this one is for editing by hand)"""

    bl_idname = "dzob.clothing_create_ground_model"
    bl_label = "Create Folded Ground Model"

    def run(self, context, d):
        _ground, message = _CB().create_ground_model(context, d)
        return message


# ----------------------------------------------------------------------------- posing and preview

class DZOB_OT_clothing_show_rig_overlay(_ClothingStep, bpy.types.Operator):
    """Show the clothing white and the real DayZ player rig red over it"""

    bl_idname = "dzob.clothing_show_rig_overlay"
    bl_label = "White Garment + Red Rig"

    def run(self, context, d):
        return _CB().show_rig_overlay(context, d)


class DZOB_OT_clothing_pose_controls(_ClothingStep, bpy.types.Operator):
    """Open the rig the garment is bound to in Pose Mode: rotating and scaling bones poses the garment"""

    bl_idname = "dzob.clothing_pose_controls"
    bl_label = "Pose with DayZ Bones"

    def run(self, context, d):
        return _CB().pose_controls(context, d)


class DZOB_OT_clothing_restore_rig_rest(_ClothingStep, bpy.types.Operator):
    """Clear the preview rotations and scales of the bones and put the DayZ rig back into its REST pose"""

    bl_idname = "dzob.clothing_restore_rig_rest"
    bl_label = "Back to REST"

    def run(self, context, d):
        return _CB().restore_rig_rest(context, d)


class DZOB_OT_clothing_bake_pose_to_rest(_ClothingStep, bpy.types.Operator):
    """Apply the current pose to the clothing geometry as its new REST shape, keep the DayZ weights and put the rig back to REST"""

    bl_idname = "dzob.clothing_bake_pose_to_rest"
    bl_label = "Keep Pose as REST Shape"

    def run(self, context, d):
        return _CB().bake_pose_to_rest(context, d)


class DZOB_OT_clothing_test_animation(_ClothingStep, bpy.types.Operator):
    """Key a short test motion on the DayZ rig to see how the weights bend (no game data needed)"""

    bl_idname = "dzob.clothing_test_animation"
    bl_label = "Play Test Animation"

    def run(self, context, d):
        CB = _CB()
        arm = d.armature
        if not arm or arm.type != 'ARMATURE':
            arm, _message = CB.load_player_rig(context, d)
        message = CB.test_animation(context, arm, d.test_animation)
        CB._activate_weight_preview(context, arm)
        CB._start_weight_preview(context)
        return message


class DZOB_OT_clothing_clear_test_animation(_ClothingStep, bpy.types.Operator):
    """Remove the test animation from the DayZ rig"""

    bl_idname = "dzob.clothing_clear_test_animation"
    bl_label = "Clear Test Animation"

    def run(self, context, d):
        return _CB().clear_test_animation(context, d.armature)


class DZOB_OT_clothing_prepare_preview(_ClothingStep, bpy.types.Operator):
    """Load the DayZ player rig and eight vanilla animations from your game data once, bind the fitted garment and play the walk"""

    bl_idname = "dzob.clothing_prepare_preview"
    bl_label = "Load Rig + Vanilla Animations"
    failure = "The preview could not be prepared"

    def run(self, context, d):
        return _CB().prepare_vanilla_preview(context, d)


class DZOB_OT_clothing_play_preview(_ClothingStep, bpy.types.Operator):
    """Play this vanilla animation on the rig with the garment"""

    bl_idname = "dzob.clothing_play_preview"
    bl_label = "Play Vanilla Animation"

    clip: bpy.props.StringProperty(default='WALK', options={'HIDDEN'})

    def run(self, context, d):
        return _CB().play_vanilla_preview(context, d, self.clip)


class DZOB_OT_clothing_import_anm(bpy.types.Operator):
    """Load any DayZ .anm onto the DayZ player rig (loads the rig first when needed)"""

    bl_idname = "dzob.clothing_import_anm"
    bl_label = "Load DayZ Animation"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        CB = _CB()
        d = _settings(context)
        try:
            arm = d.armature
            if not arm or arm.type != 'ARMATURE':
                arm, _message = CB.load_player_rig(context, d)
            CB._activate_weight_preview(context, arm)
            CB.object_mode(context)
            bpy.ops.object.select_all(action='DESELECT')
            arm.hide_set(False)
            arm.select_set(True)
            context.view_layer.objects.active = arm
            if arm.animation_data:
                arm.animation_data.action = None
        except Exception as ex:
            traceback.print_exc()
            utils.op_report(self, {'ERROR'}, "The rig could not be prepared: %s" % ex)
            return {'CANCELLED'}
        return bpy.ops.dzob.import_anm('INVOKE_DEFAULT')


# ----------------------------------------------------------------------------- the whole soldier

class DZOB_OT_clothing_split_model(_ClothingStep, bpy.types.Operator):
    """Sort a whole soldier model into collections Helmet, Mask, Glasses, Jacket, Vest, Belt, Pants, Gloves, Boots (a wrongly sorted part just needs dragging to another collection)"""

    bl_idname = "dzob.clothing_split_model"
    bl_label = "Split Model into Pieces"

    def run(self, context, d):
        from ..fit import clothing_split as split
        objects = [obj for obj in context.scene.objects if obj.type == 'MESH' and not obj.get('dayz_clothing_working')
                   and not obj.get('dayz_do_not_export') and obj.visible_get()]
        result = split.split_model(context, objects)
        if not result:
            raise _Cancel("No clothing pieces were recognised")
        return ", ".join("%s: %d" % (name, len(items)) for name, items in result.items())


class DZOB_OT_clothing_export_parts(bpy.types.Operator):
    """Save every piece into its own FBX with the skeleton (textures stay referenced)"""

    bl_idname = "dzob.clothing_export_parts"
    bl_label = "Save Pieces as FBX"

    directory: bpy.props.StringProperty(subtype='DIR_PATH')

    def invoke(self, context, _event):
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        from ..fit import clothing_split as split
        try:
            written = split.export_parts(context, self.directory, split.source_armature(context))
        except Exception as ex:
            traceback.print_exc()
            utils.op_report(self, {'ERROR'}, "Saving failed: %s" % ex)
            return {'CANCELLED'}
        message = "Saved %d FBX to %s" % (len(written), self.directory)
        _result(context, message)
        utils.op_report(self, {'INFO'}, message)
        return {'FINISHED'}


class DZOB_OT_clothing_fit_all(_ClothingStep, bpy.types.Operator):
    """Turn the soldier's skeleton into the DayZ pose and fit every piece of the collections, from the lowest layer up"""

    bl_idname = "dzob.clothing_fit_all"
    bl_label = "Fit All Pieces"
    failure = "The fit failed"

    def run(self, context, d):
        from ..fit import clothing_split as split
        _CB().object_mode(context)
        ref = _reference(context, d)
        results = split.fit_all(context, ref, split.source_armature(context))
        if not results:
            raise _Cancel("There are no pieces: split the model into pieces first")
        return " | ".join("%s: %s mm" % (name, log['final']['median_mm']) for name, _target, log in results)


class DZOB_OT_clothing_build_all(_ClothingStep, bpy.types.Operator):
    """Write every fitted piece into the mod folder, binarize and pack the mod"""

    bl_idname = "dzob.clothing_build_all"
    bl_label = "Build Mod from All Pieces"
    bl_options = {'REGISTER'}
    failure = "The build failed"

    def run(self, context, d):
        from ..fit import clothing_split as split
        from ..fit import host
        from ..fit import buldozer
        from .kind_clothing import game_values

        _CB().object_mode(context)
        results = split.fitted_pieces()
        if not results:
            raise RuntimeError("Fit all pieces first")
        root = host.mod_root(context)
        if not root:
            raise RuntimeError("Set the project root (P:\\) in Paths & Vanilla Library")
        mod = host.safe_name(context.scene.dzob_project.mod_name)
        items, pbo, _messages, paths = split.package_all(context, results, root, mod, values=game_values(context))
        if paths:
            buldozer.remember(context, 'CLOTHING', paths[-1])
        return "Done, %d pieces: %s | %s" % (len(items), ", ".join(items), pbo)


# ------------------------------------------------------------------------------------------ panel

class DZOB_PT_clothing_tools(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "DayZ"
    bl_label = "Clothing Tools"
    bl_parent_id = "DZOB_PT_dayz_setup"
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context):
        project = getattr(context.scene, "dzob_project", None)
        return project is not None and project.kind == 'CLOTHING' and hasattr(context.scene, "dzob_clothing")

    def draw_header(self, context):
        self.layout.label(icon='TOOL_SETTINGS')

    def draw(self, context):
        layout = self.layout
        d = _settings(context)

        box = layout.box()
        box.label(text="Reference Body and Rig", icon='ARMATURE_DATA')
        box.prop(d, "use_builtin_reference")
        if d.use_builtin_reference:
            row = box.row(align=True)
            row.operator("dzob.clothing_show_reference", text="Show", icon='HIDE_OFF')
            row.operator("dzob.clothing_toggle_reference", text="Hide / Show", icon='RESTRICT_VIEW_ON')
        else:
            box.prop(d, "reference")
        box.prop(d, "armature")
        row = box.row(align=True)
        row.operator("dzob.clothing_import_player_rig", text="Load Player Rig", icon='ARMATURE_DATA')
        row.operator("dzob.clothing_validate_armature", text="Check", icon='CHECKMARK')
        box.operator("dzob.clothing_create_weight_armature", icon='OUTLINER_OB_ARMATURE')

        box = layout.box()
        box.label(text="Older Fit, Step by Step", icon='MOD_ARMATURE')
        col = box.column(align=True)
        col.prop(d, "make_copy")
        col.prop(d, "join_selected")
        col.prop(d, "auto_fit")
        if d.auto_fit:
            col.prop(d, "fit_by_preset")
            col.prop(d, "fit_strength")
            col.prop(d, "fit_margin")
            row = col.row(align=True)
            row.prop(d, "rest_forward_offset")
            row.operator("dzob.clothing_set_rest_forward_offset", text="", icon='FORWARD')
        col.prop(d, "transfer_weights")
        if d.transfer_weights:
            col.prop(d, "clear_existing_weights")
            col.prop(d, "weight_clean")
            col.prop(d, "max_influences")
        col.prop(d, "add_armature")
        col = box.column(align=True)
        col.operator("dzob.clothing_autofit_only", icon='CON_SIZELIKE')
        col.operator("dzob.clothing_prepare", icon='MOD_ARMATURE')
        if d.garment in {'JACKET', 'SHIRT'}:
            col.operator("dzob.clothing_fit_sleeves", icon='MOD_CLOTH')

        box = layout.box()
        box.label(text="Weights", icon='MOD_VERTEX_WEIGHT')
        row = box.row(align=True)
        row.operator("dzob.clothing_transfer_weights", text="Transfer Bones + Weights", icon='ARMATURE_DATA')
        row.operator("dzob.clothing_validate", text="Check", icon='CHECKMARK')

        box = layout.box()
        box.label(text="Whole Soldier Model", icon='OUTLINER_COLLECTION')
        col = box.column(align=True)
        col.operator("dzob.clothing_split_model", icon='OUTLINER_COLLECTION')
        col.operator("dzob.clothing_export_parts", icon='EXPORT')
        col.operator("dzob.clothing_fit_all", icon='MOD_ARMATURE')
        col.operator("dzob.clothing_build_all", icon='PACKAGE')

        col = layout.column(align=True)
        col.operator("dzob.clothing_create_ground_model", icon='MESH_PLANE')
        col.operator("dzob.clothing_cleanup_helpers", icon='TRASH')


classes = (
    DZOB_OT_clothing_helper_arm,
    DZOB_OT_clothing_helper_arm_fit,
    DZOB_OT_clothing_restore_sleeve_fit,
    DZOB_OT_clothing_debug_colors,
    DZOB_OT_clothing_auto_sleeves,
    DZOB_OT_clothing_toggle_sleeve_helpers,
    DZOB_OT_clothing_make_sleeve_markers,
    DZOB_OT_clothing_assign_sleeve,
    DZOB_OT_clothing_clear_sleeve_groups,
    DZOB_OT_clothing_fit_manual_sleeves,
    DZOB_OT_clothing_fit_sleeves,
    DZOB_OT_clothing_cleanup_helpers,
    DZOB_OT_clothing_show_reference,
    DZOB_OT_clothing_toggle_reference,
    DZOB_OT_clothing_import_player_rig,
    DZOB_OT_clothing_create_weight_armature,
    DZOB_OT_clothing_validate_armature,
    DZOB_OT_clothing_autofit_only,
    DZOB_OT_clothing_prepare,
    DZOB_OT_clothing_set_rest_forward_offset,
    DZOB_OT_clothing_transfer_weights,
    DZOB_OT_clothing_validate,
    DZOB_OT_clothing_create_ground_model,
    DZOB_OT_clothing_show_rig_overlay,
    DZOB_OT_clothing_pose_controls,
    DZOB_OT_clothing_restore_rig_rest,
    DZOB_OT_clothing_bake_pose_to_rest,
    DZOB_OT_clothing_test_animation,
    DZOB_OT_clothing_clear_test_animation,
    DZOB_OT_clothing_prepare_preview,
    DZOB_OT_clothing_play_preview,
    DZOB_OT_clothing_import_anm,
    DZOB_OT_clothing_split_model,
    DZOB_OT_clothing_export_parts,
    DZOB_OT_clothing_fit_all,
    DZOB_OT_clothing_build_all,
    DZOB_PT_clothing_tools,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
