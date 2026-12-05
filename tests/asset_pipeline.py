"""
End to end test of the asset pipeline inside Blender, on a synthetic model:

    blender -b -noaudio --factory-startup --python tests/asset_pipeline.py

A two part model with a PBR material (base color, roughness and normal maps, one glass part) is
exported to glTF and zipped. The test imports the zip, makes the visual LOD, generates the other
LODs, sets the mass, writes the DayZ texture set, checks, exports into a temporary project root
and reads the P3D back.

With DayZ Tools installed (and on Linux, Wine) the textures are also converted to PAA and the
asset is packed with AddonBuilder. Without them those two steps are skipped, and the run prints
that it is NOT a verified build.

AddonBuilder only binarizes when the project root is a drive root (P:\\), so the build runs in a
uniquely named mod folder on the work drive when one is found (DZOB_PROJECT_ROOT, P:\\ on Windows,
the P: drive of the Wine prefix elsewhere) and that folder is removed afterwards. Without a work
drive the model is packed as MLOD and the run says the binarized build was NOT verified.
"""


import os
import sys
import uuid
import shutil
import tempfile
import unittest
import zipfile

import bpy
import addon_utils


REPO_ROOT = os.getcwd()


def enable_addon():
    # Reading the factory settings after this would disable the add-on again
    sys.path.insert(0, REPO_ROOT)
    addon_utils.enable("DZObjectBuilder", default_set=True, persistent=False)
    return bpy.context.preferences.addons["DZObjectBuilder"].preferences


def save_png(path, size, fill):
    image = bpy.data.images.new(os.path.basename(path), size, size, alpha=True)
    image.pixels.foreach_set([value for _ in range(size * size) for value in fill])
    image.filepath_raw = path
    image.file_format = 'PNG'
    image.save()
    return image


def make_source(folder):
    """Body (PBR maps) + glass pane, exported as glTF and zipped. Returns the zip path."""

    textures = os.path.join(folder, "textures")
    os.makedirs(textures)
    color = save_png(os.path.join(textures, "Crate_BaseColor.png"), 64, (0.6, 0.4, 0.2, 1.0))
    save_png(os.path.join(textures, "Crate_Roughness.png"), 64, (0.3, 0.3, 0.3, 1.0))
    normal = save_png(os.path.join(textures, "Crate_Normal.png"), 64, (0.5, 0.5, 1.0, 1.0))
    normal.colorspace_settings.name = 'Non-Color'

    body_mat = bpy.data.materials.new("Crate_Wood")
    body_mat.use_nodes = True
    nodes = body_mat.node_tree.nodes
    bsdf = next(node for node in nodes if node.type == 'BSDF_PRINCIPLED')
    tex = nodes.new("ShaderNodeTexImage")
    tex.image = color
    body_mat.node_tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    ntex = nodes.new("ShaderNodeTexImage")
    ntex.image = normal
    nmap = nodes.new("ShaderNodeNormalMap")
    body_mat.node_tree.links.new(ntex.outputs["Color"], nmap.inputs["Color"])
    body_mat.node_tree.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])

    glass_mat = bpy.data.materials.new("Glass_Pane")
    glass_mat.use_nodes = True
    gbsdf = next(node for node in glass_mat.node_tree.nodes if node.type == 'BSDF_PRINCIPLED')
    gbsdf.inputs["Transmission Weight"].default_value = 1.0

    bpy.ops.mesh.primitive_cube_add(size=0.5, location=(3, 2, 1))
    body = bpy.context.object
    body.name = "Crate"
    body.data.materials.append(body_mat)
    bpy.ops.object.modifier_add(type='BEVEL')

    bpy.ops.mesh.primitive_plane_add(size=0.3, location=(3, 2, 1.3))
    pane = bpy.context.object
    pane.name = "Pane"
    pane.scale.x = -1  # mirrored part: its winding must come out right
    pane.data.materials.append(glass_mat)

    gltf = os.path.join(folder, "crate.glb")
    bpy.ops.export_scene.gltf(filepath=gltf, export_format='GLB')

    archive = os.path.join(folder, "crate_download.zip")
    with zipfile.ZipFile(archive, "w") as zipped:
        zipped.write(gltf, "source/crate.glb")
        for name in os.listdir(textures):
            zipped.write(os.path.join(textures, name), "textures/" + name)
        zipped.writestr("../evil.txt", "outside")  # must never land outside the extract folder

    return archive


