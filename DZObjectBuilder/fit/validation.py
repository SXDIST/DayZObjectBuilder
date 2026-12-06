# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""DayZ model rules over a whole set of LODs ("Check DayZ model" of DMT).

The rules read the DZOB LOD markers (a3ob_properties_object) through fit.host, so they work on any
model of the add-on, imported or built. They return (level, text, object name) tuples with the
levels of utilities.asset.Report ('OK', 'WARNING', 'ERROR'), so the results go into the same lists
as the other checks of the add-on.

    generic_rules     what every model needs (DMT's general part: LOD set, Geometry mass,
                      components, closed Geometry, duplicate LODs, n-gons)
    animation_rules   axes of the model.cfg animations in Memory
    building_rules    class=house, door selections in Geometry / View / Fire, ladder points
    weapon_rules, infected_rules, animal_rules   the type specific templates

utilities.asset.check_model already covers the generic part for the asset pipeline; the Object
Builder tab runs it and adds the rest from here (include_generic=False).
"""

import re


PROFILES = ('GENERIC', 'BUILDING', 'WEAPON', 'INFECTED', 'ANIMAL')

WEAPON_REQUIRED_LOD_TYPES = ('GEOMETRY', 'MEMORY', 'VIEW_GEOMETRY', 'FIRE_GEOMETRY')

WEAPON_MEMORY = ('usti hlavne', 'konec hlavne', 'bolt_axis', 'trigger_axis', 'eye', 'boundingbox_min',
                 'boundingbox_max', 'invview', 'magazine')
INFECTED_MEMORY = ('aimpoint', 'aiming_axis', 'head_axis', 'camera', 'pilot', 'pelvis', 'head', 'neck',
                   'leftfoot', 'rightfoot')
ANIMAL_MEMORY = ('aimpoint', 'camera', 'head', 'pilot', 'spine2')

COMPONENT = re.compile(r"(?i)^component\d+$")


def missing_weapon_lod_types(lod_types):
    """Missing required weapon LODs, in export order."""

    present = {str(lod_type).upper() for lod_type in lod_types}
    return [lod_type for lod_type in WEAPON_REQUIRED_LOD_TYPES if lod_type not in present]


def proxy_selection_names(selections):
    """Names of the proxy:<path> selections among vertex groups (or anything with a name)."""

    return [item.name for item in selections if str(getattr(item, "name", "")).lower().startswith("proxy:")]


def ladder_memory_names(index):
    base = "ladder%d" % index
    return [base + "_bottom_front", base + "_middle_left", base + "_middle_right", base + "_top_front",
            base + "_top_left", base + "_top_right", base, base + "_dir", base + "_con", base + "_con_dir"]


def _group(obj, name):
    """Vertex group by name, case insensitive like the engine's selection lookup."""

    if obj is None:
        return None

    group = obj.vertex_groups.get(name)
    if group is not None:
        return group

    lowered = name.lower()
    return next((item for item in obj.vertex_groups if item.name.lower() == lowered), None)


def group_point_count(obj, name):
    group = _group(obj, name)
    if group is None:
        return 0

    index = group.index
    return sum(1 for vertex in obj.data.vertices if any(item.group == index and item.weight > 0 for item in vertex.groups))


def _named_property(obj, key):
    for item in obj.a3ob_properties_object.properties:
        if item.name.lower() == key:
            return item.value.lower()

    return None


def _components(obj):
    return [group.name for group in obj.vertex_groups if COMPONENT.match(group.name)]


def _mass(obj):
    layer = obj.data.attributes.get("a3ob_mass")
    if layer is None or layer.domain != 'POINT':
        return 0.0

    return float(sum(item.value for item in layer.data))


def boundary_edge_count(obj):
    """Edges that do not join exactly two faces (open or non-manifold mesh)."""

    counts = {}
    for polygon in obj.data.polygons:
        for key in polygon.edge_keys:
            counts[key] = counts.get(key, 0) + 1

    used = sum(1 for value in counts.values() if value != 2)
    loose = len(obj.data.edges) - len(counts)
    return used + max(0, loose)


