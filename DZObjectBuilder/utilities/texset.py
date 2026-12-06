# The DayZ texture set and Super material made from a PBR material.
#
# PBR maps (base color, normal, metallic, roughness or gloss, ambient occlusion, also packed as ORM
# or metallic-roughness) become the vanilla set:
#   _co / _ca   color, _ca when the alpha is used (glass, mesh, foliage)
#   _nohq       normal map with the green channel flipped (DirectX convention)
#   _smdi       R = 1, G = specular strength, B = gloss
#   _as         ambient shadow, occlusion in G
# and a Super shader rvmat whose header values depend on the kind of surface. Each rvmat gets a
# _damage and a _destruct variant with the vanilla generic damage macro texture in Stage3, which
# the healthLevels of the config switch to.
#
# Surface values follow the vanilla materials they were read from (rifle body, wooden stock,
# ammo box, jacket, car glass). The approach is ported from DayZ Model Tools (MIT), see
# data/CREDITS.md.
#
# This module has no bpy import, so the decisions can be tested without Blender. Reading the
# Blender material and writing the images is in texset_export.py.


import math
import os
import re


SURFACES = {
    'METAL':   dict(power=100,  fresnel="#(ai,64,64,1)fresnel(1.82,0.71)", base=0.10, gloss=0.50, metal=1.0, damage="generic_damage_mc", destruct="generic_destruct_mc"),
    'PAINT':   dict(power=150,  fresnel="#(ai,64,64,1)fresnel(1,0.8)",     base=0.22, gloss=0.65, metal=0.0, damage="generic_damage_mc", destruct="generic_destruct_mc"),
    'PLASTIC': dict(power=80,   fresnel="#(ai,64,64,1)fresnel(1,0.8)",     base=0.10, gloss=0.45, metal=0.0, damage="generic_plastic_damage_mc", destruct="generic_destruct_mc"),
    'RUBBER':  dict(power=30,   fresnel="#(ai,32,128,1)fresnel(0.6,0.6)",  base=0.05, gloss=0.25, metal=0.0, damage="generic_damage_mc", destruct="generic_destruct_mc"),
    'WOOD':    dict(power=50,   fresnel="#(ai,32,128,1)fresnel(0.6,0.6)",  base=0.06, gloss=0.35, metal=0.0, damage="generic_wood_damage_mc", destruct="generic_wood_destruct_mc"),
    'LEATHER': dict(power=70,   fresnel="#(ai,64,64,1)fresnel(0.85,0.36)", base=0.09, gloss=0.40, metal=0.0, damage="generic_damage_mc", destruct="generic_destruct_mc"),
    'CLOTH':   dict(power=60,   fresnel="#(ai,64,64,1)fresnel(0.85,0.36)", base=0.05, gloss=0.25, metal=0.0, damage="generic_damage_mc", destruct="generic_destruct_mc"),
    'STONE':   dict(power=20,   fresnel="#(ai,32,128,1)fresnel(0.6,0.6)",  base=0.03, gloss=0.15, metal=0.0, damage="generic_damage_mc", destruct="generic_destruct_mc"),
    'GLASS':   dict(power=2500, fresnel="#(ai,32,128,1)fresnel(2.86,0.1)", base=0.17, gloss=1.00, metal=0.0, damage="", destruct=""),
}

SURFACE_ITEMS = (
    ('AUTO', "Auto", "From the material name, its maps and the asset type"),
    ('METAL', "Metal", ""),
    ('PAINT', "Paint", "Painted metal, car body"),
    ('PLASTIC', "Plastic", ""),
    ('RUBBER', "Rubber", ""),
    ('WOOD', "Wood", ""),
    ('LEATHER', "Leather", ""),
    ('CLOTH', "Cloth", ""),
    ('STONE', "Stone", "Stone, concrete, brick, plaster"),
    ('GLASS', "Glass", "Transparent, drawn without depth write")
)

# Strongest specular of a fully metallic texel. Matte vanilla weapons sit at 0.10-0.18, polished
# steel at 0.3-0.5.
METAL_PEAK = 0.32

# Checked in this order: glass before metal, so "window_frame_metal" is still caught by the
# exclusion below and not called glass.
SURFACE_WORDS = (
    ('GLASS', r"glass|lens|window|windshield|windscreen|vitre|vetro|sklo|стекл"),
    ('RUBBER', r"rubber|tire|tyre|guma|pneu|резин"),
    ('WOOD', r"wood|oak|walnut|birch|plank|timber|dřev|drev|дерев"),
    ('LEATHER', r"leather|kůže|kuze|кож"),
    ('CLOTH', r"cloth|fabric|strap|sling|cordura|nylon|canvas|textile|látk|latka|ткан"),
    ('PAINT', r"paint|carpaint|body_paint|лак"),
    ('STONE', r"concrete|brick|stone|plaster|beton|бетон|кирпич"),
    ('METAL', r"metal|steel|iron|chrome|alu|brass|copper|barrel|bolt|ocel|желез|метал"),
    ('PLASTIC', r"plastic|polymer|пласт"),
)
GLASS_EXCLUDE = r"opaque|mirror|frame"

