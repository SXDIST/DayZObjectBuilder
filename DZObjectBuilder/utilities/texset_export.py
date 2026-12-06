# Blender side of texset.py: read a PBR material, write its DayZ texture set and rvmats, and point
# the material's Object Builder properties at them.


import os

import bpy
import numpy as np

from . import texset
from . import materials as matutils
from . import dayz_tools
from . import generic as utils


CHANNELS = {'R': 0, 'Red': 0, 'X': 0, 'G': 1, 'Green': 1, 'Y': 1, 'B': 2, 'Blue': 2, 'Z': 2, 'Alpha': 3}


def _principled(material):
    if not material or not material.use_nodes or not material.node_tree:
        return None

    return next((node for node in material.node_tree.nodes if node.type == 'BSDF_PRINCIPLED'), None)


def _input(bsdf, *names):
    if bsdf is None:
        return None

    for name in names:
        socket = bsdf.inputs.get(name)
        if socket is not None:
            return socket

    return None


def trace_channel(socket):
    """The image behind a scalar input, through Separate Color and Invert nodes.

    Returns (image, channel, inverted) or None. Channel -1 is the luminance, 3 the alpha."""

    if socket is None or not socket.is_linked:
        return None

    link = socket.links[0]
    node = link.from_node
    out_socket = link.from_socket
    channel = None
    inverted = False

    for _ in range(12):
        if node.type == 'TEX_IMAGE':
            if channel is None:
                channel = 3 if out_socket.name == "Alpha" else -1

            return (node.image, channel, inverted) if node.image else None

        if node.type in ('SEPRGB', 'SEPARATE_COLOR', 'SEPXYZ', 'SEPARATE_XYZ'):
            channel = CHANNELS.get(out_socket.name, channel)
        elif node.type == 'INVERT':
            inverted = not inverted

        linked = [s for s in node.inputs if s.is_linked]
        preferred = [s for s in linked if s.name in ("Color", "Image", "Vector")]
        following = preferred or linked
        if not following:
            return None

        link = following[0].links[0]
        node = link.from_node
        out_socket = link.from_socket

    return None


def _occlusion_socket(material):
    """glTF imports route occlusion into a "glTF Material Output" / "glTF Settings" group."""

    for node in material.node_tree.nodes:
        if node.type == 'GROUP':
            socket = node.inputs.get("Occlusion")
            if socket is not None and socket.is_linked:
                return socket

    return None


def _value(bsdf, default, *names):
    socket = _input(bsdf, *names)
    if socket is None or socket.is_linked:
        return default

    value = socket.default_value
    return float(value) if not hasattr(value, "__len__") else tuple(value)


def _usable(image):
    """The image with pixel data, or None. A texture whose stored extension is wrong is retried."""

    if image is None:
        return None

    if image.size[0]:
        return image

    path = bpy.path.abspath(image.filepath or "")
    stem = os.path.splitext(path)[0]
    for ext in texset.IMAGE_EXTENSIONS:
        if stem and os.path.isfile(stem + ext):
            try:
                found = bpy.data.images.load(stem + ext, check_existing=True)
                if found.size[0]:
                    return found
            except RuntimeError:
                pass

    return None


def _pixels(image, width, height):
    """(height, width, 4) float array of the image at the given size."""

    image = _usable(image)
    if image is None:
        return None

    copy = image.copy()
    try:
        if tuple(copy.size) != (width, height):
            copy.scale(width, height)

        data = np.empty(width * height * 4, dtype=np.float32)
        copy.pixels.foreach_get(data)
    finally:
        bpy.data.images.remove(copy)

    return data.reshape(height, width, 4)


def _channel(image, channel, inverted, width, height):
    px = _pixels(image, width, height)
    if px is None:
        return None

    values = px[:, :, :3].mean(2) if channel == -1 else px[:, :, channel]
    return 1.0 - values if inverted else values


def _save_png(array, path):
    height, width = array.shape[:2]
    image = bpy.data.images.new("dzob_texset_tmp", width, height, alpha=True)
    try:
        image.pixels.foreach_set(np.ascontiguousarray(array, dtype=np.float32).ravel())
        image.filepath_raw = path
        image.file_format = 'PNG'
        image.save()
    finally:
        bpy.data.images.remove(image)


