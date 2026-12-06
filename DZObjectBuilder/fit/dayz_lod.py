# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""DayZ LOD rules: telling LODs apart and finding the ones that already exist.

The LOD markers are the normal DZOB object properties, read through fit.host."""

import re

from . import host


SPECIAL_RES = {
    'GEOMETRY': 1.0e13, 'GEOMETRY_BUOYANCY': 2.0e13, 'GEOMETRY_PHYSX': 4.0e13,
    'MEMORY': 1.0e15, 'LANDCONTACT': 2.0e15, 'ROADWAY': 3.0e15, 'PATHS': 4.0e15,
    'HITPOINTS': 5.0e15, 'VIEW_GEOMETRY': 6.0e15, 'FIRE_GEOMETRY': 7.0e15,
}


def find_existing_lod(scene, lod_type_name=None, resolution=None, level=None):
    """First LOD object of the scene that matches the LOD type, the resolution or the generated level."""

    for obj in scene.objects:
        if not host.is_lod(obj):
            continue
        if level is not None and obj.get('dayz_lod_level', None) == level:
            return obj
        if lod_type_name is not None and host.lod_type_of(obj) == lod_type_name:
            return obj
        if resolution is not None and host.lod_type_of(obj) == 'RESOLUTION' and abs(host.lod_resolution(obj) - float(resolution)) < 1e-6:
            return obj

    return None


def infer_lod_type_from_object(obj):
    """DayZ LOD type of an object. The name of a special LOD wins over the property, so generated
    objects from old files that carry a stale marker are still told apart."""

    name = str(getattr(obj, 'name', '') or '').lower().replace('_', ' ')
    if 'fire geometry' in name:
        return 'FIRE_GEOMETRY'
    if 'view geometry' in name:
        return 'VIEW_GEOMETRY'
    if re.search(r'(^|\s)memory($|\s|\[)', name):
        return 'MEMORY'
    if 'landcontact' in name or 'land contact' in name:
        return 'LANDCONTACT'
    if re.search(r'(^|\s)geometry($|\s|\[)', name):
        return 'GEOMETRY'

    return host.lod_type_of(obj) or 'RESOLUTION'


def is_exportable_dayz_lod(obj):
    if not obj or getattr(obj, 'type', None) != 'MESH':
        return False
    if host.is_lod(obj):
        return True

    # Recovery for special LODs generated before they were marked
    return infer_lod_type_from_object(obj) in {'GEOMETRY', 'MEMORY', 'VIEW_GEOMETRY', 'FIRE_GEOMETRY', 'LANDCONTACT'}


def components_from_mesh(mesh):
    """Vertex indices of every topologically separate part of a mesh."""

    adjacency = [set() for _ in mesh.vertices]
    for edge in mesh.edges:
        first, second = edge.vertices
        adjacency[first].add(second)
        adjacency[second].add(first)

    seen = set()
    components = []
    for index in range(len(mesh.vertices)):
        if index in seen:
            continue
        stack = [index]
        seen.add(index)
        component = []
        while stack:
            vertex = stack.pop()
            component.append(vertex)
            for neighbor in adjacency[vertex]:
                if neighbor not in seen:
                    seen.add(neighbor)
                    stack.append(neighbor)
        components.append(component)

    return components


def box_mesh_from_points(points):
    """Closed axis-aligned box around the points: (vertices, quads), or (None, None) without points."""

    points = list(points)
    if not points:
        return None, None

    min_x = min(point[0] for point in points)
    min_y = min(point[1] for point in points)
    min_z = min(point[2] for point in points)
    max_x = max(point[0] for point in points)
    max_y = max(point[1] for point in points)
    max_z = max(point[2] for point in points)
    vertices = [
        (min_x, min_y, min_z), (max_x, min_y, min_z), (max_x, max_y, min_z), (min_x, max_y, min_z),
        (min_x, min_y, max_z), (max_x, min_y, max_z), (max_x, max_y, max_z), (min_x, max_y, max_z),
    ]
    faces = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (4, 7, 3, 0)]
    return vertices, faces


def animal_memory_points(minimum, maximum, forward_axis='X+'):
    """Conservative DayZ animal Memory points from the local bounds of the model."""

    min_x, min_y, min_z = minimum[0], minimum[1], minimum[2]
    max_x, max_y, max_z = maximum[0], maximum[1], maximum[2]
    center = [(min_x + max_x) * 0.5, (min_y + max_y) * 0.5, (min_z + max_z) * 0.5]
    dimensions = [max_x - min_x, max_y - min_y, max_z - min_z]
    axis = 0 if str(forward_axis).startswith('X') else 1
    side_axis = 1 if axis == 0 else 0
    sign = 1.0 if str(forward_axis).endswith('+') else -1.0
    back = [min_x, min_y][axis] if sign > 0 else [max_x, max_y][axis]
    length = max(abs(dimensions[axis]), 1e-6)
    height = max(abs(dimensions[2]), 1e-6)

    def point(forward_fraction, height_fraction, side_fraction=0.0):
        value = list(center)
        value[axis] = back + sign * length * forward_fraction
        value[side_axis] = center[side_axis] + dimensions[side_axis] * side_fraction
        value[2] = min_z + height * height_fraction
        return tuple(value)

    return {
        'pilot': point(0.48, 0.48),
        'spine2': point(0.58, 0.58),
        'head': point(0.84, 0.64),
        'aimpoint': point(0.96, 0.62),
        'camera': point(0.42, 0.76),
    }


__all__ = ('SPECIAL_RES', 'animal_memory_points', 'box_mesh_from_points', 'components_from_mesh', 'find_existing_lod', 'infer_lod_type_from_object', 'is_exportable_dayz_lod')
