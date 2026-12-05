# config.cpp and model.cfg text for one asset of the pipeline.
#
# Input is a plain AssetSpec, not Blender data, so the output can be tested without Blender. The
# layout follows the vanilla configs: tabs, one entry per line, arrays on one line.
#
# The asset types and their vanilla parents are those of props/project.py. Generated configs are a
# starting point that loads in game; anything type specific beyond it (door animations, weapon
# config) is for the user to add.


import re


DEFAULT_PARENTS = {
    'ITEM': "Inventory_Base",
    'CONTAINER': "Container_Base",
    'CLOTHING': "Clothing",
    'BUILDING': "HouseNoDestruct",
    'PROP': "HouseNoDestruct",
    'CUSTOM': "Inventory_Base",
}

CLASS_PREFIXES = {
    'BUILDING': "Land_",
    'PROP': "StaticObj_",
}

TYPE_ADDONS = {
    'ITEM': ("DZ_Data", "DZ_Gear_Tools"),
    'CONTAINER': ("DZ_Data", "DZ_Gear_Containers"),
    'CLOTHING': ("DZ_Data", "DZ_Characters"),
    'BUILDING': ("DZ_Data", "DZ_Structures"),
    'PROP': ("DZ_Data", "DZ_Structures"),
    'CUSTOM': ("DZ_Data",),
}

IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class AssetSpec():
    def __init__(self, **kwargs):
        self.asset_type = 'ITEM'
        self.mod_name = "MyMod"
        self.model_name = "my_item"
        self.addon_path = ""
        self.class_name = ""
        self.display_name = ""
        self.description = ""
        self.parent_class = ""
        self.required_addons = "DZ_Data"
        self.weight = 250
        self.item_size = (1, 1)
        self.cargo_size = (0, 0)
        self.clothing_slot = "Body"
        self.hitpoints = 100.0
        self.hidden_selections = ""
        self.hidden_textures = []  # texture per hidden selection, in order
        self.hidden_materials = []
        self.rvmats = []  # own materials, for healthLevels
        self.health_levels = ""
        self.sections = []  # model.cfg sections (named selections of the visual LODs)
        # From the Animations & Config panel of the Object Builder tab (Scene.dzob_tools)
        self.animations = []  # dicts, see animation_dict()
        self.skeleton_name = ""  # CfgSkeletons class of the animated selections. Empty: <model>_skeleton
        self.extra_sections = []  # sections added by hand on top of the found ones
        self.door_sound = 'SMALL_METAL'  # sound set of the generated Doors class
        self.__dict__.update(kwargs)

    @classmethod
    def from_project(cls, project, **kwargs):
        spec = cls()
        for name in ("asset_type", "mod_name", "model_name", "addon_path", "class_name", "display_name",
                     "description", "parent_class", "required_addons", "weight", "clothing_slot",
                     "hitpoints", "hidden_selections"):
            setattr(spec, name, getattr(project, name))

        spec.item_size = tuple(project.item_size)
        spec.cargo_size = tuple(project.cargo_size)
        spec.__dict__.update(tools_fields(getattr(getattr(project, "id_data", None), "dzob_tools", None)))
        spec.__dict__.update(kwargs)
        return spec


ANIMATION_DEFAULTS = {
    "name": "Door1", "type": "rotation", "selection": "door1", "source": "door1", "axis": "door1_axis",
    "memory": True, "min_value": 0.0, "max_value": 1.0, "angle0": 0.0, "angle1": 1.5707963,
    "offset0": 0.0, "offset1": 1.0, "hide_value": 0.5,
}


def animation_dict(item):
    """One model.cfg animation as a plain dict, from a Scene.dzob_tools.animations item or a dict."""

    out = dict(ANIMATION_DEFAULTS)
    for key in out:
        source_key = "anim_type" if key == "type" else key
        value = item.get(key, item.get(source_key)) if isinstance(item, dict) else getattr(item, source_key, None)
        if value is not None:
            out[key] = value

    return out


def tools_fields(tools):
    """AssetSpec fields from the Animations & Config panel (Scene.dzob_tools); {} when it is not set up.

    Only what the user filled in is returned, so a scene that never used the panel exports as before."""

    if tools is None:
        return {}

    out = {}
    animations = [animation_dict(item) for item in getattr(tools, "animations", ())]
    if animations:
        out["animations"] = animations
    if (getattr(tools, "skeleton_name", "") or "").strip():
        out["skeleton_name"] = tools.skeleton_name.strip()
    if csv(getattr(tools, "sections", "")):
        out["extra_sections"] = csv(tools.sections)
    if csv(getattr(tools, "hidden_textures", "")):
        out["hidden_textures"] = csv(tools.hidden_textures)
    if csv(getattr(tools, "hidden_materials", "")):
        out["hidden_materials"] = csv(tools.hidden_materials)
    if getattr(tools, "door_sound", ""):
        out["door_sound"] = tools.door_sound

    return out


