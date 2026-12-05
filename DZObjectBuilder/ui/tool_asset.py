# Operators of the asset pipeline (panel in ui/panel_pipeline.py): import a downloaded model, make
# the visual LOD, fill in the rest of the LODs, write the DayZ texture set, check, export the
# models and configs into the project, and pack the PBO.


import os
import shutil
import subprocess
import sys
import tempfile
import threading
import traceback

import bpy
import bpy_extras

from .. import get_prefs
from ..utilities import generic as utils
from ..utilities import asset
from ..utilities import configgen
from ..utilities import data
from ..utilities import dayz_tools
from ..utilities import texset_export


# ----------------------------------------------------------------------------
# Shared helpers
# ----------------------------------------------------------------------------

def project_root():
    root = utils.abspath(get_prefs().project_root or "")
    return root if root and os.path.isdir(root) else ""


def spec_of(context, **extra):
    return configgen.AssetSpec.from_project(context.scene.dzob_project, **extra)


def addon_dir(context):
    """Absolute folder of the asset in the project, or "" without a usable project root."""

    root = project_root()
    if not root:
        return ""

    return os.path.join(root, *configgen.addon_path(spec_of(context)).split("\\"))


def output_dir(context):
    project = context.scene.dzob_project
    base = utils.abspath(project.pbo_output) if project.pbo_output else ""
    if not base:
        base = dayz_tools.game_dir(get_prefs()) or project_root()

    if not base:
        return ""

    return os.path.join(base, "@" + (project.mod_name.strip() or "MyMod"), "Addons")


def asset_models(context):
    """[(label, LOD objects, file suffix)] of the asset. Clothing makes a worn and a ground model."""

    project = context.scene.dzob_project
    lods = asset.asset_lods(context.scene, project.collection)

    if project.asset_type != 'CLOTHING':
        return [("", lods, "")]

    ground = set(asset.asset_lods(context.scene, project.ground_collection)) if project.ground_collection else set()
    worn = [obj for obj in lods if obj not in ground]
    return [("Worn", worn, ""), ("Ground", [obj for obj in lods if obj in ground], "_g")]


def visual_materials(context):
    """Materials of the visual LODs of the asset, in slot order, without repeats."""

    out = []
    for _label, lods, _suffix in asset_models(context):
        for obj in asset.lods_of_type(lods, data.LOD.VISUAL):
            for slot in obj.material_slots:
                if slot.material and slot.material not in out:
                    out.append(slot.material)

    return out


def write_report(project, report):
    project.check_lines.clear()
    for level, text, obj in report.lines:
        line = project.check_lines.add()
        line.level = level
        line.text = text
        line.object = obj

    project.check_done = True


def _select_only(context, objects):
    for obj in context.view_layer.objects:
        obj.select_set(False)

    for obj in objects:
        if obj.name in context.view_layer.objects:
            obj.hide_set(False)
            obj.select_set(True)

    if objects:
        context.view_layer.objects.active = objects[0]


class BackgroundJob():
    """Mixin for operators whose slow part (external programs) runs in a thread.

    start() does the Blender side and returns a callable; it runs in a thread while the modal
    loop keeps Blender responsive; finish() gets its return value or exception back on the main
    thread. The status bar shows progress."""

    _timer = None
    _thread = None
    _result = None
    _error = None

    def start(self, context):
        raise NotImplementedError

    def finish(self, context, result):
        raise NotImplementedError

    def progress_text(self):
        return self.bl_label + "..."

    def execute(self, context):
        try:
            work = self.start(context)
        except Exception as ex:
            traceback.print_exc()
            utils.op_report(self, {'ERROR'}, str(ex))
            return {'CANCELLED'}

        if work is None:
            return {'FINISHED'}

        def run():
            try:
                self._result = work()
            except Exception as ex:
                traceback.print_exc()
                self._error = ex

        self._result = None
        self._error = None
        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()

        wm = context.window_manager
        self._timer = wm.event_timer_add(0.25, window=context.window)
        wm.modal_handler_add(self)
        context.workspace.status_text_set(self.progress_text())
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if event.type != 'TIMER' or self._thread.is_alive():
            return {'PASS_THROUGH'}

        context.window_manager.event_timer_remove(self._timer)
        context.workspace.status_text_set(None)

        if self._error is not None:
            utils.op_report(self, {'ERROR'}, str(self._error))
            context.scene.dzob_project.last_message = str(self._error)
            return {'CANCELLED'}

        try:
            self.finish(context, self._result)
        except Exception as ex:
            traceback.print_exc()
            utils.op_report(self, {'ERROR'}, str(ex))
            return {'CANCELLED'}

        for area in context.screen.areas:
            area.tag_redraw()

        return {'FINISHED'}


