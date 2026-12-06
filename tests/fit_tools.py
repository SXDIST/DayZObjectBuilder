"""
The general editing tools ported from DayZ Model Tools (ui/tool_dmt_extras.py, fit/rv_tools.py,
fit/validation.py, the animation part of utilities/configgen.py), end to end in Blender:

    blender -b -noaudio --factory-startup --python tests/fit_tools.py

A procedural building with a door (visual LODs, Geometry, View and Fire Geometry, Memory) and a
small crate are made in the scene. The test runs the door wizard, prepares the selections, assigns
selections in Object and Edit Mode, adds axes and LODs, keeps a material favorite and puts it on faces
and on the Fire Geometry, checks the whole model, writes model.cfg and config.cpp (parsed back with
the add-on's config parser) and batch exports both assets, one of them in a hidden collection, into a
uniquely named mod folder of the work drive. The P3Ds are imported back and their LOD types checked.
The mod folder is removed afterwards.

The work drive is DZOB_PROJECT_ROOT, else /mnt/sdt_work/P, else a temporary folder.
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


PREFS = enable_addon()

from DZObjectBuilder.utilities import data  # noqa: E402
from DZObjectBuilder.utilities import configgen  # noqa: E402
from DZObjectBuilder.io import config as cfg  # noqa: E402
from DZObjectBuilder.fit import rv_tools, validation  # noqa: E402


def work_root():
    for root in (os.environ.get("DZOB_PROJECT_ROOT", ""), "/mnt/sdt_work/P"):
        if root and os.path.isdir(root) and os.access(root, os.W_OK):
            return root, False
    return tempfile.mkdtemp(prefix="dzob_tools_root_"), True


def parse_config(path):
    tokens = cfg.wrap(cfg.tokenize_file(path), "root")
    return cfg.parse(tokens).root


def find_class(node, name):
    """Depth first search of a class by name in a parsed config."""

    for item in getattr(node, "classes", ()) or ():
        if item.name.lower() == name.lower() and not item.external:
            return item
        found = find_class(item, name)
        if found is not None:
            return found
    return None


def values_of(node):
    return {item.name: item.value.topy() for item in node.properties}


def box(name, size, location=(0.0, 0.0, 0.0), collection=None):
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=location)
    obj = bpy.context.object
    obj.name = name
    obj.data.name = name
    obj.scale = size
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if collection is not None:
        for owner in list(obj.users_collection):
            owner.objects.unlink(obj)
        collection.objects.link(obj)
    return obj


def mark(obj, lod, resolution=0):
    props = obj.a3ob_properties_object
    props.is_a3_lod = True
    props.lod = str(lod)
    props.resolution = resolution
    return obj


def lod_types(objects):
    return sorted(int(obj.a3ob_properties_object.lod) for obj in objects if obj.a3ob_properties_object.is_a3_lod)


class ToolsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        bpy.ops.wm.read_homefile(use_empty=True)
        cls.root, cls.temp_root = work_root()
        cls.mod = "DZOBToolsTest_%s" % uuid.uuid4().hex[:8]
        cls.mod_dir = os.path.join(cls.root, cls.mod)
        os.makedirs(cls.mod_dir)
        PREFS.project_root = cls.root

        scene = bpy.context.scene
        project = scene.dzob_project
        project.mod_name = cls.mod
        project.model_name = "tools_shed"
        project.asset_type = 'BUILDING'
        project.hidden_selections = "camo"

        # The building: walls with a door wing in front
        cls.house = bpy.data.collections.new("House")
        scene.collection.children.link(cls.house)
        cls.lod0 = mark(box("Shed LOD0", (4.0, 3.0, 2.5), (0, 0, 1.25), cls.house), data.LOD.VISUAL, 0)
        door = box("door wing", (1.0, 0.1, 2.0), (0, -1.6, 1.0), cls.house)
        with bpy.context.temp_override(active_object=cls.lod0, selected_editable_objects=[cls.lod0, door]):
            bpy.ops.object.join()
        cls.lod1 = mark(box("Shed LOD1", (4.0, 3.0, 2.5), (0, 0, 1.25), cls.house), data.LOD.VISUAL, 1)
        cls.geometry = mark(box("Shed Geometry", (4.0, 3.0, 2.5), (0, 0, 1.25), cls.house), data.LOD.GEOMETRY)
        cls.view = mark(box("Shed View", (4.0, 3.0, 2.5), (0, 0, 1.25), cls.house), data.LOD.VIEW_GEOMETRY)
        cls.fire = mark(box("Shed Fire", (4.0, 3.0, 2.5), (0, 0, 1.25), cls.house), data.LOD.FIRE_GEOMETRY)
        project.collection = cls.house

        # A second asset in a collection that is hidden in the viewport and excluded from the view layer
        cls.crate_collection = bpy.data.collections.new("Crate")
        scene.collection.children.link(cls.crate_collection)
        cls.crate0 = mark(box("Crate LOD0", (0.5, 0.5, 0.5), (6, 0, 0.25), cls.crate_collection), data.LOD.VISUAL, 0)
        cls.crate_geo = mark(box("Crate Geometry", (0.5, 0.5, 0.5), (6, 0, 0.25), cls.crate_collection), data.LOD.GEOMETRY)
        cls.crate_mem = mark(box("Crate Memory", (0.5, 0.5, 0.5), (6, 0, 0.25), cls.crate_collection), data.LOD.MEMORY)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.mod_dir, ignore_errors=True)
        if cls.temp_root:
            shutil.rmtree(cls.root, ignore_errors=True)

    def setUp(self):
        if bpy.context.object and bpy.context.object.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')

    def select(self, *objects):
        for obj in bpy.context.view_layer.objects:
            obj.select_set(False)
        for obj in objects:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = objects[0] if objects else None

    # ------------------------------------------------------------------ order matters: test_1..test_9

    def test_1_door_wizard_and_prepare(self):
        tools = bpy.context.scene.dzob_tools
        bpy.context.scene.cursor.location = (-0.5, -1.6, 1.0)
        self.assertEqual(bpy.ops.dzob.tools_door_wizard('EXEC_DEFAULT', door_name="door1", source="Doors1"), {'FINISHED'})
        self.assertEqual(len(tools.animations), 1)
        animation = tools.animations[0]
        self.assertEqual((animation.name, animation.selection, animation.source, animation.axis), ("Door1", "door1", "Doors1", "door1_axis"))

        # The axis was made in a new Memory LOD, vertical, around the cursor
        # The axis was made in a new Memory LOD of the model's collection
        memory = rv_tools.memory_lod(bpy.context)
        self.assertIsNotNone(memory)
        self.assertEqual([item.name for item in memory.users_collection], [self.house.name])
        self.assertEqual(validation.group_point_count(memory, "door1_axis"), 2)
        points = sorted((memory.matrix_world @ vertex.co).z for vertex in memory.data.vertices)
        self.assertAlmostEqual(points[0], 0.5, places=4)
        self.assertAlmostEqual(points[1], 1.5, places=4)

        # A second run does not duplicate
        bpy.ops.dzob.tools_door_wizard('EXEC_DEFAULT', door_name="door1", source="Doors1")
        self.assertEqual(len(tools.animations), 1)

        tools.ladders = 1
        self.assertEqual(bpy.ops.dzob.tools_prepare_selections(), {'FINISHED'})
        props = {item.name: item.value for item in self.geometry.a3ob_properties_object.properties}
        self.assertEqual(props.get("class"), "house")
        for obj in (self.lod0, self.lod1, self.geometry, self.view, self.fire):
            self.assertIsNotNone(obj.vertex_groups.get("door1"), obj.name)
        for obj in (self.view, self.fire):
            self.assertIsNotNone(obj.vertex_groups.get("Doors1"), obj.name)
        self.assertIsNotNone(self.lod0.vertex_groups.get("camo"))
        self.assertIsNotNone(memory.vertex_groups.get("door1_action"))
        self.assertIsNotNone(self.view.vertex_groups.get("ladder1"))
        self.assertIsNotNone(memory.vertex_groups.get("ladder1_top_front"))
        # The existing axis keeps its points
        self.assertEqual(validation.group_point_count(memory, "door1_axis"), 2)

        # Running it again changes nothing
        before = {obj.name: len(obj.vertex_groups) for obj in (self.lod0, self.geometry, memory)}
        bpy.ops.dzob.tools_prepare_selections()
        self.assertEqual(before, {obj.name: len(obj.vertex_groups) for obj in (self.lod0, self.geometry, memory)})

    def test_2_assign_selections(self):
        tools = bpy.context.scene.dzob_tools
        self.select(self.lod0)
        mesh = self.lod0.data
        door_vertices = [vertex.index for vertex in mesh.vertices if vertex.co.y < -1.5]
        for vertex in mesh.vertices:
            vertex.select = vertex.index in door_vertices
        tools.bulk_names = "door1, Doors1"
        self.assertEqual(bpy.ops.dzob.tools_assign_selections(), {'FINISHED'})
        for name in ("door1", "Doors1"):
            group = self.lod0.vertex_groups[name]
            members = [vertex.index for vertex in mesh.vertices if any(item.group == group.index for item in vertex.groups)]
            self.assertEqual(sorted(members), sorted(door_vertices), name)

        # Edit Mode works too
        self.select(self.geometry)
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_all(action='SELECT')
        tools.bulk_names = "door1"
        self.assertEqual(bpy.ops.dzob.tools_assign_selections(), {'FINISHED'})
        bpy.ops.object.mode_set(mode='OBJECT')
        group = self.geometry.vertex_groups["door1"]
        self.assertEqual(sum(1 for vertex in self.geometry.data.vertices if any(item.group == group.index for item in vertex.groups)), 8)

    def test_3_axis_and_lod(self):
        bpy.context.scene.cursor.location = (1.0, 2.0, 3.0)
        self.assertEqual(bpy.ops.dzob.tools_add_axis(axis_name="hatch_axis", direction='X', length=2.0), {'FINISHED'})
        memory = rv_tools.memory_lod(bpy.context)
        self.assertEqual(validation.group_point_count(memory, "hatch_axis"), 2)
        xs = sorted(round((memory.matrix_world @ vertex.co).x, 4) for vertex in memory.data.vertices
                    if any(item.group == memory.vertex_groups["hatch_axis"].index for item in vertex.groups))
        self.assertEqual(xs, [0.0, 2.0])
        # Existing points kept their selections
        self.assertEqual(validation.group_point_count(memory, "door1_axis"), 2)

        count = len(bpy.data.objects)
        self.assertEqual(bpy.ops.dzob.tools_add_lod(lod_type=str(data.LOD.SHADOW), resolution=10), {'FINISHED'})
        self.assertEqual(len(bpy.data.objects), count + 1)
        shadow = bpy.context.object
        self.assertEqual((int(shadow.a3ob_properties_object.lod), shadow.a3ob_properties_object.resolution), (data.LOD.SHADOW, 10))
        bpy.data.objects.remove(shadow)

    def test_4_favorites(self):
        tools = bpy.context.scene.dzob_tools
        material = bpy.data.materials.new("planks")
        material.a3ob_properties_material.texture_path = "dz\\structures\\data\\planks_co.paa"
        material.a3ob_properties_material.material_path = "dz\\structures\\data\\planks.rvmat"
        self.lod0.data.materials.append(material)
        self.select(self.lod0)
        self.lod0.active_material_index = 0
        self.assertEqual(bpy.ops.dzob.tools_favorite_add(), {'FINISHED'})
        self.assertEqual(bpy.ops.dzob.tools_favorite_add(), {'FINISHED'})  # same paths: updated, not added
        self.assertEqual(len(tools.favorites), 1)

        penetration = tools.favorites.add()
        penetration.name = "wood_penetration"
        penetration.rvmat = "dz\\data\\data\\penetration\\wood.rvmat"
        tools.favorites_index = 1

        # Selected faces of LOD1 (which has a material of its own on every face)
        self.lod1.data.materials.append(material)
        self.select(self.lod1)
        for polygon in self.lod1.data.polygons:
            polygon.select = polygon.index < 2
        self.assertEqual(bpy.ops.dzob.tools_favorite_apply(whole_object=False), {'FINISHED'})
        used = [self.lod1.data.materials[polygon.material_index] for polygon in self.lod1.data.polygons]
        self.assertEqual(sum(1 for item in used if item and item.a3ob_properties_material.material_path.endswith("wood.rvmat")), 2)

        # Fire Geometry from anywhere: all Fire Geometry LODs of the model
        self.select(self.lod0)
        self.assertEqual(bpy.ops.dzob.tools_favorite_fire(), {'FINISHED'})
        fire_materials = {self.fire.data.materials[polygon.material_index].name for polygon in self.fire.data.polygons}
        self.assertEqual(len(fire_materials), 1)
        self.assertEqual(self.fire.data.materials[0].a3ob_properties_material.material_path, penetration.rvmat)
        # The same material is reused, not duplicated
        matching = [item for item in bpy.data.materials if item.a3ob_properties_material.material_path == penetration.rvmat]
        self.assertEqual(len(matching), 1)

    def test_5_check_model(self):
        tools = bpy.context.scene.dzob_tools
        tools.check_profile = 'AUTO'
        self.assertEqual(bpy.ops.dzob.tools_check_model(), {'FINISHED'})
        lines = [(line.level, line.text) for line in tools.check_lines]
        if os.environ.get("DZOB_TEST_VERBOSE"):
            for line in lines:
                print("CHECK", *line)
        texts = {text: level for level, text in lines}
        self.assertEqual(texts.get("Axis door1_axis has exactly 2 points (found 2)"), 'OK', lines)
        self.assertEqual(texts.get("Geometry has the named property class=house"), 'OK', lines)
        self.assertEqual(texts.get("View Geometry: selection Doors1"), 'OK', lines)
        self.assertEqual(texts.get("Geometry: selection door1"), 'OK', lines)
        # The ladder points exist but are empty selections: present is all the rule asks
        self.assertEqual(texts.get("Memory: ladder1_con_dir"), 'OK', lines)

        # A broken axis is reported
        memory = rv_tools.memory_lod(bpy.context)
        tools.animations[0].axis = "missing_axis"
        bpy.ops.dzob.tools_check_model()
        texts = {line.text: line.level for line in tools.check_lines}
        self.assertEqual(texts.get("Axis missing_axis has exactly 2 points (found 0)"), 'ERROR')
        tools.animations[0].axis = "door1_axis"

        # The weapon rules on the same model miss the weapon points
        tools.check_profile = 'WEAPON'
        bpy.ops.dzob.tools_check_model()
        self.assertTrue(any(line.text.startswith("Weapon Memory: usti hlavne") and line.level == 'WARNING' for line in tools.check_lines))
        tools.check_profile = 'AUTO'

        # DMT's entry point still answers
        report = validation.validate_model(bpy.context.scene)
        self.assertTrue(any(line.startswith("OK: Resolution LOD exists") for line in report), report)
        self.assertIsNotNone(memory)

    def test_6_configs(self):
        tools = bpy.context.scene.dzob_tools
        hatch = tools.animations.add()
        hatch.name = "Hatch"
        hatch.anim_type = 'translation'
        hatch.selection = "hatch"
        hatch.source = "hatch"
        hatch.axis = "hatch_axis"
        light = tools.animations.add()
        light.name = "Light"
        light.anim_type = 'hide'
        light.selection = "light"
        light.source = "hit"
        tools.sections = "glass"
        tools.door_sound = 'BIG_METAL'

        model_cfg = os.path.join(self.mod_dir, "model.cfg")
        config_cpp = os.path.join(self.mod_dir, "config.cpp")
        self.assertEqual(bpy.ops.dzob.tools_write_model_cfg(filepath=model_cfg), {'FINISHED'})
        self.assertEqual(bpy.ops.dzob.tools_write_config_cpp(filepath=config_cpp), {'FINISHED'})

        mcfg = parse_config(model_cfg)
        skeleton = find_class(mcfg, "tools_shed_skeleton")
        self.assertIsNotNone(skeleton)
        model = find_class(mcfg, "tools_shed")
        self.assertIsNotNone(model)
        door = find_class(model, "Door1")
        values = values_of(door)
        self.assertEqual(values["type"], "rotation")
        self.assertEqual(values["axis"], "door1_axis")
        self.assertAlmostEqual(values["angle1"], 1.5708, places=3)
        self.assertIsNotNone(find_class(model, "Hatch"))
        self.assertIsNotNone(find_class(model, "Light"))
        with open(model_cfg) as file:
            text = file.read()
        for section in ('"camo"', '"glass"', '"door1"'):
            self.assertIn(section, text)

        cpp = parse_config(config_cpp)
        doors = find_class(cpp, "Doors")
        self.assertIsNotNone(doors)
        door = find_class(doors, "Doors1")
        values = values_of(door)
        self.assertEqual(values["soundPos"], "door1_action")
        self.assertEqual(values["soundOpen"], "doorMetalTwinBigOpen")
        self.assertIsNotNone(find_class(cpp, "DamageZones"))
        self.assertIsNotNone(find_class(cpp, "Land_tools_shed"))

        # The pipeline export writes the same animations: they come through AssetSpec.from_project
        spec = configgen.AssetSpec.from_project(bpy.context.scene.dzob_project)
        self.assertEqual([item["name"] for item in spec.animations], ["Door1", "Hatch", "Light"])
        self.assertEqual(spec.hidden_textures, [])

        tools.animations.remove(2)
        tools.animations.remove(1)

    def test_7_asset_collections(self):
        tools = bpy.context.scene.dzob_tools
        house_lods = [obj for obj in self.house.objects if obj.a3ob_properties_object.is_a3_lod]
        self.select(*house_lods)
        self.assertEqual(bpy.ops.dzob.tools_asset_new('EXEC_DEFAULT', name="tools_shed"), {'FINISHED'})
        shed = tools.active_asset
        self.assertTrue(shed.dzob_asset.is_asset)
        self.assertEqual(len(rv_tools.collection_lods(shed)), len(house_lods))
        # The LODs keep their own collection
        self.assertIn(self.house.name, [item.name for item in self.lod0.users_collection])
        shed.dzob_asset.subfolder = self.mod + "\\buildings"

        crate_lods = list(self.crate_collection.objects)
        self.select(*crate_lods[:1])
        bpy.ops.dzob.tools_asset_new('EXEC_DEFAULT', name="tools_crate")
        crate = tools.active_asset
        self.assertEqual(bpy.data.collections[tools.collection_index], crate)
        self.select(*crate_lods[1:])
        self.assertEqual(bpy.ops.dzob.tools_asset_add(), {'FINISHED'})
        self.assertEqual(len(rv_tools.collection_lods(crate)), 3)
        crate.dzob_asset.subfolder = self.mod + "\\items"
        crate.dzob_asset.filename = "crate_custom.p3d"

        # Hide the crate entirely: excluded from the view layer
        for child in (shed, crate, self.house, self.crate_collection):
            layer = bpy.context.view_layer.layer_collection.children.get(child.name)
            if layer is not None and child in (crate, self.crate_collection):
                layer.exclude = True

        tools.batch_directory = ""  # the project root
        tools.batch_overwrite = False
        self.assertEqual(bpy.ops.dzob.tools_batch_export(), {'FINISHED'})
        results = {item.asset_name: item for item in tools.batch_results}
        self.assertEqual(results["tools_shed"].status, 'DONE', results["tools_shed"].detail)
        self.assertEqual(results["tools_crate"].status, 'DONE', results["tools_crate"].detail)
        shed_path = os.path.join(self.mod_dir, "buildings", "tools_shed.p3d")
        crate_path = os.path.join(self.mod_dir, "items", "crate_custom.p3d")
        self.assertEqual(os.path.normpath(results["tools_shed"].filepath), os.path.normpath(shed_path))
        self.assertTrue(os.path.isfile(shed_path))
        self.assertTrue(os.path.isfile(crate_path))
        self.assertEqual(results["tools_shed"].lod_count, 6)
        log = os.path.join(self.root, "dzob_batch_export.log")
        self.assertTrue(os.path.isfile(log))
        with open(log) as file:
            self.assertIn("tools_crate", file.read())
        os.remove(log)

        # Read back
        for path, expected in ((shed_path, [data.LOD.VISUAL, data.LOD.VISUAL, data.LOD.GEOMETRY, data.LOD.MEMORY, data.LOD.VIEW_GEOMETRY, data.LOD.FIRE_GEOMETRY]),
                               (crate_path, [data.LOD.VISUAL, data.LOD.GEOMETRY, data.LOD.MEMORY])):
            before = set(bpy.data.objects)
            self.assertEqual(bpy.ops.dzob.import_p3d(filepath=path), {'FINISHED'})
            imported = [obj for obj in bpy.data.objects if obj not in before]
            self.assertEqual(lod_types(imported), sorted(expected), path)
            if path == shed_path:
                memory = next(obj for obj in imported if int(obj.a3ob_properties_object.lod) == data.LOD.MEMORY)
                self.assertEqual(validation.group_point_count(memory, "door1_axis"), 2)
                geometry = next(obj for obj in imported if int(obj.a3ob_properties_object.lod) == data.LOD.GEOMETRY)
                self.assertEqual({item.name: item.value for item in geometry.a3ob_properties_object.properties}.get("class"), "house")
            for obj in imported:
                bpy.data.objects.remove(obj)

        # Second run without overwriting: both skipped
        bpy.ops.dzob.tools_batch_export()
        self.assertEqual({item.status for item in tools.batch_results}, {'SKIPPED'})
        os.remove(os.path.join(self.root, "dzob_batch_export.log"))

        # Weapon rules: the crate lacks View and Fire Geometry
        tools.batch_overwrite = True
        tools.batch_log_filename = ""
        crate.dzob_asset.weapon = True
        bpy.ops.dzob.tools_batch_export()
        results = {item.asset_name: item for item in tools.batch_results}
        self.assertEqual(results["tools_crate"].status, 'ERROR')
        self.assertIn("View Geometry", results["tools_crate"].detail)
        self.assertEqual(results["tools_shed"].status, 'DONE')
        crate.dzob_asset.weapon = False

        # A subfolder escaping the output folder is refused
        crate.dzob_asset.subfolder = "..\\outside"
        bpy.ops.dzob.tools_batch_export()
        results = {item.asset_name: item for item in tools.batch_results}
        self.assertEqual(results["tools_crate"].status, 'ERROR')

        tools.collection_index = list(bpy.data.collections).index(crate)  # what clicking the list does
        self.assertEqual(bpy.ops.dzob.tools_asset_remove(), {'FINISHED'})
        self.assertFalse(crate.dzob_asset.is_asset)

    def test_8_panels_draw(self):
        """Every panel of the module draws without errors in the states the test left behind."""

        from DZObjectBuilder.ui import tool_dmt_extras as module

        class Layout():
            def __getattr__(self, name):
                def call(*args, **kwargs):
                    if name in ("prop", "prop_search", "template_list", "label", "separator", "prop_enum"):
                        if name == "prop":
                            owner, prop = args[0], args[1]
                            assert hasattr(owner, prop), "%s has no %s" % (owner, prop)
                        return None
                    if name == "operator":
                        idname = args[0]
                        group, op = idname.split(".")
                        assert hasattr(getattr(bpy.ops, group), op), idname
                        return type("Props", (), {})()
                    return Layout()
                return call

        class Panel():
            layout = Layout()

        for cls in module.classes:
            if issubclass(cls, bpy.types.Panel):
                panel = Panel()
                cls.draw(panel, bpy.context)


def main():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ToolsTest)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print("fit_tools: %d run, %d failures, %d errors" % (result.testsRun, len(result.failures), len(result.errors)))
    sys.exit(0 if result.wasSuccessful() else 1)


if __name__ == "__main__":
    main()
