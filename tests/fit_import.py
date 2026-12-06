"""
Test of the shared model importer of the DayZ tab (fit/model_import.py, fit/fbx_compat.py, fit/import_xps.py):

    blender -b -noaudio --factory-startup --python tests/fit_import.py

Every file is made by the test itself, nothing is downloaded:

- ASCII FBX 7.4: a skinned model is exported with Blender's FBX exporter and the binary file is written
  out again as ASCII FBX (the same node tree, in the text syntax of Autodesk's ASCII files). Importing it
  must give back the same mesh, skeleton and weights as importing the binary file.
- ASCII FBX 6.1: written by hand (Model/Properties60/Connect syntax, a skin with two clusters, a material).
- XNALara .mesh.ascii, with a texture beside it, and as the fallback for an FBX nothing opens.
- A ZIP archive with the ASCII FBX in a "source" folder.
- The dzob.fit_import operator on one of them (sets the source model and the model name).
"""


import os
import sys
import shutil
import zipfile
import tempfile
import unittest

import bpy
import addon_utils


REPO_ROOT = os.getcwd()


def enable_addon():
    sys.path.insert(0, REPO_ROOT)
    addon_utils.enable("DZObjectBuilder", default_set=True, persistent=False)
    return bpy.context.preferences.addons["DZObjectBuilder"].preferences


def clear_scene():
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)
    for mesh in list(bpy.data.meshes):
        bpy.data.meshes.remove(mesh)
    for arm in list(bpy.data.armatures):
        bpy.data.armatures.remove(arm)
    for mat in list(bpy.data.materials):
        bpy.data.materials.remove(mat)
    for image in list(bpy.data.images):
        bpy.data.images.remove(image)


# ------------------------------------------------------------------------------------- source scene

def skinned_column():
    """A 2 m column (subdivided box) skinned to a two bone armature, with a blend between the bones."""

    import bmesh
    from mathutils import Matrix

    data = bpy.data.armatures.new("Rig")
    arm = bpy.data.objects.new("Rig", data)
    bpy.context.scene.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode='EDIT')
    root = data.edit_bones.new("Bone_Root")
    root.head, root.tail = (0, 0, 0), (0, 0, 1)
    tip = data.edit_bones.new("Bone_Tip")
    tip.head, tip.tail = (0, 0, 1), (0, 0, 2)
    tip.parent = root
    bpy.ops.object.mode_set(mode='OBJECT')

    mesh = bpy.data.meshes.new("Column")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((0, 0, 1)) @ Matrix.Diagonal((0.4, 0.3, 2.0, 1.0)))
    bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=3, use_grid_fill=True)
    bm.to_mesh(mesh)
    bm.free()
    mesh.materials.append(bpy.data.materials.new("Stone"))
    obj = bpy.data.objects.new("Column", mesh)
    bpy.context.scene.collection.objects.link(obj)
    g_root = obj.vertex_groups.new(name="Bone_Root")
    g_tip = obj.vertex_groups.new(name="Bone_Tip")
    for vertex in mesh.vertices:
        t = min(1.0, max(0.0, (vertex.co.z - 0.5) / 1.0))
        if t < 1.0:
            g_root.add([vertex.index], 1.0 - t, 'REPLACE')
        if t > 0.0:
            g_tip.add([vertex.index], t, 'REPLACE')
    obj.parent = arm
    obj.modifiers.new("Armature", 'ARMATURE').object = arm
    return arm, obj


def snapshot(objects):
    """What an import has to give back: vertex count, bounds, bones, weight sums per group."""

    from mathutils import Vector

    meshes = [obj for obj in objects if obj.type == 'MESH']
    arms = [obj for obj in objects if obj.type == 'ARMATURE']
    points = [obj.matrix_world @ v.co for obj in meshes for v in obj.data.vertices]
    lo = Vector([min(p[i] for p in points) for i in range(3)])
    hi = Vector([max(p[i] for p in points) for i in range(3)])
    weights = {}
    for obj in meshes:
        names = {group.index: group.name for group in obj.vertex_groups}
        for vertex in obj.data.vertices:
            for entry in vertex.groups:
                weights[names[entry.group]] = weights.get(names[entry.group], 0.0) + entry.weight
    return {
        'vertices': sum(len(obj.data.vertices) for obj in meshes),
        'faces': sum(len(obj.data.polygons) for obj in meshes),
        'size': hi - lo,
        'bones': sorted(bone.name for arm in arms for bone in arm.data.bones),
        'weights': weights,
        'materials': sorted(slot.name for obj in meshes for slot in obj.data.materials if slot),
    }


