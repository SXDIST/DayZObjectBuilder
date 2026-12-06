# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
from __future__ import annotations
import io, struct, math
from dataclasses import dataclass, field
from typing import List, Tuple, Dict, Optional

MLOD_VERSION = 0x101
P3DM_MAJOR = 28
P3DM_MINOR = 0x100

LOD_TYPES = {
    1.0e13: 'GEOMETRY', 2.0e13: 'GEOMETRY_BUOYANCY', 4.0e13: 'GEOMETRY_PHYSX',
    1.0e15: 'MEMORY', 2.0e15: 'LANDCONTACT', 3.0e15: 'ROADWAY', 4.0e15: 'PATHS',
    5.0e15: 'HITPOINTS', 6.0e15: 'VIEW_GEOMETRY', 7.0e15: 'FIRE_GEOMETRY',
    8.0e15: 'VIEW_CARGO_GEOMETRY', 9.0e15: 'VIEW_CARGO_FIRE_GEOMETRY',
    1.0e16: 'VIEW_COMMANDER', 1.1e16: 'VIEW_COMMANDER_GEOMETRY', 1.2e16: 'VIEW_COMMANDER_FIRE_GEOMETRY',
    1.3e16: 'VIEW_PILOT_GEOMETRY', 1.4e16: 'VIEW_PILOT_FIRE_GEOMETRY',
    1.5e16: 'VIEW_GUNNER_GEOMETRY', 1.6e16: 'VIEW_GUNNER_FIRE_GEOMETRY',
    1.7e16: 'SUB_PARTS', 1.8e16: 'SHADOW_CARGO', 1.9e16: 'SHADOW_PILOT', 2.0e16: 'SHADOW_GUNNER', 2.1e16: 'WRECK',
}

def lod_type(res: float) -> str:
    if res < 1000.0:
        return 'RESOLUTION'
    # tolerate float32 rounding in large special LOD values
    for k, v in LOD_TYPES.items():
        if abs(res-k) <= max(1.0, abs(k)*2e-7): return v
    if 1000 <= res < 2000: return 'VIEW'
    if 10000 <= res < 12000: return 'SHADOW'
    if 20000 <= res < 30000: return 'EDIT'
    return 'CUSTOM'

@dataclass
class Face:
    vertices: List[int]
    normal_indices: List[int]
    uvs: List[Tuple[float,float]]
    flags: int = 0
    texture: str = ''
    material: str = ''

@dataclass
class Selection:
    name: str
    point_weights: bytes
    face_selected: bytes

@dataclass
class Tag:
    name: str
    data: bytes
    active: int = 1

@dataclass
class LOD:
    resolution: float
    points: List[Tuple[float,float,float]] = field(default_factory=list)
    point_flags: List[int] = field(default_factory=list)
    normals: List[Tuple[float,float,float]] = field(default_factory=list)
    faces: List[Face] = field(default_factory=list)
    uv_sets: Dict[int, List[Tuple[float,float]]] = field(default_factory=dict)  # flattened face-loop order
    properties: List[Tuple[str,str]] = field(default_factory=list)
    mass: Optional[List[float]] = None
    sharp_edges: List[Tuple[int,int]] = field(default_factory=list)
    selections: List[Selection] = field(default_factory=list)
    unknown_tags: List[Tag] = field(default_factory=list)
    header_flags: int = 0
    major: int = P3DM_MAJOR
    minor: int = P3DM_MINOR

@dataclass
class P3D:
    lods: List[LOD] = field(default_factory=list)
    version: int = MLOD_VERSION

class P3DError(ValueError): pass

def _read_exact(f, n):
    b=f.read(n)
    if len(b)!=n: raise P3DError(f'Unexpected EOF (wanted {n}, got {len(b)})')
    return b

def _u32(f): return struct.unpack('<I', _read_exact(f,4))[0]
def _f32(f): return struct.unpack('<f', _read_exact(f,4))[0]
def _cstr(f):
    out=bytearray()
    while True:
        c=_read_exact(f,1)
        if c==b'\0': return out.decode('utf-8','replace')
        out += c

def _fixed_cstr(b): return b.split(b'\0',1)[0].decode('utf-8','replace')

