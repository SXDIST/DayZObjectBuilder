# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""Clothing helpers that work on Blender data: the reference body, auto fit of the whole model,
sleeves, the weight transfer, the DayZ player rig, the weight preview and the folded ground model.

DMT kept these in its host add-on (addon.py) and its clothing operator module; here they are one
module without operators. The operators live in ui/kind_clothing.py and ui/kind_clothing_tools.py.

The reference body (the vanilla male character with its skin weights) is not part of the add-on:
the "clothing_reference" builder of the vanilla library makes it from the user's P:\\DZ. The rig
the clothing is bound to and previewed with is DZOB's bundled master rig (dzob.add_character_rig),
and vanilla .anm clips are played on it with DZOB's own .anm importer.
"""

import math
import os
import time

import bpy
from mathutils import Matrix, Quaternion, Vector


BUILTIN_SKELETON_OBJECT = 'DayZ_Default_Clothing_Reference'
BUILTIN_SKELETON_COLLECTION = 'DayZ Reference'
CLOTHING_REGION_GROUPS = {
    'JACKET': ('spine','spine1','spine2','spine3','neck','leftshoulder','rightshoulder','leftarm','rightarm','leftarmroll','rightarmroll','leftforearm','rightforearm','leftforearmroll','rightforearmroll'),
    'SHIRT': ('spine','spine1','spine2','spine3','neck','leftshoulder','rightshoulder','leftarm','rightarm','leftforearm','rightforearm'),
    'VEST': ('pelvis','spine','spine1','spine2','spine3','neck','leftshoulder','rightshoulder'),
    'PANTS': ('pelvis','leftupleg','rightupleg','leftuplegroll','rightuplegroll','leftkneeextra','rightkneeextra','leftleg','rightleg','leftlegroll','rightlegroll','leftfoot','rightfoot','lefttoebase','righttoebase'),
    'BOOTS': ('leftleg','rightleg','leftfoot','rightfoot','lefttoebase','righttoebase'),
    'GLOVES': ('leftforearm','rightforearm','leftforearmroll','rightforearmroll','lefthand','righthand','leftwristextra','rightwristextra'),
    'BACKPACK': ('pelvis','spine','spine1','spine2','spine3','neck','leftshoulder','rightshoulder'),
    'HEADGEAR': ('head','neck','neck1'),
    'MASK': ('head','neck','neck1'),
}


def ensure_collection(name):
    collection = bpy.data.collections.get(name)
    if not collection:
        collection = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(collection)
    return collection


# ------------------------------------------------------------------- pure weight rules (DMT clothing.py)

def weight_stats(obj, weight_names=None):
    """Number of vertices, unweighted vertices, vertices over four influences and the maximum influences."""
    names={name.lower() for name in (weight_names or [])}
    total=len(obj.data.vertices); unweighted=0; over=0; influences=[]
    for vertex in obj.data.vertices:
        groups=[entry for entry in vertex.groups if entry.weight>1e-6 and (not names or obj.vertex_groups[entry.group].name.lower() in names)]
        influences.append(len(groups))
        if not groups:unweighted+=1
        if len(groups)>4:over+=1
    return total,unweighted,over,(max(influences) if influences else 0)


def normalized_weight_plan(entries, threshold, max_influences):
    """Group indices to remove and normalized weights to write for one vertex.

    ``entries`` holds only the DayZ bone groups of one vertex as ``(group_index, weight)``. Technical
    named selections are deliberately not passed in, so they never count against the influence limit.
    """
    limit=max(1,min(int(max_influences),4))
    removed=[]; values=[]
    for group_index,weight in entries:
        if weight>=threshold:
            values.append((weight,group_index))
        else:
            removed.append(group_index)
    values.sort(key=lambda item:item[0],reverse=True)
    for _weight,group_index in values[limit:]:
        removed.append(group_index)
    kept=values[:limit]
    total=sum(weight for weight,_group_index in kept)
    if total<=1e-10:
        return removed,[]
    return removed,[(group_index,weight/total) for weight,group_index in kept]


def reference_weight_names(reference):
    return {group.name.lower() for group in reference.vertex_groups}


def armature_bone_names(armature):
    if not armature or armature.type!='ARMATURE':
        return set()
    return {bone.name.lower() for bone in armature.data.bones}


def canonical_bone_names(armature):
    if not armature or armature.type!='ARMATURE':
        return {}
    return {bone.name.lower():bone.name for bone in armature.data.bones}


def bone_match_stats(reference_names, armature_names):
    """Number of matching bones and the sorted list of the DayZ bones that are missing."""
    expected={item.lower() for item in reference_names}
    bones={item.lower() for item in armature_names}
    missing=sorted(expected-bones)
    return len(expected)-len(missing),missing


def is_foreign_deform_group(name, reference_names, armature_names):
    """Whether a group can safely be removed before the DayZ weight transfer.

    Reference groups are always old DayZ weights to be replaced. Other groups are removed only when
    they match a bone name of an attached armature; named selections like ``hiddenSelection`` stay.
    """
    normalized=name.lower()
    allowed={item.lower() for item in reference_names}
    bones={item.lower() for item in armature_names}
    return normalized in allowed or (bool(bones) and normalized in bones)


# ------------------------------------------------------------------------------------ helpers

def _bbox_world(obj):
    pts=[obj.matrix_world @ Vector(c) for c in obj.bound_box]
    mn=Vector((min(p.x for p in pts),min(p.y for p in pts),min(p.z for p in pts)))
    mx=Vector((max(p.x for p in pts),max(p.y for p in pts),max(p.z for p in pts)))
    return mn,mx,(mn+mx)*0.5,mx-mn

def _bbox_world_objects(objects):
    pts=[]
    for obj in objects:
        if not obj or obj.type!='MESH':
            continue
        pts.extend(obj.matrix_world @ Vector(c) for c in obj.bound_box)
    if not pts:
        return None
    mn=Vector((min(p.x for p in pts),min(p.y for p in pts),min(p.z for p in pts)))
    mx=Vector((max(p.x for p in pts),max(p.y for p in pts),max(p.z for p in pts)))
    return mn,mx,(mn+mx)*0.5,mx-mn

def _clothing_source_group(target):
    """Returns all parts of one imported clothing asset.

    An imported OBJ/FBX is often split into dozens of objects. The batch ID makes sure
    Auto Fit works on the whole model even when the UI pointer is on just one part.
    """
    if not target or target.type!='MESH':
        return []
    # The working copy made by AUTO FIT + WEIGHT is a separate asset. Older
    # versions inherited the original import batch and on the next click deformed
    # the original and all previous _DAYZ copies at once; exactly that produced
    # the seemingly "unfitted" double sleeves in the viewport.
    work_batch=target.get('dayz_clothing_working_batch','')
    if work_batch:
        objs=[o for o in bpy.data.objects if o.type=='MESH' and o.get('dayz_clothing_working_batch','')==work_batch]
        return objs or [target]
    if target.get('dayz_clothing_working',False):
        return [target]
    batch=target.get('dayz_clothing_import_batch','')
    if batch:
        objs=[o for o in bpy.data.objects if o.type=='MESH' and o.get('dayz_clothing_import_batch','')==batch and not o.get('dayz_clothing_working',False)]
        if objs:
            return objs
    return [target]

def _fresh_clothing_source(target):
    """Returns the untouched import from which a new working copy is to be made.

    `clothing_target` deliberately points at the `_DAYZ` result after Auto Fit, so that
    Weight Paint can be tested on it. But the next Auto Fit must not run on
    this already transformed copy, otherwise scale/pose gets applied repeatedly.
    """
    if not target or target.type!='MESH':
        return target
    if not target.get('dayz_clothing_working',False):
        return target
    batch=target.get('dayz_clothing_import_batch','')
    if not batch:
        return target
    originals=[o for o in bpy.data.objects if o.type=='MESH'
               and o.get('dayz_clothing_import_batch','')==batch
               and not o.get('dayz_clothing_working',False)]
    if not originals:
        return target
    def volume(obj):
        try:
            dim=_bbox_world(obj)[3]
            return dim.x*dim.y*dim.z
        except Exception:
            return 0.0
    return max(originals,key=volume)

def _hide_stale_working_copies(target):
    """Hides only the old copies of the same import that the plugin made.

    It is reversible (Outliner/Alt-H) and fixes a view where the original
    mesh and several old `_DAYZ` results from earlier clicks lie on top of each other.
    """
    if not target or target.type!='MESH' or target.get('dayz_clothing_working',False):
        return 0
    batch=target.get('dayz_clothing_import_batch','')
    if not batch:
        return 0
    hidden=0
    for obj in bpy.data.objects:
        if obj.type!='MESH' or obj==target:
            continue
        if obj.get('dayz_clothing_import_batch','')==batch and obj.get('dayz_clothing_working',False):
            obj.hide_viewport=True
            obj.hide_set(True)
            hidden+=1
    return hidden

def _hide_source_parts_after_work_copy(parts):
    """After a successful fit, leaves only the resulting working copy in the viewport.

    The original is not deleted; it stays safely in the Outliner for a new attempt, but
    it must not lie visually over the resulting model and look like its duplicate.
    """
    hidden=0
    for obj in parts:
        if obj and obj.type=='MESH':
            obj.hide_viewport=True
            obj.hide_set(True)
            hidden+=1
    return hidden

def _apply_world_group_transform(objects, center, factor, delta):
    # One shared world transform keeps the relative position of all parts.
    M = Matrix.Translation(delta) @ Matrix.Translation(center) @ Matrix.Scale(factor,4) @ Matrix.Translation(-center)
    for obj in objects:
        obj.matrix_world = M @ obj.matrix_world

def _set_clothing_rest_forward_offset(objects, ref, offset):
    """Sets the absolute REST offset along the local forward direction of the DayZ body."""
    if not ref: return 0
    # On import, a DayZ P3D is converted into Blender so that the front of the character is
    # local -Y. The stored value keeps the offset from accumulating when the fit is repeated.
    forward=(ref.matrix_world.to_3x3() @ Vector((0,-1,0))).normalized()
    changed=0
    for obj in objects:
        if not obj or obj.type!='MESH' or obj==ref: continue
        previous=float(obj.get('dayz_rest_forward_offset',0.0))
        delta=forward*(float(offset)-previous)
        if delta.length>1e-9: obj.matrix_world=Matrix.Translation(delta) @ obj.matrix_world
        obj['dayz_rest_forward_offset']=float(offset); changed+=1
    return changed

def _bbox_points(points):
    if not points: return None
    mn=Vector((min(p.x for p in points),min(p.y for p in points),min(p.z for p in points)))
    mx=Vector((max(p.x for p in points),max(p.y for p in points),max(p.z for p in points)))
    return mn,mx,(mn+mx)*0.5,mx-mn

def _reference_region_bbox(ref, clothing_type):
    wanted={n.lower() for n in CLOTHING_REGION_GROUPS.get(clothing_type,())}
    if not wanted: return _bbox_world(ref)
    idx={g.index:g.name.lower() for g in ref.vertex_groups}
    pts=[]
    for v in ref.data.vertices:
        if any(idx.get(g.group) in wanted and g.weight>0.02 for g in v.groups):
            pts.append(ref.matrix_world @ v.co)
    return _bbox_points(pts) or _bbox_world(ref)

def _find_builtin_reference():
    o=bpy.data.objects.get(BUILTIN_SKELETON_OBJECT)
    if o and o.type=='MESH': return o
    for o in bpy.data.objects:
        if o.get('dayz_builtin_clothing_reference',False) and o.type=='MESH': return o
    return None

def _weight_decode(value):
    if value==0: return 0.0
    if value==1: return 1.0
    return max(0.0,1.0-(value-1)/255.0)

def _create_reference_object(lod, collection):
    """Blender object of the reference body LOD: points, faces, materials and the bone weights."""
    from . import materials
    verts=[(p[0],p[2],p[1]) for p in lod.points]
    mesh=bpy.data.meshes.new(BUILTIN_SKELETON_OBJECT+'_Mesh')
    mesh.from_pydata(verts,[],[list(face.vertices) for face in lod.faces])
    mesh.update()
    obj=bpy.data.objects.new(BUILTIN_SKELETON_OBJECT,mesh)
    collection.objects.link(obj)
    slots={}
    for index,face in enumerate(lod.faces):
        key=(face.texture or '',face.material or '')
        if not any(key): continue
        if key not in slots:
            mesh.materials.append(materials.unique_material(*key)); slots[key]=len(mesh.materials)-1
        mesh.polygons[index].material_index=slots[key]
    for selection in lod.selections:
        group=obj.vertex_groups.new(name=selection.name)
        by_weight={}
        for index,value in enumerate(bytes(selection.point_weights)[:len(verts)]):
            if value: by_weight.setdefault(value,[]).append(index)
        for value,indices in by_weight.items():
            group.add(indices,_weight_decode(value),'REPLACE')
    return obj

def _ensure_builtin_reference(context, visible=True):
    existing=_find_builtin_reference()
    if existing:
        existing.hide_viewport=not visible
        existing.hide_set(not visible)
        return existing
    from . import library, p3d
    from .vanilla_clothing import REFERENCE_FILE
    library.require('clothing_reference')
    path=library.path(REFERENCE_FILE)
    model=p3d.read_p3d(path)
    lod=next((l for l in model.lods if p3d.lod_type(l.resolution)=='RESOLUTION'), model.lods[0] if model.lods else None)
    if not lod: raise RuntimeError('The clothing reference body has no usable LOD; rebuild it in the vanilla library')
    coll=ensure_collection(BUILTIN_SKELETON_COLLECTION)
    obj=_create_reference_object(lod,coll)
    obj['dayz_builtin_clothing_reference']=True
    obj['dayz_do_not_export']=True
    obj.display_type='WIRE'
    obj.show_in_front=True
    obj.hide_render=True
    obj.hide_viewport=not visible
    obj.hide_set(not visible)
    return obj

def _resolved_clothing_reference(context, d, visible=False):
    if d.use_builtin_reference:
        return _ensure_builtin_reference(context,visible=visible)
    return d.reference

def _active_only(context,obj):
    bpy.ops.object.select_all(action='DESELECT')
    obj.select_set(True)
    context.view_layer.objects.active=obj

def _duplicate_mesh_object(obj, collection, suffix='_DAYZ'):
    new=obj.copy(); new.data=obj.data.copy(); new.name=obj.name+suffix
    collection.objects.link(new)
    return new

def _join_working_parts(context, objects, name):
    meshes=[o for o in objects if o and o.type=='MESH']
    if not meshes:return None
    bpy.ops.object.select_all(action='DESELECT')
    for o in meshes:o.select_set(True)
    context.view_layer.objects.active=meshes[0]
    bpy.ops.object.join()
    meshes[0].name=name
    return meshes[0]

def _fit_objects_to_reference(objects, ref, strength=1.0, margin=1.02, clothing_type='JACKET', by_preset=True):
    """Aligns the whole imported clothing asset onto the DayZ reference as one unit.

    Important: an OBJ/FBX often contains many separate mesh objects. All
    parts are therefore measured together and get one shared world transform.
    """
    objects=[o for o in objects if o and o.type=='MESH' and o!=ref]
    bb=_bbox_world_objects(objects)
    if not objects or not bb:
        return 1.0, Vector((0,0,0))
    smn,smx,sc,sd=bb
    rmn,rmx,rc,rd=(_reference_region_bbox(ref,clothing_type) if by_preset else _bbox_world(ref))
    eps=1e-8

    rz=rd.z/max(sd.z,eps)
    rx=rd.x/max(sd.x,eps)
    ry=rd.y/max(sd.y,eps)
    ratios=[r for r in (rz,rx,ry) if r>eps and math.isfinite(r)]
    if clothing_type in {'JACKET','SHIRT','VEST','BACKPACK','PANTS'}:
        # For clothing worn on the body, height is the most reliable. Width only corrects
        # extreme imports; the scale stays uniform.
        secondary=sorted([rx,ry], key=lambda r: abs(math.log(max(r,eps))))[0]
        uniform=(rz*0.82 + secondary*0.18)
    else:
        uniform=sorted(ratios)[len(ratios)//2] if ratios else 1.0

    factor=(1.0*(1.0-strength) + uniform*strength) * margin

    # First scale the whole asset around its shared centre.
    _apply_world_group_transform(objects, sc, factor, Vector((0,0,0)))
    smn,smx,sc,sd=_bbox_world_objects(objects)

    # X/Y centring on the matching region of the reference. The anchors in Z determine
    # the actual place of the clothing on the body, not the centre of the whole character.
    delta=Vector((rc.x-sc.x, rc.y-sc.y, rc.z-sc.z))
    if clothing_type in {'JACKET','SHIRT','VEST'}:
        # Neck/shoulders: the top edge of the jacket should sit at the top edge of the torso region.
        delta.z = rmx.z - smx.z
    elif clothing_type=='BACKPACK':
        delta.z = rmx.z - smx.z
    elif clothing_type=='PANTS':
        delta.z = rmx.z - smx.z
    elif clothing_type=='BOOTS':
        delta.z = rmn.z - smn.z
    elif clothing_type in {'HEADGEAR','MASK'}:
        delta.z = rmx.z - smx.z

    _apply_world_group_transform(objects, Vector((0,0,0)), 1.0, delta)
    return factor, delta

def _fit_object_to_reference(obj, ref, strength=1.0, margin=1.02, clothing_type='JACKET', by_preset=True):
    return _fit_objects_to_reference([obj], ref, strength, margin, clothing_type, by_preset)

def _reference_group_center(ref, names, min_weight=0.05):
    """Weighted world-space centre of one or more DayZ weight groups."""
    wanted={n.lower() for n in names}
    gnames={g.index:g.name.lower() for g in ref.vertex_groups}
    total=0.0
    acc=Vector((0.0,0.0,0.0))
    for v in ref.data.vertices:
        w=0.0
        for ge in v.groups:
            if gnames.get(ge.group) in wanted and ge.weight>=min_weight:
                w=max(w,float(ge.weight))
        if w>0.0:
            acc += (ref.matrix_world @ v.co) * w
            total += w
    return (acc/total) if total>1e-8 else None

def _smoothstep(a,b,x):
    if abs(b-a)<1e-8:
        return 1.0 if x>=b else 0.0
    t=max(0.0,min(1.0,(x-a)/(b-a)))
    return t*t*(3.0-2.0*t)

def _mesh_boundary_loops_world(obj):
    """Returns the open boundary components of the mesh in world space.

    On clothing, the cuffs are typically small open edges at the sides. Unlike
    a purely spatial heuristic, this does not catch the bottom hem of a jacket or its lapels.
    """
    if not obj or obj.type!='MESH' or not obj.data.polygons:
        return []
    edge_use={}
    for poly in obj.data.polygons:
        vs=list(poly.vertices)
        for i,a in enumerate(vs):
            b=vs[(i+1)%len(vs)]
            e=(a,b) if a<b else (b,a)
            edge_use[e]=edge_use.get(e,0)+1
    badj={}
    for (a,b),cnt in edge_use.items():
        if cnt!=1:
            continue
        badj.setdefault(a,set()).add(b)
        badj.setdefault(b,set()).add(a)
    seen=set(); loops=[]
    mw=obj.matrix_world
    for seed in badj:
        if seed in seen:
            continue
        stack=[seed]; seen.add(seed); comp=[]
        while stack:
            v=stack.pop(); comp.append(v)
            for n in badj.get(v,()):
                if n not in seen:
                    seen.add(n); stack.append(n)
        if len(comp)<6:
            continue
        pts=[mw @ obj.data.vertices[i].co for i in comp]
        cen=sum(pts,Vector((0,0,0)))/len(pts)
        mn=Vector((min(p.x for p in pts),min(p.y for p in pts),min(p.z for p in pts)))
        mx=Vector((max(p.x for p in pts),max(p.y for p in pts),max(p.z for p in pts)))
        loops.append({'obj':obj,'verts':comp,'points':pts,'center':cen,'dims':mx-mn})
    return loops


def _dijkstra_mesh_world(obj, seeds):
    """Geodesic distance along the mesh edges from the seed vertices."""
    import heapq
    n=len(obj.data.vertices)
    adj=[[] for _ in range(n)]
    mw=obj.matrix_world
    wpos=[mw @ v.co for v in obj.data.vertices]
    for e in obj.data.edges:
        a,b=e.vertices
        w=(wpos[a]-wpos[b]).length
        adj[a].append((b,w)); adj[b].append((a,w))
    inf=float('inf'); dist=[inf]*n
    heap=[]
    for s in seeds:
        if 0<=s<n and dist[s]>0.0:
            dist[s]=0.0; heapq.heappush(heap,(0.0,s))
    while heap:
        d,u=heapq.heappop(heap)
        if d!=dist[u]:
            continue
        for v,w in adj[u]:
            nd=d+w
            if nd<dist[v]:
                dist[v]=nd; heapq.heappush(heap,(nd,v))
    return dist,wpos


def _reference_arm_landmarks(ref, side):
    """Returns the shoulder/elbow/wrist from the DayZ weight groups.

    Uses the DayZ joint helper groups directly. The previous estimate between the centres of
    `arm` and `forearm` moved the elbow into the middle of the segments; on a jacket that made
    a broken or too short sleeve, even though the Blender rig showed it correctly.
    """
    rig_landmarks=_real_dayz_rig_landmarks(side)
    if rig_landmarks:
        return rig_landmarks
    prefix='left' if side=='L' else 'right'
    sh=_reference_group_center(ref,(prefix+'shoulder',)) or _reference_group_center(ref,(prefix+'arm',))
    upper=_reference_group_center(ref,(prefix+'arm',))
    fore=_reference_group_center(ref,(prefix+'forearm',))
    elbow_joint=_reference_group_center(ref,(prefix+'elbowextra',))
    wrist_joint=_reference_group_center(ref,(prefix+'wristextra',))
    hand=_reference_group_center(ref,(prefix+'hand',prefix+'forearm'))
    wrist=wrist_joint or hand
    if sh is None or wrist is None:
        return None
    if elbow_joint is not None:
        elbow=elbow_joint
    elif upper is not None and fore is not None:
        elbow=(upper+fore)*0.5
    else:
        elbow=sh.lerp(wrist,0.52)
    if (elbow-sh).length<1e-5 or (wrist-elbow).length<1e-5:
        elbow=sh.lerp(wrist,0.52)
    return sh,elbow,wrist


def _reference_arm_radius_profile(ref, side, bins=16):
    """Estimate of the radius of the actual DayZ arm along shoulder->elbow->wrist.

    Uses the vertices of the shoulder/arm/forearm/hand weight groups. The result serves
    as a safety envelope: after the fit, the sleeve must not sink into the body.
    """
    lm=_reference_arm_landmarks(ref,side)
    if not lm:return None
    sh,el,wr=lm
    prefix='left' if side=='L' else 'right'
    wanted={prefix+'shoulder',prefix+'arm',prefix+'armroll',prefix+'forearm',prefix+'forearmroll',prefix+'hand',prefix+'wristextra'}
    gnames={g.index:g.name.lower() for g in ref.vertex_groups}
    samples=[[] for _ in range(max(4,int(bins)))]
    upper=(el-sh).length; lower=(wr-el).length; total=max(upper+lower,1e-6)
    for v in ref.data.vertices:
        w=0.0
        for ge in v.groups:
            if gnames.get(ge.group) in wanted:
                w=max(w,float(ge.weight))
        if w<0.03:continue
        p=ref.matrix_world @ v.co
        t1,c1=_closest_segment_param(p,sh,el); t2,c2=_closest_segment_param(p,el,wr)
        d1=(p-c1).length; d2=(p-c2).length
        if d1<=d2:
            arc=t1*upper; rad=d1
        else:
            arc=upper+t2*lower; rad=d2
        k=min(len(samples)-1,max(0,int((arc/total)*(len(samples)-1))))
        if rad>1e-6:samples[k].append(rad)
    # robust upper quantile; empty bins are interpolated from the nearest values
    vals=[]
    for arr in samples:
        if arr:
            arr=sorted(arr); vals.append(arr[min(len(arr)-1,int(len(arr)*0.82))])
        else: vals.append(None)
    fallback=max(total*0.045,0.025)
    for i,v in enumerate(vals):
        if v is not None:continue
        nearest=[(abs(i-j),x) for j,x in enumerate(vals) if x is not None]
        vals[i]=min(nearest,key=lambda q:q[0])[1] if nearest else fallback
    return {'landmarks':lm,'radii':vals,'upper':upper,'lower':lower,'total':total}

def _profile_radius(profile, segment, t):
    if not profile:return 0.0
    arc=(t*profile['upper']) if segment==0 else (profile['upper']+t*profile['lower'])
    u=max(0.0,min(1.0,arc/max(profile['total'],1e-6)))
    vals=profile['radii']; x=u*(len(vals)-1); i=int(x); j=min(len(vals)-1,i+1); f=x-i
    return vals[i]*(1.0-f)+vals[j]*f

def _perpendicular_fallback(axis):
    a=axis.normalized() if axis.length>1e-8 else Vector((1,0,0))
    up=Vector((0,0,1))
    if abs(a.dot(up))>0.92:up=Vector((0,1,0))
    p=a.cross(up)
    return p.normalized() if p.length>1e-8 else Vector((0,1,0))


def _fit_sleeves_to_reference(objects, ref, strength=1.0):
    """3-point sleeve fit: shoulder -> elbow -> wrist.

    Since v1.4.6 it no longer guesses the sleeve from a spatial tube. It looks for the cuff as
    an actual open boundary loop of the main garment mesh; the sleeve region is then
    bounded by the geodesic distance over the topology. Only the vertices connected
    to the found cuff up to the shoulder are transformed. The torso, lapels and bottom hem thus
    stay outside the mask. The sleeve bends over two segments to the DayZ elbow and hand.
    """
    objects=[o for o in objects if o and o.type=='MESH' and o!=ref]
    if not objects or not ref or strength<=0.0:
        return []
    bb=_bbox_world_objects(objects)
    if not bb:
        return []
    mn,mx,center,dims=bb

    # Main clothing piece: the most polygons/vertices. For marketplace OBJs this
    # filters out zips, snaps, buckles and other separate small parts.
    main=max(objects,key=lambda o:(len(o.data.polygons),len(o.data.vertices)))
    loops=_mesh_boundary_loops_world(main)
    if not loops:
        return []

    results=[]
    for side in ('L','R'):
        lm=_reference_arm_landmarks(ref,side)
        if not lm:
            continue
        shoulder,elbow,wrist=lm
        sign=-1.0 if shoulder.x<center.x else 1.0
        arm_len=(elbow-shoulder).length+(wrist-elbow).length
        if arm_len<1e-5:
            continue

        # Cuff = a small open loop on the correct side which, after the
        # global Auto Fit, is closest to the DayZ wrist. Large bottom/neck hems
        # are penalized by their size and position near the body centre.
        candidates=[]
        for lp in loops:
            c=lp['center']; ld=lp['dims']
            lat=(c.x-center.x)*sign
            if lat <= max(dims.x*0.12,1e-5):
                continue
            loop_size=max(ld.x,ld.y,ld.z)
            if loop_size>max(dims.x,dims.z)*0.38:
                continue
            # it must not be extremely close to the torso centre
            center_pen=max(0.0, dims.x*0.30-lat)
            score=(c-wrist).length + loop_size*0.55 + center_pen*3.0
            candidates.append((score,lp))
        if not candidates:
            continue
        candidates.sort(key=lambda x:x[0])
        cuff_loop=candidates[0][1]
        cuff=cuff_loop['center']

        # Geodesics from the actual cuff over the main mesh.
        dist,wpos=_dijkstra_mesh_world(main,cuff_loop['verts'])
        # The shoulder seed is searched only on the correct side and around the DayZ shoulder.
        eligible=[]
        for i,p in enumerate(wpos):
            lat=(p.x-center.x)*sign
            if lat < dims.x*0.08:
                continue
            eligible.append(((p-shoulder).length,i))
        if not eligible:
            continue
        eligible.sort(key=lambda x:x[0])
        shoulder_idx=eligible[0][1]
        path_len=dist[shoulder_idx]
        if not math.isfinite(path_len) or path_len<1e-5:
            continue
        source_shoulder=wpos[shoulder_idx]

        # The source centerline is taken shoulder->cuff. The geodesic progress, however,
        # decides which vertices really belong to the sleeve, so the torso is not dragged along.
        src_axis=cuff-source_shoulder
        src_len=src_axis.length
        if src_len<1e-5:
            continue
        src_dir=src_axis.normalized()
        upper_len=(elbow-shoulder).length
        lower_len=(wrist-elbow).length
        elbow_t=upper_len/max(upper_len+lower_len,1e-8)

        # Sleeve radius is estimated from the boundary loop; we leave a safe margin.
        cuff_r=[]
        for p in cuff_loop['points']:
            rel=p-cuff
            cuff_r.append(rel.length)
        cuff_radius=max((sum(cuff_r)/len(cuff_r) if cuff_r else 0.0), arm_len*0.035)
        max_rad=max(cuff_radius*4.5,arm_len*0.16)

        moved=0; max_w=0.0
        mw=main.matrix_world; inv=mw.inverted()
        for v in main.data.vertices:
            i=v.index; d=dist[i]
            if not math.isfinite(d) or d>path_len*1.08:
                continue
            p=wpos[i]
            # progress 0 shoulder -> 1 cuff
            t=1.0-max(0.0,min(1.0,d/path_len))
            # The geodesics alone may reach a little into the torso at the seam. We add
            # a lateral and a radial safeguard against the chest/lapels.
            lat=(p.x-center.x)*sign
            if lat < dims.x*(0.055+0.11*(1.0-t)):
                continue
            src_c=source_shoulder.lerp(cuff,t)
            radial=p-src_c
            # remove the axial component; the target centerline determines that one
            radial=radial-src_dir*radial.dot(src_dir)
            if radial.length>max_rad*(1.35-0.35*t):
                continue

            if t<=elbow_t:
                u=t/max(elbow_t,1e-8)
                dst_c=shoulder.lerp(elbow,u)
                dst_dir=(elbow-shoulder).normalized()
            else:
                u=(t-elbow_t)/max(1.0-elbow_t,1e-8)
                dst_c=elbow.lerp(wrist,u)
                dst_dir=(wrist-elbow).normalized()
            q=src_dir.rotation_difference(dst_dir)
            mapped=dst_c + (q @ radial)

            # A soft ramp at the shoulder itself, full fit for the rest of the sleeve.
            seam=_smoothstep(0.00,0.16,t)
            w=max(0.0,min(1.0,seam*strength))
            if w<=0.001:
                continue
            v.co=inv @ p.lerp(mapped,w)
            moved+=1; max_w=max(max_w,w)
        main.data.update()

        # Small separate parts (zips/snaps) are deliberately not deformed in 1.4.6.
        # It is safer to leave them than to deform the whole model again with a bad
        # spatial mask. Later they can be snapped with nearest-surface.
        results.append((side,moved,0.0,src_len,arm_len,max_w))
    return results



# -----------------------------------------------------------------------------
# Manual / reliable sleeve fit (v1.4.7)
# -----------------------------------------------------------------------------
SLEEVE_GROUPS = {'L':'DAYZ_SLEEVE_L', 'R':'DAYZ_SLEEVE_R'}
SLEEVE_MARKERS = {
    'L': ('DZ_SRC_L_RAMENO','DZ_SRC_L_LOKET','DZ_SRC_L_ZAPESTI'),
    'R': ('DZ_SRC_R_RAMENO','DZ_SRC_R_LOKET','DZ_SRC_R_ZAPESTI'),
}

def _marker(name):
    return bpy.data.objects.get(name)

def _create_or_move_empty(name, pos, collection=None):
    o=bpy.data.objects.get(name)
    if o is None:
        o=bpy.data.objects.new(name,None)
        o.empty_display_type='SPHERE'
        o.empty_display_size=0.035
        (collection or bpy.context.scene.collection).objects.link(o)
    o.location=pos
    o.hide_viewport=False
    o.hide_set(False)
    return o

def _nearest_world_vertex(obj, point, side_sign=None, center_x=0.0):
    mw=obj.matrix_world
    best=None
    for v in obj.data.vertices:
        p=mw @ v.co
        if side_sign is not None and (p.x-center_x)*side_sign < 0.0:
            continue
        d=(p-point).length_squared
        if best is None or d<best[0]: best=(d,p)
    return best[1] if best else point.copy()

def _ensure_sleeve_markers(objects, ref):
    objs=[o for o in objects if o and o.type=='MESH' and o!=ref]
    if not objs or not ref: return False
    main=max(objs,key=lambda o:(len(o.data.polygons),len(o.data.vertices)))
    bb=_bbox_world_objects(objs)
    cx=bb[2].x if bb else main.matrix_world.translation.x
    coll=bpy.data.collections.get('DayZ Sleeve Markers')
    if coll is None:
        coll=bpy.data.collections.new('DayZ Sleeve Markers')
        bpy.context.scene.collection.children.link(coll)
    for side in ('L','R'):
        lm=_reference_arm_landmarks(ref,side)
        if not lm: continue
        sh,el,wr=lm
        sign=-1.0 if sh.x<cx else 1.0
        guesses=[_nearest_world_vertex(main,x,sign,cx) for x in (sh,el,wr)]
        for name,pos in zip(SLEEVE_MARKERS[side],guesses):
            _create_or_move_empty(name,pos,coll)
    return True


# -----------------------------------------------------------------------------
# Automatic sleeve helper zone (v1.4.9)
# -----------------------------------------------------------------------------
SLEEVE_HELPERS = {'L':'DZ_AUTO_RUKAV_LEVY', 'R':'DZ_AUTO_RUKAV_PRAVY'}

def _remove_object_if_exists(name):
    o=bpy.data.objects.get(name)
    if o:
        bpy.data.objects.remove(o, do_unlink=True)

def _create_sleeve_helper_curve(side, points, radius):
    """Visible helper tube along the automatically found sleeve axis."""
    name=SLEEVE_HELPERS[side]
    _remove_object_if_exists(name)
    coll=bpy.data.collections.get('DayZ Sleeve Helper Zones')
    if coll is None:
        coll=bpy.data.collections.new('DayZ Sleeve Helper Zones')
        bpy.context.scene.collection.children.link(coll)
    cu=bpy.data.curves.new(name=name, type='CURVE')
    cu.dimensions='3D'; cu.resolution_u=1; cu.bevel_resolution=2
    cu.bevel_depth=max(0.005,float(radius)); cu.resolution_u=2
    sp=cu.splines.new('POLY'); sp.points.add(len(points)-1)
    for i,p in enumerate(points):
        sp.points[i].co=(p.x,p.y,p.z,1.0)
    obj=bpy.data.objects.new(name,cu); coll.objects.link(obj)
    obj.display_type='WIRE'; obj.show_in_front=True
    obj.hide_render=True
    obj['dayz_sleeve_helper']=side
    return obj

def _boundary_loop_length(loop):
    pts=loop.get('points') or []
    if len(pts)<2:return 0.0
    cen=loop['center']
    # For an unordered boundary component we use a robust estimate of its girth.
    return sum((p-cen).length for p in pts)/max(1,len(pts))

def _find_auto_cuff_loop(obj, side, center_x):
    loops=_mesh_boundary_loops_world(obj)
    if not loops:return None
    sign=-1.0 if side=='L' else 1.0
    # Careful: Blender/DayZ may have left/right from the character's view flipped relative to X.
    # First we try the side given by the reference marker, with a fallback below if needed.
    candidates=[]
    bb=_bbox_world(obj); width=max(bb[3].x,1e-6) if bb else 1.0
    for lp in loops:
        c=lp['center']; lateral=(c.x-center_x)*sign
        if lateral<=0: continue
        dims=lp['dims']; size=max(dims.x,dims.y,dims.z,1e-5)
        # The cuff is usually a small opening at the side. A large bottom hem gets a penalty.
        score=(abs(c.x-center_x)/width)*4.0 - size/width
        candidates.append((score,lp))
    if not candidates:
        # fallback: simply the loop furthest to the side on the given side
        for lp in loops:
            c=lp['center']; score=(c.x-center_x)*sign
            candidates.append((score,lp))
    return max(candidates,key=lambda x:x[0])[1] if candidates else None

def _mesh_adjacency(obj):
    adj=[set() for _ in obj.data.vertices]
    for e in obj.data.edges:
        a,b=e.vertices; adj[a].add(b); adj[b].add(a)
    return adj

def _mesh_vertex_components(obj):
    """Returns the topologically separate parts of one clothing mesh.

    A marketplace FBX is often exported as one object, but the sleeves in it
    are separate topological components. Those can be fitted more reliably than
    looking for the cuff among the neck opening, the jacket hem and all the accessories.
    """
    if not obj or obj.type!='MESH':
        return []
    adj=_mesh_adjacency(obj)
    seen=set(); components=[]
    for seed in range(len(adj)):
        if seed in seen:
            continue
        stack=[seed]; seen.add(seed); component=[]
        while stack:
            current=stack.pop(); component.append(current)
            for neighbour in adj[current]:
                if neighbour not in seen:
                    seen.add(neighbour); stack.append(neighbour)
        components.append(component)
    return components

def _commit_auto_sleeve_component(obj, side, ids, source_shoulder, source_wrist, target_len, helper_scale):
    """Stores a safely found separate sleeve as a group + markers."""
    points=[obj.matrix_world @ obj.data.vertices[i].co for i in ids]
    axis=source_wrist-source_shoulder
    if axis.length<1e-6:
        return None
    axis_dir=axis.normalized()
    mid=source_shoulder.lerp(source_wrist,0.5)
    radial=sorted(((point-(source_shoulder+axis_dir*(point-source_shoulder).dot(axis_dir))).length for point in points))
    radius=radial[min(len(radial)-1,max(0,int(len(radial)*0.80)))] if radial else target_len*0.05
    radius=max(target_len*0.040,min(radius,target_len*0.17))*float(helper_scale)
    coll=bpy.data.collections.get('DayZ Sleeve Markers')
    if coll is None:
        coll=bpy.data.collections.new('DayZ Sleeve Markers')
        bpy.context.scene.collection.children.link(coll)
    for name,pos in zip(SLEEVE_MARKERS[side],(source_shoulder,mid,source_wrist)):
        _create_or_move_empty(name,pos,coll)
    _create_sleeve_helper_curve(side,(source_shoulder,mid,source_wrist),radius)
    group=obj.vertex_groups.get(SLEEVE_GROUPS[side]) or obj.vertex_groups.new(name=SLEEVE_GROUPS[side])
    try:
        group.remove(list(range(len(obj.data.vertices))))
    except Exception:
        pass
    group.add(ids,1.0,'REPLACE')
    return {'count':len(ids),'shoulder':source_shoulder,'elbow':mid,'wrist':source_wrist,'radius':radius}

def _find_disconnected_sleeve_component(obj, ref, side, helper_scale=1.25):
    """Finds a separate sleeve by the DayZ shoulder and wrist, without boundary loops."""
    landmarks=_reference_arm_landmarks(ref,side)
    if not landmarks:
        return None
    target_shoulder,target_elbow,target_wrist=landmarks
    target_len=(target_shoulder-target_elbow).length+(target_elbow-target_wrist).length
    if target_len<1e-6:
        return None
    total=max(1,len(obj.data.vertices)); other='R' if side=='L' else 'L'
    other_ids=set(_group_vertex_weights(obj,SLEEVE_GROUPS[other]))
    candidates=[]
    for ids in _mesh_vertex_components(obj):
        # If the sleeve is a separate OBJ part, it naturally makes up 100 % of its vertices.
        # The original 45 % limit rejected such sleeves for no reason. The following
        # checks of length, ends and radius still safely tell it apart from the torso.
        if len(ids)<20:
            continue
        if other_ids and len(other_ids & set(ids))>len(ids)*0.20:
            continue
        points=[obj.matrix_world @ obj.data.vertices[i].co for i in ids]
        count=max(4,min(24,len(ids)//12))
        sh_near=sorted(points,key=lambda point:(point-target_shoulder).length_squared)[:count]
        wr_near=sorted(points,key=lambda point:(point-target_wrist).length_squared)[:count]
        source_shoulder=sum(sh_near,Vector((0,0,0)))/len(sh_near)
        source_wrist=sum(wr_near,Vector((0,0,0)))/len(wr_near)
        source_len=(source_wrist-source_shoulder).length
        ratio=source_len/target_len
        if ratio<0.42 or ratio>1.65:
            continue
        endpoint_error=((source_shoulder-target_shoulder).length+(source_wrist-target_wrist).length)/target_len
        axis=source_wrist-source_shoulder
        if axis.length<1e-6:
            continue
        # A separate sleeve has the vast majority of its points near its own axis;
        # a flat torso part or a pocket is reliably rejected by this.
        unit=axis.normalized()
        radii=sorted(((point-(source_shoulder+unit*(point-source_shoulder).dot(unit))).length for point in points))
        radius=radii[min(len(radii)-1,max(0,int(len(radii)*0.80)))]
        if radius>target_len*0.23:
            continue
        score=endpoint_error+abs(math.log(max(ratio,1e-6)))+radius/target_len
        candidates.append((score,ids,source_shoulder,source_wrist))
    if not candidates:
        return None
    _score,ids,source_shoulder,source_wrist=min(candidates,key=lambda item:item[0])
    return _commit_auto_sleeve_component(obj,side,ids,source_shoulder,source_wrist,target_len,helper_scale)


def _find_sleeve_by_reference_corridor(obj, ref, side, helper_scale=1.25):
    """Fallback for a closed or welded sleeve without a boundary loop.

    Some OBJ/FBX jackets have the sleeve as watertight geometry or have it
    welded into the torso. After the basic global fit we therefore select only the vertices
    in a narrow corridor around the matching DayZ arm. The selection is also kept on the
    side of the body and in one topological component from the wrist, so that the chest
    or back does not get into the group.
    """
    landmarks=_reference_arm_landmarks(ref,side)
    if not landmarks or not obj or obj.type!='MESH':
        return None
    target_shoulder,target_elbow,target_wrist=landmarks
    target_len=(target_shoulder-target_elbow).length+(target_elbow-target_wrist).length
    if target_len<1e-6:
        return None
    refbb=_bbox_world(ref)
    ref_center=refbb[2] if refbb else ref.matrix_world.translation
    side_sign=-1.0 if target_wrist.x<ref_center.x else 1.0
    # Wide enough for a loose cut, but narrow relative to the torso. For an arm hanging
    # down, the lateral gate matters more than the distance from the axis itself.
    corridor=max(target_len*0.19, 0.025)
    lateral_gate=max(target_len*0.055, 0.010)
    world=[obj.matrix_world @ v.co for v in obj.data.vertices]
    allowed=set()
    wrist_seeds=[]
    for i,p in enumerate(world):
        lateral=(p.x-ref_center.x)*side_sign
        if lateral<lateral_gate:
            continue
        _t0,c0=_closest_segment_param(p,target_shoulder,target_elbow)
        _t1,c1=_closest_segment_param(p,target_elbow,target_wrist)
        if min((p-c0).length,(p-c1).length)>corridor:
            continue
        allowed.add(i)
        if (p-target_wrist).length<=corridor*1.35:
            wrist_seeds.append(i)
    if len(allowed)<20 or not wrist_seeds:
        return None
    # Only the contiguous part touching the cuff/wrist remains.
    adj=_mesh_adjacency(obj)
    stack=list(wrist_seeds); keep=set(stack)
    while stack:
        current=stack.pop()
        for neighbour in adj[current]:
            if neighbour in allowed and neighbour not in keep:
                keep.add(neighbour); stack.append(neighbour)
    if len(keep)<20:
        return None
    n=max(8,min(48,len(keep)//12))
    sh_ids=sorted(keep,key=lambda i:(world[i]-target_shoulder).length_squared)[:n]
    wr_ids=sorted(keep,key=lambda i:(world[i]-target_wrist).length_squared)[:n]
    source_shoulder=sum((world[i] for i in sh_ids),Vector((0,0,0)))/len(sh_ids)
    source_wrist=sum((world[i] for i in wr_ids),Vector((0,0,0)))/len(wr_ids)
    source_len=(source_wrist-source_shoulder).length
    if source_len<target_len*0.35 or source_len>target_len*1.9:
        return None
    axis=(source_wrist-source_shoulder).normalized()
    radial=sorted(((world[i]-(source_shoulder+axis*(world[i]-source_shoulder).dot(axis))).length for i in keep))
    radius=radial[min(len(radial)-1,max(0,int(len(radial)*0.80)))] if radial else 0.0
    if radius>target_len*0.30:
        return None
    return _commit_auto_sleeve_component(obj,side,list(keep),source_shoulder,source_wrist,target_len,helper_scale)

def _auto_source_sleeve(obj, ref, side, helper_scale=1.25):
    """Automatically finds one sleeve without a manual selection.

    Procedure: finds a boundary loop at the side (the cuff), measures the geodesic distance from it
    over the mesh and stops growing at the side edge of the torso. Stores the result in DAYZ_SLEEVE_L/R,
    creates the source markers and a visible helper tube.
    """
    if not obj or obj.type!='MESH' or not ref:return None
    # First prefer an actually separated sleeve component. That solves exactly
    # the cases where the body, jacket and sleeves end up in a single object on import.
    detached=_find_disconnected_sleeve_component(obj,ref,side,helper_scale)
    if detached:
        return detached
    bb=_bbox_world(obj)
    if not bb:return None
    mn,mx,c,dims=bb
    lm=_reference_arm_landmarks(ref,side)
    if not lm:return None
    rsh,rel,rwr=lm
    # Determine which X side of the source model matches the DayZ side, by the reference.
    refbb=_bbox_world(ref); rcx=refbb[2].x if refbb else ref.matrix_world.translation.x
    side_sign=-1.0 if rwr.x<rcx else 1.0

    # The cuff loop is chosen directly by the matching X side.
    loops=_mesh_boundary_loops_world(obj)
    if not loops:return None
    target_arm_len=(rsh-rel).length+(rel-rwr).length
    candidates=[]
    width=max(dims.x,1e-6)
    for lp in loops:
        cc=lp['center']; lat=(cc.x-c.x)*side_sign
        if lat<=0: continue
        size=max(lp['dims'].x,lp['dims'].y,lp['dims'].z,1e-5)
        # The cuff should be a small opening at the side and, after the basic scale, also close to
        # the DayZ wrist. The "most lateral" loop alone often picks a lapel, a strap
        # or the end of a foreign hand, and the rig then shoots the sleeve off the body.
        wrist_d=(cc-rwr).length/max(target_arm_len,1e-6)
        size_pen=size/max(width,target_arm_len,1e-6)
        score=(lat/width)*3.0 - size_pen*2.4 - wrist_d*3.2
        candidates.append((score,lp))
    if not candidates:return None
    cuff=max(candidates,key=lambda x:x[0])[1]
    seeds=cuff['verts']
    dist,wpos=_dijkstra_mesh_world(obj,seeds)
    # The source is already after the global fit, so the length of the DayZ arm is a good growth limit.
    max_len=max(target_arm_len*1.12, width*0.22)
    torso_gate=max(width*0.11, target_arm_len*0.14)

    # A candidate must be on the same side and must not get deep into the torso centre.
    ids=[]; weights={}
    for i,p in enumerate(wpos):
        gd=dist[i]
        if not math.isfinite(gd) or gd>max_len: continue
        lateral=(p.x-c.x)*side_sign
        # The distal part of the sleeve may be close to the centre (the sleeve hangs down), so
        # the lateral gate is tightened only at the shoulder end of the geodesic path.
        t=gd/max(max_len,1e-6)
        gate=torso_gate*_smoothstep(0.55,0.98,t)
        if lateral < gate: continue
        ids.append(i)
        # full weight at the cuff/middle of the sleeve, smooth fall-off at the shoulder
        w=1.0-_smoothstep(0.82,1.03,t)*0.40
        # The shoulder seam must actually follow the DayZ shoulder. The group is already
        # topologically limited to the sleeve, so there is no need to almost switch it off at the root.
        weights[i]=max(0.60,min(1.0,w))
    if len(ids)<20:return None

    # Keep only the connected component that actually contains the cuff seeds.
    allowed=set(ids); adj=_mesh_adjacency(obj); stack=[x for x in seeds if x in allowed]; keep=set(stack)
    while stack:
        u=stack.pop()
        for v in adj[u]:
            if v in allowed and v not in keep:
                keep.add(v); stack.append(v)
    if len(keep)<20:return None

    # Source axis: wrist = cuff. The shoulder is no longer searched as the furthest point
    # of the geodesics (on jackets with lapels that often creeps into the chest), but as the part
    # of the sleeve component closest to the actual DayZ shoulder after the global fit.
    cuff_center=cuff['center'].copy()
    ranked=sorted(keep,key=lambda i:(wpos[i]-rsh).length)
    near=ranked[:max(10,min(80,len(ranked)//18))]
    src_sh=sum((wpos[i] for i in near),Vector((0,0,0)))/max(1,len(near))
    shoulder_d=sum(dist[i] for i in near)/max(1,len(near))
    # Cut off everything that is geodesically past the shoulder. That keeps the sleeve group
    # from spilling over the armpit into the chest or back.
    cutoff=shoulder_d + max(target_arm_len*0.055, width*0.018)
    keep={i for i in keep if dist[i] <= cutoff}
    if len(keep)<20:return None
    # recompute the source shoulder after the cut
    ranked=sorted(keep,key=lambda i:(wpos[i]-rsh).length)
    near=ranked[:max(8,min(60,len(ranked)//20))]
    src_sh=sum((wpos[i] for i in near),Vector((0,0,0)))/max(1,len(near))
    shoulder_d=max(dist[i] for i in near) if near else cutoff
    mid=[i for i in keep if abs(dist[i]-shoulder_d*0.5)<max(shoulder_d*0.10,0.012)]
    src_el=(sum((wpos[i] for i in mid),Vector((0,0,0)))/len(mid)) if mid else cuff_center.lerp(src_sh,0.5)
    src_wr=cuff_center
    source_arm_len=(src_el-src_sh).length+(src_wr-src_el).length
    if source_arm_len<target_arm_len*0.38 or source_arm_len>target_arm_len*1.75:
        return None

    # The markers go in the direction shoulder -> elbow -> wrist.
    coll=bpy.data.collections.get('DayZ Sleeve Markers')
    if coll is None:
        coll=bpy.data.collections.new('DayZ Sleeve Markers'); bpy.context.scene.collection.children.link(coll)
    for name,pos in zip(SLEEVE_MARKERS[side],(src_sh,src_el,src_wr)):
        _create_or_move_empty(name,pos,coll)

    # The helper zone is only a visual confirmation of what the plugin considers the sleeve.
    # The radius is estimated from the cuff size and the sleeve length.
    cuff_r=max(cuff['dims'].x,cuff['dims'].y,cuff['dims'].z)*0.62
    radius=max(target_arm_len*0.045,cuff_r*0.9)*float(helper_scale)
    _create_sleeve_helper_curve(side,(src_sh,src_el,src_wr),radius)

    name=SLEEVE_GROUPS[side]
    vg=obj.vertex_groups.get(name) or obj.vertex_groups.new(name=name)
    try: vg.remove(list(range(len(obj.data.vertices))))
    except Exception: pass
    for i in keep:
        vg.add([i],weights.get(i,1.0),'REPLACE')
    return {'count':len(keep),'shoulder':src_sh,'elbow':src_el,'wrist':src_wr,'radius':radius}

def _auto_assign_both_sleeves(parts, ref, helper_scale=1.25, diagnostics=None):
    meshes=[o for o in parts if o and o.type=='MESH' and o!=ref]
    if not meshes:return None,None,None
    main=max(meshes,key=lambda o:(len(o.data.polygons),len(o.data.vertices)))
    # Sleeves may be separate mesh parts. So clean and evaluate
    # all parts, not just the largest torso object.
    for obj in meshes:
        for n in SLEEVE_GROUPS.values():
            vg=obj.vertex_groups.get(n)
            if vg: obj.vertex_groups.remove(vg)

    def sort_by_arm_proximity(side):
        lm=_reference_arm_landmarks(ref,side)
        if not lm:
            return [main]+[o for o in meshes if o!=main]
        mid=(lm[0]+lm[1]+lm[2])/3.0
        # Torso first: keeps the previous behaviour for a welded garment. Then
        # the separate parts in order by the centre of the DayZ arm.
        others=sorted((o for o in meshes if o!=main),key=lambda o:((_bbox_world(o)[2]-mid).length if _bbox_world(o) else 1e20))
        return [main]+others

    def find_for_side(side):
        tried=[]
        for obj in sort_by_arm_proximity(side):
            loops=len(_mesh_boundary_loops_world(obj))
            components=_mesh_vertex_components(obj)
            largest=max((len(x) for x in components),default=0)
            info=_auto_source_sleeve(obj,ref,side,helper_scale)
            if not info:
                info=_find_sleeve_by_reference_corridor(obj,ref,side,helper_scale)
            if info:
                if diagnostics is not None:
                    diagnostics.append(f'{side}: {obj.name} OK ({info["count"]} v)')
                info['object']=obj
                return info
            tried.append(f'{obj.name}[v{len(obj.data.vertices)}/loop{loops}/comp{len(components)}:{largest}]')
        if diagnostics is not None:
            diagnostics.append(f'{side}: no sleeve; '+', '.join(tried[:5]))
        return None

    left=find_for_side('L')
    right=find_for_side('R')
    # Resolve overlapping groups: a vertex should be in at most one sleeve.
    lw=set(_group_vertex_weights(left.get('object',main),SLEEVE_GROUPS['L'])) if left else set()
    rw=set(_group_vertex_weights(right.get('object',main),SLEEVE_GROUPS['R'])) if right else set()
    overlap=lw & rw
    if overlap and left.get('object',main)==right.get('object',main):
        sleeve_obj=left.get('object',main)
        lvg=sleeve_obj.vertex_groups.get(SLEEVE_GROUPS['L']); rvg=sleeve_obj.vertex_groups.get(SLEEVE_GROUPS['R'])
        refbb=_bbox_world(ref); rcx=refbb[2].x if refbb else 0.0
        lmk=_reference_arm_landmarks(ref,'L'); rmk=_reference_arm_landmarks(ref,'R')
        lsign=-1.0 if lmk and lmk[2].x<rcx else 1.0
        for i in overlap:
            p=sleeve_obj.matrix_world @ sleeve_obj.data.vertices[i].co
            # assign purely by the side relative to the centre of the source model
            sb=_bbox_world(main); cx=sb[2].x if sb else 0.0
            if (p.x-cx)*lsign>=0:
                try:rvg.remove([i])
                except:pass
            else:
                try:lvg.remove([i])
                except:pass
    return main,left,right


# -----------------------------------------------------------------------------
# -----------------------------------------------------------------------------
# Safe Pose Fit v3 (1.6.1)
# -----------------------------------------------------------------------------
# Important change from 1.6.0:
# - the torso is NEVER shrinkwrapped onto the body vertex by vertex (that destroyed the cut),
# - after the global scale/offset, only the actually detected sleeve groups are deformed,
# - small separate details are added only if most of their points lie near the sleeve,
# - no global "push out" over the whole body.

def _source_arm_from_markers(side):
    marks=[_marker(n) for n in SLEEVE_MARKERS[side]]
    if any(m is None for m in marks):return None
    return tuple(m.matrix_world.translation.copy() for m in marks)


def _mapped_arm_point_v3(p, src, dst):
    """Maps a point from the source arm onto the DayZ arm and keeps the sleeve cross-section.

    The nearest point is searched on the two-segment shoulder-elbow-wrist axis.
    The target segment takes over the axial position; the radial offset is only rotated.
    That way the sleeve is neither stretched flat nor inflated.
    """
    s0,s1,s2=src; d0,d1,d2=dst
    t0,c0=_closest_segment_param(p,s0,s1)
    t1,c1=_closest_segment_param(p,s1,s2)
    if (p-c0).length <= (p-c1).length:
        sa=s1-s0; da=d1-d0; t=t0; sc=c0; dc=d0.lerp(d1,t)
    else:
        sa=s2-s1; da=d2-d1; t=t1; sc=c1; dc=d1.lerp(d2,t)
    if sa.length<1e-8 or da.length<1e-8:
        return p.copy(), 0.0
    su=sa.normalized(); du=da.normalized()
    q=su.rotation_difference(du)
    radial=p-sc
    # Remove only the numerical axial residue. The cross-section keeps the same size.
    radial=radial-su*radial.dot(su)
    mapped=dc + (q @ radial)
    return mapped, (p-sc).length


def _collect_arm_sources(parts, ref, helper_scale=1.25, diagnostics=None):
    """Finds the source sleeve groups and the source/target 3-point axes."""
    if diagnostics is not None:
        landmark_state='L/R landmark OK' if _reference_arm_landmarks(ref,'L') and _reference_arm_landmarks(ref,'R') else 'DayZ landmark MISSING'
        diagnostics.append(f'v1.9.25 {landmark_state}; parts {len(parts)}')
    main,l,r=_auto_assign_both_sleeves(parts,ref,helper_scale,diagnostics)
    out={}
    for side,info in (('L',l),('R',r)):
        # Auto detection has already computed the source points exactly. The markers are still
        # created for manual correction in the viewport, but they must not be the only
        # data source: in older scenes Blender may rename them
        # to .001 or have them in a hidden collection. That led to a false 0/2 even
        # when the diagnostics had just confirmed both sleeves as OK.
        src=(info['shoulder'],info['elbow'],info['wrist']) if info else _source_arm_from_markers(side)
        dst=_reference_arm_landmarks(ref,side)
        if src and dst and info:
            arm_len=(src[1]-src[0]).length+(src[2]-src[1]).length
            rr=max(float(info.get('radius',0.0))*1.35,arm_len*0.075)
            out[side]={
                'src':src,
                'dst':dst,
                'radius':rr,
                'group':SLEEVE_GROUPS[side],
                # The sleeve is not always in the largest (torso) mesh. This link
                # makes sure the explicit sleeve group is deformed on the correct
                # separate OBJ part and the torso stays untouched.
                'object':info.get('object',main),
                # The sleeve has already passed the topology/corridor detection and belongs to an
                # explicit vertex group. It is therefore legitimate that its cuff
                # may be far from the target wrist before fitting.
                'topology_safe':True,
            }
        elif diagnostics is not None:
            diagnostics.append(f'{side}: missing axis or DayZ landmark')
    return main,_filter_plausible_arm_fields(out,diagnostics)


def _group_weights_dict(obj, group_name):
    return _group_vertex_weights(obj,group_name) if obj and obj.type=='MESH' else {}


def _fit_main_sleeves_v3(main, arm_fields, strength=1.0):
    """Deforms only the explicit sleeve groups, also on separate OBJ parts."""
    if not main or main.type!='MESH':return 0
    moved=0
    source_objects={f.get('object',main) for f in arm_fields.values()}
    for obj in [o for o in source_objects if o and o.type=='MESH']:
        mw=obj.matrix_world; inv=mw.inverted()
        side_weights={side:_group_weights_dict(obj,f['group']) for side,f in arm_fields.items() if f.get('object',main)==obj}
        for v in obj.data.vertices:
            choices=[]
            for side,f in arm_fields.items():
                if f.get('object',main)!=obj:
                    continue
                w=side_weights.get(side,{}).get(v.index,0.0)
                if w>0.001: choices.append((w,side,f))
            if not choices:continue
            w,side,f=max(choices,key=lambda x:x[0])
            p=mw@v.co
            mapped,_=_mapped_arm_point_v3(p,f['src'],f['dst'])
            # The shoulder blend from the sleeve group is already soft; also limit the max step
            # so that a wrong marker cannot tear the whole garment apart.
            delta=mapped-p
            arm_len=(f['dst'][1]-f['dst'][0]).length+(f['dst'][2]-f['dst'][1]).length
            max_step=max(arm_len*0.55,1e-4)
            if delta.length>max_step: delta=delta.normalized()*max_step
            fac=max(0.0,min(1.0,float(strength)*float(w)))
            v.co=inv@(p+delta*fac); moved+=1
        obj.data.update()
    return moved


def _object_near_arm_fraction(obj, f, sample_cap=160):
    """How many points of a small separate object actually lie near the source sleeve."""
    if not obj or obj.type!='MESH' or not obj.data.vertices:return 0.0
    verts=obj.data.vertices
    # bpy_prop_collection in Blender 3.6 does not support the slice syntax verts[::step].
    # So we iterate over integer indices; we also force an integer sample_cap/step.
    sample_cap=max(1, int(sample_cap))
    step=max(1, int(len(verts)//sample_cap))
    hit=tot=0
    for i in range(0, len(verts), step):
        v=verts[i]
        p=obj.matrix_world@v.co
        s0,s1,s2=f['src']
        _,c0=_closest_segment_param(p,s0,s1); _,c1=_closest_segment_param(p,s1,s2)
        dist=min((p-c0).length,(p-c1).length)
        tot+=1
        if dist <= f['radius']*1.45:hit+=1
    return (hit/tot) if tot else 0.0


def _fit_accessories_v3(objects, main, arm_fields, strength=1.0):
    """Safely takes along zips/snaps/cuff parts, but not large torso panels."""
    moved=0
    mb=_bbox_world(main) if main else None
    main_diag=mb[3].length if mb else 1.0
    source_objects={f.get('object',main) for f in arm_fields.values()}
    for o in [x for x in objects if x and x.type=='MESH' and x!=main and x not in source_objects]:
        bb=_bbox_world(o)
        if not bb:continue
        diag=bb[3].length
        # A large separate part is probably the torso/a lapel/a panel -> never drag it with the sleeve.
        if diag > main_diag*0.34 and len(o.data.vertices)>900:continue
        candidates=[]
        for side,f in arm_fields.items():
            frac=_object_near_arm_fraction(o,f)
            if frac>=0.32:candidates.append((frac,side,f))
        if not candidates:continue
        _,side,f=max(candidates,key=lambda x:x[0])
        mw=o.matrix_world; inv=mw.inverted()
        for v in o.data.vertices:
            p=mw@v.co
            mapped,dist=_mapped_arm_point_v3(p,f['src'],f['dst'])
            # Only points reasonably close to the sleeve axis; for a small rigid part we use
            # a soft boundary so that the whole detail does not tear apart.
            if dist>f['radius']*1.9:continue
            fac=max(0.0,min(1.0,float(strength)))
            v.co=inv@p.lerp(mapped,fac);moved+=1
        o.data.update()
    return moved


def _fit_arm_pose_v3(objects, ref, main, arm_fields, strength=1.0):
    a=_fit_main_sleeves_v3(main,arm_fields,strength)
    b=_fit_accessories_v3(objects,main,arm_fields,strength)
    return a+b




# -----------------------------------------------------------------------------
# Rigid Sleeve Fit v4 (v1.8.0)
# -----------------------------------------------------------------------------
def _mapped_arm_point_rigid_v4(p, src, dst):
    """Stable mapping of the sleeve as one volume.

    Unlike the previous two-segment warp, the sleeve cross-section is not
    deformed at all. The sleeve rotates around the shoulder into the direction of the DayZ arm and only its
    length along the axis is adjusted to the length of the target arm. For marketplace/OBJ
    clothing that is much safer and keeps both the cut and the cuff.
    """
    s0,_,s2=src; d0,_,d2=dst
    sa=s2-s0; da=d2-d0
    if sa.length<1e-8 or da.length<1e-8:
        return p.copy()
    su=sa.normalized(); du=da.normalized()
    q=su.rotation_difference(du)
    rel=p-s0
    axial=rel.dot(su)
    radial=rel-su*axial
    ratio=da.length/sa.length
    # Only the length along the arm is adapted; the cross-section stays unchanged.
    return d0 + du*(axial*ratio) + (q @ radial)

def _fit_main_sleeves_rigid_v4(main, arm_fields, strength=1.0):
    if not main or main.type!='MESH': return 0
    moved=0
    source_objects={f.get('object',main) for f in arm_fields.values()}
    for obj in [o for o in source_objects if o and o.type=='MESH']:
        mw=obj.matrix_world; inv=mw.inverted()
        side_weights={side:_group_weights_dict(obj,f['group']) for side,f in arm_fields.items() if f.get('object',main)==obj}
        for v in obj.data.vertices:
            choices=[]
            for side,f in arm_fields.items():
                if f.get('object',main)!=obj:
                    continue
                w=side_weights.get(side,{}).get(v.index,0.0)
                if w>0.001: choices.append((w,side,f))
            if not choices: continue
            w,side,f=max(choices,key=lambda x:x[0])
            p=mw@v.co
            mapped=_mapped_arm_point_rigid_v4(p,f['src'],f['dst'])
            fac=max(0.0,min(1.0,float(strength)*float(w)))
            v.co=inv@p.lerp(mapped,fac)
            moved+=1
        obj.data.update()
    return moved

def _fit_accessories_rigid_v4(objects, main, arm_fields, strength=1.0):
    """Moves rigid details at the sleeve rigidly as a whole.

    Their individual vertices are not rewritten with different weights, so snaps, zips,
    straps and buckles keep their shape.
    """
    moved=0
    mb=_bbox_world(main) if main else None
    main_diag=mb[3].length if mb else 1.0
    source_objects={f.get('object',main) for f in arm_fields.values()}
    for o in [x for x in objects if x and x.type=='MESH' and x!=main and x not in source_objects]:
        bb=_bbox_world(o)
        if not bb: continue
        diag=bb[3].length
        if diag > main_diag*0.30 and len(o.data.vertices)>700:
            continue
        candidates=[]
        for side,f in arm_fields.items():
            frac=_object_near_arm_fraction(o,f,220)
            if frac>=0.22:
                candidates.append((frac,side,f))
        if not candidates: continue
        _,side,f=max(candidates,key=lambda x:x[0])
        # The transform is computed from the object centre, but applied to the whole mesh
        # in world space. All vertices thus get the same rigid transform.
        center=bb[2]
        mapped_center=_mapped_arm_point_rigid_v4(center,f['src'],f['dst'])
        s0,_,s2=f['src']; d0,_,d2=f['dst']
        sa=s2-s0; da=d2-d0
        if sa.length<1e-8 or da.length<1e-8: continue
        q=sa.normalized().rotation_difference(da.normalized())
        fac=max(0.0,min(1.0,float(strength)))
        mw=o.matrix_world; inv=mw.inverted()
        for v in o.data.vertices:
            p=mw@v.co
            rigid=mapped_center + (q @ (p-center))
            v.co=inv@p.lerp(rigid,fac)
            moved+=1
        o.data.update()
    return moved

def _fit_arm_pose_rigid_v4(objects, ref, main, arm_fields, strength=1.0):
    a=_fit_main_sleeves_rigid_v4(main,arm_fields,strength)
    b=_fit_accessories_rigid_v4(objects,main,arm_fields,strength)
    return a+b


# -----------------------------------------------------------------------------
# Auto Rig Fit v5 (v1.9.0)
# -----------------------------------------------------------------------------
# Marketplace clothing cannot be reliably "straightened" by moving vertices directly.
# A more robust workflow matches the usual character pipeline: create a temporary
# rig in the SOURCE pose, skin the clothing to it, re-pose the rig into the DayZ pose and
# only then transfer the final DayZ weights. We use the Blender Armature modifier with
# Preserve Volume instead of a manual warp, so the sleeve cross-section and the shoulder
# hold their shape much better.

FIT_RIG_NAME='DayZ_AutoFit_Rig'
FIT_GROUP_PREFIX='DZFIT_'
SHOULDER_SMOOTH_GROUP='DAYZ_SHOULDER_SMOOTH'
# A short transition between the shoulder cap (neck->shoulder) and the sleeve
# (shoulder->wrist). ROOT is not mixed into it, so the outer shoulder is not pulled in.
SLEEVE_SHOULDER_BLEND_START=0.05
SLEEVE_SHOULDER_BLEND_END=0.22
AUTOFIT_MAX_ARM_RATIO=1.75
AUTOFIT_MIN_ARM_RATIO=0.38
# If the "cuff" is actually the bottom hem of the jacket, it can be several arm lengths
# away from the DayZ wrist. Such a detection must not be applied automatically.
AUTOFIT_MAX_WRIST_OFFSET=0.85
AUTOFIT_MAX_VERTEX_STEP=1.25
SLEEVE_BACKUP_COLLECTION='DayZ Sleeve Fit Backup'

def _sleeve_backup_for(obj):
    if not obj:
        return None
    for candidate in bpy.data.objects:
        if candidate.get('dayz_sleeve_backup_for','')==obj.name:
            return candidate
    return None

def _save_sleeve_fit_backup(parts):
    """Stores a reversible copy of the coordinates before the sleeves are deformed.

    Auto Fit may be run on an unusual marketplace mesh. The backup is
    hidden, is not exported and allows undoing just the sleeve deformation immediately,
    without losing the global scale/offset of the model already applied.
    """
    coll=ensure_collection(SLEEVE_BACKUP_COLLECTION)
    saved=0
    for obj in [o for o in parts if o and o.type=='MESH']:
        old=_sleeve_backup_for(obj)
        if old:
            bpy.data.objects.remove(old,do_unlink=True)
        backup=obj.copy()
        backup.data=obj.data.copy()
        backup.name='DayZ_SleeveBackup_'+obj.name
        coll.objects.link(backup)
        backup['dayz_sleeve_backup_for']=obj.name
        backup['dayz_do_not_export']=True
        backup.hide_render=True
        backup.hide_viewport=True
        backup.hide_set(True)
        saved+=1
    return saved

def _restore_sleeve_fit_backup(parts):
    restored=0
    for obj in [o for o in parts if o and o.type=='MESH']:
        backup=_sleeve_backup_for(obj)
        if not backup or backup.type!='MESH' or len(backup.data.vertices)!=len(obj.data.vertices):
            continue
        for dst,src in zip(obj.data.vertices,backup.data.vertices):
            dst.co=src.co
        obj.data.update()
        restored+=1
    return restored

def _remove_autofit_rig():
    # Older Blender runs may have left `.001`, `.002` etc. after an incomplete
    # Auto Fit. They must not be confused with the actual DayZ_Player_Rig_XOB.
    for obj in list(bpy.data.objects):
        if obj.name==FIT_RIG_NAME or obj.name.startswith(FIT_RIG_NAME+'.'):
            bpy.data.objects.remove(obj,do_unlink=True)
    for data in list(bpy.data.armatures):
        if (data.name==FIT_RIG_NAME or data.name.startswith(FIT_RIG_NAME+'.')) and data.users==0:
            bpy.data.armatures.remove(data)

def _clear_legacy_sleeve_helpers():
    """Removes the old preview helpers; the final workflow uses the DayZ player rig."""
    _remove_autofit_rig()
    try:
        _remove_helper_arm_objects()
    except Exception:
        pass
    for obj in bpy.data.objects:
        if obj.type!='MESH':
            continue
        for modifier in list(obj.modifiers):
            if modifier.name=='DayZ AutoFit Preserve Volume':
                obj.modifiers.remove(modifier)
        _clear_fit_groups(obj)

def _clear_fit_groups(obj):
    if not obj or obj.type!='MESH': return
    for vg in list(obj.vertex_groups):
        if vg.name.startswith(FIT_GROUP_PREFIX) or vg.name==SHOULDER_SMOOTH_GROUP:
            obj.vertex_groups.remove(vg)

def _autofit_arm_length(points):
    if not points or len(points)<3:return 0.0
    return (points[1]-points[0]).length+(points[2]-points[1]).length

def _filter_plausible_arm_fields(arm_fields, diagnostics=None):
    """Removes wrongly detected sleeves before they get an armature modifier."""
    good={}
    for side,f in arm_fields.items():
        src=f.get('src'); dst=f.get('dst')
        if not src or not dst or len(src)<3 or len(dst)<3:
            continue
        sl=_autofit_arm_length(src); dl=_autofit_arm_length(dst)
        if sl<1e-8 or dl<1e-8:
            continue
        ratio=sl/dl
        verified=bool(f.get('topology_safe',False))
        min_ratio=0.25 if verified else AUTOFIT_MIN_ARM_RATIO
        max_ratio=2.50 if verified else AUTOFIT_MAX_ARM_RATIO
        if ratio<min_ratio or ratio>max_ratio:
            if diagnostics is not None:
                diagnostics.append(f'{side}: rejected, length {ratio:.2f}')
            continue
        # The wrist distance limit applies only to an unverified spatial estimate.
        # For a topologically verified sleeve, the difference is exactly the input Auto
        # Fit is meant to solve; rejecting it led to a false 0/2 result.
        if not verified and (src[2]-dst[2]).length>dl*AUTOFIT_MAX_WRIST_OFFSET:
            if diagnostics is not None:
                diagnostics.append(f'{side}: rejected, wrist offset')
            continue
        if diagnostics is not None:
            diagnostics.append(f'{side}: field confirmed, length {ratio:.2f}')
        good[side]=f
    return good

def _snapshot_mesh_coords(parts):
    return {o:[v.co.copy() for v in o.data.vertices] for o in parts if o and o.type=='MESH'}

def _restore_mesh_coords(snapshot):
    for o,coords in snapshot.items():
        if not o or o.type!='MESH' or len(o.data.vertices)!=len(coords):
            continue
        for v,co in zip(o.data.vertices,coords):
            v.co=co
        o.data.update()

def _max_world_displacement(snapshot):
    worst=0.0
    for o,coords in snapshot.items():
        if not o or o.type!='MESH' or len(o.data.vertices)!=len(coords):
            continue
        mw=o.matrix_world
        for v,old in zip(o.data.vertices,coords):
            d=((mw@v.co)-(mw@old)).length
            if d>worst:worst=d
    return worst

def _bone_pose_matrix(rest_bone, src_head, src_tail, dst_head, dst_tail):
    sa=src_tail-src_head; da=dst_tail-dst_head
    if sa.length<1e-8 or da.length<1e-8:
        return rest_bone.matrix_local.copy()
    q=sa.normalized().rotation_difference(da.normalized())
    return Matrix.Translation(dst_head) @ q.to_matrix().to_4x4() @ Matrix.Translation(-src_head) @ rest_bone.matrix_local

def _rig_neck_from_source(main, ref, arm_fields):
    # The source neck must be in the SOURCE space of the garment, not in the DayZ reference.
    # We take the centre of both source shoulders and move it slightly medially/up
    # by the target neck->shoulder ratio. That gives a stable clavicle segment.
    vals=[f['src'][0] for f in arm_fields.values() if f.get('src')]
    if len(vals)>=2:
        sh=(vals[0]+vals[1])*0.5
    elif vals:
        sh=vals[0].copy()
    else:
        bb=_bbox_world(main); sh=bb[2] if bb else Vector((0,0,0))
    tneck=_reference_neck_point(ref)
    tsh=[f['dst'][0] for f in arm_fields.values() if f.get('dst')]
    if tsh:
        tshc=sum(tsh,Vector((0,0,0)))/len(tsh)
        off=tneck-tshc
        # the source garment is already globally scaled; the same world offset works
        # better than bbox percentages and keeps the chest/neck direction.
        return sh+off
    return sh+Vector((0,0,max((_bbox_world(main)[3].z if _bbox_world(main) else 1.0)*0.08,0.02)))

def _build_autofit_armature(main, ref, arm_fields):
    _remove_autofit_rig()
    arm_data=bpy.data.armatures.new(FIT_RIG_NAME)
    rig=bpy.data.objects.new(FIT_RIG_NAME,arm_data)
    bpy.context.scene.collection.objects.link(rig)
    rig.show_in_front=True
    rig.display_type='WIRE'
    rig.color=(0.1,0.85,1.0,1.0)
    rig['dayz_do_not_export']=True
    rig['dayz_autofit_rig']=True
    rig.matrix_world=Matrix.Identity(4)

    bpy.context.view_layer.objects.active=rig
    rig.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    # root is the identity/deform anchor; a small length only so it is a valid bone.
    # ROOT is the fixed anchor of the torso. The shoulder cap is a separate unparented
    # neck->shoulder segment; the separate shoulder->wrist sleeve follows on from it.
    # Both transforms map the shoulder point exactly onto the same DayZ landmark.
    root=arm_data.edit_bones.new(FIT_GROUP_PREFIX+'ROOT')
    src_neck=_rig_neck_from_source(main,ref,arm_fields)
    dst_neck=_reference_neck_point(ref)
    main_bb=_bbox_world(main)
    root.head=Vector((main_bb[2].x,main_bb[2].y,main_bb[0].z)) if main_bb else src_neck-Vector((0,0,1))
    root.tail=src_neck; root.use_deform=True
    if (root.tail-root.head).length<1e-5:
        root.tail=root.head+Vector((0,0,0.1))
    for side,f in arm_fields.items():
        src=f['src']; dst=f['dst']
        cap=arm_data.edit_bones.new(FIT_GROUP_PREFIX+side+'_CAP')
        cap.head=src_neck; cap.tail=src[0]; cap.use_deform=True
        sleeve=arm_data.edit_bones.new(FIT_GROUP_PREFIX+side+'_SLEEVE')
        sleeve.head=src[0]; sleeve.tail=src[2]; sleeve.use_deform=True
    bpy.ops.object.mode_set(mode='OBJECT')
    return rig,src_neck,dst_neck

def _pose_autofit_rig_to_dayz_rest(rig, arm_fields, src_neck, dst_neck, strength=1.0):
    """Re-poses the source-bind rig into the DayZ REST, only after the Bone Heat bind."""
    if not rig or rig.type!='ARMATURE':
        return
    bpy.context.view_layer.objects.active=rig
    rig.select_set(True)
    bpy.ops.object.mode_set(mode='POSE')
    defs={}
    for side,f in arm_fields.items():
        src=f['src']; dst=f['dst']
        defs[FIT_GROUP_PREFIX+side+'_CAP']=(src_neck,src[0],dst_neck,dst[0])
        defs[FIT_GROUP_PREFIX+side+'_SLEEVE']=(src[0],src[2],dst[0],dst[2])
    amount=max(0.0,min(1.0,float(strength)))
    for name,(sh,st,dh,dt) in defs.items():
        pb=rig.pose.bones.get(name); rb=rig.data.bones.get(name)
        if not pb or not rb:
            continue
        target=_bone_pose_matrix(rb,sh,st,dh,dt)
        if amount<0.999:
            loc_r,rot_r,_=rb.matrix_local.decompose(); loc_t,rot_t,_=target.decompose()
            pb.matrix=Matrix.Translation(loc_r.lerp(loc_t,amount)) @ rot_r.slerp(rot_t,amount).to_matrix().to_4x4()
        else:
            pb.matrix=target
    bpy.ops.object.mode_set(mode='OBJECT')

def _bind_source_pose_with_bone_heat(obj, rig):
    """Binds the mesh to the source-pose bones with Blender Automatic Weights.

    Bone Heat computes the weights from the actual adjacency of the polygons, so the shoulder
    seam is not cut by an estimate based on the distance from the sleeve axis.
    """
    if not obj or obj.type!='MESH' or not rig or rig.type!='ARMATURE':
        return False,None
    before=obj.matrix_world.copy()
    _clear_fit_groups(obj)
    bpy.ops.object.select_all(action='DESELECT')
    obj.select_set(True); rig.select_set(True)
    bpy.context.view_layer.objects.active=rig
    try:
        bpy.ops.object.parent_set(type='ARMATURE_AUTO',keep_transform=True)
    except Exception:
        return False,None
    mod=next((m for m in reversed(obj.modifiers) if m.type=='ARMATURE' and m.object==rig),None)
    if not mod:
        return False,None
    # The parent is only an aid for Automatic Weights; the final parent will be the actual
    # DayZ rig after the transfer. The modifier stays and its world transform is kept.
    obj.parent=None
    obj.matrix_world=before
    mod.name='DayZ Source Pose Bone Heat'
    return True,mod

def _smoothstep(a,b,x):
    if b<=a:return 1.0 if x>=b else 0.0
    t=max(0.0,min(1.0,(x-a)/(b-a)))
    return t*t*(3.0-2.0*t)

def _arm_segment_info(p, src):
    s0,s1,s2=src
    t0,c0=_closest_segment_param(p,s0,s1)
    t1,c1=_closest_segment_param(p,s1,s2)
    d0=(p-c0).length; d1=(p-c1).length
    if d0<=d1:return 0,t0,c0,d0
    return 1,t1,c1,d1

def _set_fit_weights_for_object(obj, main, arm_fields, _unused_source_anchor=None):
    if not obj or obj.type!='MESH':return 0
    _clear_fit_groups(obj)
    groups={FIT_GROUP_PREFIX+'ROOT':obj.vertex_groups.new(name=FIT_GROUP_PREFIX+'ROOT')}
    for side in arm_fields:
        for suffix in ('CAP','SLEEVE'):
            n=FIT_GROUP_PREFIX+side+'_'+suffix
            groups[n]=obj.vertex_groups.new(name=n)
    main_side_weights={}
    for side,f in arm_fields.items():
        source_obj=f.get('object',main)
        if obj==source_obj:
            main_side_weights[side]=_group_weights_dict(obj,f['group'])
    mb=_bbox_world(main) if main else None
    main_diag=mb[3].length if mb else 1.0
    count=0
    for v in obj.data.vertices:
        p=obj.matrix_world@v.co
        candidates=[]
        for side,f in arm_fields.items():
            src=f['src']; seg,t,c,dist=_arm_segment_info(p,src)
            # The main garment uses the topological sleeve mask. For separate details
            # the radius is widened so that studs/the cuff are not left out.
            source_obj=f.get('object',main)
            if obj==source_obj:
                sw=main_side_weights.get(side,{}).get(v.index,0.0)
            elif obj==main:
                # The main torso is not the source of this sleeve: it must not get skin weights
                # generated from distance alone.
                sw=0.0
            else:
                r=max(float(f.get('radius',0.0))*1.9, ((src[2]-src[0]).length)*0.13)
                sw=max(0.0,1.0-dist/max(r,1e-6))
                # large separate panels away from the arm must not get skinned by mistake
                bb=_bbox_world(obj)
                if bb and bb[3].length>main_diag*0.42 and len(obj.data.vertices)>800:
                    sw=0.0
            if sw>0.001:candidates.append((sw,side,seg,t,dist))
        if not candidates:
            groups[FIT_GROUP_PREFIX+'ROOT'].add([v.index],1.0,'REPLACE');continue
        sw,side,seg,t,dist=max(candidates,key=lambda x:x[0])
        # The cap moves with neck->shoulder, the sleeve with shoulder->wrist. ROOT holds only
        # the actual torso (`1-sw`), so the outer shoulder never mixes with the body.
        weights={FIT_GROUP_PREFIX+'ROOT':max(0.0,1.0-sw)}
        src=arm_fields[side]['src']
        upper_len=(src[1]-src[0]).length; fore_len=(src[2]-src[1]).length
        chain_len=max(upper_len+fore_len,1e-8)
        chain_t=((t*upper_len) if seg==0 else (upper_len+t*fore_len))/chain_len
        u=_smoothstep(SLEEVE_SHOULDER_BLEND_START,SLEEVE_SHOULDER_BLEND_END,chain_t)
        weights[FIT_GROUP_PREFIX+side+'_CAP']=sw*(1.0-u)
        weights[FIT_GROUP_PREFIX+side+'_SLEEVE']=sw*u
        total=sum(weights.values())
        if total<1e-8:
            groups[FIT_GROUP_PREFIX+'ROOT'].add([v.index],1.0,'REPLACE');continue
        for n,w in weights.items():
            if w>1e-5:groups[n].add([v.index],w/total,'REPLACE')
        count+=1
    return count

def _apply_shoulder_corrective_smooth(parts, factor):
    """Gently straightens only the kink after the source sleeve has been re-posed.

    Corrective Smooth is applied only after the temporary source armature. It is neither a
    shrinkwrap nor another rig: the surface is smoothed locally in the mask of the shoulder and
    armpit, while the cut of the torso and the original import stay untouched.
    """
    if factor<=0.0:
        return 0
    changed=0
    for obj in [o for o in parts if o and o.type=='MESH']:
        if not obj.vertex_groups.get(SHOULDER_SMOOTH_GROUP):
            continue
        mod=obj.modifiers.new('DayZ Shoulder Transition Smooth','CORRECTIVE_SMOOTH')
        mod.vertex_group=SHOULDER_SMOOTH_GROUP
        mod.factor=max(0.0,min(1.0,float(factor)))
        mod.iterations=3
        mod.use_only_smooth=True
        bpy.context.view_layer.objects.active=obj
        obj.select_set(True)
        try:
            bpy.ops.object.modifier_apply(modifier=mod.name)
            changed+=1
        except Exception:
            try: obj.modifiers.remove(mod)
            except Exception: pass
        obj.select_set(False)
        # Corrective Smooth keeps the volume, but on a thick jacket it cannot by itself remove
        # an already existing "step" between two polygon densities. A short Laplacian
        # relax joins it across the neighbouring edge loops; the same gradient mask and
        # a small lambda allow neither shrinking of the torso nor moving of the cuff.
        relax=obj.modifiers.new('DayZ Shoulder Surface Relax','LAPLACIANSMOOTH')
        relax.vertex_group=SHOULDER_SMOOTH_GROUP
        relax.iterations=3
        relax.lambda_factor=min(0.16,max(0.0,float(factor))*0.30)
        relax.lambda_border=False
        bpy.context.view_layer.objects.active=obj
        obj.select_set(True)
        try:
            bpy.ops.object.modifier_apply(modifier=relax.name)
        except Exception:
            try: obj.modifiers.remove(relax)
            except Exception: pass
        obj.select_set(False)
    return changed

def _apply_autofit_armature(parts, main, ref, arm_fields, strength=1.0, keep_rig=False, apply=True, shoulder_smooth=0.35):
    if not main or not arm_fields:return 0,None
    arm_fields=_filter_plausible_arm_fields(arm_fields)
    if not arm_fields:return 0,None
    mesh_parts=[x for x in parts if x and x.type=='MESH' and x!=ref]
    # Before a new preview, remove only our own old temporary modifier/rig, never
    # user modifiers or mesh data.
    for obj in mesh_parts:
        for modifier in list(obj.modifiers):
            if modifier.name=='DayZ AutoFit Preserve Volume':
                obj.modifiers.remove(modifier)
        _clear_fit_groups(obj)
    _remove_autofit_rig()
    snapshot=_snapshot_mesh_coords(mesh_parts) if apply else None
    target_arm=max((_autofit_arm_length(f['dst']) for f in arm_fields.values()),default=0.0)
    # 1) The source-pose rig is first bound with Blender Bone Heat. It is not yet
    # in the DayZ pose, so the jacket does not move at all during the bind.
    rig,src_neck,dst_neck=_build_autofit_armature(main,ref,arm_fields)
    total=0
    applied_any=False
    heat_modifiers=[]
    for o in mesh_parts:
        ok,mod=_bind_source_pose_with_bone_heat(o,rig)
        if ok:
            heat_modifiers.append((o,mod))
            total+=len(o.data.vertices)
            continue
        # Conservative fallback for a mesh on which Blender Bone Heat refuses
        # to work (e.g. an isolated zip/buttons without faces). The main jacket does not
        # go through this fallback if it has a valid topology.
        weighted=_set_fit_weights_for_object(o,main,arm_fields,src_neck)
        mod=o.modifiers.new('DayZ AutoFit Preserve Volume','ARMATURE')
        mod.object=rig
        try: mod.use_deform_preserve_volume=True
        except Exception: pass
        heat_modifiers.append((o,mod))
        total+=weighted
    # 2) Only now are the same bind bones re-posed into the exact DayZ REST joints.
    _pose_autofit_rig_to_dayz_rest(rig,arm_fields,src_neck,dst_neck,strength)
    for o,mod in heat_modifiers:
        if not apply:
            # The preview stays fully non-destructive: no vertex is written,
            # the modifier and the rig stay visible and can be removed at any time.
            applied_any=True
            continue
        bpy.context.view_layer.objects.active=o
        o.select_set(True)
        try:
            bpy.ops.object.modifier_apply(modifier=mod.name)
            applied_any=True
        except Exception:
            # Do not leave a modifier on the mesh pointing at the temporary rig, which
            # gets deleted after the fit. Better to end without deformation than with a broken stack.
            try:o.modifiers.remove(mod)
            except Exception:pass
        o.select_set(False)
    if not applied_any:
        if snapshot:
            _restore_mesh_coords(snapshot)
        _remove_autofit_rig()
        return 0,None
    if not apply:
        return total,rig
    max_step=_max_world_displacement(snapshot)
    if target_arm>1e-8 and max_step>target_arm*AUTOFIT_MAX_VERTEX_STEP:
        _restore_mesh_coords(snapshot)
        for o in [x for x in parts if x and x.type=='MESH' and x!=ref]:
            _clear_fit_groups(o)
        _remove_autofit_rig()
        return 0,None
    for o in mesh_parts:
        _clear_fit_groups(o)
    if not keep_rig:
        _remove_autofit_rig(); rig=None
    return total,rig

def _fit_arm_pose_rig_v5(objects, ref, strength=1.0, helper_scale=1.25, keep_rig=False):
    main,arm_fields=_collect_arm_sources(objects,ref,helper_scale)
    if not main or not arm_fields:return 0,0,None
    moved,rig=_apply_autofit_armature(objects,main,ref,arm_fields,strength,keep_rig)
    return moved,len(arm_fields),rig

def _anatomical_upper_fit(objects, ref, d, make_helpers=True, diagnostics=None, finalize=False):
    """Source sleeve rig -> DayZ REST; the preview is reversible, finalizing happens only on a copy."""
    objects=[o for o in objects if o and o.type=='MESH' and o!=ref]
    if not objects:return {'arms':0,'torso':0,'collision':0,'fields':0}
    if getattr(d,'helper_arm_fit',False):
        if finalize:
            main,fields_data=_collect_arm_sources(objects,ref,d.sleeve_helper_scale,diagnostics)
            arms,_rig=_apply_autofit_armature(objects,main,ref,fields_data,d.sleeve_fit_strength,False,True,d.shoulder_smooth_strength) if main and fields_data else (0,None)
            fields=len(fields_data)
        else:
            arms,fields=_helper_cage_fit(objects,ref,d,None,False,diagnostics)
    else:
        main,old_fields=_collect_arm_sources(objects,ref,d.sleeve_helper_scale,diagnostics)
        arms=_fit_arm_pose_rigid_v4(objects,ref,main,old_fields,d.sleeve_fit_strength) if d.fit_sleeves else 0
        fields=len(old_fields)
    # The torso outside the shoulder helper envelope stays unchanged.
    return {'arms':arms,'torso':0,'collision':0,'fields':fields,'diagnostics':diagnostics or []}



# -----------------------------------------------------------------------------
# Helper DayZ arm / cage fit v1.7
# -----------------------------------------------------------------------------
HELPER_ARM_COLLECTION = 'DayZ Fit Helper'

def _reference_neck_point(ref):
    p=_reference_group_center(ref,('neck','neck1','spine3'))
    if p is not None: return p
    mn,mx,c,d=_bbox_world(ref)
    return Vector((c.x,c.y,mn.z+d.z*0.78))

def _helper_collection():
    return ensure_collection(HELPER_ARM_COLLECTION)

def _remove_helper_arm_objects():
    for o in list(bpy.data.objects):
        if o.get('dayz_fit_helper_arm',False):
            bpy.data.objects.remove(o,do_unlink=True)

def _make_helper_curve(name, points, radius, color, role):
    cu=bpy.data.curves.new(name+'_Curve','CURVE'); cu.dimensions='3D'; cu.resolution_u=1
    cu.bevel_depth=max(float(radius),1e-4); cu.bevel_resolution=3; cu.resolution_u=2
    sp=cu.splines.new('POLY'); sp.points.add(len(points)-1)
    for i,p in enumerate(points):
        sp.points[i].co=(p.x,p.y,p.z,1.0)
    obj=bpy.data.objects.new(name,cu); _helper_collection().objects.link(obj)
    obj['dayz_fit_helper_arm']=True; obj['dayz_fit_helper_role']=role; obj['dayz_do_not_export']=True
    obj.show_in_front=True; obj.hide_render=True; obj.color=color
    return obj

def _set_debug_colors(context, parts=None, ref=None, enable=True):
    if not enable:return
    # Object Color works in the Solid viewport and does not change the actual asset materials.
    try:
        for area in context.screen.areas:
            if area.type=='VIEW_3D':
                for sp in area.spaces:
                    if sp.type=='VIEW_3D': sp.shading.color_type='OBJECT'
    except Exception: pass
    if ref:
        ref.color=(0.08,0.34,0.95,1.0); ref.display_type='WIRE'; ref.show_in_front=True
    for o in parts or []:
        if o and o.type=='MESH': o.color=(1.0,0.28,0.04,1.0)

def _source_helper_chains(parts, ref, helper_scale=1.25, wrist_extension=0.28):
    """Creates safe source/target ARM chains.

    The neck is NO LONGER part of the deformation volume. It serves only as an orientation anchor
    for the visualization. The cage itself starts only at the shoulder and continues over the elbow,
    the wrist and a short overhang past the cuff. That way the helper envelope cannot spread
    over the chest, the collar and the back.
    """
    main,fields=_collect_arm_sources(parts,ref,helper_scale)
    neck=_reference_neck_point(ref)
    chains={}
    for side,f in fields.items():
        src=list(f['src']); dst=list(f['dst'])
        if len(src)<3 or len(dst)<3:
            continue
        s_dir=(src[2]-src[1]).normalized() if (src[2]-src[1]).length>1e-6 else Vector((1 if side=='L' else -1,0,0))
        d_dir=(dst[2]-dst[1]).normalized() if (dst[2]-dst[1]).length>1e-6 else s_dir
        s_fore=(src[2]-src[1]).length
        d_fore=(dst[2]-dst[1]).length
        s_ext=src[2] + s_dir*(s_fore*float(wrist_extension))
        d_ext=dst[2] + d_dir*(d_fore*float(wrist_extension))
        arm_len=(dst[1]-dst[0]).length+(dst[2]-dst[1]).length
        # The radius from the auto detection may include the torso on a wide jacket. So it is
        # hard-limited to the anatomical range of the arm and not used as a "giant cone".
        detected=max(float(f.get('radius',0.0)),arm_len*0.045)
        source_radius=max(arm_len*0.050,min(detected,arm_len*0.095))
        target_radius=max(arm_len*0.048,min(arm_len*0.070,source_radius*0.92))
        chains[side]={
            'src':(src[0],src[1],src[2],s_ext),
            'dst':(dst[0],dst[1],dst[2],d_ext),
            'source_radius':source_radius,
            'target_radius':target_radius,
            'radius':source_radius,
            'neck':neck.copy(),
        }
    return main,chains


def _show_helper_arm_cages(context, parts, ref, d):
    _remove_helper_arm_objects()
    main,chains=_source_helper_chains(parts,ref,d.sleeve_helper_scale,d.helper_wrist_extension)
    for side,ch in chains.items():
        sr=ch['source_radius']*d.helper_arm_overlap
        tr=ch['target_radius']*d.helper_arm_overlap
        # Segmented visualization: no massive neck->wrist cone. Each part of the arm
        # has its own limited volume. Green = DayZ target, purple = source estimate.
        sm=(1.00,0.92,0.88)
        tm=(1.08,0.92,1.00)
        for i in range(3):
            _make_helper_curve(f'DayZ_TARGET_ARM_{side}_{i}',ch['dst'][i:i+2],tr*tm[i],(0.05,1.0,0.18,1.0),'TARGET_'+side)
            _make_helper_curve(f'DayZ_SOURCE_ARM_{side}_{i}',ch['src'][i:i+2],sr*sm[i]*0.82,(0.72,0.08,1.0,1.0),'SOURCE_'+side)
        # Neck -> shoulder is only a THIN guide line, NEVER a deformation cage.
        guide_r=max(tr*0.10,1e-4)
        _make_helper_curve(f'DayZ_SHOULDER_GUIDE_{side}',(ch['neck'],ch['dst'][0]),guide_r,(0.2,0.8,1.0,1.0),'GUIDE_'+side)
    _set_debug_colors(context,parts,ref,d.debug_colors)
    return main,chains


def _smooth01(x):
    x=max(0.0,min(1.0,float(x))); return x*x*(3.0-2.0*x)


def _map_point_chain_cage(p, src, dst, radii):
    best=None
    for i in range(len(src)-1):
        t,c=_closest_segment_param(p,src[i],src[i+1])
        dist=(p-c).length
        r=radii[i]*(1.0-t)+radii[i+1]*t
        score=dist/max(r,1e-6)
        if best is None or score<best[0]: best=(score,i,t,c,dist,r)
    if best is None or best[0]>=1.0:return p,0.0
    _,i,t,sc,dist,r=best
    dc=dst[i].lerp(dst[i+1],t)
    sa=src[i+1]-src[i]; da=dst[i+1]-dst[i]
    if sa.length<1e-8 or da.length<1e-8:return p,0.0
    q=sa.normalized().rotation_difference(da.normalized())
    radial=p-sc
    mapped=dc + q@radial
    w=_smooth01(1.0-dist/max(r,1e-6))
    # The shoulder seam is the anchor. The first ~20 % of the upper-arm segment ramps in gently,
    # so the arm gets re-posed, but the chest/collar does not start being dragged after the sleeve.
    if i==0:
        root_gate=0.12 + 0.88*_smooth01(min(1.0,t/0.22))
        w*=root_gate
    return mapped,w


def _helper_cage_fit(parts, ref, d, context=None, show_helpers=True, diagnostics=None):
    """Safely fits the sleeve in the bind/rest pose and stores a reversible backup beforehand."""
    if show_helpers and context:
        _show_helper_arm_cages(context,parts,ref,d)
    main,fields=_collect_arm_sources(parts,ref,d.sleeve_helper_scale,diagnostics)
    if not main or not fields:
        return 0,0
    # The default automation is a preview through an Armature modifier. The original vertex
    # coordinates stay untouched, which protects the cut of the jacket and the shoulder seams.
    if getattr(d,'sleeve_non_destructive_preview',True):
        _restore_sleeve_fit_backup(parts)
        moved,rig=_apply_autofit_armature(parts,main,ref,fields,d.sleeve_fit_strength,True,False)
        return moved,len(fields)
    _save_sleeve_fit_backup(parts)
    if d.sleeve_fit_method=='VOLUME_RIG':
        moved,rig=_apply_autofit_armature(parts,main,ref,fields,d.sleeve_fit_strength,False)
        return moved,len(fields)
    # The default mode uses an explicit shoulder-elbow-wrist chain. It does not apply an
    # Armature modifier to the source mesh, so it cannot damage its rest data
    # or create a volume "twist" in the shoulder area like in the attached screenshot.
    moved=_fit_arm_pose_v3(parts,ref,main,fields,d.sleeve_fit_strength)
    return moved,len(fields)

def _group_vertex_weights(obj, group_name):
    vg=obj.vertex_groups.get(group_name)
    if not vg: return {}
    gi=vg.index; out={}
    for v in obj.data.vertices:
        for g in v.groups:
            if g.group==gi and g.weight>0:
                out[v.index]=g.weight; break
    return out

def _closest_segment_param(p,a,b):
    ab=b-a; den=ab.length_squared
    if den<1e-12: return 0.0,a.copy()
    t=max(0.0,min(1.0,(p-a).dot(ab)/den))
    return t,a+ab*t

def _object_world_center(obj):
    bb=_bbox_world(obj) if obj and obj.type=='MESH' else None
    return bb[2].copy() if bb else (obj.matrix_world.translation.copy() if obj else Vector((0,0,0)))

def _sample_object_world_points(obj, max_points=96):
    if not obj or obj.type!='MESH' or not obj.data.vertices:return []
    n=len(obj.data.vertices); step=max(1,n//max_points)
    pts=[obj.matrix_world @ obj.data.vertices[i].co for i in range(0,n,step)]
    bb=_bbox_world(obj)
    if bb:
        mn,mx=bb[0],bb[1]
        pts.extend(Vector((x,y,z)) for x in (mn.x,mx.x) for y in (mn.y,mx.y) for z in (mn.z,mx.z))
    return pts[:max_points+8]

def _rigid_transform_mesh_about_world_center(obj, center, mapped_center, q, fac):
    """Rigidly moves/rotates the mesh data around the bbox centre. Works even when OBJ parts share an origin."""
    if fac<=0:return
    qb=Quaternion().slerp(q,max(0.0,min(1.0,fac)))
    mw=obj.matrix_world; inv=mw.inverted()
    delta=(mapped_center-center)*fac
    for v in obj.data.vertices:
        p=mw @ v.co
        np=center + (qb @ (p-center)) + delta
        v.co=inv @ np
    obj.data.update()

def _transform_sleeve_accessories(parts, main, ref, side, strength=1.0):
    """Moves separate details along the whole sleeve too, not just objects with their centre in the tube.

    Tests samples of the actual vertices of each separate part. So it also catches
    long zips, straps, snaps and cuff parts whose bbox centre lies outside the sleeve.
    """
    names=SLEEVE_MARKERS[side]; marks=[_marker(n) for n in names]
    if any(m is None for m in marks) or not ref:return 0
    src=[m.matrix_world.translation.copy() for m in marks]
    dst=_reference_arm_landmarks(ref,side)
    if not dst:return 0
    s0,s1,s2=src; d0,d1,d2=dst
    sw1=s1-s0; sw2=s2-s1; dw1=d1-d0; dw2=d2-d1
    if min(sw1.length,sw2.length,dw1.length,dw2.length)<1e-6:return 0
    q1=sw1.normalized().rotation_difference(dw1.normalized()); q2=sw2.normalized().rotation_difference(dw2.normalized())
    mainbb=_bbox_world(main); body_w=max(mainbb[3].x,1e-4) if mainbb else 1.0
    arm_len=sw1.length+sw2.length
    corridor=max(arm_len*0.18,body_w*0.075)
    moved=0
    for o in parts:
        if not o or o==main or o==ref or o.type!='MESH':continue
        pts=_sample_object_world_points(o)
        if not pts:continue
        # Take the actual points of the object nearest to the sleeve axis.
        hits=[]
        for p in pts:
            t1,c1=_closest_segment_param(p,s0,s1); t2,c2=_closest_segment_param(p,s1,s2)
            d_1=(p-c1).length; d_2=(p-c2).length
            if d_1<=d_2:hits.append((d_1,0,t1,p,c1))
            else:hits.append((d_2,1,t2,p,c2))
        hits.sort(key=lambda x:x[0])
        near=[h for h in hits if h[0]<=corridor]
        # Part of the object in the sleeve zone is enough; but really large torso pieces are rejected.
        obb=_bbox_world(o); od=max(obb[3].x,obb[3].y,obb[3].z) if obb else 0.0
        frac=len(near)/max(1,len(hits))
        if not near or (frac<0.10 and hits[0][0]>corridor*0.52):continue
        # v1.5.1: only really small accessories are moved rigidly. Large separate
        # leather panels / torso parts may reach into the corridor, but must not
        # behave like a snap or a buckle.
        if od>max(body_w*0.30,arm_len*0.34):continue
        if frac<0.14:continue
        # The segment is chosen by the median of the nearest hits, not the bbox centre.
        chosen=near[:max(1,min(12,len(near)))]
        seg=0 if sum(1 for h in chosen if h[1]==0)>=len(chosen)/2 else 1
        ts=[h[2] for h in chosen if h[1]==seg]
        t=sum(ts)/len(ts) if ts else 0.5
        center=obb[2] if obb else _object_world_center(o)
        if seg==0:
            _,csrc=_closest_segment_param(center,s0,s1); mapped_axis=d0.lerp(d1,t); q=q1
        else:
            _,csrc=_closest_segment_param(center,s1,s2); mapped_axis=d1.lerp(d2,t); q=q2
        # keep the object's radial offset from the source axis
        mapped=mapped_axis + (q @ (center-csrc))
        _rigid_transform_mesh_about_world_center(o,center,mapped,q,float(strength))
        moved+=1
    return moved

def _fit_explicit_sleeve(obj, ref, side, strength=1.0, clearance=1.12):
    if not obj or obj.type!='MESH': return 0
    weights=_group_vertex_weights(obj,SLEEVE_GROUPS[side])
    if not weights: return 0
    names=SLEEVE_MARKERS[side]
    marks=[_marker(n) for n in names]
    if any(m is None for m in marks): return 0
    src=[m.matrix_world.translation.copy() for m in marks]
    profile=_reference_arm_radius_profile(ref,side)
    dst=_reference_arm_landmarks(ref,side)
    if not dst: return 0
    s0,s1,s2=src; d0,d1,d2=dst
    sw1=s1-s0; sw2=s2-s1; dw1=d1-d0; dw2=d2-d1
    if min(sw1.length,sw2.length,dw1.length,dw2.length)<1e-6: return 0
    q1=sw1.normalized().rotation_difference(dw1.normalized())
    q2=sw2.normalized().rotation_difference(dw2.normalized())
    mw=obj.matrix_world; inv=mw.inverted(); moved=0
    clearance=max(1.0,float(clearance))
    # a small absolute cushion for leather/bulky sleeves; it scales with the arm
    abs_pad=max(profile['total']*0.008,0.003) if profile else 0.005
    for idx,gw in weights.items():
        v=obj.data.vertices[idx]; p=mw @ v.co
        t1,c1=_closest_segment_param(p,s0,s1); t2,c2=_closest_segment_param(p,s1,s2)
        dist1=(p-c1).length_squared; dist2=(p-c2).length_squared
        if dist1<=dist2:
            radial=p-c1; q=q1; seg=0; tt=t1
            dst_axis=d0.lerp(d1,t1); seam=_smoothstep(0.015,0.18,t1)
            target_axis=dw1
        else:
            radial=p-c2; q=q2; seg=1; tt=t2
            dst_axis=d1.lerp(d2,t2); seam=1.0
            target_axis=dw2
        rr=q @ radial
        rr_len=rr.length
        body_r=_profile_radius(profile,seg,tt)
        # v1.5.1: the safety envelope must not inflate / open up the sleeve.
        # The DayZ body profile is only indicative and with the shoulder weights it may also contain
        # chest vertices. So only a SMALL correction outwards is allowed, never a
        # jump to the whole estimated body radius. The original sleeve volume is kept.
        desired_r=body_r*clearance + abs_pad
        if rr_len>1e-6 and rr_len < desired_r:
            max_expand=max(rr_len*1.08, rr_len + max(profile['total']*0.006,0.002)) if profile else rr_len*1.08
            safe_r=min(desired_r,max_expand)
            rr=rr.normalized()*safe_r
        elif rr_len<=1e-6 and body_r>0.0:
            # degenerate point: only a tiny offset, not the full arm radius
            safe_r=max(profile['total']*0.006,0.002) if profile else 0.002
            rr=_perpendicular_fallback(target_axis)*safe_r
        mapped=dst_axis+rr
        w=max(0.0,min(1.0,float(strength)*float(gw)*seam))
        if w>0.0001:
            v.co=inv @ p.lerp(mapped,w); moved+=1
    obj.data.update(); return moved

def _copy_reference_vgroup_names(ref, target):
    for vg in ref.vertex_groups:
        if not target.vertex_groups.get(vg.name): target.vertex_groups.new(name=vg.name)

def _canonicalize_weight_group_names_for_armature(target, armature):
    """Rewrites the transferred DayZ group names to the exact spelling of the rig bone names.

    The P3D reference uses e.g. ``leftupleg``, while the actual DayZ player rig has
    the bone ``LeftUpLeg``. The compatibility check was correctly case-insensitive,
    but the Blender Armature modifier requires an exact name match.
    Without this step the bones are visible, but the mesh does not deform in Pose Mode.
    """
    if not target or target.type!='MESH' or not armature or armature.type!='ARMATURE':
        return 0
    canonical=canonical_bone_names(armature)
    changed=0
    for group in list(target.vertex_groups):
        exact=canonical.get(group.name.lower())
        if not exact or group.name==exact:
            continue
        other=target.vertex_groups.get(exact)
        if other and other!=group:
            # In the unusual case that a second variant of the same name already exists,
            # its weights are merged per vertex and only then is the source one deleted.
            for vertex in target.data.vertices:
                weight=next((entry.weight for entry in vertex.groups if entry.group==group.index),0.0)
                if weight>0.0: other.add([vertex.index],weight,'REPLACE')
            target.vertex_groups.remove(group)
        else:
            group.name=exact
        changed+=1
    return changed

def _reference_weight_names(ref):
    return reference_weight_names(ref)

def _armature_bone_names(armature):
    return armature_bone_names(armature)


DAYZ_GENERATED_ARMATURE='DayZ_Player_Weight_Armature'
DAYZ_PREVIEW_HIDDEN_BONES={
    'leftfoot','lefthipextra','leftkneeextra','leftleg','leftlegroll','lefttoebase','leftupleg','leftuplegroll',
    'rightfoot','righthipextra','rightkneeextra','rightleg','rightlegroll','righttoebase','rightupleg','rightuplegroll',
}

def _configure_dayz_weight_armature(arm, visible_weight_names=None):
    """Sets up the DayZ rig for the bind and shows only the chosen relevant part."""
    if not arm or arm.type!='ARMATURE':
        return
    arm.show_in_front=True
    arm.display_type='WIRE'
    arm.data.display_type='STICK'
    visible={name.lower() for name in visible_weight_names} if visible_weight_names else None
    for bone in arm.data.bones:
        key=bone.name.lower()
        bone.hide=(key in DAYZ_PREVIEW_HIDDEN_BONES) if visible is None else (key not in visible)

def _clothing_preview_bone_names(settings, ref=None):
    """Returns the bones that should be visible for the currently selected clothing type."""
    clothing_type=getattr(settings,'garment','') if settings else ''
    names={name.lower() for name in CLOTHING_REGION_GROUPS.get(clothing_type,())}
    if names: return names
    return _reference_weight_names(ref) if ref else None

def _real_dayz_rig_landmarks(side):
    """Uses the actual rest joints of the DayZ player rig in the scene.

    DayZ P3D weight groups are surface regions; their centre is suitable only
    as a fallback. The rig holds the exact joints and so removes the difference between
    the visualized skeleton and the axis the sleeve is fitted to.
    """
    try:
        settings=bpy.context.scene.dzob_clothing
        arm=settings.armature
    except Exception:
        arm=None
    if not arm or arm.type!='ARMATURE' or not arm.get('dayz_real_player_rig',False):
        return None
    prefix='Left' if side=='L' else 'Right'
    bones=arm.data.bones
    upper=bones.get(prefix+'Arm')
    fore=bones.get(prefix+'ForeArm') or bones.get(prefix+'ElbowExtra')
    wrist=bones.get(prefix+'WristExtra') or bones.get(prefix+'Hand')
    if not upper or not fore or not wrist:
        return None
    world=arm.matrix_world
    return world@upper.head_local,world@fore.head_local,world@wrist.head_local

def _local_player_rig():
    """The DayZ player rig already in the scene (DZOB's master rig loaded for clothing)."""
    for obj in bpy.data.objects:
        if obj.type=='ARMATURE' and obj.get('dayz_real_player_rig',False):
            return obj
    return None

def _load_local_dayz_player_rig(context, ref=None):
    """Load the real DayZ player rig: DZOB's bundled master rig (the joints of player_testing.xob).

    The body mesh the rig brings along is hidden; the reference body stays the visible body, and the
    clothing keeps the rig's exact rest joints.
    """
    existing=_local_player_rig()
    if existing:
        _configure_dayz_weight_armature(existing,_reference_weight_names(ref) if ref else None)
        return existing
    if context.object and context.object.mode!='OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    before=set(bpy.data.objects)
    try:
        result=bpy.ops.dzob.add_character_rig()
    except Exception as e:
        raise RuntimeError('The DayZ character rig could not be loaded: '+str(e))
    if 'FINISHED' not in result:
        raise RuntimeError('The bundled DayZ character rig (data/dayz_master_rig.blend) is missing')
    created=[o for o in bpy.data.objects if o not in before]
    armatures=[o for o in created if o.type=='ARMATURE']
    arm=max(armatures,key=lambda o:len(o.data.bones),default=None)
    if not arm:
        raise RuntimeError('The DayZ character rig has no armature')
    arm['dayz_real_player_rig']=True
    arm['dayz_do_not_export']=True
    for obj in created:
        if obj is arm: continue
        obj['dayz_do_not_export']=True
        if obj.type=='MESH':
            obj['dayz_player_preview_mesh']=True
            obj.hide_render=True; obj.hide_viewport=True; obj.hide_set(True)
    for pose_bone in arm.pose.bones:
        pose_bone.custom_shape=None
    _configure_dayz_weight_armature(arm,_reference_weight_names(ref) if ref else None)
    fake=bpy.data.objects.get(DAYZ_GENERATED_ARMATURE)
    if fake and fake!=arm:
        fake.hide_viewport=True; fake.hide_set(True)
    return arm

def _reference_group_center_by_name(ref, name):
    return _reference_group_center(ref,(name,))

def _create_dayz_weight_armature(context, ref):
    """Creates a Blender armature for Weight Paint from the local DayZ reference.

    A DayZ P3D carries the weights/bone names, not a Blender Armature object. The main
    chains are therefore built from the centres of these weight groups; the other DayZ groups
    get a short helper bone so that their transfer is not lost. The armature
    is a Blender preview/bind aid; the P3D export still uses the DayZ named
    selections, not the Blender bone datablock.
    """
    if not ref or ref.type!='MESH':
        raise RuntimeError('The DayZ weighted reference mesh is missing')
    old=bpy.data.objects.get(DAYZ_GENERATED_ARMATURE)
    if old and old.type=='ARMATURE':
        _configure_dayz_weight_armature(old)
        return old
    names=[vg.name for vg in ref.vertex_groups]
    if not names:
        raise RuntimeError('The reference has no DayZ Weight Paint groups')
    by_lower={name.lower():name for name in names}
    centers={key:_reference_group_center_by_name(ref,value) for key,value in by_lower.items()}
    refbb=_bbox_world(ref); scale=max(refbb[3].length*0.025,0.025)
    pelvis=centers.get('pelvis',refbb[2])
    spine=centers.get('spine',pelvis+Vector((0,0,scale*3)))
    spine1=centers.get('spine1',spine+Vector((0,0,scale)))
    spine2=centers.get('spine2',spine1+Vector((0,0,scale)))
    spine3=centers.get('spine3',spine2+Vector((0,0,scale)))
    neck=centers.get('neck',spine3+Vector((0,0,scale)))
    neck1=centers.get('neck1',neck+Vector((0,0,scale)))

    def point(key, fallback):
        return centers.get(key,fallback).copy()
    def elbow(side, shoulder, fore):
        return point(side+'elbowextra',(shoulder+fore)*0.5)
    def wrist(side, fore, hand):
        return point(side+'wristextra',fore.lerp(hand,0.82))

    joint={
        'pelvis':pelvis,'spine':spine,'spine1':spine1,'spine2':spine2,'spine3':spine3,
        'neck':neck,'neck1':neck1,
    }
    for side in ('left','right'):
        shoulder=point(side+'shoulder',spine3+Vector(((-1 if side=='left' else 1)*scale*2,0,0)))
        arm_mid=point(side+'arm',shoulder+Vector(((-1 if side=='left' else 1)*scale*2,0,-scale)))
        fore_mid=point(side+'forearm',arm_mid+Vector(((-1 if side=='left' else 1)*scale*2,0,-scale)))
        hand=point(side+'hand',fore_mid+Vector(((-1 if side=='left' else 1)*scale,0,-scale*0.4)))
        joint[side+'shoulder']=shoulder; joint[side+'elbow']=elbow(side,arm_mid,fore_mid)
        joint[side+'wrist']=wrist(side,fore_mid,hand); joint[side+'hand']=hand

    data=bpy.data.armatures.new(DAYZ_GENERATED_ARMATURE)
    arm=bpy.data.objects.new(DAYZ_GENERATED_ARMATURE,data)
    context.scene.collection.objects.link(arm)
    arm['dayz_generated_weight_armature']=True; arm['dayz_do_not_export']=True
    bpy.ops.object.select_all(action='DESELECT'); arm.select_set(True); context.view_layer.objects.active=arm
    bpy.ops.object.mode_set(mode='EDIT')
    bones={}
    major={
        'pelvis':(joint['pelvis'],joint['spine'],None),
        'spine':(joint['spine'],joint['spine1'],'pelvis'), 'spine1':(joint['spine1'],joint['spine2'],'spine'),
        'spine2':(joint['spine2'],joint['spine3'],'spine1'), 'spine3':(joint['spine3'],joint['neck'],'spine2'),
        'neck':(joint['neck'],joint['neck1'],'spine3'), 'neck1':(joint['neck1'],joint['neck1']+Vector((0,0,scale)),'neck'),
    }
    for side in ('left','right'):
        major.update({
            side+'shoulder':(joint['spine3'],joint[side+'shoulder'],'spine3'),
            side+'arm':(joint[side+'shoulder'],joint[side+'elbow'],side+'shoulder'),
            side+'forearm':(joint[side+'elbow'],joint[side+'wrist'],side+'arm'),
            side+'hand':(joint[side+'wrist'],joint[side+'hand'],side+'forearm'),
        })
    for key,name in by_lower.items():
        head,tail,parent=major.get(key,(centers.get(key,pelvis),centers.get(key,pelvis)+Vector((0,0,scale)), 'pelvis' if key!='pelvis' else None))
        if (tail-head).length<1e-6: tail=head+Vector((0,0,scale))
        bone=data.edit_bones.new(name); bone.head=head; bone.tail=tail; bones[key]=bone
    for key,(_head,_tail,parent) in major.items():
        if key in bones and parent in bones: bones[key].parent=bones[parent]
    # Roll/extra bones must follow their segment of the arm, otherwise
    # in the shoulder preview they would behave as if they belonged to the pelvis.
    extra_parent={}
    for side in ('left','right'):
        extra_parent.update({
            side+'armroll':side+'arm', side+'armextra':side+'arm', side+'elbowextra':side+'arm',
            side+'forearmroll':side+'forearm', side+'forearmextra':side+'forearm', side+'wristextra':side+'forearm',
            side+'handring':side+'hand', side+'handmiddle':side+'hand', side+'handindex':side+'hand',
            side+'handpinky1':side+'hand', side+'handthumb1':side+'hand',
        })
    for key,parent in extra_parent.items():
        if key in bones and parent in bones:
            bones[key].parent=bones[parent]
    for key,bone in bones.items():
        if bone.parent is None and key!='pelvis' and 'pelvis' in bones: bone.parent=bones['pelvis']
    bpy.ops.object.mode_set(mode='OBJECT')
    _configure_dayz_weight_armature(arm)
    return arm

def _ensure_dayz_weight_armature(context, settings, ref):
    """Returns the configured armature, or creates a local DayZ preview/bind rig."""
    arm=settings.armature
    if arm and arm.type=='ARMATURE' and not arm.get('dayz_generated_weight_armature',False):
        _configure_dayz_weight_armature(arm,_clothing_preview_bone_names(settings,ref))
        return arm,False
    try:
        arm=_load_local_dayz_player_rig(context,ref)
    except Exception:
        arm=_create_dayz_weight_armature(context,ref)
    settings.armature=arm
    _configure_dayz_weight_armature(arm,_clothing_preview_bone_names(settings,ref))
    return arm,True

def _remove_foreign_deform_groups(target, reference_names, armature=None):
    """Removes old skin weights, but keeps the non-bone DayZ selections.

    An imported FBX often carries groups from an entirely different rig. If they stay,
    Limit Total may then throw out the real DayZ weights. So a group is deleted only
    when it is clearly a deform bone of the source/DayZ armature; ordinary
    named selections (e.g. hiddenSelection) are kept.
    """
    arm_names=_armature_bone_names(armature)
    for mod in target.modifiers:
        if mod.type=='ARMATURE':
            arm_names.update(_armature_bone_names(mod.object))
    removed=0
    for vg in list(target.vertex_groups):
        if is_foreign_deform_group(vg.name,reference_names,arm_names):
            try:
                target.vertex_groups.remove(vg)
                removed+=1
            except Exception:
                pass
    return removed

def _set_armature_rest_pose(armature):
    if not armature or armature.type!='ARMATURE':
        return None
    old=armature.data.pose_position
    armature.data.pose_position='REST'
    return old

def _restore_armature_pose(armature, previous):
    if armature and armature.type=='ARMATURE' and previous is not None:
        armature.data.pose_position=previous

def _bind_dayz_armature(target, armature, reference_names):
    """Attaches the mesh to the DayZ armature without changing its world-space position."""
    if not armature or armature.type!='ARMATURE':
        return False,'The DayZ Armature is not set or is not of type Armature'
    bones=_armature_bone_names(armature)
    matches,_missing=bone_match_stats(reference_names,bones)
    if not matches:
        return False,'The armature has no bone names matching the DayZ reference'
    before=target.matrix_world.copy()
    for mod in list(target.modifiers):
        if mod.type=='ARMATURE' and mod.object!=armature:
            target.modifiers.remove(mod)
    mod=next((m for m in target.modifiers if m.type=='ARMATURE' and m.object==armature),None)
    if not mod:
        mod=target.modifiers.new(name='DayZ Armature (Rest Pose)',type='ARMATURE')
        mod.object=armature
    # The DayZ runtime uses classic linear skinning; Preserve Volume belongs
    # only to the temporary Auto Fit rig, not to the final exported weights.
    try: mod.use_deform_preserve_volume=False
    except Exception: pass
    # Parenting is for an overview in the Outliner, but the inverse is required: without it Blender
    # recomputes the object space and the jacket/sleeves visually "jump".
    target.parent=armature
    target.matrix_parent_inverse=armature.matrix_world.inverted_safe()
    target.matrix_world=before
    return True,f'Armature OK: {matches} matching DayZ bones'

def _transfer_vertex_weights(context, ref, target, clear_existing=True, armature=None):
    reference_names=_reference_weight_names(ref)
    if clear_existing:
        _remove_foreign_deform_groups(target,reference_names,armature)
    _copy_reference_vgroup_names(ref,target)
    _active_only(context,target)
    mod=target.modifiers.new(name='DayZ Weight Transfer',type='DATA_TRANSFER')
    mod.object=ref
    mod.use_vert_data=True
    mod.data_types_verts={'VGROUP_WEIGHTS'}
    mod.vert_mapping='POLYINTERP_NEAREST'
    try: mod.layers_vgroup_select_src='ALL'
    except Exception: pass
    try: mod.layers_vgroup_select_dst='NAME'
    except Exception: pass
    try:
        bpy.ops.object.modifier_apply(modifier=mod.name)
    except Exception:
        # When apply fails, the modifier stays visible and the user can apply it manually.
        return False
    _canonicalize_weight_group_names_for_armature(target,armature)
    return True

def _cleanup_weights(context,obj,threshold,max_influences,weight_names=None):
    """Cleans and normalizes only the DayZ bone groups, vertex by vertex.

    Blender's built-in `Clean/Limit Total` over ALL groups may count technical named
    selections towards the limit. This variant does not damage such selections and
    guarantees at most four real bone influences for the DayZ export.
    """
    names={n.lower() for n in (weight_names or [])}
    groups={g.index:g for g in obj.vertex_groups if not names or g.name.lower() in names}
    if not groups:
        return
    for v in obj.data.vertices:
        entries=[(entry.group,entry.weight) for entry in list(v.groups) if entry.group in groups]
        removed,normalized=normalized_weight_plan(entries,threshold,max_influences)
        for group_index in removed:
            groups[group_index].remove([v.index])
        for group_index,weight in normalized:
            groups[group_index].add([v.index],weight,'REPLACE')

def _weight_stats(obj,weight_names=None):
    names={n.lower() for n in (weight_names or [])}
    total=len(obj.data.vertices); unweighted=0; over=0; influences=[]
    for v in obj.data.vertices:
        gs=[g for g in v.groups if g.weight>1e-6 and (not names or obj.vertex_groups[g.group].name.lower() in names)]
        influences.append(len(gs))
        if not gs:unweighted+=1
        if len(gs)>4:over+=1
    return total,unweighted,over,(max(influences) if influences else 0)




# ================================================================ the clothing steps (DMT clothing operators)
#
# Every step takes the scene settings ``d`` (Scene.dzob_clothing) and returns the message to show; a
# problem the user has to fix is raised as RuntimeError.

def object_mode(context):
    if context.object and context.object.mode!='OBJECT' and bpy.ops.object.mode_set.poll():
        bpy.ops.object.mode_set(mode='OBJECT')


def source_object(context, d=None):
    """The imported clothing: the Model field of the DayZ tab, else the active mesh."""
    source=context.scene.dzob_project.source
    if source is not None and source.type=='MESH' and source.name in context.scene.objects:
        return source
    obj=context.object
    return obj if obj and obj.type=='MESH' else None


def working_target(context, d):
    """The garment the tools work on: the fitted result (``d.target``), else the imported model."""
    target=d.target
    if target is not None and target.type=='MESH' and target.name in context.scene.objects:
        return target
    return source_object(context,d)


def _require_mesh(obj, message):
    if not obj or obj.type!='MESH':
        raise RuntimeError(message)
    return obj


def fit_to_body(context, d):
    """Fit the whole import onto the DayZ body without clipping and give it the DayZ skin weights
    (DMT "fit to character + weights"). Returns (target, message, warning)."""
    from . import clothing_fit as fit
    from . import clothing_gear as gear
    from . import clothing_split as split
    object_mode(context)
    if d.garment not in fit.GARMENTS and d.garment not in gear.GEAR:
        raise RuntimeError('This garment type is not fitted automatically yet')
    selected=_require_mesh(source_object(context,d),'Import the clothing model first (step 1), or pick it in the Model field')
    ref=_resolved_clothing_reference(context,d,visible=True)
    source=_fresh_clothing_source(selected); parts=[o for o in _clothing_source_group(source) if o!=ref]
    _hide_stale_working_copies(source); started=time.time(); warning=''
    fit_name=source.name.split('.')[0]+'_DAYZ'
    ease=d.ease_mm*0.001
    if d.garment in gear.GEAR:
        target,log=gear.fit_gear(context,parts,ref,d.garment,fit_name,flip=d.flip,ease=ease)
    else:
        rig=split.find_rig(parts) if d.garment!='VEST' else None
        if rig:
            # a model with a skeleton: the pose of the source does not matter, the skeleton is aligned to DayZ and the shape taken from it
            split.normalize_rig(context,rig,parts); split.retarget_to_dayz(context,rig); context.view_layer.update()
            baked=split.bake_part(context,parts,fit_name)
            split.align_band(baked,fit.Body(ref),d.garment)
            target,log=fit.fit_garment(context,baked,ref,d.garment,name=fit_name,ease=ease,posed=True)
            for piece in baked: bpy.data.objects.remove(piece)
        else:
            warning=split.hanging_arms(parts) if d.garment in ('JACKET','SHIRT') else ''
            target,log=fit.fit_garment(context,parts,ref,d.garment,flip=d.flip,name=fit_name,ease=ease)
    target['dayz_clothing_working_batch']=f'dayz_working_{int(time.time()*1000)}'
    _hide_source_parts_after_work_copy(parts)
    d.target=target; _active_only(context,target)
    final=log['final']; layers=log.get('layers')
    message=('%s: inside the body %s %%, body through the cloth %d points, smallest gap %s mm, typical %s mm, %.0f s'
             %(target.name,final['inside_pct'],final['pokes'],final['min_mm'],final['median_mm'],time.time()-started))
    if layers:
        message+=' | over the layers %s: %d clashes'%(', '.join(layers['pod']) or 'the default waist',log.get('through_layers',0))
    if warning: message=warning+' | '+message
    warn=bool(warning or final['pokes'] or final['inside_pct'] or log.get('through_layers'))
    return target,message,warn


def autofit_only(context, d):
    """Scale and move a fresh working copy onto the DayZ reference without transferring weights."""
    _clear_legacy_sleeve_helpers()
    ref=_resolved_clothing_reference(context,d,visible=True)
    if ref:
        ref.hide_viewport=False; ref.hide_set(False)
    selected=working_target(context,d)
    if not selected or selected.type!='MESH' or selected==ref:
        raise RuntimeError('Import the clothing model first (step 1)')
    source=_fresh_clothing_source(selected)
    hidden=_hide_stale_working_copies(source)
    source_parts=_clothing_source_group(source)
    # The anatomical fit must not pile transformations onto an earlier `_DAYZ` result. With the safe working
    # copy on, a new one is made for this button too, not only for AUTO FIT + WEIGHT.
    if d.make_copy:
        work_batch=f"dayz_working_{int(time.time()*1000)}"
        coll=source.users_collection[0] if source.users_collection else context.collection
        parts=[]
        for obj in source_parts:
            copy=_duplicate_mesh_object(obj,coll,'_DAYZ')
            copy['dayz_clothing_working']=True
            copy['dayz_clothing_working_batch']=work_batch
            parts.append(copy)
        def volume(obj):
            dim=_bbox_world(obj)[3]
            return dim.x*dim.y*dim.z
        target=max(parts,key=volume)
        d.target=target
    else:
        parts=source_parts
        target=source
    rig_note=''
    if d.add_armature:
        try:
            _arm,created=_ensure_dayz_weight_armature(context,d,ref)
            if created: rig_note=' | loaded the DayZ player rig'
        except Exception as e:
            rig_note=' | the DayZ player rig is not available: '+str(e)
    factor,delta=_fit_objects_to_reference(parts,ref,d.fit_strength,d.fit_margin,d.garment,d.fit_by_preset)
    _set_clothing_rest_forward_offset(parts,ref,d.rest_forward_offset)
    # The source cut must not be re-posed by helper sleeve bones. This step only aligns the whole jacket in
    # space; the real Left/RightArm and Left/RightForeArm weights come from the DayZ reference afterwards and
    # the final deformer is the real DayZ player rig only.
    anat=None
    if d.garment in {'JACKET','SHIRT'}:
        sleeve_diagnostics=[]
        main,fields=_collect_arm_sources(parts,ref,d.sleeve_helper_scale,sleeve_diagnostics)
        moved,_rig=_apply_autofit_armature(parts,main,ref,fields,d.sleeve_fit_strength,False,True) if main and fields else (0,None)
        anat={'arms':moved,'fields':len(fields)}
    source_hidden=_hide_source_parts_after_work_copy(source_parts) if d.make_copy else 0
    bpy.ops.object.select_all(action='DESELECT')
    for o in parts:o.select_set(True)
    context.view_layer.objects.active=target
    extra=' | source pose Bone Heat -> DayZ REST' if anat else ' | no sleeve fit'
    message='Auto fit of the WHOLE MODEL (%d parts): scale x%.4f; move X %.3f, Y %.3f, Z %.3f'%(len(parts),factor,delta.x,delta.y,delta.z)+extra+rig_note
    if selected!=source:
        message+=' | the source was reset to the original import'
    if d.make_copy:
        message+=' | made a clean working copy, original parts hidden: %d'%source_hidden
    if hidden:
        message+=' | hidden old _DAYZ copies: %d'%hidden
    return message


def prepare(context, d):
    """Working copy, optionally joined, fitted to the DayZ reference, with the weight paint transferred
    (DMT "AUTO FIT + WEIGHT", the older fit)."""
    _clear_legacy_sleeve_helpers()
    ref=_resolved_clothing_reference(context,d,visible=False)
    if ref:
        ref.hide_viewport=False; ref.hide_set(False)
    selected=working_target(context,d)
    if not selected or selected.type!='MESH':
        raise RuntimeError('Import the clothing model first (step 1)')
    src=_fresh_clothing_source(selected)
    if ref and ref.type!='MESH':
        raise RuntimeError('The DayZ reference must be a mesh')
    hidden=_hide_stale_working_copies(src)

    # Downloaded OBJ files often hold tens to hundreds of parts. With the option on, every selected mesh
    # except the reference and the armature is processed.
    candidates=[]
    if d.join_selected:
        # The whole import batch first: the Blender selection is often lost when clicking in the UI
        candidates=[o for o in _clothing_source_group(src) if o!=ref]
        if len(candidates)<=1:
            chosen=[o for o in context.selected_objects if o.type=='MESH' and o!=ref]
            if len(chosen)>1:candidates=chosen
    if not candidates:candidates=[src]

    work=[]
    work_batch=f"dayz_working_{int(time.time()*1000)}"
    if d.make_copy:
        coll=src.users_collection[0] if src.users_collection else context.collection
        for o in candidates:
            copy=_duplicate_mesh_object(o,coll,'_DAYZ')
            copy['dayz_clothing_working_batch']=work_batch
            work.append(copy)
    else:
        work=list(candidates)
        for o in work:
            o['dayz_clothing_working_batch']=work_batch
    # Auto fit runs BEFORE the parts are joined: one shared anatomical deformation field for ALL mesh parts,
    # so zips, buttons, straps and other details need not be guessed per object.
    notes=[]
    if selected!=src:
        notes.append('The new copy starts from the original import (the old _DAYZ result was skipped)')
    if hidden:
        notes.append('Hidden old _DAYZ copies: %d'%hidden)
    # The real rig must exist before the weight transfer and the binding
    if ref and d.add_armature:
        try:
            _arm,created=_ensure_dayz_weight_armature(context,d,ref)
            if created: notes.append('Loaded the DayZ player rig')
        except Exception as e:
            notes.append('The DayZ player rig is not available: '+str(e))
    if ref and d.auto_fit:
        _fit_objects_to_reference(work,ref,d.fit_strength,d.fit_margin,d.garment,d.fit_by_preset)
        _set_clothing_rest_forward_offset(work,ref,d.rest_forward_offset)
        if d.garment in {'JACKET','SHIRT'}:
            sleeve_diagnostics=[]
            main,fields=_collect_arm_sources(work,ref,d.sleeve_helper_scale,sleeve_diagnostics)
            moved,_rig=_apply_autofit_armature(work,main,ref,fields,d.sleeve_fit_strength,False,True) if main and fields else (0,None)
            notes.append('Source pose Bone Heat -> DayZ REST (arms %d, fields %d)'%(moved,len(fields)))
        notes.append('Auto Fit')

    target=_join_working_parts(context,work,src.name+'_DAYZ') if len(work)>1 else work[0]
    if not target:
        raise RuntimeError('The working mesh could not be made')
    target['dayz_clothing_type']=d.garment
    target['dayz_clothing_working']=True
    target['dayz_clothing_working_batch']=work_batch
    # The next fit must work on the mesh just prepared, not on the original import again
    d.target=target

    if (not ref) and d.auto_fit:
        notes.append('Auto Fit skipped (no DayZ reference)')

    reference_names=_reference_weight_names(ref) if ref else set()
    previous_pose=_set_armature_rest_pose(d.armature)
    try:
        if ref and d.transfer_weights:
            ok=_transfer_vertex_weights(context,ref,target,d.clear_existing_weights,d.armature)
            _cleanup_weights(context,target,d.weight_clean,d.max_influences,reference_names)
            notes.append('Weight transfer in the REST pose' if ok else 'The weight transfer modifier was left unapplied')
        elif d.transfer_weights:
            notes.append('Weight transfer skipped (no DayZ reference)')

        arm=d.armature
        if arm and d.add_armature:
            bound,message=_bind_dayz_armature(target,arm,reference_names)
            notes.append(message if bound else 'Armature not attached: '+message)
    finally:
        _restore_armature_pose(d.armature,previous_pose)

    source_hidden=_hide_source_parts_after_work_copy(candidates) if d.make_copy else 0
    if source_hidden:
        notes.append('The original model is hidden (%d parts); only the working copy is left'%source_hidden)

    total,unweighted,over,maxinf=_weight_stats(target,reference_names)
    _active_only(context,target)
    return ('Result: %s | vertices %d | without weight %d | max. influences %d. '%(target.name,total,unweighted,maxinf))+'; '.join(notes)


def transfer_weights(context, d):
    """Load / check the DayZ player rig, transfer the bone weights from the reference and bind the garment
    to the rig in the REST pose."""
    target=working_target(context,d)
    ref=_resolved_clothing_reference(context,d,visible=False)
    if ref:
        ref.hide_viewport=False; ref.hide_set(False)
    if not target or target.type!='MESH' or not ref or ref.type!='MESH':
        raise RuntimeError('Fit the clothing first; the DayZ reference body is needed too')
    reference_names=_reference_weight_names(ref)
    auto_armature_note=''
    if d.add_armature:
        try:
            _arm,created=_ensure_dayz_weight_armature(context,d,ref)
            if created: auto_armature_note=' | loaded the DayZ player rig'
        except Exception as e:
            auto_armature_note=' | the DayZ player rig is not available: '+str(e)
    previous_pose=_set_armature_rest_pose(d.armature)
    bound_message=''
    try:
        _transfer_vertex_weights(context,ref,target,d.clear_existing_weights,d.armature)
        _cleanup_weights(context,target,d.weight_clean,d.max_influences,reference_names)
        if d.armature and d.add_armature:
            bound,bound_message=_bind_dayz_armature(target,d.armature,reference_names)
            bound_message=' | '+(bound_message if bound else 'Armature not attached: '+bound_message)
    finally:
        _restore_armature_pose(d.armature,previous_pose)
    total,unweighted,over,maxinf=_weight_stats(target,reference_names)
    return 'Weight paint in the REST pose: %d vertices, without weight %d, max. influences %d'%(total,unweighted,maxinf)+bound_message+auto_armature_note


def validate_weights(target):
    """(message, problem) of the weight paint: unweighted vertices and vertices over four bones."""
    total,unweighted,over,maxinf=_weight_stats(target)
    groups=len(target.vertex_groups)
    message='%s: %d vertices | vertex groups %d | without weight %d | over 4 influences %d | maximum %d'%(target.name,total,groups,unweighted,over,maxinf)
    return message,bool(unweighted or over)


def validate_armature(context, d):
    """(message, complete) of the DayZ armature: the bone names of the reference it has, and its pose."""
    arm=d.armature
    if not arm or arm.type!='ARMATURE':
        raise RuntimeError('Load the DayZ player rig first')
    ref=_resolved_clothing_reference(context,d,visible=False)
    if not ref or ref.type!='MESH':
        raise RuntimeError('The DayZ reference must be a mesh')
    expected=_reference_weight_names(ref); bones=_armature_bone_names(arm)
    matched,missing=bone_match_stats(expected,bones)
    pose_note='REST' if arm.data.pose_position=='REST' else 'POSE (the transfer switches it to REST for a moment)'
    message='Armature: %d/%d DayZ bones | %s'%(matched,len(expected),pose_note)
    if missing:
        message+=' | missing: '+', '.join(missing[:8])
    return message,matched==len(expected)


def show_rig_overlay(context, d):
    """The clothing mesh white and the real DayZ player rig red over it."""
    target=_require_mesh(working_target(context,d),'Fit the clothing first')
    ref=_resolved_clothing_reference(context,d,visible=False)
    if ref:
        ref.hide_viewport=False; ref.hide_set(False)
    try:
        arm,_created=_ensure_dayz_weight_armature(context,d,ref)
    except Exception as e:
        raise RuntimeError('The DayZ player rig cannot be loaded: '+str(e))
    _set_armature_rest_pose(arm)
    _configure_dayz_weight_armature(arm,_reference_weight_names(ref))
    arm.show_in_front=True; arm.display_type='WIRE'; arm.color=(1.0,0.02,0.02,1.0)
    arm.data.display_type='STICK'
    for bone in arm.data.bones:
        try:
            bone.color.palette='CUSTOM'
            bone.color.custom.normal=(0.95,0.01,0.01)
            bone.color.custom.active=(1.0,0.15,0.05)
            bone.color.custom.select=(1.0,0.25,0.08)
        except Exception:
            pass
    target.color=(0.92,0.92,0.92,1.0)
    target.display_type='SOLID'
    target.show_wire=False
    # The rig can bring more player meshes along: hidden in the preview; the DayZ reference stays visible to
    # check the clothing against the body.
    for obj in bpy.data.objects:
        if obj!=target and obj!=ref and obj.type=='MESH' and obj.get('dayz_do_not_export',False):
            obj.hide_viewport=True; obj.hide_set(True)
    screen=context.screen
    for area in (screen.areas if screen else ()):
        if area.type=='VIEW_3D':
            for space in area.spaces:
                if space.type=='VIEW_3D':
                    # SINGLE ignores the earlier vertex colour diagnostics: the cloth really is white while the
                    # bones keep their own red bone colour and stay visible over the model.
                    space.shading.type='SOLID'
                    space.shading.color_type='SINGLE'
                    space.shading.single_color=(0.92,0.92,0.92)
    _active_only(context,target)
    return 'Preview: white clothing + red DayZ player rig in the REST pose.'


def pose_controls(context, d):
    """Open the rig the garment is bound to in Pose Mode: rotating and scaling bones poses the garment."""
    # The DayZ reference body has to stay in the viewport while posing
    ref=_resolved_clothing_reference(context,d,visible=True)
    if ref and ref.type=='MESH':
        ref.hide_viewport=False
        ref.hide_set(False)
    arm,_created=_ensure_dayz_weight_armature(context,d,ref)
    target=working_target(context,d)
    bound=target and target.type=='MESH' and any(mod.type=='ARMATURE' and mod.object==arm for mod in target.modifiers)
    if not bound:
        raise RuntimeError('The model is not bound to the rig yet. Use "Transfer DayZ Bones + Weights" first')
    relevant={name.lower() for name in CLOTHING_REGION_GROUPS.get(d.garment,())}
    relevant.add('pelvis')
    _configure_dayz_weight_armature(arm,relevant)
    object_mode(context)
    bpy.ops.object.select_all(action='DESELECT')
    arm.hide_set(False); arm.hide_viewport=False; arm.select_set(True)
    context.view_layer.objects.active=arm
    arm.data.pose_position='POSE'
    bpy.ops.object.mode_set(mode='POSE')
    for bone in arm.data.bones:
        bone.select=(not bone.hide and bone.name.lower() in relevant)
        bone.select_head=bone.select; bone.select_tail=bone.select
    arm.data.bones.active=next((bone for bone in arm.data.bones if bone.select),None)
    screen=context.screen
    for area in (screen.areas if screen else ()):
        if area.type=='VIEW_3D':
            for space in area.spaces:
                if space.type=='VIEW_3D': space.show_gizmo=True
    return ('Pose Mode: pick a bone and use R or S (or the transform gizmo); the bound model and the DayZ '
            'reference body stay visible. Put the rig back to REST before the export.')


def restore_rig_rest(context, d):
    arm=d.armature
    if not arm or arm.type!='ARMATURE':
        raise RuntimeError('The DayZ rig is not loaded')
    object_mode(context)
    for pose_bone in arm.pose.bones: pose_bone.matrix_basis.identity()
    arm.data.pose_position='REST'
    return 'The DayZ rig is back in its clean REST pose; safe for the transfer and the export.'


def bake_pose_to_rest(context, d):
    """Apply the current Pose Mode deformation to the clothing geometry, keep the DayZ weights, rig to REST."""
    target=working_target(context,d); arm=d.armature
    if not target or target.type!='MESH' or not arm or arm.type!='ARMATURE':
        raise RuntimeError('No bound clothing mesh or DayZ rig')
    modifier=next((mod for mod in target.modifiers if mod.type=='ARMATURE' and mod.object==arm),None)
    if not modifier:
        raise RuntimeError('The model is not bound to the DayZ rig. Transfer the DayZ bones + weights first')
    # Applying the Armature modifier in the current pose writes the bone motion into the mesh. The vertex
    # groups stay unchanged.
    object_mode(context)
    _active_only(context,target)
    bpy.ops.object.modifier_apply(modifier=modifier.name)
    new_modifier=target.modifiers.new(name='DayZ Armature (Rest Pose)',type='ARMATURE')
    new_modifier.object=arm
    try: new_modifier.use_deform_preserve_volume=False
    except Exception: pass
    for pose_bone in arm.pose.bones: pose_bone.matrix_basis.identity()
    arm.data.pose_position='REST'
    return 'The current pose is written into the model as its new REST geometry; the DayZ weight paint is kept.'


def create_ground_model(context, d, source=None):
    """A separate static folded ground copy made from the real geometry of the clothing (the original stays)."""
    source=_require_mesh(source or working_target(context,d),'Pick the clothing mesh to make the ground model from')
    bb=_bbox_world(source)
    if not bb:
        raise RuntimeError('The size of the source mesh cannot be read')
    mn,mx,center,dims=bb
    # A real copy of the mesh data, not stand-in boxes. The height of the jacket is split into three layers
    # and wide sleeves are tucked in. UVs and materials stay, so the ground model still looks like the same
    # piece of clothing with its zips, seams and texture.
    width=max(dims.x*0.70,0.08)
    length=max(dims.z*0.42,0.08)
    height=max(min(dims.z*0.13,width*0.30),0.025)
    coll=source.users_collection[0] if source.users_collection else context.collection
    ground=source.copy()
    ground.data=source.data.copy()
    ground.name=source.name+'_Ground_Folded'
    coll.objects.link(ground)
    ground.parent=None
    for mod in list(ground.modifiers):
        ground.modifiers.remove(mod)
    source_world=source.matrix_world.copy()
    ground.matrix_world=source_world
    inv=source_world.inverted_safe()
    half_width=max(dims.x*0.5,1e-6)
    height_range=max(dims.z,1e-6)
    for vert in ground.data.vertices:
        point=source_world @ vert.co
        # Three folds along the length: 0..1 within a layer gives the length of the bundle, the integer part
        # the height of that layer of folded cloth.
        strip=max(0.0,min(2.999,(point.z-mn.z)/height_range*3.0))
        layer=int(strip)
        along=strip-layer
        side=(point.x-center.x)/half_width
        abs_side=min(abs(side),1.0)
        # Sleeves (the outer third of the width) are tucked under the upper layers
        if abs_side>0.46:
            tuck=(abs_side-0.46)/0.54
            folded_side=(0.46-tuck*0.30)*(1.0 if side>=0 else -1.0)
            layer=min(2,layer+1)
        else:
            folded_side=side*0.92
        new_world=Vector((
            center.x+folded_side*width*0.5,
            center.y+(along-0.5)*length+(point.y-center.y)*0.16,
            mn.z+height*(0.16+layer*0.28)+(point.y-center.y)*0.035,
        ))
        vert.co=inv @ new_world
    ground.data.update()
    ground.name=source.name+'_Ground_Folded'
    ground['dayz_clothing_ground_model']=True
    ground['dayz_ground_source']=source.name
    ground['dayz_clothing_type']=d.garment
    _active_only(context,ground)
    return ground,'Ground model made: %s (a folded copy of the real geometry, the original is unchanged)'%ground.name


# ------------------------------------------------------------------------------- test animations

TEST_ANIMATION_ITEMS=(
    ('HANDS_UP','Hands Up','Checks the shoulders, elbows and wrists'),
    ('CROUCH','Crouch','Checks the pelvis, thighs and knees'),
    ('WALK','Walk in Place','Checks the sleeves, legs and weight transitions'),
    ('ATTACK','Attack','Checks the shoulders, torso and hands'),
)
TEST_POSES={
    'HANDS_UP': {'leftarm':(0,-1.5,0.25),'rightarm':(0,1.5,-0.25),'leftforearm':(0,-0.55,0),'rightforearm':(0,0.55,0)},
    'CROUCH': {'pelvis':(0.35,0,0),'leftupleg':(-0.75,0,0),'rightupleg':(-0.75,0,0),'leftleg':(0.85,0,0),'rightleg':(0.85,0,0)},
    'WALK': {'leftarm':(-0.55,0,0),'rightarm':(0.55,0,0),'leftupleg':(0.55,0,0),'rightupleg':(-0.55,0,0),'leftleg':(-0.4,0,0),'rightleg':(0.4,0,0)},
    'ATTACK': {'spine2':(0,0,0.3),'leftarm':(-0.9,-0.25,0),'rightarm':(-0.9,0.25,0),'leftforearm':(-0.45,0,0),'rightforearm':(-0.45,0,0)},
}
TEST_ACTION_PREFIX='SA_DayZ_WeightTest_'


def test_animation(context, arm, preset):
    """A short hand-keyed pose test on the rig (when no vanilla clip is at hand)."""
    from . import compat
    if not arm or arm.type!='ARMATURE':
        raise RuntimeError('Load the DayZ player rig first')
    action=bpy.data.actions.get(TEST_ACTION_PREFIX+preset) or bpy.data.actions.new(TEST_ACTION_PREFIX+preset)
    compat.clear_action(action); arm.animation_data_create(); arm.animation_data.action=action
    names={bone.name.lower():bone for bone in arm.pose.bones}
    poses=TEST_POSES[preset]
    for bone in arm.pose.bones:
        bone.rotation_mode='XYZ'; bone.rotation_euler=(0,0,0); bone.keyframe_insert('rotation_euler',frame=1)
    for key,rotation in poses.items():
        bone=names.get(key)
        if bone: bone.rotation_euler=rotation; bone.keyframe_insert('rotation_euler',frame=12)
    if preset=='WALK':
        for key,rotation in poses.items():
            bone=names.get(key)
            if bone: bone.rotation_euler=tuple(-v for v in rotation); bone.keyframe_insert('rotation_euler',frame=24)
        end=36
    else: end=24
    for bone in arm.pose.bones:
        bone.rotation_euler=(0,0,0); bone.keyframe_insert('rotation_euler',frame=end)
    arm.data.pose_position='POSE'
    context.scene.frame_start=1; context.scene.frame_end=end; context.scene.frame_set(1)
    return 'The test animation %s is ready in the Timeline.'%preset


def clear_test_animation(context, arm):
    if arm and arm.animation_data and arm.animation_data.action and arm.animation_data.action.name.startswith(TEST_ACTION_PREFIX):
        arm.animation_data.action=None
    return 'The test animation was removed.'


# ----------------------------------------------------------------------- vanilla weight preview

# The vanilla clips are never part of the add-on: they are read from the user's unpacked game data under the
# project root (P:\).
VANILLA_DAYZ_CLIPS={
    'IDLE': ('Idle', r'DZ\anims\anm\player\moves\unarmed\p_erc_idle.anm'),
    'WALK': ('Walk', r'DZ\anims\anm\player\moves\unarmed\p_erc_walkF.anm'),
    'RUN': ('Run', r'DZ\anims\anm\player\moves\unarmed\p_erc_runF.anm'),
    'CROUCH_IDLE': ('Crouch', r'DZ\anims\anm\player\moves\unarmed\p_cro_idle.anm'),
    'CROUCH_WALK': ('Crouch Walk', r'DZ\anims\anm\player\moves\unarmed\p_cro_walkF.anm'),
    'PUNCH_R': ('Right Punch', r'DZ\anims\anm\player\attacks\unarmed\p_erc_attackR_01_ras.anm'),
    'PUNCH_L': ('Left Punch', r'DZ\anims\anm\player\attacks\unarmed\p_erc_attackL_01_ras.anm'),
    'HEAVY_PUNCH': ('Heavy Punch', r'DZ\anims\anm\player\attacks\unarmed\p_erc_attackR_charged_R_01.anm'),
}
VANILLA_ACTION_PREFIX='DayZ_Vanilla_'


def vanilla_clip_path(key):
    from . import library
    _label,game_path=VANILLA_DAYZ_CLIPS[key]
    return library.resolve(game_path)


def _apply_vanilla_anm(context, arm, filepath, key):
    """Import one vanilla .anm onto the rig with DZOB's .anm importer. Returns (action, animated bones)."""
    from . import compat
    if not os.path.isfile(filepath):
        raise RuntimeError('Animation not found: '+filepath)
    object_mode(context)
    bpy.ops.object.select_all(action='DESELECT'); arm.hide_set(False); arm.hide_viewport=False; arm.select_set(True)
    context.view_layer.objects.active=arm
    arm.animation_data_create(); arm.animation_data.action=None
    # The next clip must not be imported over the pose of the previous one
    for bone in arm.pose.bones: bone.matrix_basis.identity()
    context.scene.frame_set(0); context.view_layer.update()
    old=bpy.data.actions.get(VANILLA_ACTION_PREFIX+key)
    if old:
        if arm.animation_data.action==old: arm.animation_data.action=None
        bpy.data.actions.remove(old)
    result=bpy.ops.dzob.import_anm(filepath=filepath,gear_ik_filepath='')
    if context.object and context.object.mode!='OBJECT': bpy.ops.object.mode_set(mode='OBJECT')
    action=arm.animation_data.action if arm.animation_data else None
    if 'FINISHED' not in result or not action or not compat.action_fcurves(action):
        raise RuntimeError('The .anm import made no Blender action from '+os.path.basename(filepath))
    action.name=VANILLA_ACTION_PREFIX+key
    return action,compat.action_group_count(action)


def _start_weight_preview(context):
    try:
        if context.screen and not context.screen.is_animation_playing: bpy.ops.screen.animation_play()
    except Exception: pass


_DAYZ_LOWER_BODY_BONES={'lefthipextra','leftupleg','leftuplegroll','leftkneeextra','leftleg','leftlegroll','leftfoot','lefttoebase','righthipextra','rightupleg','rightuplegroll','rightkneeextra','rightleg','rightlegroll','rightfoot','righttoebase'}


def _remove_upper_clothing_leg_weights(obj, clothing_type):
    if clothing_type not in {'JACKET','SHIRT','VEST','BACKPACK'}: return 0
    removed=0
    for group in list(obj.vertex_groups):
        if group.name.strip().lower() in _DAYZ_LOWER_BODY_BONES: obj.vertex_groups.remove(group);removed+=1
    return removed


def _repair_pants_preview_weights(context, arm, reference, obj, settings):
    if not reference or obj==reference or settings.garment!='PANTS' or obj.get('dayz_pants_preview_weights')=='full-body-v1': return False
    previous=arm.data.pose_position
    try:
        arm.data.pose_position='REST';context.view_layer.update()
        copied=_transfer_vertex_weights(context,reference,obj,True,arm)
        if copied:
            _cleanup_weights(context,obj,settings.weight_clean,settings.max_influences,_reference_weight_names(reference))
            obj['dayz_pants_preview_weights']='full-body-v1'
        return bool(copied)
    finally:
        arm.data.pose_position=previous;context.view_layer.update()


def _activate_weight_preview(context, arm):
    arm.data.pose_position='POSE';arm.hide_viewport=False;arm.hide_set(False);arm.show_in_front=True
    arm.display_type='WIRE';arm.data.display_type='OCTAHEDRAL'
    for bone in arm.data.bones: bone.hide=False
    for pose_bone in arm.pose.bones: pose_bone.custom_shape=None
    body=None
    try:
        body=_ensure_builtin_reference(context,visible=True)
        body['dayz_do_not_export']=True;body['dayz_player_preview_mesh']=True
        body.display_type='WIRE';body.show_in_front=False
        _canonicalize_weight_group_names_for_armature(body,arm)
        _bind_dayz_armature(body,arm,_reference_weight_names(body))
    except Exception: pass
    for obj in bpy.data.objects:
        if obj.type=='MESH' and obj.parent==arm and obj!=body:
            obj.hide_viewport=True;obj.hide_set(True);obj.hide_render=True
    settings=context.scene.dzob_clothing;target=settings.target
    if target and target.type=='MESH':
        try:
            ref=_resolved_clothing_reference(context,settings,visible=False);names=_reference_weight_names(ref)
            for part in _clothing_source_group(target):
                if part.type=='MESH':
                    part.hide_viewport=False;part.hide_set(False);part.hide_render=False
                    _canonicalize_weight_group_names_for_armature(part,arm);_remove_upper_clothing_leg_weights(part,settings.garment);_repair_pants_preview_weights(context,arm,body,part,settings);_bind_dayz_armature(part,arm,names)
        except Exception: pass
    if body:
        body.hide_viewport=False;body.hide_set(False);body.hide_render=True
        body.display_type='WIRE'
    context.view_layer.update()


def load_player_rig(context, d):
    """The real DayZ player rig into the scene and into the Armature field. Returns (armature, message)."""
    ref=_resolved_clothing_reference(context,d,visible=False)
    arm=_load_local_dayz_player_rig(context,ref)
    d.armature=arm
    matches=bone_match_stats(_reference_weight_names(ref),_armature_bone_names(arm))[0] if ref else 0
    return arm,'DayZ player rig loaded: %d bones, %d match the DayZ weight paint groups.'%(len(arm.data.bones),matches)


def prepare_vanilla_preview(context, d):
    """Load the player rig and the vanilla clips once, bind the garment and play the walk."""
    from . import library
    if not library.resolve('DZ'):
        raise RuntimeError('The vanilla game data (P:\\DZ) is not found. Set the project root in Paths & Vanilla Library')
    arm=d.armature
    if not arm or arm.type!='ARMATURE':
        arm,_message=load_player_rig(context,d)
    loaded=[]; errors=[]
    for key,(label,_game_path) in VANILLA_DAYZ_CLIPS.items():
        path=vanilla_clip_path(key)
        if not path: continue
        try:
            _action,mapped=_apply_vanilla_anm(context,arm,path,key)
            if mapped: loaded.append(label)
        except Exception as error:
            errors.append('%s: %s'%(label,error))
    if not loaded:
        raise RuntimeError('The player rig is loaded, but no vanilla clip could be prepared'+(' ('+errors[0]+')' if errors else ''))
    arm.animation_data.action=bpy.data.actions.get(VANILLA_ACTION_PREFIX+'WALK') or bpy.data.actions.get(VANILLA_ACTION_PREFIX+next(iter(VANILLA_DAYZ_CLIPS)))
    _activate_weight_preview(context,arm);context.scene.frame_set(1);_start_weight_preview(context)
    return 'Weight preview ready: player rig + %d vanilla animations. The walk is playing.'%len(loaded)


def play_vanilla_preview(context, d, clip):
    key=clip if clip in VANILLA_DAYZ_CLIPS else 'WALK'
    label,_path=VANILLA_DAYZ_CLIPS[key];arm=d.armature;action=bpy.data.actions.get(VANILLA_ACTION_PREFIX+key)
    if not arm or arm.type!='ARMATURE' or not action:
        raise RuntimeError('Prepare the weight preview first')
    arm.animation_data_create();arm.animation_data.action=action
    _activate_weight_preview(context,arm);context.scene.frame_start=0;context.scene.frame_end=max(1,int(action.frame_range[1]))
    context.scene.frame_set(1);_start_weight_preview(context)
    return 'The vanilla animation "%s" is active and playing.'%label


def cleanup_helpers(context):
    _clear_legacy_sleeve_helpers()
    return 'Removed the old AutoFit / helper rigs. The DayZ player rig and the DayZ reference stayed.'