# ------------------------------------------------------------------------------------- ASCII FBX 7.4

def _ascii_string(value):
    if b"\x00\x01" in value:
        name, cls = value.split(b"\x00\x01", 1)
        value = cls + b"::" + name
    return '"%s"' % value.decode("utf8", "replace").replace('"', "&quot;").replace("\n", "&lf;").replace("\r", "&cr;")


def _ascii_number(value):
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, float):
        return repr(value)
    return str(int(value))


def _ascii_props(elem):
    import base64

    out = []
    arrays = []
    for value, code in zip(elem.props, elem.props_type):
        code = bytes((code,))
        if code in b"fdilb":
            arrays.append([_ascii_number(float(x) if code in b"fd" else int(x)) for x in value])
        elif code == b"S":
            out.append(_ascii_string(value))
        elif code == b"R":
            out.append('"%s"' % base64.b64encode(bytes(value)).decode("ascii"))
        elif code == b"C":
            out.append("T" if value else "F")
        else:
            out.append(_ascii_number(value))
    return out, arrays


def _ascii_elem(elem, depth, lines):
    pad = "\t" * depth
    key = elem.id.decode("ascii")
    props, arrays = _ascii_props(elem)
    if arrays:
        values = arrays[0]
        lines.append("%s%s: *%d {" % (pad, key, len(values)))
        lines.append("%s\ta: %s" % (pad, ",".join(values)))
        lines.append("%s}" % pad)
        return
    text = "%s%s: %s" % (pad, key, ", ".join(props))
    if elem.elems or not props:
        lines.append(text.rstrip() + " {")
        for kid in elem.elems:
            _ascii_elem(kid, depth + 1, lines)
        lines.append("%s}" % pad)
    else:
        lines.append(text)