# ----------------------------------------------------------------------------
# 1. Source model
# ----------------------------------------------------------------------------

class DZOB_OT_asset_import(bpy.types.Operator, bpy_extras.io_utils.ImportHelper):
    """Import a downloaded model: FBX, OBJ, glTF, DAE, STL, PLY, ABC, USD, BLEND, P3D, or a ZIP/7Z/RAR with one inside.
Missing textures are found by name beside the model, a model in wrong units is scaled up"""

    bl_idname = "dzob.asset_import"
    bl_label = "Import Model"
    bl_options = {'REGISTER', 'UNDO'}

    filter_glob: bpy.props.StringProperty(default=asset.FILTER_GLOB, options={'HIDDEN'})
    place_on_ground: bpy.props.BoolProperty(
        name = "Place on Ground",
        description = "Center the model on the origin with its bottom at zero",
        default = True
    )

    def execute(self, context):
        try:
            objects, notes = asset.import_model(context, self.filepath)
        except Exception as ex:
            traceback.print_exc()
            utils.op_report(self, {'ERROR'}, "Import failed: %s" % ex)
            return {'CANCELLED'}

        if not objects:
            utils.op_report(self, {'WARNING'}, "Nothing was imported")
            return {'CANCELLED'}

        if self.place_on_ground:
            asset.place_on_ground(context, objects)

        _select_only(context, [obj for obj in objects if obj.type == 'MESH'] or objects)

        project = context.scene.dzob_project
        stem = os.path.splitext(os.path.basename(self.filepath))[0]
        if project.model_name in ("", "my_item"):
            project.model_name = "".join(c if c.isalnum() or c == "_" else "_" for c in stem.lower()).strip("_") or "my_item"

        meshes = sum(1 for obj in objects if obj.type == 'MESH')
        message = "Imported %d object(s), %d mesh(es)" % (len(objects), meshes)
        if notes:
            message += ". " + ". ".join(notes)
        project.last_message = message
        utils.op_report(self, {'INFO'}, message)
        return {'FINISHED'}


class DZOB_OT_asset_place_on_ground(bpy.types.Operator):
    """Move the selected objects together so their footprint is centered on the origin and their bottom sits at zero"""

    bl_idname = "dzob.asset_place_on_ground"
    bl_label = "Place on Ground"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return bool(context.selected_objects)

    def execute(self, context):
        offset = asset.place_on_ground(context, list(context.selected_objects))
        utils.op_report(self, {'INFO'}, "Moved by %.3f, %.3f, %.3f m" % tuple(offset))
        return {'FINISHED'}


class DZOB_OT_asset_make_visual_lod(bpy.types.Operator):
    """Join the selected meshes into one object marked as the first visual LOD (LOD 1).
Modifiers and transforms are applied on the copy, the source objects are kept and hidden"""

    bl_idname = "dzob.asset_make_visual_lod"
    bl_label = "Make Visual LOD"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return any(obj.type == 'MESH' for obj in context.selected_objects)

    def execute(self, context):
        project = context.scene.dzob_project
        objects = [obj for obj in context.selected_objects if not obj.a3ob_properties_object.is_a3_lod]
        if not objects:
            utils.op_report(self, {'WARNING'}, "The selected objects are LODs already")
            return {'CANCELLED'}

        try:
            lod, notes = asset.make_visual_lod(context, objects, project.model_name or "LOD1", project.fix_normals)
        except asset.AssetError as ex:
            utils.op_report(self, {'ERROR'}, str(ex))
            return {'CANCELLED'}
        except Exception as ex:
            traceback.print_exc()
            utils.op_report(self, {'ERROR'}, "Could not make the visual LOD: %s" % ex)
            return {'CANCELLED'}

        _select_only(context, [lod])
        message = "Visual LOD %s: %d faces" % (lod.name, len(lod.data.polygons))
        if notes:
            message += ". " + ". ".join(notes)
        project.last_message = message
        utils.op_report(self, {'INFO'}, message)
        return {'FINISHED'}


