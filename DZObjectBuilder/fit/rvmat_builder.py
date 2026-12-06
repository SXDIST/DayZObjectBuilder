# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""Materials as in vanilla DayZ: _co/_ca, _nohq, _smdi, _as textures and an rvmat by the kind of surface.

PBR maps from Blender (Metallic, Roughness, occlusion, also packed ORM / metallicRoughness) become SMDI
(R=1, G=specular strength, B=gloss) and AS (occlusion in G). Surface values follow vanilla rvmats (m4_body, mosin_9130,
300roundbox, bdu_jacket, niva_glass). Every rvmat gets a _damage and a _destruct one as in vanilla (Stage3 macro
generic_*_mc, UV 4x); the configs build healthLevels from them. The weapon config also takes the vanilla hitpoints
of its template from here (vanilla_hitpoints).
"""
import os
import re

import numpy as np

try:
    import bpy
except ImportError:  # tests outside Blender
    bpy = None

BS = chr(92)
ENV = BS.join(('dz', 'data', 'data', 'env_land_co.paa'))
CH = BS.join(('dz', 'characters', 'data', ''))
VEH = BS.join(('dz', 'vehicles', 'data', ''))

# spec/power = rvmat header; base = specular strength of a non-metal, gloss = default gloss without a map;
# metal = default metalness without a map; dmg/des = damage macro texture
SURFACES = {
    'METAL':   dict(power=100, fresnel='#(ai,64,64,1)fresnel(1.82,0.71)', base=0.10, gloss=0.50, metal=1.0, dmg='generic_damage_mc', des='generic_destruct_mc'),
    'PAINT':   dict(power=150, fresnel='#(ai,64,64,1)fresnel(1,0.8)', base=0.22, gloss=0.65, metal=0.0, dmg='generic_damage_mc', des='generic_destruct_mc'),
    'PLASTIC': dict(power=80, fresnel='#(ai,64,64,1)fresnel(1,0.8)', base=0.10, gloss=0.45, metal=0.0, dmg='generic_plastic_damage_mc', des='generic_destruct_mc'),
    'RUBBER':  dict(power=30, fresnel='#(ai,32,128,1)fresnel(0.6,0.6)', base=0.05, gloss=0.25, metal=0.0, dmg='generic_damage_mc', des='generic_destruct_mc'),
    'WOOD':    dict(power=50, fresnel='#(ai,32,128,1)fresnel(0.6,0.6)', base=0.06, gloss=0.35, metal=0.0, dmg='generic_wood_damage_mc', des='generic_wood_destruct_mc'),
    'LEATHER': dict(power=70, fresnel='#(ai,64,64,1)fresnel(0.85,0.36)', base=0.09, gloss=0.40, metal=0.0, dmg='generic_damage_mc', des='generic_destruct_mc'),
    'CLOTH':   dict(power=60, fresnel='#(ai,64,64,1)fresnel(0.85,0.36)', base=0.05, gloss=0.25, metal=0.0, dmg='generic_damage_mc', des='generic_destruct_mc'),
    'STONE':   dict(power=20, fresnel='#(ai,32,128,1)fresnel(0.6,0.6)', base=0.03, gloss=0.15, metal=0.0, dmg='generic_damage_mc', des='generic_destruct_mc'),
    'GLASS':   dict(power=2500, fresnel='#(ai,32,128,1)fresnel(2.86,0.1)', base=0.17, gloss=1.0, metal=0.0, dmg='', des=''),
}
SURFACE_ITEMS = (('AUTO', 'Automatic', 'By the name, maps and kind of model'), ('METAL', 'Metal', ''), ('PAINT', 'Paint', ''),
                 ('PLASTIC', 'Plastic', ''), ('RUBBER', 'Rubber', ''), ('WOOD', 'Wood', ''), ('LEATHER', 'Leather', ''),
                 ('CLOTH', 'Cloth', ''), ('STONE', 'Stone and Concrete', ''), ('GLASS', 'Glass', ''))
# metals: the strongest specular in SMDI.G (effective gloss of a matte vanilla weapon 0.10-0.18, polished steel 0.3-0.5)
METAL_PEAK = 0.32
WORDS = (
    ('GLASS', r'glass|lens|window|windw|windshield|windscreen|sklo|okno|glas|vitre|vetro|стекл'),
    ('RUBBER', r'rubber|tire|tyre|guma|pneu|резин'),
    ('WOOD', r'wood|oak|walnut|birch|plank|timber|dreve|dřev|drev|дерев'),
    ('LEATHER', r'leather|kuze|kůže|кож'),
    ('CLOTH', r'cloth|fabric|strap|sling|cordura|nylon|canvas|textile|latka|látk|ткан'),
    ('PAINT', r'paint|carpaint|lak|body_paint'),
    ('STONE', r'concrete|brick|stone|plaster|beton|cihl|kamen|kámen|бетон'),
    ('METAL', r'metal|steel|iron|chrome|alu|brass|copper|barrel|bolt|ocel|kov|желез|метал'),
    ('PLASTIC', r'plastic|polymer|plast|пласт'),
)
# default surface by the kind of model
KIND_DEFAULT = {'weapon': 'METAL', 'clothing': 'CLOTH', 'item': 'PLASTIC', 'vehicle': 'PAINT', 'building': 'STONE', 'creature': 'CLOTH'}

UV = "class uvTransform{aside[]={%g,0,0};up[]={0,%g,0};dir[]={0,0,0};pos[]={0,0,0};};"


def _proc(rgba, tag):
    return '#(argb,8,8,3)color(%s,%s)' % (','.join('%.3g' % v for v in rgba), tag)


def rvmat_text(p):
    """p: ambient diffuse forced emissive specular power stages[1..7] (texture, uv multiplier or None) flags."""
    f = lambda v: '{%s}' % ','.join('%.4g' % x for x in v)
    out = [f"ambient[]={f(p['ambient'])};", f"diffuse[]={f(p['diffuse'])};", f"forcedDiffuse[]={f(p['forced'])};",
           f"emmisive[]={f(p['emissive'])};", f"specular[]={f(p['specular'])};", 'specularPower=%g;' % p['power']]
    if p.get('flags'):
        out.append('renderFlags[]={%s};' % ','.join(f'"{x}"' for x in p['flags']))
    out += ['PixelShaderID="Super";', 'VertexShaderID="Super";']
    for i, (tex, uv) in enumerate(p['stages'], 1):
        if uv is None:
            out.append(f'class Stage{i}{{texture="{tex}";uvSource="none";}};')
        else:
            out.append(f'class Stage{i}{{texture="{tex}";uvSource="tex";{UV % (uv, uv)}}};')
    return '\n'.join(out) + '\n'


# ---------------------------------------------------------------- reading materials
_CHANNEL = {'R': 0, 'Red': 0, 'X': 0, 'G': 1, 'Green': 1, 'Y': 1, 'B': 2, 'Blue': 2, 'Z': 2, 'Alpha': 3}


def _bsdf(material):
    if not material or not material.use_nodes:
        return None
    return next((n for n in material.node_tree.nodes if n.type == 'BSDF_PRINCIPLED'), None)


def _walk(inp):
    """Find the image and channel behind a node input (Separate RGB/Color, Invert). Returns (image, channel, invert) or None."""
    if inp is None or not inp.is_linked:
        return None
    link = inp.links[0]; node = link.from_node; sock = link.from_socket; ch = None; inv = False
    for _ in range(10):
        if node.type == 'TEX_IMAGE':
            if ch is None:
                ch = 3 if sock.name == 'Alpha' else -1
            return (node.image, ch, inv) if node.image else None
        if node.type in ('SEPRGB', 'SEPARATE_COLOR', 'SEPXYZ', 'SEPARATE_XYZ'):
            ch = _CHANNEL.get(sock.name, ch)
        elif node.type == 'INVERT':
            inv = not inv
        elif node.type == 'NORMAL_MAP' or node.type == 'BUMP':
            pass
        linked = [s for s in node.inputs if s.is_linked]
        pref = [s for s in linked if s.name in ('Color', 'Image', 'Vector', 'Fac')]
        nxt = (pref or linked)
        if node.type == 'INVERT':
            nxt = [s for s in linked if s.name == 'Color'] or nxt
        if not nxt:
            return None
        link = nxt[0].links[0]; node = link.from_node; sock = link.from_socket
    return None


def _value(bsdf, name, default):
    s = bsdf.inputs.get(name) if bsdf else None
    if s is None:
        return default, False
    if s.is_linked:
        return None, True
    v = s.default_value
    return (float(v) if not hasattr(v, '__len__') else tuple(v)), False


def _occlusion_input(material):
    """glTF import: occlusion goes into the group 'glTF Settings' / 'glTF Material Output', input Occlusion."""
    if not material or not material.use_nodes:
        return None
    for n in material.node_tree.nodes:
        if n.type == 'GROUP' and n.inputs.get('Occlusion') is not None and n.inputs['Occlusion'].is_linked:
            return n.inputs['Occlusion']
    return None


COLOR_WORDS = r'(base_?colou?r|albedo|diffuse|colou?r|_col|_bc|_co|_d|_basecolor)$'
SIBLINGS = (  # (pattern of the name end, [(kind, channel)])
    (r'(occlusion_?roughness_?metal(lic|ness)?|_orm|_arm)$', [('ao', 0), ('rough', 1), ('metal', 2)]),
    (r'(metal(lic|ness)?_?roughness|_mr)$', [('rough', 1), ('metal', 2)]),
    (r'(roughness|_rough|_r)$', [('rough', -1)]),
    (r'(glossiness|_gloss|_g)$', [('gloss', -1)]),
    (r'(metal(lic|ness)?|_metal|_m)$', [('metal', -1)]),
    (r'(ambient_?occlusion|occlusion|mixed_?ao|_ao)$', [('ao', -1)]),
)
IMG_EXT = ('.png', '.jpg', '.jpeg', '.tga', '.tif', '.tiff', '.bmp')


def siblings(image):
    """Maps next to the colour texture (Gun_BaseColor.png -> Gun_Roughness.png, Gun_ORM.png...) when the FBX does not connect them."""
    if image is None or bpy is None:
        return {}
    path = bpy.path.abspath(image.filepath or '')
    folder = os.path.dirname(path)
    stem = os.path.splitext(os.path.basename(path))[0].lower()
    prefix = re.sub(COLOR_WORDS, '', stem)
    if not prefix or prefix == stem or not os.path.isdir(folder):
        return {}
    found = {}
    for f in sorted(os.listdir(folder)):
        s, ext = os.path.splitext(f.lower())
        if ext not in IMG_EXT or not s.startswith(prefix) or s == stem:
            continue
        rest = s[len(prefix):]
        for pattern, kinds in SIBLINGS:
            if rest and len(rest) <= 32 and re.search(pattern, s):
                for kind, ch in kinds:
                    found.setdefault(kind, (os.path.join(folder, f), ch))
                break
    return found


def _load(path):
    try:
        return bpy.data.images.load(path, check_existing=True)
    except RuntimeError:
        return None


def _pixels(image, w, h):
    """The image as an (h, w, 4) array of the wanted size; None without data."""
    from .clothing_package import _usable_image
    image = _usable_image(image)
    if image is None or not image.size[0]:
        return None
    copy = image.copy()
    if tuple(copy.size) != (w, h):
        copy.scale(w, h)
    px = np.empty(w * h * 4, dtype=np.float32); copy.pixels.foreach_get(px)
    bpy.data.images.remove(copy)
    return px.reshape(h, w, 4)


def _channel(image, ch, inv, w, h):
    px = _pixels(image, w, h)
    if px is None:
        return None
    a = px[:, :, :3].mean(2) if ch == -1 else px[:, :, ch]
    return 1.0 - a if inv else a


def _srgb(c):
    return 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


# ---------------------------------------------------------------- surface
def surface_of(material, kind, metal_hint=None, image_name=''):
    """Kind of surface: the manual choice on the material, words in the name, the maps, the kind of model."""
    if material is not None:
        chosen = str(getattr(material, 'dayz_surface', 'AUTO') or 'AUTO').upper()
        if chosen in SURFACES:
            return chosen
    text = ((material.name if material else '') + ' ' + image_name).lower()
    for surface, pattern in WORDS:
        if re.search(pattern, text):
            if surface == 'GLASS' and re.search(r'opaque|mirror|frame|_ram\b|rameno', text):
                continue
            return surface
    bsdf = _bsdf(material)
    if bsdf is not None:
        tr, _ = _value(bsdf, 'Transmission', 0.0) if bsdf.inputs.get('Transmission') else _value(bsdf, 'Transmission Weight', 0.0)
        if isinstance(tr, float) and tr > 0.5:
            return 'GLASS'
    default = KIND_DEFAULT.get(kind, 'PLASTIC')
    if metal_hint is not None:
        if metal_hint > 0.5:
            return 'METAL'
        # the map says non-metal (grip, tape, holster): plastic instead of metal / paint on weapons and cars
        if metal_hint < 0.3 and default in ('METAL', 'PAINT'):
            return 'PLASTIC'
    return default


# ---------------------------------------------------------------- writing
def _save(arr, path):
    """arr (h, w, 4) 0..1 -> PNG (rows bottom up, as Blender reads them)."""
    h, w = arr.shape[:2]
    img = bpy.data.images.new('dmt_tmp', w, h, alpha=True)
    img.pixels.foreach_set(np.ascontiguousarray(arr, dtype=np.float32).ravel())
    img.filepath_raw = path; img.file_format = 'PNG'; img.save(); bpy.data.images.remove(img)


def _paa(tools, png, paa):
    from .clothing_package import _to_paa
    return bool(tools) and _to_paa(tools, png, paa)


def _map_size(color):
    from .clothing_package import _power_of_two
    if color is not None and color.size[0]:
        return min(_power_of_two(color.size[0]), 2048), min(_power_of_two(color.size[1]), 2048)
    return 512, 512


def build_material(material, kind, stem, data, paa_prefix, tools, tmp, calm=False):
    """Textures and rvmat of one material. Returns (texture for the model, rvmat parameters, surface)."""
    from .clothing_package import _material_image, _save_png
    bsdf = _bsdf(material)
    color = _material_image(material, 'Base Color')
    normal = _material_image(material, 'Normal')
    sib = siblings(color)
    w, h = _map_size(color)
    # map sources: connected nodes come before files next to the texture
    src = {}
    for key, socket in (('metal', 'Metallic'), ('rough', 'Roughness')):
        hit = _walk(bsdf.inputs.get(socket)) if bsdf else None
        if hit:
            src[key] = hit
    occ = _walk(_occlusion_input(material))
    if occ:
        src['ao'] = occ
    for key, (path, ch) in sib.items():
        if key == 'gloss':
            if 'rough' not in src:
                img = _load(path)
                if img: src['rough'] = (img, ch, True)
        elif key not in src:
            img = _load(path)
            if img: src[key] = (img, ch, False)
    metal_val, _ = _value(bsdf, 'Metallic', 0.0)
    rough_val, _ = _value(bsdf, 'Roughness', 0.5)
    metal = _channel(*src['metal'], w, h) if 'metal' in src else None
    rough = _channel(*src['rough'], w, h) if 'rough' in src else None
    ao = _channel(*src['ao'], w, h) if 'ao' in src else None
    hint = float(metal.mean()) if metal is not None else (metal_val if isinstance(metal_val, float) and metal_val > 0 else None)
    surface = surface_of(material, kind, hint, os.path.basename(color.filepath) if color is not None else '')
    S = SURFACES[surface]
    from .compat import alpha_mode as _am
    alpha_mode = _am(material)
    alpha_val, alpha_linked = _value(bsdf, 'Alpha', 1.0)
    cut = alpha_mode != 'OPAQUE' and alpha_linked and color is not None
    # ---- colour
    texture = None; nohq = _proc((0.5, 0.5, 1, 1), 'NOHQ')
    if color is not None and tools:
        suffix = '_ca' if cut else '_co'
        png = os.path.join(tmp, stem + suffix + '.png'); _save_png(color, png, keep_alpha=cut)
        if _paa(tools, png, os.path.join(data, stem + suffix + '.paa')):
            texture = paa_prefix + suffix + '.paa'
    if normal is not None and tools:
        png = os.path.join(tmp, stem + '_nohq.png')
        _save_png(normal, png, True, calm=calm)
        if _paa(tools, png, os.path.join(data, stem + '_nohq.paa')):
            nohq = paa_prefix + '_nohq.paa'
    base_rgb = (0.45, 0.45, 0.42)
    if bsdf is not None:
        base_rgb = tuple(_srgb(c) for c in bsdf.inputs['Base Color'].default_value[:3])
    # ---- glass
    if surface == 'GLASS':
        if not (texture and cut):
            a = alpha_val if isinstance(alpha_val, float) and alpha_val < 0.99 else 0.4
            tint = tuple(0.12 * c for c in base_rgb) if color is None else (0.06, 0.07, 0.08)
            texture = _proc(tint + (min(max(a, 0.15), 0.7),), 'CA')
        params = dict(ambient=(0.75, 0.75, 0.75, 0.125), diffuse=(0.3, 0.3, 0.3, 0.5), forced=(1.4, 1.4, 1.4, 0.24),
                      emissive=(0, 0, 0, 1), specular=(0.172, 0.172, 0.172, 1), power=S['power'], flags=['noZwrite'],
                      stages=[(nohq, 1), (_proc((0.5, 0.5, 0.5, 1), 'DT'), 1), (_proc((0, 0, 0, 0), 'MC'), 1),
                              (_proc((1, 1, 1, 1), 'AS'), 1), (_proc((1, 1, 1, 1), 'SMDI'), 1), (S['fresnel'], None), (ENV, None)])
        return texture, params, surface
    if not texture:
        texture = _proc(base_rgb + (1,), 'CO')
    # ---- SMDI: R=1, G=specular strength (metal stronger, matte weaker), B=gloss
    default_rough = not isinstance(rough_val, float) or abs(rough_val - 0.5) < 1e-4
    if metal is None:
        m = metal_val if isinstance(metal_val, float) and metal_val > 0 else S['metal']
    if rough is not None:
        gloss = 1.0 - rough
    else:
        gloss = S['gloss'] if default_rough else 1.0 - rough_val
    mm = metal if metal is not None else m
    spec = (S['base'] + (METAL_PEAK - S['base']) * np.clip(mm, 0, 1)) * (0.35 + 0.65 * np.clip(gloss, 0, 1))
    if np.ndim(spec) == 0 and np.ndim(gloss) == 0:
        smdi = _proc((1, float(spec), float(gloss), 1), 'SMDI')
    else:
        arr = np.ones((h, w, 4), np.float32)
        arr[:, :, 1] = np.broadcast_to(spec, (h, w)); arr[:, :, 2] = np.broadcast_to(np.clip(gloss, 0, 1), (h, w))
        png = os.path.join(tmp, stem + '_smdi.png'); _save(arr, png)
        smdi = paa_prefix + '_smdi.paa' if _paa(tools, png, os.path.join(data, stem + '_smdi.paa')) else _proc((1, float(np.mean(spec)), float(np.mean(gloss)), 1), 'SMDI')
    # ---- AS: occlusion in G, R and B white
    as_tex = _proc((1, 1, 1, 1), 'AS')
    if ao is not None:
        arr = np.ones((h, w, 4), np.float32); arr[:, :, 1] = np.clip(ao, 0, 1)
        png = os.path.join(tmp, stem + '_as.png'); _save(arr, png)
        if _paa(tools, png, os.path.join(data, stem + '_as.paa')):
            as_tex = paa_prefix + '_as.paa'
    # ---- glowing faces (display, indicator)
    emissive = (0, 0, 0, 1)
    from .compat import bsdf_input
    _em = bsdf_input(bsdf, 'Emission Color', 'Emission') if bsdf is not None else None
    if _em is not None and _em.type in ('RGBA', 'VECTOR'):
        ec = _em.default_value[:3]
        es, _ = _value(bsdf, 'Emission Strength', 1.0)
        es = es if isinstance(es, float) else 1.0
        if max(ec) > 0.01 and es > 0:
            # a lit vanilla car light has emmisive around 6
            emissive = tuple(min(c * es * 2.0, 6.0) for c in ec) + (1,)
    params = dict(ambient=(1, 1, 1, 1), diffuse=(1, 1, 1, 1), forced=(0, 0, 0, 0), emissive=emissive,
                  specular=(1, 1, 1, 1), power=S['power'],
                  stages=[(nohq, 1), (_proc((0.5, 0.5, 0.5, 1), 'DT'), 1), (_proc((0, 0, 0, 0), 'MC'), 1),
                          (as_tex, 1), (smdi, 1), (S['fresnel'], None), (ENV, None)])
    return texture, params, surface


def damage_params(params, surface, level):
    """_damage / _destruct as in vanilla: the damage macro texture in Stage3 (UV 4x), weaker specular."""
    p = dict(params); st = list(p['stages'])
    if surface == 'GLASS':
        st[0] = (VEH + 'glass_ruined_nohq.paa', 1)
        st[4] = (VEH + ('glass_damaged_smdi.paa' if level == 'damage' else 'glass_ruined_smdi.paa'), 1)
        p['stages'] = st
        return p
    S = SURFACES[surface]
    st[2] = (CH + (S['dmg'] if level == 'damage' else S['des']) + '.paa', 4)
    k = 0.7 if level == 'damage' else 0.35
    p['specular'] = tuple(v * k for v in p['specular'][:3]) + (1,)
    p['stages'] = st
    return p


def write_all(params, surface, data, stem):
    for suffix, p in (('', params), ('_damage', damage_params(params, surface, 'damage')), ('_destruct', damage_params(params, surface, 'destruct'))):
        with open(os.path.join(data, stem + suffix + '.rvmat'), 'w', encoding='ascii', newline='\n') as h:
            h.write(rvmat_text(p))


def health_levels(slots):
    """healthLevels[] from the own rvmats: 1.0/0.7 the base one, 0.5/0.3 _damage, 0.0 _destruct."""
    rv = []
    for _t, r in slots:
        if r and r.lower().endswith('.rvmat') and r not in rv:
            rv.append(r)
    if not rv:
        return None
    q = lambda suffix: ','.join('"%s"' % r.replace('.rvmat', suffix + '.rvmat') for r in rv)
    return '{1.0,{%s}},{0.7,{%s}},{0.5,{%s}},{0.3,{%s}},{0.0,{%s}}' % (q(''), q(''), q('_damage'), q('_damage'), q('_destruct'))


def vanilla_hitpoints(chain, default=100):
    """Hitpoints of the vanilla template (the "weapon_hitpoints" part of the vanilla library), so the weapon lasts as long
    after its DamageSystem is rewritten. default when the library part is not built or knows none of chain."""
    try:
        from . import vanilla_weapons
        return vanilla_weapons.hitpoints(chain, default)
    except Exception:
        return default


def damage_system(slots, hitpoints, tabs=2):
    """DamageSystem block with healthLevels from the own rvmats (inherited vanilla levels would switch only vanilla materials)."""
    levels = health_levels(slots)
    if not levels:
        return ''
    t = '\t' * tabs
    return (f'{t}class DamageSystem\n{t}{{\n{t}\tclass GlobalHealth\n{t}\t{{\n{t}\t\tclass Health\n{t}\t\t{{\n'
            f'{t}\t\t\thitpoints = {hitpoints:g};\n{t}\t\t\thealthLevels[] = {{{levels}}};\n{t}\t\t}};\n{t}\t}};\n{t}}};\n')


__all__ = ('damage_system', 'vanilla_hitpoints','SURFACES', 'SURFACE_ITEMS', 'build_material', 'damage_params', 'health_levels', 'rvmat_text', 'siblings', 'surface_of', 'write_all')
