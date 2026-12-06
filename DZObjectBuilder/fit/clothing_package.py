# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""Finished clothing into the game: LODs, the model on the ground, model.cfg, config.cpp, textures, the mod.

One piece is written to <mod root>\\<item>: <item>.p3d (worn: the skinned LOD 0, the first person view
LOD and an empty Geometry), <item>_g.p3d (lying on the ground: folded, with Geometry, Memory, View and Fire
Geometry boxes), data\\ with the textures and rvmats, model.cfg (DayzTemporarySkeleton for the worn
model) and config.cpp (a child of a vanilla piece of the same type).

DayZ Tools are found by DZOB (utilities/dayz_tools.py); the build goes through fit.host.build_mod."""
import math
import os
import re
import numpy as np
import bpy
from mathutils import Vector

from . import clothing_fit as fit
from . import host
from ..utilities import generic as utils

# the set of a working jacket (SFM_Loner_Jacket)
# the plugin never decimates the model (the user's wish): only the full LOD; over the binarize limit it is split, not simplified
WORN_LODS=((0.0,1.0),)
INJURY_SELECTIONS=('body_injury','head_injury','l_arm_injury','r_arm_injury','personality')
GROUND_LODS=((0.0,1.0),)
# vanilla parent class and its addon per garment type (hand-written names)
VANILLA_PARENT={
    'HEADGEAR':('Mich2001Helmet','DZ_Characters_Headgear'),'MASK':('Balaclava3Holes_Black','DZ_Characters_Masks'),
    'GLASSES':('ThickFramesGlasses','DZ_Characters_Glasses'),'BELT':('MilitaryBelt','DZ_Characters_Belts'),
    'GLOVES':('TacticalGloves_Black','DZ_Characters_Gloves'),'BOOTS':('MilitaryBoots_Black','DZ_Characters_Shoes'),
    'JACKET':('GorkaEJacket_Flat','DZ_Characters_Tops'),'SHIRT':('GorkaEJacket_Flat','DZ_Characters_Tops'),
    'VEST':('PlateCarrierVest','DZ_Characters_Vests'),'PANTS':('GorkaPants_Summer','DZ_Characters_Pants'),
}
# inventory slot per garment type (DMT's config preset)
INVENTORY_SLOT={
    'JACKET':'Body','SHIRT':'Body','VEST':'Vest','PANTS':'Legs','BOOTS':'Feet','GLOVES':'Gloves',
    'HEADGEAR':'Headgear','MASK':'Mask','GLASSES':'Eyewear','BELT':'Hips',
}
# the clothing values DMT wrote when nothing else is given
DEFAULT_VALUES={'hitpoints':150,'quickbar_bonus':0,'heat_isolation':None,'absorbency':None,'visibility':None,'weight':None,'description':''}


def game_dir(_settings=None):
    return host.game_dir()


def tools_dir(_settings=None):
    return host.tools_dir()


def _copy_object(src,name,collection):
    # the vertex groups and weights are part of the mesh, the copy has them already
    mesh=src.data.copy(); obj=bpy.data.objects.new(name,mesh); collection.objects.link(obj); obj.matrix_world=src.matrix_world.copy()
    return obj


def _decimate(context,obj,ratio):
    return  # never decimated (see WORN_LODS)


def _set_lod(obj,lod_type,resolution,props=()):
    host.set_lod(obj,lod_type,resolution,props)


def _camo_selection(obj):
    """Hidden selection camo1 over the whole mesh, the same as in vanilla clothing."""
    group=obj.vertex_groups.get('camo1') or obj.vertex_groups.new(name='camo1')
    group.add(list(range(len(obj.data.vertices))),1.0,'REPLACE')


def _injury_selections(obj):
    for name in INJURY_SELECTIONS:
        if not obj.vertex_groups.get(name): obj.vertex_groups.new(name=name)


def _box(name,collection,lo,hi,lod_type,resolution,props=(),mass=None):
    x0,y0,z0=lo; x1,y1,z1=hi
    verts=[(x0,y0,z0),(x1,y0,z0),(x1,y1,z0),(x0,y1,z0),(x0,y0,z1),(x1,y0,z1),(x1,y1,z1),(x0,y1,z1)]
    faces=[(0,3,2,1),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)]
    mesh=bpy.data.meshes.new(name); mesh.from_pydata(verts,[],faces); mesh.update()
    obj=bpy.data.objects.new(name,mesh); collection.objects.link(obj)
    obj.vertex_groups.new(name='component01').add(list(range(8)),1.0,'REPLACE')
    if mass is not None:
        attr=mesh.attributes.new('p3d_mass','FLOAT','POINT')
        for item in attr.data: item.value=mass/8.0
    _set_lod(obj,lod_type,resolution,props)
    return obj


def _empty_lod(name,collection,lod_type,resolution,props=()):
    mesh=bpy.data.meshes.new(name); obj=bpy.data.objects.new(name,mesh); collection.objects.link(obj)
    _set_lod(obj,lod_type,resolution,props)
    return obj


def _memory(name,collection,lo,hi):
    mesh=bpy.data.meshes.new(name); pts=[lo,hi,((lo[0]+hi[0])*0.5,lo[1]-0.3,(lo[2]+hi[2])*0.5)]
    mesh.from_pydata(pts,[],[]); mesh.update(); obj=bpy.data.objects.new(name,mesh); collection.objects.link(obj)
    for i,sel in enumerate(('boundingbox_min','boundingbox_max','invview')):
        obj.vertex_groups.new(name=sel).add([i],1.0,'REPLACE')
    _set_lod(obj,'MEMORY',1.0e15,(('autocenter','0'),))
    return obj


def worn_lods(context,target,collection):
    """The same set as working jackets: LOD 0, the first person view and an empty Geometry."""
    out=[]
    for resolution,ratio in WORN_LODS:
        obj=_copy_object(target,f'{target.name}_LOD{resolution:g}',collection); _decimate(context,obj,ratio); _camo_selection(obj); _injury_selections(obj)
        _set_lod(obj,'RESOLUTION',resolution,(('lodnoshadow','1'),('autocenter','0')) if resolution==0 else ())
        out.append(obj)
    pilot=_copy_object(target,f'{target.name}_VIEW',collection); _camo_selection(pilot); _injury_selections(pilot); _set_lod(pilot,'RESOLUTION',1100.0); out.append(pilot)
    out.append(_empty_lod(f'{target.name}_GEOM',collection,'GEOMETRY',1.0e13,(('autocenter','0'),)))
    return out


def ground_pose(target,kind):
    """Clothing folded on the ground: the sleeves along the body, flattened and lying front up."""
    P=fit.get_verts(target).copy()
    if kind=='rigid':
        center=(P.min(0)+P.max(0))*0.5; P=P-center; P[:,2]-=P[:,2].min()
        return P
    if kind in ('top','vest'):
        for side,attr in ((1,'dz_limb_l'),(-1,'dz_limb_r')):
            layer=target.data.attributes.get(attr)
            if not layer: continue
            w=np.array([item.value for item in layer.data])
            if not (w>0).any(): continue
            pivot=np.array((0.16*side,0.0,1.43)); down=np.array((side*0.05,0.0,-1.0)); down/=np.linalg.norm(down)
            arm=P[w>0.5]; axis=arm.mean(0)-pivot; axis/=np.linalg.norm(axis)
            q=Vector(axis).rotation_difference(Vector(down))
            for i in np.nonzero(w>0)[0]:
                P[i]=P[i]*(1-w[i])+(pivot+np.array(q@Vector(P[i]-pivot)))*w[i]
    center=(P.min(0)+P.max(0))*0.5; rel=P-center
    out=np.stack((rel[:,0],rel[:,2],-rel[:,1]*0.28),axis=1)
    out[:,2]-=out[:,2].min()
    return out


def ground_lods(context,target,collection,kind):
    base=_copy_object(target,f'{target.name}_g_base',collection); fit.set_verts(base,ground_pose(target,kind))
    for group in list(base.vertex_groups):
        if group.name.lower()!='camo1': base.vertex_groups.remove(group)
    out=[]
    for resolution,ratio in GROUND_LODS:
        obj=_copy_object(base,f'{target.name}_g_LOD{resolution:g}',collection); _decimate(context,obj,ratio); _camo_selection(obj)
        _set_lod(obj,'RESOLUTION',resolution,(('lodnoshadow','1'),('autocenter','0')) if resolution==0 else ())
        out.append(obj)
    V=fit.get_verts(base); lo=tuple(V.min(0)); hi=tuple(V.max(0))
    out.append(_box(f'{target.name}_g_geo',collection,lo,hi,'GEOMETRY',1.0e13,(('autocenter','0'),),mass=1.0))
    out.append(_memory(f'{target.name}_g_mem',collection,lo,hi))
    out.append(_box(f'{target.name}_g_view',collection,lo,hi,'VIEW_GEOMETRY',6.0e15))
    out.append(_box(f'{target.name}_g_fire',collection,lo,hi,'FIRE_GEOMETRY',7.0e15))
    bpy.data.objects.remove(base)
    return out


def _power_of_two(n):
    return 2**int(round(math.log2(max(n,4))))


def _material_image(material,socket):
    if not material or not material.use_nodes: return None
    bsdf=next((n for n in material.node_tree.nodes if n.type=='BSDF_PRINCIPLED'),None)
    if not bsdf or socket not in bsdf.inputs or not bsdf.inputs[socket].is_linked: return None
    node=bsdf.inputs[socket].links[0].from_node
    while node is not None and node.type!='TEX_IMAGE':
        inputs=[s for s in node.inputs if s.is_linked]
        node=inputs[-1].links[0].from_node if inputs else None
    return _usable_image(node.image) if node is not None else None


def _usable_image(image):
    """The texture file may have another extension than in the FBX; without data the texture is skipped."""
    if image is None: return None
    if image.size[0]: return image
    path=bpy.path.abspath(image.filepath); stem=os.path.splitext(path)[0]
    for extension in ('.png','.jpg','.jpeg','.tga','.tif','.bmp'):
        if os.path.isfile(stem+extension):
            try: return bpy.data.images.load(stem+extension,check_existing=True)
            except RuntimeError: pass
    print('DZOB: texture not found:',path)
    return None


def _calm_normals(px,w,h,limit=0.35,strength=0.7):
    """A calm normal map: noise at the edges of the parts and fine grooves would glint on a small area and make light streaks."""
    img=px.reshape(h,w,4); xy=img[:,:,:2]*2.0-1.0
    # a little blur against glitter
    xy=(xy*4.0+np.roll(xy,1,0)+np.roll(xy,-1,0)+np.roll(xy,1,1)+np.roll(xy,-1,1))/8.0
    size=np.linalg.norm(xy,axis=2,keepdims=True); xy=xy*(np.minimum(size,limit)/np.maximum(size,1e-6))*strength
    img[:,:,:2]=xy*0.5+0.5; img[:,:,2]=np.sqrt(np.maximum(1.0-(xy**2).sum(2),0.0))*0.5+0.5


def _save_png(image,path,flip_green=False,calm=False,keep_alpha=False):
    copy=image.copy(); w,h=copy.size
    if w and h:
        tw,th=min(_power_of_two(w),2048),min(_power_of_two(h),2048)
        if (tw,th)!=(w,h): copy.scale(tw,th)
    if copy.size[0]:
        # alpha in the texture would make the model see-through in game; DayZ reads normals with the green flipped
        px=np.empty(copy.size[0]*copy.size[1]*4,dtype=np.float32); copy.pixels.foreach_get(px)
        if not keep_alpha: px[3::4]=1.0  # transparency only for _ca (glass, mesh fabric, leaves)
        if calm: _calm_normals(px,copy.size[0],copy.size[1])
        if flip_green: px[1::4]=1.0-px[1::4]
        copy.pixels.foreach_set(px)
    copy.filepath_raw=utils.long_path(path); copy.file_format='PNG'; copy.save(); bpy.data.images.remove(copy)


def _to_paa(tools,png,paa):
    """PNG -> PAA with ImageToPAA of DayZ Tools (found by DZOB, through Wine on Linux)."""
    if not tools: return False
    from ..utilities import dayz_tools
    try:
        dayz_tools.image_to_paa(host.prefs(),png,paa)
    except Exception as error:
        print('DZOB: ImageToPAA:',error)
        return False
    return os.path.isfile(utils.long_path(paa))


def write_materials(target,item_dir,game_prefix,tools=None,tmp=None,kind='clothing'):
    """Textures (_co/_ca, _nohq, _smdi, _as) and an rvmat for every material slot. Returns [(texture, rvmat)]."""
    return host.write_materials(target,item_dir,game_prefix,tools,tmp,kind)


def _assign_paths(objects,slots):
    for obj in objects:
        if not len(obj.data.polygons) or not obj.data.materials: continue
        for i,slot in enumerate(obj.data.materials):
            material=slot.copy() if slot else bpy.data.materials.new('dzob_clothing'); obj.data.materials[i]=material
            texture,rvmat=slots[min(i,len(slots)-1)]; host.set_material_paths(material,texture,rvmat)
    return objects


def skeleton_cfg_text():
    """CfgSkeletons with DayzTemporarySkeleton, the skeleton every vanilla piece of clothing is skinned to."""
    from ..utilities import data
    bones=[(bone.lower(),parent.lower()) for bone,parent in data.dayz_temporary_skeleton.items()]
    lines=['class CfgSkeletons','{','\tclass DayzTemporarySkeleton','\t{','\t\tIsDiscrete = 0;','\t\tSkeletonInherit = "";','\t\tSkeletonBones[] =','\t\t{']
    for index,(bone,parent) in enumerate(bones):
        lines.append('\t\t\t"%s", "%s"%s'%(bone,parent,',' if index<len(bones)-1 else ''))
    lines+=['\t\t};','\t};','};']
    return '\n'.join(lines)


def model_cfg_text(name):
    return skeleton_cfg_text()+f'''

class CfgModels
{{
\tclass Default
\t{{
\t\tSections[] = {{}};
\t\tSectionsInherit = "";
\t\tSkeletonName = "";
\t}};
\tclass {name}: Default
\t{{
\t\tSkeletonName = "DayzTemporarySkeleton";
\t}};
\tclass {name}_g: Default
\t{{
\t}};
}};
'''


def _quote(text):
    return str(text).replace('"','\'\'')


def config_cpp(name,clothing_type,mod,game_prefix,slots,display,values=None):
    """config.cpp of one piece. values: hitpoints, quickbar_bonus, heat_isolation, absorbency, visibility, weight,
    description (None leaves the value of the vanilla parent)."""
    values=dict(DEFAULT_VALUES,**(values or {}))
    parent,addon=VANILLA_PARENT[clothing_type]; texture,rvmat=slots[0]
    # more materials: the textures are set per face in the model, one hidden selection would override them
    single=len(slots)==1
    hidden=f'''\t\thiddenSelections[] = {{"camo1"}};
\t\thiddenSelectionsTextures[] = {{"{texture}"}};
\t\thiddenSelectionsMaterials[] = {{"{rvmat}"}};''' if single else '''\t\thiddenSelections[] = {};
\t\thiddenSelectionsTextures[] = {};
\t\thiddenSelectionsMaterials[] = {};'''
    from . import rvmat_builder as RB
    damage=getattr(getattr(bpy.context.scene,'dzob_project',None),'damage_materials',True)
    levels=(RB.health_levels(slots) if damage else None) or ','.join('{%s,{"%s"}}'%(level,rvmat) for level in ('1.0','0.7','0.5','0.3','0.0'))
    extra=[]
    if values.get('weight') is not None: extra.append('\t\tweight = %d;'%int(values['weight']))
    if values.get('quickbar_bonus'): extra.append('\t\tquickBarBonus = %d;'%int(values['quickbar_bonus']))
    for key,field in (('heat_isolation','heatIsolation'),('absorbency','absorbency'),('visibility','visibilityModifier')):
        if values.get(key) is not None: extra.append('\t\t%s = %s;'%(field,'%g'%float(values[key])))
    extra='\n'.join(extra)+('\n' if extra else '')
    description=_quote(values.get('description') or display)
    return f'''class CfgPatches
{{
\tclass {mod}_{name}
\t{{
\t\tunits[] = {{"{name}"}};
\t\tweapons[] = {{}};
\t\trequiredVersion = 0.1;
\t\trequiredAddons[] = {{"DZ_Data","DZ_Characters","{addon}"}};
\t}};
}};
class CfgVehicles
{{
\tclass {parent};
\tclass {name}: {parent}
\t{{
\t\tscope = 2;
\t\tdisplayName = "{_quote(display)}";
\t\tdescriptionShort = "{description}";
\t\tmodel = "{game_prefix}\\{name}_g.p3d";
{extra}{hidden}
\t\tclass ClothingTypes
\t\t{{
\t\t\tmale = "{game_prefix}\\{name}.p3d";
\t\t\tfemale = "{game_prefix}\\{name}.p3d";
\t\t}};
\t\tclass DamageSystem
\t\t{{
\t\t\tclass GlobalHealth
\t\t\t{{
\t\t\t\tclass Health
\t\t\t\t{{
\t\t\t\t\thitpoints = {int(values['hitpoints'])};
\t\t\t\t\thealthLevels[] = {{{levels}}};
\t\t\t\t}};
\t\t\t}};
\t\t}};
\t}};
}};
'''


def safe_name(value):
    return re.sub(r'[^A-Za-z0-9_]','_',value).strip('_') or 'dzob_item'


def _kind_of(clothing_type):
    return fit.GARMENTS[clothing_type]['kind'] if clothing_type in fit.GARMENTS and clothing_type!='VEST' else 'rigid'


def _write_text(path,text):
    with utils.open_long(path,'w',encoding='ascii',errors='replace',newline='\n') as handle: handle.write(text)


def package_item(context,target,mod_root,mod_name,clothing_type,item_name=None,display=None,values=None):
    """Write one piece into <mod_root>\\<item>: p3d, data, model.cfg, config.cpp.

    Returns {'name', 'dir', 'collection', 'p3d', 'ground', 'model_cfg', 'config', 'lods', 'ground_lods'}."""
    if clothing_type not in VANILLA_PARENT:
        raise RuntimeError('No vanilla parent class is known for the garment type %s'%clothing_type)
    name=safe_name(item_name or target.name); item_dir=os.path.join(mod_root,name); os.makedirs(utils.long_path(item_dir),exist_ok=True)
    game_prefix=f'{mod_name}\\{name}'; tools=host.tools_dir()
    target.name=name
    collection=bpy.data.collections.new(f'DayZ P3D - {name}'); context.scene.collection.children.link(collection)
    slots=write_materials(target,item_dir,game_prefix,tools,None,'clothing') or [('','')]
    worn=_assign_paths(worn_lods(context,target,collection),slots)
    ground=_assign_paths(ground_lods(context,target,collection,_kind_of(clothing_type)),slots)
    p3d=os.path.join(item_dir,name+'.p3d'); ground_p3d=os.path.join(item_dir,name+'_g.p3d')
    _count,worn_names=host.export_p3d_objects(context.scene,worn,p3d,'CLOTHING')
    _count,ground_names=host.export_p3d_objects(context.scene,ground,ground_p3d,'CLOTHING')
    model_cfg=os.path.join(item_dir,'model.cfg'); config=os.path.join(item_dir,'config.cpp')
    _write_text(model_cfg,model_cfg_text(name))
    _write_text(config,config_cpp(name,clothing_type,mod_name,game_prefix,slots,display or name,values))
    return {'name':name,'dir':item_dir,'collection':collection.name,'p3d':p3d,'ground':ground_p3d,
            'model_cfg':model_cfg,'config':config,'lods':worn_names,'ground_lods':ground_names}


def build_mod(mod_root,mod_name,game=None,tools=None,log=None):
    """Binarize the p3ds and pack them into <output>\\@mod\\Addons; returns the pbo path and the binarize messages."""
    return host.build_mod(mod_root,mod_name,game,tools,log)


__all__=('package_item','build_mod','config_cpp','model_cfg_text','skeleton_cfg_text','write_materials','safe_name',
         'VANILLA_PARENT','INVENTORY_SLOT','game_dir','tools_dir')
