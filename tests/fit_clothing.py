"""
End to end test of the Clothing kind of the DayZ tab:

    blender -b -noaudio --factory-startup --python tests/fit_clothing.py

Needs the vanilla game data under the project root (/mnt/sdt_work/P, or DZOB_PROJECT_ROOT): the
reference body the clothing is fitted to is built from it first, for real, by the "clothing_reference"
library builder (into DZOB_VANILLA_LIBRARY when set, else the user's Blender folder). Without the game
data every test skips, and a skipped run is NOT a verified one.

The garment is made here, not downloaded: a jacket cut out of the reference body (the torso and arm
faces), pushed 2 cm off the skin, scaled and moved away like a foreign model, with a textured
material. It is "imported" (tagged as one import batch, in the Model field), checked, fitted with
Fit to Body + Weights and created into a uniquely named mod under the project root, which is removed
afterwards. The worn and ground P3Ds are read back with the fit reader (LOD types, bone selections,
masses) and the add-on's importer, model.cfg and config.cpp with the add-on's config parser. More tests:
gloves cut from the hands (the gear fit, with the hand joints of the library), the motion preview (the
DayZ player rig, the vanilla .anm clips and the garment bound to it) and the older step by step fit.
"""


import os
import sys
import time
import uuid
import shutil
import tempfile
import unittest

import bpy
import addon_utils


REPO_ROOT = os.getcwd()
JACKET_BONES = ('spine', 'spine1', 'spine2', 'spine3', 'leftshoulder', 'rightshoulder', 'leftarm', 'rightarm',
                'leftarmroll', 'rightarmroll', 'leftforearm', 'rightforearm', 'leftforearmroll', 'rightforearmroll',
                'leftarmextra', 'rightarmextra', 'leftelbowextra', 'rightelbowextra', 'leftforearmextra', 'rightforearmextra')


def enable_addon():
    sys.path.insert(0, REPO_ROOT)
    addon_utils.enable("DZObjectBuilder", default_set=True, persistent=False)
    return bpy.context.preferences.addons["DZObjectBuilder"].preferences


def project_root():
    for candidate in (os.environ.get("DZOB_PROJECT_ROOT", ""), "/mnt/sdt_work/P", "P:\\"):
        if candidate and os.path.isdir(os.path.join(candidate, "DZ", "characters")) and os.access(candidate, os.W_OK):
            return candidate
    return ""


def textured_material(folder):
    path = os.path.join(folder, "Jacket_BaseColor.png")
    image = bpy.data.images.new("Jacket_BaseColor.png", 64, 64, alpha=False)
    image.pixels.foreach_set([value for _ in range(64 * 64) for value in (0.25, 0.32, 0.18, 1.0)])
    image.filepath_raw = path
    image.file_format = 'PNG'
    image.save()
    material = bpy.data.materials.new("Jacket_Fabric")
    material.use_nodes = True
    bsdf = next(node for node in material.node_tree.nodes if node.type == 'BSDF_PRINCIPLED')
    texture = material.node_tree.nodes.new("ShaderNodeTexImage")
    texture.image = image
    material.node_tree.links.new(texture.outputs["Color"], bsdf.inputs["Base Color"])
    return material


def make_jacket(reference, folder, bones=JACKET_BONES, name="Jacket", offset=0.02, scale=1.12):
    """A jacket (or another piece) cut out of the reference body, off the skin, larger and moved away."""

    import bmesh
    from mathutils import Matrix, Vector

    wanted = {reference.vertex_groups[bone].index for bone in bones if bone in reference.vertex_groups}
    bm = bmesh.new()
    bm.from_mesh(reference.data)
    deform = bm.verts.layers.deform.active
    keep = set()
    for vert in bm.verts:
        weights = vert[deform]
        if weights:
            group = max(weights.items(), key=lambda item: item[1])[0]
            if group in wanted:
                keep.add(vert.index)
    bmesh.ops.delete(bm, geom=[face for face in bm.faces if not all(v.index in keep for v in face.verts)], context='FACES')
    bmesh.ops.delete(bm, geom=[vert for vert in bm.verts if not vert.link_faces], context='VERTS')
    bm.normal_update()
    for vert in bm.verts:
        vert.co += vert.normal * offset
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    for layer in list(mesh.uv_layers)[1:]:
        mesh.uv_layers.remove(layer)
    mesh.materials.clear()
    mesh.materials.append(textured_material(folder))
    jacket = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(jacket)
    jacket.matrix_world = Matrix.Translation(Vector((0.3, 0.2, 0.15))) @ Matrix.Scale(scale, 4)
    jacket["dayz_clothing_import_batch"] = "fit_clothing_test"
    return jacket