def read_p3d(path_or_file) -> P3D:
    close=False
    if hasattr(path_or_file,'read'): f=path_or_file
    else: f=open(path_or_file,'rb'); close=True
    try:
        if _read_exact(f,4)!=b'MLOD': raise P3DError('Only editable MLOD P3D is supported (not ODOL/binarized P3D).')
        ver=_u32(f); nlods=_u32(f)
        model=P3D(version=ver)
        for li in range(nlods):
            if _read_exact(f,4)!=b'P3DM': raise P3DError(f'LOD {li}: expected P3DM')
            major,minor,npoints,nnormals,nfaces,hflags=struct.unpack('<6I',_read_exact(f,24))
            lod=LOD(0.0, major=major, minor=minor, header_flags=hflags)
            for _ in range(npoints):
                x,y,z,fl=struct.unpack('<3fI',_read_exact(f,16)); lod.points.append((x,y,z)); lod.point_flags.append(fl)
            for _ in range(nnormals): lod.normals.append(struct.unpack('<3f',_read_exact(f,12)))
            for _ in range(nfaces):
                nv=_u32(f)
                if nv not in (3,4): raise P3DError(f'LOD {li}: unsupported face vertex count {nv}')
                vi=[]; ni=[]; uv=[]
                for __ in range(4):
                    pidx,nidx,u,v=struct.unpack('<IIff',_read_exact(f,16))
                    if __ < nv:
                        vi.append(pidx); ni.append(nidx); uv.append((u,v))
                flags=_u32(f); tex=_cstr(f); mat=_cstr(f)
                lod.faces.append(Face(vi,ni,uv,flags,tex,mat))
            if _read_exact(f,4)!=b'TAGG': raise P3DError(f'LOD {li}: TAGG block not found')
            while True:
                active=_read_exact(f,1)[0]; name=_cstr(f); size=_u32(f); data=_read_exact(f,size)
                if name=='#EndOfFile#': break
                if name=='#UVSet#':
                    if len(data)>=4:
                        uid=struct.unpack_from('<I',data,0)[0]
                        vals=[]
                        for off in range(4,len(data)-7,8): vals.append(struct.unpack_from('<2f',data,off))
                        lod.uv_sets[uid]=vals
                elif name=='#Property#' and len(data)>=128:
                    lod.properties.append((_fixed_cstr(data[:64]), _fixed_cstr(data[64:128])))
                elif name=='#Mass#': lod.mass=[x[0] for x in struct.iter_unpack('<f',data)]
                elif name=='#SharpEdges#': lod.sharp_edges=[x for x in struct.iter_unpack('<II',data)]
                elif not name.startswith('#'):
                    pw=data[:npoints]; fs=data[npoints:npoints+nfaces]
                    lod.selections.append(Selection(name,pw,fs))
                else: lod.unknown_tags.append(Tag(name,data,active))
            lod.resolution=_f32(f)
            # If UV0 tag is absent, face UVs are still valid.
            if 0 not in lod.uv_sets:
                lod.uv_sets[0]=[uv for face in lod.faces for uv in face.uvs]
            model.lods.append(lod)
        return model
    finally:
        if close: f.close()

def _write_cstr(f,s): f.write(s.encode('utf-8','replace')+b'\0')
def _tag(f,name,data=b'',active=1):
    f.write(bytes((active,))); _write_cstr(f,name); f.write(struct.pack('<I',len(data))); f.write(data)

