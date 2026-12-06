# Scene settings of the asset pipeline: what is being made, where it goes, and the last results.
# New in this fork, so the properties use the dzob_ prefix (see CLAUDE.md, Naming).


import bpy

from ..utilities import texset


asset_types = (
    ('ITEM', "Item", "Pick-up item (Inventory_Base): food, tools, loot", 'MESH_CUBE', 0),
    ('CONTAINER', "Container", "Item with cargo space (Container_Base): crates, cases, bags", 'PACKAGE', 1),
    ('CLOTHING', "Clothing", "Wearable item: a worn model and a ground model (Clothing)", 'MOD_CLOTH', 2),
    ('BUILDING', "Building", "Enterable building placed on the map (HouseNoDestruct, Land_ class)", 'HOME', 3),
    ('PROP', "Static Prop", "Static map object (HouseNoDestruct, StaticObj_ class)", 'OBJECT_DATA', 4),
    ('CUSTOM', "Custom", "Only CfgPatches and an empty class of the given parent", 'QUESTION', 5)
)

clothing_slots = (
    ('Body', "Body", "Jackets, shirts, hoodies"),
    ('Legs', "Legs", "Trousers"),
    ('Feet', "Feet", "Boots, shoes"),
    ('Headgear', "Headgear", "Helmets, caps"),
    ('Mask', "Mask", "Masks, balaclavas"),
    ('Eyewear', "Eyewear", "Glasses, goggles"),
    ('Gloves', "Gloves", "Gloves"),
    ('Vest', "Vest", "Vests, plate carriers"),
    ('Back', "Back", "Backpacks"),
    ('Hips', "Hips", "Belts"),
    ('Armband', "Armband", "Armbands")
)

texture_sizes = (
    ('512', "512", ""),
    ('1024', "1024", ""),
    ('2048', "2048", "Vanilla maximum for most assets"),
    ('4096', "4096", "")
)


class DZOB_PG_check_line(bpy.types.PropertyGroup):
    level: bpy.props.EnumProperty(
        items = (
            ('OK', "OK", ""),
            ('INFO', "Info", ""),
            ('WARNING', "Warning", ""),
            ('ERROR', "Error", "")
        ),
        default = 'INFO'
    )
    text: bpy.props.StringProperty()
    object: bpy.props.StringProperty()


kinds = (
    ('ITEM', "Item", "Food, drink, medicine, tools, loot and containers (cases, crates, chests, tents)", 'MESH_CUBE', 0),
    ('WEAPON', "Weapon", "Firearms and melee weapons, fitted to a vanilla weapon", 'MOD_SIMPLEDEFORM', 1),
    ('VEHICLE', "Vehicle", "Cars and motorbikes, fitted to a vanilla vehicle", 'AUTO', 2),
    ('BUILDING', "Building", "Buildings and static objects: collision, Roadway, doors, glass", 'HOME', 3),
    ('CREATURE', "Creature", "Infected and animals, fitted to a vanilla skeleton", 'MONKEY', 4),
    ('CLOTHING', "Clothing", "Wearables fitted to the DayZ body with skin weights", 'MOD_CLOTH', 5),
    ('CUSTOM', "Manual", "Build the LODs yourself, step by step (any model, full control)", 'TOOL_SETTINGS', 6)
)