class Rules():
    def __init__(self, lods):
        from . import host

        self.lods = list(lods)
        self.lines = []
        self.types = {obj: host.lod_type_of(obj) for obj in self.lods}

    def of(self, lod_type):
        return [obj for obj in self.lods if self.types[obj] == lod_type]

    def first(self, lod_type):
        found = self.of(lod_type)
        return found[0] if found else None

    def ok(self, text, obj=None):
        self.lines.append(('OK', text, obj.name if obj else ""))

    def warning(self, text, obj=None):
        self.lines.append(('WARNING', text, obj.name if obj else ""))

    def error(self, text, obj=None):
        self.lines.append(('ERROR', text, obj.name if obj else ""))

    def check(self, condition, text, obj=None, level='ERROR'):
        if condition:
            self.ok(text, obj)
        elif level == 'WARNING':
            self.warning(text, obj)
        else:
            self.error(text, obj)


# ------------------------------------------------------------------------------------------ rules

def generic_rules(rules, edge_count=boundary_edge_count):
    from . import host

    resolutions = rules.of('RESOLUTION')
    geometry = rules.first('GEOMETRY')
    memory = rules.first('MEMORY')

    rules.check(resolutions, "Resolution LOD exists")
    rules.check(len(resolutions) >= 2, "Resolution LODs: %d (2 or more recommended)" % len(resolutions), level='WARNING')
    if geometry:
        rules.ok("Geometry exists", geometry)
        rules.check(_mass(geometry) > 0, "Geometry has mass", geometry)
        components = _components(geometry)
        rules.check(components, "Geometry components: %d" % len(components), geometry)
        boundary = edge_count(geometry)
        rules.check(not boundary, "Geometry is closed (%d open edges)" % boundary, geometry)
    else:
        rules.error("Geometry is missing")

    rules.check(memory, "Memory LOD exists", memory, level='WARNING')
    for lod_type in ('VIEW_GEOMETRY', 'FIRE_GEOMETRY'):
        rules.check(rules.of(lod_type), lod_type.replace('_', ' ').title() + " exists", level='WARNING')

    seen = {}
    for obj in rules.lods:
        key = (rules.types[obj], round(float(host.lod_resolution(obj)), 6))
        if key in seen:
            rules.error("Duplicate LOD: %s and %s" % (obj.name, seen[key].name), obj)
        else:
            seen[key] = obj

    for obj in rules.lods:
        if any(len(polygon.vertices) > 4 for polygon in obj.data.polygons):
            rules.error("%s: n-gon with more than 4 vertices" % obj.name, obj)


def animation_rules(rules, animations):
    """Every rotation / translation axis taken from Memory has exactly two points there."""

    memory = rules.first('MEMORY')
    for animation in animations:
        if animation["type"] not in ('rotation', 'translation') or not animation.get("memory", True):
            continue

        if memory is None:
            rules.error("Animation %s: no Memory LOD for its axis %s" % (animation["name"], animation["axis"]))
            continue

        count = group_point_count(memory, animation["axis"])
        rules.check(count == 2, "Axis %s has exactly 2 points (found %d)" % (animation["axis"], count), memory)


def building_rules(rules, animations, ladders=0):
    geometry = rules.first('GEOMETRY')
    view = rules.first('VIEW_GEOMETRY')
    fire = rules.first('FIRE_GEOMETRY')
    memory = rules.first('MEMORY')

    if geometry:
        rules.check(_named_property(geometry, "class") == "house", "Geometry has the named property class=house", geometry)

    for animation in animations:
        if animation["type"] != 'rotation':
            continue

        source = animation["source"] or animation["selection"]
        for obj, label, name in ((geometry, "Geometry", animation["selection"]), (view, "View Geometry", source), (fire, "Fire Geometry", source)):
            rules.check(obj is not None and _group(obj, name) is not None, "%s: selection %s" % (label, name), obj)

    for index in range(1, ladders + 1):
        base = "ladder%d" % index
        rules.check(view is not None and _group(view, base) is not None, "View Geometry: selection %s" % base, view)
        if memory:
            for name in ladder_memory_names(index):
                rules.check(_group(memory, name) is not None, "Memory: %s" % name, memory)
        else:
            rules.error("Ladder %d needs a Memory LOD with its points" % index)


