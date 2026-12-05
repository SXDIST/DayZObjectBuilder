# Vanilla library builders for the Vehicle kind: what each vanilla car and motorbike looks like (memory points,
# crew proxies, seats, wheels, doors, suspension) and how it drives (config, script data).
#
# Everything is read from the user's own unpacked game data under the project root:
#   P:\DZ\vehicles\wheeled\config.cpp, P:\DZ\vehicles\singletrack\config.cpp   driving config, wheels, doors
#   the vanilla models (binarized ODOL, converted through library.Context)       points, proxies, animations
#   P:\scripts\4_World\entities\vehicles\inherited{cars,motorbikes}\*.c         sounds, lights, horn, seats
#   P:\DZ\anims\anm\player\vehicles\...                                          the rider steering pose clip
#
# DayZ Model Tools shipped the result as resources/vehicle_templates.json and moto_templates.json plus a hand
# written table of what it took from the scripts; both are derived here instead. Builders run in a thread: no bpy.


import os
import re

import numpy as np

from . import library
from . import vehicle_templates as VT
from . import moto_templates as MT


WHEELED = r"DZ\vehicles\wheeled"
SINGLETRACK = r"DZ\vehicles\singletrack"
CAR_SCRIPTS = r"scripts\4_World\entities\vehicles\inheritedcars"
MOTO_SCRIPTS = r"scripts\4_World\entities\vehicles\inheritedmotorbikes"
RIDER_ANIMS = r"DZ\anims\anm\player\vehicles"

WHEEL_KEYS = ('1_1', '2_1', '1_2', '2_2')
CREW_ROLES = {'driver': 'driver', 'codriver': 'codriver', 'cargo1': 'cargo1', 'cargo2': 'cargo2'}

# Opening direction of doors, hood and trunk for the hinge axes the fit writes (fit/vehicle_fit.py, opening_hinge)
DOOR_SIGN = {'driver': -1.0, 'codriver': 1.0, 'cargo1': -1.0, 'cargo2': 1.0, 'hood': -1.0, 'trunk': -1.0}

# ODOL animation types (CfgModels): 0-3 rotations, 4-7 translations
ROTATIONS = (0, 1, 2, 3)
TRANSLATIONS = (4, 5, 6, 7)


# ------------------------------------------------------------------------------------------ helpers

def _game_path(path):
    return path.replace("/", "\\").lstrip("\\")


def _parse_config(ctx, game_path):
    from .weapon_templates import parse_config
    classes = parse_config(ctx.config_text(game_path))
    patches = next((v for k, v in classes.items() if k.lower() == 'cfgpatches'), {}).get('classes', {})
    vehicles = next((v for k, v in classes.items() if k.lower() == 'cfgvehicles'), {}).get('classes', {})
    return vehicles, patches


def _chain(classes, name):
    """Names of a class and all its parents (lower case)."""
    out = []
    while name and name.lower() not in out:
        out.append(name.lower())
        node = classes.get(name)
        name = node.get('parent') if node else None
    return out


def _values(classes, name):
    return VT.resolve(classes, name)['values']


def _class_for_slot(classes, slot, base):
    """The root config class (no parent with the same slot) of the base type that goes into an inventory slot."""
    found = []
    for name in classes:
        if name.lower().endswith('_ruined') or base.lower() not in _chain(classes, name)[1:]:
            continue
        slots = _values(classes, name).get('inventorySlot', [])
        slots = [slots] if isinstance(slots, str) else slots
        if any(str(item).lower() == slot.lower() for item in slots):
            found.append(name)
    roots = [name for name in found if (classes[name].get('parent') or '') not in found]
    return min(roots or found, key=len) if found else None


def _script(ctx, folder, cls):
    """Text of the vanilla script that declares the class."""
    real = ctx.resolve(folder)
    if not real or not os.path.isdir(real):
        raise FileNotFoundError("Vanilla scripts not found under the project root: %s (unpack the game scripts to P:\\scripts)" % folder)

    pattern = re.compile(r'^\s*class\s+%s\s*(?::|extends)' % re.escape(cls), re.M | re.I)
    for name in sorted(os.listdir(real)):
        if not name.lower().endswith('.c'):
            continue
        with open(os.path.join(real, name), encoding='utf-8', errors='replace') as handle:
            text = handle.read()
        if pattern.search(text):
            return text

    raise FileNotFoundError("No vanilla script declares %s in %s" % (cls, folder))


