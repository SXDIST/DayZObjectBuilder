# Vanilla library builders for the Weapon kind: what each vanilla firearm and melee weapon looks like (LODs, memory
# points, moving parts, proxies, magazine well, attachment slots, shape samples), how much damage it takes, what the
# vanilla optics show, and the special LODs (Geometry, Memory, View and Fire Geometry) of a vanilla rifle that the
# generic weapon LOD generation fits to any model.
#
# Everything is read from the user's own unpacked game data under the project root:
#   P:\DZ\weapons\**\config.cpp       CfgWeapons / CfgVehicles: classes, parents, attachments, hitpoints, OpticsInfo
#   the vanilla weapon models         binarized ODOL, converted to MLOD through library.Context
#
# DayZ Model Tools shipped these as resources/weapon_templates.json, weapon_hitpoints.json, optics_vanilla.json and
# WeaponSpecialLODs.p3d. They are derived here instead. Builders run in a thread: no bpy.


import os

from . import library
from . import weapon_templates as WT


WEAPONS = r"DZ\weapons"
OPTICS = r"DZ\weapons\attachments\optics"

# The rifle whose special LODs the generic weapon LOD generation fits to a model (first one found). DMT used an AK
# platform rifle; its reference bounds were the bounds of the visual LOD without proxies.
SPECIAL_LOD_CLASSES = ('AKM', 'AK74', 'AK101', 'M4A1', 'SKS')
SPECIAL_LOD_TYPES = ('GEOMETRY', 'MEMORY', 'VIEW_GEOMETRY', 'FIRE_GEOMETRY')


def _weapons_dir(ctx):
    folder = ctx.resolve(WEAPONS)
    if not folder:
        raise FileNotFoundError("P:\\DZ\\weapons not found: unpack the game data to the project root first")
    return folder


# ------------------------------------------------------------------------------------- templates

@library.builder("weapons", "Weapon templates",
                 "Every vanilla firearm and melee weapon: where the barrel, trigger, bolt and magazine are, its proxies, "
                 "attachment slots and shape, so a downloaded weapon can be fitted to it",
                 ["weapon_templates.json"], order=20)
def build_templates(ctx):
    parsed = {}
    templates = WT.build_library(ctx, log=ctx.log, parsed=parsed)
    firearms = len(templates)
    melee = WT.build_melee_library(ctx, templates, log=ctx.log, parsed=parsed)
    if not templates:
        raise RuntimeError("no vanilla weapon could be read")

    library.save_json("weapon_templates.json", templates)
    ctx.log("Weapon templates: %d firearms, %d melee weapons" % (firearms, melee))


# ------------------------------------------------------------------------------------- hitpoints

def _health(tree):
    try:
        values = tree['classes']['DamageSystem']['classes']['GlobalHealth']['classes']['Health']['values']
    except KeyError:
        return None
    for key, value in values.items():
        if key.lower() == 'hitpoints' and isinstance(value, (int, float)):
            return value
    return None


@library.builder("weapon_hitpoints", "Weapon hitpoints",
                 "Health of every vanilla weapon and weapon attachment, so a weapon built on a template lasts as long as it",
                 ["weapon_hitpoints.json"], order=21)
def build_hitpoints(ctx):
    folder = _weapons_dir(ctx)
    parsed = {}
    out = {}
    for section in ('CfgWeapons', 'CfgVehicles'):
        classes = WT.load_section(folder, section, parsed=parsed)
        for name in sorted(classes):
            # DZ\weapons also holds map objects (structures_bliss, plants_sakhal): not weapons
            first = os.path.relpath(classes[name].get('file', folder), folder).replace("\\", "/").split("/")[0].lower()
            if first.startswith(("structures", "plants")):
                continue
            hitpoints = _health(WT.resolve_tree(classes, name))
            if hitpoints is not None and name not in out:
                out[name] = hitpoints

    if not out:
        raise RuntimeError("no hitpoints found in the weapon configs")

    library.save_json("weapon_hitpoints.json", out)
    ctx.log("Weapon hitpoints: %d classes" % len(out))


def hitpoints(chain, default=100):
    """Hitpoints of the first class of chain (a template class and its parents) the library knows."""

    try:
        table = library.load_json("weapon_hitpoints.json", key="weapon_hitpoints")
    except library.LibraryMissing:
        return default

    for name in chain or ():
        if name in table:
            return table[name]

    return default


# ---------------------------------------------------------------------------------------- optics

@library.builder("weapon_optics", "Vanilla optics",
                 "What each vanilla scope shows when aiming (zoom, reticle, mask), for the optics separated from a weapon",
                 ["optics_vanilla.json"], order=22)