def work_drive(prefs):
    """Project root that AddonBuilder sees as a drive root, or ""."""

    from DZObjectBuilder.utilities import dayz_tools

    for candidate in (os.environ.get("DZOB_PROJECT_ROOT", ""), "P:\\" if os.name == "nt" else ""):
        if candidate and os.path.isdir(candidate) and dayz_tools.is_drive_root(prefs, candidate):
            return candidate

    if os.name != "nt":
        for letter, path in dayz_tools.drive_mappings(dayz_tools.wine_prefix(prefs)):
            if letter == "P":
                return path

    return ""


class AssetPipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.mkdtemp(prefix="dzob_pipeline_test_")
        cls.mod = "DZOBTest_" + uuid.uuid4().hex[:8]
        source_folder = os.path.join(cls.temp, "download")
        os.makedirs(source_folder)

        bpy.ops.wm.read_factory_settings(use_empty=True)
        cls.archive = make_source(source_folder)
        bpy.ops.wm.read_factory_settings(use_empty=True)

        cls.prefs = enable_addon()
        cls.root = work_drive(cls.prefs)
        cls.on_drive = bool(cls.root) and os.access(cls.root, os.W_OK)
        if not cls.on_drive:
            cls.root = os.path.join(cls.temp, "P")
            os.makedirs(cls.root)
        cls.prefs.project_root = cls.root

        from DZObjectBuilder.utilities import dayz_tools
        if not cls.prefs.dayz_tools:
            cls.prefs.dayz_tools = dayz_tools.find_tools_dir()
        cls.has_tools = bool(dayz_tools.tool_path(cls.prefs, dayz_tools.ADDON_BUILDER))
        if os.name != "nt" and not shutil.which(cls.prefs.tools_launcher or "wine"):
            cls.has_tools = False

    @classmethod
    def tearDownClass(cls):
        if not os.environ.get("DZOB_KEEP_TEST_OUTPUT"):
            shutil.rmtree(cls.temp, ignore_errors=True)
            if cls.on_drive:
                shutil.rmtree(os.path.join(cls.root, cls.mod), ignore_errors=True)

    def test_pipeline(self):
        from DZObjectBuilder.utilities import asset, data, dayz_tools

        scene = bpy.context.scene
        project = scene.dzob_project
        project.asset_type = 'CONTAINER'
        project.mod_name = self.mod
        project.model_name = "my_item"
        project.weight = 1500
        project.cargo_size = (3, 3)
        project.convert_paa = False  # the modal conversion cannot run headless, see below

        # 1. Import the zip
        self.assertIn('FINISHED', bpy.ops.dzob.asset_import(filepath=self.archive))
        self.assertEqual(project.model_name, "crate_download")
        meshes = [obj for obj in scene.objects if obj.type == 'MESH']
        self.assertEqual(len(meshes), 2)
        self.assertFalse(os.path.exists(os.path.join(tempfile.gettempdir(), "evil.txt")))
        low, _high = asset.world_bounds(meshes)
        self.assertAlmostEqual(low.z, 0.0, places=4)

        # 2. Visual LOD
        for obj in meshes:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = meshes[0]
        self.assertIn('FINISHED', bpy.ops.dzob.asset_make_visual_lod())
        lods = asset.asset_lods(scene)
        self.assertEqual(len(lods), 1)
        visual = lods[0]
        self.assertEqual(int(visual.a3ob_properties_object.lod), data.LOD.VISUAL)
        self.assertEqual(len(visual.material_slots), 2)
        self.assertGreater(len(visual.data.polygons), 6)  # bevel applied

        # 3. LODs and mass
        self.assertIn('FINISHED', bpy.ops.dzob.asset_generate_lods())
        lods = asset.asset_lods(scene)
        geometries = asset.lods_of_type(lods, data.LOD.GEOMETRY)
        self.assertTrue(geometries)
        self.assertIn('FINISHED', bpy.ops.dzob.asset_set_mass())
        self.assertAlmostEqual(asset.geometry_mass(geometries[0]), 1.5, places=3)

        # 4. Textures
        self.assertIn('FINISHED', bpy.ops.dzob.asset_textures())
        data_dir = os.path.join(self.root, self.mod, "crate_download", "data")
        written = sorted(os.listdir(data_dir))
        self.assertTrue(any(name.endswith("_co.png") for name in written), written)
        self.assertTrue(any(name.endswith("_nohq.png") for name in written), written)
        self.assertTrue(any(name.endswith("_damage.rvmat") for name in written), written)
        wood = bpy.data.materials["Crate_Wood"].a3ob_properties_material
        self.assertTrue(wood.texture_path.endswith("_co.paa"), wood.texture_path)
        self.assertTrue(wood.material_path.startswith(self.mod + "\\crate_download\\data\\"), wood.material_path)
        glass = bpy.data.materials["Glass_Pane"].a3ob_properties_material
        with open(os.path.join(self.root, *glass.material_path.split("\\"))) as file:
            self.assertIn("noZwrite", file.read())

        # 5. Check
        self.assertIn('FINISHED', bpy.ops.dzob.asset_check())
        errors = [line.text for line in project.check_lines if line.level == 'ERROR']
        self.assertEqual(errors, [])

        # 6. Export, and read the model back
        self.assertIn('FINISHED', bpy.ops.dzob.asset_export())
        folder = os.path.join(self.root, self.mod, "crate_download")
        for name in ("crate_download.p3d", "config.cpp", "model.cfg"):
            self.assertTrue(os.path.isfile(os.path.join(folder, name)), name)

        with open(os.path.join(folder, "config.cpp")) as file:
            cfg = file.read()
        self.assertIn("itemsCargoSize[] = {3,3};", cfg)
        self.assertIn("healthLevels[]", cfg)

        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj)
        bpy.ops.dzob.import_p3d(filepath=os.path.join(folder, "crate_download.p3d"))
        reread = [obj for obj in bpy.context.scene.objects if obj.type == 'MESH' and obj.a3ob_properties_object.is_a3_lod]
        self.assertGreaterEqual(len(reread), 3)

        # 7. PAA and PBO with the real DayZ Tools
        if not self.has_tools:
            print("\n" + "!" * 72 + "\n  DayZ Tools (or Wine) not found: PAA conversion and the PBO build were NOT verified\n" + "!" * 72)
            return

        pngs = [name for name in os.listdir(data_dir) if name.endswith(".png")]
        for name in pngs:
            dayz_tools.image_to_paa(self.prefs, os.path.join(data_dir, name), os.path.join(data_dir, name[:-4] + ".paa"))

        out = os.path.join(self.temp, "out")
        pbo, problems = dayz_tools.build_pbo(self.prefs, folder, out, self.mod + "\\crate_download", self.root,
                                             os.path.join(self.temp, "build"), binarize=True)
        print("\nBuilt %s (%d bytes), messages: %s" % (pbo, os.path.getsize(pbo), problems))

        entries = {name.lower(): magic for name, _size, magic in dayz_tools.pbo_entries(pbo)}
        self.assertIn("config.bin", entries)
        self.assertTrue(any(name.endswith(".paa") for name in entries), sorted(entries))
        self.assertTrue(any(name.endswith(".rvmat") for name in entries), sorted(entries))
        self.assertIn("crate_download.p3d", entries)

        if not self.on_drive:
            self.assertEqual(entries["crate_download.p3d"], b"MLOD")
            print("\n" + "!" * 72 + "\n  No work drive (P:): the model was packed as MLOD, binarize was NOT verified\n" + "!" * 72)
            return

        self.assertEqual(entries["crate_download.p3d"], b"ODOL", problems)


if __name__ == "__main__":
    result = unittest.main(argv=["blender"], exit=False).result
    sys.exit(0 if result.wasSuccessful() else 1)
