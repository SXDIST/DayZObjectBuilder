# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""Import of XNALara / XPS models in text form (.mesh.ascii): skeleton, mesh, UVs, weights and textures.

Many freely downloadable characters (XNALara, Source ports) only come in this form or as an old FBX 6.1,
which Blender does not open. XNALara axes: Y up, the character faces +Z; Blender: Z up, facing -Y."""
import os

import bpy
import numpy as np
from mathutils import Vector

from ..utilities import generic as utils
from .compat import set_alpha_blend


def _lines(path):
    with utils.open_long(path,encoding='utf-8',errors='replace') as handle:
        for raw in handle:
            text=raw.split('#',1)[0].strip()
            if text: yield text


def _to_blender(x,y,z):
    return (x,-z,y)


def parse(path):
    """Returns the bones (name, parent, position) and the meshes (name, textures, points, normals, uv, bones, weights, faces)."""
    it=_lines(path); bones=[]; meshes=[]
    count=int(next(it).split()[0])
    for _ in range(count):
        name=next(it); parent=int(next(it).split()[0]); pos=[float(v) for v in next(it).split()[:3]]
        bones.append((name,parent,_to_blender(*pos)))
    mesh_count=int(next(it).split()[0])
    for _ in range(mesh_count):
        name=next(it); layers=int(next(it).split()[0]); textures=[]
        for _t in range(int(next(it).split()[0])):
            textures.append((os.path.basename(next(it).replace('\\','/')),int(next(it).split()[0])))
        verts=int(next(it).split()[0]); P=np.zeros((verts,3)); N=np.zeros((verts,3)); UV=np.zeros((layers,verts,2)); BI=[]; BW=[]
        for v in range(verts):
            P[v]=_to_blender(*[float(x) for x in next(it).split()[:3]]); N[v]=_to_blender(*[float(x) for x in next(it).split()[:3]])
            next(it)
            for layer in range(layers): UV[layer,v]=[float(x) for x in next(it).split()[:2]]
            if bones:
                BI.append([int(x) for x in next(it).split()]); BW.append([float(x) for x in next(it).split()])
        faces=[tuple(int(x) for x in next(it).split()[:3]) for _f in range(int(next(it).split()[0]))]
        meshes.append({'name':name,'textures':textures,'P':P,'N':N,'UV':UV,'BI':BI,'BW':BW,'faces':faces})
    return bones,meshes


def _short_name(name):
    """'5_+Russian Soldier.+Russian Head.+mask.mask_0_0_0' -> 'mask'; render group and numbers dropped."""
    tail=name.split('+')[-1]; tail=tail.split('.')[0] if '.' in tail else tail
    parts=tail.split('_');
    while len(parts)>1 and parts[-1].isdigit(): parts.pop()
    return '_'.join(parts).strip() or name


def _material(texture,folder,cache):
    stem=os.path.splitext(texture)[0]
    if stem in cache: return cache[stem]
    mat=bpy.data.materials.new(stem); mat.use_nodes=True; bsdf=next(n for n in mat.node_tree.nodes if n.type=='BSDF_PRINCIPLED')
    found=None
    for base in (folder,os.path.dirname(folder),os.path.join(folder,'textures'),os.path.join(os.path.dirname(folder),'textures')):
        candidate=os.path.join(base,texture)
        if os.path.isfile(candidate): found=candidate; break
    if found:
        node=mat.node_tree.nodes.new('ShaderNodeTexImage'); node.image=bpy.data.images.load(found,check_existing=True)
        mat.node_tree.links.new(node.outputs['Color'],bsdf.inputs['Base Color'])
        if 'alpha' in stem.lower():
            mat.node_tree.links.new(node.outputs['Alpha'],bsdf.inputs['Alpha']); set_alpha_blend(mat,'HASHED')
    cache[stem]=mat
    return mat


def import_ascii(context,path,name=None):
    """Imports a .mesh.ascii file. Returns (armature or None, mesh objects)."""
    bones,meshes=parse(path); folder=os.path.dirname(path); name=name or os.path.splitext(os.path.splitext(os.path.basename(path))[0])[0]
    collection=context.scene.collection; arm=None
    if bones:
        data=bpy.data.armatures.new(name+'_rig'); arm=bpy.data.objects.new(name+'_rig',data); collection.objects.link(arm)
        previous=context.view_layer.objects.active; context.view_layer.objects.active=arm; bpy.ops.object.mode_set(mode='EDIT'); made=[]
        children={}
        for index,(_n,parent,_p) in enumerate(bones): children.setdefault(parent,[]).append(index)
        for index,(bone_name,parent,pos) in enumerate(bones):
            edit=data.edit_bones.new(bone_name); edit.head=Vector(pos); made.append(edit)
        for index,(bone_name,parent,pos) in enumerate(bones):
            edit=made[index]; kids=[k for k in children.get(index,[]) if (Vector(bones[k][2])-Vector(pos)).length>0.005]
            if kids: tail=sum((Vector(bones[k][2]) for k in kids),Vector())/len(kids)
            elif parent>=0 and (Vector(pos)-Vector(bones[parent][2])).length>0.005: tail=Vector(pos)+(Vector(pos)-Vector(bones[parent][2])).normalized()*0.04
            else: tail=Vector(pos)+Vector((0.0,0.0,0.04))
            if (tail-Vector(pos)).length<0.005: tail=Vector(pos)+Vector((0.0,0.0,0.04))
            edit.tail=tail
            if 0<=parent<len(made): edit.parent=made[parent]
        bpy.ops.object.mode_set(mode='OBJECT'); context.view_layer.objects.active=previous
    cache={}; objects=[]
    for mesh in meshes:
        if not mesh['faces']: continue
        short=_short_name(mesh['name']); texture=mesh['textures'][0][0] if mesh['textures'] else ''
        label=f"{short} {os.path.splitext(texture)[0]}".strip()
        me=bpy.data.meshes.new(label); me.from_pydata([tuple(p) for p in mesh['P']],[],mesh['faces']); me.validate(); me.update()
        # face winding by the stored normals: XNALara has it reversed
        F=np.array(mesh['faces']); P=mesh['P']; face_n=np.cross(P[F[:,1]]-P[F[:,0]],P[F[:,2]]-P[F[:,0]]); stored=mesh['N'][F].sum(1)
        if len(F) and (face_n*stored).sum(1).mean()<0: me.flip_normals()
        if mesh['UV'].shape[0]:
            layer=me.uv_layers.new(name='UVMap'); loops=np.zeros(len(me.loops),int); me.loops.foreach_get('vertex_index',loops)
            uv=mesh['UV'][0][loops].copy(); uv[:,1]=1.0-uv[:,1]; layer.data.foreach_set('uv',uv.ravel())
        if texture: me.materials.append(_material(texture,folder,cache))
        obj=bpy.data.objects.new(label,me); collection.objects.link(obj); obj['dayz_source_mesh']=mesh['name']
        if arm and mesh['BI']:
            groups={}
            for v,(ids,ws) in enumerate(zip(mesh['BI'],mesh['BW'])):
                for b,w in zip(ids,ws):
                    if w<=0.0 or not 0<=b<len(bones): continue
                    group=groups.get(b)
                    if group is None: group=groups[b]=obj.vertex_groups.new(name=bones[b][0])
                    group.add([v],float(w),'ADD')
            obj.parent=arm; modifier=obj.modifiers.new('Armature','ARMATURE'); modifier.object=arm
        for poly in me.polygons: poly.use_smooth=True
        objects.append(obj)
    return arm,objects


def find_ascii_beside(path):
    """An old FBX nothing opens: the same model often lies beside it as .mesh.ascii."""
    folder=os.path.dirname(path)
    for entry in sorted(os.listdir(folder)):
        if entry.lower().endswith('.mesh.ascii'): return os.path.join(folder,entry)
    return None