def weapon_rules(rules):
    geometry = rules.first('GEOMETRY')
    memory = rules.first('MEMORY')

    missing = missing_weapon_lod_types(rules.types.values())
    if missing:
        rules.error("Weapon LODs missing: " + ", ".join(name.replace('_', ' ').title() for name in missing))
    else:
        rules.ok("Weapon LODs: Geometry, Memory, View Geometry, Fire Geometry")

    if geometry:
        rules.check(_group(geometry, "component01") is not None, "Weapon Geometry: Component01", geometry)
    if memory:
        for name in WEAPON_MEMORY:
            rules.check(_group(memory, name) is not None, "Weapon Memory: %s" % name, memory, level='WARNING')
        rules.check(not proxy_selection_names(memory.vertex_groups), "Weapon Memory: no proxy selections (they are ignored there)", memory, level='WARNING')

    for lod_type, label in (('VIEW_GEOMETRY', "View Geometry"), ('FIRE_GEOMETRY', "Fire Geometry")):
        obj = rules.first(lod_type)
        if obj:
            components = _components(obj)
            rules.check(components, "Weapon %s: ComponentXX (%d)" % (label, len(components)), obj)


def infected_rules(rules):
    geometry = rules.first('GEOMETRY')
    memory = rules.first('MEMORY')

    if geometry:
        rules.check(_named_property(geometry, "class") == "man", "Infected Geometry has the named property class=man", geometry)
        rules.check(_group(geometry, "1a") is not None, "Infected Geometry has the humanoid selections (1a ...)", geometry, level='WARNING')
    if memory:
        for name in INFECTED_MEMORY:
            rules.check(_group(memory, name) is not None, "Infected Memory: %s" % name, memory)

    for lod_type, label in (('VIEW_GEOMETRY', "View Geometry"), ('FIRE_GEOMETRY', "Fire Geometry")):
        obj = rules.first(lod_type)
        if obj:
            rules.check(_group(obj, "component01") is not None, "Infected %s: ComponentXX" % label, obj)
            rules.check(_group(obj, "dmgzone_spine") is not None, "Infected %s: dmgzone_spine" % label, obj, level='WARNING')


def animal_rules(rules):
    geometry = rules.first('GEOMETRY')
    memory = rules.first('MEMORY')

    if geometry:
        rules.check(_group(geometry, "component01") is not None, "Animal Geometry: Component01", geometry)
        rules.check(_group(geometry, "1a") is not None and _group(geometry, "34a") is not None, "Animal Geometry: selections 1a to 34a", geometry, level='WARNING')
    if memory:
        for name in ANIMAL_MEMORY:
            rules.check(_group(memory, name) is not None, "Animal Memory: %s" % name, memory)


def model_rules(lods, profile='GENERIC', animations=(), ladders=0, include_generic=True, edge_count=boundary_edge_count):
    """All rules of a profile over a set of LOD objects. Returns [(level, text, object name)].

    animations: dicts of utilities.configgen.animation_dict (or Scene.dzob_tools.animations items)."""

    from ..utilities import configgen

    rules = Rules(lods)
    animations = [configgen.animation_dict(item) for item in animations]

    if include_generic:
        generic_rules(rules, edge_count)

    animation_rules(rules, animations)

    if profile == 'BUILDING':
        building_rules(rules, animations, ladders)
    elif profile == 'WEAPON':
        weapon_rules(rules)
    elif profile == 'INFECTED':
        infected_rules(rules)
    elif profile == 'ANIMAL':
        animal_rules(rules)

    return rules.lines


def validate_model(scene, boundary_edge_count=boundary_edge_count, profile=None):
    """DMT's entry point: the rules over every LOD of the scene, as report lines ("OK: ...").

    The profile and animations come from Scene.dzob_tools when it is registered."""

    from . import host

    tools = getattr(scene, "dzob_tools", None)
    if profile is None:
        profile = getattr(tools, "check_profile", 'GENERIC') if tools else 'GENERIC'
        if profile == 'AUTO':
            profile = auto_profile(scene)

    lods = [obj for obj in scene.objects if host.is_lod(obj) and not obj.a3ob_properties_object_proxy.is_a3_proxy]
    lines = model_rules(lods, profile, tools.animations if tools else (), tools.ladders if tools else 0, True, boundary_edge_count)
    return ["%s: %s" % (level, text) for level, text, _obj in lines]


def auto_profile(scene):
    """Rules profile from what the DayZ tab says the model is."""

    project = getattr(scene, "dzob_project", None)
    if project is None:
        return 'GENERIC'

    if project.kind == 'WEAPON':
        return 'WEAPON'
    if project.kind == 'BUILDING' or project.asset_type in ('BUILDING', 'PROP'):
        return 'BUILDING'

    return 'GENERIC'


__all__ = ('validate_model', 'model_rules', 'auto_profile', 'missing_weapon_lod_types', 'proxy_selection_names',
           'ladder_memory_names', 'boundary_edge_count')
