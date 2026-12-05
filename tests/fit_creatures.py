"""
End to end test of the Creature kind of the DayZ tab, on procedurally built skinned models:

    blender -b -noaudio --factory-startup --python tests/fit_creatures.py

A T-posed biped (pelvis, spine, neck, head, two legs with feet, two arms with hands) is fitted onto the
vanilla male infected, and a four legged animal with a tail onto the wolf. Both are created into a
uniquely named mod under the project root (/mnt/sdt_work/P, or DZOB_PROJECT_ROOT) and read back: the
P3D with the fit reader and the add-on's importer (visual LOD + the template's Geometry, Memory,
LandContact, View and Fire Geometry), config.cpp and model.cfg with the add-on's config parser.

The vanilla library parts "creature_templates" and "infected_special_lods" are built for real from
P:\\DZ into a temporary library folder. Without the vanilla data the whole test skips (and says so):
a skipped run is not a verified one.
"""


import os
import sys
import json
import uuid
import shutil
import tempfile
import unittest

import bpy
import addon_utils


REPO_ROOT = os.getcwd()


def enable_addon():
    sys.path.insert(0, REPO_ROOT)
    addon_utils.enable("DZObjectBuilder", default_set=True, persistent=False)
    return bpy.context.preferences.addons["DZObjectBuilder"].preferences


def project_root():
    for candidate in (os.environ.get("DZOB_PROJECT_ROOT", ""), "/mnt/sdt_work/P", "P:\\"):
        if candidate and os.path.isdir(candidate) and os.access(candidate, os.W_OK):
            return candidate
    return ""


def has_vanilla(root):
    return bool(root) and os.path.isdir(os.path.join(root, "DZ", "characters", "zombies")) and os.path.isdir(os.path.join(root, "DZ", "animals"))


def skinned(name, bones, thickness):
    """Armature from bones = [(name, parent, head, tail)] (Blender axes) and a mesh of one box per bone,
    every box weighted fully to its bone. Returns the armature."""

    import bmesh
    from mathutils import Matrix, Vector

    data = bpy.data.armatures.new(name)
    arm = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode='EDIT')
    for bone, parent, head, tail in bones:
        edit = data.edit_bones.new(bone)
        edit.head = head
        edit.tail = tail
        if parent:
            edit.parent = data.edit_bones[parent]
    bpy.ops.object.mode_set(mode='OBJECT')

    mesh = bpy.data.meshes.new(name + "_body")
    bm = bmesh.new()
    groups = []
    for bone, _parent, head, tail in bones:
        head = Vector(head)
        tail = Vector(tail)
        axis = tail - head
        before = len(bm.verts)
        rotation = axis.to_track_quat('Z', 'Y').to_matrix().to_4x4()
        scale = Matrix.Diagonal((thickness.get(bone, 0.08), thickness.get(bone, 0.08), axis.length, 1.0))
        bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((head + tail) * 0.5) @ rotation @ scale)
        groups.append((bone, list(range(before, len(bm.verts)))))
    bm.to_mesh(mesh)
    bm.free()
    mesh.materials.append(bpy.data.materials.new(name + "_skin"))
    body = bpy.data.objects.new(name + "_body", mesh)
    bpy.context.scene.collection.objects.link(body)
    for bone, indices in groups:
        group = body.vertex_groups.new(name=bone)
        group.add(indices, 1.0, 'REPLACE')
    body.parent = arm
    modifier = body.modifiers.new("Armature", 'ARMATURE')
    modifier.object = arm
    return arm