# ----------------------------------------------------------------------------
# 2. LODs
# ----------------------------------------------------------------------------

class DZOB_OT_asset_generate_lods(bpy.types.Operator):
    """Generate the LODs enabled in the Auto LODs Generator panel from the first visual LOD of the asset"""

    bl_idname = "dzob.asset_generate_lods"
    bl_label = "Generate LODs"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        lods = asset.asset_lods(context.scene, context.scene.dzob_project.collection)
        visuals = sorted(asset.lods_of_type(lods, data.LOD.VISUAL), key=lambda obj: obj.a3ob_properties_object.resolution)
        if not visuals:
            utils.op_report(self, {'ERROR'}, "Make the visual LOD first")
            return {'CANCELLED'}

        _select_only(context, [visuals[0]])
        return bpy.ops.dzob.lodgen_generate()


class DZOB_OT_asset_set_mass(bpy.types.Operator):
    """Spread the item weight from the project over the vertices of every Geometry LOD of the asset"""

    bl_idname = "dzob.asset_set_mass"
    bl_label = "Mass From Weight"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        from ..utilities import masses

        project = context.scene.dzob_project
        kilograms = project.weight / 1000.0
        if kilograms <= 0:
            utils.op_report(self, {'ERROR'}, "Set the weight of the item first")
            return {'CANCELLED'}

        done = 0
        for _label, lods, _suffix in asset_models(context):
            for obj in asset.lods_of_type(lods, data.LOD.GEOMETRY):
                if obj.mode != 'OBJECT':
                    bpy.ops.object.mode_set(mode='OBJECT')
                masses.set_selection_mass_distribute_uniform(obj, kilograms)
                done += 1

        if not done:
            utils.op_report(self, {'ERROR'}, "The asset has no Geometry LOD")
            return {'CANCELLED'}

        utils.op_report(self, {'INFO'}, "%.3f kg set on %d Geometry LOD(s)" % (kilograms, done))
        return {'FINISHED'}


# ----------------------------------------------------------------------------
# 3. Materials
# ----------------------------------------------------------------------------

