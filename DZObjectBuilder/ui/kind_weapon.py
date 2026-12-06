# The WEAPON kind of the DayZ tab: firearms and melee weapons fitted to a vanilla weapon template.
# Ported from DayZ Model Tools (modules/weapon_ui.py and the weapon part of modules/model_check.py), MIT License,
# Copyright (c) 2026 the DMT authors. See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
#
#   2. Vanilla Template   Firearm / Melee, Suggest Template, the template list, optic settings for firearms
#   3. Check              what the fit finds: orientation, magazine, attachments (colored on the model)
#   4. Into the Game      Create Weapon: P3D(s), textures, model.cfg and config.cpp in <P:>\<Mod>\<Class>
#
# The template decides how the weapon behaves in game (it inherits the template class): weight, inventory size,
# magazines, animations and hitpoints all come from it.


import os
import re
import tempfile
import traceback
import zlib

import bpy

from ..utilities import generic as utils
from . import kinds


KIND = 'WEAPON'

CATEGORY_LABELS = {
    'rifle': "Rifle",
    'pistol': "Pistol",
    'shotgun': "Shotgun",
    'double_barrel': "Double Barrel",
    'single_shot': "Single Shot",
    'bolt_external': "Bolt Action (Magazine)",
    'bolt_inner': "Bolt Action",
    'launcher': "Launcher / Flare Gun",
    'archery': "Bow / Crossbow",
    'pistol_nonlethal': "Non-Lethal Pistol",
    'other': "Other",
    'melee_blade': "Blade (Knife, Axe)",
    'melee_blunt': "Blunt (Bat, Knuckles)",
    'melee_powered': "Powered (Chainsaw, Stun Baton)",
}

ATT_NAMES = {'muzzle': "suppressor", 'optic': "optic", 'buttstock': "stock", 'handguard': "handguard", 'light': "flashlight"}

PREVIEW = "DayZ Check"
COLORS = ((0.95, 0.15, 0.1, 1), (1.0, 0.55, 0.05, 1), (0.95, 0.9, 0.1, 1), (0.2, 0.85, 0.25, 1), (0.1, 0.7, 0.95, 1), (0.6, 0.3, 0.95, 1), (0.95, 0.3, 0.7, 1))


def _is_melee(entry):
    return str(entry.get('category', '')).startswith('melee')


def _library():
    from ..fit import library
    from ..fit import weapon_templates
    if "weapons" not in library.BUILDERS:
        library.load_builders()
    return weapon_templates.load_library()


def _templates_path():
    from ..fit import library
    try:
        return library.path("weapon_templates.json")
    except Exception:
        return ""


# ------------------------------------------------------------------------------------- enum items

def _category_order(category):
    order = list(CATEGORY_LABELS)
    return (order.index(category) if category in order else len(order), category)


_ITEMS = {}
_TEMPLATE_ITEMS = {}  # Blender keeps pointers to the item strings: the lists are never freed


def _number(name, used):
    """Stable enum number of a template (the stored value survives a library rebuild)."""

    number = zlib.crc32(name.encode("utf8")) & 0x3FFFFFFF
    while number in used:
        number = (number + 1) & 0x3FFFFFFF
    used.add(number)
    return number


def template_items(self, context):
    melee = getattr(self, "kind", 'FIREARM') == 'MELEE'
    path = _templates_path()
    stamp = os.path.getmtime(path) if path and os.path.isfile(path) else None
    key = (melee, stamp)
    if key in _TEMPLATE_ITEMS:
        return _TEMPLATE_ITEMS[key]

    items = []
    if stamp is not None:
        try:
            lib = _library()
        except Exception:
            lib = {}
        rows = sorted(((name, entry) for name, entry in lib.items() if _is_melee(entry) == melee and 'testbed' not in name.lower()),
                      key=lambda row: (_category_order(row[1].get('category', '')), row[0].lower()))
        used = {0}
        category = None
        if rows:
            # Number 0 is what a new scene holds: a placeholder rather than an empty field
            items.append(('NONE', "Choose a template (or Suggest Template)", "Pick the vanilla weapon yours is most like", 'QUESTION', 0))
        for name, entry in rows:
            if entry.get('category') != category:
                category = entry.get('category')
                items.append(("", CATEGORY_LABELS.get(category, category), "", 'NONE', _number("#" + str(category), used)))
            chain = entry.get('chain') or []
            parent = chain[1] if len(chain) > 1 else "-"
            items.append((name, name, "%s, parent %s" % (CATEGORY_LABELS.get(category, category), parent), 'NONE', _number(name, used)))

    if not any(item[0] for item in items):
        # not cached: shown until the library is there
        _TEMPLATE_ITEMS['missing'] = [('NONE', "No templates: build the vanilla library", "Build the weapon templates (Paths & Vanilla Library)", 'ERROR', 0)]
        return _TEMPLATE_ITEMS['missing']

    _TEMPLATE_ITEMS[key] = items
    return items


