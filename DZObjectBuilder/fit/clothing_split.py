# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""Splitting a whole soldier model into clothing pieces and aligning its skeleton to the DayZ pose."""
import os
import re

import numpy as np
import bpy
from mathutils import Matrix, Vector

from . import clothing_fit as fit
from . import clothing_gear as gear

# piece: (name of the collection and the FBX, type for the fit, keywords of materials and objects)
PARTS=(
    ('Helmet','HEADGEAR',('helmet','helm','cap','hat')),
    ('Mask','MASK',('head','mask','balaclava','face','gaiter')),
    ('Glasses','GLASSES',('glass','glus','goggle')),
    ('Jacket','JACKET',('kitel','jacket','top','shirt','coat','hoodie','tunic')),
    ('Vest','VEST',('plate','vest','carrier','armor')),
    ('Belt','BELT',('belt',)),
    ('Pants','PANTS',('pants','trouser','cargo','jeans')),
    ('Gloves','GLOVES',('glove',)),
    ('Boots','BOOTS',('boot','shoe')),
)
PART_TYPE={name:kind for name,kind,_keys in PARTS}
COLLECTION_PREFIX='DayZ Piece - '
IGNORE=('eye','teeth','tongue','dummy')

# (DayZ bone, name pattern of the source bone; {s} is the side)
LIMB_CHAINS=(
    ('arm',(r'upperarm|upper_arm|^(mixamorig:)?(left|right)arm$|shoulder ?2$',r'forearm|lowerarm|lower_arm|elbow$',r'hand$|wrist$')),
    ('leg',(r'thigh|upleg|upperleg',r'calf|lowerleg|shin|(left|right)leg$|knee$',r'foot$|ankle$')),
)


def _world_verts(obj):
    depsgraph=bpy.context.evaluated_depsgraph_get(); evaluated=obj.evaluated_get(depsgraph); mesh=evaluated.to_mesh()
    out=np.zeros(len(mesh.vertices)*3); mesh.vertices.foreach_get('co',out); evaluated.to_mesh_clear()
    world=np.array(obj.matrix_world); V=out.reshape(-1,3)
    return V@world[:3,:3].T+world[:3,3]


