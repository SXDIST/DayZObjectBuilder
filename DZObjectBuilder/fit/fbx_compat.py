# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""FBX files Blender's own importer refuses, turned into binary FBX 7400 that it reads.

- ASCII FBX 7.x: same tree, the types come from the FBX 7 schema rules below (the text has none).
- FBX 6.x (binary or ASCII, 3ds Max 2009-, Noesis, XNALara, old Unity exports): objects are rebuilt in the
  FBX 7 layout (Model + Geometry + NodeAttribute, numeric ids, Properties70, connections by id).
Meshes, UVs, normals, vertex colours, materials, textures, bones, skin weights and bind pose survive;
FBX 6 animation takes are dropped.
"""
import array
import base64
import os
import re
import struct
import tempfile
import zlib

FLOAT_ARRAYS = {b'KeyValueFloat', b'KeyAttrDataFloat'}
LONG_ARRAYS = {b'KeyTime'}
DOUBLE_ARRAYS = {b'Vertices', b'Normals', b'NormalsW', b'Binormals', b'BinormalsW', b'Tangents', b'TangentsW',
                 b'UV', b'Colors', b'Weights', b'Transform', b'TransformLink', b'TransformAssociateModel',
                 b'Matrix', b'FullWeights', b'Points', b'KnotVector', b'KnotVectorU', b'KnotVectorV',
                 b'EdgeCrease', b'VertexCrease', b'Multiplicity'}
INT_ARRAYS = {b'PolygonVertexIndex', b'Edges', b'UVIndex', b'NormalsIndex', b'BinormalsIndex', b'TangentsIndex',
              b'ColorIndex', b'Materials', b'Smoothing', b'TextureId', b'Indexes', b'KeyAttrFlags',
              b'KeyAttrRefCount', b'PolygonGroup', b'Hole', b'UVSwap'}
ALL_ARRAYS = FLOAT_ARRAYS | LONG_ARRAYS | DOUBLE_ARRAYS | INT_ARRAYS
LONG_SCALARS = {b'LocalTime', b'ReferenceTime', b'LocalStart', b'LocalStop', b'ReferenceStart', b'ReferenceStop',
                b'Node', b'RootNode'}
DOUBLE_SCALARS = {b'Link_DeformAcuracy', b'ModelUVTranslation', b'ModelUVScaling', b'Default', b'DeformPercent',
                  b'Weight', b'Opacity', b'TextureAlpha'}
P_INT = {b'int', b'Integer', b'enum', b'Enum', b'bool', b'Bool', b'Visibility Inheritance', b'IntegerRef'}
P_LONG = {b'KTime', b'ULongLong', b'LongLong', b'Time'}
P_FLOAT = {b'float', b'Float'}
NUMERIC = set(b'ILDFYC')

_TOK = re.compile(rb'''
    (?P<ws>[ \t\r\n]+) | (?P<com>;[^\n]*) |
    (?P<str>"[^"]*") |
    (?P<key>[A-Za-z_][A-Za-z0-9_|\-]*)[ \t]*: |
    (?P<num>[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?(?:\#[A-Za-z]+)?|[-+]?(?:nan|inf)) |
    (?P<arr>\*\d+) | (?P<word>[A-Za-z_][A-Za-z0-9_]*) |
    (?P<punct>[{},])
''', re.X)
# FBX 6 ASCII arrays are plain comma lists, read in one go
_NUMLIST = re.compile(rb'[ \t\r\n]*((?:[-+]?\.?\d[\w.#+\-]*[ \t\r\n]*,[ \t\r\n]*)*[-+]?\.?\d[\w.#+\-]*)')
_HEAD_MAGIC = b'Kaydara FBX Binary'


def _open(path, mode='rb'):
    """open() with Windows long path support inside the add-on (plain open() when loaded on its own, in tests)."""
    try:
        from ..utilities.generic import open_long
    except ImportError:
        return open(path, mode)
    return open_long(path, mode)


class TNode:
    __slots__ = ('id', 'props', 'kids')

    def __init__(self, name, props=None, kids=None):
        self.id = name; self.props = props if props is not None else []; self.kids = kids if kids is not None else []

    def find(self, name):
        return next((k for k in self.kids if k.id == name), None)

    def value(self, name, default=None):
        k = self.find(name)
        return k.props[0][1] if k is not None and k.props else default


# ---------------------------------------------------------------- reading
def file_kind(path):
    """('binary', version) or ('ascii', version); version 0 when unknown."""
    with _open(path) as f:
        head = f.read(1024)
    if head.startswith(_HEAD_MAGIC):
        return 'binary', struct.unpack('<I', head[23:27])[0]
    m = re.search(rb'FBX\s+(\d+)\.(\d+)\.(\d+)', head)
    if m:
        return 'ascii', int(m.group(1)) * 1000 + int(m.group(2)) * 100 + int(m.group(3)) * 10
    m = re.search(rb'FBXVersion:\s*(\d+)', head)
    return 'ascii', int(m.group(1)) if m else 0


def _num(t):
    if b'#' in t:  # 1.#INF, -1.#IND
        return float('-inf' if t.startswith(b'-') else 'inf') if b'INF' in t.upper() else float('nan')
    if re.fullmatch(rb'[-+]?\d+', t):
        return int(t)
    return float(t)


def _string(t):
    return t[1:-1].replace(b'&quot;', b'"').replace(b'&lf;', b'\n').replace(b'&cr;', b'\r')


def _parse_ascii(data):
    """Untyped tree: props are ('s', bytes) / ('n', number) / ('b', bool) / ('a', list) / ('arr', count)."""
    pos = 0; n = len(data); root = TNode(b''); stack = [root]; cur = None
    while pos < n:
        m = _TOK.match(data, pos)
        if not m:
            raise ValueError('ASCII FBX: unknown text at byte %d: %r' % (pos, data[pos:pos + 40]))
        k = m.lastgroup; end = m.end()
        if k in ('ws', 'com'):
            pos = end; continue
        if k == 'key':
            cur = TNode(m.group('key')); stack[-1].kids.append(cur); pos = end
            if cur.id in ALL_ARRAYS:
                lm = _NUMLIST.match(data, pos)
                if lm and lm.group(1):
                    body = lm.group(1)
                    cur.props.append(('a', [_num(x.strip()) for x in body.split(b',')])); pos = lm.end()
            continue
        if k == 'punct':
            c = m.group('punct')
            if c == b'{':
                if cur is None:
                    raise ValueError('ASCII FBX: { without a key')
                if len(cur.props) == 1 and cur.props[0][0] == 'arr':
                    close = data.index(b'}', end)  # "*N { a: ... }"
                    body = data[end:close].strip()
                    if body.startswith(b'a'):
                        body = body[body.index(b':') + 1:]
                    cur.props = [('a', [_num(x.strip()) for x in body.split(b',') if x.strip()])]
                    cur = None; pos = close + 1; continue
                stack.append(cur); cur = None
            elif c == b'}':
                stack.pop(); cur = None
                if not stack:
                    raise ValueError('ASCII FBX: too many }')
            pos = end; continue
        if cur is None:
            raise ValueError('ASCII FBX: value without a key at byte %d' % m.start())
        if k == 'str':
            cur.props.append(('s', _string(m.group('str'))))
        elif k == 'num':
            cur.props.append(('n', _num(m.group('num'))))
        elif k == 'arr':
            cur.props.append(('arr', int(m.group('arr')[1:])))
        elif k == 'word':
            w = m.group('word')
            cur.props.append(('b', w in (b'T', b'Y')) if w in (b'T', b'Y', b'F', b'N') else ('s', w))
        pos = end
    if len(stack) != 1:
        raise ValueError('ASCII FBX: missing }')
    return root.kids


def _name_class(s):
    m = re.match(rb'^([A-Za-z][A-Za-z0-9]*)::(.*)$', s, re.S)
    return m.group(2) + b'\x00\x01' + m.group(1) if m else s


def _array_code(nid, values):
    if nid in FLOAT_ARRAYS: return b'f'
    if nid in LONG_ARRAYS: return b'l'
    if nid in DOUBLE_ARRAYS: return b'd'
    if nid in INT_ARRAYS: return b'i'
    return b'd' if any(isinstance(x, float) for x in values) else b'i'


def _p_code(p_type):
    if p_type in P_INT: return b'I'
    if p_type in P_LONG: return b'L'
    if p_type in P_FLOAT: return b'F'
    return b'D'


def _typed(node, parent):
    out = []; nid = node.id
    if nid == b'Content':
        raw = b''.join(v for t, v in node.props if t == 's')
        try:
            return [(b'R', base64.b64decode(raw))]
        except Exception:
            return [(b'R', raw)]
    if nid in ALL_ARRAYS and node.props and all(t in ('n', 'a') for t, _v in node.props):
        vals = [x for t, v in node.props for x in (v if t == 'a' else [v])]
        return [(_array_code(nid, vals), vals)]
    if nid == b'Visibility' and parent == b'LayerElementVisibility' and node.props and node.props[0][0] == 'a':
        return [(b'b', node.props[0][1])]
    first = 4 if nid == b'P' else 3 if nid == b'Property' else None
    p_type = node.props[1][1] if first and len(node.props) > 1 and node.props[1][0] == 's' else None
    for i, (t, v) in enumerate(node.props):
        if t == 's':
            out.append((b'S', _name_class(v) if b'::' in v else v)); continue
        if t == 'b':
            out.append((b'C', v)); continue
        if t == 'a':
            out.append((_array_code(nid, v), v)); continue
        if t == 'arr':
            out.append((b'd', [])); continue
        if first and i >= first:
            code = _p_code(p_type)
        elif (parent in (b'Objects', b'Documents') and i == 0 and nid != b'Count') or (nid == b'C' and i in (1, 2)) or nid in LONG_SCALARS:
            code = b'L'
        elif nid in DOUBLE_SCALARS or isinstance(v, float):
            code = b'D'
        else:
            code = b'I' if -2 ** 31 <= v < 2 ** 31 else b'L'
        out.append((code, v))
    return out


def _typed_tree(nodes, parent=b''):
    return [TNode(nd.id, _typed(nd, parent), _typed_tree(nd.kids, nd.id)) for nd in nodes]


def read_ascii(path):
    with _open(path) as f:
        data = f.read()
    if data.startswith(b'\xef\xbb\xbf'):
        data = data[3:]
    return _typed_tree(_parse_ascii(data))


def read_binary(path):
    """Any binary FBX through Blender's parser; FBX 6 stores arrays as runs of scalars, those become arrays."""
    from io_scene_fbx import parse_fbx
    root, _ver = parse_fbx.parse(path)

    def conv(e):
        props = [(bytes((t,)), v if bytes((t,)) not in b'fdilbc' else list(v)) for v, t in zip(e.props, e.props_type)]
        if e.id in ALL_ARRAYS and props and all(c[0] in NUMERIC for c, _v in props):
            vals = [v for _c, v in props]; props = [(_array_code(e.id, vals), vals)]
        return TNode(e.id, props, [conv(k) for k in e.elems])
    return [conv(e) for e in root.elems]


