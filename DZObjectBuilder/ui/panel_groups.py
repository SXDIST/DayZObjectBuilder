# Groups of the DayZ tab below the guided asset steps. Every editing tool of the add-on sits in one of
# them as a sub-panel, so the tab reads top to bottom:
#
#   DayZ Asset             the guided path (panel_dayz.py)
#   LODs & Collision       one panel (tool_collision.py): what the model is, the LODs to make
#   Model Data             Selections & Memory, Proxies, Vertex Mass, Hit Point Cloud, Validation
#   Materials              Templates, Colors, Texture Auto-Search, Favorites (tool_materials.py)
#   Rigging & Animation    Rigging, Item Grip, Animations & Config
#   Scene & Names          Asset Collections, Outliner, Renaming
#   Paths & Vanilla Library (panel_dayz.py)
#
# The groups are registered before the tool modules, whose panels name them in bl_parent_id.


import bpy


CATEGORY = "DayZ"


class _Group():
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = CATEGORY
    bl_options = {'DEFAULT_CLOSED'}
    icon = 'NONE'

    def draw_header(self, context):
        self.layout.label(icon=self.icon)

    def draw(self, context):
        pass


class DZOB_PT_group_model(_Group, bpy.types.Panel):
    """Named selections and memory points, proxies, mass, hit points and model checks"""

    bl_label = "Model Data"
    bl_order = 20
    icon = 'GROUP_VERTEX'


class DZOB_PT_group_rigging(_Group, bpy.types.Panel):
    """Skin weights and skeletons, the item grip, model.cfg animations and config.cpp"""

    bl_label = "Rigging & Animation"
    bl_order = 40
    icon = 'ARMATURE_DATA'


class DZOB_PT_group_scene(_Group, bpy.types.Panel):
    """Collections of the assets in the scene, the LOD outliner, and renaming of paths and groups"""

    bl_label = "Scene & Names"
    bl_order = 50
    icon = 'OUTLINER'


classes = (
    DZOB_PT_group_model,
    DZOB_PT_group_rigging,
    DZOB_PT_group_scene,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)

    print("\t" + "UI: DayZ tab groups")


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)

    print("\t" + "UI: DayZ tab groups")