def write_p3d(model: P3D, path_or_file):
    # DMT stamped author=SAPlugin into every model (replacing the user's own author): not done here
    close=False
    if hasattr(path_or_file,'write'): f=path_or_file
    else: f=open(path_or_file,'wb'); close=True
    try:
        f.write(b'MLOD'); f.write(struct.pack('<II',model.version,len(model.lods)))
        for lod in model.lods:
            f.write(b'P3DM'); f.write(struct.pack('<6I',lod.major,lod.minor,len(lod.points),len(lod.normals),len(lod.faces),lod.header_flags))
            pflags=(lod.point_flags+[0]*len(lod.points))[:len(lod.points)]
            for p,fl in zip(lod.points,pflags): f.write(struct.pack('<3fI',p[0],p[1],p[2],int(fl)&0xffffffff))
            for n in lod.normals: f.write(struct.pack('<3f',*n))
            for face in lod.faces:
                nv=len(face.vertices)
                if nv not in (3,4): raise P3DError('P3DM writer supports triangles/quads only')
                f.write(struct.pack('<I',nv))
                for i in range(4):
                    if i < nv:
                        ni=face.normal_indices[i] if i<len(face.normal_indices) else 0
                        uv=face.uvs[i] if i<len(face.uvs) else (0.0,0.0)
                        f.write(struct.pack('<IIff',face.vertices[i],ni,uv[0],uv[1]))
                    else:
                        f.write(b'\0'*16)
                f.write(struct.pack('<I',face.flags & 0xffffffff)); _write_cstr(f,face.texture); _write_cstr(f,face.material)
            f.write(b'TAGG')
            # Object Builder compatibility: keep the same tag ordering used by
            # BI-authored editable MLOD files. Some OB builds are surprisingly
            # strict when special LODs contain editor tags in a different order.
            loop_count=sum(len(x.vertices) for x in lod.faces)

            # 1) Sharp edges
            if lod.sharp_edges:
                _tag(f,'#SharpEdges#',b''.join(struct.pack('<II',int(a),int(b)) for a,b in lod.sharp_edges))

            # 2) Editor selection state. Never copy stale payload from a template;
            # regenerate it to exactly points+faces bytes.
            had_selected=any(t.name=='#Selected#' for t in lod.unknown_tags)
            if had_selected:
                _tag(f,'#Selected#',b'\0'*(len(lod.points)+len(lod.faces)))

            # 3) Named selections
            for s in lod.selections:
                data=(s.point_weights+b'\0'*len(lod.points))[:len(lod.points)] + (s.face_selected+b'\0'*len(lod.faces))[:len(lod.faces)]
                _tag(f,s.name,data)

            # 4) Properties
            for k,v in lod.properties:
                kb=k.encode('utf-8','replace')[:63]; vb=v.encode('utf-8','replace')[:63]
                _tag(f,'#Property#',kb+b'\0'*(64-len(kb))+vb+b'\0'*(64-len(vb)))

            # 5) Mass
            if lod.mass is not None:
                vals=(lod.mass+[0.0]*len(lod.points))[:len(lod.points)]
                _tag(f,'#Mass#',b''.join(struct.pack('<f',float(x)) for x in vals))

            # 6) Other preserved editor tags, excluding tags regenerated above.
            regenerated={'#Selected#','#SharpEdges#','#Property#','#Mass#','#UVSet#','#EndOfFile#'}
            for t in lod.unknown_tags:
                if t.name not in regenerated:
                    _tag(f,t.name,t.data,t.active)

            # 7) UV sets last, matching BI MLOD output exactly.
            # BI-authored MLOD files DO contain #UVSet# for point-only LODs such
            # as Memory/LandContact. With zero face loops the payload is exactly
            # the 4-byte UV set id. Do not omit it.
            uvsets=dict(lod.uv_sets)
            if 0 not in uvsets:
                uvsets[0]=[uv for face in lod.faces for uv in face.uvs]
            for uid in sorted(uvsets):
                vals=(uvsets[uid]+[(0.0,0.0)]*loop_count)[:loop_count]
                data=struct.pack('<I',int(uid))+b''.join(struct.pack('<2f',*uv) for uv in vals)
                _tag(f,'#UVSet#',data)

            _tag(f,'#EndOfFile#',b'')
            f.write(struct.pack('<f',float(lod.resolution)))
    finally:
        if close: f.close()

def inspect(path_or_file):
    m=read_p3d(path_or_file)
    return [{
        'index':i, 'resolution':l.resolution, 'type':lod_type(l.resolution),
        'points':len(l.points),'normals':len(l.normals),'faces':len(l.faces),
        'uv_sets':sorted(l.uv_sets),'selections':[s.name for s in l.selections],
        'properties':l.properties,'mass_total':sum(l.mass) if l.mass else None,
    } for i,l in enumerate(m.lods)]