def _method(text, name):
    """Body of a script method (from its name to the matching closing brace)."""
    match = re.search(r'\b%s\s*\([^)]*\)\s*\{' % re.escape(name), text)
    if not match:
        return ""
    depth = 1
    pos = match.end()
    while pos < len(text) and depth:
        if text[pos] == '{':
            depth += 1
        elif text[pos] == '}':
            depth -= 1
        pos += 1
    return text[match.end():pos - 1]


def _returned(text, name):
    match = re.search(r'return\s+([^;]+);', _method(text, name))
    return match.group(1).strip() if match else None


def _vector(text):
    return tuple(float(value) for value in text.strip().strip('"').split())


def _sounds(text):
    sounds = {}
    for key, value in re.findall(r'\b(m_(?:Engine\w*|CarDoor\w*|CarSeat\w*))\s*=\s*"([^"]*)"', text):
        if value and key not in sounds:
            sounds[key] = value
    return sounds


def _read_odol(real):
    """(animations [(type, name, source, value0, value1, axis direction)], total mass) of a binarized model.
    ([], None) for an MLOD or an unreadable file.

    The total mass sits right after the per point mass array in the model info, which the add-on's ODOL reader
    walks past; vehicles keep the array empty and only carry the total."""
    from ..io import data_p3d_odol as odol
    from ..io import binary_handler as binary
    try:
        with open(real, "rb") as file:
            if file.read(4) != b"ODOL":
                return [], None
            file.seek(0)
            model = odol.ODOL_File.read(file)
            animations = []
            for item in model.animations.classes:
                axis = next((ax for ax in item.axes if ax), None)
                animations.append((item.type, item.name, item.source, float(item.value0), float(item.value1),
                                   list(axis[1]) if axis else None))

            mass = None
            try:
                file_size = file.seek(0, 2)
                file.seek(odol.find_odol_offset(file) + 4)
                version = binary.read_ulong(file)
                count = odol.read_count(file, file_size, "LOD")
                file.seek(4 * count, 1)
                # read_model_info up to the mass array, field by field (see io/data_p3d_odol.py)
                file.seek(4 * 6 + 4 * 3 + 4 * 3 + 4 * 3 * 4 + 4 * 3 + 4 * 3 * 2 + 4 * 9 + 5, 1)
                if version >= 56:
                    file.seek(4, 1)
                file.seek(4 * 6 + 4 + 4 + 2 + 4 + 1, 1)
                odol.read_skeleton(file, version, file_size)
                file.seek(1, 1)
                masses = odol.read_compressed_floats(file, file_size)
                mass = float(binary.read_float(file))
                if masses and not mass:
                    mass = float(sum(masses))
                if not 1.0 < mass < 1.0e6:
                    mass = None
            except Exception as error:
                print("DZOB: mass of %s not read: %s" % (real, error))
    except Exception as error:
        print("DZOB: animations of %s not read: %s" % (real, error))
        return [], None

    return animations, mass


def _lods(model):
    from . import p3d
    out = {}
    for lod in model.lods:
        kind = p3d.lod_type(lod.resolution)
        if kind == 'RESOLUTION':
            kind = 'R%g' % lod.resolution
        out.setdefault(kind, lod)
    return out


def _visual(lods):
    return lods[min((key for key in lods if key.startswith('R')), key=lambda key: float(key[1:]))]


def _memory(mem, lower=False):
    return {(s.name.lower() if lower else s.name): [list(map(float, mem.points[i])) for i, b in enumerate(s.point_weights) if b] for s in mem.selections}


def _proxies(lod):
    out = {}
    for s in lod.selections:
        if not s.name.lower().startswith('proxy:'):
            continue
        pts = VT._sel_points(lod, s.name)
        if len(pts) == 3:
            out[s.name[6:]] = pts
    return out


def _wheel_size(ctx, model_path):
    model = ctx.read_p3d(_game_path(model_path))
    W = np.array(_visual(_lods(model)).points, float)
    return {'radius': float(np.sqrt(W[:, 1] ** 2 + W[:, 2] ** 2).max()), 'width': float(np.ptp(W[:, 0]))}