class TexsetWriter():
    """Writes the texture sets of one asset into <addon>/data and converts them to PAA."""

    def __init__(self, prefs, data_dir, game_data, asset_type, max_size, default_surface, convert, damage):
        self.prefs = prefs
        self.data_dir = data_dir
        self.game_data = game_data.rstrip("\\")
        self.asset_type = asset_type
        self.max_size = max_size
        self.default_surface = default_surface
        self.convert = convert
        self.damage = damage
        self.notes = []
        self.rvmats = []
        self.converted = 0
        self.pending = []  # (png, paa) for conversion after all images are written
        self.done = {}

    def game_path(self, name):
        return self.game_data + "\\" + name

    def _texture(self, array, stem, suffix):
        """Write one map; returns the game path of its .paa."""

        png = os.path.join(self.data_dir, stem + suffix + ".png")
        _save_png(array, png)
        self.pending.append((png, os.path.join(self.data_dir, stem + suffix + ".paa")))

        return self.game_path(stem + suffix + ".paa")

    def material(self, material, stem):
        """Texture set and rvmats of one material. Returns (texture path, rvmat path, surface)."""

        key = material.name if material else None
        if key in self.done:
            return self.done[key]

        bsdf = _principled(material)
        color = _usable(matutils.get_base_color_image(material)) if material else None
        normal = _usable(matutils.get_normal_image(material)) if material else None
        if normal is color:
            normal = None

        if color is not None:
            width = texset.power_of_two(color.size[0], self.max_size)
            height = texset.power_of_two(color.size[1], self.max_size)
        else:
            width = height = 512

        sources = {}
        for kind, names in (('metal', ("Metallic",)), ('rough', ("Roughness",))):
            hit = trace_channel(_input(bsdf, *names))
            if hit:
                sources[kind] = hit

        if material and material.use_nodes:
            hit = trace_channel(_occlusion_socket(material))
            if hit:
                sources['ao'] = hit

        color_path = bpy.path.abspath(color.filepath) if color is not None and color.filepath else ""
        for kind, (path, channel) in texset.sibling_maps(color_path).items():
            target = 'rough' if kind == 'gloss' else kind
            if target in sources:
                continue
            try:
                image = bpy.data.images.load(path, check_existing=True)
            except RuntimeError:
                continue
            sources[target] = (image, channel, kind == 'gloss')

        maps = {kind: _channel(*source, width, height) for kind, source in sources.items()}
        maps = {kind: values for kind, values in maps.items() if values is not None}

        metal_value = _value(bsdf, 0.0, "Metallic")
        rough_value = _value(bsdf, 0.5, "Roughness")
        transmission = _value(bsdf, 0.0, "Transmission Weight", "Transmission")
        hint = float(maps['metal'].mean()) if 'metal' in maps else (metal_value if isinstance(metal_value, float) and metal_value > 0 else None)

        chosen = getattr(material, "dzob_surface", 'AUTO') if material else 'AUTO'
        if chosen == 'AUTO':
            chosen = self.default_surface
        text = (material.name if material else "") + " " + (os.path.basename(color_path) if color_path else "")
        surface = texset.classify_surface(text, chosen, transmission if isinstance(transmission, float) else 0.0, hint, self.asset_type)
        s = texset.SURFACES[surface]

        alpha_socket = _input(bsdf, "Alpha")
        uses_alpha = bool(alpha_socket is not None and alpha_socket.is_linked and color is not None)

        base_rgb = (0.45, 0.45, 0.42)
        base_socket = _input(bsdf, "Base Color")
        if base_socket is not None and not base_socket.is_linked:
            base_rgb = tuple(texset.srgb(c) for c in base_socket.default_value[:3])

        # Color
        texture = ""
        if color is not None:
            px = _pixels(color, width, height)
            if px is not None:
                if not uses_alpha:
                    px[:, :, 3] = 1.0  # alpha in a _co would make the model see-through in game
                texture = self._texture(px, stem, "_ca" if uses_alpha else "_co")

        # Normal: DayZ reads the green channel the other way round
        nohq = texset.procedural((0.5, 0.5, 1, 1), "NOHQ")
        if normal is not None:
            px = _pixels(normal, width, height)
            if px is not None:
                px[:, :, 1] = 1.0 - px[:, :, 1]
                px[:, :, 3] = 1.0
                nohq = self._texture(px, stem, "_nohq")

        if surface == 'GLASS':
            if not (texture and uses_alpha):
                alpha = _value(bsdf, 1.0, "Alpha")
                alpha = alpha if isinstance(alpha, float) and alpha < 0.99 else 0.4
                tint = tuple(0.12 * c for c in base_rgb) if color is None else (0.06, 0.07, 0.08)
                texture = texset.procedural(tint + (min(max(alpha, 0.15), 0.7),), "CA")
            params = texset.glass_params(nohq)

        else:
            if not texture:
                texture = texset.procedural(base_rgb + (1,), "CO")

            # SMDI
            metal = maps.get('metal')
            if metal is None:
                metal = metal_value if isinstance(metal_value, float) and metal_value > 0 else s['metal']

            if 'rough' in maps:
                gloss = 1.0 - maps['rough']
            elif isinstance(rough_value, float) and abs(rough_value - 0.5) > 1e-4:
                gloss = 1.0 - rough_value
            else:
                gloss = s['gloss']

            spec = texset.specular_strength(metal, gloss, surface)
            if np.ndim(spec) == 0 and np.ndim(gloss) == 0:
                smdi = texset.procedural((1, float(spec), float(gloss), 1), "SMDI")
            else:
                array = np.ones((height, width, 4), np.float32)
                array[:, :, 1] = np.broadcast_to(spec, (height, width))
                array[:, :, 2] = np.broadcast_to(np.clip(gloss, 0, 1), (height, width))
                smdi = self._texture(array, stem, "_smdi")

            # AS: occlusion in green
            as_map = texset.procedural((1, 1, 1, 1), "AS")
            if 'ao' in maps:
                array = np.ones((height, width, 4), np.float32)
                array[:, :, 1] = np.clip(maps['ao'], 0, 1)
                as_map = self._texture(array, stem, "_as")

            # Glowing parts (displays, lamps): vanilla lit lights sit around 6
            emissive = (0, 0, 0, 1)
            em_socket = _input(bsdf, "Emission Color", "Emission")
            if em_socket is not None and not em_socket.is_linked and em_socket.type in ('RGBA', 'VECTOR'):
                color_value = em_socket.default_value[:3]
                strength = _value(bsdf, 1.0, "Emission Strength")
                strength = strength if isinstance(strength, float) else 1.0
                if max(color_value) > 0.01 and strength > 0:
                    emissive = tuple(min(c * strength * 2.0, 6.0) for c in color_value) + (1,)

            params = texset.material_params(surface, nohq, smdi, as_map, emissive)

        rvmat = self.game_path(stem + ".rvmat")
        self._write_rvmat(stem, params, surface)
        self.rvmats.append(rvmat)

        result = (texture, rvmat, surface)
        self.done[key] = result
        return result

    def _write_rvmat(self, stem, params, surface):
        variants = [("", params)]
        if self.damage:
            variants.append(("_damage", texset.damage_params(params, surface, 'damage')))
            variants.append(("_destruct", texset.damage_params(params, surface, 'destruct')))

        for suffix, values in variants:
            path = os.path.join(self.data_dir, stem + suffix + ".rvmat")
            with utils.open_long(path, "w", encoding="ascii", errors="replace", newline="\n") as file:
                file.write(texset.rvmat_text(values))

    def convert_all(self):
        """Run ImageToPAA on every written map. Returns the error messages."""

        errors = []
        if not self.convert:
            return errors

        for png, paa in self.pending:
            try:
                dayz_tools.image_to_paa(self.prefs, png, paa)
                self.converted += 1
            except dayz_tools.ToolError as ex:
                errors.append(str(ex))
                if "was not found" in str(ex):
                    break  # no DayZ Tools: every other image fails the same way

        return errors


def apply_to_material(material, texture, rvmat):
    """Point the material's Object Builder properties at the written files."""

    props = material.a3ob_properties_material
    if texture.startswith("#"):
        props.texture_type = 'CUSTOM'
        props.color_raw = texture
    else:
        props.texture_type = 'TEX'
        props.texture_path = texture

    props.material_path = rvmat