def csv(text):
    return [value.strip() for value in (text or "").split(",") if value.strip()]


def clean(text):
    return (text or "").replace('"', "'").replace("\n", " ")


def string_array(values):
    return "{%s}" % ",".join('"%s"' % clean(value) for value in values)


def addon_path(spec):
    path = (spec.addon_path or "").strip().strip("\\/").replace("/", "\\")
    if path:
        return path

    return "%s\\%s" % (spec.mod_name.strip() or "MyMod", spec.model_name.strip() or "my_item")


def patch_name(spec):
    """CfgPatches class: the addon path with separators as underscores (unique per folder)."""

    return re.sub(r"[^A-Za-z0-9_]", "_", addon_path(spec))


def class_name(spec):
    name = (spec.class_name or "").strip() or (spec.model_name or "").strip() or "my_item"
    prefix = CLASS_PREFIXES.get(spec.asset_type, "")
    if prefix and not name.lower().startswith(prefix.lower()):
        name = prefix + name

    return name


def parent_class(spec):
    return (spec.parent_class or "").strip() or DEFAULT_PARENTS.get(spec.asset_type, "Inventory_Base")


def model_path(spec, suffix=""):
    return "%s\\%s%s.p3d" % (addon_path(spec), spec.model_name.strip() or "my_item", suffix)


def required_addons(spec):
    out = []
    for name in csv(spec.required_addons) + list(TYPE_ADDONS.get(spec.asset_type, ())):
        if name not in out:
            out.append(name)

    return out


def validate(spec):
    """Problems that would make the config fail to load. Returns messages."""

    problems = []
    if not IDENTIFIER.match(class_name(spec)):
        problems.append("Class name \"%s\" is not a valid identifier (letters, digits, underscores)" % class_name(spec))
    if not IDENTIFIER.match(parent_class(spec)):
        problems.append("Parent class \"%s\" is not a valid identifier" % parent_class(spec))
    if not (spec.model_name or "").strip():
        problems.append("The model has no name")
    if re.search(r"[^\x20-\x7e]", addon_path(spec)):
        problems.append("The folder \"%s\" has characters that are not plain ASCII" % addon_path(spec))

    return problems


def config_cpp(spec):
    name = class_name(spec)
    parent = parent_class(spec)
    typ = spec.asset_type
    is_item = typ in ('ITEM', 'CONTAINER', 'CLOTHING', 'CUSTOM')

    out = [
        "class CfgPatches",
        "{",
        "\tclass %s" % patch_name(spec),
        "\t{",
        "\t\tunits[] = %s;" % string_array([] if typ == 'CUSTOM' else [name]),
        "\t\tweapons[] = {};",
        "\t\trequiredVersion = 0.1;",
        "\t\trequiredAddons[] = %s;" % string_array(required_addons(spec)),
        "\t};",
        "};",
        "class CfgVehicles",
        "{",
        "\tclass %s;" % parent,
        "\tclass %s: %s" % (name, parent),
        "\t{",
        "\t\tscope = %d;" % (2 if is_item else 1),
    ]

    if spec.display_name or is_item:
        out.append('\t\tdisplayName = "%s";' % clean(spec.display_name or spec.model_name))
    if spec.description:
        out.append('\t\tdescriptionShort = "%s";' % clean(spec.description))

    out.append('\t\tmodel = "%s";' % model_path(spec, "_g" if typ == 'CLOTHING' else ""))

    if is_item:
        out.append("\t\tweight = %d;" % spec.weight)
        out.append("\t\titemSize[] = {%d,%d};" % tuple(spec.item_size))

    if typ == 'CONTAINER' or (typ == 'CLOTHING' and any(spec.cargo_size)):
        out.append("\t\titemsCargoSize[] = {%d,%d};" % tuple(spec.cargo_size))

    if typ == 'CLOTHING':
        out.append('\t\tinventorySlot[] = {"%s"};' % clean(spec.clothing_slot))
        out.append('\t\tsimulation = "clothing";')
        out.append('\t\titemInfo[] = {"Clothing","%s"};' % clean(spec.clothing_slot))

    hidden = csv(spec.hidden_selections)
    if hidden:
        out.append("\t\thiddenSelections[] = %s;" % string_array(hidden))
        if spec.hidden_textures:
            out.append("\t\thiddenSelectionsTextures[] = %s;" % string_array(spec.hidden_textures[:len(hidden)]))
        if spec.hidden_materials:
            out.append("\t\thiddenSelectionsMaterials[] = %s;" % string_array(spec.hidden_materials[:len(hidden)]))

    if typ == 'CLOTHING':
        worn = model_path(spec)
        out += [
            "\t\tclass ClothingTypes",
            "\t\t{",
            '\t\t\tmale = "%s";' % worn,
            '\t\t\tfemale = "%s";' % worn,
            "\t\t};",
        ]

    out += _doors(spec)

    if is_item:
        out += [
            "\t\tclass DamageSystem",
            "\t\t{",
            "\t\t\tclass GlobalHealth",
            "\t\t\t{",
            "\t\t\t\tclass Health",
            "\t\t\t\t{",
            "\t\t\t\t\thitpoints = %g;" % spec.hitpoints,
        ]
        if spec.health_levels:
            out.append("\t\t\t\t\thealthLevels[] = {%s};" % spec.health_levels)
        out += [
            "\t\t\t\t};",
            "\t\t\t};",
            "\t\t};",
        ]

    out += [
        "\t};",
        "};",
    ]

    return "\n".join(out) + "\n"