# Fallback surface by asset type (props/project.py asset_types)
TYPE_SURFACE = {
    'ITEM': 'PLASTIC',
    'CONTAINER': 'PLASTIC',
    'CLOTHING': 'CLOTH',
    'BUILDING': 'STONE',
    'PROP': 'STONE',
    'CUSTOM': 'PLASTIC',
    'WEAPON': 'METAL',
    'VEHICLE': 'PAINT',
    'CREATURE': 'LEATHER',
}

DATA_CHARACTERS = "dz\\characters\\data\\"
DATA_VEHICLES = "dz\\vehicles\\data\\"
ENV_MAP = "dz\\data\\data\\env_land_co.paa"


def classify_surface(text, chosen='AUTO', transmission=0.0, metal_hint=None, asset_type='ITEM'):
    """Surface of a material.

    text: material name and color texture name. chosen: the manual choice on the material.
    transmission: Principled transmission value. metal_hint: mean metalness of the map or the
    metallic value, None when unknown."""

    if chosen in SURFACES:
        return chosen

    text = (text or "").lower()
    for surface, pattern in SURFACE_WORDS:
        if re.search(pattern, text):
            if surface == 'GLASS' and re.search(GLASS_EXCLUDE, text):
                continue

            return surface

    if transmission > 0.5:
        return 'GLASS'

    default = TYPE_SURFACE.get(asset_type, 'PLASTIC')
    if metal_hint is not None:
        if metal_hint > 0.5:
            return 'METAL'

        # The map says non-metal (grip, strap, holster): plastic rather than the metal default
        if metal_hint < 0.3 and default in ('METAL', 'PAINT'):
            return 'PLASTIC'

    return default


def power_of_two(value, cap=2048):
    """Nearest power of two, between 4 and cap."""

    return int(min(2 ** int(round(math.log2(max(value, 4)))), cap))


def procedural(rgba, tag):
    return "#(argb,8,8,3)color(%s,%s)" % (",".join("%.3g" % value for value in rgba), tag)


def specular_strength(metal, gloss, surface):
    """SMDI green for a metalness and gloss (floats or numpy arrays)."""

    base = SURFACES[surface]['base']
    try:
        import numpy as np
        metal = np.clip(metal, 0, 1)
        gloss = np.clip(gloss, 0, 1)
    except ImportError:
        metal = min(max(metal, 0), 1)
        gloss = min(max(gloss, 0), 1)

    return (base + (METAL_PEAK - base) * metal) * (0.35 + 0.65 * gloss)


def srgb(value):
    if value <= 0.0031308:
        return 12.92 * value

    return 1.055 * value ** (1 / 2.4) - 0.055


# ----------------------------------------------------------------------------
# Sibling maps: Gun_BaseColor.png -> Gun_Roughness.png, Gun_ORM.png, ...
# ----------------------------------------------------------------------------

COLOR_SUFFIX = r"(base_?colou?r|albedo|diffuse|colou?r|_col|_bc|_co|_d)$"
SIBLING_PATTERNS = (  # (end of the file name, [(map, channel)]), channel -1 = luminance
    (r"(occlusion_?roughness_?metal(lic|ness)?|_orm|_arm)$", [('ao', 0), ('rough', 1), ('metal', 2)]),
    (r"(metal(lic|ness)?_?roughness|_mr)$", [('rough', 1), ('metal', 2)]),
    (r"(roughness|_rough|_r)$", [('rough', -1)]),
    (r"(glossiness|_gloss|_g)$", [('gloss', -1)]),
    (r"(metal(lic|ness)?|_metal|_m)$", [('metal', -1)]),
    (r"(ambient_?occlusion|occlusion|mixed_?ao|_ao)$", [('ao', -1)]),
)
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".tga", ".tif", ".tiff", ".bmp")


def sibling_maps(color_path, listing=None):
    """Maps beside a color texture that the importer did not connect. Returns {map: (path, channel)}.

    listing: file names in the folder (for tests); read from disk when None."""

    if not color_path:
        return {}

    folder = os.path.dirname(color_path)
    stem = os.path.splitext(os.path.basename(color_path))[0].lower()
    prefix = re.sub(COLOR_SUFFIX, "", stem)
    if not prefix or prefix == stem:
        return {}

    if listing is None:
        try:
            listing = os.listdir(folder)
        except OSError:
            return {}

    found = {}
    for name in sorted(listing):
        lower_stem, ext = os.path.splitext(name.lower())
        if ext not in IMAGE_EXTENSIONS or not lower_stem.startswith(prefix) or lower_stem == stem:
            continue

        rest = lower_stem[len(prefix):]
        if not rest or len(rest) > 32:
            continue

        for pattern, maps in SIBLING_PATTERNS:
            if re.search(pattern, lower_stem):
                for kind, channel in maps:
                    found.setdefault(kind, (os.path.join(folder, name), channel))
                break

    return found