def _is_skin(obj):
    """A part with a skin texture (face, hands): the colour where the UVs are, not the whole texture, which is often shared by more parts."""
    mat=next((m for m in obj.data.materials if m and m.use_nodes),None)
    image=next((n.image for n in mat.node_tree.nodes if n.type=='TEX_IMAGE' and n.image),None) if mat else None
    if image is None or not obj.data.uv_layers or not image.size[0]: return False
    w,h=image.size; px=np.empty(w*h*4,dtype=np.float32); image.pixels.foreach_get(px); px=px.reshape(h,w,4)
    uv=np.empty(len(obj.data.loops)*2); obj.data.uv_layers.active.data.foreach_get('uv',uv); uv=uv.reshape(-1,2)[::max(len(uv)//1200,1)]
    x=np.clip((uv[:,0]%1.0)*w,0,w-1).astype(int); y=np.clip((uv[:,1]%1.0)*h,0,h-1).astype(int); rgb=px[y,x,:3]
    r,g,b=rgb[:,0],rgb[:,1],rgb[:,2]; high=rgb.max(1); low=rgb.min(1); sat=(high-low)/np.maximum(high,1e-6)
    # skin: red above green above blue, medium saturation, not dark
    skin=(r>g)&(g>b)&(r>0.25)&(sat>0.18)&(sat<0.7)&((r-g)>0.04)
    return bool(skin.mean()>0.6)


def classify(obj,height):
    """Name of the piece from the material and object names; pouches and straps by their position on the body."""
    names=' '.join([obj.name]+[m.name for m in obj.data.materials if m]).lower()
    # a short word must start at a word boundary, otherwise 'top' is found in 'RetopoFlow'; a longer one may be glued on ('rusjacket', 'rusboots')
    def has(word): return (word in names) if len(word)>=4 else re.search(r'(^|[^a-z])'+word,names) is not None
    if any(has(word) for word in IGNORE): return None
    # the character's skin is not carried over: DayZ has its own body
    if _is_skin(obj): return None
    V=_world_verts(obj); center=(V.min(0)+V.max(0))*0.5; z0,z1=V[:,2].min()/height,V[:,2].max()/height
    pouch=has('pouch') or has('bag')
    if has('helm'):
        # patches on the plate often use the helmet material, they are told apart by height
        return 'Helmet' if z1>0.85 else 'Vest'
    if not pouch:
        for name,_kind,keys in PARTS:
            if any(has(word) for word in keys): return name
    zc=center[2]/height
    if obj.get('dmt_gear_piece'):
        # gear from a shared texture (pouches, straps, pads): a rigid piece, never trouser or jacket cloth
        if zc>0.86: return 'Helmet' if (V[:,2].max()/height>0.97 and np.ptp(V[:,0])>0.17) else 'Glasses'
        if zc>0.80 and abs(center[0])<0.12 and np.ptp(V[:,0])<0.30: return 'Mask'
        return 'Vest' if zc>0.52 else 'Belt'
    # at the top: a helmet covers the crown and is as wide as the head, glasses are narrow and in front
    if zc>0.86: return 'Helmet' if (V[:,2].max()/height>0.97 and np.ptp(V[:,0])>0.17) else 'Glasses'
    # by the head only what really sits on the head; a radio or a vest collar on the chest belongs to the vest
    if zc>0.80 and abs(center[0])<0.12 and np.ptp(V[:,0])<0.30: return 'Mask'
    if zc>0.56: return 'Vest'
    if zc>0.38: return 'Belt'
    return 'Pants'


def _named(obj):
    names=' '.join([obj.name]+[m.name for m in obj.data.materials if m]).lower()
    return any(((w in names) if len(w)>=4 else re.search(r'(^|[^a-z])'+w,names)) for _n,_k,keys in PARTS for w in keys)


def _separate_spread(context,meshes,height):
    """A part without a telling name reaching from the knees to the shoulders (a shared gear texture): split into loose pieces, each then sorted by position."""
    out=[]
    for obj in meshes:
        V=_world_verts(obj)
        if _named(obj) or np.ptp(V[:,2])<0.35*height or len(obj.data.vertices)<50: out.append(obj); continue
        before=set(bpy.data.objects); previous=context.view_layer.objects.active
        for other in context.selected_objects: other.select_set(False)
        obj.select_set(True); context.view_layer.objects.active=obj
        bpy.ops.object.mode_set(mode='EDIT'); bpy.ops.mesh.select_all(action='SELECT'); bpy.ops.mesh.separate(type='LOOSE'); bpy.ops.object.mode_set(mode='OBJECT')
        pieces=[obj]+[o for o in bpy.data.objects if o not in before]; context.view_layer.objects.active=previous
        for piece in pieces: piece['dmt_gear_piece']=True
        out+=pieces
    return out


def split_model(context,objects):
    meshes=[o for o in objects if o.type=='MESH']
    if not meshes: raise RuntimeError('There is no mesh to split')
    height=max(_world_verts(o)[:,2].max() for o in meshes); result={}
    meshes=_separate_spread(context,meshes,height)
    for obj in meshes:
        name=classify(obj,height)
        if name is None:
            obj.hide_set(True); obj.hide_render=True; continue
        title=COLLECTION_PREFIX+name; collection=bpy.data.collections.get(title)
        if not collection:
            collection=bpy.data.collections.new(title); context.scene.collection.children.link(collection)
        for old in list(obj.users_collection): old.objects.unlink(obj)
        collection.objects.link(obj); result.setdefault(name,[]).append(obj.name)
    return result


def _find_bone(arm,pattern,side):
    # XNALara also writes 'rght'
    tokens=('left','_l_','_l','l_','.l') if side>0 else ('right','rght','_r_','_r','r_','.r')
    candidates=[]
    for bone in arm.pose.bones:
        low=bone.name.lower()
        if not re.search(pattern,low) or 'twist' in low or 'share' in low or 'roll' in low: continue
        if any(token in low for token in tokens): candidates.append(bone)
    return min(candidates,key=lambda b:len(b.parent_recursive)) if candidates else None


def retarget_to_dayz(context,arm):
    """Turn the arms and legs of the source skeleton onto the joints of the DayZ character; fingers and torso stay."""
    previous=context.view_layer.objects.active
    context.view_layer.objects.active=arm
    arm.data.pose_position='POSE'; arm.animation_data_clear()
    for bone in arm.pose.bones: bone.matrix_basis.identity()
    context.view_layer.update(); moved=[]
    targets={'arm':fit.ARM_JOINTS,'leg':fit.LEG_JOINTS}; world=arm.matrix_world
    for limb,patterns in LIMB_CHAINS:
        joints=targets[limb]
        for side in (1,-1):
            chain=[_find_bone(arm,pattern,side) for pattern in patterns]
            if not all(chain): continue
            inverse=world.inverted(); wanted=[inverse@Vector((p[0]*side,p[1],p[2])) for p in joints]
            for index in (0,1):
                bone=chain[index]; child=chain[index+1]; rest=bone.bone.matrix_local
                rest_axis=(child.bone.head_local-bone.bone.head_local); rest_rot=rest.to_quaternion()
                goal=wanted[index+1]-wanted[index]
                turn=rest_axis.rotation_difference(goal)
                # bone length as in DayZ, the children inherit it and land on the next joint
                bone.matrix=Matrix.LocRotScale(wanted[index],turn@rest_rot,(1.0,goal.length/max(rest_axis.length,1e-6),1.0))
                context.view_layer.update(); moved.append(bone.name)
            # hand and foot without stretching: the hand keeps the forearm direction, the foot stays flat on the ground
            end=chain[2]; end_rot=end.bone.matrix_local.to_quaternion()
            if limb=='arm': end_rot=turn@end_rot
            end.matrix=Matrix.LocRotScale(wanted[2],end_rot,(1.0,1.0,1.0))
            context.view_layer.update()
    context.view_layer.objects.active=previous
    return moved


def find_rig(parts):
    """The skeleton that really moves the piece: an Armature modifier or the parent."""
    for obj in parts:
        for modifier in obj.modifiers:
            if modifier.type=='ARMATURE' and modifier.object: return modifier.object
        if obj.parent and obj.parent.type=='ARMATURE' and obj.vertex_groups: return obj.parent
    return None


def normalize_rig(context,arm,parts):
    """Foreign scale and position of the model: the shoulders onto the DayZ shoulders, otherwise the torso would keep another size."""
    arm.data.pose_position='POSE'; arm.animation_data_clear()
    for bone in arm.pose.bones: bone.matrix_basis.identity()
    context.view_layer.update(); pattern=LIMB_CHAINS[0][1][0]; left=_find_bone(arm,pattern,1); right=_find_bone(arm,pattern,-1)
    if not left or not right: return 1.0
    world=arm.matrix_world; a=world@left.head; b=world@right.head; width=(a-b).length
    if width<1e-6: return 1.0
    # torso length: every model has differently wide shoulders, the shoulder bone of some models lies further out than in DayZ
    scale=2.0*fit.ARM_JOINTS[0][0]/width
    leg_l=_find_bone(arm,LIMB_CHAINS[1][1][0],1); leg_r=_find_bone(arm,LIMB_CHAINS[1][1][0],-1)
    if leg_l and leg_r:
        hips=((world@leg_l.head)+(world@leg_r.head))*0.5; torso=((a+b)*0.5-hips).length
        if torso>1e-6: scale=(fit.ARM_JOINTS[0][2]-fit.LEG_JOINTS[0][2])/torso
    centre=(a+b)*0.5; goal=Vector((0.0,fit.ARM_JOINTS[0][1],fit.ARM_JOINTS[0][2]))
    if abs(scale-1.0)<0.1 and (centre-goal).length<0.08: return 1.0
    move=Matrix.Translation(goal)@Matrix.Scale(scale,4)@Matrix.Translation(-centre)
    tops={arm}|set(parts)
    for obj in tops:
        if obj.parent is None or obj.parent not in tops: obj.matrix_world=move@obj.matrix_world
    context.view_layer.update()
    return scale


def hanging_arms(parts):
    """A piece without a skeleton with the arms down: sleeve and torso can hardly be told apart."""
    V=np.concatenate([_world_verts(o) for o in parts]); extent=np.ptp(V,axis=0); wide,tall=max(extent[0],extent[1]),extent[2]
    if tall>0 and wide/tall<1.35: return 'WARNING: the model has no skeleton and its arms hang down, the sleeves may come out wrong. A model with a skeleton or in a T-pose helps.'
    return ''


def export_parts(context,folder,arm=None):
    """Every piece into its own FBX with the skeleton; textures stay referenced."""
    os.makedirs(folder,exist_ok=True); written=[]
    for name,_kind,_keys in PARTS:
        collection=bpy.data.collections.get(COLLECTION_PREFIX+name)
        if not collection or not collection.objects: continue
        bpy.ops.object.select_all(action='DESELECT')
        for obj in collection.objects: obj.hide_set(False); obj.select_set(True)
        if arm: arm.hide_set(False); arm.select_set(True)
        context.view_layer.objects.active=collection.objects[0]
        path=os.path.join(folder,name+'.fbx')
        bpy.ops.export_scene.fbx(filepath=path,use_selection=True,object_types={'MESH','ARMATURE'},add_leaf_bones=False,bake_anim=False,path_mode='COPY',embed_textures=False,axis_forward='-Z',axis_up='Y')
        written.append(path)
    return written


def bake_part(context,objects,name):
    """Copy of the piece in the current pose of the skeleton, without modifiers; the source stays untouched."""
    depsgraph=context.evaluated_depsgraph_get(); out=[]
    for obj in objects:
        evaluated=obj.evaluated_get(depsgraph); mesh=bpy.data.meshes.new_from_object(evaluated)
        copy=bpy.data.objects.new(f'{name}_src',mesh); context.collection.objects.link(copy); copy.matrix_world=obj.matrix_world.copy(); out.append(copy)
    return out


def _head_shift(objects,body):
    """Difference between the skull of the model and of the DayZ body (the top without the neck); used for the mask, the helmet and the glasses."""
    used=sorted({i for p,b in zip(body.polys,body.poly_bone) if b==body.bone_index['head'] for i in p}); head=body.verts[used]
    V=np.concatenate([_world_verts(o) for o in objects])
    def skull(points):
        top=points[:,2].max(); part=points[points[:,2]>top-0.14]; low=part.min(0); high=part.max(0)
        return np.array(((low[0]+high[0])*0.5,(low[1]+high[1])*0.5,top)),high-low
    (target,target_size),(source,source_size)=skull(head),skull(V)
    # the mask sits on the DayZ head a little larger, the helmet and the glasses change the same way
    factor=float(np.mean(target_size[:2]/np.maximum(source_size[:2],1e-6)))*1.03
    return Matrix.Translation(Vector(target))@Matrix.Scale(factor,4)@Matrix.Translation(-Vector(source))


def _band_shift(objects,body,low,high):
    """Horizontal difference between the centre of the model and of the body in a height band."""
    V=np.concatenate([_world_verts(o) for o in objects]); V=V[(V[:,2]>low)&(V[:,2]<high)]
    B=body.verts[(body.verts[:,2]>low)&(body.verts[:,2]<high)&(np.abs(body.verts[:,0])<0.2)]
    if not len(V) or not len(B): return np.zeros(3)
    out=(B.min(0)+B.max(0))*0.5-(V.min(0)+V.max(0))*0.5; out[2]=0.0
    return out


def _side_shift(objects,body,bones):
    """Shift the left and the right part (boots, gloves) separately onto the same place on the body."""
    shifts={}
    for side,prefix in ((1,'left'),(-1,'right')):
        idx=[body.bone_index[prefix+b] for b in bones if prefix+b in body.bone_index]; part=body.verts[np.isin(np.argmax(body.weights,axis=1),idx)]
        V=np.concatenate([_world_verts(o) for o in objects]); V=V[V[:,0]*side>0]
        shifts[side]=(part.min(0)+part.max(0))*0.5-(V.min(0)+V.max(0))*0.5
        # a boot stands on the ground like the foot, it is not centred
        if 'foot' in bones: shifts[side][2]=part[:,2].min()-V[:,2].min()
    return shifts


def align_band(objects,body,clothing_type):
    """Horizontally onto the centre of the body at chest or hip height, the same as for the whole model."""
    low,high=(0.86,1.0) if clothing_type=='PANTS' else (1.1,1.4)
    _move_world(objects,_band_shift(objects,body,low,high))


def _move_world(objects,vector):
    for obj in objects: obj.matrix_world=Matrix.Translation(Vector(vector))@obj.matrix_world


def _move_sides(objects,shifts):
    for obj in objects:
        world=obj.matrix_world; inverse=world.inverted()
        for vertex in obj.data.vertices:
            co=world@vertex.co; vertex.co=inverse@(co+Vector(shifts[1 if co.x>0 else -1]))
        obj.data.update()


# order from the body outwards: every piece sees the layers below it
FIT_ORDER=('Boots','Gloves','Pants','Jacket','Vest','Belt','Mask','Helmet','Glasses')


def fit_all(context,ref,arm,progress=None):
    """Every piece from the collections: skeleton into the DayZ pose, fit and weights. Returns [(piece, object, log)]."""
    if arm: retarget_to_dayz(context,arm)
    context.view_layer.update(); body=fit.Body(ref); results=[]; head_shift=None; torso_shift=None; hip_shift=None
    for name in FIT_ORDER:
        collection=bpy.data.collections.get(COLLECTION_PREFIX+name)
        if not collection or not collection.objects: continue
        if progress: progress(name)
        kind=PART_TYPE[name]; parts=bake_part(context,list(collection.objects),name)
        if kind=='GLASSES' and not (bpy.data.collections.get(COLLECTION_PREFIX+'Mask') and bpy.data.collections[COLLECTION_PREFIX+'Mask'].objects):
            kind='GLASSES_SOLO'
        elif kind=='GLASSES':
            if head_shift is None:
                base=bpy.data.collections.get(COLLECTION_PREFIX+'Mask')
                head_shift=_head_shift(list(base.objects) if base and base.objects else parts,body)
            for part in parts: part.matrix_world=head_shift@part.matrix_world
        elif kind in ('JACKET','VEST'):
            if torso_shift is None:
                base=bpy.data.collections.get(COLLECTION_PREFIX+'Jacket')
                torso_shift=_band_shift(list(base.objects) if base and base.objects else parts,body,1.1,1.4)
            _move_world(parts,torso_shift)
        elif kind in ('PANTS','BELT'):
            if hip_shift is None:
                base=bpy.data.collections.get(COLLECTION_PREFIX+'Pants')
                hip_shift=_band_shift(list(base.objects) if base and base.objects else parts,body,0.86,1.0)
            _move_world(parts,hip_shift)
        target_name=f'{name}_DAYZ'
        if kind in ('MASK','HEADGEAR','BOOTS','GLOVES'): target,log=gear.fit_gear(context,parts,ref,kind,target_name)
        elif kind=='GLASSES_SOLO': target,log=gear.fit_gear(context,parts,ref,'GLASSES',target_name)
        elif kind in fit.GARMENTS and kind!='VEST': target,log=fit.fit_garment(context,parts,ref,kind,name=target_name,posed=True)
        else: target,log=fit.fit_posed_item(context,parts,ref,kind,target_name)
        for part in parts: bpy.data.objects.remove(part)
        results.append((name,target,log))
    return results


def package_all(context,results,mod_root,mod_name,progress=None,values=None):
    """Write every fitted piece into one mod and build it. Returns (items, pbo, messages, p3d paths)."""
    from . import clothing_package as package
    from . import host
    items=[]; paths=[]
    for name,target,_log in results:
        if progress: progress(name)
        result=package.package_item(context,target,mod_root,mod_name,PART_TYPE[name],f'{mod_name}_{name}',display=f'{mod_name} {name}',values=values)
        items.append(result['name']); paths.append(result['p3d'])
    pbo,messages=host.build_mod(mod_root,mod_name)
    return items,pbo,messages,paths


def fitted_pieces():
    """[(piece, object, {})] of the pieces fitted by fit_all (objects <piece>_DAYZ)."""
    results=[]
    for name,_kind,_keys in PARTS:
        target=bpy.data.objects.get(f'{name}_DAYZ')
        if target: results.append((name,target,{}))
    return results


def source_armature(context):
    """The skeleton of the imported soldier model (not the DayZ player rig)."""
    return next((o for o in context.scene.objects if o.type=='ARMATURE' and not o.get('dayz_real_player_rig')),None)


__all__=('fit_all','split_model','export_parts','retarget_to_dayz','PART_TYPE','COLLECTION_PREFIX','package_all','fitted_pieces','source_armature')