# ---------------------------------------------------------------- FBX 6 -> FBX 7
_SCENE = b'Scene\x00\x01Model'
_MODEL_KEEP = {b'Version', b'Properties60', b'MultiLayer', b'MultiTake', b'Shading', b'Culling', b'TypeFlags',
               b'NodeAttributeName', b'Hidden'}


_P_LABEL = {b'double': b'Number', b'int': b'Integer', b'ColorRGB': b'Color', b'Vector3D': b'Vector', b'KTime': b'Time'}


def _split(s):
    return tuple(s.split(b'\x00\x01', 1)) if b'\x00\x01' in s else (s, b'')


def _p60(node):
    out = TNode(b'Properties70')
    for p in (node.kids if node is not None else ()):
        if p.id != b'Property' or len(p.props) < 3:
            continue
        name, typ, flags = (p.props[0][1], p.props[1][1], p.props[2][1])
        if typ in (b'Real', b'Double', b'Float', b'float'):
            typ = b'Number'  # Blender reads numbers only as double/Number
        vals = [(_p_code(typ), v) if c[0] in NUMERIC else (c, v) for c, v in p.props[3:]]
        # FBX 7 has a label after the type; Blender checks it (double/Number, int/Integer, ColorRGB/Color)
        out.kids.append(TNode(b'P', [(b'S', name), (b'S', typ), (b'S', _P_LABEL.get(typ, b'')), (b'S', flags)] + vals))
    return out