def _physics_radius(values):
    """Radius the physics uses for an undamaged wheel: the first entry of radiusByDamage, else radius."""
    by_damage = values.get('radiusByDamage')
    if isinstance(by_damage, list) and len(by_damage) >= 2:
        return float(by_damage[1])
    return float(values.get('radius', 0.35))


# ------------------------------------------------------------------------------------------- cars

def _car(ctx, cls, cfg):
    values = _values(cfg, cls)
    full = VT.resolve(cfg, cls)
    model_path = values.get('model')
    if not model_path:
        raise RuntimeError("%s has no model in the config" % cls)
    real_model = ctx.resolve(_game_path(model_path))
    if not real_model:
        raise FileNotFoundError("Model of %s not found: %s" % (cls, model_path))

    script = _script(ctx, CAR_SCRIPTS, cls)

    # --- the model: memory points, proxies, seats, wheels
    model = ctx.read_p3d(real_model)
    lods = _lods(model)
    visual = _visual(lods)
    geo = lods['GEOMETRY']
    mem = lods['MEMORY']
    view = lods.get('VIEW_GEOMETRY')
    memory = _memory(mem)
    proxies = _proxies(visual)

    # Crew: the driver is crew_driver, the others crew_cargo by position (the codriver in front, then cargo1 on
    # the driver side +x and cargo2). Cars whose back seats are reached by folding the front ones keep two roles.
    crew_classes = [name.lower() for name in full['classes'].get('Crew', {}).get('classes', {})]
    roles = [CREW_ROLES[name] for name in crew_classes if name in CREW_ROLES] or ['driver', 'codriver']
    if re.search(r'GetAnimationPhase\(\s*"Seat', _method(script, 'CrewCanGetThrough')):
        roles = [role for role in roles if role in ('driver', 'codriver')]

    crew = {}
    driver = next(((p, t) for p, t in proxies.items() if 'crew_driver' in p.lower()), None)
    if driver is None:
        raise RuntimeError("%s has no driver proxy" % cls)
    crew['driver'] = driver[1]
    paths = {'driver': driver[0]}
    cargo = sorted(((p, t) for p, t in proxies.items() if 'crew_cargo' in p.lower()), key=lambda pt: np.mean(np.array(pt[1])[:, 2]))
    others = [role for role in roles if role != 'driver']
    if 'codriver' in others and cargo:
        p, t = cargo.pop(0)
        crew['codriver'] = t
        paths['codriver'] = p
    for p, t in sorted(cargo, key=lambda pt: -np.mean(np.array(pt[1])[:, 0])):
        role = next((r for r in others if r not in crew), None)
        if role:
            crew[role] = t
            paths[role] = p
    roles = [role for role in roles if role in crew]

    parts = {p: t for p, t in proxies.items() if any(word in p.lower() for word in VT.PART_WORDS)}

    seats = {}
    for role in roles:
        a, b = 'seat_' + role, 'seatback_' + role
        seat = VT._sel_points(geo, a, False) or (VT._sel_points(view, a, False) if view is not None else [])
        back = VT._sel_points(geo, b, False)
        if seat and back:
            seats[role] = {'seat': VT._box(seat), 'back': VT._box(back)}
        else:
            # No separate cushion and backrest (the Olga has one box per seat): the cushion from the crew proxy
            # origin as on the Niva (the origin is at cushion height, 7 cm in front of the backrest)
            x, y, z = np.array(crew[role][1])
            seats[role] = {'seat': [[x - 0.26, y - 0.38, z - 0.45], [x + 0.26, y, z + 0.07]], 'back': [[x - 0.26, y, z + 0.07], [x + 0.26, y + 0.6, z + 0.22]]}

    wheels = {}
    land = {}
    for key in WHEEL_KEYS:
        axis = memory.get('wheel_%s_axis' % key) or memory.get('axis_wheel_%s' % key)
        if axis:
            wheels[key] = np.mean(np.array(axis), 0).tolist()
        pts = VT._sel_points(geo, 'wheel_%s_damper_land' % key, False)
        if pts:
            land[key] = pts
    if len(wheels) != 4:
        raise RuntimeError("%s does not have 4 wheel axes in its Memory LOD" % cls)

    # --- wheel class and model, through the slot of the front wheel on the codriver side
    attachments = [str(item) for item in values.get('attachments', [])]
    wheel_slot = next((item for item in attachments if 'wheel' in item.lower() and item.lower().endswith('_2_1')), None)
    wheel_class = _class_for_slot(cfg, wheel_slot, 'CarWheel') if wheel_slot else None
    if not wheel_class:
        raise RuntimeError("%s: no wheel class found for its wheel slots" % cls)
    wheel_values = _values(cfg, wheel_class)
    wheel_ruined = wheel_class + '_Ruined' if wheel_class + '_Ruined' in cfg else next(
        (name for name in cfg if name.lower().endswith('_ruined') and wheel_class.lower() in _chain(cfg, name)), wheel_class)
    wheel_visual = _wheel_size(ctx, wheel_values['model'])

    # --- doors, hood and trunk: the script maps slots and selections to animation sources, the model has the angles
    anims, odol_mass = _read_odol(real_model)
    slot_source = dict(re.findall(r'case\s+"(\w+)"\s*:\s*return\s+TranslateAnimationPhaseToCarDoorState\(\s*"(\w+)"\s*\)', _method(script, 'GetCarDoorsState')))
    selection_source = {sel: src for sel, src in re.findall(r'case\s+"(\w+)"\s*:\s*return\s+"(\w+)"', _method(script, 'GetAnimSourceFromSelection'))
                        if sel.lower().startswith('doors_')}
    roles_by_source = {src.lower(): role for role, src in VT.DOOR_SOURCES.items()}
    doors = {}
    for slot, source in slot_source.items():
        role = roles_by_source.get(source.lower())
        selection = next((sel for sel, src in selection_source.items() if src.lower() == source.lower()), None)
        part = _class_for_slot(cfg, slot, 'CarDoor')
        if not role or not selection or not part:
            continue
        # How far it opens: the vanilla rotation, summed over its stages (the Olga opens a door in three).
        # The direction is the fit's own: opening_hinge() orders the hinge points the same for every car.
        stages = [a for a in anims if a[0] in ROTATIONS and a[2].lower() == source.lower()
                  and a[1].replace('_', '').lower().startswith(source.lower())]
        swing = sum(abs(a[4] - a[3]) for a in stages) or 1.3962634
        angle = DOOR_SIGN[role] * min(max(swing, 0.5), 1.75)
        doors[role] = [selection, slot, part, round(angle, 7)]

    # --- script data: sounds, lights, horn, engine, camera, seat animations
    lights = re.findall(r'RegisterLight\(\s*"(Front|Rear)"\s*,\s*new\s+VehicleLightData\(\s*new\s+(\w+)\(', script)
    lights = dict(lights)
    horn = dict(re.findall(r'RegisterSound\(\s*VehicleHornMode\.(SHORT|LONG)\s*,\s*"(\w+)"', script))
    engine = re.search(r'SetEnginePos\(\s*"([^"]+)"', script)
    instance = re.search(r'VehicleAnimInstances\.(\w+)', _method(script, 'GetAnimInstance'))
    camera = _returned(script, 'GetTransportCameraDistance')
    glow = _returned(script, 'IsVitalGlowPlug')
    seat_types = dict(re.findall(r'case\s+(\d+)\s*:\s*return\s+DayZPlayerConstants\.(\w+)', _method(script, 'GetSeatAnimationType')))
    crew_order = [CREW_ROLES.get(name) for name in crew_classes]
    seat_anim = {}
    for index, role in enumerate(crew_order):
        if role in roles and str(index) in seat_types:
            seat_anim[role] = seat_types[str(index)]

    # --- suspension travel per axle, from the config
    axles = full['classes'].get('SimulationModule', {}).get('classes', {}).get('Axles', {}).get('classes', {})
    suspension = {}
    for axle, key in (('Front', 'front'), ('Rear', 'rear')):
        values_s = axles.get(axle, {}).get('classes', {}).get('Suspension', {}).get('values', {})
        suspension[key] = {'up': float(values_s.get('travelMaxUp', 0.1)), 'down': float(values_s.get('travelMaxDown', 0.1))}

    door_slots = {item[1].lower() for item in doors.values()}
    engine_parts = [item for item in attachments if 'wheel' not in item.lower() and item.lower() not in door_slots and item not in slot_source]

    vanilla = {
        'wheel_class': wheel_class,
        'wheel_ruined': wheel_ruined,
        'anim_instance': instance.group(1) if instance else 'HATCHBACK',
        'camera': float(camera) if camera else 4.0,
        'engine_pos': engine.group(1) if engine else '0 0.7 1.4',
        'label': VT.LABELS.get(cls, cls),
        'sounds': _sounds(_method(script, cls) or script),
        'horn': [horn.get('SHORT', ''), horn.get('LONG', '')],
        'lights': [lights.get('Front', 'OffroadHatchbackLightProfileFront'), lights.get('Rear', 'OffroadHatchbackLightProfileRear')],
        'glow_plug': (glow or '').lower() == 'true',
        'suspension': suspension,
        'wheel_cfg': {'radius': _physics_radius(wheel_values), 'width': float(wheel_values.get('width', 0.17)), 'weight': float(wheel_values.get('weight', 15000))},
        'crew_proxy': {role: re.sub(r'\.\d+$', '', os.path.basename(paths[role].replace('\\', '/'))) for role in roles},
        'parts': list(VT.PART_WORDS),
        'required': list(VT.REQUIRED),
        'doors': doors,
        'seat_anim': seat_anim,
        'attachments': engine_parts,
    }

    V = np.array(visual.points, float)
    template = {
        'class': cls, 'label': vanilla['label'], 'mass': float(sum(geo.mass)) if geo.mass else (odol_mass or 1300.0),
        'memory': memory, 'parts': parts, 'crew': {role: crew[role] for role in roles}, 'crew_paths': {role: paths[role] for role in roles},
        'seats': seats, 'wheels': wheels, 'damper_land': land, 'wheel_visual': wheel_visual,
        'visual_box': [V.min(0).tolist(), V.max(0).tolist()],
        'geometry_props': [list(p) for p in geo.properties if p[0].lower() != 'author'],
        'vanilla': vanilla,
        'config': {k: full['classes'][k] for k in ('SimulationModule', 'AnimationSources', 'Cargo', 'ObstacleGenerator') if k in full['classes']},
        'config_values': {k: full['values'][k] for k in ('fuelCapacity', 'fuelConsumption', 'brakeFluidCapacity', 'oilCapacity', 'coolantCapacity') if k in full['values']},
    }

    # The fit code takes axles Front / Rear with Left / Right wheels
    sim_axles = template['config'].get('SimulationModule', {}).get('classes', {}).get('Axles', {}).get('classes', {})
    if sorted(sim_axles) != ['Front', 'Rear'] or any(sorted(sim_axles[a].get('classes', {}).get('Wheels', {}).get('classes', {})) != ['Left', 'Right'] for a in sim_axles):
        raise RuntimeError("%s is not a two axle, four wheel car" % cls)

    return template