def parse(path):
    from DZObjectBuilder.io import config
    return config.parse(config.wrap(config.tokenize_file(path), "root"))


ROOT = project_root()


@unittest.skipUnless(ROOT, "no vanilla game data (P:\\DZ) found: the clothing kind was NOT verified")
class ClothingKindTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        cls.prefs = enable_addon()
        cls.prefs.project_root = ROOT
        cls.temp = tempfile.mkdtemp(prefix="dzob_clothing_test_")
        cls.mod = "DZOBTestClo_" + uuid.uuid4().hex[:8]

        # The library builder, for real
        from DZObjectBuilder.fit import library
        library.load_builders()
        library.set_paths(cache=library.cache_dir(), root=ROOT)
        started = time.time()
        result = library.build(["clothing_reference"], force=True)
        cls.build_seconds = time.time() - started
        print("\nclothing_reference built in %.1f s into %s: %r" % (cls.build_seconds, library.cache_dir(), result))
        if result.get("clothing_reference"):
            raise RuntimeError("clothing_reference failed: %s" % result["clothing_reference"])

    @classmethod
    def tearDownClass(cls):
        if not os.environ.get("DZOB_KEEP_TEST_OUTPUT"):
            shutil.rmtree(os.path.join(ROOT, cls.mod), ignore_errors=True)
            shutil.rmtree(cls.temp, ignore_errors=True)

    def setUp(self):
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj)
        for collection in list(bpy.data.collections):
            bpy.data.collections.remove(collection)
        project = bpy.context.scene.dzob_project
        project.kind = 'CLOTHING'
        project.mod_name = self.mod
        project.class_name = ""
        project.display_name = ""
        settings = bpy.context.scene.dzob_clothing
        settings.garment = 'JACKET'
        settings.target = None
        settings.armature = None

    def import_jacket(self, **cut):
        from DZObjectBuilder.fit import clothing_blender as CB
        reference = CB._ensure_builtin_reference(bpy.context, visible=False)
        jacket = make_jacket(reference, self.temp, **cut)
        project = bpy.context.scene.dzob_project
        project.source = jacket
        project.model_name = "test_" + jacket.name.lower()
        return jacket

    def test_library_output(self):
        from DZObjectBuilder.fit import library, p3d as P
        model = P.read_p3d(library.path("clothing_reference.p3d"))
        self.assertEqual(len(model.lods), 1)
        lod = model.lods[0]
        self.assertGreater(len(lod.points), 5000)
        names = {selection.name for selection in lod.selections}
        self.assertEqual(len(names), 44)
        self.assertTrue({"pelvis", "spine3", "leftarm", "rightforearm", "head", "leftfoot", "righthand"} <= names)
        # Blender space (x left, z up): the body stands about 1.8 m tall on the ground
        heights = [point[1] for point in lod.points]
        self.assertAlmostEqual(min(heights), 0.0, delta=0.05)
        self.assertGreater(max(heights), 1.6)
        rig = library.load_json("hand_rig.json", key="clothing_reference")
        for finger in ("thumb", "index", "middle", "ring", "pinky"):
            self.assertEqual(len(rig[finger]), 4)
        for key in ("wrist", "ring_meta", "forearm"):
            self.assertEqual(len(rig[key]), 3)
        # the left hand is on the left (+x) and the fingertips below the wrist
        self.assertGreater(rig["wrist"][0], 0.4)
        self.assertLess(rig["middle"][3][2], rig["wrist"][2])

    def test_create_jacket(self):
        from DZObjectBuilder.fit import p3d as P

        scene = bpy.context.scene
        project = scene.dzob_project
        settings = scene.dzob_clothing
        self.import_jacket()
        project.display_name = "Test Jacket"
        settings.hitpoints = 321
        settings.heat_isolation = 0.55

        # 3. Check
        self.assertIn('FINISHED', bpy.ops.dzob.fit_check())
        lines = [(line.level, line.text) for line in project.check_lines]
        print("\nCheck:\n  " + "\n  ".join("%s %s" % line for line in lines))
        self.assertFalse([text for level, text in lines if level == 'ERROR'])

        # 2. Fit to Body + Weights
        started = time.time()
        self.assertIn('FINISHED', bpy.ops.dzob.clothing_fit())
        print("Fit (%.0f s): %s" % (time.time() - started, project.last_message))
        target = settings.target
        self.assertIsNotNone(target)
        self.assertTrue(target.get('dayz_clothing_working'))
        self.assertEqual(target.get('dayz_clothing_type'), 'JACKET')
        groups = {group.name.lower() for group in target.vertex_groups}
        self.assertTrue({"spine3", "leftarm", "rightforearm"} <= groups, groups)
        # every vertex has a weight and at most four bones
        from DZObjectBuilder.fit import clothing_blender as CB
        total, unweighted, over, maxinf = CB.weight_stats(target)
        self.assertEqual(unweighted, 0)
        self.assertLessEqual(maxinf, 4)
        # it sits on the body again: the 1.12x scale and the 0.3 m shift are gone
        from DZObjectBuilder.utilities import asset
        low, high = asset.world_bounds([target])
        self.assertAlmostEqual((low.x + high.x) * 0.5, 0.0, delta=0.05)
        self.assertLess(high.z, 1.75)
        self.assertGreater(low.z, 0.7)

        # 4. Create
        self.assertIn('FINISHED', bpy.ops.dzob.clothing_create())
        print("Create:", project.last_message)
        folder = os.path.join(ROOT, self.mod, "test_jacket")
        worn = os.path.join(folder, "test_jacket.p3d")
        ground = os.path.join(folder, "test_jacket_g.p3d")
        for name in ("test_jacket.p3d", "test_jacket_g.p3d", "config.cpp", "model.cfg"):
            self.assertTrue(os.path.isfile(os.path.join(folder, name)), name)
        data = os.listdir(os.path.join(folder, "data"))
        self.assertTrue(any(name.endswith(".rvmat") for name in data), data)
        self.assertTrue(any(name.endswith(("_co.paa", "_co.png")) for name in data), data)
        from DZObjectBuilder.fit import host
        if host.tools_dir() and project.convert_paa:
            self.assertTrue(any(name.endswith("_co.paa") for name in data), "ImageToPAA made no PAA: %s" % data)
        else:
            print("DayZ Tools not found: the PAA conversion was NOT verified")
        self.assertEqual(scene.get("dzob_last_p3d_CLOTHING"), worn)

        # The worn model: skinned visual LOD, the first person view, an empty Geometry
        model = P.read_p3d(worn)
        kinds = [P.lod_type(lod.resolution) for lod in model.lods]
        self.assertIn('GEOMETRY', kinds)
        visual = [lod for lod in model.lods if P.lod_type(lod.resolution) == 'RESOLUTION' and lod.resolution < 1]
        self.assertEqual(len(visual), 1)
        names = {selection.name.lower() for selection in visual[0].selections}
        self.assertTrue({"camo1", "spine3", "leftarm", "rightforearm", "body_injury"} <= names, names)
        self.assertTrue(any(abs(lod.resolution - 1100.0) < 1 for lod in model.lods), [lod.resolution for lod in model.lods])
        textures = {face.texture for face in visual[0].faces}
        self.assertTrue(all(texture.lower().startswith("%s\\test_jacket\\data\\" % self.mod.lower()) for texture in textures), textures)

        # The ground model: folded, with collision, memory and mass
        model = P.read_p3d(ground)
        lods = {P.lod_type(lod.resolution): lod for lod in model.lods}
        for wanted in ('RESOLUTION', 'GEOMETRY', 'MEMORY', 'VIEW_GEOMETRY', 'FIRE_GEOMETRY'):
            self.assertIn(wanted, lods)
        self.assertAlmostEqual(sum(lods['GEOMETRY'].mass), 1.0, places=3)
        self.assertTrue({"boundingbox_min", "boundingbox_max", "invview"} <= {s.name for s in lods['MEMORY'].selections})
        heights = [point[1] for point in lods['RESOLUTION'].points]
        self.assertAlmostEqual(min(heights), 0.0, places=3)
        self.assertLess(max(heights), 0.4)  # lying on the ground, not standing

        # The configs, with the add-on's config parser
        cfg = parse(os.path.join(folder, "config.cpp"))
        self.assertIsNotNone(cfg.get_class("root/CfgPatches/%s_test_jacket" % self.mod))
        self.assertIsNotNone(cfg.get_class("root/CfgVehicles/test_jacket"))
        self.assertIsNotNone(cfg.get_class("root/CfgVehicles/test_jacket/ClothingTypes"))
        self.assertIsNotNone(cfg.get_class("root/CfgVehicles/test_jacket/DamageSystem/GlobalHealth/Health"))
        with open(os.path.join(folder, "config.cpp")) as file:
            text = file.read()
        self.assertIn('class test_jacket: GorkaEJacket_Flat', text)
        self.assertIn('displayName = "Test Jacket";', text)
        self.assertIn('hitpoints = 321;', text)
        self.assertIn('heatIsolation = 0.55;', text)
        self.assertIn('male = "%s\\test_jacket\\test_jacket.p3d";' % self.mod, text)
        self.assertIn('model = "%s\\test_jacket\\test_jacket_g.p3d";' % self.mod, text)
        mcfg = parse(os.path.join(folder, "model.cfg"))
        self.assertIsNotNone(mcfg.get_class("root/CfgSkeletons/DayzTemporarySkeleton"))
        self.assertIsNotNone(mcfg.get_class("root/CfgModels/test_jacket"))
        self.assertIsNotNone(mcfg.get_class("root/CfgModels/test_jacket_g"))
        with open(os.path.join(folder, "model.cfg")) as file:
            mtext = file.read()
        self.assertIn('"leftforearmroll", "leftforearm"', mtext)

        # The add-on's own importer reads both back
        for path, count in ((worn, 3), (ground, 5)):
            for obj in list(bpy.data.objects):
                bpy.data.objects.remove(obj)
            self.assertIn('FINISHED', bpy.ops.dzob.import_p3d(filepath=path))
            reread = [obj for obj in scene.objects if obj.type == 'MESH' and obj.a3ob_properties_object.is_a3_lod]
            self.assertGreaterEqual(len(reread), count, path)

    def test_preview_in_motion(self):
        scene = bpy.context.scene
        settings = scene.dzob_clothing
        self.import_jacket()
        self.assertIn('FINISHED', bpy.ops.dzob.clothing_fit())
        target = settings.target

        self.assertIn('FINISHED', bpy.ops.dzob.clothing_prepare_preview())
        print("Preview:", scene.dzob_project.last_message)
        arm = settings.armature
        self.assertIsNotNone(arm)
        self.assertTrue(arm.get('dayz_real_player_rig'))
        self.assertGreater(len(arm.data.bones), 100)
        walk = bpy.data.actions.get("DayZ_Vanilla_WALK")
        self.assertIsNotNone(walk)
        self.assertIs(arm.animation_data.action, walk)
        # the garment is bound to the rig and moves with the walk
        self.assertTrue(any(mod.type == 'ARMATURE' and mod.object == arm for mod in target.modifiers))
        names = {bone.name for bone in arm.data.bones}
        self.assertIn("LeftArm", {group.name for group in target.vertex_groups if group.name in names})

        def evaluated_points(frame):
            scene.frame_set(frame)
            depsgraph = bpy.context.evaluated_depsgraph_get()
            mesh = target.evaluated_get(depsgraph).to_mesh()
            points = [(target.matrix_world @ vertex.co).copy() for vertex in mesh.vertices]
            target.evaluated_get(depsgraph).to_mesh_clear()
            return points

        first, later = evaluated_points(1), evaluated_points(15)
        moved = max((a - b).length for a, b in zip(first, later))
        self.assertGreater(moved, 0.01)

        self.assertIn('FINISHED', bpy.ops.dzob.clothing_play_preview(clip='CROUCH_IDLE'))
        self.assertEqual(arm.animation_data.action.name, "DayZ_Vanilla_CROUCH_IDLE")

        # The hand-keyed test motion and back to rest
        settings.test_animation = 'HANDS_UP'
        self.assertIn('FINISHED', bpy.ops.dzob.clothing_test_animation())
        self.assertTrue(arm.animation_data.action.name.startswith("SA_DayZ_WeightTest_"))
        self.assertIn('FINISHED', bpy.ops.dzob.clothing_clear_test_animation())
        self.assertIsNone(arm.animation_data.action)
        self.assertIn('FINISHED', bpy.ops.dzob.clothing_restore_rig_rest())
        self.assertEqual(arm.data.pose_position, 'REST')
        self.assertIn('FINISHED', bpy.ops.dzob.clothing_validate_armature())
        self.assertIn('FINISHED', bpy.ops.dzob.clothing_validate())

    def test_create_gloves(self):
        """Gear: the glove fit uses the hand joints of the library (hand_rig.json)."""
        from DZObjectBuilder.fit import p3d as P

        scene = bpy.context.scene
        settings = scene.dzob_clothing
        settings.garment = 'GLOVES'
        self.import_jacket(bones=('lefthand', 'righthand', 'leftwristextra', 'rightwristextra'), name="Gloves", offset=0.004, scale=1.05)
        self.assertIn('FINISHED', bpy.ops.dzob.clothing_create())
        print("Gloves:", scene.dzob_project.last_message)
        folder = os.path.join(ROOT, self.mod, "test_gloves")
        model = P.read_p3d(os.path.join(folder, "test_gloves.p3d"))
        visual = next(lod for lod in model.lods if P.lod_type(lod.resolution) == 'RESOLUTION' and lod.resolution < 1)
        names = {selection.name.lower() for selection in visual.selections}
        self.assertTrue({"lefthand", "righthand"} <= names, names)
        xs = [point[0] for point in visual.points]
        self.assertGreater(max(xs), 0.45)  # one glove on each hand
        self.assertLess(min(xs), -0.45)
        with open(os.path.join(folder, "config.cpp")) as file:
            self.assertIn('class test_gloves: TacticalGloves_Black', file.read())
        self.assertIsNotNone(parse(os.path.join(folder, "config.cpp")).get_class("root/CfgVehicles/test_gloves/ClothingTypes"))

    def test_older_fit_and_ground_model(self):
        scene = bpy.context.scene
        settings = scene.dzob_clothing
        self.import_jacket()
        self.assertIn('FINISHED', bpy.ops.dzob.clothing_prepare())
        print("Older fit:", scene.dzob_project.last_message)
        target = settings.target
        self.assertTrue(target.get('dayz_clothing_working'))
        groups = {group.name.lower() for group in target.vertex_groups}
        self.assertIn("leftarm", groups)
        self.assertIn('FINISHED', bpy.ops.dzob.clothing_create_ground_model())
        ground = bpy.context.view_layer.objects.active
        self.assertTrue(ground.get('dayz_clothing_ground_model'))
        self.assertLess(ground.dimensions.z, target.dimensions.z)


if __name__ == "__main__":
    argv = [sys.argv[0]] + (sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    result = unittest.main(argv=argv, exit=False).result
    if not ROOT:
        print("\n" + "!" * 70 + "\nNO VANILLA GAME DATA: the clothing kind was NOT verified\n" + "!" * 70)
    sys.exit(0 if result.wasSuccessful() else 1)