def reticle_items(self, context):
    if 'reticle' not in _ITEMS:
        from ..fit import optic_sight
        _ITEMS['reticle'] = [('AUTO', "As Vanilla", "Reticle and zoom of the vanilla optic of the template")] + \
            [(key, value[0], "Reticle of %s" % value[1].split("\\")[-1]) for key, value in optic_sight.RETICLES.items()]
    return _ITEMS['reticle']


def zoom_items(self, context):
    if 'zoom' not in _ITEMS:
        from ..fit import optic_sight
        _ITEMS['zoom'] = [('0', "As Vanilla", "Zoom of the vanilla optic (or of the chosen reticle)")] + \
            [('%g' % zoom, '%gx' % zoom, "") for zoom in optic_sight.ZOOMS]
    return _ITEMS['zoom']


def _kind_update(self, context):
    """Pick a template of the new kind, so the list never shows an invalid one."""

    items = [item for item in template_items(self, context) if item[0] and item[0] != 'NONE']
    current = self.get("template")
    if items and current not in [item[4] for item in items]:
        self.template = items[0][0]


class DZOB_PG_weapon(bpy.types.PropertyGroup):
    kind: bpy.props.EnumProperty(
        name = "Kind",
        description = "What kind of weapon the model is",
        items = (
            ('FIREARM', "Firearm", "Rifles, pistols, shotguns, launchers, bows"),
            ('MELEE', "Melee", "Knives, axes, machetes, bats, knuckles")
        ),
        default = 'FIREARM',
        update = _kind_update
    )
    template: bpy.props.EnumProperty(
        name = "Vanilla Template",
        description = ("The vanilla weapon the model is fitted to. The new weapon inherits its class: it is held, aimed,\n"
                       "reloaded and swung with that weapon's animations, and takes its weight, size, magazines and health"),
        items = template_items
    )
    optic_reticle: bpy.props.EnumProperty(
        name = "Reticle",
        description = ("What you see when aiming through a scope the model has (it becomes its own attachment).\n"
                       "As Vanilla: the reticle of the template's vanilla optic"),
        items = reticle_items
    )
    optic_zoom: bpy.props.EnumProperty(
        name = "Zoom",
        description = "Magnification of the scope. As Vanilla: the zoom of the vanilla optic or of the chosen reticle",
        items = zoom_items
    )
    optic_image: bpy.props.StringProperty(
        name = "Custom Reticle",
        description = ("Your own reticle image (PNG/JPG, transparent or on a plain background). Replaces the reticle above.\n"
                       "Needs DayZ Tools to convert it"),
        subtype = 'FILE_PATH'
    )


# ------------------------------------------------------------------------------------------ helpers

def _parts(context):
    from . import tool_dayz
    return [obj for obj in tool_dayz.source_parts(context) if obj.type == 'MESH']


def _settings(context):
    return context.scene.dzob_weapon


def _template_name(context):
    name = _settings(context).template
    if not name or name == 'NONE':
        raise RuntimeError("Pick a vanilla template first (Suggest Template, or choose one in the list)")
    return name


def sight_settings(context):
    """Optic settings of the panel for weapon_fit.build_weapon."""

    from ..fit import host

    settings = _settings(context)
    image = utils.abspath(settings.optic_image) if settings.optic_image else ''
    return {'reticle': settings.optic_reticle, 'zoom': float(settings.optic_zoom or 0), 'image': image, 'tools': host.tools_dir()}


