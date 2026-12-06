"""
End to end test of the Building kind of the DayZ tab, on a procedurally built house:

    blender -b -noaudio --factory-startup --python tests/fit_buildings.py

The house (floor, four walls with a door opening and a window, a door leaf named "Door_01", a glass
pane, a staircase to an upper floor) stands next to a small shed, both "imported" together, as a
downloaded file with two buildings would be. The test checks the model (doors, glass, the second
building left out), creates the building into a uniquely named mod under the project root
(/mnt/sdt_work/P, or DZOB_PROJECT_ROOT, else a temporary folder), and reads everything back: the P3D
with the add-on's importer and the fit reader (LOD types, door selections, Memory axes, Roadway ramp),
config.cpp and model.cfg with the add-on's config parser. The door marking by hand is tested on a
second run with the door renamed so nothing finds it by name.
"""


import os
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


def box(name, lo, hi, material=None):
    """A closed box object from lo to hi (Blender axes)."""

    x0, y0, z0 = lo
    x1, y1, z1 = hi
    verts = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    faces = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (4, 7, 3, 0)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    if material is not None:
        mesh.materials.append(material)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def join(name, objects):
    with bpy.context.temp_override(active_object=objects[0], selected_editable_objects=objects, selected_objects=objects):
        bpy.ops.object.join()
    objects[0].name = name
    return objects[0]


def material(name, color):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = color
    return mat


def make_house(door_name="Door_01"):
    """House 6 x 8 m, 2 floors. Returns (main object, all objects)."""

    plaster = material("Plaster_Wall", (0.8, 0.8, 0.7, 1))
    wood = material("Wood_Floor", (0.5, 0.3, 0.1, 1))
    glass = material("Window_Glass", (0.6, 0.8, 1.0, 0.3))
    door_mat = material("DoorPaint", (0.4, 0.2, 0.1, 1))

    t = 0.2
    walls = [
        box("w_back", (-3, 4 - t, 0), (3, 4, 5.6), plaster),
        box("w_left", (-3, -4, 0), (-3 + t, 4, 5.6), plaster),
        box("w_right", (3 - t, -4, 0), (3, 4, 5.6), plaster),
        # front wall with a door opening (x -0.5..0.5, up to 2.1 m) and a window (x 1.2..2.2, z 1..2)
        box("w_front_a", (-3, -4, 0), (-0.5, -4 + t, 5.6), plaster),
        box("w_front_b", (0.5, -4, 0), (1.2, -4 + t, 5.6), plaster),
        box("w_front_c", (2.2, -4, 0), (3, -4 + t, 5.6), plaster),
        box("w_front_d", (-0.5, -4, 2.1), (0.5, -4 + t, 5.6), plaster),
        box("w_front_e", (1.2, -4, 0), (2.2, -4 + t, 1.0), plaster),
        box("w_front_f", (1.2, -4, 2.0), (2.2, -4 + t, 5.6), plaster),
    ]
    house = join("House_Walls", walls)
    floor = box("Floor", (-3, -4, -0.2), (3, 4, 0.0), wood)
    upper = box("Upper_Floor", (-3, 1.0, 2.8), (3, 4, 3.0), wood)
    steps = []
    for index in range(14):
        z = 0.2 * (index + 1)
        steps.append(box("step_%d" % index, (1.5, -2.6 + index * 0.25, 0), (2.7, -2.35 + index * 0.25, z), wood))
    stairs = join("Stairs", steps)
    door = box(door_name, (-0.45, -4 + 0.07, 0.02), (0.45, -4 + 0.13, 2.05), door_mat)
    pane = box("Window_Pane", (1.2, -4 + 0.09, 1.0), (2.2, -4 + 0.11, 2.0), glass)
    # a second building in the same file, well apart
    shed = box("Shed", (20, 0, 0), (23, 3, 2.5), plaster)
    objects = [house, floor, upper, stairs, door, pane, shed]
    for obj in objects:
        obj["dayz_clothing_import_batch"] = "fit_buildings_test"
    return house, objects


class BuildingKindTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        cls.prefs = enable_addon()
        cls.temp = tempfile.mkdtemp(prefix="dzob_buildings_test_")
        cls.root = project_root() or os.path.join(cls.temp, "P")
        os.makedirs(cls.root, exist_ok=True)
        cls.prefs.project_root = cls.root
        cls.mod = "DZOBTestBld_" + uuid.uuid4().hex[:8]

    @classmethod
    def tearDownClass(cls):
        if not os.environ.get("DZOB_KEEP_TEST_OUTPUT"):
            shutil.rmtree(os.path.join(cls.root, cls.mod), ignore_errors=True)
            shutil.rmtree(cls.temp, ignore_errors=True)

    def setUp(self):
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj)
        for collection in list(bpy.data.collections):
            bpy.data.collections.remove(collection)
        project = bpy.context.scene.dzob_project
        project.kind = 'BUILDING'
        project.mod_name = self.mod
        project.convert_paa = False
        project.class_name = ""
        project.display_name = ""

    def parse(self, path):
        from DZObjectBuilder.io import config
        tokens = config.wrap(config.tokenize_file(path), "root")
        return config.parse(tokens)

    def test_create_building(self):
        from DZObjectBuilder.fit import p3d as P

        scene = bpy.context.scene
        project = scene.dzob_project
        house, _objects = make_house()
        project.source = house
        project.model_name = "test_house"
        project.display_name = "Test House"

        # 3. Check: what was found, colored on the model
        self.assertIn('FINISHED', bpy.ops.dzob.fit_check())
        lines = [(line.level, line.text) for line in project.check_lines]
        print("\nCheck:\n  " + "\n  ".join("%s %s" % line for line in lines))
        self.assertFalse([text for level, text in lines if level == 'ERROR'])
        self.assertTrue(any(text.startswith("Doors: 1") for _level, text in lines), lines)
        self.assertTrue(any(text.startswith("Glass:") for _level, text in lines), lines)
        self.assertTrue(any("2 buildings" in text for _level, text in lines), lines)
        settings = scene.dzob_building
        self.assertEqual(settings.doors, 1)
        self.assertEqual(settings.buildings_in_file, 2)
        preview = bpy.data.collections.get("DZOB Check")
        self.assertIsNotNone(preview)
        self.assertTrue(any(obj.name.startswith("Check: door") for obj in preview.objects))

        # 4. Create
        self.assertIn('FINISHED', bpy.ops.dzob.building_create())
        print("Create:", project.last_message)
        self.assertIsNone(bpy.data.collections.get("DZOB Check"))
        folder = os.path.join(self.root, self.mod, "test_house")
        path = os.path.join(folder, "test_house.p3d")
        for name in ("test_house.p3d", "config.cpp", "model.cfg"):
            self.assertTrue(os.path.isfile(os.path.join(folder, name)), name)
        self.assertEqual(scene.get("dzob_last_p3d_BUILDING"), path)

        # The P3D, with DMT's reader
        model = P.read_p3d(path)
        lods = {P.lod_type(lod.resolution): lod for lod in model.lods}
        for wanted in ('RESOLUTION', 'GEOMETRY', 'VIEW_GEOMETRY', 'FIRE_GEOMETRY', 'ROADWAY', 'MEMORY'):
            self.assertIn(wanted, lods)
        selections = lambda lod: {s.name.lower() for s in lod.selections}
        self.assertIn("doors1", selections(lods['RESOLUTION']))
        self.assertIn("doors1", selections(lods['GEOMETRY']))
        self.assertIn("doors1", selections(lods['FIRE_GEOMETRY']))
        self.assertTrue({"doors1_axis", "doors1_action", "doors1"} <= selections(lods['MEMORY']))
        self.assertTrue(any(name.startswith("component") for name in selections(lods['GEOMETRY'])))
        geometry_props = dict((key.lower(), value) for key, value in lods['GEOMETRY'].properties)
        self.assertEqual(geometry_props.get("class"), "house")
        self.assertAlmostEqual(sum(lods['GEOMETRY'].mass), 50000.0, delta=1.0)
        fire = {face.material.lower() for face in lods['FIRE_GEOMETRY'].faces}
        self.assertIn("dz\\data\\data\\penetration\\glass_house.rvmat", fire)
        self.assertIn("dz\\data\\data\\penetration\\wood.rvmat", fire)
        road = {face.texture.lower() for face in lods['ROADWAY'].faces}
        self.assertIn("dz\\surfaces\\data\\roadway\\concrete_stairs_int.paa", road, road)  # the staircase became a ramp
        self.assertTrue(any("wood_parquet" in texture for texture in road), road)
        # the upper floor is walkable: Roadway faces at about 3 m
        heights = {round(lods['ROADWAY'].points[index][1], 1) for face in lods['ROADWAY'].faces for index in face.vertices}
        self.assertTrue(any(2.8 <= h <= 3.2 for h in heights), heights)
        # the shed (the second building in the file) is not in the model: the house is 6 m wide, centred
        xs = [point[0] for point in lods['RESOLUTION'].points]
        self.assertAlmostEqual(max(xs) - min(xs), 6.0, places=3)  # and the walls stay along the axes
        self.assertAlmostEqual(min(point[1] for point in lods['RESOLUTION'].points), 0.0, places=3)

        # The configs, with the add-on's config parser
        cfg = self.parse(os.path.join(folder, "config.cpp"))
        house_class = cfg.get_class("root/CfgVehicles/Land_test_house")
        self.assertIsNotNone(house_class)
        self.assertIsNotNone(cfg.get_class("root/CfgVehicles/Land_test_house/Doors/Doors1"))
        self.assertIsNotNone(cfg.get_class("root/CfgPatches/test_house"))
        with open(os.path.join(folder, "config.cpp")) as file:
            text = file.read()
        self.assertIn('model = "\\%s\\test_house\\test_house.p3d";' % self.mod, text)
        self.assertIn('displayName = "Test House";', text)
        mcfg = self.parse(os.path.join(folder, "model.cfg"))
        self.assertIsNotNone(mcfg.get_class("root/CfgModels/test_house/Animations/Doors1"))
        self.assertIsNotNone(mcfg.get_class("root/CfgSkeletons/test_house_skeleton"))

        # The add-on's own importer reads it back
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj)
        self.assertIn('FINISHED', bpy.ops.dzob.import_p3d(filepath=path))
        reread = [obj for obj in scene.objects if obj.type == 'MESH' and obj.a3ob_properties_object.is_a3_lod]
        self.assertGreaterEqual(len(reread), 6)

    def test_door_marked_by_hand(self):
        from DZObjectBuilder.fit import p3d as P

        scene = bpy.context.scene
        project = scene.dzob_project
        house, objects = make_house(door_name="Panel_A")
        project.source = house
        project.model_name = "test_house_marked"
        door = next(obj for obj in objects if obj.name == "Panel_A")

        # The panel has a door shape: the shape search alone finds it
        self.assertIn('FINISHED', bpy.ops.dzob.fit_check())
        self.assertEqual(scene.dzob_building.doors, 1)
        self.assertFalse(scene.dzob_building.doors_marked)

        # "Not a door" on it: no door at all
        bpy.ops.object.select_all(action='DESELECT')
        door.select_set(True)
        bpy.context.view_layer.objects.active = door
        self.assertIn('FINISHED', bpy.ops.dzob.building_mark_door(value=-1))
        self.assertIn('FINISHED', bpy.ops.dzob.fit_check())
        self.assertEqual(scene.dzob_building.doors, 0)

        # Marked as a door (faces in Edit Mode): found by the mark
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_all(action='SELECT')
        self.assertIn('FINISHED', bpy.ops.dzob.building_mark_door(value=1))
        bpy.ops.object.mode_set(mode='OBJECT')
        # the face marks win over the "not a door" mark of the object
        self.assertIn('FINISHED', bpy.ops.dzob.fit_check())
        self.assertEqual(scene.dzob_building.doors, 1)
        self.assertTrue(scene.dzob_building.doors_marked)

        self.assertIn('FINISHED', bpy.ops.dzob.building_create())
        path = os.path.join(self.root, self.mod, "test_house_marked", "test_house_marked.p3d")
        model = P.read_p3d(path)
        memory = next(lod for lod in model.lods if P.lod_type(lod.resolution) == 'MEMORY')
        self.assertIn("doors1_axis", {s.name for s in memory.selections})

    def test_rotated_building_is_squared(self):
        import math
        from mathutils import Matrix

        scene = bpy.context.scene
        house, objects = make_house()
        turn = Matrix.Rotation(math.radians(30), 4, 'Z')
        for obj in objects:
            obj.matrix_world = turn @ obj.matrix_world
        scene.dzob_project.source = house
        self.assertIn('FINISHED', bpy.ops.dzob.fit_check())
        size = sorted((scene.dzob_building.size[0], scene.dzob_building.size[2]))
        self.assertAlmostEqual(size[0], 6.0, places=1)
        self.assertAlmostEqual(size[1], 8.0, places=1)

    def test_nothing_selected_to_mark(self):
        bpy.ops.object.select_all(action='DESELECT')
        self.assertIn('CANCELLED', bpy.ops.dzob.building_mark_door(value=1))


if __name__ == "__main__":
    argv = [sys.argv[0]] + (sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    result = unittest.main(argv=argv, exit=False).result
    sys.exit(0 if result.wasSuccessful() else 1)
