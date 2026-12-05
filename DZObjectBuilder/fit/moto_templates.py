# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""Vanilla motorbikes (DayZ 1.30) as templates: where the vanilla rider has hands and pelvis, steering and damper
axes, wheels, driving config.

The library file moto_templates.json is built on the user's machine (fit/vanilla_vehicles.py) from
P:\\DZ\\vehicles\\singletrack and the vanilla motorbike scripts.
The rider on a motorbike is held by the player animation (VehicleAnimInstances.MOTO1 / MOTO2) relative to the crew
proxy, which sits almost on the ground in vanilla. Hands, pelvis and legs are therefore fixed relative to the proxy
and the vanilla bike is built exactly around them: the grips (brakelever / clutchlever) and the top of the seat
are the target points the fit puts the new motorbike on.

Coordinates are P3D as the fit modules write them: x = side, y up, z = front (-).

A template entry:
  class, kind ('moto'), label, mass, memory, crew {driver/codriver: {path, tri}}, parts {proxy path: triangle},
  grip, seat, wheels {1, 2}, wheel_visual, wheel_cfg, travel, visual_box, geometry_props, damper2_angles,
  rider_anm (game path of the steering pose clip), vanilla {wheel_class, label, anim_instance, camera,
  camera_offset, engine_pos, required, light_index, hidden_count, seat_anim}, config, config_values."""
import numpy as np


LABELS = {
    'Motorbike_02_ColorBase': 'Large motorbike (Motorbike_02)',
    'Motorbike_01_ColorBase': 'Small motorbike (Motorbike_01)',
}

REQUIRED = ('DZ_Data', 'DZ_Vehicles_Wheeled', 'DZ_Vehicles_Singletrack', 'DZ_Vehicles_Parts', 'DZ_Sounds_Effects')


def _sel(lod, name):
    s = next((x for x in lod.selections if x.name.lower() == name.lower()), None)
    if s is None:
        return None
    ids = [i for i, b in enumerate(s.point_weights) if b]
    if not ids:
        fids = [i for i, b in enumerate(s.face_selected) if b]
        ids = sorted({v for f in fids for v in lod.faces[f].vertices})
    return np.array([lod.points[i] for i in ids], float) if ids else None


def _proxy(lod, prefix):
    for s in lod.selections:
        if not s.name.lower().startswith('proxy:' + prefix.lower()):
            continue
        fids = [i for i, b in enumerate(s.face_selected) if b]
        if len(fids) == 1 and len(lod.faces[fids[0]].vertices) == 3:
            return s.name[6:], [list(map(float, lod.points[v])) for v in lod.faces[fids[0]].vertices]
    return None, None


def _seat_top(V, z, half=0.05, width=0.06):
    """Top of the seat where the pelvis is: the highest point in the middle of the bike in a band around z."""
    m = (np.abs(V[:, 0]) < width) & (np.abs(V[:, 2] - z) < half)
    return float(V[m, 1].max()) if m.any() else None


def load_library(path=None):
    """{class: template} of the vanilla motorbikes. Raises library.LibraryMissing when the library is not built."""
    if path:
        import json
        with open(path, encoding='utf-8') as handle:
            return json.load(handle)
    from . import library
    return library.load_json('moto_templates.json', key='motorbikes')


def available():
    """The motorbike templates, or {} when the library is not built."""
    try:
        return load_library()
    except Exception:
        return {}


__all__ = ('LABELS', 'REQUIRED', 'load_library', 'available')