# Sound sets of the generated Doors class (prefixes of the vanilla CfgSoundShaders)
DOOR_SOUNDS = {
    'SMALL_METAL': "doorMetalSmall",
    'BIG_METAL': "doorMetalTwinBig",
}


def door_animations(spec):
    """Rotation animations of a building, one per door source (double doors share a source)."""

    if spec.asset_type not in ('BUILDING', 'PROP'):
        return {}

    by_source = {}
    for animation in spec.animations or ():
        animation = animation_dict(animation)
        if animation["type"] == 'rotation':
            by_source.setdefault(animation["source"] or animation["selection"], animation)

    return by_source


def _doors(spec):
    """class Doors and the DamageSystem with one indestructible zone per door (DMT's door wizard)."""

    by_source = door_animations(spec)
    if not by_source:
        return []

    prefix = DOOR_SOUNDS.get(spec.door_sound, DOOR_SOUNDS['SMALL_METAL'])
    out = ["\t\tclass Doors", "\t\t{"]
    for source, animation in by_source.items():
        out += [
            "\t\t\tclass %s" % source,
            "\t\t\t{",
            '\t\t\t\tdisplayName = "%s";' % clean(source),
            '\t\t\t\tcomponent = "%s";' % clean(source),
            '\t\t\t\tsoundPos = "%s_action";' % clean(animation["selection"]),
            "\t\t\t\tanimPeriod = 1;",
            "\t\t\t\tinitPhase = 0;",
            "\t\t\t\tinitOpened = 0;",
            '\t\t\t\tsoundOpen = "%sOpen";' % prefix,
            '\t\t\t\tsoundClose = "%sClose";' % prefix,
            '\t\t\t\tsoundLocked = "%sRattle";' % prefix,
            '\t\t\t\tsoundOpenABit = "%sOpenABit";' % prefix,
            "\t\t\t};",
        ]
    out.append("\t\t};")

    def armor(indent, health):
        lines = []
        for kind in ("Projectile", "Melee"):
            lines += [
                indent + "class %s" % kind,
                indent + "{",
                indent + "\tclass Health { damage = %g; };" % health[kind],
                indent + "\tclass Blood { damage = 0; };",
                indent + "\tclass Shock { damage = 0; };",
                indent + "};",
            ]
        return lines

    out += [
        "\t\tclass DamageSystem",
        "\t\t{",
        "\t\t\tclass GlobalHealth",
        "\t\t\t{",
        "\t\t\t\tclass Health { hitpoints = 1000; };",
        "\t\t\t};",
        "\t\t\tclass GlobalArmor",
        "\t\t\t{",
    ]
    out += armor("\t\t\t\t", {"Projectile": 0, "Melee": 0})
    out += [
        "\t\t\t};",
        "\t\t\tclass DamageZones",
        "\t\t\t{",
    ]
    for source in by_source:
        out += [
            "\t\t\t\tclass %s" % source,
            "\t\t\t\t{",
            "\t\t\t\t\tclass Health",
            "\t\t\t\t\t{",
            "\t\t\t\t\t\thitpoints = 1000;",
            "\t\t\t\t\t\ttransferToGlobalCoef = 0;",
            "\t\t\t\t\t};",
            '\t\t\t\t\tcomponentNames[] = {"%s"};' % clean(source),
            "\t\t\t\t\tfatalInjuryCoef = -1;",
            "\t\t\t\t\tclass ArmorType",
            "\t\t\t\t\t{",
        ]
        out += armor("\t\t\t\t\t\t", {"Projectile": 2, "Melee": 2.5})
        out += [
            "\t\t\t\t\t};",
            "\t\t\t\t};",
        ]
    out += [
        "\t\t\t};",
        "\t\t};",
    ]

    return out


def _list_block(indent, name, values):
    out = ["%s%s[] =" % (indent, name), "%s{" % indent]
    for i, value in enumerate(values):
        out.append('%s\t"%s"%s' % (indent, clean(value), "," if i < len(values) - 1 else ""))
    out.append("%s};" % indent)
    return out