# ----------------------------------------------------------------------------
# RVMAT
# ----------------------------------------------------------------------------

def _array(values):
    return "{%s}" % ", ".join("%.4g" % value for value in values)


def rvmat_text(params):
    """Super shader rvmat in the vanilla layout.

    params: ambient, diffuse, forced, emissive, specular (4 floats each), power, flags (list),
    stages: 7 tuples of (texture, uv scale), uv scale None for stages without UVs (fresnel, env)."""

    lines = [
        "ambient[] = %s;" % _array(params['ambient']),
        "diffuse[] = %s;" % _array(params['diffuse']),
        "forcedDiffuse[] = %s;" % _array(params['forced']),
        "emmisive[] = %s;" % _array(params['emissive']),
        "specular[] = %s;" % _array(params['specular']),
        "specularPower = %g;" % params['power'],
    ]
    if params.get('flags'):
        lines.append("renderFlags[] = {%s};" % ", ".join('"%s"' % flag for flag in params['flags']))

    lines.append('PixelShaderID = "Super";')
    lines.append('VertexShaderID = "Super";')

    for index, (texture, uv) in enumerate(params['stages'], 1):
        lines.append("class Stage%d" % index)
        lines.append("{")
        lines.append('\ttexture = "%s";' % texture)
        if uv is None:
            lines.append('\tuvSource = "none";')
        else:
            lines.append('\tuvSource = "tex";')
            lines.append("\tclass uvTransform")
            lines.append("\t{")
            lines.append("\t\taside[] = {%g, 0, 0};" % uv)
            lines.append("\t\tup[] = {0, %g, 0};" % uv)
            lines.append("\t\tdir[] = {0, 0, 0};")
            lines.append("\t\tpos[] = {0, 0, 0};")
            lines.append("\t};")
        lines.append("};")

    return "\n".join(lines) + "\n"


def material_params(surface, nohq, smdi, as_map, emissive=(0, 0, 0, 1)):
    """Header and stages of an opaque Super material."""

    s = SURFACES[surface]
    return dict(
        ambient = (1, 1, 1, 1),
        diffuse = (1, 1, 1, 1),
        forced = (0, 0, 0, 0),
        emissive = emissive,
        specular = (1, 1, 1, 1),
        power = s['power'],
        flags = [],
        stages = [
            (nohq, 1),
            (procedural((0.5, 0.5, 0.5, 1), "DT"), 1),
            (procedural((0, 0, 0, 0), "MC"), 1),
            (as_map, 1),
            (smdi, 1),
            (s['fresnel'], None),
            (ENV_MAP, None),
        ]
    )


def glass_params(nohq):
    s = SURFACES['GLASS']
    return dict(
        ambient = (0.75, 0.75, 0.75, 0.125),
        diffuse = (0.3, 0.3, 0.3, 0.5),
        forced = (1.4, 1.4, 1.4, 0.24),
        emissive = (0, 0, 0, 1),
        specular = (0.172, 0.172, 0.172, 1),
        power = s['power'],
        flags = ["noZwrite"],
        stages = [
            (nohq, 1),
            (procedural((0.5, 0.5, 0.5, 1), "DT"), 1),
            (procedural((0, 0, 0, 0), "MC"), 1),
            (procedural((1, 1, 1, 1), "AS"), 1),
            (procedural((1, 1, 1, 1), "SMDI"), 1),
            (s['fresnel'], None),
            (ENV_MAP, None),
        ]
    )


def damage_params(params, surface, level):
    """The _damage or _destruct variant: damage macro in Stage3, weaker specular."""

    out = dict(params)
    stages = list(params['stages'])

    if surface == 'GLASS':
        stages[0] = (DATA_VEHICLES + "glass_ruined_nohq.paa", 1)
        stages[4] = (DATA_VEHICLES + ("glass_damaged_smdi.paa" if level == 'damage' else "glass_ruined_smdi.paa"), 1)
    else:
        s = SURFACES[surface]
        stages[2] = (DATA_CHARACTERS + s[level] + ".paa", 1)
        factor = 0.7 if level == 'damage' else 0.35
        out['specular'] = tuple(value * factor for value in params['specular'][:3]) + (1,)

    out['stages'] = stages
    return out


def health_levels(rvmats):
    """healthLevels[] for the config: own materials, then _damage, then _destruct."""

    unique = []
    for path in rvmats:
        if path and path.lower().endswith(".rvmat") and path not in unique:
            unique.append(path)

    if not unique:
        return ""

    def listed(suffix):
        return ", ".join('"%s"' % (path[:-6] + suffix + ".rvmat") for path in unique)

    return "{1.0, {%s}}, {0.7, {%s}}, {0.5, {%s}}, {0.3, {%s}}, {0.0, {%s}}" % (
        listed(""), listed(""), listed("_damage"), listed("_damage"), listed("_destruct")
    )
