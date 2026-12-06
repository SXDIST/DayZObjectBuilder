# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""A creature (infected, animal) on a vanilla DayZ skeleton.

1. Skeleton analysis (the same for the downloaded model and the vanilla template): legs, spine, head, arms, fingers, tail, rest.
2. Fitting: every bone of the model is moved, turned and stretched onto the matching stretch of the vanilla skeleton,
   the mesh follows through the model's own weights (smooth transitions), so it sits in the pose and proportions of the template.
3. Weights: which body part a vertex belongs to comes from the original weights, within the part it is split onto the vanilla
   bones by position.
4. P3D: visual LODs from the fitted model + the special LODs of the vanilla template, model.cfg, config.cpp.
"""

import math
import os
import re
import tempfile

import numpy as np

from . import creature_templates as CT

UP = np.array((0.0, 0.0, 1.0))
# template bones that are not body (weapons, props, corrective bones without a counterpart)
SKIP_TEMPLATE = re.compile(r'^(launcher|weapon|turningaxis|headcutscene|pin_lookat|camera|prop.*|.*extra)$')
HINTS = (
    ('jaw', re.compile(r'jaw|mouth|chin|mandible')), ('tongue', re.compile(r'tongue')),
    ('ear', re.compile(r'(^|[^a-z])ear|^[lr]ear|ear[_.]?[lr]?$')), ('eye', re.compile(r'eye(?!lid|brow)')),
    ('nose', re.compile(r'nose|snout')), ('lid', re.compile(r'lid')),
)
HEAD_NAME = re.compile(r'head(?!.*(end|top|nub|tip|_?\d*$x))')
TAIL_NAME = re.compile(r'tail')
MAX_INFLUENCES = 4


def to_bl(p):
    return np.array((p[0], p[2], p[1]), float)


def _unit(v):
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-12 else v * 0.0


def _rotation(a, b):
    """Smallest rotation turning direction a into direction b (3x3)."""
    a = _unit(a); b = _unit(b); v = np.cross(a, b); c = float(a @ b); s = float(np.linalg.norm(v))
    if s < 1e-9:
        if c > 0: return np.eye(3)
        axis = _unit(np.cross(a, (1.0, 0.0, 0.0) if abs(a[0]) < 0.9 else (0.0, 1.0, 0.0)))
        return 2.0 * np.outer(axis, axis) - np.eye(3)
    k = np.array(((0, -v[2], v[1]), (v[2], 0, -v[0]), (-v[1], v[0], 0))) / s
    return np.eye(3) + math.sin(math.atan2(s, c)) * k + (1 - c) * (k @ k)


# ---------------------------------------------------------------- skeleton as a tree

class Rig:
    """Bone tree: joint (start of the bone), parent, children; the vertices a bone drives (for the tips)."""

    def __init__(self, joints, parents, owned=None, names=None):
        self.j = {b: np.asarray(p, float) for b, p in joints.items()}
        self.parent = {b: (p if p in joints else '') for b, p in parents.items() if b in joints}
        self.children = {b: [] for b in self.j}
        for b, p in self.parent.items():
            if p: self.children[p].append(b)
        self.owned = owned or {}
        self.name = names or {b: b.lower() for b in self.j}

    def up(self, b):
        out = [b]
        while self.parent.get(b): b = self.parent[b]; out.append(b)
        return out

    def depth(self, b): return len(self.up(b)) - 1

    def lca(self, bones):
        common = None
        for b in bones:
            path = self.up(b); common = path if common is None else [x for x in common if x in set(path)]
        return common[0] if common else None

    def down(self, a, b):
        path = self.up(b)
        return list(reversed(path[:path.index(a) + 1])) if a in path else [b]

    def subtree(self, b):
        out = [b]; i = 0
        while i < len(out): out += self.children[out[i]]; i += 1
        return out

    def leaves(self, among=None):
        among = among or self.j
        return [b for b in among if not self.children[b]]

    def tip(self, b, direction=None):
        """End of a bone: the vertices of the bone farthest from the joint (or along direction)."""
        own = self.owned.get(b)
        j = self.j[b]
        if own is None or not len(own):
            kids = self.children[b]
            return np.mean([self.j[k] for k in kids], 0) if kids else j
        d = _unit(own.mean(0) - j) if direction is None else _unit(np.asarray(direction, float))
        if not d.any(): return own.mean(0)
        t = (own - j) @ d
        return own[t >= np.quantile(t, 0.95)].mean(0)


def template_rig(entry):
    """Template tree from the body bones only (no weapons, props or corrective bones), in Blender coordinates."""
    rig = entry['rig']; keep = {b for b in rig if not SKIP_TEMPLATE.match(b)}

    def parent(b):
        p = rig[b]['parent']
        while p and p not in keep: p = rig[p]['parent'] if p in rig else ''
        return p

    joints = {b: to_bl(rig[b]['joint']) for b in keep}; parents = {b: parent(b) for b in keep}
    r = Rig(joints, parents)
    r.fixed_tip = {b: to_bl(rig[b]['tip']) for b in keep}
    return r


# ---------------------------------------------------------------- skeleton analysis

def _hint(name):
    for key, rx in HINTS:
        if rx.search(name): return key
    return ''


def classify(rig, tips):
    """Splits a skeleton into chains. tips(b, direction=None) -> end of bone b. Returns a dict with the type, directions and chains."""
    leaves = rig.leaves(); T = {b: tips(b) for b in leaves}
    zmin = min(float(t[2]) for t in T.values()); zmax = max(float(t[2]) for t in T.values()); H = max(zmax - zmin, 1e-6)
    feet = [b for b in leaves if T[b][2] < zmin + 0.12 * H]
    groups = []
    for b in sorted(feet, key=lambda x: rig.depth(x)):
        for g in groups:  # toes of one foot: a common ancestor low down and tips close together
            a = rig.lca(g + [b])
            near = min(float(np.linalg.norm((T[b] - T[x])[:2])) for x in g) < 0.3 * H
            close = a is not None and all(rig.depth(x) - rig.depth(a) <= 2 for x in g + [b])  # heel/toe: a common foot bone
            if a is not None and close and rig.j[a][2] < zmin + 0.35 * H and near: g.append(b); break
        else: groups.append([b])
    if len(groups) not in (2, 4):
        raise RuntimeError(f'Cannot tell the legs: {len(groups)} limbs reach the ground (expected 2 or 4)')
    foot = [(rig.lca(g) if len(g) > 1 else g[0], np.mean([T[x] for x in g], 0), g) for g in groups]
    out = {'chains': {}, 'extras': {}, 'H': H, 'zmin': zmin}
    used = set()

    def chain(key, bones, tip):
        bones = [b for b in bones if b not in used]
        if not bones: return
        used.update(bones); out['chains'][key] = {'bones': bones, 'pts': [rig.j[b] for b in bones] + [np.asarray(tip, float)]}

    if len(groups) == 2:
        out['type'] = 'biped'; pelvis = rig.lca([f[0] for f in foot])
        fwd = np.zeros(3)
        for fb, tip, _g in foot:
            v = tip - rig.j[fb]; v[2] = 0; fwd += v
        fwd = _unit(fwd) if np.linalg.norm(fwd) > 1e-6 else np.array((0.0, -1.0, 0.0))
        legs = [('leg', fb, tip) for fb, tip, _g in foot]
    else:
        out['type'] = 'quad'; fb = [f[0] for f in foot]
        pairs = [((0, 1), (2, 3)), ((0, 2), (1, 3)), ((0, 3), (1, 2))]
        best = max(pairs, key=lambda p: rig.depth(rig.lca([fb[p[0][0]], fb[p[0][1]]])) + rig.depth(rig.lca([fb[p[1][0]], fb[p[1][1]]])))
        l0 = rig.lca([fb[best[0][0]], fb[best[0][1]]]); l1 = rig.lca([fb[best[1][0]], fb[best[1][1]]])
        front, back = (best[0], best[1]) if rig.depth(l0) >= rig.depth(l1) else (best[1], best[0])
        chest = rig.lca([fb[front[0]], fb[front[1]]]); pelvis = rig.lca([fb[back[0]], fb[back[1]]])
        if chest == pelvis or pelvis not in rig.up(chest):
            # the front legs do not hang under the pelvis: the spine is the common ancestor
            pelvis = rig.lca([pelvis, chest])
        fwd = rig.j[chest] - rig.j[pelvis]; fwd[2] = 0; fwd = _unit(fwd)
        if not fwd.any(): fwd = np.array((0.0, -1.0, 0.0))
        legs = [('fleg', foot[i][0], foot[i][1]) for i in front] + [('bleg', foot[i][0], foot[i][1]) for i in back]
        out['chest'] = chest
    left = _unit(np.cross(UP, fwd)); out.update(fwd=fwd, left=left, pelvis=pelvis)
    for kind, fb_, tip in legs:
        side = 'l' if (tip - rig.j[pelvis]) @ left > 0 else 'r'
        root = out.get('chest') if kind == 'fleg' else pelvis
        path = rig.down(root, fb_)[1:]
        chain(f'{kind}_{side}', path, tip)
        for extra in rig.subtree(fb_)[1:]: out['extras'].setdefault(extra, fb_)
    if out['type'] == 'quad' and out['chains'].get('fleg_l') and out['chains'].get('fleg_r'):
        pass
    # head and spine
    leg_bones = set(used)
    named = [b for b in rig.j if HEAD_NAME.search(rig.name[b]) and b not in leg_bones and pelvis in rig.up(b)]
    if named: head = max(named, key=lambda b: rig.depth(b))
    else:
        cand = [b for b in leaves if b not in leg_bones and pelvis in rig.up(b)]
        key = (lambda b: T[b][2]) if out['type'] == 'biped' else (lambda b: float((T[b] - rig.j[pelvis]) @ fwd))
        head = rig.parent[max(cand, key=key)] or max(cand, key=key)
    spine = rig.down(pelvis, head)
    head_tip = tips(head, UP if out['type'] == 'biped' else fwd)
    chain('spine', spine, head_tip)
    # tail
    tail_named = [b for b in leaves if TAIL_NAME.search(rig.name[b]) and b not in used]
    behind = [b for b in leaves if b not in used and float((T[b] - rig.j[pelvis]) @ fwd) < -0.15 * H]
    cand = tail_named or behind
    if cand:
        tail_leaf = min(cand, key=lambda b: float((T[b] - rig.j[pelvis]) @ fwd))
        anc = rig.up(tail_leaf); root = next((x for x in anc if x in used), None)
        if root is not None:
            path = rig.down(root, tail_leaf)[1:]
            if path: chain('tail', path, T[tail_leaf])
    # arms (biped): branches of the spine reaching farthest to the side
    if out['type'] == 'biped':
        branches = []
        for s in spine:
            for c in rig.children[s]:
                if c in used: continue
                sub = rig.subtree(c); lv = [b for b in sub if not rig.children[b]]
                lat = max(float((tips(b) - rig.j[s]) @ left) for b in lv) if lv else 0.0
                lat2 = min(float((tips(b) - rig.j[s]) @ left) for b in lv) if lv else 0.0
                branches.append((c, sub, lv, lat, lat2))
        for side, sign in (('l', 1), ('r', -1)):
            cand = [x for x in branches if len(x[1]) >= 2 and (x[3] if sign > 0 else -x[4]) > 0.15 * H]
            if not cand: continue
            c, sub, lv, _a, _b = max(cand, key=lambda x: x[3] if sign > 0 else -x[4])
            dist = {b: float(np.linalg.norm(tips(b) - rig.j[c])) for b in lv}; far = [b for b in lv if dist[b] >= 0.6 * max(dist.values())]
            hand = rig.lca(far) if len(far) > 1 else far[0]
            arm_tip = np.mean([tips(b) for b in far], 0)
            chain(f'arm_{side}', rig.down(c, hand), arm_tip)
            fingers = _finger_order(rig, hand, [b for b in far if b != hand])
            for i, f in enumerate(fingers):
                chain(f'finger_{side}{i}', rig.down(hand, f)[1:], tips(f))
            out[f'fingers_{side}'] = len(fingers)
    # the rest: attached to the nearest ancestor in some chain
    for b in rig.j:
        if b in used or b in out['extras']: continue
        anc = next((x for x in rig.up(b)[1:] if x in used), None)
        out['extras'][b] = anc or pelvis
    bone_chain = {}
    for key, c in out['chains'].items():
        for b in c['bones']: bone_chain[b] = key
    out['bone_chain'] = bone_chain
    return out


FINGER_NAMES = ('thumb', 'index', 'middle', 'ring', 'pinky')
FINGER_RX = (re.compile(r'thumb|pollex'), re.compile(r'index|point'), re.compile(r'middle|mid'), re.compile(r'ring'), re.compile(r'pinky|little|small'))


def _finger_order(rig, hand, leaves):
    """Fingers from the thumb to the little finger: by name, else thumb = the root farthest from the others, the rest by distance from it."""
    def rank(b):
        name = rig.name.get(b, b)
        return next((i for i, rx in enumerate(FINGER_RX) if rx.search(name)), None)
    ranks = [rank(b) for b in leaves]
    if leaves and all(r is not None for r in ranks) and len(set(ranks)) == len(ranks):
        return [b for _r, b in sorted(zip(ranks, leaves))]
    roots = {b: rig.j[rig.down(hand, b)[1] if len(rig.down(hand, b)) > 1 else b] for b in leaves}
    if len(leaves) < 3: return sorted(leaves, key=lambda b: -float(np.linalg.norm(roots[b] - rig.j[hand])))
    mean = np.mean(list(roots.values()), 0)
    thumb = max(leaves, key=lambda b: float(np.linalg.norm(roots[b] - mean)))
    return [thumb] + sorted([b for b in leaves if b != thumb], key=lambda b: float(np.linalg.norm(roots[b] - roots[thumb])))


def finger_pairs(src, tpl):
    """Fingers by order (thumb first): the same count 1:1, else the nearest relative position."""
    out = {}
    for side in ('l', 'r'):
        ns, nt = src.get(f'fingers_{side}', 0), tpl.get(f'fingers_{side}', 0)
        for i in range(ns):
            if not nt: break
            j = i if ns == nt else int(round(i * (nt - 1) / max(ns - 1, 1)))
            out[f'finger_{side}{i}'] = f'finger_{side}{j}'
    return out


# ---------------------------------------------------------------- fitting the chains

def _arc(pts):
    d = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(pts, axis=0), axis=1))]
    return d / d[-1] if d[-1] > 1e-9 else np.linspace(0, 1, len(pts))


def anchors(a, b, bonus=0.2, limit=0.2):
    """Monotonic pairing of joints by relative position along the chain; the ends are always paired."""
    m, n = len(a) - 1, len(b) - 1; NEG = -1e9
    dp = np.full((m + 1, n + 1), NEG); prev = {}
    dp[0, 0] = 0.0
    for i in range(1, m + 1):
        for j in range(1, n + 1):
            if (i == m) != (j == n): continue
            diff = abs(a[i] - b[j])
            if diff > limit and not (i == m and j == n): continue
            best, arg = NEG, None
            for i2 in range(i):
                for j2 in range(j):
                    if dp[i2, j2] > best: best, arg = dp[i2, j2], (i2, j2)
            if arg is None: continue
            dp[i, j] = best + bonus - diff; prev[(i, j)] = arg
    out = [(m, n)]
    while out[-1] != (0, 0): out.append(prev[out[-1]])
    return list(reversed(out))


class ChainMap:
    """Maps a chain of the model onto a chain of the template: parameter along the model -> point on the template."""

    def __init__(self, src_pts, tpl_pts):
        self.sp = np.asarray(src_pts); self.tp = np.asarray(tpl_pts)
        self.a = _arc(self.sp); self.b = _arc(self.tp)
        pairs = anchors(self.a, self.b)
        self.xa = np.array([self.a[i] for i, _ in pairs]); self.xb = np.array([self.b[j] for _, j in pairs])

    @staticmethod
    def _at(pts, par, u):
        k = int(np.clip(np.searchsorted(par, u, side='right') - 1, 0, len(par) - 2))
        span = par[k + 1] - par[k]; f = 0.0 if span < 1e-9 else (u - par[k]) / span
        return pts[k] * (1 - f) + pts[k + 1] * f

    def point(self, t):
        return self._at(self.tp, self.b, float(np.interp(t, self.xa, self.xb)))

    def src_point(self, t):
        return self._at(self.sp, self.a, t)


def bone_transforms(src_rig, src, tpl, pairs):
    """For every bone of the model (R, h_src, h_tpl, axis, stretch). Bones outside the chains move with their ancestor."""
    TR = {}
    for skey, tkey in pairs.items():
        c = src['chains'][skey]; cm = ChainMap(c['pts'], tpl['chains'][tkey]['pts'])
        # rotation from the smoothed direction of the stretch: a short bone pointing elsewhere (a pelvis pointing up) would flip the whole rear
        win = 0.3 if skey in ('spine', 'tail') else 0.06
        for k, b in enumerate(c['bones']):
            h, t = c['pts'][k], c['pts'][k + 1]; h2, t2 = cm.point(cm.a[k]), cm.point(cm.a[k + 1])
            d = t - h; L = float(np.linalg.norm(d)); L2 = float(np.linalg.norm(t2 - h2))
            u0 = max(0.0, cm.a[k] - win); u1 = min(1.0, cm.a[k + 1] + win)
            sd = cm.src_point(u1) - cm.src_point(u0); td = cm.point(u1) - cm.point(u0)
            R = _rotation(sd, td) if np.linalg.norm(sd) > 1e-6 and np.linalg.norm(td) > 1e-6 else np.eye(3)
            if L < 1e-6:
                TR[b] = (R, h, h2, np.zeros(3), 1.0); continue
            TR[b] = (R, h, h2, d / L, max(0.2, min(5.0, L2 / L)))
    # bones outside the paired chains: like the nearest ancestor with a transform
    for b in src_rig.j:
        if b in TR: continue
        anc = next((x for x in src_rig.up(b)[1:] if x in TR), None)
        if anc: TR[b] = TR[anc]
    root = src['pelvis']
    if root not in TR:
        first = src['chains']['spine']['bones'][0]; TR[root] = TR.get(first, (np.eye(3), np.zeros(3), np.zeros(3), np.zeros(3), 1.0))
    for b in src_rig.j:
        if b not in TR: TR[b] = TR[root]
    return TR


def deform(V, W, bones, TR):
    """Linear skinning of the model from its rest pose into the pose of the template."""
    out = np.zeros_like(V); total = np.zeros(len(V))
    for i, b in enumerate(bones):
        w = W[:, i]; k = w > 0
        if not k.any() or b not in TR: continue
        R, h, h2, d, s = TR[b]; x = V[k] - h
        if d.any(): x = x + np.outer((x @ d) * (s - 1.0), d)
        out[k] += w[k, None] * (h2 + x @ R.T); total[k] += w[k]
    miss = total < 1e-6
    out[~miss] /= total[~miss, None]; out[miss] = V[miss]
    return out


# ---------------------------------------------------------------- weights on the template bones

def _project(pts, P):
    """Parameter (length from the start) of the nearest point of the polyline pts for every point of P."""
    best = np.full(len(P), np.inf); par = np.zeros(len(P)); acc = 0.0
    for k in range(len(pts) - 1):
        a, b = pts[k], pts[k + 1]; d = b - a; L2 = float(d @ d)
        t = np.zeros(len(P)) if L2 < 1e-12 else np.clip((P - a) @ d / L2, 0, 1)
        q = a + t[:, None] * d; dist = np.linalg.norm(P - q, axis=1); better = dist < best
        best[better] = dist[better]; par[better] = acc + t[better] * math.sqrt(L2); acc += math.sqrt(L2)
    return par


def chain_weights(pts, P, blend=0.18):
    """Weights of the bones of a chain (bone k = segment k) with a smooth transition at the joints."""
    seg = np.linalg.norm(np.diff(pts, axis=0), axis=1); edges = np.r_[0.0, np.cumsum(seg)]
    n = len(seg); s = _project(pts, P); W = np.zeros((len(P), n))
    k = np.clip(np.searchsorted(edges, s, side='right') - 1, 0, n - 1)
    W[np.arange(len(P)), k] = 1.0
    for j in range(1, n):
        dlt = max(0.01, blend * min(seg[j - 1], seg[j])); x = np.clip((s - (edges[j] - dlt)) / (2 * dlt), 0, 1)
        zone = (s > edges[j] - dlt) & (s < edges[j] + dlt)
        W[zone, j - 1] = 0.0; W[zone, j] = 0.0
        W[zone, j - 1] += 1 - x[zone]; W[zone, j] += x[zone]
    return W


def target_weights(Vt, W, bones, src_rig, src, tpl, tpl_rig, pairs):
    """Weights on the template bones: the body part from the original weights, within the part by position along the template skeleton."""
    tb = list(tpl_rig.j); ti = {b: i for i, b in enumerate(tb)}; out = np.zeros((len(Vt), len(tb)))
    member = {}
    for i, b in enumerate(bones):
        if b not in src_rig.j or W[:, i].sum() < 1e-6: continue  # bone without weights
        key = src['bone_chain'].get(b)
        if key is None:
            anc = src['extras'].get(b)
            key = src['bone_chain'].get(anc) if anc else None
            hint = _hint(src_rig.name.get(b, b))
            if hint:  # jaw, ears, eyes, tongue: onto the template bone of the same name (same side)
                cands = [x for x in tpl_rig.j if _hint(x) == hint and x not in tpl['bone_chain']]
                if cands:
                    side = float((src_rig.j[b] - src_rig.j[src['pelvis']]) @ src['left'])
                    best = min(cands, key=lambda x: abs(float((tpl_rig.j[x] - tpl_rig.j[tpl['pelvis']]) @ tpl['left']) - side))
                    out[:, ti[best]] += W[:, i]; continue
        if key is None: key = 'spine'
        tkey = pairs.get(key)
        if tkey is None:  # a chain the template does not have: to the ancestor in a paired chain
            root = src['chains'][key]['bones'][0] if key in src['chains'] else b
            anc = next((x for x in src_rig.up(root)[1:] if src['bone_chain'].get(x) in pairs), None)
            tkey = pairs.get(src['bone_chain'].get(anc), 'spine')
        member.setdefault(tkey, np.zeros(len(Vt)))
        member[tkey] += W[:, i]
    for tkey, m in member.items():
        k = m > 1e-4
        if not k.any(): continue
        c = tpl['chains'][tkey]; CW = chain_weights(np.asarray(c['pts']), Vt[k])
        for j, b in enumerate(c['bones']): out[k, ti[b]] += m[k] * CW[:, j]
    # at most 4 bones per vertex, normalised
    if out.shape[1] > MAX_INFLUENCES:
        cut = np.argsort(-out, axis=1)[:, MAX_INFLUENCES:]
        np.put_along_axis(out, cut, 0.0, axis=1)
    out[out < 0.02] = 0.0
    s = out.sum(1, keepdims=True); out = np.where(s > 0, out / np.maximum(s, 1e-9), 0.0)
    return tb, out


# ---------------------------------------------------------------- Blender: the source

def source_from_blender(objects):
    """Armature and skinned meshes of the import -> (rig, V, W, bones, meshes, armature)."""
    import bpy
    arms = [o for o in objects if o.type == 'ARMATURE']
    meshes = [o for o in objects if o.type == 'MESH' and len(o.data.vertices)]
    if not arms:
        arms = list({m.find_armature() for m in meshes if m.find_armature()})
    if not arms: raise RuntimeError('The model has no skeleton (Armature). A creature can only be made from a model with a skeleton.')
    arm = max(arms, key=lambda a: len(a.data.bones))
    meshes = [m for m in meshes if m.find_armature() == arm or (m.parent == arm)] or meshes
    old = arm.data.pose_position; arm.data.pose_position = 'REST'
    bpy.context.view_layer.update()
    try:
        deps = bpy.context.evaluated_depsgraph_get(); bone_names = [b.name for b in arm.data.bones]; bi = {b: i for i, b in enumerate(bone_names)}
        Vs, Ws, parts = [], [], []
        for m in meshes:
            ev = m.evaluated_get(deps); me = ev.to_mesh()
            if len(me.vertices) == len(m.data.vertices):
                P = np.array([tuple(ev.matrix_world @ v.co) for v in me.vertices])
            else: P = np.array([tuple(m.matrix_world @ v.co) for v in m.data.vertices])
            ev.to_mesh_clear()
            Wm = np.zeros((len(P), len(bone_names)))
            gmap = {g.index: bi[g.name] for g in m.vertex_groups if g.name in bi}
            if gmap:
                for v in m.data.vertices:
                    for e in v.groups:
                        if e.group in gmap: Wm[v.index, gmap[e.group]] += e.weight
            if m.parent == arm and m.parent_type == 'BONE' and m.parent_bone in bi:
                Wm[:, bi[m.parent_bone]] = np.where(Wm.sum(1) < 1e-6, 1.0, Wm[:, bi[m.parent_bone]])
            Vs.append(P); Ws.append(Wm); parts.append((m, len(P)))
        V = np.vstack(Vs); W = np.vstack(Ws)
    finally:
        arm.data.pose_position = old; bpy.context.view_layer.update()
    joints = {b.name: np.array(tuple(arm.matrix_world @ b.head_local)) for b in arm.data.bones}
    tails = {b.name: np.array(tuple(arm.matrix_world @ b.tail_local)) for b in arm.data.bones}
    # the rest pose may lie down (Sketchfab: the root rotation of the animation stands it up): turn it like the displayed model
    try:
        wsum = W.sum(0); top = None
        for b in arm.data.bones:  # the topmost bone with weights (pelvis)
            if wsum[bi[b.name]] > 1e-3:
                p = b.parent
                while p is not None and wsum[bi[p.name]] <= 1e-3: p = p.parent
                if p is None: top = b; break
        if top is not None:
            M = arm.pose.bones[top.name].matrix @ top.matrix_local.inverted()
            A = arm.matrix_world.to_3x3().normalized(); Rm = A @ M.to_3x3().normalized() @ A.inverted()
            R = np.array(Rm); tilt = math.degrees(math.acos(max(-1.0, min(1.0, float((R @ UP) @ UP)))))
            if tilt > 45:  # only when the rest pose lies down; turning sideways does not matter
                c0 = joints[top.name]
                V = (V - c0) @ R.T + c0
                joints = {k: (p - c0) @ R.T + c0 for k, p in joints.items()}; tails = {k: (p - c0) @ R.T + c0 for k, p in tails.items()}
    except Exception as error:
        print('DZOB: rest pose check skipped:', error)
    # vertices without weights: the nearest bone (head-tail segment)
    miss = W.sum(1) < 1e-6
    if miss.any():
        segs = [(i, joints[b], tails[b]) for i, b in enumerate(bone_names)]
        for vi in np.where(miss)[0]:
            p = V[vi]; best, arg = 1e18, 0
            for i, a, c in segs:
                d = c - a; t = 0.0 if d @ d < 1e-12 else float(np.clip((p - a) @ d / (d @ d), 0, 1)); dist = float(np.linalg.norm(p - a - t * d))
                if dist < best: best, arg = dist, i
            W[vi, arg] = 1.0
    W = W / np.maximum(W.sum(1, keepdims=True), 1e-9)
    live_set = {b for i, b in enumerate(bone_names) if W[:, i].sum() > 1e-3}
    for b in list(live_set):  # ancestors of weighted bones keep the tree together even when they bend nothing themselves
        p = arm.data.bones[b].parent
        while p is not None: live_set.add(p.name); p = p.parent
    live = [b for b in bone_names if b in live_set]

    def parent(b):
        p = arm.data.bones[b].parent
        while p is not None and p.name not in live_set: p = p.parent
        return p.name if p is not None else ''

    dom = np.argmax(W, 1); owned = {}
    for b in live:
        i = bi[b]; sel = (W[:, i] >= 0.5) | (dom == i)
        owned[b] = V[sel]
    parents = {b: parent(b) for b in live}
    # IK skeleton: feet (and other parts) hang off a weightless root outside the body -> reconnect them to the nearest body bone end
    mass = {b: float(W[:, bi[b]].sum()) for b in live}
    kids = {}
    for b, p in parents.items(): kids.setdefault(p, []).append(b)

    def sub_mass(b):
        out, stack = 0.0, [b]
        while stack:
            x = stack.pop(); out += mass[x]; stack += kids.get(x, [])
        return out

    def subtree(b):
        out, stack = [], [b]
        while stack:
            x = stack.pop(); out.append(x); stack += kids.get(x, [])
        return out

    Hz = float(V[:, 2].max() - V[:, 2].min()) or 1.0
    for r in [b for b, p in parents.items() if not p and mass[b] < 1e-3]:
        ch = kids.get(r, [])
        if len(ch) < 2: continue
        main = max(ch, key=sub_mass); body = subtree(main)
        for c in ch:
            if c == main or sub_mass(c) < 1e-3: continue
            near = min(body, key=lambda x: float(np.linalg.norm(tails[x] - joints[c])))
            if float(np.linalg.norm(tails[near] - joints[c])) < 0.15 * Hz: parents[c] = near
    rig = Rig({b: joints[b] for b in live}, parents, owned, {b: b.lower() for b in live})
    rig.fixed_tip = {b: tails[b] for b in live}; rig.auto = bool(arm.get('dayz_auto_rig'))
    return rig, V, W, bone_names, parts, arm


def fit_source(objects, key):
    """Fits the import onto the template. Returns a dict with the fitted vertices, the template weights and the analysis."""
    entry = CT.library()[key]
    rig, V, W, bones, parts, arm = source_from_blender(objects)
    tpl_rig = template_rig(entry)
    tpl = classify_template(tpl_rig)
    src = classify(rig, _tips(rig))
    if src['type'] != tpl['type']:
        want = 'two legs' if tpl['type'] == 'biped' else 'four legs'; got = 'two legs' if src['type'] == 'biped' else 'four legs'
        raise RuntimeError(f'The template has {want}, the model {got}: pick a matching template')
    # 1. overall rotation, scale, shift: forward like the template, pelvis onto pelvis
    ang = math.atan2(tpl['fwd'][1], tpl['fwd'][0]) - math.atan2(src['fwd'][1], src['fwd'][0])
    c, s = math.cos(ang), math.sin(ang); Rz = np.array(((c, -s, 0), (s, c, 0), (0, 0, 1)))

    def size(cl):
        return sum(float(np.sum(np.linalg.norm(np.diff(np.asarray(ch['pts']), axis=0), axis=1))) for k, ch in cl['chains'].items() if k == 'spine' or 'leg' in k)
    sc = size(tpl) / max(size(src), 1e-9)
    p0 = rig.j[src['pelvis']]; p1 = tpl_rig.j[tpl['pelvis']]

    def G(P): return (np.asarray(P) - p0) @ Rz.T * sc + p1
    V1 = G(V)
    rig1 = Rig({b: G(p) for b, p in rig.j.items()}, rig.parent, {b: G(o) for b, o in rig.owned.items()}, rig.name)
    rig1.fixed_tip = {b: G(p) for b, p in rig.fixed_tip.items()}; rig1.auto = rig.auto
    src = classify(rig1, _tips(rig1))
    pairs = {k: k for k in src['chains'] if k in tpl['chains'] and not k.startswith('finger')}
    pairs.update({k: v for k, v in finger_pairs(src, tpl).items() if k in src['chains'] and v in tpl['chains']})
    TR = bone_transforms(rig1, src, tpl, pairs)
    Vt = deform(V1, W, bones, TR)
    tb, Wt = target_weights(Vt, W, bones, rig1, src, tpl, tpl_rig, pairs)
    return {'V': Vt, 'V0': V1, 'W': Wt, 'bones': tb, 'parts': parts, 'armature': arm, 'src': src, 'tpl': tpl, 'tpl_rig': tpl_rig,
            'pairs': pairs, 'scale': sc, 'entry': entry, 'src_rig': rig1}


def _tips(rig):
    """Automatic skeleton: bone ends exactly from the skeleton; otherwise from the vertices the bone drives."""
    if getattr(rig, 'auto', False):
        return lambda b, direction=None: rig.fixed_tip[b] if direction is None else _template_tip(rig, b, direction)
    return rig.tip


def classify_template(tpl_rig):
    return classify(tpl_rig, lambda b, direction=None: tpl_rig.fixed_tip[b] if direction is None else _template_tip(tpl_rig, b, direction))


def _template_tip(rig, b, direction):
    """Tip of a template bone along a direction (an animal head forward = the snout): from the stored skeleton points."""
    j = rig.j[b]; tip = rig.fixed_tip[b]; d = _unit(np.asarray(direction, float))
    pts = [tip] + [rig.fixed_tip[k] for k in rig.subtree(b)[1:]] + [rig.j[k] for k in rig.subtree(b)[1:]]
    return max(pts, key=lambda p: float((p - j) @ d))


# ---------------------------------------------------------------- Blender: the result

def make_object(fit, name, collection):
    """The fitted mesh (all parts of the import in one) with vertex groups named after the template bones."""
    import bpy
    faces, mats, mat_idx, uvs, off = [], [], [], [], 0
    for m, n in fit['parts']:
        me = m.data; uvl = me.uv_layers.active; local = {}
        for k, slot in enumerate(m.material_slots):
            if slot.material not in mats: mats.append(slot.material)
            local[k] = mats.index(slot.material)
        for p in me.polygons:
            if len(set(p.vertices)) < 3: continue
            faces.append([off + v for v in p.vertices]); mat_idx.append(local.get(p.material_index, 0))
            uvs.extend([tuple(uvl.data[li].uv) if uvl else (0.0, 0.0) for li in p.loop_indices])
        off += n
    mesh = bpy.data.meshes.new(name); mesh.from_pydata([tuple(v) for v in fit['V']], [], faces)
    if uvs:
        uv = mesh.uv_layers.new(name='UVMap'); uv.data.foreach_set('uv', np.asarray(uvs, np.float32).ravel())
    for m in mats: mesh.materials.append(m)
    if mats: mesh.polygons.foreach_set('material_index', mat_idx)
    mesh.polygons.foreach_set('use_smooth', [True] * len(mesh.polygons)); mesh.update()
    obj = bpy.data.objects.new(name, mesh); collection.objects.link(obj)
    for j, b in enumerate(fit['bones']):
        w = fit['W'][:, j]; idx = np.nonzero(w > 0)[0]
        if not len(idx): continue
        g = obj.vertex_groups.new(name=b)
        for i in idx: g.add([int(i)], float(w[i]), 'REPLACE')
    obj['dayz_creature_template'] = fit['entry'].get('class', '')
    return obj


def make_armature(tpl_rig, tpl, name, collection):
    """Preview skeleton of the template (bones at the joints of the vanilla model) for checking the weights in Blender."""
    import bpy
    data = bpy.data.armatures.new(name); arm = bpy.data.objects.new(name, data); collection.objects.link(arm)
    nxt = {}
    for c in tpl['chains'].values():
        for k, b in enumerate(c['bones']): nxt[b] = c['pts'][k + 1]
    view = bpy.context.view_layer; old = view.objects.active
    view.objects.active = arm; bpy.ops.object.mode_set(mode='EDIT')
    try:
        eb = {}
        for b in tpl_rig.j:
            e = data.edit_bones.new(b); h = tpl_rig.j[b]; t = np.asarray(nxt.get(b, tpl_rig.fixed_tip.get(b, h)))
            if np.linalg.norm(t - h) < 0.01: t = h + np.array((0.0, 0.0, 0.03))
            e.head = tuple(h); e.tail = tuple(t); eb[b] = e
        for b, p in tpl_rig.parent.items():
            if p: eb[b].parent = eb[p]
    finally:
        bpy.ops.object.mode_set(mode='OBJECT'); view.objects.active = old
    return arm


# ---------------------------------------------------------------- automatic skeleton for a model without one (quadrupeds)

def _kmeans(P, k, iters=30):
    C = P[np.linspace(0, len(P) - 1, k).astype(int)].copy()
    # start: the points farthest from each other
    C[0] = P[np.argmin(P[:, 0] + P[:, 1])]
    for i in range(1, k):
        d = np.min(np.linalg.norm(P[:, None, :] - C[None, :i, :], axis=2), axis=1); C[i] = P[np.argmax(d)]
    for _ in range(iters):
        lab = np.argmin(np.linalg.norm(P[:, None, :] - C[None], axis=2), axis=1)
        C = np.array([P[lab == i].mean(0) if (lab == i).any() else C[i] for i in range(k)])
    return C, lab


def _torso_center(V, f, origin, u0, L, Htot):
    """Vertical centre of the torso in the slice u0 (no legs: only points above a third of the height)."""
    u = (V - origin) @ f; sel = (np.abs(u - u0) < 0.06 * L) & (V[:, 2] > V[:, 2].min() + 0.35 * Htot)
    if not sel.any(): return None
    z = V[sel, 2]; return 0.5 * (z.min() + z.max())


def auto_rig(meshes, key, collection=None):
    """A quadruped without a skeleton: legs on the ground, head and tail by shape; the template skeleton is moved into the model
    (along its length between tail, hind legs, front legs and snout, height by the torso, width by the legs)
    and gets its weights from Blender (automatic weights), the nearest bone fills the rest."""
    import bpy
    entry = CT.library()[key]
    if entry['kind'] != 'animal': raise RuntimeError('The model has no skeleton (Armature). An automatic skeleton can only be made for animals.')
    V = np.vstack([np.array([tuple(m.matrix_world @ v.co) for v in m.data.vertices]) for m in meshes])
    zmin = V[:, 2].min(); Htot = V[:, 2].max() - zmin
    ground = V[V[:, 2] < zmin + 0.06 * Htot]
    if len(ground) < 4: raise RuntimeError('Cannot tell the legs: 0 limbs reach the ground (expected 2 or 4)')
    C, lab = _kmeans(ground[:, :2], 4)
    # main axis: horizontal PCA
    XY = V[:, :2] - V[:, :2].mean(0); w, vec = np.linalg.eigh(XY.T @ XY); axis = np.r_[vec[:, -1], 0.0]
    origin = np.r_[V[:, :2].mean(0), zmin]; u = (V - origin) @ axis; L = u.max() - u.min()
    cu = (C - origin[:2]) @ axis[:2]; order = np.argsort(cu); pairA, pairB = order[:2], order[2:]
    def beyond(pair, sign):
        edge = cu[pair].min() if sign < 0 else cu[pair].max(); sel = (u - edge) * sign > 0.02 * L
        return (V[sel, 2].max() - zmin) if sel.any() else 0.0
    # the head is higher than the tail
    if beyond(pairB, 1) >= beyond(pairA, -1): f = axis; front, back = pairB, pairA
    else: f = -axis; front, back = pairA, pairB
    left = _unit(np.cross(UP, f)); uS = ((V - origin) @ f).max(); uT = ((V - origin) @ f).min()
    def stat(pair):
        P = np.r_[C[pair].mean(0), zmin]; return float((P - origin) @ f), abs(float((C[pair[0]] - C[pair[1]]) @ left[:2])) / 2
    uF, sprF = stat(front); uB, sprB = stat(back)
    # the template in the same terms
    tr = template_rig(entry); tc = classify_template(tr); tf, tl = tc['fwd'], tc['left']
    t0 = np.r_[0.0, 0.0, 0.0]
    tFt = np.mean([tc['chains'][k]['pts'][-1] for k in ('fleg_l', 'fleg_r')], 0); tBt = np.mean([tc['chains'][k]['pts'][-1] for k in ('bleg_l', 'bleg_r')], 0)
    tS = tc['chains']['spine']['pts'][-1]; tT = tc['chains']['tail']['pts'][-1] if 'tail' in tc['chains'] else tr.j[tc['pelvis']] - tf * 0.3
    tu = lambda p: float((np.asarray(p) - t0) @ tf)
    xs = [tu(tT), tu(tBt), tu(tFt), tu(tS)]; ys = [uT, uB, uF, uS]
    if not (xs[0] < xs[1] < xs[2] < xs[3] and ys[0] < ys[1] < ys[2] < ys[3]):
        raise RuntimeError('Cannot tell the shape of the animal (head, legs and tail are not one behind the other)')
    tsprF = abs(float((tc['chains']['fleg_l']['pts'][-1] - tc['chains']['fleg_r']['pts'][-1]) @ tl)) / 2
    tsprB = abs(float((tc['chains']['bleg_l']['pts'][-1] - tc['chains']['bleg_r']['pts'][-1]) @ tl)) / 2
    hB = _torso_center(V, f, origin, uB, L, Htot) or (tr.j[tc['pelvis']][2]); hF = _torso_center(V, f, origin, uF, L, Htot) or hB
    tzB = tr.j[tc['pelvis']][2]; tzF = tr.j[tc['chest']][2]
    def remap(p):
        a = tu(p); us = float(np.interp(a, xs, ys, left=ys[0] + (a - xs[0]) * (ys[1] - ys[0]) / (xs[1] - xs[0]), right=ys[3] + (a - xs[3]) * (ys[3] - ys[2]) / (xs[3] - xs[2])))
        t = float(np.clip((a - xs[1]) / (xs[2] - xs[1]), 0, 1))
        sz = ((hB - zmin) / tzB) * (1 - t) + ((hF - zmin) / tzF) * t; sl = (sprB / tsprB) * (1 - t) + (sprF / tsprF) * t
        return origin + f * us + left * float(np.asarray(p) @ tl) * sl + UP * float(p[2]) * sz
    J = {b: remap(tr.j[b]) for b in tr.j}; tips = {b: remap(tr.fixed_tip[b]) for b in tr.j}
    # the skeleton in Blender
    col = collection or bpy.context.scene.collection
    data = bpy.data.armatures.new('DayZ auto skeleton'); arm = bpy.data.objects.new('DayZ auto skeleton', data); col.objects.link(arm)
    nxt = {}
    for c in tc['chains'].values():
        for k, b in enumerate(c['bones']): nxt[b] = remap(c['pts'][k + 1])
    view = bpy.context.view_layer; old = view.objects.active; view.objects.active = arm
    bpy.ops.object.mode_set(mode='EDIT')
    try:
        eb = {}
        for b in tr.j:
            e = data.edit_bones.new(b); h = J[b]; t = nxt.get(b, tips[b])
            if np.linalg.norm(t - h) < 0.005 * Htot: t = h + UP * 0.03 * Htot
            e.head = tuple(h); e.tail = tuple(t); eb[b] = e
        for b, p in tr.parent.items():
            if p: eb[b].parent = eb[p]
    finally:
        bpy.ops.object.mode_set(mode='OBJECT')
    # automatic weights on a welded copy (texture seams and flat shading split vertices, the model would tear apart otherwise)
    import bmesh
    from mathutils.kdtree import KDTree
    for o in bpy.context.selected_objects: o.select_set(False)
    temps = []
    for m in meshes:
        me = m.data.copy(); bm = bmesh.new(); bm.from_mesh(me)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-4 * Htot / max(m.matrix_world.to_scale()[0], 1e-9)); bm.to_mesh(me); bm.free()
        t = bpy.data.objects.new(m.name + '_dzob_weld', me); col.objects.link(t); t.matrix_world = m.matrix_world.copy()
        for g in list(t.vertex_groups): t.vertex_groups.remove(g)
        t.select_set(True); temps.append(t)
    arm.select_set(True); view.objects.active = arm
    try: bpy.ops.object.parent_set(type='ARMATURE_AUTO')
    except Exception as error: print('DZOB: automatic weights failed:', error)
    for m, t in zip(meshes, temps):
        kd = KDTree(len(t.data.vertices))
        for v in t.data.vertices: kd.insert(t.matrix_world @ v.co, v.index)
        kd.balance()
        names = {g.index: g.name for g in t.vertex_groups}; tw = [[(names[e.group], e.weight) for e in v.groups] for v in t.data.vertices]
        for g in list(m.vertex_groups): m.vertex_groups.remove(g)
        groups = {n: m.vertex_groups.new(name=n) for n in names.values()}
        for v in m.data.vertices:
            _co, idx, _d = kd.find(m.matrix_world @ v.co)
            for n, w in tw[idx]:
                if w > 0: groups[n].add([v.index], w, 'REPLACE')
        bpy.data.objects.remove(t)
        mw = m.matrix_world.copy(); m.parent = arm; m.matrix_world = mw
        if not any(md.type == 'ARMATURE' for md in m.modifiers):
            md = m.modifiers.new('Armature', 'ARMATURE'); md.object = arm
    view.objects.active = old
    arm['dayz_auto_rig'] = key
    return arm


def source_objects(src, key=None):
    """The armature of the import and all its meshes (also parts parented straight to a bone). Without one: an automatic skeleton (animals)."""
    import bpy
    if src is None: raise RuntimeError('Import the creature model first (step 1)')
    arm = src if src.type == 'ARMATURE' else (src.find_armature() if src.type == 'MESH' else None)
    if arm is None:
        p = src.parent
        while p is not None and p.type != 'ARMATURE': p = p.parent
        arm = p
    if arm is None and key:
        root = src
        while root.parent is not None: root = root.parent
        meshes = [o for o in [root] + list(root.children_recursive) if o.type == 'MESH' and len(o.data.vertices)] or [src]
        arm = auto_rig(meshes, key)
    if arm is None: raise RuntimeError('The model has no skeleton (Armature). A creature can only be made from a model with a skeleton.')
    out = [arm]
    for o in bpy.data.objects:
        if o.type != 'MESH' or not len(o.data.vertices): continue
        p = o.parent; inside = False
        while p is not None:
            if p == arm: inside = True; break
            p = p.parent
        if inside or o.find_armature() == arm: out.append(o)
    return out


def fit_into_scene(context, src, key, name):
    """Fits the import and creates, in a new collection, the fitted mesh with weights + a preview of the vanilla skeleton."""
    import bpy
    objs = source_objects(src, key); fit = fit_source(objs, key)
    col = bpy.data.collections.new(f'DayZ Creature - {name}'); context.scene.collection.children.link(col)
    obj = make_object(fit, name, col); arm = make_armature(fit['tpl_rig'], fit['tpl'], f'{name}_skeleton', col)
    mod = obj.modifiers.new('DayZ skeleton', 'ARMATURE'); mod.object = arm; obj.parent = arm
    for o in objs: o.hide_set(True); o.hide_render = True
    obj['dayz_creature_key'] = key
    return obj, arm, fit


def _copy_object(src, name, collection):
    # the vertex groups and weights are part of the mesh: the copy already has them
    import bpy
    mesh = src.data.copy(); obj = bpy.data.objects.new(name, mesh); collection.objects.link(obj); obj.matrix_world = src.matrix_world.copy()
    return obj


def _assign_paths(objects, slots):
    """Every material slot gets a copy of its material with the texture and rvmat written for it."""
    import bpy
    from . import host
    for obj in objects:
        if not len(obj.data.polygons) or not obj.data.materials: continue
        for i, slot in enumerate(obj.data.materials):
            material = slot.copy() if slot else bpy.data.materials.new('dzob_creature'); obj.data.materials[i] = material
            texture, rvmat = slots[min(i, len(slots) - 1)]; host.set_material_paths(material, texture, rvmat)
    return objects


def _visual_lods(context, base, name, col):
    """The visual LODs: the fitted model unchanged as LOD 1 (DMT never decimates the model)."""
    from . import host
    obj = _copy_object(base, f'{name}_LOD1', col)
    host.set_lod(obj, 'RESOLUTION', 1.0)
    return [obj]


def model_cfg(name, entry):
    sections = ', '.join(f'"{s}"' for s in entry.get('sections', []))
    return ('class CfgSkeletons\n{\n' + entry['skeleton_cfg'] + '\n};\n\nclass CfgModels\n{\n\tclass Default\n\t{\n\t\tSections[] = {};\n'
            '\t\tSectionsInherit = "";\n\t\tSkeletonName = "";\n\t};\n'
            f'\tclass {name}: Default\n\t{{\n\t\tSkeletonName = "{entry["skeleton"]}";\n\t\tSections[] = {{{sections}}};\n\t}};\n}};\n')


def patch_of(entry):
    if entry.get('patch'):
        return entry['patch']
    model = entry['model'].lower()
    if '\\zombies\\' in model: return 'DZ_Characters_Zombies'
    folder = model.split('\\')[-2]
    return f'DZ_Animals_{folder}'


def config_cpp(name, display, mod, prefix, entry, description=''):
    cls = entry['class']
    short = (f'\t\tdescriptionShort = "{description}";\n' if description else '')
    return (f'class CfgPatches\n{{\n\tclass {mod}_{name}\n\t{{\n\t\tunits[] = {{"{name}"}};\n\t\tweapons[] = {{}};\n\t\trequiredVersion = 0.1;\n'
            f'\t\trequiredAddons[] = {{"DZ_Data", "{patch_of(entry)}"}};\n\t}};\n}};\n\n'
            f'class CfgVehicles\n{{\n\tclass {cls};\n\tclass {name}: {cls}\n\t{{\n\t\tscope = 2;\n\t\tdisplayName = "{display}";\n'
            + short +
            f'\t\tmodel = "\\{prefix}\\{name}.p3d";\n'
            '\t\t// the textures are in the model; the vanilla hidden selections would cover them\n'
            '\t\thiddenSelections[] = {};\n\t\thiddenSelectionsTextures[] = {};\n\t\thiddenSelectionsMaterials[] = {};\n\t};\n};\n')


def build_creature(context, fitted, key, mod_root, name, display, log=None, description=''):
    """The fitted creature -> <mod_root>\\<name>: P3D (LODs + the special LODs of the vanilla template), textures, rvmats,
    model.cfg, config.cpp."""
    import bpy
    from . import host
    from . import p3d as P
    from ..utilities import generic as utils
    entry = CT.library()[key]; mod = host.safe_name(os.path.basename(mod_root)); name = host.safe_name(name)
    special = CT.special_lods(key)  # fails early with a readable message when the library is not built
    item = os.path.join(mod_root, name); os.makedirs(utils.long_path(item), exist_ok=True); prefix = f'{mod}\\{name}'
    col = bpy.data.collections.new(f'DayZ P3D - {name}'); context.scene.collection.children.link(col)
    base = _copy_object(fitted, f'{name}_base', col); base.parent = None; base.matrix_world = fitted.matrix_world.copy()
    for modifier in list(base.modifiers):
        base.modifiers.remove(modifier)  # the preview armature would pose the copy
    tri = base.modifiers.new('dzob_tri', 'TRIANGULATE'); tri.min_vertices = 5
    with context.temp_override(object=base, active_object=base, selected_objects=[base]):
        bpy.ops.object.modifier_apply(modifier=tri.name)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            slots = host.write_materials(base, item, prefix, host.tools_dir(), tmp, kind='creature')
        lods = _assign_paths(_visual_lods(context, base, name, col), slots)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, name + '.p3d'); host.export_p3d_objects(context.scene, lods, path, 'CUSTOM')
            model = P.read_p3d(path)
        model.lods += special.lods
        target = os.path.join(item, name + '.p3d')
        P.write_p3d(model, utils.long_path(target))
    finally:
        bpy.data.objects.remove(base)
    with utils.open_long(os.path.join(item, 'model.cfg'), 'w', encoding='ascii', newline='\n') as h: h.write(model_cfg(name, entry))
    with utils.open_long(os.path.join(item, 'config.cpp'), 'w', encoding='utf-8', newline='\n') as h:
        h.write(config_cpp(name, (display or name).replace('"', "'"), mod, prefix, entry, (description or '').replace('"', "'")))
    col['dzob_p3d'] = target
    for obj in lods[1:]:
        obj.hide_set(True)
    return {'dir': item, 'name': name, 'lods': len(lods), 'class': entry['class'], 'collection': col.name, 'p3d': target}


__all__ = ('Rig', 'classify', 'template_rig', 'fit_source', 'chain_weights', 'anchors', 'ChainMap', 'deform', 'make_object', 'make_armature',
           'source_objects', 'fit_into_scene', 'build_creature', 'model_cfg', 'config_cpp')
