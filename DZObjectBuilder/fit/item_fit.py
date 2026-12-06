# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""Any model as a DayZ item: food, drink, medicine, a generic item, a case with cargo space, a crate, a chest/cabinet/shelf, a tent.

The new class inherits a vanilla class, so its behaviour comes from the game's scripts (eat, drink, bandage, place with a
hologram, cargo space). The model is placed like vanilla (small item: centred on the origin, container: bottom on y = 0),
and gets its LODs, Geometry, View/Fire Geometry, Memory (boundingbox, ce_center, invview...), model.cfg, config.cpp and a
types.xml entry for the server. Calibrated on vanilla models:
  BoxCereal 0.21 x 0.32 x 0.07 m itemSize 3x3, WaterBottle 1x3, Bandage 1x2, Painkillers 1x2, Protector_Case 3x4 (cargo 3x4),
  wooden_case 0.43 x 0.26 x 0.80 m cargo 10x5, sea_chest 0.43 x 0.50 x 0.89 m cargo 10x10.

Hand grip: the engine draws a held item at the grip bone with one fixed matrix (measured, see utilities/grip.py) and the
hand pose the class registers (AddItemInHandsProfileIK). So the hand holds a model by where it sits around its own origin.
Instead of deriving that, the model is turned and moved into the frame of the most similar vanilla item (vanilla library
part "item_grips") and the new class registers that item's hand pose in a small script.
"""
import math
import os
import re

import bpy
import numpy as np

from . import weapon_fit as WF
from . import host
from ..utilities import generic as utils

# kind: vanilla class, CfgPatches, container, placed on the ground, cargo type, Fire rvmat, Geometry mass (kg) and volume of
# the vanilla model (l), types.xml category and usage
KINDS = {
    'GENERIC': dict(cls='Inventory_Base', addon='DZ_Data', container=False, ground=False, cargo=None, fire='plastic', mass=0.3, vol=1.0,
                    cat='tools', usage=('Town', 'Village'), weight=None, invview=(0.34, 0.28, 0.24)),
    'FOOD': dict(cls='BoxCerealCrunchin', addon='DZ_Gear_Food', container=False, ground=False, cargo=None, fire='plastic', mass=0.5, vol=4.7,
                 cat='food', usage=('Town', 'Village'), weight=None, invview=(0.0, -0.01, -1.0)),
    'DRINK': dict(cls='WaterBottle', addon='DZ_Gear_Drinks', container=False, ground=False, cargo=None, fire='plastic', mass=0.1, vol=1.5,
                  cat='food', usage=('Town', 'Village', 'Industrial'), weight=None, invview=(-0.31, 0.0, -0.95)),
    'BANDAGE': dict(cls='BandageDressing', addon='DZ_Gear_Medical', container=False, ground=False, cargo=None, fire='cloth', mass=0.25, vol=0.3,
                    cat='tools', usage=('Medic', 'Town'), weight=None, invview=(0.71, 0.58, 0.49)),
    'PILLS': dict(cls='PainkillerTablets', addon='DZ_Gear_Medical', container=False, ground=False, cargo=None, fire='plastic', mass=0.1, vol=0.15,
                  cat='tools', usage=('Medic', 'Town'), weight=None, invview=(-0.75, 0.6, -0.55)),
    'CASE': dict(cls='SmallProtectorCase', addon='DZ_Gear_Containers', container=True, ground=False, cargo='flat', fire='plastic', mass=10.0, vol=6.9,
                 cat='containers', usage=('Military', 'Industrial'), weight=None, invview=(0.46, 0.5, 0.79)),
    'CRATE': dict(cls='WoodenCrate', addon='DZ_Gear_Camping', container=True, ground=True, cargo='class', fire='wood', mass=40.0, vol=88.0,
                  cat='containers', usage=('Farm', 'Village', 'Industrial'), weight=None, invview=(0.41, 0.91, 0.0)),
    'CABINET': dict(cls='SeaChest', addon='DZ_Gear_Camping', container=True, ground=True, cargo='class', fire='wood', mass=25.0, vol=191.0,
                    cat='containers', usage=('Town', 'Village', 'Farm'), weight=None, invview=(-0.94, 0.34, -0.01)),
    'TENT': dict(cls='SeaChest', addon='DZ_Gear_Camping', container=True, ground=True, cargo='class', fire='cloth', mass=25.0, vol=191.0,
                 cat='containers', usage=('Hunting', 'Farm', 'Military'), weight=None, invview=(-0.94, 0.34, -0.01)),
}
CELL = 0.09            # m per inventory cell (calibrated on the vanilla items above)
LITRES_PER_SLOT = 1.9  # cargo of a crate: crate 88 l -> 46 slots (vanilla 50), chest 191 l -> 100 (vanilla 100)
FIRE_RVMAT = {'plastic': 'dz\\data\\data\\penetration\\plastic.rvmat', 'wood': 'dz\\data\\data\\penetration\\wood.rvmat',
              'cloth': 'dz\\data\\data\\penetration\\cloth.rvmat'}
LOD_FACE_BUDGET = {False: 8000, True: 20000}


def _p3d(V):
    return np.stack((V[:, 0], V[:, 2], V[:, 1]), axis=1)


def item_size(dims):
    """Inventory size from the dimensions (m): the two largest by CELL, 1..10 cells, smaller first (width x height)."""
    a, b = sorted(float(x) for x in dims)[-2:]
    w = int(min(10, max(1, math.ceil(a / CELL - 1e-6)))); h = int(min(10, max(1, math.ceil(b / CELL - 1e-6))))
    return w, h


MAX_CARGO_W, MAX_CARGO_H = 10, 100  # the DayZ inventory shows at most 10 columns (vanilla containers are up to 10 wide)


def cargo_size(kind, dims, cargo=(0, 0)):
    """Cargo space (width, height). Values entered by hand win (0 = automatic);
    automatic: a case like vanilla = its own size, a crate/chest/tent from its volume (10 columns)."""
    k = KINDS[kind]
    if not k['container']:
        return None
    if isinstance(cargo, (int, float)):
        cargo = (0, 0)
    want_w, want_h = (int(cargo[0] or 0), int(cargo[1] or 0))
    if want_w > 0 and want_h > 0:
        return min(want_w, MAX_CARGO_W), min(want_h, MAX_CARGO_H)
    if k['cargo'] == 'flat':
        w, h = item_size(dims); n = w * h
    else:
        n = int(round(float(np.prod(dims)) * 1000.0 / LITRES_PER_SLOT)); n = max(1, min(n, MAX_CARGO_W * MAX_CARGO_H))
        w = min(MAX_CARGO_W, n); h = max(1, int(math.ceil(n / w)))
    if want_w > 0:
        w = min(want_w, MAX_CARGO_W); h = max(1, int(math.ceil(n / w)))
    elif want_h > 0:
        h = min(want_h, MAX_CARGO_H); w = min(MAX_CARGO_W, max(1, int(math.ceil(n / h))))
    return w, min(h, MAX_CARGO_H)


# ---------------------------------------------------------------- hand grip
# The hand holds an item by the model origin in the pose its class registered (DayZPlayerCfgBase:
# AddItemInHandsProfileIK). The plugin finds the vanilla item of the most similar shape and size (vanilla library
# "item_grips"), turns and moves the model onto it, and gives its hand pose to the new class with a script
# (modded ModItemRegisterCallbacks). Behaviour stays that of the category.
GRIP_GROUPS = {'FOOD': ('FOOD',), 'DRINK': ('DRINK',), 'BANDAGE': ('BANDAGE',), 'PILLS': ('PILLS',), 'CASE': ('CASE',),
               'GENERIC': ('GENERIC', 'FOOD', 'DRINK', 'BANDAGE', 'PILLS', 'CASE')}  # a generic item has no actions: any grip


def load_grips():
    """{vanilla class: grip} from the vanilla library, {} when the library part is not built."""
    from . import library
    try:
        return library.load_json("item_grips.json", key="item_grips")
    except Exception:
        return {}


def grips_available():
    from . import library
    try:
        library.require("item_grips")
        return True
    except Exception:
        return False


def grip_names(kind):
    groups = GRIP_GROUPS.get(kind, ())
    return [k for k, g in load_grips().items() if g['group'] in groups]


def _near(A, B):
    d = np.empty(len(A))
    for i in range(0, len(A), 256):
        d[i:i + 256] = np.sqrt(((A[i:i + 256, None, :] - B[None, :, :]) ** 2).sum(2)).min(1)
    return d


def fit_grip(P, F, kind, forced=''):
    """P: points in P3D coordinates. Returns (template name, function P -> P', error in m), or (None, None, 0) without a library.
    No scaling: 24 orientations x templates, two-sided mean surface distance, then the shift is refined."""
    from . import melee_fit as MF
    lib = load_grips(); names = [forced] if forced in lib else grip_names(kind)
    if not names or not len(P):
        return None, None, 0.0
    lo = P.min(0); hi = P.max(0); centre = (lo + hi) * 0.5
    try:
        S = WF.surface_points(P, np.asarray(F, int), 240) - centre
    except Exception:
        S = P[:: max(1, len(P) // 240)] - centre
    tried = []
    for n in names:
        g = lib[n]; C = np.array(g['surface'], float)[::2]; cc = (np.array(g['lo']) + np.array(g['hi'])) * 0.5
        for R in MF._rotations():
            Q = S @ R.T
            Q = Q - (Q.min(0) + Q.max(0)) * 0.5 + cc
            tried.append((float(_near(Q, C).mean() + _near(C, Q).mean()), n, R, cc))
    low = min(t[0] for t in tried)
    # symmetric shapes (a can, a sheet of paper) fit upside down too: of the nearly equal results the one closest to the
    # original orientation wins (the label stays up)
    near = [t for t in tried if t[0] <= low * 1.05 + 1e-4]
    best_n = min(near, key=lambda t: t[0])[1]
    score, n, R, cc = max((t for t in near if t[1] == best_n), key=lambda t: (float(np.trace(t[2])), -t[0]))
    C = np.array(lib[n]['surface'], float)
    Q = S @ R.T; shift = cc - (Q.min(0) + Q.max(0)) * 0.5
    for _ in range(12):  # shift towards the nearest template points (e.g. the bottom of a bottle, where the hand holds it)
        Qs = Q + shift; d = ((Qs[:, None, :] - C[None, :, :]) ** 2).sum(2)
        move = 0.5 * ((C[d.argmin(1)] - Qs).mean(0) + (C - Qs[d.argmin(0)]).mean(0))
        shift = shift + move
        if np.linalg.norm(move) < 2e-4:
            break
    Qs = Q + shift; err = float(_near(Qs, C).mean() + _near(C, Qs).mean()) * 0.5
    return n, (lambda X, R=R, centre=centre, shift=shift: (X - centre) @ R.T + shift), err


def _write_text(path, text, encoding='utf-8'):
    with utils.open_long(path, 'w', encoding=encoding, newline='\n') as handle:
        handle.write(text)


def write_grip_script(root, mod, name, grip):
    """<mod folder>/<mod>_scripts: config.cpp (CfgMods) and scripts/4_World/<mod>_grips.c with the hand pose of every item
    of the mod. grips.json keeps the entries of all items of the mod (a new item replaces its old entry)."""
    import json
    folder = os.path.join(root, mod + '_scripts'); world = os.path.join(folder, 'scripts', '4_World')
    os.makedirs(utils.long_path(world), exist_ok=True)
    reg_path = os.path.join(folder, 'grips.json')
    try:
        with utils.open_long(reg_path, encoding='utf-8') as handle:
            reg = json.load(handle)
    except Exception:
        reg = {}
    if grip:
        g = load_grips()[grip]; reg[name] = [grip, g['asi'], g['anm']]
    else:
        reg.pop(name, None)
    _write_text(reg_path, json.dumps(reg, indent=1, sort_keys=True))
    lines = ''.join(f'\t\tpType.AddItemInHandsProfileIK("{cls}", "{asi}", pBehavior, "{anm}"); // held like {src}\n'
                    for cls, (src, asi, anm) in sorted(reg.items()))
    script = os.path.join(world, mod + '_grips.c')
    _write_text(script, '// DayZ Object Builder: hand pose of the items of the mod (vanilla item of the most similar shape)\n'
                'modded class ModItemRegisterCallbacks\n{\n\toverride void RegisterOneHanded(DayZPlayerType pType, DayzPlayerItemBehaviorCfg pBehavior)\n\t{\n'
                '\t\tsuper.RegisterOneHanded(pType, pBehavior);\n' + lines + '\t}\n}\n')
    _write_text(os.path.join(folder, 'config.cpp'), f'''class CfgPatches
{{
\tclass {mod}_scripts
\t{{
\t\tunits[] = {{}};
\t\tweapons[] = {{}};
\t\trequiredVersion = 0.1;
\t\trequiredAddons[] = {{"DZ_Data","DZ_Scripts"}};
\t}};
}};
class CfgMods
{{
\tclass {mod}_items
\t{{
\t\tdir = "{mod}";
\t\tname = "{mod}";
\t\ttype = "mod";
\t\tdependencies[] = {{"World"}};
\t\tclass defs
\t\t{{
\t\t\tclass worldScriptModule
\t\t\t{{
\t\t\t\tvalue = "";
\t\t\t\tfiles[] = {{"{mod}/{mod}_scripts/scripts/4_World"}};
\t\t\t}};
\t\t}};
\t}};
}};
''')
    return script


def place(V, kind):
    """The model as vanilla: a small item centred, a container with its bottom on the ground (Blender z = 0), centred sideways."""
    lo = V.min(0); hi = V.max(0); c = (lo + hi) * 0.5
    if KINDS[kind]['ground']:
        c = np.array((c[0], c[1], lo[2]))
    return V - c


def check_size(kind, dims, log):
    big = float(max(dims)); warn = []
    if big < 0.01:
        warn.append('The model is smaller than 1 cm: check the units (the import expects metres)')
    elif not KINDS[kind]['container'] and big > 1.5:
        warn.append(f'The item is {big:.2f} m long: is it really in metres?')
    elif big > 12:
        warn.append(f'The model is {big:.1f} m long: is it really in metres?')
    log['warnings'] = warn
    return warn


def analyze_item(objects, kind, cargo=(0, 0)):
    me = WF.gather(objects)
    try:
        V = np.array([v.co for v in me.vertices]) if len(me.vertices) else np.zeros((0, 3))
    finally:
        bpy.data.meshes.remove(me)
    if not len(V):
        raise RuntimeError('The model has no vertices')
    dims = V.max(0) - V.min(0)
    return {'dims': dims, 'item_size': item_size(dims), 'cargo': cargo_size(kind, dims, cargo)}


def _box_lod(name, collection, lo, hi, lod_type, props=(), mass=None, rvmat=None):
    """Box LOD (Geometry, View, Fire) around lo..hi (Blender coordinates)."""
    x0, y0, z0 = lo; x1, y1, z1 = hi
    verts = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    faces = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    mesh = bpy.data.meshes.new(name); mesh.from_pydata([tuple(map(float, v)) for v in verts], [], faces); mesh.update()
    obj = bpy.data.objects.new(name, mesh); collection.objects.link(obj)
    obj.vertex_groups.new(name='component01').add(list(range(8)), 1.0, 'REPLACE')
    if mass is not None:
        attr = mesh.attributes.new('p3d_mass', 'FLOAT', 'POINT')
        for item in attr.data: item.value = mass / 8.0
    if rvmat:
        material = bpy.data.materials.new(name + '_fire'); host.set_material_paths(material, '', rvmat); mesh.materials.append(material)
    return host.set_lod(obj, lod_type, 0.0, props)


def _memory_lod(name, collection, points):
    """Memory LOD from {selection: [P3D points]}."""
    verts = []; groups = []
    for key, pts in points.items():
        ids = []
        for p in pts: ids.append(len(verts)); verts.append((float(p[0]), float(p[2]), float(p[1])))
        groups.append((key, ids))
    mesh = bpy.data.meshes.new(name); mesh.from_pydata(verts, [], []); mesh.update()
    obj = bpy.data.objects.new(name, mesh); collection.objects.link(obj)
    for key, ids in groups:
        obj.vertex_groups.new(name=key).add(ids, 1.0, 'REPLACE')
    return host.set_lod(obj, 'MEMORY', 0.0, (('autocenter', '0'),))


def build_item(context, objects, kind, name, out_dir, game_prefix, slots, log, cargo=(0, 0), grip='AUTO'):
    """Writes the item P3D into out_dir. Returns (path, info); info['grip'] = the vanilla grip template or None."""
    k = KINDS[kind]
    me = WF.gather(objects)
    V = np.array([v.co for v in me.vertices])
    if not len(V):
        bpy.data.meshes.remove(me); raise RuntimeError('The model has no vertices')
    grip_name = None; grip_err = 0.0
    if not k['ground'] and grip != 'NONE':
        # held item: turn and move it like the vanilla item of the most similar shape (that is where the hand holds it)
        tris = [(p.vertices[0], p.vertices[j], p.vertices[j + 1]) for p in me.polygons for j in range(1, len(p.vertices) - 1)]
        grip_name, move, grip_err = fit_grip(_p3d(V), tris, kind, '' if grip == 'AUTO' else grip)
        if move is not None:
            P = move(_p3d(V)); Q = np.stack((P[:, 0], P[:, 2], P[:, 1]), axis=1)
            # mirroring the axes P3D <-> Blender flips faces only for improper rotations; _rotations are proper (det = +1)
        else:
            Q = place(V, kind)
    else:
        Q = place(V, kind)
    lo = Q.min(0); hi = Q.max(0); dims = hi - lo
    check_size(kind, dims, log)
    collection = bpy.data.collections.new(f'DayZ Item - {name}'); context.scene.collection.children.link(collection)
    mats = []
    for texture, rvmat in slots:
        m = bpy.data.materials.new(f'{name}_mat'); host.set_material_paths(m, texture, rvmat); mats.append(m)
    for p in me.polygons:
        p.material_index = min(p.material_index, len(mats) - 1)
    data = WF._split_mesh(me, Q, ['zbytek'] * len(me.polygons), ['zbytek'])['zbytek']
    faces = len(me.polygons); budget = LOD_FACE_BUDGET[k['container']]
    first = min(1.0, budget / max(faces, 1))
    steps = (1.0, 0.5, 0.25, 0.1) if k['container'] else (1.0, 0.5, 0.25)
    lods = []
    for i, step in enumerate(steps):
        ratio = max(0.02, first * step)
        if i and faces * ratio < 12:
            break  # low poly model: the next LOD would be a handful of faces
        obj = WF._lod_from_parts(context, f'{name}_LOD{i + 1}', {'zbytek': data}, mats, collection, ratio, {}, True)
        host.set_lod(obj, 'RESOLUTION', float(i + 1), [('lodnoshadow', '1')]); lods.append(obj)
    # Geometry, View, Fire: a box around the model (the placing hologram and the physics use the Geometry)
    vol_l = float(np.prod(np.maximum(dims, 1e-3))) * 1000.0
    mass = k['mass'] * min(4.0, max(0.25, vol_l / k['vol']))
    lods.append(_box_lod(f'{name}_GEO', collection, lo, hi, 'GEOMETRY', [('autocenter', '0')], mass=mass))
    lods.append(_box_lod(f'{name}_VIEW', collection, lo, hi, 'VIEW_GEOMETRY'))
    lods.append(_box_lod(f'{name}_FIRE', collection, lo, hi, 'FIRE_GEOMETRY', rvmat=FIRE_RVMAT[k['fire']]))
    # Memory like vanilla (P3D coordinates: x, y up, z)
    P_lo = [float(lo[0]), float(lo[2]), float(lo[1])]; P_hi = [float(hi[0]), float(hi[2]), float(hi[1])]
    c = [(a + b) * 0.5 for a, b in zip(P_lo, P_hi)]; r = [(b - a) * 0.5 for a, b in zip(P_lo, P_hi)]
    d = np.array(k['invview'], float); d = d / max(np.linalg.norm(d), 1e-6); dist = max(0.25, 1.9 * max(r))  # vanilla: crate 1.8x, cereal 2.4x the radius
    memory = {'boundingbox_min': [P_lo], 'boundingbox_max': [P_hi], 'ce_center': [c], 'ce_radius': [r],
              'invview': [list(np.array(c) + d * dist)], 'throwingimpulseposition': [[c[0], c[1] + r[1] * 0.1, c[2]]]}
    lods.append(_memory_lod(f'{name}_MEM', collection, memory))
    os.makedirs(utils.long_path(out_dir), exist_ok=True); path = os.path.join(out_dir, name + '.p3d')
    host.export_p3d_objects(context.scene, lods, path, 'CUSTOM')
    collection['dzob_p3d'] = path
    bpy.data.meshes.remove(me)
    # only LOD1 stays visible in Blender (the others lie on top of it); the source model stays where it is
    for o in lods[1:]:
        try: o.hide_set(True)
        except Exception: pass
    info = {'dims': [round(float(x), 3) for x in dims], 'item_size': item_size(dims), 'cargo': cargo_size(kind, dims, cargo),
            'lods': len(lods), 'mass': round(mass, 2), 'grip': grip_name, 'grip_error_mm': round(grip_err * 1000, 1),
            'collection': collection.name, 'lod1': lods[0].name}
    log.update(info)
    return path, info


def _weight_g(kind, dims, weight):
    if weight and weight > 0:
        return int(weight)
    if kind == 'GENERIC':
        litres = float(np.prod(dims)) * 1000.0
        return int(min(5000, max(10, round(litres * 120))))
    return None  # inherited from vanilla


def config_cpp(name, display, kind, game_prefix, info, texture, rvmat, weight=0, description='', slots=None, damage_materials=True):
    k = KINDS[kind]; base = k['cls']; w, h = info['item_size']
    lines = [f'\t\tscope = 2;', f'\t\tdisplayName = "{_q(display)}";',
             f'\t\tdescriptionShort = "{_q(description or display)}";',
             f'\t\tmodel = "\\{game_prefix}\\{name}.p3d";', f'\t\titemSize[] = {{{w}, {h}}};']
    g = _weight_g(kind, info['dims'], weight)
    if g:
        lines.append(f'\t\tweight = {g};')
    if kind == 'GENERIC':
        lines.append('\t\trotationFlags = 17;')
    if texture:
        lines += ['\t\thiddenSelections[] = {"camo"};', f'\t\thiddenSelectionsTextures[] = {{"{texture}"}};',
                  f'\t\thiddenSelectionsMaterials[] = {{"{rvmat}"}};']
    else:
        # several textures: each face has its own in the model; an inherited camo with the vanilla texture would cover the
        # model (or make it invisible)
        lines += ['\t\thiddenSelections[] = {};', '\t\thiddenSelectionsTextures[] = {};', '\t\thiddenSelectionsMaterials[] = {};']
    cargo = info.get('cargo')
    if cargo and k['cargo'] == 'flat':
        lines.append(f'\t\titemsCargoSize[] = {{{cargo[0]}, {cargo[1]}}};')
    elif cargo:
        lines += ['\t\tclass Cargo', '\t\t{', f'\t\t\titemsCargoSize[] = {{{cargo[0]}, {cargo[1]}}};', '\t\t\topenable = 0;',
                  '\t\t\tallowOwnedCargoManipulation = 1;', '\t\t};']
    from . import rvmat_builder as RB
    mat = rvmat or ''
    levels = RB.health_levels(slots or [(texture, rvmat)]) if damage_materials else None
    if not levels:
        materials = [r for _t, r in (slots or [(texture, rvmat)]) if r] or [mat]
        listed = ','.join('"%s"' % r for r in dict.fromkeys(materials))
        levels = ','.join('{%s,{%s}}' % (lv, listed) for lv in ('1.0', '0.7', '0.5', '0.3', '0.0'))
    hp = 600 if k['container'] else 100
    lines += ['\t\tclass DamageSystem', '\t\t{', '\t\t\tclass GlobalHealth', '\t\t\t{', '\t\t\t\tclass Health', '\t\t\t\t{',
              f'\t\t\t\t\thitpoints = {hp};', f'\t\t\t\t\thealthLevels[] = {{{levels}}};', '\t\t\t\t};', '\t\t\t};', '\t\t};']
    body = '\n'.join(lines)
    return f'''class CfgPatches
{{
\tclass {name}
\t{{
\t\tunits[] = {{"{name}"}};
\t\tweapons[] = {{}};
\t\trequiredVersion = 0.1;
\t\trequiredAddons[] = {{"DZ_Data","{k['addon']}"}};
\t}};
}};
class CfgVehicles
{{
\tclass {base};
\tclass {name}: {base}
\t{{
{body}
\t}};
}};
'''


def _q(text):
    return str(text).replace('"', "'")


def model_cfg(name):
    return f'''class CfgModels
{{
\tclass Default
\t{{
\t\tSections[] = {{}};
\t\tSectionsInherit = "";
\t\tSkeletonName = "";
\t}};
\tclass {name}: Default
\t{{
\t\tSections[] = {{"camo"}};
\t}};
}};
'''


# ---------------------------------------------------------------- types.xml for the server
def types_entry(name, kind, nominal=0):
    k = KINDS[kind]
    nominal = int(nominal) if nominal and nominal > 0 else (4 if k['container'] else 10)
    lifetime = 3888000 if k['container'] else 14400
    usage = ''.join(f'\n\t\t<usage name="{u}"/>' for u in k['usage'])
    return (f'\t<type name="{name}">\n\t\t<nominal>{nominal}</nominal>\n\t\t<lifetime>{lifetime}</lifetime>\n\t\t<restock>0</restock>\n'
            f'\t\t<min>{max(1, nominal // 2)}</min>\n\t\t<quantmin>-1</quantmin>\n\t\t<quantmax>-1</quantmax>\n\t\t<cost>100</cost>\n'
            f'\t\t<flags count_in_cargo="0" count_in_hoarder="0" count_in_map="1" count_in_player="0" crafted="0" deloot="0"/>\n'
            f'\t\t<category name="{k["cat"]}"/>{usage}\n\t</type>')


def server_dir(root):
    return os.path.join(os.path.dirname(root), os.path.basename(root) + '_server')


def write_server_files(root, mod, name, kind, nominal=0):
    """<mod folder>_server: types.xml (every item of the mod, a new entry replaces the old one) and the line for
    cfgeconomycore.xml. Outside the mod folder, so it is not packed into the PBO."""
    server = server_dir(root); os.makedirs(utils.long_path(server), exist_ok=True)
    path = os.path.join(server, 'types.xml'); entries = {}
    if os.path.isfile(utils.long_path(path)):
        with utils.open_long(path, encoding='utf-8') as handle:
            text = handle.read()
        for m in re.finditer(r'\t<type name="([^"]+)">.*?</type>', text, re.S):
            entries[m.group(1)] = m.group(0)
    entries[name] = types_entry(name, kind, nominal)
    _write_text(path, '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>\n<types>\n' + '\n'.join(entries[k] for k in sorted(entries)) + '\n</types>\n')
    folder = mod + '_ce'
    _write_text(os.path.join(server, 'cfgeconomycore_line.xml'),
                '<!-- Paste into mpmissions\\<mission>\\cfgeconomycore.xml inside <economycore> and copy the folder ' + folder +
                ' (with types.xml from here) into the mission. -->\n'
                + f'<ce folder="{folder}">\n\t<file name="types.xml" type="types"/>\n</ce>\n')
    return path


__all__ = ('KINDS', 'item_size', 'cargo_size', 'place', 'analyze_item', 'build_item', 'config_cpp', 'model_cfg', 'types_entry',
           'write_server_files', 'fit_grip', 'grip_names', 'load_grips', 'write_grip_script')