def binary_to_ascii(src, dst):
    """Writes a binary FBX 7.x as ASCII FBX (same tree) with Blender's own FBX parser."""

    from io_scene_fbx import parse_fbx

    root, version = parse_fbx.parse(src)
    lines = ["; FBX %d.%d.0 project file" % (version // 1000, version % 1000 // 100),
             "; Written by the DayZ Object Builder test suite", ""]
    for elem in root.elems:
        _ascii_elem(elem, 0, lines)
    with open(dst, "w", encoding="utf8", newline="\n") as file:
        file.write("\n".join(lines) + "\n")
    return version


# ------------------------------------------------------------------------------------- ASCII FBX 6.1

def fbx6_cube():
    """A 1 x 1 x 2 m box (8 points) on two bones, with a material, in FBX 6.1 ASCII (centimetres, Y up)."""

    # FBX 6 files from 3ds Max / XNALara exports: Y up, centimetres
    x, y, z = 50.0, 200.0, 50.0
    points = [(-x, 0, z), (x, 0, z), (x, y, z), (-x, y, z), (-x, 0, -z), (x, 0, -z), (x, y, -z), (-x, y, -z)]
    quads = [(0, 1, 2, 3), (5, 4, 7, 6), (4, 0, 3, 7), (1, 5, 6, 2), (3, 2, 6, 7), (4, 5, 1, 0)]
    pvi = []
    for quad in quads:
        pvi += list(quad[:3]) + [-quad[3] - 1]
    root = [0, 1, 4, 5]
    tip = [2, 3, 6, 7]
    identity = ",".join(["1", "0", "0", "0", "0", "1", "0", "0", "0", "0", "1", "0", "0", "0", "0", "1"])
    tip_link = ",".join(["1", "0", "0", "0", "0", "1", "0", "0", "0", "0", "1", "0", "0", "100", "0", "1"])

    def flat(values):
        return ",".join(_ascii_number(float(v)) for v in values)

    def lcl(t=(0, 0, 0)):
        return ('\t\tProperties60:  {\n'
                '\t\t\tProperty: "Lcl Translation", "Lcl Translation", "A",%s\n'
                '\t\t\tProperty: "Lcl Rotation", "Lcl Rotation", "A",0,0,0\n'
                '\t\t\tProperty: "Lcl Scaling", "Lcl Scaling", "A",1,1,1\n'
                '\t\t}\n' % flat(t))

    return f'''; FBX 6.1.0 project file
; Written by hand for the DayZ Object Builder test suite
FBXHeaderExtension:  {{
	FBXHeaderVersion: 1003
	FBXVersion: 6100
	Creator: "DZOB tests"
}}
Definitions:  {{
	Version: 100
	Count: 6
}}
Objects:  {{
	Model: "Model::Bone_Root", "Limb" {{
		Version: 232
{lcl()}		MultiLayer: 0
		Shading: Y
		Culling: "CullingOff"
		TypeFlags: "Skeleton"
	}}
	Model: "Model::Bone_Tip", "Limb" {{
		Version: 232
{lcl((0, 100, 0))}		MultiLayer: 0
		Shading: Y
		Culling: "CullingOff"
		TypeFlags: "Skeleton"
	}}
	Model: "Model::Box6", "Mesh" {{
		Version: 232
{lcl()}		MultiLayer: 0
		Shading: Y
		Culling: "CullingOff"
		Vertices: {flat(c for p in points for c in p)}
		PolygonVertexIndex: {",".join(str(i) for i in pvi)}
		GeometryVersion: 124
		LayerElementMaterial: 0 {{
			Version: 101
			Name: ""
			MappingInformationType: "AllSame"
			ReferenceInformationType: "IndexToDirect"
			Materials: 0
		}}
		Layer: 0 {{
			Version: 100
			LayerElement:  {{
				Type: "LayerElementMaterial"
				TypedIndex: 0
			}}
		}}
	}}
	Material: "Material::Rust6", "" {{
		Version: 102
		ShadingModel: "phong"
		MultiLayer: 0
		Properties60:  {{
			Property: "ShadingModel", "KString", "", "Phong"
			Property: "DiffuseColor", "ColorRGB", "A",0.6,0.3,0.1
		}}
	}}
	Deformer: "Deformer::Skin Box6", "Skin" {{
		Version: 100
		MultiLayer: 0
		Type: "Skin"
		Properties60:  {{
		}}
		Link_DeformAcuracy: 50
	}}
	Deformer: "SubDeformer::Cluster Box6 Bone_Root", "Cluster" {{
		Version: 100
		MultiLayer: 0
		Type: "Cluster"
		Properties60:  {{
			Property: "SrcModel", "object", ""
			Property: "SrcModelReference", "object", ""
		}}
		UserData: "", ""
		Indexes: {",".join(str(i) for i in root)}
		Weights: {",".join("1" for _ in root)}
		Transform: {identity}
		TransformLink: {identity}
	}}
	Deformer: "SubDeformer::Cluster Box6 Bone_Tip", "Cluster" {{
		Version: 100
		MultiLayer: 0
		Type: "Cluster"
		Properties60:  {{
			Property: "SrcModel", "object", ""
			Property: "SrcModelReference", "object", ""
		}}
		UserData: "", ""
		Indexes: {",".join(str(i) for i in tip)}
		Weights: {",".join("1" for _ in tip)}
		Transform: {identity}
		TransformLink: {tip_link}
	}}
	Pose: "Pose::BIND_POSES", "BindPose" {{
		Type: "BindPose"
		Version: 100
		Properties60:  {{
		}}
		NbPoseNodes: 3
		PoseNode:  {{
			Node: "Model::Box6"
			Matrix: {identity}
		}}
		PoseNode:  {{
			Node: "Model::Bone_Root"
			Matrix: {identity}
		}}
		PoseNode:  {{
			Node: "Model::Bone_Tip"
			Matrix: {tip_link}
		}}
	}}
	GlobalSettings:  {{
		Version: 1000
		Properties60:  {{
			Property: "UpAxis", "int", "",1
			Property: "UpAxisSign", "int", "",1
			Property: "FrontAxis", "int", "",2
			Property: "FrontAxisSign", "int", "",1
			Property: "CoordAxis", "int", "",0
			Property: "CoordAxisSign", "int", "",1
			Property: "UnitScaleFactor", "double", "",1
		}}
	}}
}}
Connections:  {{
	Connect: "OO", "Model::Bone_Root", "Model::Scene"
	Connect: "OO", "Model::Bone_Tip", "Model::Bone_Root"
	Connect: "OO", "Model::Box6", "Model::Scene"
	Connect: "OO", "Material::Rust6", "Model::Box6"
	Connect: "OO", "Deformer::Skin Box6", "Model::Box6"
	Connect: "OO", "SubDeformer::Cluster Box6 Bone_Root", "Deformer::Skin Box6"
	Connect: "OO", "SubDeformer::Cluster Box6 Bone_Tip", "Deformer::Skin Box6"
	Connect: "OO", "Model::Bone_Root", "SubDeformer::Cluster Box6 Bone_Root"
	Connect: "OO", "Model::Bone_Tip", "SubDeformer::Cluster Box6 Bone_Tip"
}}
'''


# ------------------------------------------------------------------------------------- XNALara

def xps_text(texture="soldier_d.png"):
    """XNALara ASCII: 2 bones, one mesh: a 0.5 x 0.5 x 1.8 m box of 12 triangles (Y up), the top half shared by both bones."""

    bones = [("root ground", -1, (0, 0, 0)), ("spine", 0, (0, 1.0, 0))]
    x, y, z = 0.25, 1.8, 0.25
    points = [(-x, 0, z), (x, 0, z), (x, y, z), (-x, y, z), (-x, 0, -z), (x, 0, -z), (x, y, -z), (-x, y, -z)]
    tris = [(0, 2, 1), (0, 3, 2), (5, 7, 4), (5, 6, 7), (4, 3, 0), (4, 7, 3), (1, 6, 5), (1, 2, 6), (3, 6, 2), (3, 7, 6), (4, 1, 5), (4, 0, 1)]
    lines = ["%d # bones" % len(bones)]
    for name, parent, pos in bones:
        lines += [name, "%d # parent index" % parent, "%g %g %g" % pos]
    lines += ["1 # meshes", "5_+Test Soldier.+Test Body.+body.body_0_0_0", "1 # uv layers", "1 # textures", texture, "0 # uv layer index",
              "%d # vertices" % len(points)]
    for p in points:
        n = [c / max(1e-9, sum(v * v for v in p) ** 0.5) for c in p]
        lines += ["%g %g %g" % p, "%g %g %g" % tuple(n), "255 255 255 255", "%g %g" % ((p[0] + x) / (2 * x), p[1] / y),
                  "0 1 0 0", "%g %g 0 0" % ((1.0, 0.0) if p[1] < 0.9 else (0.25, 0.75))]
    lines.append("%d # faces" % len(tris))
    lines += ["%d %d %d" % tri for tri in tris]
    return "\n".join(lines) + "\n"


class ImporterTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        cls.prefs = enable_addon()
        cls.temp = tempfile.mkdtemp(prefix="dzob_import_test_")

    @classmethod
    def tearDownClass(cls):
        if not os.environ.get("DZOB_KEEP_TEST_OUTPUT"):
            shutil.rmtree(cls.temp, ignore_errors=True)

    def setUp(self):
        clear_scene()

    def folder(self, name):
        path = os.path.join(self.temp, name)
        os.makedirs(path, exist_ok=True)
        return path

    def import_any(self, path):
        from DZObjectBuilder.fit import model_import
        objects, notes, used = model_import.import_any(bpy.context, path)
        print("\n%s: %d object(s), notes: %s" % (os.path.basename(path), len(objects), notes))
        return objects, notes, used

    def export_column(self, folder):
        arm, obj = skinned_column()
        expected = snapshot([arm, obj])
        path = os.path.join(folder, "column.fbx")
        bpy.ops.object.select_all(action='DESELECT')
        arm.select_set(True)
        obj.select_set(True)
        bpy.ops.export_scene.fbx(filepath=path, use_selection=True, add_leaf_bones=False, bake_anim=False)
        clear_scene()
        return path, expected

    def assertSameModel(self, got, expected, places=3):
        self.assertEqual(got['vertices'], expected['vertices'])
        self.assertEqual(got['faces'], expected['faces'])
        self.assertEqual(got['bones'], expected['bones'])
        for axis in range(3):
            self.assertAlmostEqual(got['size'][axis], expected['size'][axis], places=places)
        self.assertEqual(sorted(got['weights']), sorted(expected['weights']))
        for name, total in expected['weights'].items():
            self.assertAlmostEqual(got['weights'][name], total, delta=0.01 * max(1.0, total))

    # ---------------------------------------------------------------- tests

    def test_ascii_fbx7(self):
        from DZObjectBuilder.fit import fbx_compat

        folder = self.folder("fbx7")
        binary, expected = self.export_column(folder)
        ascii_path = os.path.join(folder, "column_ascii.fbx")
        version = binary_to_ascii(binary, ascii_path)
        self.assertGreaterEqual(version, 7000)
        self.assertEqual(fbx_compat.file_kind(ascii_path), ('ascii', version))
        self.assertTrue(fbx_compat.needs_conversion(ascii_path))
        self.assertFalse(fbx_compat.needs_conversion(binary))

        # the binary file as the reference: the plain Blender importer
        objects, notes, _used = self.import_any(binary)
        from_binary = snapshot(objects)
        self.assertSameModel(from_binary, expected)
        self.assertFalse(notes)
        clear_scene()

        objects, notes, used = self.import_any(ascii_path)
        self.assertEqual(used, ascii_path)
        self.assertTrue(any("ASCII FBX 7.4 converted" in note for note in notes), notes)
        got = snapshot(objects)
        self.assertSameModel(got, from_binary)
        self.assertEqual(got['materials'], from_binary['materials'])
        # the temporary binary copy is gone, and was never picked as a model
        self.assertFalse([name for name in os.listdir(folder) if name.startswith("~dzob_")])

    def test_ascii_fbx6(self):
        from DZObjectBuilder.fit import fbx_compat

        folder = self.folder("fbx6")
        path = os.path.join(folder, "box6.fbx")
        with open(path, "w", encoding="utf8", newline="\n") as file:
            file.write(fbx6_cube())
        self.assertEqual(fbx_compat.file_kind(path), ('ascii', 6100))

        objects, notes, _used = self.import_any(path)
        self.assertTrue(any("ASCII FBX 6.1 converted" in note for note in notes), notes)
        got = snapshot(objects)
        self.assertEqual(got['vertices'], 8)
        self.assertEqual(got['faces'], 6)
        self.assertEqual(got['bones'], ["Bone_Root", "Bone_Tip"])
        self.assertEqual(got['materials'], ["Rust6"])
        self.assertAlmostEqual(got['weights']["Bone_Root"], 4.0, places=3)
        self.assertAlmostEqual(got['weights']["Bone_Tip"], 4.0, places=3)
        # 100 x 200 x 100 cm, Y up -> 1 x 1 x 2 m, Z up
        sizes = got['size']
        self.assertAlmostEqual(sizes.z, 2.0, places=3)
        self.assertAlmostEqual(sizes.x, 1.0, places=3)
        mesh = next(obj for obj in objects if obj.type == 'MESH')
        self.assertIsNotNone(mesh.find_armature())

    def test_binary_roundtrip_of_fbx6(self):
        """The FBX 6 -> FBX 7.4 converter output is a valid binary FBX on its own (Blender's parser reads it back)."""

        from io_scene_fbx import parse_fbx
        from DZObjectBuilder.fit import fbx_compat

        folder = self.folder("fbx6_bin")
        path = os.path.join(folder, "box6.fbx")
        with open(path, "w", encoding="utf8", newline="\n") as file:
            file.write(fbx6_cube())
        out = fbx_compat.to_binary(path, os.path.join(folder, "box6_74.fbx"))
        root, version = parse_fbx.parse(out)
        self.assertEqual(version, 7400)
        ids = [elem.id for elem in root.elems]
        for wanted in (b"FBXHeaderExtension", b"GlobalSettings", b"Objects", b"Connections"):
            self.assertIn(wanted, ids)
        objects = next(elem for elem in root.elems if elem.id == b"Objects")
        kinds = sorted({elem.id for elem in objects.elems})
        self.assertEqual(kinds, sorted({b"Model", b"Geometry", b"NodeAttribute", b"Material", b"Deformer", b"Pose"}))

    def test_xnalara(self):
        folder = self.folder("xps")
        path = os.path.join(folder, "soldier.mesh.ascii")
        with open(path, "w", encoding="utf8", newline="\n") as file:
            file.write(xps_text())
        image = bpy.data.images.new("soldier_d", 4, 4)
        image.filepath_raw = os.path.join(folder, "soldier_d.png")
        image.file_format = 'PNG'
        image.save()
        bpy.data.images.remove(image)

        objects, _notes, _used = self.import_any(path)
        got = snapshot(objects)
        self.assertEqual(got['vertices'], 8)
        self.assertEqual(got['faces'], 12)
        self.assertEqual(got['bones'], ["root ground", "spine"])
        self.assertAlmostEqual(got['size'].z, 1.8, places=3)  # Y up -> Z up
        self.assertAlmostEqual(got['weights']["root ground"], 4 * 1.0 + 4 * 0.25, places=3)
        self.assertAlmostEqual(got['weights']["spine"], 4 * 0.75, places=3)
        mesh = next(obj for obj in objects if obj.type == 'MESH')
        self.assertEqual(mesh.name, "body soldier_d")
        self.assertEqual(mesh["dayz_source_mesh"], "5_+Test Soldier.+Test Body.+body.body_0_0_0")
        material = mesh.data.materials[0]
        images = [node.image for node in material.node_tree.nodes if node.type == 'TEX_IMAGE']
        self.assertTrue(images and images[0] is not None)
        self.assertEqual(os.path.basename(images[0].filepath), "soldier_d.png")
        self.assertEqual(len(mesh.data.uv_layers), 1)
        # faces point outwards: the volume by the divergence theorem is positive
        volume = sum(p.normal.dot(p.center) * p.area for p in mesh.data.polygons) / 3.0
        self.assertGreater(volume, 0.0)

    def test_broken_fbx_falls_back_to_xnalara(self):
        folder = self.folder("fallback")
        with open(os.path.join(folder, "soldier.fbx"), "wb") as file:
            file.write(b"Kaydara FBX Binary  \x00\x1a\x00" + b"\x00" * 64)  # a header and nothing else
        with open(os.path.join(folder, "soldier.mesh.ascii"), "w", encoding="utf8", newline="\n") as file:
            file.write(xps_text())
        objects, notes, _used = self.import_any(os.path.join(folder, "soldier.fbx"))
        self.assertTrue(any("XNALara copy" in note for note in notes), notes)
        self.assertEqual(snapshot(objects)['vertices'], 8)

    def test_zip_archive(self):
        folder = self.folder("zip")
        source = self.folder("zip_source")
        binary, expected = self.export_column(source)
        ascii_path = os.path.join(source, "column_ascii.fbx")
        binary_to_ascii(binary, ascii_path)
        archive = os.path.join(folder, "column_pack.zip")
        with zipfile.ZipFile(archive, "w") as pack:
            pack.write(ascii_path, "column/source/column.fbx")
            pack.writestr("column/readme.txt", "test")
            pack.writestr("__MACOSX/column/source/._column.fbx", "junk")

        objects, notes, used = self.import_any(archive)
        self.assertTrue(any(note.startswith("From the archive: ") for note in notes), notes)
        self.assertEqual(os.path.basename(used), "column.fbx")
        self.assertIn("column_pack_extracted", used)
        self.assertSameModel(snapshot(objects), expected, places=3)

    def test_unsafe_zip_is_refused(self):
        folder = self.folder("zip_unsafe")
        archive = os.path.join(folder, "evil.zip")
        with zipfile.ZipFile(archive, "w") as pack:
            pack.writestr("../../escaped.obj", "v 0 0 0\n")
        from DZObjectBuilder.fit import model_import
        # the entry pointing outside the folder is skipped, so the archive holds no model
        with self.assertRaisesRegex(RuntimeError, "holds no model"):
            model_import.import_any(bpy.context, archive)
        self.assertFalse(os.path.exists(os.path.join(self.temp, "escaped.obj")))

    def test_operator(self):
        folder = self.folder("operator")
        path = os.path.join(folder, "box6.fbx")
        with open(path, "w", encoding="utf8", newline="\n") as file:
            file.write(fbx6_cube())
        project = bpy.context.scene.dzob_project
        project.model_name = "my_item"
        self.assertIn('FINISHED', bpy.ops.dzob.fit_import(filepath=path, center='GROUND'))
        self.assertIsNotNone(project.source)
        self.assertEqual(project.source.type, 'MESH')
        self.assertEqual(project.model_name, "box6")
        self.assertTrue(project.source.get("dayz_clothing_import_batch", "").startswith("dzob_import_"))
        self.assertEqual(project.source["dayz_source_folder"], folder)
        # on the ground, footprint centred
        from mathutils import Vector
        points = [project.source.matrix_world @ Vector(c) for c in project.source.bound_box]
        self.assertAlmostEqual(min(p.z for p in points), 0.0, places=3)
        self.assertAlmostEqual((min(p.x for p in points) + max(p.x for p in points)) * 0.5, 0.0, places=3)
        self.assertIn("Imported 1 part(s)", project.last_message)


if __name__ == "__main__":
    argv = [sys.argv[0]] + (sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    result = unittest.main(argv=argv, exit=False).result
    sys.exit(0 if result.wasSuccessful() else 1)
