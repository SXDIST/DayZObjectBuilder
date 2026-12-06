# Operators shared by every kind of the DayZ tab: import the source model, check, build the mod,
# preview in Buldozer, build the vanilla library.


import os
import time
import traceback

import bpy
from bpy_extras.io_utils import ImportHelper

from .. import get_prefs
from ..utilities import generic as utils
from ..utilities import asset
from . import kinds
from .tool_asset import BackgroundJob, write_report


def _fit_width(width):
    """Characters per line that fit the region being drawn (the sidebar is often narrow)."""

    region = getattr(bpy.context, "region", None)
    if region is None or region.width <= 1:
        return width
    scale = bpy.context.preferences.system.ui_scale  # the effective scale: user scale and DPI
    # about 7 px per character at scale 1, minus the icon and the panel margins
    fit = int((region.width / max(scale, 0.5) - 60) / 7.0)
    return max(18, min(width, fit))


def wrap_text(text, width=44):
    width = _fit_width(width)
    words = (text or "").split()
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

    return lines


def source_parts(context, required=True):
    """Mesh parts of the model in the Model field: every part imported with it, or just itself."""

    project = context.scene.dzob_project
    source = project.source
    if source is None or source.name not in context.scene.objects:
        if required:
            raise RuntimeError("Import a model first (step 1), or pick it in the Model field")
        return []

    batch = source.get("dayz_clothing_import_batch")
    if batch:
        parts = [obj for obj in context.scene.objects if obj.type == 'MESH' and obj.get("dayz_clothing_import_batch") == batch]
    else:
        parts = [source] if source.type == 'MESH' else []

    return parts or [source]


def set_result(context, text):
    context.scene.dzob_project.last_message = text


class DZOB_OT_fit_import(bpy.types.Operator, ImportHelper):
    """Import the source model: FBX (also ASCII and FBX 6), OBJ, glTF/GLB, DAE, 3DS, X3D, STL, PLY, ABC, USD, BLEND, XNALara, P3D, or a ZIP/7Z/RAR archive with one of them"""

    bl_idname = "dzob.fit_import"
    bl_label = "Import Model"
    bl_options = {'REGISTER', 'UNDO'}

    filename_ext = ""
    filter_glob: bpy.props.StringProperty(default="*.fbx;*.glb;*.gltf;*.obj;*.dae;*.3ds;*.blend;*.abc;*.usd;*.usda;*.usdc;*.usdz;*.x3d;*.wrl;*.stl;*.ply;*.ascii;*.p3d;*.zip;*.7z;*.rar", options={'HIDDEN'})
    center: bpy.props.EnumProperty(
        name = "Center",
        items = (
            ('NONE', "Keep", "Leave the model where it is (clothing must stay on the body)"),
            ('GROUND', "On the Ground", "Center of the footprint to the origin, bottom on the ground (buildings, vehicles, items)"),
            ('CENTER', "Centered", "Center of the model to the origin (weapons)")
        ),
        default = 'GROUND'
    )

    def invoke(self, context, event):
        kind = kinds.get(context)
        if kind:
            self.center = kind.center
        return super().invoke(context, event)

    def execute(self, context):
        from ..fit import model_import

        try:
            objects, notes, path = model_import.import_any(context, self.filepath)
            if self.center != 'NONE':
                note = model_import.center_import(context, objects, self.center == 'GROUND')
                if note:
                    notes.append(note)
        except Exception as ex:
            traceback.print_exc()
            utils.op_report(self, {'ERROR'}, "Import failed: %s" % ex)
            return {'CANCELLED'}

        meshes = [obj for obj in objects if obj.type == 'MESH']
        if not meshes:
            utils.op_report(self, {'ERROR'}, "The file has no mesh")
            return {'CANCELLED'}

        batch = "dzob_import_%d" % int(time.time() * 1000)
        for obj in meshes:
            obj["dayz_clothing_import_batch"] = batch
            obj["dayz_source_folder"] = os.path.dirname(path)

        def volume(obj):
            low, high = asset.world_bounds([obj])
            size = high - low
            return max(size.x * size.y * size.z, 0.0)

        project = context.scene.dzob_project
        project.source = max(meshes, key=volume)
        stem = bpy.path.clean_name(os.path.splitext(os.path.basename(path))[0])
        if project.model_name in ("", "my_item"):
            project.model_name = stem

        bpy.ops.object.select_all(action='DESELECT')
        for obj in meshes:
            obj.select_set(True)
        context.view_layer.objects.active = project.source

        message = "Imported %d part(s). %s" % (len(meshes), " ".join(note for note in notes if note))
        set_result(context, message)
        utils.op_report(self, {'INFO'}, message)
        return {'FINISHED'}