def _copy(node, skip=()):
    """Kids of an FBX 6 object, Properties60 turned into Properties70."""
    kids = []
    for k in node.kids:
        if k.id in skip:
            continue
        kids.append(_p60(k) if k.id == b'Properties60' else k)
    return kids


def convert6(nodes):
    top = {n.id: n for n in nodes}
    objects = top.get(b'Objects') or TNode(b'Objects'); conns6 = top.get(b'Connections') or TNode(b'Connections')
    ids = {}; counter = [100000]

    def new_id(key=None):
        counter[0] += 1
        if key is not None:
            ids[key] = counter[0]
        return counter[0]

    out_objs = []; geometry_of = {}; mesh_models = set(); settings = top.get(b'GlobalSettings'); poses = []
    for o in objects.kids:
        if o.id == b'GlobalSettings':
            settings = o; continue
        if not o.props or o.props[0][0] != b'S':
            continue
        key = o.props[0][1]; name, cls = _split(key); sub = o.props[1][1] if len(o.props) > 1 and o.props[1][0] == b'S' else b''
        if o.id == b'Model':
            mid = new_id(key)
            mtype = {b'Limb': b'LimbNode', b'LimbNode': b'LimbNode', b'Mesh': b'Mesh'}.get(sub, b'Null')
            model = TNode(b'Model', [(b'L', mid), (b'S', name + b'\x00\x01Model'), (b'S', mtype)],
                          [TNode(b'Version', [(b'I', 232)]), _p60(o.find(b'Properties60')),
                           TNode(b'Shading', [(b'C', True)]), TNode(b'Culling', [(b'S', b'CullingOff')])])
            out_objs.append(model)
            if mtype == b'Mesh' and o.find(b'Vertices') is not None:
                gid = new_id(); geometry_of[key] = gid; mesh_models.add(key)
                gkids = [k for k in o.kids if k.id not in _MODEL_KEEP and k.id != b'Shape']
                if not any(k.id == b'GeometryVersion' for k in gkids):
                    gkids.append(TNode(b'GeometryVersion', [(b'I', 124)]))
                out_objs.append(TNode(b'Geometry', [(b'L', gid), (b'S', name + b'\x00\x01Geometry'), (b'S', b'Mesh')], gkids))
                conns_extra = (gid, mid)
                out_objs[-1].kids.insert(0, TNode(b'Properties70'))
                geometry_of[key] = gid
                ids[(b'geom', key)] = conns_extra
            elif mtype == b'LimbNode':
                nid = new_id()
                out_objs.append(TNode(b'NodeAttribute', [(b'L', nid), (b'S', name + b'\x00\x01NodeAttribute'), (b'S', b'LimbNode')],
                                      [TNode(b'Properties70'), TNode(b'TypeFlags', [(b'S', b'Skeleton')])]))
                ids[(b'attr', key)] = (nid, mid)
        elif o.id == b'Material':
            mid = new_id(key)
            out_objs.append(TNode(b'Material', [(b'L', mid), (b'S', name + b'\x00\x01Material'), (b'S', b'')],
                                  [TNode(b'Version', [(b'I', 102)])] + _copy(o, skip=(b'Version',))))
        elif o.id in (b'Texture', b'Video'):
            mid = new_id(key)
            kids = _copy(o)
            for k in kids:
                if k.id in (b'TextureName', b'Media') and k.props and k.props[0][0] == b'S' and b'\x00\x01' not in k.props[0][1]:
                    k.props[0] = (b'S', k.props[0][1] + b'\x00\x01' + (b'Texture' if k.id == b'TextureName' else b'Video'))
            out_objs.append(TNode(o.id, [(b'L', mid), (b'S', name + b'\x00\x01' + (cls or o.id)), (b'S', sub)], kids))
        elif o.id == b'Deformer':
            mid = new_id(key)
            cls = cls or (b'SubDeformer' if sub == b'Cluster' else b'Deformer')
            out_objs.append(TNode(b'Deformer', [(b'L', mid), (b'S', name + b'\x00\x01' + cls), (b'S', sub)], _copy(o)))
        elif o.id == b'Pose':
            mid = new_id(key)
            pose = TNode(b'Pose', [(b'L', mid), (b'S', name + b'\x00\x01Pose'), (b'S', sub or b'BindPose')], _copy(o))
            out_objs.append(pose); poses.append(pose)

    conns = []; model_mats = {}; model_texs = {}; mat_has_tex = set(); linked = set()
    for _key, val in list(ids.items()):
        if isinstance(_key, tuple):
            conns.append((b'OO', val[0], val[1]))
    for c in conns6.kids:
        if c.id != b'Connect' or len(c.props) < 3:
            continue
        ctype = c.props[0][1]; src = c.props[1][1]; dst = c.props[2][1]
        if src not in ids or (dst not in ids and dst != _SCENE):
            continue
        s = ids[src]; d = 0 if dst == _SCENE else ids[dst]
        s_cls = _split(src)[1]; d_cls = _split(dst)[1]
        if s_cls == b'Texture' and d_cls == b'Model':
            model_texs.setdefault(dst, []).append(s); continue
        if s_cls == b'Deformer' and dst in geometry_of:
            d = geometry_of[dst]  # FBX 7 skins hang on the geometry
        if s_cls == b'Material' and d_cls == b'Model':
            model_mats.setdefault(dst, []).append(s)
        if ctype == b'OP' and len(c.props) > 3:
            conns.append((b'OP', s, d, c.props[3][1]))
            if s_cls == b'Texture':
                mat_has_tex.add(d)
        else:
            conns.append((b'OO', s, d))
        linked.add((s, d))
    # FBX 6 hangs textures on the model; FBX 7 wants them on a material's DiffuseColor
    for model, texs in model_texs.items():
        mats = [m for m in model_mats.get(model, []) if m not in mat_has_tex]
        for i, t in enumerate(texs):
            if not mats:
                break
            targets = mats if len(texs) == 1 else [mats[min(i, len(mats) - 1)]]
            for m in targets:
                conns.append((b'OP', t, m, b'DiffuseColor')); mat_has_tex.add(m)
    # video -> texture link, FBX 6 only names it in Media
    for o in out_objs:
        if o.id == b'Texture':
            media = o.value(b'Media')
            if media in ids and (ids[media], o.props[0][1]) not in linked:
                conns.append((b'OO', ids[media], o.props[0][1]))
    for pose in poses:
        for pn in pose.kids:
            if pn.id == b'PoseNode':
                for k in pn.kids:
                    if k.id == b'Node' and k.props and k.props[0][0] == b'S':
                        k.props[0] = (b'L', ids.get(k.props[0][1], 0))
    gs = TNode(b'GlobalSettings', [], [TNode(b'Version', [(b'I', 1000)]), _p60(settings.find(b'Properties60')) if settings else TNode(b'Properties70')])
    have = {p.props[0][1] for p in gs.kids[1].kids}
    if b'UnitScaleFactor' not in have:
        # FBX default: centimetres; a wrong unit claim is fixed after import (model_import.fix_units)
        gs.kids[1].kids.append(TNode(b'P', [(b'S', b'UnitScaleFactor'), (b'S', b'double'), (b'S', b'Number'), (b'S', b''), (b'D', 1.0)]))
    header = TNode(b'FBXHeaderExtension', [], [TNode(b'FBXHeaderVersion', [(b'I', 1003)]), TNode(b'FBXVersion', [(b'I', 7400)]),
                                               TNode(b'Creator', [(b'S', b'DayZ Object Builder FBX 6 converter')])])
    conn_node = TNode(b'Connections', [], [TNode(b'C', [(b'S', c[0]), (b'L', c[1]), (b'L', c[2])] + ([(b'S', c[3])] if len(c) > 3 else [])) for c in conns])
    return [header, gs, TNode(b'Objects', [], out_objs), conn_node]