def biped():
    """1.8 m tall, T-pose, facing -Y."""

    bones = [
        ("Hips", None, (0, 0, 1.0), (0, 0, 1.1)),
        ("Spine", "Hips", (0, 0, 1.1), (0, 0, 1.3)),
        ("Chest", "Spine", (0, 0, 1.3), (0, 0, 1.5)),
        ("Neck", "Chest", (0, 0, 1.5), (0, 0, 1.6)),
        ("Head", "Neck", (0, 0, 1.6), (0, 0, 1.8)),
    ]
    for side, x in (("L", 1), ("R", -1)):
        bones += [
            ("UpLeg_" + side, "Hips", (0.1 * x, 0, 1.0), (0.1 * x, 0, 0.55)),
            ("Leg_" + side, "UpLeg_" + side, (0.1 * x, 0, 0.55), (0.1 * x, 0, 0.1)),
            ("Foot_" + side, "Leg_" + side, (0.1 * x, 0, 0.1), (0.1 * x, -0.15, 0.0)),
            ("Shoulder_" + side, "Chest", (0.05 * x, 0, 1.45), (0.2 * x, 0, 1.45)),
            ("Arm_" + side, "Shoulder_" + side, (0.2 * x, 0, 1.45), (0.48 * x, 0, 1.45)),
            ("ForeArm_" + side, "Arm_" + side, (0.48 * x, 0, 1.45), (0.74 * x, 0, 1.45)),
            ("Hand_" + side, "ForeArm_" + side, (0.74 * x, 0, 1.45), (0.84 * x, 0, 1.45)),
        ]
    thickness = {"Hips": 0.3, "Spine": 0.28, "Chest": 0.34, "Head": 0.18, "Neck": 0.1}
    return skinned("Walker", bones, thickness)


def quadruped():
    """A dog-like animal 1.1 m long, facing -Y, with a tail."""

    bones = [
        ("Pelvis", None, (0, 0.3, 0.55), (0, 0.15, 0.55)),
        ("Spine1", "Pelvis", (0, 0.15, 0.55), (0, -0.05, 0.56)),
        ("Spine2", "Spine1", (0, -0.05, 0.56), (0, -0.25, 0.58)),
        ("Neck", "Spine2", (0, -0.25, 0.58), (0, -0.4, 0.7)),
        ("Head", "Neck", (0, -0.4, 0.7), (0, -0.6, 0.68)),
        ("Tail1", "Pelvis", (0, 0.3, 0.55), (0, 0.45, 0.5)),
        ("Tail2", "Tail1", (0, 0.45, 0.5), (0, 0.6, 0.42)),
    ]
    for side, x in (("L", 1), ("R", -1)):
        bones += [
            ("FrontLeg1_" + side, "Spine2", (0.09 * x, -0.22, 0.5), (0.09 * x, -0.22, 0.28)),
            ("FrontLeg2_" + side, "FrontLeg1_" + side, (0.09 * x, -0.22, 0.28), (0.09 * x, -0.22, 0.06)),
            ("FrontFoot_" + side, "FrontLeg2_" + side, (0.09 * x, -0.22, 0.06), (0.09 * x, -0.28, 0.0)),
            ("BackLeg1_" + side, "Pelvis", (0.09 * x, 0.25, 0.5), (0.09 * x, 0.25, 0.28)),
            ("BackLeg2_" + side, "BackLeg1_" + side, (0.09 * x, 0.25, 0.28), (0.09 * x, 0.25, 0.06)),
            ("BackFoot_" + side, "BackLeg2_" + side, (0.09 * x, 0.25, 0.06), (0.09 * x, 0.19, 0.0)),
        ]
    thickness = {"Pelvis": 0.2, "Spine1": 0.22, "Spine2": 0.24, "Head": 0.14, "Tail1": 0.05, "Tail2": 0.04}
    return skinned("Hound", bones, thickness)


class CreatureKindTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        cls.prefs = enable_addon()
        cls.temp = tempfile.mkdtemp(prefix="dzob_creatures_test_")
        cls.root = project_root()
        cls.vanilla = has_vanilla(cls.root)
        cls.mod = "DZOBTestCrt_" + uuid.uuid4().hex[:8]
        cls.timing = {}
        if not cls.vanilla:
            print("\n" + "!" * 78 + "\nNO VANILLA DATA under %s: the creature test is SKIPPED, nothing is verified.\n" % (cls.root or "the project root") + "!" * 78)
            return
        cls.prefs.project_root = cls.root

        import time
        from DZObjectBuilder.fit import library
        cls.saved_paths = dict(library._OVERRIDE)
        library.set_paths(cache=os.path.join(cls.temp, "library"), root=cls.root)
        library.load_builders()
        for key in ("creature_templates", "infected_special_lods"):
            started = time.time()
            result = library.build([key], force=True)[key]
            cls.timing[key] = (time.time() - started, result)
            print("%s built in %.1f s: %s" % (key, time.time() - started, result or "OK"))

    @classmethod
    def tearDownClass(cls):
        if cls.vanilla:
            from DZObjectBuilder.fit import library
            library._OVERRIDE.clear()
            library._OVERRIDE.update(cls.saved_paths)
        if not os.environ.get("DZOB_KEEP_TEST_OUTPUT"):
            if cls.root:
                shutil.rmtree(os.path.join(cls.root, cls.mod), ignore_errors=True)
            shutil.rmtree(cls.temp, ignore_errors=True)

    def setUp(self):
        if not self.vanilla:
            self.skipTest("no vanilla data under the project root")
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj)
        for collection in list(bpy.data.collections):
            bpy.data.collections.remove(collection)
        project = bpy.context.scene.dzob_project
        project.kind = 'CREATURE'
        project.mod_name = self.mod
        project.convert_paa = False
        project.class_name = ""
        project.display_name = ""
        project.description = ""
        bpy.context.scene.dzob_creature.fitted = None

    def parse(self, path):
        from DZObjectBuilder.io import config
        tokens = config.wrap(config.tokenize_file(path), "root")
        return config.parse(tokens)

    def check_lines(self):
        self.assertIn('FINISHED', bpy.ops.dzob.fit_check())
        lines = [(line.level, line.text) for line in bpy.context.scene.dzob_project.check_lines]
        print("\nCheck:\n  " + "\n  ".join("%s %s" % line for line in lines))
        self.assertFalse([text for level, text in lines if level == 'ERROR'], lines)
        return lines

    # ---------------------------------------------------------------- library parts

    def test_library_parts(self):
        from DZObjectBuilder.fit import creature_templates as CT
        from DZObjectBuilder.fit import library, p3d as P

        for key, (_seconds, error) in self.timing.items():
            self.assertEqual(error, "", key)
        lib = CT.library()
        self.assertEqual(set(lib), {key for key, *_rest in CT.VANILLA})
        wolf = lib['WOLF']
        for field in ('kind', 'class', 'model', 'patch', 'skeleton', 'skeleton_cfg', 'sections', 'bones', 'parents', 'rig', 'bbox'):
            self.assertIn(field, wolf)
        self.assertEqual(wolf['class'], 'Animal_CanisLupus')
        self.assertEqual(len(wolf['bones']), len(wolf['parents']))
        self.assertIn(wolf["skeleton"], wolf["skeleton_cfg"])
        special = CT.special_lods('INFECTED_M')
        kinds = {P.lod_type(lod.resolution) for lod in special.lods}
        self.assertTrue({'GEOMETRY', 'MEMORY', 'VIEW_GEOMETRY', 'FIRE_GEOMETRY'} <= kinds, kinds)

        # the Infected collision template: a P3D (first P3D of the outputs) + its sidecar with the body bounds
        model, info = CT.infected_special()
        kinds = [P.lod_type(lod.resolution) for lod in model.lods]
        self.assertEqual(sorted(kinds), sorted(['GEOMETRY', 'MEMORY', 'VIEW_GEOMETRY', 'FIRE_GEOMETRY']))
        for lod in model.lods:
            self.assertFalse([s.name for s in lod.selections if s.name.lower().startswith('proxy:')])
        sidecar = os.path.splitext(library.path("InfectedSpecialLODs.p3d"))[0] + ".json"
        with open(sidecar) as file:
            bounds = json.load(file)
        height = bounds['reference_max'][2] - bounds['reference_min'][2]
        self.assertAlmostEqual(height, 1.79, delta=0.1)  # Blender axes: z up
        self.assertEqual(info['reference_min'], bounds['reference_min'])

    # ---------------------------------------------------------------- the kind

    def test_create_infected(self):
        from DZObjectBuilder.fit import p3d as P

        scene = bpy.context.scene
        project = scene.dzob_project
        arm = biped()
        project.source = arm
        project.model_name = "test_walker"
        project.display_name = "Test Walker"
        scene.dzob_creature.template = 'INFECTED_M'

        lines = self.check_lines()
        self.assertTrue(any(text.startswith("Template: Infected (male), inherits ZmbM_CitizenASkinny_Base") for _l, text in lines), lines)
        self.assertTrue(any("2 legs, arms" in text for _l, text in lines), lines)

        self.assertIn('FINISHED', bpy.ops.dzob.creature_fit())
        fitted = scene.dzob_creature.fitted
        self.assertIsNotNone(fitted)
        self.assertEqual(fitted.parent.type, 'ARMATURE')
        self.assertEqual(fitted["dayz_creature_key"], 'INFECTED_M')
        groups = {group.name.lower() for group in fitted.vertex_groups}
        for bone in ("pelvis", "spine", "head", "leftupleg", "rightforearm"):
            self.assertIn(bone, groups)
        # fitted onto the vanilla body: about as tall as the template
        zs = [(fitted.matrix_world @ v.co).z for v in fitted.data.vertices]
        self.assertAlmostEqual(max(zs) - min(zs), 1.8, delta=0.3)

        # Try Pose bends the skeleton, pressing again goes back to the rest pose
        self.assertIn('FINISHED', bpy.ops.dzob.creature_pose())
        posed = [bone for bone in fitted.parent.pose.bones if any(abs(x) > 1e-6 for x in bone.rotation_euler)]
        self.assertTrue(posed)
        self.assertIn('FINISHED', bpy.ops.dzob.creature_pose())
        self.assertFalse([bone for bone in fitted.parent.pose.bones if any(abs(x) > 1e-6 for x in bone.rotation_euler)])

        self.assertIn('FINISHED', bpy.ops.dzob.creature_create())
        print("Create:", project.last_message)
        folder = os.path.join(self.root, self.mod, "test_walker")
        path = os.path.join(folder, "test_walker.p3d")
        for name in ("test_walker.p3d", "config.cpp", "model.cfg"):
            self.assertTrue(os.path.isfile(os.path.join(folder, name)), name)
        self.assertEqual(scene.get("dzob_last_p3d_CREATURE"), path)

        model = P.read_p3d(path)
        kinds = [P.lod_type(lod.resolution) for lod in model.lods]
        for wanted in ('RESOLUTION', 'GEOMETRY', 'MEMORY', 'VIEW_GEOMETRY', 'FIRE_GEOMETRY'):
            self.assertIn(wanted, kinds)
        visual = next(lod for lod in model.lods if P.lod_type(lod.resolution) == 'RESOLUTION')
        self.assertIn("head", {s.name.lower() for s in visual.selections})

        with open(os.path.join(folder, "config.cpp")) as file:
            text = file.read()
        self.assertRegex(text, r"class test_walker\s*:\s*ZmbM_CitizenASkinny_Base")
        self.assertIn('"DZ_Characters_Zombies"', text)
        self.assertIn('displayName = "Test Walker";', text)
        cfg = self.parse(os.path.join(folder, "config.cpp"))
        self.assertIsNotNone(cfg.get_class("root/CfgVehicles/test_walker"))
        self.assertIsNotNone(cfg.get_class("root/CfgPatches/%s_test_walker" % self.mod))
        mcfg = self.parse(os.path.join(folder, "model.cfg"))
        self.assertIsNotNone(mcfg.get_class("root/CfgModels/test_walker"))
        skeletons = mcfg.get_class("root/CfgSkeletons")
        self.assertIsNotNone(skeletons)

        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj)
        self.assertIn('FINISHED', bpy.ops.dzob.import_p3d(filepath=path))
        reread = [obj for obj in scene.objects if obj.type == 'MESH' and obj.a3ob_properties_object.is_a3_lod]
        self.assertGreaterEqual(len(reread), 5)

    def test_create_animal(self):
        from DZObjectBuilder.fit import p3d as P

        scene = bpy.context.scene
        project = scene.dzob_project
        arm = quadruped()
        project.source = next(obj for obj in arm.children if obj.type == 'MESH')  # a mesh of the skeleton is enough
        project.model_name = "test_hound"
        scene.dzob_creature.template = 'WOLF'

        lines = self.check_lines()
        self.assertTrue(any("4 legs" in text and "tail" in text for _l, text in lines), lines)

        # Create fits the model first when that was not done
        self.assertIn('FINISHED', bpy.ops.dzob.creature_create())
        print("Create:", project.last_message)
        self.assertIsNotNone(scene.dzob_creature.fitted)
        folder = os.path.join(self.root, self.mod, "test_hound")
        model = P.read_p3d(os.path.join(folder, "test_hound.p3d"))
        kinds = [P.lod_type(lod.resolution) for lod in model.lods]
        for wanted in ('RESOLUTION', 'GEOMETRY', 'MEMORY', 'LANDCONTACT', 'VIEW_GEOMETRY', 'FIRE_GEOMETRY'):
            self.assertIn(wanted, kinds)
        with open(os.path.join(folder, "config.cpp")) as file:
            text = file.read()
        self.assertRegex(text, r"class test_hound\s*:\s*Animal_CanisLupus")
        self.assertIn('"DZ_Animals_canis_lupus"', text)
        self.assertIsNotNone(self.parse(os.path.join(folder, "model.cfg")).get_class("root/CfgModels/test_hound"))

    def test_animal_without_skeleton(self):
        """An animal mesh without an armature gets the template skeleton by itself (legs on the ground)."""

        import bmesh
        from mathutils import Matrix

        scene = bpy.context.scene
        mesh = bpy.data.meshes.new("Boar")
        bm = bmesh.new()

        def block(center, size):
            bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation(center) @ Matrix.Diagonal((*size, 1.0)))

        block((0, 0, 0.55), (0.3, 0.9, 0.3))           # body
        block((0, -0.55, 0.6), (0.18, 0.25, 0.18))     # head, forward (-Y)
        block((0, 0.5, 0.6), (0.04, 0.15, 0.04))       # tail
        for x in (-0.1, 0.1):
            for y in (-0.35, 0.35):
                block((x, y, 0.2), (0.07, 0.07, 0.4))  # legs down to the ground
        # automatic (bone heat) weights need vertices along the body, not only the corners of the blocks
        bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=6, use_grid_fill=True)
        bm.to_mesh(mesh)
        bm.free()
        mesh.materials.append(bpy.data.materials.new("Boar_skin"))
        boar = bpy.data.objects.new("Boar", mesh)
        scene.collection.objects.link(boar)
        scene.dzob_project.source = boar
        scene.dzob_project.model_name = "test_boar"
        scene.dzob_creature.template = 'BOAR'

        lines = self.check_lines()
        self.assertTrue(any("Fit to Skeleton makes one automatically" in text for _l, text in lines), lines)
        self.assertIn('FINISHED', bpy.ops.dzob.creature_create())
        print("Create:", scene.dzob_project.last_message)
        self.assertTrue(os.path.isfile(os.path.join(self.root, self.mod, "test_boar", "test_boar.p3d")))
        fitted = scene.dzob_creature.fitted
        groups = {group.name.lower() for group in fitted.vertex_groups}
        self.assertTrue({"pelvis", "spine1", "head", "lfleg1", "rbleg1", "tail1"} <= groups, groups)

    def test_wrong_template(self):
        """A biped on an animal template is refused with a readable error."""

        scene = bpy.context.scene
        scene.dzob_project.source = biped()
        scene.dzob_creature.template = 'WOLF'
        with self.assertRaises(RuntimeError) as caught:
            bpy.ops.dzob.creature_fit()
        self.assertIn("pick a matching template", str(caught.exception))

    def test_infected_needs_skeleton(self):
        import bmesh

        scene = bpy.context.scene
        mesh = bpy.data.meshes.new("Statue")
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1.0)
        bm.to_mesh(mesh)
        bm.free()
        statue = bpy.data.objects.new("Statue", mesh)
        scene.collection.objects.link(statue)
        scene.dzob_project.source = statue
        scene.dzob_creature.template = 'INFECTED_M'
        with self.assertRaises(RuntimeError):  # Check reports the errors as an operator error
            bpy.ops.dzob.fit_check()
        lines = [(line.level, line.text) for line in scene.dzob_project.check_lines]
        self.assertTrue(any(level == 'ERROR' and "no skeleton" in text for level, text in lines), lines)


if __name__ == "__main__":
    argv = [sys.argv[0]] + (sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    result = unittest.main(argv=argv, exit=False).result
    sys.exit(0 if result.wasSuccessful() else 1)
