# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""Creature templates (infected and animals) from vanilla DayZ.

The vanilla library part "creature_templates" (built by fit/vanilla_creatures.py from the user's P:\\DZ)
holds creature_templates.json (skeleton, joints worked out from the vanilla model's bone weights,
model.cfg skeleton, sections, the class a new creature inherits) and creatures/<KEY>.p3d with the
special LODs of the vanilla model (Geometry, Memory, LandContact, View and Fire Geometry, with bone
weights). This module reads them and holds the joint analysis the builder uses.
"""

import os

import numpy as np

from . import library as _library

# key, kind, vanilla class (behaviour, AI and damage zones are inherited from it), model
VANILLA = (
    ('INFECTED_M', 'infected', 'ZmbM_CitizenASkinny_Base', r'DZ\characters\zombies\citizenA_skinny_m.p3d'),
    ('INFECTED_F', 'infected', 'ZmbF_CitizenANormal_Base', r'DZ\characters\zombies\citizenA_normal_f.p3d'),
    ('WOLF', 'animal', 'Animal_CanisLupus', r'DZ\animals\canis_lupus\canis_lupus.p3d'),
    ('BEAR', 'animal', 'Animal_UrsusArctos', r'DZ\animals_bliss\ursus_arctos\ursus_arctos.p3d'),
    ('BOAR', 'animal', 'Animal_SusScrofa', r'DZ\animals\sus_scrofa\sus_scrofa.p3d'),
    ('DEER', 'animal', 'Animal_CervusElaphus', r'DZ\animals\cervus_elaphus\cervus_elaphus.p3d'),
)

LABELS = {
    'INFECTED_M': 'Infected (male)', 'INFECTED_F': 'Infected (female)', 'WOLF': 'Wolf',
    'BEAR': 'Bear', 'BOAR': 'Wild Boar', 'DEER': 'Red Deer',
}

SPECIAL_KEEP = ('GEOMETRY', 'MEMORY', 'LANDCONTACT', 'VIEW_GEOMETRY', 'FIRE_GEOMETRY')


def _p3d():
    from . import p3d as P
    return P


# ---------------------------------------------------------------- joints from weights

def lod_weights(lod, bones):
    """Weight matrix (vertices x bones) from the bone selections of a LOD."""
    V = np.array(lod.points, float); W = np.zeros((len(V), len(bones)))
    index = {b.lower(): i for i, b in enumerate(bones)}
    for s in lod.selections:
        i = index.get(s.name.lower())
        if i is None: continue
        raw = np.frombuffer((s.point_weights + bytes(len(V)))[:len(V)], np.uint8)
        W[:, i] = np.where(raw == 0, 0.0, np.clip(1.0 - (raw.astype(float) - 1) / 255.0, 0, 1))
    return V, W


def reference_rig(V, W, bones, parents):
    """Template skeleton from the weighted bones only: effective parent, joint (start of the bone) and leaf tip."""
    names = [b.lower() for b in bones]; par = [p.lower() for p in parents]; idx = {b: i for i, b in enumerate(names)}
    live = {b for i, b in enumerate(names) if W[:, i].sum() > 1e-3}

    def eff_parent(b):
        p = par[idx[b]]
        while p and p not in live: p = par[idx[p]] if p in idx else ''
        return p

    rig = {}
    for b in names:
        if b not in live: continue
        i = idx[b]; w = W[:, i]; p = eff_parent(b)
        if p:
            m = np.minimum(w, W[:, idx[p]])
            if (m > 0.05).sum() >= 3: joint = (V * m[:, None]).sum(0) / m.sum()
            else:
                pc = (V * W[:, idx[p]][:, None]).sum(0) / W[:, idx[p]].sum(); k = np.where(w > 0)[0]
                d = np.linalg.norm(V[k] - pc, axis=1); joint = V[k[d <= np.quantile(d, 0.15)]].mean(0)
        else: joint = (V * w[:, None]).sum(0) / w.sum()
        rig[b] = {'parent': p, 'joint': [float(x) for x in joint]}
    children = {}
    for b, r in rig.items():
        if r['parent']: children.setdefault(r['parent'], []).append(b)
    for b, r in rig.items():
        own = V[W[:, idx[b]] >= 0.5]
        if not len(own): own = V[W[:, idx[b]] > 0]
        j = np.array(r['joint']); c = own.mean(0); d = c - j
        if np.linalg.norm(d) < 1e-6: tip = c
        else:
            d = d / np.linalg.norm(d); t = (own - j) @ d; tip = own[t >= np.quantile(t, 0.95)].mean(0)
        r['tip'] = [float(x) for x in tip]; r['children'] = sorted(children.get(b, []))
    return rig


# ---------------------------------------------------------------- the library

def library():
    """{key: template} (raises library.LibraryMissing with a readable message when not built)."""
    return _library.load_json("creature_templates.json", key="creature_templates")


def special_lods(key):
    path = _library.path("creatures/%s.p3d" % key)
    if not os.path.isfile(path):
        raise _library.LibraryMissing("The vanilla library has no special LODs for %s. Rebuild \"Creature templates\" "
                                      "in the DayZ tab > Paths & Vanilla Library" % LABELS.get(key, key))
    return _p3d().read_p3d(path)


def infected_special():
    """(fit.p3d model with Geometry, Memory, View and Fire Geometry of a vanilla infected, info dict).

    info: 'source' (game path), 'lods', 'reference_min' / 'reference_max' (bounds of that infected's
    body in Blender axes; map them onto another humanoid's bounds to fit the LODs to it)."""
    info = _library.load_json("InfectedSpecialLODs.json", key="infected_special_lods")
    return _p3d().read_p3d(_library.path("InfectedSpecialLODs.p3d")), info


def template_items(_self=None, _context=None):
    try: keys = [k for k, *_rest in VANILLA if k in library()]
    except Exception: keys = [v[0] for v in VANILLA]
    return [(k, LABELS.get(k, k), '') for k in keys]


__all__ = ('VANILLA', 'LABELS', 'library', 'special_lods', 'infected_special', 'reference_rig', 'lod_weights', 'template_items')
