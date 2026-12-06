# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""A downloaded melee weapon (knife, machete, axe, bat...) into DayZ, fitted to a vanilla template.

Vanilla convention: the hand holds the model at the origin, the length points along +Y (P3D), the blade or head of each
template has its own side. Holding and hits are decided by the class (DayZPlayerCfgBase: AddItemInHandsProfileIK applies
to derived classes too), so the new weapon inherits the template class. It is rotated and moved to cover the template
shape as closely as possible, and gets its LODs, Memory and config."""
import os

import bpy
import numpy as np
from mathutils import Vector

from . import weapon_templates as WT
from . import weapon_fit as WF


def _p3d(V):
    return np.stack((V[:,0],V[:,2],V[:,1]),axis=1)


def _bl(P):
    return np.stack((P[:,0],P[:,2],P[:,1]),axis=1)


def _chamfer(A,B):
    """Mean distance to the nearest point both ways (small clouds, brute force is enough)."""
    d=((A[:,None,:]-B[None,:,:])**2).sum(2)
    return float(np.sqrt(d.min(1)).mean()+np.sqrt(d.min(0)).mean())


def _rotations():
    """The 24 rotations of a cube: the search does not depend on how the source was saved."""
    out=[]
    axes=np.eye(3)
    for a in range(3):
        for sa in (1,-1):
            for b in range(3):
                if b==a: continue
                for sb in (1,-1):
                    x=axes[a]*sa; y=axes[b]*sb; z=np.cross(x,y); out.append(np.stack((x,y,z)))
    return out


def orient(V,template,log,faces=None):
    """Source (Blender) into template coordinates (P3D): axes from the flat faces (else PCA), then the 24 rotations and the
    shift with the best match to the template surface. The principal axis of the mass distribution of an axe or a wrench
    leans towards the head; the surface instead of sparse vertices tells the edge from the back even on low poly models.
    Returns the points in Blender axes."""
    P=_p3d(V); centre=P.mean(0); F=np.asarray(faces,int) if faces is not None and len(faces) else None
    frame=WF._flat_frame(P,F) if F is not None else None
    if frame is None:
        _u,_s,frame=np.linalg.svd(P-centre,full_matrices=False)
    ext=np.ptp((P-centre)@frame.T,axis=0); frame=frame[np.argsort(-ext)]
    base=(P-centre)@frame.T  # source axes, the longest first
    t_len=float(np.ptp(np.array(template['cloud'],float)[:,1]))
    cloud=np.array(template.get('surface') or template['cloud'],float); t_lo=cloud.min(0); t_hi=cloud.max(0)
    if F is not None and template.get('surface'):
        surf=(WF.surface_points(P,F,900)-centre)@frame.T
    else:
        surf=None
    length=float(np.ptp(base[:,0]))
    # source units (m, cm, mm, inches, feet): the real size of the weapon stays, it is only converted to metres
    units=(1.0,0.1,0.01,0.001,0.0254,0.3048)
    scale=min(units,key=lambda u:abs(np.log(max(length*u,1e-9)/t_len)))
    if not 0.4*t_len<length*scale<2.5*t_len: scale=t_len/max(length,1e-9)
    base=base*scale
    step=max(len(base)//600,1); sample=base[::step] if surf is None else surf*scale; best=None
    for R in _rotations():
        Q=sample@R.T; shift=((t_lo+t_hi)-(Q.min(0)+Q.max(0)))*0.5; Q=Q+shift
        score=_chamfer(Q,cloud)
        if best is None or score<best[0]: best=(score,R,shift)
    score,R,shift=best
    # refine the shift: a few steps towards the nearest template points
    Q=sample@R.T+shift
    for _ in range(10):
        d=((Q[:,None,:]-cloud[None,:,:])**2).sum(2); near=cloud[d.argmin(1)]; move=(near-Q).mean(0); Q=Q+move; shift=shift+move
        if np.linalg.norm(move)<1e-4: break
    if surf is not None:
        # refine the rotation (two way ICP): a curved blade (kukri) has no straight edge to put the axis in the blade plane
        for _ in range(30):
            Q=sample@R.T+shift; d=((Q[:,None,:]-cloud[None,:,:])**2).sum(2)
            A=np.vstack((Q,Q[d.argmin(0)])); B=np.vstack((cloud[d.argmin(1)],cloud))
            ca=A.mean(0); cb=B.mean(0); U,_s,Wt=np.linalg.svd((A-ca).T@(B-cb))
            D=np.diag((1.0,1.0,float(np.sign(np.linalg.det(Wt.T@U.T))) or 1.0)); dR=Wt.T@D@U.T
            R=dR@R; shift=dR@shift+(cb-dR@ca)
            if abs(np.trace(dR)-3)<1e-7: break
        Q=sample@R.T+shift
    final=_chamfer(Q,cloud)
    out=(base@R.T)+shift
    log['pose']={'scale':round(scale,4),'shape_error_mm':round(final*1000,1),'length_m':round(float(np.ptp(out[:,1])),3),'template_length_m':round(t_len,3)}
    return _bl(out)


def build_melee(context,objects,template_name,name,out_dir,game_prefix,slots,log):
    from . import host
    template=WT.load_library()[template_name]
    me=WF.gather(objects); V=np.array([v.co for v in me.vertices])
    tris=[(p.vertices[0],p.vertices[k],p.vertices[k+1]) for p in me.polygons for k in range(1,len(p.vertices)-1)]
    Q=orient(V,template,log,tris)
    collection=bpy.data.collections.new(f'DayZ Weapon - {name}'); context.scene.collection.children.link(collection)
    mats=[]
    for texture,rvmat in slots:
        m=bpy.data.materials.new(f'{name}_mat'); m['dayz_texture']=texture; m['dayz_rvmat']=rvmat; mats.append(m)
    for p in me.polygons: p.material_index=min(p.material_index,len(mats)-1)
    data=WF._split_mesh(me,Q,['zbytek']*len(me.polygons),['zbytek'])['zbytek']
    # LODs as the template has them (resolutions and properties); the model itself is not decimated
    res=[l for l in template['lods'] if l['type']=='RESOLUTION']; top=max(res[0]['faces'],1); own=len(me.polygons); lods=[]
    for i,l in enumerate(res):
        ratio=min(1.0,max(0.02,l['faces']/top)) if i else 1.0
        if own*ratio<l['faces']*0.5: ratio=min(1.0,l['faces']/max(own,1))
        obj=WF._lod_from_parts(context,f"{name}_LOD{l['resolution']:g}",{'zbytek':data},mats,collection,ratio/2.5,{},True)
        WF._set_lod(obj,'RESOLUTION',l['resolution'],[tuple(x) for x in l.get('properties',[])]); lods.append(obj)
    lo=Q.min(0); hi=Q.max(0)
    props=lambda kind:[tuple(x) for x in next((l['properties'] for l in template['lods'] if l['type']==kind),[])]
    lods.append(WF._box_lod(f'{name}_GEO',collection,lo,hi,'GEOMETRY',1.0e13,props('GEOMETRY') or [('autocenter','0')],mass=WF.template_mass(template,1.0)))
    lods.append(WF._box_lod(f'{name}_VIEW',collection,lo,hi,'VIEW_GEOMETRY',6.0e15,props('VIEW_GEOMETRY')))
    lods.append(WF._box_lod(f'{name}_FIRE',collection,lo,hi,'FIRE_GEOMETRY',7.0e15,rvmat='dz\\data\\data\\penetration\\metalplate.rvmat'))
    # Memory: the template points (hit reach, throw), the bounds of the new model
    memory={k:v for k,v in template['memory'].items() if not k.lower().startswith('proxy:') and k.lower() not in ('view pilot',)}
    P_lo=[float(lo[0]),float(lo[2]),float(lo[1])]; P_hi=[float(hi[0]),float(hi[2]),float(hi[1])]
    memory['boundingbox_min']=[P_lo]; memory['boundingbox_max']=[P_hi]
    c=[(a+b)*0.5 for a,b in zip(P_lo,P_hi)]; r=[(b-a)*0.5 for a,b in zip(P_lo,P_hi)]
    memory['ce_center']=[c]; memory['ce_radius']=[r]
    if 'meleerangeend' in memory and 'meleerangestart' in memory:
        # the hit reach grows with the weapon length, the direction stays as in the template
        s0=np.array(memory['meleerangestart'][0]); e0=np.array(memory['meleerangeend'][0]); t_len=float(np.ptp(np.array(template['cloud'])[:,1]))
        k=max(P_hi[1]-P_lo[1],1e-6)/max(t_len,1e-6); memory['meleerangeend']=[list(s0+(e0-s0)*k)]
    lods.append(WF._memory_lod(f'{name}_MEM',collection,memory))
    os.makedirs(out_dir,exist_ok=True); path=os.path.join(out_dir,name+'.p3d')
    host._export_p3d_objects(context.scene,lods,path,'CUSTOM'); collection['dmt_p3d']=path; context.scene['dmt_last_p3d_WEAPON']=path
    bpy.data.meshes.remove(me)
    log['lods']=len(lods)
    return path,template


def config_cpp(name,display,template,game_prefix,texture,rvmat,slots=None,description=''):
    # one texture: camo as in vanilla; several textures: each face has its own in the model, camo would replace them
    hidden=(f'\t\thiddenSelections[] = {{"camo"}};\n\t\thiddenSelectionsTextures[] = {{"{texture}"}};\n\t\thiddenSelectionsMaterials[] = {{"{rvmat}"}};\n') if texture else \
        '\t\thiddenSelections[] = {};\n\t\thiddenSelectionsTextures[] = {};\n\t\thiddenSelectionsMaterials[] = {};\n'
    base=template['class']
    from . import rvmat_builder as RB
    damage=RB.damage_system(slots or [(texture,rvmat)],RB.vanilla_hitpoints(template.get('chain') or [base],100))
    return f'''class CfgPatches
{{
\tclass {name}
\t{{
\t\tunits[] = {{"{name}"}};
\t\tweapons[] = {{}};
\t\trequiredVersion = 0.1;
\t\trequiredAddons[] = {{"DZ_Data","DZ_Weapons_Melee"}};
\t}};
}};
class CfgVehicles
{{
\tclass {base};
\tclass {name}: {base}
\t{{
\t\tscope = 2;
\t\tdisplayName = "{display}";
\t\tdescriptionShort = "{description or display}";
\t\tmodel = "\\{game_prefix}\\{name}.p3d";
{hidden}{damage}\t}};
}};
'''


def model_cfg(name):
    return f'''class CfgModels
{{
\tclass Default
\t{{
\t\tSections[] = {{}};
\t\tSectionsInherit = "";
\t\tSkeletonName = "";
\t}};
\tclass {name}: Default
\t{{
\t\tSections[] = {{"camo"}};
\t}};
}};
'''


def suggest(V,kinds=('melee_blade','melee_blunt','melee_powered')):
    """The closest melee template by shape, when the user does not pick one. Returns (error, class) or None."""
    lib=WT.load_library(); best=None
    for name,e in lib.items():
        if e['category'] not in kinds or 'cloud' not in e: continue
        log={}; Q=orient(V,e,log); p=log['pose']
        # shape relative to the template length plus the length difference: a short knife must not come out as brass knuckles
        err=p['shape_error_mm']/max(p['template_length_m']*1000,1)+abs(np.log(p['length_m']/max(p['template_length_m'],1e-6)))
        if best is None or err<best[0]: best=(round(float(err),3),name)
    return best


__all__=('orient','build_melee','config_cpp','model_cfg','suggest')
