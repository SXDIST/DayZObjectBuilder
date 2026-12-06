"""
End to end test of the Item kind of the DayZ tab, on procedurally built models:

    blender -b -noaudio --factory-startup --python tests/fit_items.py

A bottle (Drink: held in the hand, gets a vanilla grip) and a crate (Crate: placed on the ground, with
cargo space) are created into a uniquely named mod under the project root (/mnt/sdt_work/P, or
DZOB_PROJECT_ROOT, else a temporary folder) and read back: the P3D with the add-on's importer and the
fit reader (LOD types, Memory points, Geometry mass), config.cpp and model.cfg with the add-on's config
parser, the grip script, and the types.xml entries in <Mod>_server.

The vanilla item grips are built for real from P:\\DZ into a temporary library folder. Without the
vanilla data the grip parts skip (and say so): a skipped grip test is not a verified one.
"""


import os
import re
import sys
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
    return bool(root) and os.path.isdir(os.path.join(root, "DZ", "gear")) and os.path.isdir(os.path.join(root, "scripts"))


def material(name, color):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = color
    return mat


def bottle(name="Bottle"):
    """A 1 l bottle lying on its side, off centre: 7.5 cm across, 26 cm long, a narrower neck (Blender axes)."""

    import bmesh
    from mathutils import Matrix

    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, segments=24, radius1=0.0375, radius2=0.0375, depth=0.2)
    neck = bmesh.new()
    bmesh.ops.create_cone(neck, cap_ends=True, segments=16, radius1=0.0375, radius2=0.015, depth=0.06,
                          matrix=Matrix.Translation((0, 0, 0.13)))
    neck.to_mesh(mesh)
    extra = mesh.copy()
    bm.from_mesh(extra)
    bpy.data.meshes.remove(extra)
    bm.to_mesh(mesh)
    bm.free()
    neck.free()
    mesh.materials.append(material("Plastic_Blue", (0.2, 0.4, 0.9, 1)))
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.matrix_world = Matrix.Translation((1.0, -2.0, 0.5)) @ Matrix.Rotation(1.5708, 4, 'Y')
    return obj


def crate(name="Crate", size=(0.9, 0.6, 0.5)):
    import bmesh
    from mathutils import Matrix

    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Diagonal((*size, 1.0)))
    # a lid that sticks out a little: something more than a box
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((0, 0, size[2] * 0.5 + 0.02)) @ Matrix.Diagonal((size[0] + 0.04, size[1] + 0.04, 0.04, 1.0)))
    bm.to_mesh(mesh)
    bm.free()
    mesh.materials.append(material("Wood_Planks", (0.5, 0.35, 0.2, 1)))
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.location = (3.0, 1.0, 2.0)
    return obj


class ItemKindTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        cls.prefs = enable_addon()
        cls.temp = tempfile.mkdtemp(prefix="dzob_items_test_")
        cls.root = project_root() or os.path.join(cls.temp, "P")
        os.makedirs(cls.root, exist_ok=True)
        cls.prefs.project_root = cls.root
        cls.mod = "DZOBTestItem_" + uuid.uuid4().hex[:8]
        cls.vanilla = has_vanilla(cls.root)

        from DZObjectBuilder.fit import library
        cls.saved_paths = dict(library._OVERRIDE)
        library.set_paths(cache=os.path.join(cls.temp, "library"), root=cls.root)
        library.load_builders()
        cls.grips_built = False
        if cls.vanilla:
            import time
            started = time.time()
            results = library.build(["item_grips"], force=True)
            print("item_grips built in %.1f s: %s" % (time.time() - started, results))
            cls.grips_built = results.get("item_grips") == ""
        else:
            print("\n" + "!" * 78 + "\nNO VANILLA DATA under %s: the hand grip parts of this test are SKIPPED,\n"
                  "the grip choice and the grip script are NOT verified.\n" % cls.root + "!" * 78)

    @classmethod
    def tearDownClass(cls):
        from DZObjectBuilder.fit import library
        library._OVERRIDE.clear()
        library._OVERRIDE.update(cls.saved_paths)
        if not os.environ.get("DZOB_KEEP_TEST_OUTPUT"):
            shutil.rmtree(os.path.join(cls.root, cls.mod), ignore_errors=True)
            shutil.rmtree(os.path.join(cls.root, cls.mod + "_server"), ignore_errors=True)
            shutil.rmtree(cls.temp, ignore_errors=True)

    def setUp(self):
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj)
        for collection in list(bpy.data.collections):
            bpy.data.collections.remove(collection)
        project = bpy.context.scene.dzob_project
        project.kind = 'ITEM'
        project.mod_name = self.mod
        project.convert_paa = False
        project.class_name = ""
        project.display_name = ""
        project.weight = 0
        item = bpy.context.scene.dzob_item
        item.cargo_w = 0
        item.cargo_h = 0
        item.nominal = 0

    # ---------------------------------------------------------------- helpers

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

    def read_model(self, path):
        from DZObjectBuilder.fit import p3d as P
        model = P.read_p3d(path)
        return {P.lod_type(lod.resolution): lod for lod in model.lods if P.lod_type(lod.resolution) != 'RESOLUTION'}, \
               [lod for lod in model.lods if P.lod_type(lod.resolution) == 'RESOLUTION']

    def reimport(self, path):
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj)
        self.assertIn('FINISHED', bpy.ops.dzob.import_p3d(filepath=path))
        return [obj for obj in bpy.context.scene.objects if obj.type == 'MESH' and obj.a3ob_properties_object.is_a3_lod]

    def types_xml(self):
        path = os.path.join(self.root, self.mod + "_server", "types.xml")
        self.assertTrue(os.path.isfile(path), path)
        with open(path, encoding="utf-8") as file:
            return file.read()

    # ---------------------------------------------------------------- tests

    def test_cargo_preview(self):
        from DZObjectBuilder.ui import kind_item

        scene = bpy.context.scene
        scene.dzob_project.source = crate()
        scene.dzob_item.category = 'CRATE'
        auto = kind_item._cargo_preview(bpy.context)
        self.assertIsNotNone(auto)
        self.assertGreater(auto[0] * auto[1], 0)
        scene.dzob_item.cargo_w = 7
        scene.dzob_item.cargo_h = 5
        self.assertEqual(tuple(kind_item._cargo_preview(bpy.context)[:2]), (7, 5))
        # the grip choice falls back to Automatic when the category changes
        scene.dzob_item.category = 'DRINK'
        self.assertEqual(scene.dzob_item.grip, 'AUTO')

    def test_create_drink_with_grip(self):
        if not self.grips_built:
            self.skipTest("no vanilla data: the item grips were not built")

        from DZObjectBuilder.fit import item_fit

        scene = bpy.context.scene
        project = scene.dzob_project
        project.source = bottle()
        project.model_name = "test_bottle"
        project.display_name = "Test Bottle"
        scene.dzob_item.category = 'DRINK'
        names = [row[0] for row in kind_item_grip_rows(scene.dzob_item)]
        self.assertEqual(names[0], 'AUTO')
        self.assertEqual(names[-1], 'NONE')
        self.assertIn("WaterBottle", names)

        lines = self.check_lines()
        self.assertTrue(any(text.startswith("Hand grip: held like") for _level, text in lines), lines)
        self.assertTrue(any("behaves like WaterBottle" in text for _level, text in lines), lines)

        self.assertIn('FINISHED', bpy.ops.dzob.item_create())
        print("Create:", project.last_message)
        mod_root = os.path.join(self.root, self.mod)
        folder = os.path.join(mod_root, "test_bottle")
        path = os.path.join(folder, "test_bottle.p3d")
        for name in ("test_bottle.p3d", "config.cpp", "model.cfg"):
            self.assertTrue(os.path.isfile(os.path.join(folder, name)), name)
        self.assertEqual(scene.get("dzob_last_p3d_ITEM"), path)
        grip = scene.get("dzob_item_grip")
        self.assertIn(grip, item_fit.grip_names('DRINK'))

        # P3D
        special, visual = self.read_model(path)
        self.assertGreaterEqual(len(visual), 2)
        for wanted in ('GEOMETRY', 'VIEW_GEOMETRY', 'FIRE_GEOMETRY', 'MEMORY'):
            self.assertIn(wanted, special)
        self.assertGreater(sum(special['GEOMETRY'].mass), 0.0)
        props = dict((key.lower(), value) for key, value in special['GEOMETRY'].properties)
        self.assertEqual(props.get("autocenter"), "0")
        memory = {s.name.lower() for s in special['MEMORY'].selections}
        self.assertTrue({"boundingbox_min", "boundingbox_max", "invview", "ce_center", "ce_radius"} <= memory, memory)
        # the bottle was moved into the frame of the vanilla item: its size is kept (26 cm long)
        xs = sorted(max(p[axis] for p in visual[0].points) - min(p[axis] for p in visual[0].points) for axis in range(3))
        self.assertAlmostEqual(xs[2], 0.26, delta=0.01)
        self.assertAlmostEqual(xs[0], 0.075, delta=0.01)

        # config.cpp and model.cfg
        cfg = self.parse(os.path.join(folder, "config.cpp"))
        self.assertIsNotNone(cfg.get_class("root/CfgPatches/test_bottle"))
        self.assertIsNotNone(cfg.get_class("root/CfgVehicles/test_bottle"))
        with open(os.path.join(folder, "config.cpp")) as file:
            text = file.read()
        self.assertRegex(text, r"class test_bottle\s*:\s*WaterBottle")
        self.assertIn('model = "\\%s\\test_bottle\\test_bottle.p3d";' % self.mod, text)
        self.assertIn('displayName = "Test Bottle";', text)
        mcfg = self.parse(os.path.join(folder, "model.cfg"))
        self.assertIsNotNone(mcfg.get_class("root/CfgModels/test_bottle"))

        # grip script
        scripts = os.path.join(mod_root, self.mod + "_scripts")
        script = os.path.join(scripts, "scripts", "4_World", self.mod + "_grips.c")
        self.assertTrue(os.path.isfile(script))
        with open(script) as file:
            code = file.read()
        self.assertIn('pType.AddItemInHandsProfileIK("test_bottle", "%s"' % item_fit.load_grips()[grip]['asi'], code)
        self.assertIn("modded class ModItemRegisterCallbacks", code)
        scfg = self.parse(os.path.join(scripts, "config.cpp"))
        self.assertIsNotNone(scfg.get_class("root/CfgMods/%s_items/defs/worldScriptModule" % self.mod))

        # types.xml
        self.assertIn('<type name="test_bottle">', self.types_xml())

        # Show in Hand: the rig plays the idle with the gear pose, the LOD1 copy hangs off the grip bone
        self.assertIn('FINISHED', bpy.ops.dzob.item_show_in_hand())
        held = bpy.data.objects.get(scene["dzob_item_lod1"] + " (in hand)")
        self.assertIsNotNone(held)
        self.assertFalse(held.a3ob_properties_object.is_a3_lod)
        from DZObjectBuilder.ui import tool_item_grip
        constraint = tool_item_grip.find_grip_constraint(held)
        self.assertIsNotNone(constraint)
        self.assertEqual(constraint.subtarget, "RightHand_Dummy")

        # The add-on's own importer reads the P3D back
        self.assertGreaterEqual(len(self.reimport(path)), 6)

    def test_create_crate_with_cargo(self):
        scene = bpy.context.scene
        project = scene.dzob_project
        project.source = crate()
        project.model_name = "test_crate"
        project.weight = 12000
        scene.dzob_item.category = 'CRATE'
        scene.dzob_item.cargo_w = 8
        scene.dzob_item.cargo_h = 6
        scene.dzob_item.nominal = 3

        lines = self.check_lines()
        self.assertTrue(any(text.startswith("Cargo space 8 x 6 = 48 slots") for _level, text in lines), lines)

        self.assertIn('FINISHED', bpy.ops.dzob.item_create())
        print("Create:", project.last_message)
        folder = os.path.join(self.root, self.mod, "test_crate")
        path = os.path.join(folder, "test_crate.p3d")
        self.assertTrue(os.path.isfile(path))
        special, visual = self.read_model(path)
        for wanted in ('GEOMETRY', 'VIEW_GEOMETRY', 'FIRE_GEOMETRY', 'MEMORY'):
            self.assertIn(wanted, special)
        # placed on the ground: the model stands on y = 0 (P3D up)
        self.assertAlmostEqual(min(p[1] for p in visual[0].points), 0.0, places=3)

        with open(os.path.join(folder, "config.cpp")) as file:
            text = file.read()
        self.assertRegex(text, r"class test_crate\s*:\s*WoodenCrate")
        self.assertRegex(text, r"itemsCargoSize\[\]\s*=\s*\{\s*8\s*,\s*6\s*\}")
        self.assertRegex(text, r"weight\s*=\s*12000\s*;")
        cfg = self.parse(os.path.join(folder, "config.cpp"))
        self.assertIsNotNone(cfg.get_class("root/CfgVehicles/test_crate"))
        # a ground container has no hand grip
        self.assertFalse(scene.get("dzob_item_grip"))

        xml = self.types_xml()
        block = re.search(r'<type name="test_crate">.*?</type>', xml, re.S)
        self.assertIsNotNone(block)
        self.assertIn("<nominal>3</nominal>", block.group(0))
        self.assertGreaterEqual(len(self.reimport(path)), 5)

    def test_no_rotation(self):
        """'No Rotation' keeps the model as it is, and the item gets no line in the grip script."""

        if not self.grips_built:
            self.skipTest("no vanilla data: the item grips were not built")

        scene = bpy.context.scene
        project = scene.dzob_project
        project.source = bottle("Bottle_NoGrip")
        project.model_name = "test_bottle_nogrip"
        scene.dzob_item.category = 'DRINK'
        scene.dzob_item.grip = 'NONE'
        lines = self.check_lines()
        self.assertTrue(any(text.startswith("Hand grip: no rotation") for _level, text in lines), lines)
        self.assertIn('FINISHED', bpy.ops.dzob.item_create())
        self.assertFalse(scene.get("dzob_item_grip"))
        script = os.path.join(self.root, self.mod, self.mod + "_scripts", "scripts", "4_World", self.mod + "_grips.c")
        if os.path.isfile(script):
            with open(script) as file:
                self.assertNotIn('"test_bottle_nogrip"', file.read())

    def test_anm_reader(self):
        """fit/dayz_anm.py (DMT's small .anm reader) reads the clips Show in Hand plays like DZOB's importer does."""

        if not self.vanilla:
            self.skipTest("no vanilla data")
        from DZObjectBuilder.fit import dayz_anm, library
        from DZObjectBuilder.ui import kind_item

        idle = dayz_anm.read_anm(library.resolve(kind_item.IDLE_CLIP))
        self.assertEqual((idle['fps'], idle['frames'], len(idle['tracks'])), (60, 431, 65))
        for track in idle['tracks'].values():
            for quaternion in track['rotations'].values():
                self.assertAlmostEqual(sum(x * x for x in quaternion), 1.0, places=5)
        with self.assertRaises(ValueError):
            path = os.path.join(self.temp, "broken.anm")
            with open(path, "wb") as file:
                file.write(b"\0" * 64)
            dayz_anm.read_anm(path)

    def test_no_project_root(self):
        scene = bpy.context.scene
        scene.dzob_project.source = crate("Crate_NoRoot")
        old = self.prefs.project_root
        self.prefs.project_root = ""
        try:
            # an operator that reports an error raises in a script
            with self.assertRaises(RuntimeError) as caught:
                bpy.ops.dzob.item_create()
            self.assertIn("project root", str(caught.exception))
        finally:
            self.prefs.project_root = old


def kind_item_grip_rows(settings):
    from DZObjectBuilder.ui import kind_item
    return kind_item.grip_items(settings, bpy.context)


if __name__ == "__main__":
    argv = [sys.argv[0]] + (sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    result = unittest.main(argv=argv, exit=False).result
    sys.exit(0 if result.wasSuccessful() else 1)