# ---------------------------------------------------------------- writing
_ARR_FMT = {b'f': 'f', b'd': 'd', b'i': 'i', b'l': 'q', b'b': 'B', b'c': 'B'}
_SENTINEL = b'\x00' * 13


def _prop_bytes(code, v):
    if code in _ARR_FMT:
        tc = _ARR_FMT[code]
        v = [int(x) for x in v] if tc in ('i', 'q', 'B') else [float(x) for x in v]
        raw = array.array(tc, v).tobytes() if tc != 'q' else struct.pack('<%dq' % len(v), *v)
        comp = zlib.compress(raw)
        return code + struct.pack('<III', len(v), 1, len(comp)) + comp
    if code in (b'S', b'R'):
        return code + struct.pack('<I', len(v)) + bytes(v)
    fmt = {b'C': '<?', b'I': '<i', b'L': '<q', b'F': '<f', b'D': '<d', b'Y': '<h', b'Z': '<b'}[code]
    v = int(v) if code in (b'I', b'L', b'Y', b'Z') else float(v) if code in (b'F', b'D') else v
    return code + struct.pack(fmt, v)


def _write(out, node):
    props = b''.join(_prop_bytes(c, v) for c, v in node.props)
    name = node.id[:255]; start = len(out)
    out += struct.pack('<III', 0, len(node.props), len(props)) + bytes((len(name),)) + name + props
    for kid in node.kids:
        _write(out, kid)
    if node.kids or not props:
        out += _SENTINEL
    out[start:start + 4] = struct.pack('<I', len(out))  # end offsets are absolute file positions