@library.builder("vehicles", "Car templates",
                 "Each vanilla car: memory points, crew and seats, wheels, doors, suspension, driving config and the "
                 "data of its script (sounds, lights, horn). Read from P:\\DZ\\vehicles\\wheeled and P:\\scripts",
                 ["vehicle_templates.json"], order=30)
def build_vehicles(ctx):
    cfg, _patches = _parse_config(ctx, WHEELED + r"\config.cpp")
    lib = {}
    errors = []
    for cls in VT.LABELS:
        if cls not in cfg:
            continue
        try:
            lib[cls] = _car(ctx, cls, cfg)
            ctx.log("  %s: %d crew, %d doors" % (cls, len(lib[cls]['crew']), len(lib[cls]['vanilla']['doors'])))
        except Exception as error:
            errors.append("%s: %s" % (cls, error))
            ctx.log("  %s skipped: %s" % (cls, error))

    if not lib:
        raise RuntimeError("No vanilla car could be read. " + "; ".join(errors))

    library.save_json("vehicle_templates.json", lib)


# -------------------------------------------------------------------------------------- motorbikes

def _rider_anm(ctx, model_path):
    """Game path of the vanilla steering pose clip of a motorbike (p_<model>_driver_steering_pose.anm)."""
    stem = os.path.splitext(os.path.basename(model_path.replace('\\', '/')))[0].lower()
    wanted = "p_%s_driver_steering_pose.anm" % stem
    root = ctx.resolve(RIDER_ANIMS)
    if not root:
        return ""
    for folder, _dirs, files in os.walk(root):
        for name in files:
            if name.lower() == wanted:
                return _game_path(os.path.relpath(os.path.join(folder, name), ctx.root))
    return ""