class DZOB_OT_fit_check(bpy.types.Operator):
    """Check the model for the chosen kind: what is found, what is missing, what will go wrong in game"""

    bl_idname = "dzob.fit_check"
    bl_label = "Check Model"
    bl_options = {'REGISTER'}

    def execute(self, context):
        kind = kinds.get(context)
        project = context.scene.dzob_project
        report = asset.Report()
        try:
            if kind is None or kind.check is None:
                report.info("Nothing to check for this kind yet")
            else:
                kind.check(context, report)
        except Exception as ex:
            traceback.print_exc()
            report.error(str(ex))

        write_report(project, report)
        project.check_done = True
        if report.errors:
            utils.op_report(self, {'ERROR'}, "%d error(s), %d warning(s)" % (report.errors, report.warnings))
        elif report.warnings:
            utils.op_report(self, {'WARNING'}, "No errors, %d warning(s)" % report.warnings)
        else:
            utils.op_report(self, {'INFO'}, "Model is OK")
        return {'FINISHED'}


class DZOB_OT_fit_build_mod(BackgroundJob, bpy.types.Operator):
    """Binarize every asset in the mod folder and pack them into @<Mod>\\Addons\\<Mod>.pbo"""

    bl_idname = "dzob.fit_build_mod"
    bl_label = "Build Mod"
    bl_options = {'REGISTER'}

    def progress_text(self):
        return "DZOB: building the mod (binarize and pack)..."

    def start(self, context):
        from ..fit import host

        root = host.mod_root(context)
        if not root:
            raise RuntimeError("Set the project root (P:\\) in the add-on preferences")
        if not os.path.isdir(root):
            raise RuntimeError("%s does not exist yet: create an asset first" % root)

        name = host.safe_name(context.scene.dzob_project.mod_name)
        # Fix what the thread needs while bpy may be read here
        output = host.pbo_output() or host.game_dir() or host.project_root()
        prefs = get_prefs()
        project = context.scene.dzob_project
        sign_key = utils.abspath(project.sign_key) if project.sign_key else ""
        binarize = project.binarize
        project_root = host.project_root()

        def work():
            import tempfile
            import shutil
            from ..utilities import dayz_tools
            temp = tempfile.mkdtemp(prefix="dzob_build_")
            try:
                return dayz_tools.build_pbo(prefs, root, os.path.join(output, "@" + name, "Addons"), name, project_root, temp, sign_key, binarize)
            finally:
                shutil.rmtree(temp, ignore_errors=True)

        return work

    def finish(self, context, result):
        pbo, problems = result
        project = context.scene.dzob_project
        project.last_build = pbo
        if problems:
            message = "Built %s, with messages: %s" % (pbo, " | ".join(problems[:3]))
            utils.op_report(self, {'WARNING'}, message)
        else:
            message = "Built %s" % pbo
            utils.op_report(self, {'INFO'}, message)
        set_result(context, message)