class DZOB_OT_asset_textures(BackgroundJob, bpy.types.Operator):
    """Write the DayZ texture set (_co/_ca, _nohq, _smdi, _as) and a Super rvmat for every material of the visual LODs,
convert the textures to PAA and point the materials at them"""

    bl_idname = "dzob.asset_textures"
    bl_label = "Make DayZ Textures"
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        return bool(visual_materials(context))

    def progress_text(self):
        return "DZOB: converting textures to PAA (%d image(s))..." % len(self.writer.pending)

    def start(self, context):
        project = context.scene.dzob_project
        folder = addon_dir(context)
        if not folder:
            raise RuntimeError("Set the project root (P:\\) in the add-on preferences")

        data_dir = os.path.join(folder, "data")
        os.makedirs(utils.long_path(data_dir), exist_ok=True)

        prefs = get_prefs()
        convert = project.convert_paa
        if convert and not dayz_tools.tool_path(prefs, dayz_tools.IMAGE_TO_PAA):
            utils.op_report(self, {'WARNING'}, "ImageToPAA not found (DayZ Tools): only the PNG sources are written")
            convert = False

        game_data = configgen.addon_path(spec_of(context)) + "\\data"
        self.writer = texset_export.TexsetWriter(
            prefs, data_dir, game_data, project.asset_type, int(project.texture_size),
            project.default_surface, convert, project.damage_materials
        )

        model = project.model_name.strip() or "my_item"
        self.results = []
        materials = visual_materials(context)
        for index, material in enumerate(materials):
            stem = model if len(materials) == 1 else "%s_%s" % (model, _safe_stem(material.name, index))
            texture, rvmat, surface = self.writer.material(material, stem)
            self.results.append((material, texture, rvmat, surface))

        if not self.writer.pending or not convert:
            self.finish(context, [])
            return None

        writer = self.writer
        return writer.convert_all

    def finish(self, context, errors):
        for material, texture, rvmat, _surface in self.results:
            texset_export.apply_to_material(material, texture, rvmat)

        project = context.scene.dzob_project
        written = len(self.results)
        if errors:
            message = "%d material(s) written, %d of %d texture(s) converted. %s" % (
                written, self.writer.converted, len(self.writer.pending), errors[0])
            project.last_message = message
            utils.op_report(self, {'WARNING'}, message)
        else:
            surfaces = ", ".join(sorted({surface.title() for _m, _t, _r, surface in self.results}))
            message = "%d material(s) written (%s), %d texture(s) converted to PAA" % (written, surfaces, self.writer.converted)
            project.last_message = message
            utils.op_report(self, {'INFO'}, message)


def _safe_stem(name, index):
    stem = "".join(c if c.isalnum() or c == "_" else "_" for c in name.lower()).strip("_")
    return stem[:32] or "mat%d" % index


# ----------------------------------------------------------------------------
# 4. Check
# ----------------------------------------------------------------------------

class DZOB_OT_asset_check(bpy.types.Operator):
    """Check the asset before export: LODs it needs, mass, UVs, materials, the binarize vertex limit, the config names,
and the per LOD rules of the LOD validator"""

    bl_idname = "dzob.asset_check"
    bl_label = "Check Asset"
    bl_options = {'REGISTER'}

    def execute(self, context):
        project = context.scene.dzob_project
        if context.object and context.object.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')

        models = [(label, lods) for label, lods, _suffix in asset_models(context)]
        try:
            report = asset.check_asset(context, project, models, spec_of(context))
        except Exception as ex:
            traceback.print_exc()
            utils.op_report(self, {'ERROR'}, "The check failed: %s" % ex)
            return {'CANCELLED'}

        write_report(project, report)
        if report.errors:
            utils.op_report(self, {'ERROR'}, "%d error(s), %d warning(s)" % (report.errors, report.warnings))
        elif report.warnings:
            utils.op_report(self, {'WARNING'}, "No errors, %d warning(s)" % report.warnings)
        else:
            utils.op_report(self, {'INFO'}, "The asset is ready for export")

        return {'FINISHED'}


class DZOB_OT_asset_check_select(bpy.types.Operator):
    """Select the object this line is about"""

    bl_idname = "dzob.asset_check_select"
    bl_label = "Select"
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    name: bpy.props.StringProperty()

    def execute(self, context):
        obj = bpy.data.objects.get(self.name)
        if obj is None or obj.name not in context.view_layer.objects:
            utils.op_report(self, {'WARNING'}, "%s is not in this view layer" % self.name)
            return {'CANCELLED'}

        _select_only(context, [obj])
        return {'FINISHED'}


class DZOB_OT_asset_show_problems(bpy.types.Operator):
    """Draw the problem faces of the asset's LODs in front of the model: n-gons in red, faces on open edges of collision LODs in yellow"""

    bl_idname = "dzob.asset_show_problems"
    bl_label = "Show Problem Faces"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        if context.object and context.object.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')

        lods = [obj for _label, lods, _suffix in asset_models(context) for obj in lods]
        shown = asset.show_problems(context, lods)
        if shown:
            space = context.space_data
            if space and space.type == 'VIEW_3D' and space.shading.type == 'SOLID':
                space.shading.color_type = 'OBJECT'  # the overlay is colored per object
            utils.op_report(self, {'WARNING'}, "%d problem face(s) shown in the \"%s\" collection" % (shown, asset.PREVIEW_COLLECTION))
        else:
            utils.op_report(self, {'INFO'}, "No n-gons, and the collision LODs are closed")

        return {'FINISHED'}


