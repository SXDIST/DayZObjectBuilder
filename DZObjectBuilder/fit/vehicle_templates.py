# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""Vanilla cars as templates: memory points, crew, seats, wheels, suspension, mass.

The library file vehicle_templates.json is built on the user's machine from their own unpacked game data
(fit/vanilla_vehicles.py reads P:\\DZ\\vehicles\\wheeled and the vanilla car scripts under P:\\scripts\\4_World).
Coordinates are P3D as the fit modules write them: x = driver side (+), y up, z = front (-).
The driving config (engine, gearbox, sounds) is inherited from the template in config.cpp; the library only
carries what is needed to seat the new model on it.

A template entry:
  class, label, mass, memory {name: [points]}, parts {proxy path: triangle}, crew {role: triangle},
  crew_paths {role: proxy path}, seats {role: {seat: box, back: box}}, wheels {1_1: centre, ...},
  damper_land {key: points}, wheel_visual {radius, width}, visual_box, geometry_props,
  vanilla {wheel_class, wheel_ruined, anim_instance, camera, engine_pos, label, sounds, horn, lights,
           glow_plug, suspension, wheel_cfg, crew_proxy, parts, required, doors, seat_anim, attachments},
  config {SimulationModule, AnimationSources, Cargo, ObstacleGenerator}, config_values."""
import numpy as np


# Human names of the vanilla cars (the config only has stringtable keys)
LABELS = {
    'OffroadHatchback': 'Niva (Offroad Hatchback)',
    'CivilianSedan': 'Olga 24 (Civilian Sedan, 4 doors)',
    'Hatchback_02': 'Gunter 2 (Hatchback 02, 4 doors)',
    'Sedan_02': 'Sarka 120 (Sedan 02, 4 doors)',
    'Offroad_02': 'M1025 (Offroad 02, 4 doors)',
}

# Engine part proxies of the visual LOD that move over to the new car
PART_WORDS = ('battery_car', 'radiator_car', 'sparkplug', 'glowplug', 'replacement_headlight')

# Addons every generated car needs
REQUIRED = ('DZ_Data', 'DZ_Vehicles_Wheeled', 'DZ_Vehicles_Parts', 'DZ_Sounds_Effects')

# Door role -> animation source of the vanilla car scripts
DOOR_SOURCES = {'driver': 'DoorsDriver', 'codriver': 'DoorsCoDriver', 'cargo1': 'DoorsCargo1', 'cargo2': 'DoorsCargo2',
                'hood': 'DoorsHood', 'trunk': 'DoorsTrunk'}


def _sel_points(lod, name, faces_first=True):
    s = next((x for x in lod.selections if x.name.lower() == name.lower()), None)
    if s is None:
        return []
    fids = [i for i, b in enumerate(s.face_selected) if b]
    # A proxy (one face): vertex order as in vanilla, it decides the rotation of the frame
    if faces_first and len(fids) == 1 and len(lod.faces[fids[0]].vertices) == 3:
        return [list(map(float, lod.points[i])) for i in lod.faces[fids[0]].vertices]
    ids = sorted({v for f in fids for v in lod.faces[f].vertices}) if (fids and faces_first) else [i for i, b in enumerate(s.point_weights) if b]
    return [list(map(float, lod.points[i])) for i in ids]


def _box(points):
    P = np.array(points, float)
    return [P.min(0).tolist(), P.max(0).tolist()]


def _merge(base, node, siblings):
    """A config class with everything inherited: values and nested classes (Front: Front = the same class of the
    parent, damper_2_1: damper_1_1 = a sibling)."""
    out = {'values': dict((base or {}).get('values', {})), 'classes': {k: v for k, v in (base or {}).get('classes', {}).items()}}
    out['values'].update(node.get('values', {}))
    for name, child in node.get('classes', {}).items():
        if child.get('external'):
            continue
        parent = child.get('parent')
        if parent == name:
            b = (base or {}).get('classes', {}).get(name)
        elif parent:
            b = out['classes'].get(parent)
        else:
            b = None
        out['classes'][name] = _merge(b, child, out['classes'])
    return out


def resolve(classes, name):
    node = classes.get(name)
    if not node:
        return {'values': {}, 'classes': {}}
    base = resolve(classes, node['parent']) if node.get('parent') and node['parent'] != name else None
    return _merge(base, node, classes)


def to_cpp(name, node, depth):
    """Back to config text, without inheritance (binarize does not know the vanilla classes)."""
    t = '\t' * depth
    lines = [f'{t}class {name}', f'{t}{{']

    def val(v):
        if isinstance(v, list):
            return '{' + ', '.join(val(x) for x in v) + '}'
        if isinstance(v, str):
            return f'"{v}"'
        if isinstance(v, float):
            return ('%.6f' % v).rstrip('0').rstrip('.') if v != int(v) else '%.1f' % v
        return str(v)

    for k, v in node['values'].items():
        lines.append(f'{t}\t{k}{"[]" if isinstance(v, list) else ""} = {val(v)};')
    for k, c in node['classes'].items():
        lines += to_cpp(k, c, depth + 1)
    lines.append(f'{t}}};')
    return lines


def load_library(path=None):
    """{class: template} of the vanilla cars. Raises library.LibraryMissing (a readable message) when the vanilla
    library has not been built yet."""
    if path:
        import json
        with open(path, encoding='utf-8') as handle:
            return json.load(handle)
    from . import library
    return library.load_json('vehicle_templates.json', key='vehicles')


def available():
    """The car templates, or {} when the library is not built."""
    try:
        return load_library()
    except Exception:
        return {}


__all__ = ('LABELS', 'PART_WORDS', 'REQUIRED', 'DOOR_SOURCES', 'load_library', 'available', 'resolve', 'to_cpp')
