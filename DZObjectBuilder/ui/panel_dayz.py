# The DayZ tab of the sidebar: pick what you are making, then four numbered steps top to bottom.
#
#   DayZ Asset         kind buttons (Item, Weapon, Vehicle, Building, Creature, Clothing, Manual)
#                      and the mod everything goes into
#   1. Model           import, the Model field
#   2. <kind setup>    what it is / vanilla template / options (drawn by the kind module)
#   3. Check           what was found and what will go wrong, before anything is written
#   4. Into the Game   names, Create, Build Mod, Buldozer, the last result
#   Paths & Library    DayZ Tools, game, P:, and the vanilla library read from P:\DZ
#
# The kind "Manual" shows the step by step pipeline of ui/panel_pipeline.py instead of 1-4.
# The editing tools for experienced users stay in the Object Builder tab.


import os

import bpy

from .. import get_prefs
from ..utilities import dayz_tools
from . import kinds
from . import tool_dayz


CATEGORY = "DayZ"


def _wrapped(layout, text, icon='NONE', width=44):
    col = layout.column(align=True)
    for index, line in enumerate(tool_dayz.wrap_text(text, width)):
        col.label(text=line, icon=icon if index == 0 else 'BLANK1')


def _fitted(context):
    return context.scene.dzob_project.kind != 'CUSTOM'


