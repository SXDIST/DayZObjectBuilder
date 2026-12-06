# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""Materials of the collision LODs: the penetration materials of Fire Geometry (what a bullet does when it
hits the surface), and the small rvmat helpers DMT's material manager was built on.

The settings object passed around is any property group with the fields the function reads
(fire_material_preset, fire_custom_material, penetration_rvmat; material_manager_* and
material_favorites for the favourites)."""

from pathlib import Path

import bpy


# Penetration materials of the vanilla game (DZ\data\data\penetration). Only names of files every
# DayZ install has; DMT's "metal.rvmat" does not exist in the game, metalplate.rvmat is the plain metal one.
PENETRATION = "dz\\data\\data\\penetration\\"
FIRE_RVMATS = {
    'PLASTIC': PENETRATION + "plastic.rvmat",
    'FABRIC_THIN': PENETRATION + "fabric_thin.rvmat",
    'WOOD': PENETRATION + "wood.rvmat",
    'METAL': PENETRATION + "metalplate.rvmat",
    'IRON': PENETRATION + "iron.rvmat",
    'CONCRETE': PENETRATION + "concrete.rvmat",
    'BRICKS': PENETRATION + "bricks.rvmat",
    'GLASS': PENETRATION + "glass.rvmat",
    'RUBBER': PENETRATION + "rubber.rvmat",
}

FIRE_PRESET_ITEMS = (
    ('PLASTIC', "Plastic", "Bullets pass through easily (" + FIRE_RVMATS['PLASTIC'] + ")"),
    ('FABRIC_THIN', "Thin Fabric", "Clothing, tents, bags (" + FIRE_RVMATS['FABRIC_THIN'] + ")"),
    ('WOOD', "Wood", "Crates, furniture, planks (" + FIRE_RVMATS['WOOD'] + ")"),
    ('METAL', "Metal Sheet", "Thin metal: barrels, lockers, car bodies (" + FIRE_RVMATS['METAL'] + ")"),
    ('IRON', "Solid Iron", "Thick metal that stops most bullets (" + FIRE_RVMATS['IRON'] + ")"),
    ('CONCRETE', "Concrete", "Walls, blocks, bunkers: stops bullets (" + FIRE_RVMATS['CONCRETE'] + ")"),
    ('BRICKS', "Bricks", "Brick walls (" + FIRE_RVMATS['BRICKS'] + ")"),
    ('GLASS', "Glass", "Breaks and lets bullets through (" + FIRE_RVMATS['GLASS'] + ")"),
    ('RUBBER', "Rubber", "Tyres, rubber parts (" + FIRE_RVMATS['RUBBER'] + ")"),
    ('CUSTOM', "Custom", "Your own material: a Blender material with a DayZ rvmat, or an rvmat path"),
)


def unique_material(texture, rvmat):
    """One Blender material per (texture, rvmat) pair, reused across objects."""

    key = (texture + '|' + rvmat).lower()
    for material in bpy.data.materials:
        if material.get('dayz_key') == key:
            return material

    name = Path(texture.replace('\\', '/')).name or Path(rvmat.replace('\\', '/')).name or 'DayZ Material'
    material = bpy.data.materials.new(name)
    material['dayz_key'] = key
    from . import host
    host.set_material_paths(material, texture, rvmat)
    return material


def custom_rvmat(material):
    """rvmat path of a Blender material: the DMT property or the DZOB material properties."""

    if material is None:
        return ''

    from . import host
    return (host.material_paths(material)[1] or '').strip()


def selected_fire_rvmat(settings):
    preset = settings.fire_material_preset
    if preset == 'CUSTOM':
        rvmat = custom_rvmat(getattr(settings, 'fire_custom_material', None))
        return rvmat or settings.penetration_rvmat.strip()

    return FIRE_RVMATS.get(preset, settings.penetration_rvmat.strip())


def selected_fire_material(settings):
    """Blender material for Fire Geometry. A custom material is kept when it has an rvmat."""

    if settings.fire_material_preset == 'CUSTOM':
        custom = getattr(settings, 'fire_custom_material', None)
        if custom is not None and custom_rvmat(custom):
            return custom

    return unique_material('', selected_fire_rvmat(settings))


# ------------------------------------------------------------------------- material manager helpers

def active_material(obj):
    if not obj or obj.type != 'MESH':
        return None
    if obj.active_material:
        return obj.active_material
    if obj.data.materials:
        return obj.data.materials[0]
    return None


def capture_active_material(settings, obj):
    material = active_material(obj)
    if not material:
        return False, "The active object has no material"

    settings.material_manager_name = material.name
    settings.material_manager_rvmat = custom_rvmat(material)
    return True, "Loaded material %s" % material.name


def set_active_rvmat(settings, obj):
    material = active_material(obj)
    if not material:
        return False, "The active object has no material"

    rvmat = settings.material_manager_rvmat.strip()
    if not rvmat:
        return False, "Enter an rvmat path"

    from . import host
    texture = host.material_paths(material)[0]
    host.set_material_paths(material, texture, rvmat)
    material['dayz_key'] = (texture + '|' + rvmat).lower()
    if settings.material_manager_name.strip():
        material.name = settings.material_manager_name.strip()

    return True, "rvmat set: %s" % rvmat


def add_favorite(settings):
    rvmat = settings.material_manager_rvmat.strip()
    name = settings.material_manager_name.strip() or Path(rvmat.replace('\\', '/')).stem or 'RVMat'
    if not rvmat:
        return False, "Enter an rvmat path"

    for index, item in enumerate(settings.material_favorites):
        if item.rvmat.lower() == rvmat.lower():
            item.name = name
            settings.material_favorites_index = index
            return True, "Favourite updated"

    item = settings.material_favorites.add()
    item.name = name
    item.rvmat = rvmat
    settings.material_favorites_index = len(settings.material_favorites) - 1
    return True, "Saved to favourites: %s" % name


def remove_favorite(settings):
    if not settings.material_favorites:
        return False, None

    index = max(0, min(settings.material_favorites_index, len(settings.material_favorites) - 1))
    settings.material_favorites.remove(index)
    settings.material_favorites_index = max(0, min(index, len(settings.material_favorites) - 1))
    return True, None


def load_favorite(settings):
    if not settings.material_favorites:
        return False, None

    item = settings.material_favorites[max(0, min(settings.material_favorites_index, len(settings.material_favorites) - 1))]
    settings.material_manager_name = item.name
    settings.material_manager_rvmat = item.rvmat
    return True, None


def set_fire_favorite(settings, fire_settings=None):
    """Use the selected favourite as the custom Fire Geometry material (fire_settings: the collision settings)."""

    if not settings.material_favorites:
        return False, None

    fire_settings = fire_settings or settings
    item = settings.material_favorites[max(0, min(settings.material_favorites_index, len(settings.material_favorites) - 1))]
    fire_settings.fire_material_preset = 'CUSTOM'
    fire_settings.penetration_rvmat = item.rvmat
    material = unique_material('', item.rvmat)
    material.name = item.name or material.name
    fire_settings.fire_custom_material = material
    return True, "Fire Geometry material: %s" % item.name


__all__ = ('FIRE_RVMATS', 'FIRE_PRESET_ITEMS', 'unique_material', 'selected_fire_rvmat', 'selected_fire_material',
           'active_material', 'add_favorite', 'capture_active_material', 'load_favorite', 'remove_favorite',
           'set_active_rvmat', 'set_fire_favorite')