def build_optics(ctx):
    folder = _weapons_dir(ctx)
    optics = ctx.resolve(OPTICS)
    if not optics:
        raise FileNotFoundError("P:\\DZ\\weapons\\attachments\\optics not found")

    # parents may live in any attachment config, the optics themselves in the optics folder
    vehicles = WT.load_section(folder, 'CfgVehicles', subfolder="attachments")
    optics = os.path.normcase(os.path.normpath(optics))
    out = {}
    for name, data in sorted(vehicles.items()):
        if not os.path.normcase(os.path.normpath(data.get('file', ''))).startswith(optics):
            continue
        node = WT.resolve_tree(vehicles, name)
        info = node['classes'].get('OpticsInfo')
        if not info:
            continue
        values = node['values']
        out[name] = {
            'OpticsInfo': info,
            'OpticsInfoWeaponOverride': node['classes'].get('OpticsInfoWeaponOverride'),
            'OpticsModelInfo': node['classes'].get('OpticsModelInfo'),
            'model': next((v for k, v in values.items() if k.lower() == 'model'), ''),
            'hiddenSelections': next((v for k, v in values.items() if k.lower() == 'hiddenselections'), []),
            'battery': bool(next((v for k, v in values.items() if k.lower() == 'attachments'), None)),
        }

    if not out:
        raise RuntimeError("no optics with OpticsInfo found")

    library.save_json("optics_vanilla.json", out)
    ctx.log("Vanilla optics: %d" % len(out))


# ----------------------------------------------------------------------------------- special LODs

def _reference_bounds(lod):
    """Bounds (P3D) of the visual LOD without proxy triangles: the frame the special LODs are fitted from."""

    import numpy as np

    points = np.array(lod.points, float)
    proxy = set()
    for selection in lod.selections:
        if selection.name.lower().startswith('proxy:'):
            proxy.update(index for index, value in enumerate(selection.face_selected) if value)

    used = set()
    for index, face in enumerate(lod.faces):
        if index in proxy or len(face.vertices) < 3:
            continue
        used.update(face.vertices)

    # lone triangles are proxies even without a selection
    parent = list(range(len(points)))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for face in lod.faces:
        for other in face.vertices[1:]:
            ra, rb = find(face.vertices[0]), find(other)
            if ra != rb:
                parent[ra] = rb
    sizes = {}
    for index in range(len(points)):
        root = find(index)
        sizes[root] = sizes.get(root, 0) + 1
    used = [index for index in used if sizes[find(index)] > 3]
    if not used:
        used = list(range(len(points)))

    chosen = points[used]
    return chosen.min(0).tolist(), chosen.max(0).tolist()


@library.builder("weapon_special_lods", "Weapon special LODs",
                 "Geometry, Memory, View and Fire Geometry of a vanilla rifle, fitted to any model by the generic weapon LOD generation",
                 ["weapon_special_lods.p3d", "weapon_special_lods.json"], order=23)
def build_special_lods(ctx):
    from . import p3d as P

    folder = _weapons_dir(ctx)
    configs = WT.load_configs(folder)
    candidates = []
    for name in SPECIAL_LOD_CLASSES:
        values, _chain = WT.resolve(configs, name)
        if isinstance(values.get('model'), str):
            candidates.append((name, values['model']))

    for name, game_path in candidates:
        try:
            model = ctx.read_p3d(game_path.lstrip("\\"))
        except Exception as error:
            ctx.log("special LODs: %s not readable: %s" % (game_path, error))
            continue

        visual = next((lod for lod in model.lods if P.lod_type(lod.resolution) == 'RESOLUTION'), None)
        lods = [next((lod for lod in model.lods if P.lod_type(lod.resolution) == kind), None) for kind in SPECIAL_LOD_TYPES]
        if visual is None or any(lod is None for lod in lods):
            continue

        low, high = _reference_bounds(visual)
        target = library.path("weapon_special_lods.p3d")
        os.makedirs(os.path.dirname(target), exist_ok=True)
        P.write_p3d(P.P3D(lods), target + ".part")
        os.replace(target + ".part", target)
        library.save_json("weapon_special_lods.json", {
            'class': name,
            'model': game_path,
            'lods': list(SPECIAL_LOD_TYPES),
            # P3D (x, y up, z) and Blender (x, z, y) bounds of the visual LOD without proxies
            'reference_min_p3d': low,
            'reference_max_p3d': high,
            'reference_min': [low[0], low[2], low[1]],
            'reference_max': [high[0], high[2], high[1]],
        })
        ctx.log("Weapon special LODs from %s (%s)" % (name, game_path))
        return

    raise RuntimeError("none of %s has all of %s" % (", ".join(SPECIAL_LOD_CLASSES), ", ".join(SPECIAL_LOD_TYPES)))


def special_lods():
    """(fit.p3d.P3D with the GEOMETRY, MEMORY, VIEW_GEOMETRY and FIRE_GEOMETRY LODs, info dict). info has
    'reference_min' / 'reference_max' (Blender axes): the bounds the LODs were made for, to scale them onto a model."""

    from . import p3d as P

    info = library.load_json("weapon_special_lods.json", key="weapon_special_lods")
    return P.read_p3d(library.path("weapon_special_lods.p3d")), info


def special_lod(lod_type):
    """One LOD (fit.p3d.LOD) of the weapon special LODs by its DMT type name ('GEOMETRY', 'MEMORY', ...)."""

    from . import p3d as P

    model, _info = special_lods()
    lod = next((lod for lod in model.lods if P.lod_type(lod.resolution) == lod_type), None)
    if lod is None:
        raise RuntimeError("The weapon special LODs have no %s LOD" % lod_type)

    return lod
