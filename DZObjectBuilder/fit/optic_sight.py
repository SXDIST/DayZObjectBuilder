# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""Aiming through an optic: what the player sees when aiming through an optic separated from a weapon.

Vanilla DayZ has two kinds (see P:\\DZ\\weapons\\attachments\\optics\\config.cpp and
P:\\scripts\\4_World\\Entities\\Core\\Inherited\\ItemOptics.c):
  * 3D (modelOptics = "-"): the camera in the eyeScope point looks through the optic's own model. Collimators have a face
    in the hidden selection "reddot" on the glass, which the script gives opticSightTexture. ACOG, PSO and PU have
    transparent lenses and the reticle in the model.
  * 2D (useModelOptics = 1, modelOptics = opticview_*.p3d): when aiming, a small model is drawn over the whole screen
    instead of the weapon: a square with the reticle (z = -0.045) and glass to the screen edges (+-3.07 x +-2.30,
    z = -0.028). Mark4, Hunting, LongRange, Groza, Kazuar, Starlight.

A downloaded model has neither a reticle nor transparent lenses, so for a magnifying optic the add-on makes its own 2D
eyepiece (the eyepiece image of a vanilla optic or the chosen reticle) and for a collimator a face with the dot. Zoom,
mask and zeroing come from the vanilla class (the "weapon_optics" part of the vanilla library) or from the panel."""
import os
import re

D = 'dz\\weapons\\attachments\\optics\\data\\'
BLACK = '#(argb,8,8,3)color(0,0,0,1,co)'
NODIFF = D + 'nodiffuse.rvmat'
GLASS = (D + 'lensglass_ca.paa', D + 'opticview_default.rvmat')
CLEAR = ('dz\\weapons\\attachments\\data\\scope_alpha_clear_ca.paa', NODIFF)

# Reticles: (label, texture or eyepiece model, kind, half size of the square in the eyepiece, default zoom, material)
#   eyepiece = the whole eyepiece image (circle, vignette, cross), black outside it
#   dot      = collimator dot without zoom, the glass only gives the scale
#   model    = a finished vanilla 2D eyepiece (Mark 4, Hunting, PSO VSS), only referenced
OV = 'DZ\\weapons\\attachments\\optics\\'
RETICLES = {
    'ACOG': ('ACOG 4x (cross)', D + 'reticle_acog_ca.paa', 'eyepiece', 0.34, 4.0, NODIFF),
    'ACOG6': ('ACOG 6x (rangefinder)', D + 'reticle_acog2_ca.paa', 'eyepiece', 0.34, 6.0, NODIFF),
    'PSO1': ('PSO-1 4x', D + 'reticle_pso1_ca.paa', 'eyepiece', 0.34, 4.0, NODIFF),
    'PSO11': ('PSO-1-1 4x', D + 'reticle_pso11_ca.paa', 'eyepiece', 0.34, 4.0, NODIFF),
    'PU': ('PU 3.5x (Mosin)', D + 'reticle_pu_ca.paa', 'eyepiece', 0.34, 3.5, NODIFF),
    'STARLIGHT': ('Starlight (green cross)', D + 'starlight_scope_reticle_co.paa', 'eyepiece', 0.34, 4.0, NODIFF),
    'MARK4': ('Mark 4 (mil-dot, vanilla eyepiece)', OV + 'opticview_mark4.p3d', 'model', 0, 6.5, ''),
    'LONGRANGE': ('Hunting / Long Range (vanilla eyepiece)', OV + 'opticview_longrange.p3d', 'model', 0, 4.0, ''),
    'PSOVSS': ('PSO VSS (vanilla eyepiece)', OV + 'opticview_pso1_vss.p3d', 'model', 0, 4.0, ''),
    # collimdot.rvmat (the collimator shader) belongs on the model glass only, in the eyepiece it colours the whole screen
    'REDDOT': ('Red dot', D + 'collimdot_red_ca.paa', 'dot', 0.03, 1.0, D + 'nodiffuse_glowing.rvmat'),
    'CHEVRON': ('Chevron (Kobra)', D + 'red_chevron_ca.paa', 'dot', 0.05, 1.0, D + 'nodiffuse_glowing.rvmat'),
    'HOLO': ('Holographic circle', D + 'holo_sight_reticle_ca.paa', 'dot', 0.09, 1.0, D + 'nodiffuse_glowing.rvmat'),
    'DONUT': ('Ring', D + 'Reticle_donut_ca.paa', 'dot', 0.07, 1.0, NODIFF),
}

# Vanilla optic of the template -> the reticle of its model
VANILLA_RETICLE = {
    'ACOGOptic': 'ACOG', 'ACOGOptic_6x': 'ACOG6', 'PSO1Optic': 'PSO1', 'PSO11Optic': 'PSO11', 'PSO6Optic': 'PSO1',
    'PUScopeOptic': 'PU', 'KashtanOptic': 'PSO1', 'ReflexOptic': 'REDDOT', 'M68Optic': 'REDDOT', 'M4_T3NRDSOptic': 'REDDOT',
    'FNP45_MRDSOptic': 'REDDOT', 'HoloOptic': 'HOLO', 'HoloOptic_Black': 'HOLO', 'KobraOptic': 'CHEVRON', 'PistolOptic': 'REDDOT',
    'SportingOptic': 'REDDOT', 'MK4Optic_ColorBase': 'MARK4', 'MK4Optic_Black': 'MARK4', 'MK4Optic_Green': 'MARK4', 'MK4Optic_Tan': 'MARK4',
    'HuntingOptic': 'LONGRANGE', 'LongrangeOptic': 'LONGRANGE', 'GrozaOptic': 'PSOVSS', 'StarlightOptic': 'STARLIGHT', 'KazuarOptic': 'STARLIGHT',
}

ZOOMS = (1.0, 1.5, 2.0, 3.0, 4.0, 6.0, 8.0, 10.0, 12.0)


def fov(zoom):
    """Field of view as in vanilla: 1x collimator 0.5236, magnifying optic 0.3926/zoom (ACOG 4x = 0.3926/4)."""
    return 0.5236 if zoom <= 1.0 else 0.3926 / zoom


def _fov_text(zoom):
    return '0.5236' if zoom <= 1.0 else f'"0.3926/{zoom:g}"'


def load_vanilla():
    """OpticsInfo of every vanilla optic ({class: {...}}) from the vanilla library; {} when it is not built (the reticle
    defaults of RETICLES are used then)."""
    from . import library
    try:
        return library.load_json('optics_vanilla.json', key='weapon_optics')
    except Exception:
        return {}


def build_vanilla(ctx=None):
    """Build the "weapon_optics" part of the vanilla library (OpticsInfo with everything inherited, of every vanilla
    optic) from P:\\DZ. With a library.Context, in place (a builder); without, through library.build."""
    from . import library
    if ctx is None:
        library.load_builders()
        return library.build(['weapon_optics'], force=True)
    from . import vanilla_weapons
    return vanilla_weapons.build_optics(ctx)


def to_cpp(name, node, depth):
    """A resolved config class back to config text, without inheritance (binarize does not know the vanilla classes)."""
    t = '\t' * depth; lines = [f'{t}class {name}', f'{t}{{']
    def val(v):
        if isinstance(v, list): return '{' + ', '.join(val(x) for x in v) + '}'
        if isinstance(v, str): return f'"{v}"'
        if isinstance(v, float): return ('%.6f' % v).rstrip('0').rstrip('.') if v != int(v) else '%.1f' % v
        return str(v)
    for k, v in node['values'].items(): lines.append(f'{t}\t{k}{"[]" if isinstance(v, list) else ""} = {val(v)};')
    for k, c in node['classes'].items(): lines += to_cpp(k, c, depth + 1)
    lines.append(f'{t}}};')
    return lines


def _eval_fov(value):
    if isinstance(value, (int, float)):
        return float(value)
    m = re.fullmatch(r'\s*([\d.]+)((?:\s*[*/]\s*[\d.]+)*)\s*', str(value))
    if not m:
        return 0.5236
    x = float(m.group(1))
    for op, num in re.findall(r'([*/])\s*([\d.]+)', m.group(2)):
        x = x * float(num) if op == '*' else x / float(num)
    return x


def vanilla_zoom(cls):
    info = (load_vanilla().get(cls) or {}).get('OpticsInfo') or {}
    f = _eval_fov(info.get('values', {}).get('opticsZoomInit', 0.5236))
    return 1.0 if f >= 0.5 else round(0.3926 / f, 1)


def is_vanilla_2d(cls):
    info = (load_vanilla().get(cls) or {}).get('OpticsInfo') or {}
    return str(info.get('values', {}).get('modelOptics', '-')).strip() not in ('', '-')


def plan(vanilla_cls, reticle='AUTO', zoom=0.0, image=''):
    """What is made for an optic: {'kind': '2d'|'iron', 'reticle': key, 'zoom': x, 'image': path of a custom reticle}.
    AUTO = the reticle and zoom of the template's vanilla optic. Iron sights (carry handle, BUIS) stay 3D as in vanilla:
    you aim through a hole in the model there and an eyepiece would cover it."""
    key = reticle if reticle in RETICLES else VANILLA_RETICLE.get(vanilla_cls)
    if not key and not image:
        return {'kind': 'iron'}
    key = key or 'ACOG'
    if zoom > 0:
        z = float(zoom)
    elif reticle in RETICLES:
        z = RETICLES[key][4]
    else:
        z = vanilla_zoom(vanilla_cls) if vanilla_cls in load_vanilla() else RETICLES[key][4]
    return {'kind': '2d', 'reticle': key, 'zoom': z, 'image': image or ''}


# ---------------------------------------------------------------- 2D eyepiece (opticview)
# Verified in game (1920x1080): the engine scales the eyepiece model by its outline. With a frame as in vanilla
# (+-3.0714 x +-2.3039) the scale is the same on both axes, about 1180 px per unit at a height of 1080 (the screen is
# +-0.46 high). Without the frame a small model (a dot) is stretched over the whole screen, so every eyepiece has a glass
# frame. The eyepiece image of the vanilla ACOG is 0.74 of the screen height in game -> half 0.34.
SCREEN = (3.0714, 2.3039)
ASPECT_X = 1.0
EYE_HALF = 0.34


def _quad(points, faces, sels, x0, y0, x1, y1, z, tex, mat, sel=(), uv=((0, 0), (1, 0), (1, 1), (0, 1))):
    """A square in the plane z, point order as in vanilla opticview (top left, top right, bottom right, bottom left)."""
    from .p3d import Face
    base = len(points)
    points += [(x0, y1, z), (x1, y1, z), (x1, y0, z), (x0, y0, z)]
    faces.append(Face([base, base + 1, base + 2, base + 3], [0, 0, 0, 0], [tuple(map(float, u)) for u in uv], 0, tex, mat))
    for s in sel:
        sels.setdefault(s, set()).add(len(faces) - 1)


def opticview_p3d(path, texture, kind, half, material=NODIFF, glow=''):
    """Write the MLOD of a 2D eyepiece. eyepiece: the eyepiece image +-half, black around it to the screen edges.
    reticle/dot: the reticle +-half over glass over the whole screen (dot: clear glass, only the dot)."""
    from .p3d import P3D, LOD, Selection, write_p3d
    pts, faces, sels = [], [], {}
    zr, zg = -0.045, -0.0277
    W, H = SCREEN
    hx = half * ASPECT_X
    _quad(pts, faces, sels, -hx, -half, hx, half, zr, texture, material, ('reticle',))
    if glow:
        _quad(pts, faces, sels, -hx, -half, hx, half, zr - 0.001, glow, D + 'tritium_medium.rvmat', ('reddot',))
    if kind == 'eyepiece':
        # black frame around the eyepiece image to beyond the screen edge
        for x0, y0, x1, y1 in ((-W, half, W, H), (-W, -H, W, -half), (-W, -half, -hx, half), (hx, -half, W, half)):
            _quad(pts, faces, sels, x0, y0, x1, y1, zr, BLACK, NODIFF, ('zbytek',))
    elif kind == 'reticle':
        _quad(pts, faces, sels, -W, -H, W, H, zg, GLASS[0], GLASS[1], ('scope', 'zbytek'))
    else:
        # dot: clear glass only for the outline (the scale) of the eyepiece
        _quad(pts, faces, sels, -W, -H, W, H, zg, CLEAR[0], CLEAR[1], ('scope', 'zbytek'))
    lod = LOD(resolution=0.0, points=pts, point_flags=[0] * len(pts), normals=[(0.0, 0.0, -1.0)], faces=faces)
    for name, fs in sels.items():
        used = {i for f in fs for i in faces[f].vertices}
        lod.selections.append(Selection(name, bytes(1 if i in used else 0 for i in range(len(pts))),
                                        bytes(1 if i in fs else 0 for i in range(len(faces)))))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    write_p3d(P3D([lod]), path)
    return path


# ---------------------------------------------------------------- custom reticle from an image
def compose_reticle(src, out_png, eyepiece=True, size=1024):
    """A custom reticle image -> PNG with alpha. A transparent image is used as it is; without alpha the reticle is told
    from the corners (light background = the reticle is dark lines, dark background = the reticle is light, e.g. a red
    dot). For a magnifying optic the reticle goes into the eyepiece circle with black outside it, like the vanilla ACOG."""
    import bpy
    import numpy as np
    img = bpy.data.images.load(src, check_existing=False)
    try:
        w, h = img.size
        px = np.empty(w * h * 4, dtype=np.float32); img.pixels.foreach_get(px); A = px.reshape(h, w, 4).copy()
    finally:
        bpy.data.images.remove(img)
    rgb, alpha = A[..., :3], A[..., 3]
    if alpha.min() > 0.98:
        lum = rgb @ np.array((0.299, 0.587, 0.114), np.float32)
        k = max(2, min(w, h) // 20)
        corners = np.concatenate([lum[:k, :k].ravel(), lum[:k, -k:].ravel(), lum[-k:, :k].ravel(), lum[-k:, -k:].ravel()])
        light = corners.mean() > 0.5
        sat = rgb.max(-1) - rgb.min(-1)
        alpha = np.clip(((1.0 - lum) if light else lum) / 0.92 - 0.08, 0, 1)
        if light:
            # grey/black lines on light paper: black in game; coloured ones (a red dot) keep their colour
            alpha = np.maximum(alpha, np.clip(sat * 2.0, 0, 1))
            rgb = np.where((sat < 0.25)[..., None], np.minimum(rgb, 0.05), rgb)
    # into a size x size square, the reticle within 92 % of the circle diameter (aspect kept)
    out = np.zeros((size, size, 4), np.float32)
    fit = int(size * (0.92 if eyepiece else 1.0)); sc = fit / max(w, h)
    nw, nh = max(1, int(w * sc)), max(1, int(h * sc))
    ys = (np.arange(nh) / sc).astype(int).clip(0, h - 1); xs = (np.arange(nw) / sc).astype(int).clip(0, w - 1)
    y0, x0 = (size - nh) // 2, (size - nw) // 2
    out[y0:y0 + nh, x0:x0 + nw, :3] = rgb[ys][:, xs]; out[y0:y0 + nh, x0:x0 + nw, 3] = alpha[ys][:, xs]
    if eyepiece:
        yy, xx = np.mgrid[0:size, 0:size]; r = np.hypot(xx - size / 2 + 0.5, yy - size / 2 + 0.5) / (size / 2)
        ring = np.clip((r - 0.94) / 0.05, 0, 1)  # soft circle edge, black outside
        out[..., :3] *= (1 - ring)[..., None]; out[..., 3] = np.maximum(out[..., 3], ring)
    im = bpy.data.images.new('dzob_reticle', size, size, alpha=True)
    try:
        im.pixels.foreach_set(out.ravel()); im.filepath_raw = out_png; im.file_format = 'PNG'; im.save()
    finally:
        bpy.data.images.remove(im)
    return out_png


def _to_paa(png, paa):
    """Convert a PNG with ImageToPAA from DayZ Tools (raises a readable error without them)."""
    from . import host
    from ..utilities import dayz_tools
    if not host.tools_dir():
        raise RuntimeError('The custom reticle needs DayZ Tools (ImageToPAA): set the DayZ Tools folder in Paths')
    dayz_tools.image_to_paa(host.prefs(), png, paa)
    return paa


def make_sight(vanilla_cls, settings, out_dir, cls, game_prefix, tools=''):
    """Make the 2D eyepiece (and the custom reticle) of a separated optic in out_dir. Returns the plan with 'view' (the game
    path of the eyepiece model) or None for iron sights. tools is unused (DayZ Tools come from the add-on preferences)."""
    settings = settings or {}
    sight = plan(vanilla_cls, settings.get('reticle', 'AUTO'), float(settings.get('zoom', 0) or 0), settings.get('image', ''))
    if sight['kind'] != '2d':
        return None
    label, tex, kind, half, _z, mat = RETICLES[sight['reticle']]
    view_game = f'{game_prefix}\\{cls}_view.p3d'
    if sight['image'] and os.path.isfile(sight['image']):
        eyepiece = sight['zoom'] > 1.0
        data = os.path.join(out_dir, 'data'); os.makedirs(data, exist_ok=True)
        png = os.path.join(data, cls + '_reticle_ca.png'); paa = os.path.join(data, cls + '_reticle_ca.paa')
        compose_reticle(sight['image'], png, eyepiece)
        _to_paa(png, paa)
        tex = f'{game_prefix}\\data\\{cls}_reticle_ca.paa'
        kind, half, mat = ('eyepiece', EYE_HALF, NODIFF) if eyepiece else ('dot', 0.06, NODIFF)
        sight['custom'] = tex; label = 'Custom reticle'
    if kind == 'model':
        view_game = tex  # a finished vanilla eyepiece
    else:
        opticview_p3d(os.path.join(out_dir, cls + '_view.p3d'), tex, kind, half, mat)
    sight.update(view=view_game, view_kind=kind, label=label)
    return sight


# ---------------------------------------------------------------- config
def _mask_for(kind, zoom):
    if kind == 'dot':
        return [0.5, 0.5, 0.4, 0.05], [1, 0.15, 0, 0], 0.2
    if kind == 'model':
        return [0.5, 0.5, 0.48, 0.1], [0.075, 0.15, 0, 0], 0.3
    return [0.5, 0.5, 0.375, 0.05], [0.5, 0.15, 0, 0], 0.6


def optics_info_cpp(vanilla_cls, sight, model_path, depth=2, camera=('eyescope2d', 'cameradir2d')):
    """class OpticsInfo (+ OpticsInfoWeaponOverride) without inheritance: the vanilla values, the eyepiece and zoom from
    the plan. The parent is only declared in the mod (class ACOGOptic;), so binarize refuses 'class OpticsInfo: OpticsInfo'.
    The eyepiece camera is a point in front of the front lens (eyescope2d): in game the optic model is still drawn under
    the 2D eyepiece, and the opaque glass of a downloaded model would block the view (verified in game)."""
    v = load_vanilla().get(vanilla_cls) or {}
    info = {'values': dict((v.get('OpticsInfo') or {}).get('values', {})), 'classes': {}}
    val = info['values']
    val['memoryPointCamera'], val['cameraDir'] = camera
    kind = sight.get('view_kind') or RETICLES[sight['reticle']][2]
    zoom = float(sight['zoom'])
    val['useModelOptics'] = 1
    val['modelOptics'] = '\\' + model_path.lstrip('\\')
    val['opticsDisablePeripherialVision'] = 0.67 if zoom > 1 else 0.0
    for k in ('opticsZoomMin', 'opticsZoomMax', 'opticsZoomInit'):
        val[k] = '@FOV@'
    for k in ('discretefov', 'discreteInitIndex', 'opticSightTexture', 'opticSightMaterial', 'preloadOpticType'):
        val.pop(k, None)
    if zoom > 1 and 'discreteDistance' not in val:
        val['distanceZoomMin'] = 100; val['distanceZoomMax'] = 600; val['discreteDistance'] = [100, 200, 300, 400, 500, 600]
        val['discreteDistanceInitIndex'] = 0
    if zoom <= 1 and 'discreteDistance' not in val:
        val['distanceZoomMin'] = 25; val['distanceZoomMax'] = 200; val['discreteDistance'] = [25, 50, 100, 200]
        val['discreteDistanceInitIndex'] = 0
    mask, lens, blur = _mask_for(kind, zoom)
    val['PPMaskProperties'] = mask; val['PPLensProperties'] = lens; val['PPBlurProperties'] = blur
    lines = to_cpp('OpticsInfo', info, depth)
    lines = [ln.replace('"@FOV@"', _fov_text(zoom)) for ln in lines]
    over = v.get('OpticsInfoWeaponOverride')
    if over:
        lines += to_cpp('OpticsInfoWeaponOverride', {'values': dict(over.get('values', {})), 'classes': {}}, depth)
    return '\n'.join(lines) + '\n'


__all__ = ('to_cpp', 'RETICLES', 'VANILLA_RETICLE', 'ZOOMS', 'plan', 'make_sight', 'compose_reticle', 'opticview_p3d', 'optics_info_cpp', 'build_vanilla', 'load_vanilla', 'fov')