def model_cfg(spec, clothing_skeleton=()):
    """model.cfg: the clothing skeleton for clothing, otherwise a plain model with its sections.

    clothing_skeleton: (bone, parent) pairs of DayzTemporarySkeleton (utilities.data)."""

    model = spec.model_name.strip() or "my_item"
    sections = sorted(set(spec.sections) | set(csv(spec.hidden_selections)) | set(spec.extra_sections or ()))
    animations = [] if spec.asset_type == 'CLOTHING' else [animation_dict(item) for item in spec.animations or ()]

    out = [
        "class CfgSkeletons",
        "{",
        "\tclass Default",
        "\t{",
        "\t\tisDiscrete = 1;",
        '\t\tskeletonInherit = "";',
        "\t\tskeletonBones[] = {};",
        "\t};",
    ]

    skeleton = ""
    bones = [(bone.lower(), parent.lower()) for bone, parent in clothing_skeleton]
    if spec.asset_type == 'CLOTHING' and bones:
        skeleton = "DayzTemporarySkeleton"
        out += [
            "\tclass %s: Default" % skeleton,
            "\t{",
            "\t\tisDiscrete = 0;",
            '\t\tskeletonInherit = "";',
            "\t\tskeletonBones[] =",
            "\t\t{",
        ]
        for i, (bone, parent) in enumerate(bones):
            out.append('\t\t\t"%s","%s"%s' % (bone, parent, "," if i < len(bones) - 1 else ""))
        out += ["\t\t};", "\t};"]

    # Each animated selection is a bone of the model's own skeleton
    bones_animated = []
    for animation in animations:
        if animation["selection"] and animation["selection"] not in bones_animated:
            bones_animated.append(animation["selection"])
    if bones_animated:
        skeleton = (spec.skeleton_name or "").strip() or model + "_skeleton"
        out += [
            "\tclass %s: Default" % skeleton,
            "\t{",
            '\t\tskeletonInherit = "Default";',
            "\t\tskeletonBones[] =",
            "\t\t{",
        ]
        for i, bone in enumerate(bones_animated):
            out.append('\t\t\t"%s",""%s' % (clean(bone), "," if i < len(bones_animated) - 1 else ""))
        out += ["\t\t};", "\t};"]

    out += [
        "};",
        "class CfgModels",
        "{",
        "\tclass Default",
        "\t{",
        '\t\tsectionsInherit = "";',
        "\t\tsections[] = {};",
        '\t\tskeletonName = "";',
        "\t};",
    ]

    models = [(model, skeleton)]
    if spec.asset_type == 'CLOTHING':
        models.append((model + "_g", ""))

    for name, skel in models:
        out += ["\tclass %s: Default" % name, "\t{"]
        if skel:
            out.append('\t\tskeletonName = "%s";' % skel)
        if sections:
            out += _list_block("\t\t", "sections", sections)
        if name == model and animations:
            out += _animations_block(animations)
        out.append("\t};")

    out.append("};")
    return "\n".join(out) + "\n"


def _animations_block(animations):
    out = ["\t\tclass Animations", "\t\t{"]
    for animation in animations:
        typ = animation["type"]
        out += [
            "\t\t\tclass %s" % re.sub(r"[^A-Za-z0-9_]", "_", animation["name"] or "Anim"),
            "\t\t\t{",
            '\t\t\t\ttype = "%s";' % clean(typ),
            '\t\t\t\tselection = "%s";' % clean(animation["selection"]),
            '\t\t\t\tsource = "%s";' % clean(animation["source"]),
        ]
        if typ in ('rotation', 'translation'):
            out += [
                '\t\t\t\taxis = "%s";' % clean(animation["axis"]),
                "\t\t\t\tmemory = %d;" % (1 if animation["memory"] else 0),
                "\t\t\t\tminValue = %g;" % animation["min_value"],
                "\t\t\t\tmaxValue = %g;" % animation["max_value"],
            ]
            if typ == 'rotation':
                out += [
                    "\t\t\t\tangle0 = %g;" % animation["angle0"],
                    "\t\t\t\tangle1 = %g;" % animation["angle1"],
                ]
            else:
                out += [
                    "\t\t\t\toffset0 = %g;" % animation["offset0"],
                    "\t\t\t\toffset1 = %g;" % animation["offset1"],
                ]
        elif typ == 'hide':
            out += [
                "\t\t\t\tminValue = %g;" % animation["min_value"],
                "\t\t\t\tmaxValue = %g;" % animation["max_value"],
                "\t\t\t\thideValue = %g;" % animation["hide_value"],
            ]
        out.append("\t\t\t};")
    out.append("\t\t};")
    return out