class DZOB_OT_asset_clear_problems(bpy.types.Operator):
    """Remove the problem face overlay"""

    bl_idname = "dzob.asset_clear_problems"
    bl_label = "Clear"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        asset.clear_preview()
        return {'FINISHED'}


# ----------------------------------------------------------------------------
# 5. Export and build
# ----------------------------------------------------------------------------

class DZOB_OT_asset_export(bpy.types.Operator):
    """Export the model(s) into the asset folder of the project, with config.cpp and model.cfg"""

    bl_idname = "dzob.asset_export"
    bl_label = "Export to Project"
    bl_options = {'REGISTER'}

    def execute(self, context):
        project = context.scene.dzob_project
        folder = addon_dir(context)
        if not folder:
            utils.op_report(self, {'ERROR'}, "Set the project root (P:\\) in the add-on preferences")
            return {'CANCELLED'}

        spec = spec_of(context)
        problems = configgen.validate(spec)
        if problems:
            utils.op_report(self, {'ERROR'}, problems[0])
            return {'CANCELLED'}

        if context.object and context.object.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')

        os.makedirs(utils.long_path(folder), exist_ok=True)
        selection = list(context.selected_objects)
        active = context.view_layer.objects.active
        written = []

        try:
            for label, lods, suffix in asset_models(context):
                if not lods:
                    if label == "Ground":
                        utils.op_report(self, {'WARNING'}, "No ground model: set the Ground LODs collection")
                    continue

                path = os.path.join(folder, spec.model_name + suffix + ".p3d")
                _select_only(context, lods)
                result = bpy.ops.dzob.export_p3d(filepath=path, use_selection=True)
                if 'FINISHED' not in result or not os.path.isfile(utils.long_path(path)):
                    raise RuntimeError("The export of %s failed (see the system console)" % os.path.basename(path))
                written.append(os.path.basename(path))

            if project.write_configs:
                rvmats = []
                for material in visual_materials(context):
                    rvmat = material.a3ob_properties_material.material_path
                    if rvmat:
                        rvmats.append(rvmat)

                from ..utilities import texset
                lods = [obj for _label, items, _suffix in asset_models(context) for obj in items]
                spec = spec_of(
                    context,
                    sections = asset.visual_sections(lods),
                    health_levels = texset.health_levels(rvmats) if project.damage_materials else ""
                )
                skeleton = list(data.dayz_temporary_skeleton.items())

                for name, text in (("config.cpp", configgen.config_cpp(spec)), ("model.cfg", configgen.model_cfg(spec, skeleton))):
                    with utils.ExportFileHandler(os.path.join(folder, name), "wb") as file:
                        file.write(text.encode("utf-8"))
                    written.append(name)

        except Exception as ex:
            traceback.print_exc()
            utils.op_report(self, {'ERROR'}, str(ex))
            return {'CANCELLED'}

        finally:
            _select_only(context, selection)
            if active and active.name in context.view_layer.objects:
                context.view_layer.objects.active = active

        message = "Written to %s: %s" % (folder, ", ".join(written))
        project.last_message = message
        utils.op_report(self, {'INFO'}, message)
        return {'FINISHED'}