class DZOB_PG_project(bpy.types.PropertyGroup):
    kind: bpy.props.EnumProperty(
        name = "Kind",
        description = "What you are making. Each kind has its own steps below",
        items = kinds,
        default = 'ITEM'
    )
    source: bpy.props.PointerProperty(
        name = "Model",
        description = "The imported model (any of its parts: parts imported together are used together)",
        type = bpy.types.Object
    )
    asset_type: bpy.props.EnumProperty(
        name = "Asset Type",
        description = "What the model becomes in game. Decides the config class, the LOD checks and the defaults",
        items = asset_types,
        default = 'ITEM'
    )
    mod_name: bpy.props.StringProperty(
        name = "Mod",
        description = "Name of the mod. The packed addon lands in @<Mod>/Addons",
        default = "MyMod"
    )
    model_name: bpy.props.StringProperty(
        name = "Model",
        description = "File name of the model, without extension. Also the default class name",
        default = "my_item"
    )
    addon_path: bpy.props.StringProperty(
        name = "Folder",
        description = ("Folder of the asset relative to the project root (P:\\), eg. MyMod\\items\\can.\n"
                       "It holds the model, config.cpp, model.cfg and data\\ with textures and materials,\n"
                       "and is packed into one PBO with this path as its prefix.\n"
                       "Empty: <Mod>\\<Model>"),
        default = ""
    )
    class_name: bpy.props.StringProperty(
        name = "Class",
        description = "Config class name. Empty: the model name (with Land_/StaticObj_ for buildings and props)",
        default = ""
    )
    display_name: bpy.props.StringProperty(
        name = "Display Name",
        description = "Name shown in the inventory",
        default = ""
    )
    description: bpy.props.StringProperty(
        name = "Description",
        description = "descriptionShort shown in the inventory",
        default = ""
    )
    parent_class: bpy.props.StringProperty(
        name = "Parent",
        description = "Vanilla class to inherit from. Empty: the default of the asset type",
        default = ""
    )
    required_addons: bpy.props.StringProperty(
        name = "Required Addons",
        description = "Comma separated requiredAddons[]. The asset type adds what it needs",
        default = "DZ_Data"
    )
    weight: bpy.props.IntProperty(
        name = "Weight",
        description = "Weight in grams",
        default = 250,
        min = 0
    )
    item_size: bpy.props.IntVectorProperty(
        name = "Item Size",
        description = "Inventory slots taken (width, height)",
        size = 2,
        default = (1, 1),
        min = 1,
        max = 10
    )
    cargo_size: bpy.props.IntVectorProperty(
        name = "Cargo Size",
        description = "Inventory space inside (width, height)",
        size = 2,
        default = (0, 0),
        min = 0,
        max = 10
    )
    clothing_slot: bpy.props.EnumProperty(
        name = "Slot",
        description = "Inventory slot the clothing is worn in",
        items = clothing_slots,
        default = 'Body'
    )
    hitpoints: bpy.props.FloatProperty(
        name = "Hitpoints",
        description = "Health of the item",
        default = 100,
        min = 1
    )
    hidden_selections: bpy.props.StringProperty(
        name = "Hidden Selections",
        description = "Comma separated hiddenSelections[] for retextures (eg. camo). Empty: none",
        default = ""
    )
    damage_materials: bpy.props.BoolProperty(
        name = "Damage Materials",
        description = "Write _damage and _destruct materials and the healthLevels that switch to them",
        default = True
    )
    texture_size: bpy.props.EnumProperty(
        name = "Max Size",
        description = "Largest texture side. Textures are scaled to a power of two up to this",
        items = texture_sizes,
        default = '2048'
    )
    default_surface: bpy.props.EnumProperty(
        name = "Default Surface",
        description = "Surface used for materials whose name and maps do not tell what they are",
        items = texset.SURFACE_ITEMS,
        default = 'AUTO'
    )
    convert_paa: bpy.props.BoolProperty(
        name = "Convert to PAA",
        description = "Convert the textures with ImageToPAA from DayZ Tools. Off: only the PNG sources are written",
        default = True
    )
    binarize: bpy.props.BoolProperty(
        name = "Binarize",
        description = "Binarize models and configs while packing (off: pack the files as they are)",
        default = True
    )
    sign_key: bpy.props.StringProperty(
        name = "Sign Key",
        description = "Private key (.biprivatekey) to sign the PBO with. Empty: unsigned",
        subtype = 'FILE_PATH'
    )
    pbo_output: bpy.props.StringProperty(
        name = "Output",
        description = "Folder the @<Mod> folder is created in. Empty: the DayZ game folder, or the project root without one",
        subtype = 'DIR_PATH'
    )
    collection: bpy.props.PointerProperty(
        name = "LODs",
        description = ("Collection holding the LODs of the model (searched with its children).\n"
                       "Empty: every LOD object of the scene. Keep one asset per scene, or set this"),
        type = bpy.types.Collection
    )
    ground_collection: bpy.props.PointerProperty(
        name = "Ground LODs",
        description = ("Clothing only: collection with the LODs of the model lying on the ground (<model>_g.p3d).\n"
                       "Every other LOD makes the worn model"),
        type = bpy.types.Collection
    )
    fix_normals: bpy.props.BoolProperty(
        name = "Fix Normals",
        description = "Point the faces of closed parts outward when making the visual LOD (open surfaces keep their direction)",
        default = True
    )
    write_configs: bpy.props.BoolProperty(
        name = "Write Configs",
        description = "Write config.cpp and model.cfg on export. Off: keep the files you edited by hand",
        default = True
    )
    # Results
    check_lines: bpy.props.CollectionProperty(type=DZOB_PG_check_line)
    check_index: bpy.props.IntProperty()
    check_done: bpy.props.BoolProperty()
    last_build: bpy.props.StringProperty()
    last_message: bpy.props.StringProperty()


classes = (
    DZOB_PG_check_line,
    DZOB_PG_project
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)

    bpy.types.Scene.dzob_project = bpy.props.PointerProperty(type=DZOB_PG_project)
    bpy.types.Material.dzob_surface = bpy.props.EnumProperty(
        name = "Surface",
        description = "Kind of surface the material is. Decides the specular, gloss and damage textures",
        items = texset.SURFACE_ITEMS,
        default = 'AUTO'
    )

    print("\t" + "Properties: project")


def unregister():
    del bpy.types.Material.dzob_surface
    del bpy.types.Scene.dzob_project

    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)

    print("\t" + "Properties: project")
