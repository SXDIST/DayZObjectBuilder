# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""What Blender renamed or removed between versions, behind one set of functions for the fit modules.

DZOB needs Blender 4.4 or newer; the older branches below are kept from DMT (they cost nothing) but are not a promise.

4.1+     corner normals are always current, auto smooth is gone (set_sharp_from_angle)
4.0+     the Principled BSDF input 'Emission' is called 'Emission Color'
4.2+     Material.blend_method replaced by surface_render_method
4.4+     actions have layers, slots and channelbags; 5.0 removed action.fcurves and action.groups

DMT's shims for the third party DayzAnimationTools add-on (legacy_api, xob_importer, ensure_audioop) are not ported:
DZOB reads .xob and .anm with its own importers.
"""
import bpy


def ensure_corner_normals(mesh):
    """Before reading MeshLoop.normal: before 4.1 calc_normals_split had to compute them, since 4.1 they are always current."""
    calc = getattr(mesh, 'calc_normals_split', None)
    if calc is not None:
        try:
            calc()
        except Exception:
            pass


def smooth_by_angle(mesh, angle):
    """Smooth shading with sharp edges above an angle (radians)."""
    mesh.polygons.foreach_set('use_smooth', [True] * len(mesh.polygons))
    if hasattr(mesh, 'use_auto_smooth'):
        mesh.use_auto_smooth = True
        mesh.auto_smooth_angle = angle
    elif hasattr(mesh, 'set_sharp_from_angle'):
        mesh.set_sharp_from_angle(angle=angle)
    mesh.update()


def enable_custom_normals(mesh):
    """Before 4.1 custom normals only showed with auto smooth on; since 4.1 always."""
    if hasattr(mesh, 'use_auto_smooth'):
        mesh.use_auto_smooth = True


def _channelbags(action):
    for layer in getattr(action, 'layers', ()) or ():
        for strip in layer.strips:
            for bag in getattr(strip, 'channelbags', ()) or ():
                yield bag


def action_fcurves(action):
    """All F-curves of an action (since 4.4 in slots and channelbags, 5.0 removed action.fcurves)."""
    if action is None:
        return []
    bags = list(_channelbags(action))
    if bags:
        return [fc for bag in bags for fc in bag.fcurves]
    return list(getattr(action, 'fcurves', ()) or ())


def action_group_count(action):
    if action is None:
        return 0
    bags = list(_channelbags(action))
    if bags:
        return sum(len(bag.groups) for bag in bags)
    return len(getattr(action, 'groups', ()) or ())


def clear_action(action):
    """Removes every curve of an action."""
    for bag in list(_channelbags(action)):
        bag.fcurves.clear()
    curves = getattr(action, 'fcurves', None)
    if curves is not None:
        try:
            curves.clear()
        except Exception:
            pass


def bsdf_input(node, *names):
    """Input of a node by the first name that exists in this version ('Emission' / 'Emission Color')."""
    for name in names:
        socket = node.inputs.get(name)
        if socket is not None:
            return socket
    return None


def set_alpha_blend(material, mode='HASHED'):
    """Material transparency: blend_method before 4.2, surface_render_method since."""
    if hasattr(material, 'surface_render_method'):
        try:
            material.surface_render_method = 'DITHERED' if mode in ('HASHED', 'CLIP') else 'BLENDED'
            return
        except Exception:
            pass
    try:
        material.blend_method = mode
    except Exception:
        pass


def alpha_mode(material):
    """'OPAQUE', 'CLIP', 'HASHED' or 'BLEND' from the material settings of any version."""
    if material is None:
        return 'OPAQUE'
    method = getattr(material, 'blend_method', None)
    if method:
        return method
    render = getattr(material, 'surface_render_method', 'DITHERED')
    return 'BLEND' if render == 'BLENDED' else 'OPAQUE'


def has_operator(module, name):
    try:
        return hasattr(getattr(bpy.ops, module), name)
    except Exception:
        return False