class DZOB_PT_dayz(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = CATEGORY
    bl_label = "DayZ Asset"
    bl_order = 0

    def draw(self, context):
        layout = self.layout
        project = context.scene.dzob_project

        layout.label(text="What are you making?")
        grid = layout.grid_flow(row_major=True, columns=2, even_columns=True, even_rows=True, align=True)
        grid.scale_y = 1.25
        for item in project.bl_rna.properties["kind"].enum_items:
            grid.prop_enum(project, "kind", item.identifier, icon=item.icon)

        item = project.bl_rna.properties["kind"].enum_items.get(project.kind)
        if item:
            box = layout.box()
            _wrapped(box, item.description, icon='INFO')

        # Where everything goes
        col = layout.column(align=True)
        row = col.row(align=True)
        row.prop(project, "mod_name", text="Mod", icon='FILE_FOLDER')
        row.operator("dzob.fit_open_folder", text="", icon='FOLDER_REDIRECT')

        root = get_prefs().project_root
        if not root:
            col.label(text="Set the project root (P:\\) in Paths below", icon='ERROR')
        else:
            from ..fit import host
            col.label(text=host.mod_root(context), icon='BLANK1')


class DZOB_PT_dayz_model(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = CATEGORY
    bl_label = "1. Model"
    bl_parent_id = "DZOB_PT_dayz"
    bl_order = 1

    @classmethod
    def poll(cls, context):
        return _fitted(context)

    def draw_header(self, context):
        done = context.scene.dzob_project.source is not None
        self.layout.label(icon='CHECKMARK' if done else 'IMPORT')

    def draw(self, context):
        layout = self.layout
        project = context.scene.dzob_project
        kind = kinds.get(context)

        row = layout.row()
        row.scale_y = 1.3
        op = row.operator("dzob.fit_import", text="Import Model...", icon='IMPORT')
        op.center = kind.center if kind else 'GROUND'

        layout.prop(project, "source", text="Model")
        parts = tool_dayz.source_parts(context, required=False)
        if parts:
            from ..utilities import asset
            low, high = asset.world_bounds(parts)
            size = high - low
            triangles = sum(len(obj.data.loop_triangles) if obj.type == 'MESH' else 0 for obj in parts)
            layout.label(text="%d part(s), %.2f x %.2f x %.2f m" % (len(parts), size.x, size.y, size.z), icon='OBJECT_DATA')
            if triangles:
                layout.label(text="%d triangles" % triangles, icon='MESH_DATA')
        else:
            _wrapped(layout, "Import a model (or an archive with it). Any common format works: FBX, OBJ, glTF, DAE, BLEND, P3D...", icon='INFO')

        if kind and kind.draw_model:
            kind.draw_model(layout, context)


class DZOB_PT_dayz_setup(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = CATEGORY
    bl_label = ""
    bl_parent_id = "DZOB_PT_dayz"
    bl_order = 2

    @classmethod
    def poll(cls, context):
        return _fitted(context)

    def draw_header(self, context):
        kind = kinds.get(context)
        label = (kind.setup_label if kind else "") or "Setup"
        self.layout.label(text=label if label[:1].isdigit() else "2. " + label, icon='MODIFIER')

    def draw(self, context):
        layout = self.layout
        kind = kinds.get(context)
        if kind is None or kind.draw_setup is None:
            layout.label(text="This kind is not available yet", icon='TIME')
            return

        if kind.help_text:
            _wrapped(layout, kind.help_text, icon='INFO')

        kind.draw_setup(layout, context)


class DZOB_PT_dayz_check(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = CATEGORY
    bl_label = "3. Check"
    bl_parent_id = "DZOB_PT_dayz"
    bl_order = 3

    @classmethod
    def poll(cls, context):
        return _fitted(context)

    def draw_header(self, context):
        project = context.scene.dzob_project
        if not project.check_done:
            icon = 'RADIOBUT_OFF'
        elif any(line.level == 'ERROR' for line in project.check_lines):
            icon = 'ERROR'
        else:
            icon = 'CHECKMARK'
        self.layout.label(icon=icon)

    def draw(self, context):
        layout = self.layout
        project = context.scene.dzob_project
        kind = kinds.get(context)

        row = layout.row(align=True)
        row.scale_y = 1.2
        row.operator("dzob.fit_check", icon='VIEWZOOM')
        row.operator("dzob.asset_clear_problems", text="", icon='X')

        if kind and kind.draw_check:
            kind.draw_check(layout, context)

        if project.check_done and len(project.check_lines):
            layout.template_list("DZOB_UL_check_lines", "dayz", project, "check_lines", project, "check_index", rows=4)
        elif not project.check_done:
            _wrapped(layout, "Optional: shows what the plugin found in the model and what it will build, before writing anything", icon='INFO')


class DZOB_PT_dayz_game(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = CATEGORY
    bl_label = "4. Into the Game"
    bl_parent_id = "DZOB_PT_dayz"
    bl_order = 4

    @classmethod
    def poll(cls, context):
        return _fitted(context)

    def draw_header(self, context):
        project = context.scene.dzob_project
        built = bool(project.last_build) and os.path.isfile(project.last_build)
        self.layout.label(icon='CHECKMARK' if built else 'EXPORT')

    def draw(self, context):
        layout = self.layout
        project = context.scene.dzob_project
        kind = kinds.get(context)

        col = layout.column()
        col.use_property_split = True
        col.use_property_decorate = False
        col.prop(project, "class_name", text="Class Name", placeholder=project.model_name)
        col.prop(project, "display_name", text="Name in Game")
        col.prop(project, "description", text="Description")

        if kind and kind.draw_game:
            kind.draw_game(layout, context)

        col = layout.column(align=True)
        row = col.row(align=True)
        row.scale_y = 1.5
        if kind and kind.create_operator:
            row.operator(kind.create_operator, text=kind.create_label(context), icon=kind.create_icon)
        else:
            row.enabled = False
            row.label(text="Create is not available for this kind yet")

        if kind and kind.draw_after_create:
            kind.draw_after_create(col, context)

        row = col.row(align=True)
        row.scale_y = 1.3
        row.operator("dzob.fit_build_mod", text="Build Mod", icon='PACKAGE')

        from ..fit import buldozer
        row = col.row(align=True)
        row.scale_y = 1.3
        op = row.operator("dzob.buldozer_view", text="View in Buldozer", icon='HIDE_OFF')
        op.kind = project.kind
        if buldozer.running():
            row.operator("dzob.buldozer_close", text="", icon='X')

        if project.last_message:
            box = layout.box()
            box.label(text="Last result:", icon='INFO')
            _wrapped(box, project.last_message)


class DZOB_PT_dayz_paths(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = CATEGORY
    bl_label = "Paths & Vanilla Library"
    bl_parent_id = "DZOB_PT_dayz"
    bl_options = {'DEFAULT_CLOSED'}
    bl_order = 10

    def draw_header(self, context):
        prefs = get_prefs()
        ok = bool(prefs.project_root) and bool(dayz_tools.tools_dir(prefs))
        self.layout.label(icon='CHECKMARK' if ok else 'ERROR')

    def draw(self, context):
        layout = self.layout
        prefs = get_prefs()
        project = context.scene.dzob_project

        col = layout.column(align=True)
        col.label(text="Project root (P:\\):")
        col.prop(prefs, "project_root", text="")

        tools = dayz_tools.tools_dir(prefs)
        game = dayz_tools.game_dir(prefs)
        box = layout.box()
        row = box.row(align=True)
        row.label(text="DayZ Tools" if tools else "DayZ Tools not found", icon='CHECKMARK' if tools else 'ERROR')
        row.operator("dzob.find_dayz", text="", icon='VIEWZOOM')
        if not tools or prefs.dayz_tools:
            box.prop(prefs, "dayz_tools", text="")
        box.label(text="DayZ" if game else "DayZ not found", icon='CHECKMARK' if game else 'ERROR')
        if not game or prefs.game_dir:
            box.prop(prefs, "game_dir", text="")
        if os.name != "nt":
            box.prop(prefs, "tools_launcher", text="Launcher")

        col = layout.column()
        col.use_property_split = True
        col.use_property_decorate = False
        col.prop(project, "pbo_output", text="PBO Output")
        col.prop(project, "binarize")
        col.prop(project, "sign_key")
        root = prefs.project_root
        if project.binarize and tools and root and not dayz_tools.is_drive_root(prefs, root):
            _wrapped(layout, "The project root is not a drive root (P:\\): AddonBuilder will pack the models unbinarized", icon='ERROR')

        # The vanilla library
        from ..fit import library
        library.load_builders()
        box = layout.box()
        box.label(text="Vanilla library (read from P:\\DZ)", icon='ASSET_MANAGER')
        rows = library.status()
        if not rows:
            box.label(text="No library parts registered", icon='INFO')
        for builder, built, error in rows:
            row = box.row(align=True)
            row.label(text=builder.label, icon='CHECKMARK' if built else ('ERROR' if error else 'RADIOBUT_OFF'))
            op = row.operator("dzob.library_build", text="", icon='FILE_REFRESH')
            op.key = builder.key
            op.force = True
            if error and not built:
                _wrapped(box, error[:200], icon='BLANK1')

        row = box.row(align=True)
        row.scale_y = 1.2
        row.operator("dzob.library_build", text="Build Missing", icon='IMPORT')
        op = row.operator("dzob.library_build", text="Rebuild All", icon='FILE_REFRESH')
        op.force = True


classes = (
    DZOB_PT_dayz,
    DZOB_PT_dayz_model,
    DZOB_PT_dayz_setup,
    DZOB_PT_dayz_check,
    DZOB_PT_dayz_game,
    DZOB_PT_dayz_paths,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)

    print("\t" + "UI: DayZ tab")


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)

    print("\t" + "UI: DayZ tab")