def _shape_pick(V, lib):
    """Without a name: the template whose shape the model covers best; a stock behind it does not count when the vanilla
    weapon has its stock as a proxy."""

    import numpy as np
    from ..fit import weapon_fit as WF

    rows = []
    for k, e in lib.items():
        if _is_melee(e) or not e.get('cloud') or 'usti hlavne' not in e.get('memory', {}) or 'testbed' in k.lower():
            continue
        try:
            Q, _p = WF.orient(V, e)
        except Exception:
            continue
        P = np.stack((Q[:, 0], Q[:, 2], Q[:, 1]), axis=1)[::max(len(Q) // 600, 1)]
        C = np.array(e['cloud'])
        usti = e['memory']['usti hlavne'][0][0]
        C = C[(C[:, 0] > usti - 0.03) & (C[:, 0] < usti + 2.0)]
        stock = next((t for p, t in e.get('proxy_tris', {}).items() if 'buttstock' in p.lower()), None)
        rear = min(p[0] for p in stock) if stock else C[:, 0].max()
        inside = P[:, 0] < rear + 0.01
        a = np.sqrt(((C[:, None, :] - P[None, :, :]) ** 2).sum(2).min(1)).mean()
        b = np.sqrt(((P[inside][:, None, :] - C[None, :, :]) ** 2).sum(2).min(1)).mean() if inside.any() else 1.0
        rows.append((round(float(a + b + (0.0 if stock else 0.1 * (~inside).mean())), 4), k))
    return min(rows) if rows else None


def suggest(context):
    """(score, template) for the source model: by its name when it says what it is (AKM 47, M4, Mosin), else by shape."""

    import numpy as np
    from ..fit import melee_fit as MF

    settings = _settings(context)
    melee = settings.kind == 'MELEE'
    objs = _parts(context)
    V = np.concatenate([np.array([obj.matrix_world @ v.co for v in obj.data.vertices]) for obj in objs])
    lib = _library()

    # the name of the model or of its file often says what it is: the longest match with a vanilla class
    text = re.sub(r'[^a-z0-9]', '', ' '.join([obj.name for obj in objs] +
                                              [os.path.basename(obj.get('dayz_source_folder', '')) for obj in objs] +
                                              [m.name for obj in objs for m in obj.data.materials if m]).lower())
    named = [k for k, e in lib.items() if len(k) >= 3 and re.sub(r'[^a-z0-9]', '', k.lower()) in text and _is_melee(e) == melee and 'testbed' not in k.lower()]
    if named:
        return (0.0, max(named, key=len)), "by name"

    best = MF.suggest(V) if melee else _shape_pick(V, lib)
    if not best:
        raise RuntimeError("No fitting template found")

    return best, "by shape"


# ---------------------------------------------------------------------------------------- preview

def _preview_collection():
    return next((col for col in bpy.data.collections if col.get('dzob_check')), None)


def clear_preview():
    col = _preview_collection()
    if not col:
        return

    for obj in list(col.objects):
        mesh = obj.data
        bpy.data.objects.remove(obj)
        if mesh and mesh.users == 0:
            bpy.data.meshes.remove(mesh)
    for material in [m for m in bpy.data.materials if m.name.startswith("DZOB_check_") and m.users == 0]:
        bpy.data.materials.remove(material)
    bpy.data.collections.remove(col)


def preview(context, me, groups):
    """Color the found parts on the model: groups [(name, [face indices], color)] of the gathered mesh me (world space)."""

    import numpy as np

    clear_preview()
    col = bpy.data.collections.new(PREVIEW)
    col['dzob_check'] = True
    context.scene.collection.children.link(col)
    V = np.array([v.co for v in me.vertices])
    for name, faces, color in groups:
        if not faces:
            continue
        used = sorted({v for f in faces for v in me.polygons[f].vertices})
        remap = {v: i for i, v in enumerate(used)}
        mesh = bpy.data.meshes.new("DZOB_check_" + name)
        mesh.from_pydata([tuple(V[v]) for v in used], [], [[remap[v] for v in me.polygons[f].vertices] for f in faces])
        mesh.update()
        material = bpy.data.materials.new("DZOB_check_" + name)
        material.diffuse_color = color
        mesh.materials.append(material)
        obj = bpy.data.objects.new("Check: " + name, mesh)
        obj.show_in_front = True
        obj.color = color
        obj.hide_select = True
        col.objects.link(obj)

    return col


# ------------------------------------------------------------------------------------------- check

def check(context, report):
    """The weapon part of DMT's model check: what the fit finds in the model, before anything is written."""

    import numpy as np
    from ..fit import library
    from ..fit import weapon_fit as WF

    settings = _settings(context)
    objs = _parts(context)
    if not library.is_built("weapons"):
        report.error("The weapon templates are not built: build them in Paths & Vanilla Library (read from P:\\DZ)")
        return
    name = _template_name(context)
    lib = _library()
    entry = lib.get(name)
    if entry is None:
        report.error("Template %s is not in the library: pick another one" % name)
        return

    chain = entry.get('chain') or [name]
    report.ok("Template: %s (%s, parent %s)" % (name, CATEGORY_LABELS.get(entry.get('category'), entry.get('category')), chain[1] if len(chain) > 1 else "-"))
    if _is_melee(entry) != (settings.kind == 'MELEE'):
        report.warning("The template is a %s, but the kind is set to %s" % ("melee weapon" if _is_melee(entry) else "firearm", settings.kind.title()))

    triangles = sum(len(obj.data.loop_triangles) for obj in objs)
    if triangles > 60000:
        report.warning("%d triangles: a LOD over 65535 vertices is refused by binarize. Reduce the model if Create stops" % triangles)

    if _is_melee(entry):
        clear_preview()
        report.info("Melee weapon: it is rotated to match %s, nothing else is separated" % name)
        return

    log = {}
    A = WF.analyze_weapon(objs, name, log)
    me = A['me']
    try:
        Q, label, part, att = A['Q'], A['label'], A['part_name'], A['att']
        size = np.ptp(Q, axis=0)
        report.info("Weapon length %.2f m" % float(size.max()))
        score = getattr(WF, 'LAST_FRAME_SCORE', None)
        if score is not None and score < 0.3:
            report.warning("Orientation is less certain (round shape): check the result in Buldozer")
        pose = log.get('pose') or {}
        if pose.get('scale', 1.0) != 1.0:
            report.info("The model is not in metres: scaled by %g" % pose['scale'])

        face_comp = np.array([label[p.vertices[0]] for p in me.polygons])
        mag = [i for i, c in enumerate(face_comp) if part[c] == 'magazine']
        if mag:
            report.ok("Magazine: separated (%d faces), it becomes its own magazine item" % len(mag))
        else:
            report.info("Magazine: not found, the weapon takes the vanilla magazines")
        moving = sorted(name_ for name_ in set(part) if name_ and name_ != 'magazine')
        if moving:
            report.ok("Moving parts: %s" % ", ".join(moving))

        found = sorted(set(att.values()))
        if found:
            report.ok("Attachments: %s (each becomes its own item)" % ", ".join(ATT_NAMES.get(k, k) for k in found))
            if 'optic' in found and not library.is_built("weapon_optics"):
                report.info("The vanilla optics are read from P:\\DZ when the weapon is created")
        else:
            report.info("Attachments: none (everything stays on the weapon)")

        groups = [("magazine", mag, COLORS[0])]
        for j, k in enumerate(found):
            groups.append((ATT_NAMES.get(k, k), [i for i, c in enumerate(face_comp) if att.get(int(c)) == k], COLORS[1 + j % 6]))
        preview(context, me, groups)
    finally:
        bpy.data.meshes.remove(me)


# --------------------------------------------------------------------------------------- operators

class DZOB_OT_weapon_suggest(bpy.types.Operator):
    """Pick the most similar vanilla weapon: by the model's name when it says what it is (AKM, M4, Mosin), otherwise by its shape and length"""

    bl_idname = "dzob.weapon_suggest"
    bl_label = "Suggest Template"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        from . import tool_dayz

        try:
            (score, name), how = suggest(context)
            _settings(context).template = name
        except Exception as ex:
            traceback.print_exc()
            utils.op_report(self, {'ERROR'}, str(ex))
            return {'CANCELLED'}

        message = "Template: %s (%s)" % (name, how)
        tool_dayz.set_result(context, message)
        utils.op_report(self, {'INFO'}, message)
        return {'FINISHED'}


class DZOB_OT_weapon_clear_preview(bpy.types.Operator):
    """Remove the colored check preview from the model"""

    bl_idname = "dzob.weapon_clear_preview"
    bl_label = "Hide Check Colors"
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    def execute(self, context):
        clear_preview()
        return {'FINISHED'}


def _quote(text):
    return (text or "").replace('"', "'").replace("\n", " ").strip()


def create(context):
    """Build the weapon into <P:>\\<Mod>\\<Class>. Returns (message, p3d path)."""

    from ..fit import host
    from ..fit import library
    from ..fit import buldozer
    from ..fit import weapon_fit as WF
    from ..fit import melee_fit as MF

    clear_preview()
    project = context.scene.dzob_project
    settings = _settings(context)
    objs = _parts(context)
    template_name = _template_name(context)
    lib = _library()
    entry = lib.get(template_name)
    if entry is None:
        raise RuntimeError("Template %s is not in the library: pick another one" % template_name)

    # the small library parts (hitpoints, vanilla optics) take a second: read them now when missing
    missing = [key for key in ("weapon_hitpoints", "weapon_optics") if key in library.BUILDERS and not library.is_built(key)]
    if missing:
        try:
            library.build(missing)
        except Exception as ex:
            print("DZOB: vanilla library parts not built (%s), using defaults: %s" % (", ".join(missing), ex))

    root = host.mod_root(context)
    if not root:
        raise RuntimeError("Set the project root (P:\\) in Paths & Vanilla Library")
    mod = host.safe_name(project.mod_name)
    name = host.safe_name(project.class_name or project.model_name or ("%s_%s" % (mod, objs[0].name)))
    display = _quote(project.display_name) or name
    description = _quote(project.description)
    item = os.path.join(root, name)
    prefix = "%s\\%s" % (mod, name)
    os.makedirs(utils.long_path(item), exist_ok=True)

    folder = utils.abspath(objs[0].get('dayz_source_folder', '')) or ''
    for obj in objs:
        for material in obj.data.materials:
            if material:
                WF.attach_textures(material, [folder, os.path.join(folder, 'textures'), os.path.join(os.path.dirname(folder), 'textures')])

    # materials of all parts in the order WF.gather uses (otherwise the whole weapon gets the texture of the first part)
    holder = bpy.data.objects.new(name, bpy.data.meshes.new(name))
    context.scene.collection.objects.link(holder)
    try:
        for obj in objs:
            for material in (list(obj.data.materials) or [None]):
                holder.data.materials.append(material)
        with tempfile.TemporaryDirectory() as tmp:
            slots = host.write_materials(holder, item, prefix, host.tools_dir(), tmp, 'weapon')
    finally:
        mesh = holder.data
        bpy.data.objects.remove(holder)
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)

    log = {}
    # several textures: each face carries its own in the model, a camo in the config would replace them all with the first
    single = len(set(slots)) == 1
    texture, rvmat = slots[0] if single else (None, None)
    if _is_melee(entry):
        path, _template = MF.build_melee(context, objs, template_name, name, item, prefix, slots, log)
        cfg = MF.config_cpp(name, display, entry, prefix, texture, rvmat, slots, description)
        mcfg = MF.model_cfg(name)
    else:
        files, template = WF.build_weapon(context, objs, template_name, name, item, prefix, slots, log, sight_settings(context))
        path = files['weapon']
        cfg = WF.config_cpp(name, display, template, prefix, texture, rvmat, name + '_Mag' if files.get('magazine') else None,
                            files.get('attachments'), slots, description)
        mcfg = WF.model_cfg(name, template, files.get('attachments'))

    with utils.open_long(os.path.join(item, 'config.cpp'), 'w', encoding='utf-8', newline='\n') as handle:
        handle.write(cfg)
    with utils.open_long(os.path.join(item, 'model.cfg'), 'w', encoding='ascii', newline='\n') as handle:
        handle.write(mcfg)

    buldozer.remember(context, KIND, path)

    parts = ", ".join("%s %s" % (k, v) for k, v in (log.get('parts') or {}).items())
    message = "%s from %s: %s LODs" % (name, template_name, log.get('lods'))
    if parts:
        message += " | parts: " + parts
    if log.get('attachments'):
        message += " | attachments: " + ", ".join(ATT_NAMES.get(k, k) for k in log['attachments'])
    if log.get('sight'):
        message += " | optic: %s, %gx zoom" % (log["sight"][0], log["sight"][1])
    message += " | " + item
    return message, path


class DZOB_OT_weapon_create(bpy.types.Operator):
    """Rotate and place the weapon like the vanilla template, and write its LODs, Memory points, proxies, magazine and attachments, textures, model.cfg and config.cpp into the mod folder"""

    bl_idname = "dzob.weapon_create"
    bl_label = "Create Weapon"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        from . import tool_dayz

        if context.mode != 'OBJECT' and bpy.ops.object.mode_set.poll():
            bpy.ops.object.mode_set(mode='OBJECT')

        try:
            message, _path = create(context)
        except Exception as ex:
            traceback.print_exc()
            tool_dayz.set_result(context, "ERROR: %s" % ex)
            utils.op_report(self, {'ERROR'}, "The weapon was not created: %s" % ex)
            return {'CANCELLED'}

        tool_dayz.set_result(context, message)
        utils.op_report(self, {'INFO'}, message)
        return {'FINISHED'}


# -------------------------------------------------------------------------------------------- draw

def draw_setup(layout, context):
    from ..fit import library

    settings = _settings(context)
    row = layout.row(align=True)
    row.scale_y = 1.2
    row.prop_enum(settings, "kind", 'FIREARM', icon='MOD_SIMPLEDEFORM')
    row.prop_enum(settings, "kind", 'MELEE', icon='MOD_SOLIDIFY')

    library.load_builders()
    if not library.is_built("weapons"):
        box = layout.box()
        kinds.note(box, "The weapon templates are read from your game data (P:\\DZ) once, about 2 minutes")
        op = box.operator("dzob.library_build", text="Build Weapon Templates", icon='IMPORT')
        op.key = "weapons"
        return

    row = layout.row()
    row.scale_y = 1.2
    row.operator("dzob.weapon_suggest", icon='VIEWZOOM')
    layout.prop(settings, "template", text="")

    if settings.kind == 'FIREARM':
        box = layout.box()
        box.label(text="Aiming Through a Scope", icon='HIDE_OFF')
        col = box.column()
        col.use_property_split = True
        col.use_property_decorate = False
        col.prop(settings, "optic_reticle")
        col.prop(settings, "optic_zoom")
        col.prop(settings, "optic_image", text="Custom")
        kinds.note(box, "Only used when the model has a scope", icon='BLANK1')


def draw_check(layout, context):
    if _preview_collection():
        layout.operator("dzob.weapon_clear_preview", icon='X')


def draw_game(layout, context):
    kinds.note(layout, "Weight, size and health come from the template")


kinds.register_kind(kinds.Kind(
    key = KIND,
    setup_label = "2. Vanilla Template",
    create_operator = "dzob.weapon_create",
    create_text = "Create Weapon",
    create_icon = 'MOD_SIMPLEDEFORM',
    center = 'CENTER',
    draw_setup = draw_setup,
    draw_check = draw_check,
    check = check,
    draw_game = draw_game,
    help_text = "Pick the vanilla weapon yours is most like: it is held, aimed and reloaded with that weapon's animations",
))


classes = (
    DZOB_PG_weapon,
    DZOB_OT_weapon_suggest,
    DZOB_OT_weapon_clear_preview,
    DZOB_OT_weapon_create,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)

    bpy.types.Scene.dzob_weapon = bpy.props.PointerProperty(type=DZOB_PG_weapon)


def unregister():
    del bpy.types.Scene.dzob_weapon

    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