def write_binary(nodes, dst):
    out = bytearray(_HEAD_MAGIC + b'  \x00\x1a\x00' + struct.pack('<I', 7400))
    for nd in nodes:
        _write(out, nd)
    out += _SENTINEL + b'\x00' * 16  # Blender stops at the empty record and reads no footer
    with _open(dst, 'wb') as f:
        f.write(out)
    return dst


def needs_conversion(path):
    kind, ver = file_kind(path)
    return kind == 'ascii' or ver < 7100


def to_binary(src, dst=None):
    """Binary FBX 7400 copy of src (ASCII 7.x, ASCII 6.x or binary 6.x). Returns its path."""
    kind, ver = file_kind(src)
    nodes = read_ascii(src) if kind == 'ascii' else read_binary(src)
    if not ver:
        hdr = next((n for n in nodes if n.id == b'FBXHeaderExtension'), None)
        ver = int(hdr.value(b'FBXVersion', 0)) if hdr is not None else 0
    if ver and ver < 6000:
        raise ValueError('FBX %d.%d is too old (FBX 5). Re-export as FBX 2014 or newer.' % (ver // 1000, ver % 1000 // 100))
    if ver and ver < 7000 or any(n.id == b'Objects' and any(k.id == b'Model' and k.props and k.props[0][0] == b'S' for k in n.kids) for n in nodes):
        nodes = convert6(nodes)
    if dst is None:
        folder = os.path.join(tempfile.gettempdir(), 'dzob_fbx'); os.makedirs(folder, exist_ok=True)
        dst = os.path.join(folder, os.path.splitext(os.path.basename(src))[0] + '_binary.fbx')
    return write_binary(nodes, dst)


def import_fbx(path, **kw):
    """bpy.ops.import_scene.fbx that also opens ASCII FBX and FBX 6. Textures keep resolving next to the original."""
    import bpy
    if not needs_conversion(path):
        return bpy.ops.import_scene.fbx(filepath=path, **kw)
    folder = os.path.dirname(os.path.abspath(path))
    # the copy sits beside the original so relative texture paths still resolve; temp folder if read-only
    try:
        tmp = to_binary(path, os.path.join(folder, '~dzob_' + os.path.splitext(os.path.basename(path))[0] + '_binary.fbx'))
    except OSError:
        tmp = to_binary(path)
    before = set(bpy.data.images)
    try:
        res = bpy.ops.import_scene.fbx(filepath=tmp, **kw)
    finally:
        try: os.remove(tmp)
        except OSError: pass
    for img in set(bpy.data.images) - before:
        fp = bpy.path.abspath(img.filepath) if img.filepath else ''
        if fp and not os.path.exists(fp):
            cand = os.path.join(folder, os.path.basename(fp.replace('\\', '/')))
            if os.path.exists(cand):
                img.filepath = cand
                try: img.reload()
                except Exception: pass
    return res