class DZOB_OT_asset_build(BackgroundJob, bpy.types.Operator):
    """Pack the asset folder into a PBO with AddonBuilder from DayZ Tools, into @<Mod>/Addons of the output folder"""

    bl_idname = "dzob.asset_build"
    bl_label = "Build PBO"
    bl_options = {'REGISTER'}

    def progress_text(self):
        return "DZOB: AddonBuilder is packing %s..." % os.path.basename(self.source)

    def start(self, context):
        project = context.scene.dzob_project
        prefs = get_prefs()
        root = project_root()
        if not root:
            raise RuntimeError("Set the project root (P:\\) in the add-on preferences")

        self.source = addon_dir(context)
        if not os.path.isfile(utils.long_path(os.path.join(self.source, "config.cpp"))):
            raise RuntimeError("%s has no config.cpp: export the asset first" % self.source)

        if not dayz_tools.tool_path(prefs, dayz_tools.ADDON_BUILDER):
            raise RuntimeError("AddonBuilder was not found: set the DayZ Tools folder in the add-on preferences")

        destination = output_dir(context)
        if not destination:
            raise RuntimeError("Set the output folder (no DayZ game folder was found)")

        prefix = configgen.addon_path(spec_of(context))
        sign_key = utils.abspath(project.sign_key) if project.sign_key else ""
        binarize = project.binarize
        temp = tempfile.mkdtemp(prefix="dzob_build_")
        source = self.source

        def work():
            try:
                return dayz_tools.build_pbo(prefs, source, destination, prefix, root, temp, sign_key, binarize)
            finally:
                shutil.rmtree(temp, ignore_errors=True)

        return work

    def finish(self, context, result):
        pbo, problems = result
        project = context.scene.dzob_project
        project.last_build = pbo
        if problems:
            message = "Built %s, with messages: %s" % (os.path.basename(pbo), " | ".join(problems[:3]))
            utils.op_report(self, {'WARNING'}, message)
        else:
            message = "Built %s" % pbo
            utils.op_report(self, {'INFO'}, message)

        project.last_message = message


class DZOB_OT_asset_open_folder(bpy.types.Operator):
    """Open the folder in the file manager"""

    bl_idname = "dzob.asset_open_folder"
    bl_label = "Open Folder"
    bl_options = {'REGISTER', 'INTERNAL'}

    target: bpy.props.EnumProperty(
        items = (
            ('ASSET', "Asset", ""),
            ('OUTPUT', "Output", "")
        )
    )

    def execute(self, context):
        path = addon_dir(context) if self.target == 'ASSET' else output_dir(context)
        if not path or not os.path.isdir(path):
            utils.op_report(self, {'WARNING'}, "The folder does not exist yet: %s" % (path or "(not set)"))
            return {'CANCELLED'}

        if os.name == "nt":
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])

        return {'FINISHED'}


class DZOB_OT_find_dayz(bpy.types.Operator):
    """Find DayZ Tools, the game and (outside Windows) the Wine prefix of DayZ Tools: registry and Steam libraries"""

    bl_idname = "dzob.find_dayz"
    bl_label = "Find DayZ Tools and Game"
    bl_options = {'REGISTER'}

    def execute(self, context):
        prefs = get_prefs()
        found = []
        tools = dayz_tools.find_tools_dir()
        if tools:
            prefs.dayz_tools = tools
            found.append("DayZ Tools")

        game = dayz_tools.find_game_dir()
        if game:
            prefs.game_dir = game
            found.append("DayZ")

        if os.name != "nt" and not prefs.wine_prefix:
            prefix = dayz_tools.find_wine_prefix()
            if prefix:
                prefs.wine_prefix = prefix
                found.append("Wine prefix")

        if not found:
            utils.op_report(self, {'WARNING'}, "Nothing found, set the folders by hand")
            return {'CANCELLED'}

        utils.op_report(self, {'INFO'}, "Found: %s" % ", ".join(found))
        return {'FINISHED'}


classes = (
    DZOB_OT_asset_import,
    DZOB_OT_asset_place_on_ground,
    DZOB_OT_asset_make_visual_lod,
    DZOB_OT_asset_generate_lods,
    DZOB_OT_asset_set_mass,
    DZOB_OT_asset_textures,
    DZOB_OT_asset_check,
    DZOB_OT_asset_check_select,
    DZOB_OT_asset_show_problems,
    DZOB_OT_asset_clear_problems,
    DZOB_OT_asset_export,
    DZOB_OT_asset_build,
    DZOB_OT_asset_open_folder,
    DZOB_OT_find_dayz,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)

    print("\t" + "UI: Asset Pipeline")


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)

    print("\t" + "UI: Asset Pipeline")