class DZOB_OT_buldozer_view(bpy.types.Operator):
    """Save the model as P3D, open it in Object Builder from DayZ Tools and start Buldozer (preview as in game). After Create, the built model is shown exactly as it goes into the game"""

    bl_idname = "dzob.buldozer_view"
    bl_label = "View in Buldozer"
    bl_options = {'REGISTER'}

    kind: bpy.props.StringProperty(default="", options={'HIDDEN', 'SKIP_SAVE'})

    def execute(self, context):
        from ..fit import buldozer

        if context.mode != 'OBJECT' and bpy.ops.object.mode_set.poll():
            bpy.ops.object.mode_set(mode='OBJECT')

        try:
            path, what = buldozer.prepare_p3d(context, self.kind or context.scene.dzob_project.kind)
            buldozer.launch(path)
        except Exception as ex:
            traceback.print_exc()
            utils.op_report(self, {'ERROR'}, "Buldozer: %s" % ex)
            return {'CANCELLED'}

        message = "Buldozer is starting (%s): %s. The first start takes about a minute" % (what, path)
        set_result(context, message)
        utils.op_report(self, {'INFO'}, message)
        return {'FINISHED'}


class DZOB_OT_buldozer_close(bpy.types.Operator):
    """Close the Object Builder and Buldozer started from here"""

    bl_idname = "dzob.buldozer_close"
    bl_label = "Close Buldozer"
    bl_options = {'REGISTER'}

    def execute(self, context):
        from ..fit import buldozer
        buldozer.close()
        return {'FINISHED'}


class DZOB_OT_library_build(BackgroundJob, bpy.types.Operator):
    """Read what the asset kinds need to know about vanilla DayZ (templates, grips, special LODs) from your unpacked game data under P:\\DZ, into your Blender user folder. Runs once; nothing of the game is shipped with the add-on"""

    bl_idname = "dzob.library_build"
    bl_label = "Build Vanilla Library"
    bl_options = {'REGISTER'}

    force: bpy.props.BoolProperty(name="Rebuild All", default=False, options={'SKIP_SAVE'})
    key: bpy.props.StringProperty(default="", options={'HIDDEN', 'SKIP_SAVE'})

    def progress_text(self):
        return "DZOB: building the vanilla library from P:\\DZ (can take a few minutes)..."

    def start(self, context):
        from ..fit import library

        library.load_builders()
        library.set_paths(cache=library.cache_dir(), root=library.project_root())
        keys = [self.key] if self.key else None
        force = self.force

        return lambda: library.build(keys, force=force)

    def finish(self, context, results):
        failed = {key: error for key, error in results.items() if error}
        if failed:
            message = "Vanilla library: %d part(s) failed: %s" % (len(failed), "; ".join("%s: %s" % item for item in list(failed.items())[:3]))
            utils.op_report(self, {'WARNING'}, message)
        else:
            message = "Vanilla library ready (%d part(s))" % len(results)
            utils.op_report(self, {'INFO'}, message)
        set_result(context, message)


class DZOB_OT_fit_open_folder(bpy.types.Operator):
    """Open the mod folder in the file manager"""

    bl_idname = "dzob.fit_open_folder"
    bl_label = "Open Mod Folder"
    bl_options = {'REGISTER', 'INTERNAL'}

    def execute(self, context):
        from ..fit import host

        folder = host.mod_root(context)
        if not folder or not os.path.isdir(folder):
            utils.op_report(self, {'ERROR'}, "The mod folder does not exist yet")
            return {'CANCELLED'}

        bpy.ops.wm.path_open(filepath=folder)
        return {'FINISHED'}


classes = (
    DZOB_OT_fit_import,
    DZOB_OT_fit_check,
    DZOB_OT_fit_build_mod,
    DZOB_OT_buldozer_view,
    DZOB_OT_buldozer_close,
    DZOB_OT_library_build,
    DZOB_OT_fit_open_folder,
)


def _restore_buldozer_startup():
    # Object Builder's "Start viewer during startup time" is on only for a start from View in Buldozer;
    # put it back when Blender was closed before that Object Builder (see fit/buldozer.py).
    try:
        from ..fit import buldozer
        buldozer.restore_startup()
    except Exception:
        traceback.print_exc()
    return None


def register():
    for cls in classes:
        bpy.utils.register_class(cls)

    if not bpy.app.background:
        bpy.app.timers.register(_restore_buldozer_startup, first_interval=2.0)

    print("\t" + "UI: DayZ tab operators")


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)

    print("\t" + "UI: DayZ tab operators")