def _moto(ctx, cls, cfg):
    values = _values(cfg, cls)
    full = VT.resolve(cfg, cls)
    model_path = values.get('model')
    real_model = ctx.resolve(_game_path(model_path or ''))
    if not real_model:
        raise FileNotFoundError("Model of %s not found: %s" % (cls, model_path))
    script = _script(ctx, MOTO_SCRIPTS, cls)

    model = ctx.read_p3d(real_model)
    lods = _lods(model)
    vis = _visual(lods)
    geo = lods['GEOMETRY']
    mem = lods['MEMORY']
    memory = _memory(mem, lower=True)
    V = np.array(vis.points, float)
    # The proxy triangles are up to 2 m long (proxy arm): they are not part of the outline of the bike
    body = V[(V[:, 1] < 1.6) & (V[:, 2] > -1.3)]

    crew = {}
    for role, suffix in (('driver', '.001'), ('codriver', '.002')):
        path, tri = MT._proxy(vis, '\\dz\\vehicles\\wheeled\\proxies\\crew_driver' + suffix)
        if tri is None:
            raise RuntimeError("%s has no %s proxy" % (cls, role))
        crew[role] = {'path': path, 'tri': tri}

    parts = {}
    for key in ('replacement_headlight', 'sparkplug'):
        for s in vis.selections:
            n = s.name.lower()
            if n.startswith('proxy:') and key in n:
                fids = [i for i, b in enumerate(s.face_selected) if b]
                if len(fids) == 1:
                    parts[s.name[6:]] = [list(map(float, vis.points[v])) for v in vis.faces[fids[0]].vertices]

    # Grips: the brake and clutch levers at the ends of the handlebar, the rider's hands hold them
    grips = [Q.mean(0) for Q in (MT._sel(vis, name) for name in ('brakelever', 'clutchlever')) if Q is not None]
    if not grips:
        raise RuntimeError("%s: no brakelever / clutchlever selection" % cls)
    G = np.array(grips)
    grip = [float(np.abs(G[:, 0]).mean()), float(G[:, 1].mean()), float(G[:, 2].mean())]
    sz = memory['seat_driver'][0][2]
    seat = [0.0, MT._seat_top(body, sz), float(sz)]

    attachments = [str(item) for item in values.get('attachments', [])]
    wheels = {}
    wv = {}
    wheel_cfg = {}
    wheel_class = {}
    for k in ('1', '2'):
        wheels[k] = np.mean(np.array(memory['wheel_%s_axis' % k]), 0).tolist()
        slot = next((item for item in attachments if item.lower().endswith('_wheel_' + k)), None)
        wc = _class_for_slot(cfg, slot, 'CarWheel') if slot else None
        if not wc:
            raise RuntimeError("%s: no wheel class for wheel %s" % (cls, k))
        wheel_class[k] = wc
        wvalues = _values(cfg, wc)
        wv[k] = _wheel_size(ctx, wvalues['model'])
        wheel_cfg[k] = {'radius': float(wvalues.get('radius', 0.3)), 'width': float(wvalues.get('width', 0.05))}

    sim = full['classes'].get('SimulationModule', {'values': {}, 'classes': {}})
    wcls = sim.get('classes', {}).get('Wheels', {}).get('classes', {})
    travel = {}
    for k, side in (('1', 'Front'), ('2', 'Rear')):
        s = wcls.get(side, {}).get('classes', {}).get('Suspension', {}).get('values', {})
        travel[k] = {'up': float(s.get('travelMaxUp', 0.1)), 'down': float(s.get('travelMaxDown', 0.05))}

    # The rear swing arm angles of the vanilla model.cfg (the fit scales them to its own arm length)
    anims, odol_mass = _read_odol(real_model)
    arm = next((a for a in anims if a[0] in ROTATIONS and a[1].lower() == 'damper_2'), None) or \
        next((a for a in anims if a[0] in ROTATIONS and a[2].lower() == 'damperback'), None)
    damper2 = [arm[3], arm[4]] if arm else [-0.34912965, 0.52361065]

    # The front damper axis needs two points; a conversion can merge them (Motorbike_01). The direction of the
    # damper_1 translation is the same vector, so the second point is rebuilt from it.
    axis = memory.get('damper_1_axis') or []
    if len({tuple(round(v, 5) for v in p) for p in axis}) < 2:
        slide = next((a for a in anims if a[0] in TRANSLATIONS and a[1].lower() == 'damper_1' and a[5]), None)
        if axis and slide:
            memory['damper_1_axis'] = [list(axis[0]), (np.array(axis[0]) + np.array(slide[5])).tolist()]
        else:
            raise RuntimeError("%s: the front damper axis has no direction" % cls)

    # Light selections the script switches by their index in hiddenSelections
    hidden = [str(item).lower() for item in values.get('hiddenSelections', [])]
    light_index = {}
    for key, selection in (('front', 'lights_front'), ('rear', 'lights_rear'), ('brake', 'lights_brake')):
        if selection in hidden:
            light_index[key] = hidden.index(selection)
    for key, name in (('front', 'FrontOn'), ('brake', 'BrakeOn')):
        match = re.search(r'RegisterSelection\(\s*"%s"\s*,\s*\{\s*new\s+VehicleLightSelectionData\(\s*(\d+)' % name, script)
        if match:
            light_index[key] = int(match.group(1))
    count = max([len(hidden)] + [index + 1 for index in light_index.values()])
    free = [index for index in range(count + 3) if index not in light_index.values()]
    for key in ('front', 'rear', 'brake'):
        if key not in light_index:
            light_index[key] = free.pop(0)
    count = max(count, max(light_index.values()) + 1)

    engine = re.search(r'SetEnginePos\(\s*"([^"]+)"', script)
    instance = re.search(r'VehicleAnimInstances\.(\w+)', _method(script, 'GetAnimInstance'))
    camera = _returned(script, 'GetTransportCameraDistance')
    offset = _returned(script, 'GetTransportCameraOffset')
    seat_anim = 'seatdriver' in {name.lower() for name in full['classes'].get('AnimationSources', {}).get('classes', {})}

    label = MT.LABELS.get(cls, cls)
    vanilla = {
        'wheel_class': wheel_class, 'label': label,
        'anim_instance': instance.group(1) if instance else 'MOTO2',
        'camera': float(camera) if camera else 3.0,
        'camera_offset': list(_vector(offset)) if offset else [0.0, 1.4, -0.3],
        'engine_pos': list(_vector(engine.group(1))) if engine else [0.0, 0.5, 0.0],
        'required': list(MT.REQUIRED),
        'light_index': light_index, 'hidden_count': count,
        'seat_anim': seat_anim,
    }
    return {
        'class': cls, 'kind': 'moto', 'label': label,
        'mass': float(sum(geo.mass)) if geo.mass else (odol_mass or 100.0),
        'memory': memory, 'crew': crew, 'parts': parts, 'grip': grip, 'seat': seat, 'wheels': wheels,
        'wheel_visual': wv, 'wheel_cfg': wheel_cfg, 'travel': travel,
        'visual_box': [body.min(0).tolist(), body.max(0).tolist()],
        'geometry_props': [list(p) for p in geo.properties if p[0].lower() != 'author'],
        'damper2_angles': damper2,
        'rider_anm': _rider_anm(ctx, model_path),
        'vanilla': vanilla,
        'config': {k: full['classes'][k] for k in ('SimulationModule', 'AnimationSources') if k in full['classes']},
        'config_values': {k: full['values'][k] for k in ('fuelCapacity', 'fuelConsumption', 'brakeFluidCapacity', 'oilCapacity', 'coolantCapacity', 'speedGeomActivation') if k in full['values']},
    }


@library.builder("motorbikes", "Motorbike templates",
                 "Each vanilla motorbike: where the rider's hands and pelvis are, steering and suspension axes, wheels, "
                 "driving config and the rider steering pose. Read from P:\\DZ\\vehicles\\singletrack and P:\\scripts",
                 ["moto_templates.json"], order=31)
def build_motorbikes(ctx):
    cfg, _patches = _parse_config(ctx, SINGLETRACK + r"\config.cpp")
    lib = {}
    errors = []
    for cls in MT.LABELS:
        if cls not in cfg:
            continue
        try:
            lib[cls] = _moto(ctx, cls, cfg)
            ctx.log("  %s: rider clip %s" % (cls, lib[cls]['rider_anm'] or "not found"))
        except Exception as error:
            errors.append("%s: %s" % (cls, error))
            ctx.log("  %s skipped: %s" % (cls, error))

    if not lib:
        raise RuntimeError("No vanilla motorbike could be read. " + "; ".join(errors))

    library.save_json("moto_templates.json", lib)
