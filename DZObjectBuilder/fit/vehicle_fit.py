# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""A downloaded car into DayZ, fitted to a vanilla template: wheels, crew, steering wheel, lights, suspension, LODs,
Geometry, Fire Geometry, Memory, the wheel as a separate part, model.cfg, config.cpp and the car script.

Works like the weapons: the template (vanilla library, vehicle_templates.json) says where the vanilla car has its memory
points, crew and engine parts. Every template point is carried over to the new car piecewise between the wheels,
bumpers, ground and roof; whatever can be measured on the model itself (wheel centres, steering wheel, seats, lights)
is measured. Driving, engine, gearbox and sounds are inherited from the template.

Everything is computed in the P3D coordinates of the fit modules: x = driver side (+), y up, z = front (-).
Blender has (x, z, y)."""
import math
import os
import re

import bmesh
import bpy
import numpy as np

from . import host
from . import vehicle_templates as VT
from . import weapon_fit as WF
from ..utilities import generic as utils

# The model is never decimated (a user requirement): one full LOD; over the binarize limit it is split, not simplified
LOD_RATIOS=((1.0,1.0),)
WHEEL_LODS=((1.0,1.0),)  # no decimation
WHEELS=('1_1','2_1','1_2','2_2')  # 1 = driver side (+x), 2 = codriver side; _1 front, _2 rear


def _bl(p): return (float(p[0]),float(p[2]),float(p[1]))


def _np_bl(P): return np.stack((P[:,0],P[:,2],P[:,1]),axis=1)


# ---------------------------------------------------------------- LOD objects
# The small builders of LOD objects, on the DZOB LOD markers (fit/host.py). The motorbike module uses them too.
def _set_lod(obj,lod_type,resolution,props=()):
    return host.set_lod(obj,lod_type,resolution,props)


def _mesh_obj(name,verts,faces,collection,uvs=None,mats=None,mat_index=None):
    me=bpy.data.meshes.new(name); me.from_pydata([tuple(map(float,v)) for v in verts],[],[tuple(int(i) for i in f) for f in faces]); me.update()
    if uvs is not None:
        layer=me.uv_layers.new(name='UVMap')
        for poly,loops in zip(me.polygons,uvs):
            for li,uv in zip(poly.loop_indices,loops): layer.data[li].uv=uv
    if mats:
        for m in mats: me.materials.append(m)
        if mat_index is not None:
            for poly,mi in zip(me.polygons,mat_index): poly.material_index=int(mi)
    obj=bpy.data.objects.new(name,me); collection.objects.link(obj); return obj


def _add_group(obj,name,vertex_ids):
    g=obj.vertex_groups.get(name) or obj.vertex_groups.new(name=name)
    if len(vertex_ids): g.add([int(i) for i in vertex_ids],1.0,'REPLACE')


def _join(context,pieces,name):
    for o in pieces: o.select_set(True)
    context.view_layer.objects.active=pieces[0]
    with context.temp_override(active_object=pieces[0],selected_editable_objects=pieces,selected_objects=pieces): bpy.ops.object.join()
    obj=pieces[0]; obj.name=name
    return obj


def _lod_from_parts(context,name,parts,mats,collection):
    """One visual LOD from parts: every part keeps its own selection, camo over everything."""
    pieces=[]
    for part,data in parts.items():
        obj=_mesh_obj(f'{name}_{part}',data['verts'],data['faces'],collection,data['uvs'],mats,data['mat'])
        _add_group(obj,'camo',range(len(obj.data.vertices)))
        _add_group(obj,part,range(len(obj.data.vertices)))
        pieces.append(obj)
    return _join(context,pieces,name)


def _box_lod(name,collection,lo,hi,lod_type,resolution,props=(),mass=None,rvmat=None):
    x0,y0,z0=lo; x1,y1,z1=hi
    verts=[(x0,y0,z0),(x1,y0,z0),(x1,y1,z0),(x0,y1,z0),(x0,y0,z1),(x1,y0,z1),(x1,y1,z1),(x0,y1,z1)]
    faces=[(0,3,2,1),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)]
    obj=_mesh_obj(name,verts,faces,collection); _add_group(obj,'component01',range(8))
    if mass is not None:
        attr=obj.data.attributes.new('p3d_mass','FLOAT','POINT')
        for item in attr.data: item.value=mass/8.0
    if rvmat:
        m=bpy.data.materials.new(name+'_fire'); m['dayz_texture']=''; m['dayz_rvmat']=rvmat; obj.data.materials.append(m)
    _set_lod(obj,lod_type,resolution,props); return obj


def _memory_lod(name,collection,points):
    """Memory LOD from {name: [P3D points]}."""
    verts=[]; groups=[]
    for key,pts in points.items():
        ids=[]
        for p in pts: ids.append(len(verts)); verts.append(_bl(p))
        groups.append((key,ids))
    obj=_mesh_obj(name,verts,[],collection)
    for key,ids in groups: _add_group(obj,key,ids)
    _set_lod(obj,'MEMORY',1.0e15,(('autocenter','0'),))
    return obj


# ---------------------------------------------------------------- source
def source_objects(objects):
    """Without watermarks and helper objects: text, wire, empty meshes."""
    out=[]
    for obj in objects:
        if obj.type!='MESH' or not len(obj.data.polygons): continue
        name=obj.name.lower()
        if name.startswith('text') or 'watermark' in name: continue
        mats=[m.name.lower() for m in obj.data.materials if m]
        if mats and all(m.startswith('wire_') for m in mats): continue
        dims=obj.dimensions
        if min(dims)<1e-6 and sorted(dims)[1]<1e-6: continue
        out.append(obj)
    return out


def _labels(me):
    return WF._parts(me)


def clean_mesh(me,log):
    """Watermarks and labels: flat pieces with a 3ds Max wire material (wire_*) or flat pieces above the whole model."""
    label=_labels(me); V=np.array([v.co for v in me.vertices]); n=label.max()+1
    mats=[(m.name.lower() if m else '') for m in me.materials]
    wire=np.zeros(n,bool); other=np.zeros(n,bool)
    for p in me.polygons:
        c=label[p.vertices[0]]; w=p.material_index<len(mats) and mats[p.material_index].startswith('wire_')
        if w: wire[c]=True
        else: other[c]=True
    lo=np.full((n,3),np.inf); hi=np.full((n,3),-np.inf); np.minimum.at(lo,label,V); np.maximum.at(hi,label,V)
    flat=(hi-lo).min(1)<=1e-4*max(float(np.ptp(V,axis=0).max()),1e-6)
    drop=(wire&~other&flat)
    keep_top=np.percentile(V[:,2],99.5) if len(V) else 0
    drop|=flat&(lo[:,2]>keep_top)
    if not drop.any(): return me,0
    bm=bmesh.new(); bm.from_mesh(me); bm.verts.ensure_lookup_table()
    gone=[v for v in bm.verts if drop[label[v.index]]]
    bmesh.ops.delete(bm,geom=gone,context='VERTS'); bm.to_mesh(me); bm.free()
    log['removed_parts']=int(drop.sum())
    return me,int(drop.sum())


def _stats(P,label):
    n=label.max()+1; lo=np.full((n,3),np.inf); hi=np.full((n,3),-np.inf)
    np.minimum.at(lo,label,P); np.maximum.at(hi,label,P)
    return lo,hi,np.bincount(label,minlength=n)


# ---------------------------------------------------------------- part detection
def wheel_fit(Q):
    """Exact axis and centre of a wheel from the tyre points: axis = direction of least spread (the width is smaller than
    the diameter), centre = a circle fitted to the outer rim in the wheel plane (a bounding box would shift with the
    tread, valve, lettering). Returns (centre, axis towards +x, radius, deviation of the rim from the circle)."""
    c0=Q.mean(0); _u,_s,vt=np.linalg.svd(Q-c0,full_matrices=False); axis=vt[2]
    if axis[0]<0: axis=-axis
    if abs(axis[0])<0.9: axis=np.array((1.0,0,0))  # nonsense (the wheel is not a cylinder): the car's axis
    u=np.cross(axis,(0,1.0,0)); u/=np.linalg.norm(u); v=np.cross(axis,u)
    d=Q-c0; a=d@axis; X=d@u; Y=d@v; r=np.hypot(X,Y)
    ring=r>=np.percentile(r,70)  # outer rim of the tyre
    A=np.stack((2*X[ring],2*Y[ring],np.ones(ring.sum())),1); b=X[ring]**2+Y[ring]**2
    try:
        (cx,cy,k),*_=np.linalg.lstsq(A,b,rcond=None); R=float(np.sqrt(max(k+cx*cx+cy*cy,1e-9)))
    except Exception:
        cx=cy=0.0; R=float(r.max())
    centre=c0+axis*((a.min()+a.max())*0.5)+u*cx+v*cy
    dev=float(np.abs(np.hypot(X[ring]-cx,Y[ring]-cy)-np.percentile(np.hypot(X[ring]-cx,Y[ring]-cy),95)).max()) if ring.sum() else 0.0
    rr=np.hypot(X-cx,Y-cy)
    return centre,axis,float(rr.max()),dev


def find_wheels(P,label,lo,hi,count):
    """Four wheels: cylinders with the axis across the car, low, in the corners. Tyre and rim may be separate, they merge."""
    size=hi-lo; centre=(lo+hi)*0.5; ground=P[:,1].min(); width=float(np.ptp(P[:,0]))
    cand=[]
    for c in range(len(count)):
        if count[c]<12: continue
        d=(size[c][1]+size[c][2])*0.5
        if not 0.3<d<1.8 or abs(size[c][1]-size[c][2])>0.15*d or size[c][0]>0.8*d: continue
        if lo[c][1]>ground+0.12*d or abs(centre[c][0])<0.2*width: continue
        cand.append((d,c))
    mid=float(np.median([centre[c][2] for _d,c in cand])) if cand else 0.0
    best={}
    for d,c in cand:
        key=('1' if centre[c][0]>0 else '2')+'_'+('1' if centre[c][2]<mid else '2')
        if key not in best or d>best[key][0]: best[key]=(d,c)
    if len(best)<4: return None
    wheels={}
    for key,(d,c) in best.items():
        a=lo[c]-0.03; b=hi[c]+0.03; axis=(lo[c]+hi[c])*0.5; R=d*0.5
        members=[k for k in range(len(count)) if (lo[k]>=a).all() and (hi[k]<=b).all()]
        # only pieces inside the tyre outline: wheel arch sheet metal in the corner of the wheel box would spin with the wheel
        def inside(k):
            Q=P[label==k]; r=np.sqrt((Q[:,1]-axis[1])**2+(Q[:,2]-axis[2])**2)
            return r.max()<=R*1.04
        members=[k for k in members if k==c or inside(k)]
        # exact centre and axis from the tyre (without it the wheel wobbles and hops when it turns)
        fc,fa,fr,dev=wheel_fit(P[label==c])
        if np.linalg.norm(fc-axis)>0.25*R: fc=axis  # the fit failed: centre of the box
        wheels[key]={'components':members,'centre':fc.tolist(),'axis':fa.tolist(),'radius':float(fr),'width':float(size[c][0]),
                     'roundness_mm':round(dev*1000,1),'box_offset_mm':round(float(np.linalg.norm(fc-axis))*1000,1)}
    return wheels


def _pca(Q):
    c=Q.mean(0); _u,s,vt=np.linalg.svd(Q-c,full_matrices=False); return c,s/math.sqrt(max(len(Q),1)),vt


def find_steering(P,label,lo,hi,count,ground,skip):
    best=None; half=float(np.abs(P[:,0]).max())
    for c in range(len(count)):
        if c in skip or count[c]<16: continue
        Q=P[label==c]; centre,s,vt=_pca(Q)
        if s[0]<1e-6 or s[1]/s[0]<0.7 or s[2]/s[0]>0.35: continue
        r=np.linalg.norm((Q-centre)-np.outer((Q-centre)@vt[2],vt[2]),axis=1).max(); h=centre[1]-ground
        if not 0.13<r<0.3 or not 0.6<h<1.7 or abs(centre[0])<0.12: continue
        # the steering wheel is in the cabin and faces the driver (normal back/up); a round part on the side of the car
        # (window, mirror) is not a steering wheel
        if abs(vt[2][0])>0.5 or abs(centre[0])>0.75*half: continue
        score=s[1]/s[0]-s[2]/s[0]
        if best is None or score>best[0]: best=(score,c,centre,vt[2],r)
    if not best: return None
    _s,c,centre,normal,r=best
    return {'component':c,'centre':centre.tolist(),'normal':normal.tolist(),'radius':float(r)}


def find_seats(lo,hi,count,ground,skip):
    """Cushion (horizontal slab) and backrest (vertical slab right behind it) on each side."""
    size=hi-lo; centre=(lo+hi)*0.5; seats=[]
    for c in range(len(count)):
        if c in skip or count[c]<8: continue
        s=size[c]; top=hi[c][1]-ground
        if s[1]<0.2 and 0.3<s[0]<0.8 and 0.28<s[2]<0.85 and 0.3<top<1.1 and 0.08<abs(centre[c][0])<0.85:
            for b in range(len(count)):
                if b==c or b in skip or count[b]<8: continue
                t=size[b]
                if not (0.3<t[1]<1.0 and t[2]<0.45 and 0.3<t[0]<0.8): continue
                if abs(centre[b][0]-centre[c][0])>0.15 or lo[b][1]>hi[c][1]+0.2 or hi[b][1]<hi[c][1]+0.2: continue
                gap=abs(centre[b][2]-centre[c][2])
                if gap>0.7: continue
                seats.append({'cushion':c,'back':b,'gap':gap,'x':float(centre[c][0])})
    out={}
    for s in sorted(seats,key=lambda s:s['gap']):
        side='driver' if s['x']>0 else 'codriver'
        if side not in out: out[side]=s
    for s in out.values():
        c,b=s['cushion'],s['back']; s['cushion_box']=[lo[c].tolist(),hi[c].tolist()]; s['back_box']=[lo[b].tolist(),hi[b].tolist()]
    return out


def find_lights(lo,hi,count,ground,skip,front):
    """Headlights: a small mirrored pair at the front, at headlight height."""
    size=hi-lo; centre=(lo+hi)*0.5; cand=[]
    for c in range(len(count)):
        if c in skip or count[c]<6 or size[c].max()>0.35: continue
        s=size[c]; h=centre[c][1]-ground
        # headlight glass: round or square, facing forward (thin along z), at least 6 cm
        if min(s[0],s[1])<0.06 or s[2]>0.6*max(s[0],s[1]) or max(s[0],s[1])>2.2*min(s[0],s[1]): continue
        if 0.4<h<1.4 and 0.15<abs(centre[c][0])<1.0 and lo[c][2]<front+0.6: cand.append(c)
    pairs=[]
    for a in cand:
        for b in cand:
            if centre[a][0]>0>centre[b][0] and abs(centre[a][0]+centre[b][0])<0.08 and abs(centre[a][1]-centre[b][1])<0.05 and abs(centre[a][2]-centre[b][2])<0.08 and abs(size[a][0]-size[b][0])<0.05:
                pairs.append((-float(size[a][0]*size[a][1]),min(lo[a][2],lo[b][2]),a,b))
    if not pairs: return None
    # the largest pair: headlights, not indicators and bumper bolts
    _area,_z,a,b=min(pairs)
    return {'left':a,'right':b,'left_centre':centre[a].tolist(),'right_centre':centre[b].tolist(),'front':float(min(lo[a][2],lo[b][2]))}


FRONT_WORDS=('engine','motor','grille','grill','headlight','head_light','headlamp','radiator','hood','bonnet','front','kapota','predni','frontbumper','bumper_f','f_bumper')
REAR_WORDS=('taillight','tail_light','tail','exhaust','muffler','trunk','boot','rear','back','kufr','zadni','tailgate','rearbumper','bumper_r','r_bumper')


def name_hints(me,label):
    """Vertices whose faces carry a word for the front or the rear of a car in their object or material name."""
    from . import weapon_fit as WF
    names=WF.face_names(me); n=len(me.vertices); front=np.zeros(n,bool); rear=np.zeros(n,bool)
    for p,t in zip(me.polygons,names):
        words=re.split(r'[^a-z]+',t)
        f=any(w.startswith(k) for w in words for k in FRONT_WORDS); r=any(w.startswith(k) for w in words for k in REAR_WORDS)
        if f and not r: front[list(p.vertices)]=True
        elif r and not f: rear[list(p.vertices)]=True
    return {'front':front,'rear':rear}


# doors, hood and trunk: role -> (selection and bone, slot of the vanilla Niva, vanilla part class, opening angle)
# (the fallback when a template has no doors of its own)
CREW_ORDER=('driver','codriver','cargo1','cargo2')  # crew order as in the vanilla config (0 driver, 1 codriver, 2-3 back)
OPENINGS={'driver':('doors_driver','NivaDriverDoors','HatchbackDoors_Driver',-1.3962635),
          'codriver':('doors_codriver','NivaCoDriverDoors','HatchbackDoors_CoDriver',1.3962635),
          'hood':('doors_hood','NivaHood','HatchbackHood',-1.4835298),
          'trunk':('doors_trunk','NivaTrunk','HatchbackTrunk',-1.7453293)}
DOOR_WORDS=('door','doors','dvere','dveri','tur','tuer','porte','puerta','porta','drzwi','dver')
HOOD_WORDS=('hood','bonnet','kapota','capot','motorhaube','cofano','maska_motoru')
TRUNK_WORDS=('trunk','boot','tailgate','hatch','kufr','liftgate','heckklappe','coffre','bagagliaio','zavazadl')
REAR_DOOR_WORDS=('rear','back','rl','rr','lr','zadni','hinten','arriere')


def find_openings(P,label,me,found,roles=('driver','codriver','hood','trunk')):
    """Driver and codriver doors, hood and trunk as mesh pieces. First by object and material names, else by shape:
    doors = a vertical panel on the side between the axles by the seats, hood and trunk = a flat panel on top at the
    front / back. A door takes its window (glass on the same side above it). Returns {role: [pieces]}."""
    lo,hi,count=_stats(P,label); size=hi-lo; centre=(lo+hi)*0.5; n=len(count)
    W=found['wheels']; skip=set(c for w in W.values() for c in w['components'])
    if found.get('steering'): skip.add(found['steering']['component'])
    lights=found.get('lights') or {}
    skip|={lights.get('left'),lights.get('right')}
    half=float(np.abs(P[:,0]).max()); H=float(np.ptp(P[:,1]))
    zf=np.mean([W['1_1']['centre'][2],W['2_1']['centre'][2]]); zr=np.mean([W['1_2']['centre'][2],W['2_2']['centre'][2]])
    # names of the pieces (object + material): the text of the first face of the piece
    text=['']*n
    for p,t in zip(me.polygons,WF.face_names(me)):
        c=label[p.vertices[0]]
        if not text[c]: text[c]=t
    def has(c,words):
        ws=re.split(r'[^a-z]+',text[c]); return any(w.startswith(k) for w in ws if w for k in words)
    out={}; rear_doors='cargo1' in roles or 'cargo2' in roles
    side_role={(1.0,False):'driver',(-1.0,False):'codriver',(1.0,True):'cargo1',(-1.0,True):'cargo2'}
    # --- by name (rear doors only when the template has them; otherwise they stay in the body)
    named={'door':[c for c in range(n) if c not in skip and count[c]>=4 and has(c,DOOR_WORDS)],
           'hood':[c for c in range(n) if c not in skip and count[c]>=4 and has(c,HOOD_WORDS)],
           'trunk':[c for c in range(n) if c not in skip and count[c]>=4 and has(c,TRUNK_WORDS)]}
    for c in named['door']:
        rear=has(c,REAR_DOOR_WORDS)
        if rear and not rear_doors: continue
        out.setdefault(side_role[(1.0 if centre[c][0]>0 else -1.0,rear)],[]).append(c)
    for key in ('hood','trunk'):
        if named[key]: out[key]=list(named[key])
    # --- by shape, where the names gave nothing
    area=np.zeros(n)
    for p in me.polygons: area[label[p.vertices[0]]]+=p.area
    def best(cands):
        return max(cands,key=lambda c:area[c]) if cands else None
    for sign in (1.0,-1.0):
        front_role=side_role[(sign,False)]; rear_role=side_role[(sign,True)]
        if front_role in out and (rear_role in out or not rear_doors): continue
        cands=[c for c in range(n) if c not in skip and count[c]>=12 and sign*centre[c][0]>0.7*half and size[c][0]<0.3
               and 0.4<size[c][1]<1.2 and 0.7<size[c][2]<1.8 and lo[c][1]>0.08 and min(zf,zr)<centre[c][2]<max(zf,zr)]
        if not cands: continue
        # front doors: nearer the front axle; rear: the next panel behind them (four door cars)
        cands.sort(key=lambda c:abs(centre[c][2]-zf)); first=cands[0]
        group=lambda f:[c for c in cands if abs(centre[c][2]-centre[f][2])<0.25 and abs(size[c][2]-size[f][2])<0.3][:3]
        if front_role not in out: out[front_role]=group(first)
        if rear_doors and rear_role not in out:
            behind=[c for c in cands if centre[c][2]>hi[out[front_role][0]][2]-0.15 and c not in out[front_role]]
            if behind: out[rear_role]=group(min(behind,key=lambda c:centre[c][2]))
    for role,zaxle,front in (('hood',zf,True),('trunk',zr,False)):
        if role in out: continue
        cands=[c for c in range(n) if c not in skip and count[c]>=12 and abs(centre[c][0])<0.15 and size[c][0]>0.5*2*half
               and size[c][1]<0.5 and 0.4<size[c][2]<2.2 and hi[c][1]>0.45*H and size[c][0]<2.1*half
               and ((centre[c][2]<zaxle+0.6) if front else (centre[c][2]>zaxle-0.6))]
        c=best(cands)
        if c is not None: out[role]=[c]
    # --- door windows: glass on the same side above the door, within the same length
    for role in ('driver','codriver','cargo1','cargo2'):
        if role not in out: continue
        d=out[role]; dlo=lo[d].min(0); dhi=hi[d].max(0); side=np.sign(centre[d[0]][0])
        inner=min(abs(lo[c][0]) if side>0 else abs(hi[c][0]) for c in d)  # inner edge of the door panel
        extra=[]
        for c in range(n):
            if c in skip or c in d or count[c]<4 or np.sign(centre[c][0])!=side or size[c][0]>0.3: continue
            if not (lo[c][2]>=dlo[2]-0.08 and hi[c][2]<=dhi[2]+0.08): continue
            near=abs(lo[c][0]) if side>0 else abs(hi[c][0])
            window=lo[c][1]>=dhi[1]-0.15 and hi[c][1]<dhi[1]+0.7 and abs(centre[c][0])>0.55*half
            on_skin=lo[c][1]>=dlo[1]-0.02 and hi[c][1]<=dhi[1]+0.05 and near>=inner-0.06
            if window or on_skin: extra.append(c)
        d+=extra
    # one piece must not belong to two roles; a piece that is too large is the body
    used=set(); clean={}
    for role in ('driver','codriver','cargo1','cargo2','hood','trunk'):
        if role not in roles: continue
        comps=[c for c in out.get(role,[]) if c not in used and size[c].max()<2.6]
        if comps: clean[role]=comps; used|=set(comps)
    return clean


def opening_hinge(role,lo,hi,doors=None):
    """Two points of the hinge axis (order as in vanilla) and the opening angle. Doors: the vertical front edge;
    trunk: the top front edge; hood: hinge by the windscreen (the Niva has it at the front, hence the opposite sign)."""
    sel,_slot,_cls,angle=(doors or OPENINGS)[role]
    if role in ('driver','codriver','cargo1','cargo2'):
        x=hi[0] if role in ('driver','cargo1') else lo[0]; z=lo[2]+0.03
        return [[x,hi[1]-0.08,z],[x,lo[1]+0.08,z]],angle
    if role=='hood':
        y=hi[1]-0.02; z=hi[2]-0.03
        return [[lo[0]+0.15,y,z],[hi[0]-0.15,y,z]],-angle
    y=hi[1]-0.02; z=lo[2]+0.03
    return [[lo[0]+0.15,y,z],[hi[0]-0.15,y,z]],angle


def _between_axles(z,wheels,margin):
    if not wheels: return True
    zs=[w['centre'][2] for w in wheels.values()]
    return min(zs)-margin<=z<=max(zs)+margin


def _whole_seats(P,label,lo,hi,count,ground,skip,wheels):
    """Seats made of one piece (cushion and backrest together): a mirrored pair of pieces in the cabin; the backrest is
    the higher part. Returns +1 when the front is on +z, -1 on -z, None without seats."""
    size=hi-lo; centre=(lo+hi)*0.5; cand=[]
    for c in range(len(count)):
        if c in skip or count[c]<30: continue
        s=size[c]; top=hi[c][1]-ground
        if 0.35<s[0]<0.8 and 0.55<s[1]<1.25 and 0.45<s[2]<1.1 and 0.15<abs(centre[c][0])<0.75 and 0.7<top<1.6 and _between_axles(centre[c][2],wheels,0.3):
            cand.append(c)
    pairs=[(a,b) for a in cand for b in cand if a<b and abs(centre[a][0]+centre[b][0])<0.12 and abs(centre[a][2]-centre[b][2])<0.15]
    if not pairs: return None
    a,b=min(pairs,key=lambda ab:abs(centre[ab[0]][1]-centre[ab[1]][1]))
    sign=0.0
    for c in (a,b):
        Q=P[label==c]; topz=Q[Q[:,1]>lo[c][1]+0.75*size[c][1],2].mean()
        sign+=1.0 if topz<centre[c][2] else -1.0  # backrest at the back: when its top is on -z, the front is on +z
    return float(np.sign(sign)) or None


def split_whole_seats(P,label,lo,hi,count,ground,skip,wheels,roles=("driver","codriver")):
    """Splits one piece seats into cushion and backrest by shape (the front is already on -z): the cushion is the top
    of the front part, the backrest is everything well above the cushion. Returns the same shape as find_seats
    (cushion_box, back_box)."""
    size=hi-lo; centre=(lo+hi)*0.5; out={}
    def measure(c,xlo,xhi):
        Q=P[label==c]; Q=Q[(Q[:,0]>=xlo)&(Q[:,0]<=xhi)]; z0,z1=lo[c][2],hi[c][2]
        front=Q[Q[:,2]<z0+0.4*(z1-z0)]
        if len(front)<10: return None
        cushion=float(np.percentile(front[:,1],85))
        back=Q[Q[:,1]>cushion+0.12]
        if len(back)<10: return None
        bz=float(np.percentile(back[:,2],5))  # front face of the backrest
        if bz<=z0+0.1: return None  # a "backrest" at the front: not a seat
        return {'cushion':c,'back':c,'gap':0.0,'x':float((xlo+xhi)*0.5),
                'cushion_box':[[float(xlo),float(lo[c][1]),float(z0)],[float(xhi),cushion,bz]],
                'back_box':[[float(xlo),cushion,bz],[float(xhi),float(hi[c][1]),float(z1)]]}
    common=lambda c:(c not in skip and count[c]>=30 and 0.55<size[c][1]<1.25 and 0.45<size[c][2]<1.1
                     and 0.7<hi[c][1]-ground<1.6 and _between_axles(centre[c][2],wheels,0.3))
    single=[c for c in range(len(count)) if common(c) and 0.35<size[c][0]<0.8 and 0.15<abs(centre[c][0])<0.75]
    # front seats: the frontmost piece on each side; back seats (cargo1 behind the driver, cargo2 behind the codriver)
    # the next ones behind them
    by_side={1.0:[],-1.0:[]}
    for c in single: by_side[1.0 if centre[c][0]>0 else -1.0].append(c)
    for sign,(front_role,rear_role) in ((1.0,('driver','cargo1')),(-1.0,('codriver','cargo2'))):
        rows=sorted(by_side[sign],key=lambda c:centre[c][2])
        for c in rows:
            s=measure(c,lo[c][0],hi[c][0])
            if s is None: continue
            if front_role not in out: out[front_role]=s
            elif rear_role in roles and rear_role not in out and centre[c][2]>out[front_role]['back_box'][1][2]-0.1: out[rear_role]=s
    # a rear bench across the full width: the half on the driver side is cargo1, the other cargo2
    if any(r in roles and r not in out for r in ('cargo1','cargo2')) and 'driver' in out:
        zb=out['driver']['back_box'][1][2]
        bench=[c for c in range(len(count)) if common(c) and 0.9<size[c][0]<1.8 and abs(centre[c][0])<0.2 and centre[c][2]>zb-0.1]
        for c in sorted(bench,key=lambda c:centre[c][2])[:1]:
            for role,xlo,xhi in (('cargo1',centre[c][0],hi[c][0]),('cargo2',lo[c][0],centre[c][0])):
                if role in roles and role not in out:
                    s=measure(c,xlo,xhi)
                    if s: out[role]=s
    return out


# ---------------------------------------------------------------- orientation
def orient(P,label,log,hints=None):
    """Metres, length along z, front on -z, steering wheel on +x, wheels on the ground, axles centred."""
    ext=np.percentile(P,99.5,axis=0)-np.percentile(P,0.5,axis=0); scale=1.0
    # a car is 2.5 to 15 m long: a larger number means centimetres or millimetres
    if ext.max()>1500: scale=0.001
    elif ext.max()>25: scale=0.01
    elif ext.max()<1.5:
        # a scaled down car (a 1:100 export, metres stored as centimetres): the factor that makes it 2.5 to 15 m
        scale=next((f for f in (10.0,100.0,1000.0,39.37) if 2.5<=ext.max()*f<=15),100.0)
    if scale!=1.0: log.setdefault('notes',[]).append(f'source units x{scale:g}')
    P=P*scale
    # length along z (P3D): when x is longer, turn by 90 degrees around the vertical axis
    if np.ptp(P[:,0])>np.ptp(P[:,2])*1.05: P=np.stack((-P[:,2],P[:,1],P[:,0]),axis=1)
    mirrored=False
    for _round in range(2):
        lo,hi,count=_stats(P,label); ground=P[:,1].min()
        wheels=find_wheels(P,label,lo,hi,count)
        skip=set(c for w in (wheels or {}).values() for c in w['components'])
        steer=find_steering(P,label,lo,hi,count,ground,skip)
        steer=steer if steer and _between_axles(steer['centre'][2],wheels,0.0) else None
        seats=find_seats(lo,hi,count,ground,skip|({steer['component']} if steer else set()))
        seats={k:s for k,s in seats.items() if _between_axles((s['cushion_box'][0][2]+s['cushion_box'][1][2])*0.5,wheels,0.3)}
        if _round>0: break
        # front on -z: votes from the seats, one piece seats, the steering wheel and the names
        # (engine, grille, headlights / tail lights, exhaust, trunk)
        votes=[]
        seat=next(iter(seats.values()),None)
        if seat:
            cz=(seat['cushion_box'][0][2]+seat['cushion_box'][1][2])*0.5; bz=(seat['back_box'][0][2]+seat['back_box'][1][2])*0.5
            votes.append(('seat',2.0,1.0 if cz>bz else -1.0))  # +1: the front is on +z
        whole=_whole_seats(P,label,lo,hi,count,ground,skip,wheels)
        if whole is not None: votes.append(('whole seat',2.0,whole))
        if steer and seats:
            sz=np.mean([(s['back_box'][0][2]+s['back_box'][1][2])*0.5 for s in seats.values()])
            votes.append(('steering wheel',1.0,1.0 if steer['centre'][2]>sz else -1.0))
        if hints is not None:
            fz=P[hints['front'],2]; rz=P[hints['rear'],2]
            if len(fz)>20 and len(rz)>20: votes.append(('names',3.0,1.0 if np.median(fz)>np.median(rz) else -1.0))
            elif len(fz)>20: votes.append(('names',1.5,1.0 if np.median(fz)>np.median(P[:,2]) else -1.0))
            elif len(rz)>20: votes.append(('names',1.5,-1.0 if np.median(rz)>np.median(P[:,2]) else 1.0))
        score=sum(w*s for _n,w,s in votes); log['front_votes']=[(n,s) for n,_w,s in votes]
        if score>0:
            P=np.stack((-P[:,0],P[:,1],-P[:,2]),axis=1); continue
        break
    if steer and steer['centre'][0]<0:
        # the DayZ driver sits on the left (+x); a right hand drive car is mirrored
        P=P*np.array((-1.0,1.0,1.0)); mirrored=True
        lo,hi,count=_stats(P,label); ground=P[:,1].min(); wheels=find_wheels(P,label,lo,hi,count)
        skip=set(c for w in (wheels or {}).values() for c in w['components'])
        steer=find_steering(P,label,lo,hi,count,ground,skip); seats=find_seats(lo,hi,count,ground,skip|({steer['component']} if steer else set()))
    if not wheels: raise RuntimeError('4 wheels not found. The wheels must be separate mesh pieces (each wheel on its own).')
    # position: axles centred, bottom of the wheels on the ground
    xs=[w['centre'][0] for w in wheels.values()]; zs=[w['centre'][2] for w in wheels.values()]
    bottom=min(w['centre'][1]-w['radius'] for w in wheels.values())
    move=np.array((-(max(xs)+min(xs))*0.5,-bottom,-(max(zs)+min(zs))*0.5))
    P=P+move
    log['pose']={'scale':scale,'mirrored':mirrored,'move':move.round(3).tolist()}
    return P,mirrored


def detect(P,label,roles=("driver","codriver")):
    lo,hi,count=_stats(P,label); ground=float(P[:,1].min())
    wheels=find_wheels(P,label,lo,hi,count)
    if not wheels: raise RuntimeError('4 wheels not found. The wheels must be separate mesh pieces (each wheel on its own).')
    skip=set(c for w in wheels.values() for c in w['components'])
    steer=find_steering(P,label,lo,hi,count,ground,skip)
    steer=steer if steer and _between_axles(steer['centre'][2],wheels,0.0) else None
    seats=find_seats(lo,hi,count,ground,skip|({steer['component']} if steer else set()))
    seats={k:s for k,s in seats.items() if _between_axles((s['cushion_box'][0][2]+s['cushion_box'][1][2])*0.5,wheels,0.3)}
    if len(seats)<len(roles):
        # one piece seats: cushion and backrest are measured from the shape, else the rider would sit at the height
        # of the template's seat
        for role,s in split_whole_seats(P,label,lo,hi,count,ground,skip,wheels,roles).items():
            seats.setdefault(role,s)
    front=float(P[:,2].min())
    lights=find_lights(lo,hi,count,ground,skip|({steer['component']} if steer else set()),front)
    return {'wheels':wheels,'steering':steer,'seats':seats,'lights':lights,'ground':ground,'lo':lo,'hi':hi,'count':count}


# ---------------------------------------------------------------- carrying template points over
class Mapper:
    """Piecewise: width (centre, track, side), height (ground, wheel axis, roof), length (front, front axle, rear axle,
    rear)."""
    def __init__(self,template,found,P):
        tw=template['wheels']; tb=np.array(template['visual_box'])
        t_track=np.mean([abs(tw[k][0]) for k in WHEELS]); t_half=max(abs(tb[0][0]),abs(tb[1][0]))
        o_track=np.mean([abs(found['wheels'][k]['centre'][0]) for k in WHEELS]); o_half=float(np.abs(P[:,0]).max())
        self.x=([0.0,t_track,t_half],[0.0,o_track,o_half])
        t_wy=np.mean([tw[k][1] for k in WHEELS]); o_wy=np.mean([found['wheels'][k]['centre'][1] for k in WHEELS])
        t_ground=t_wy-template['wheel_visual']['radius']; o_ground=0.0
        self.y=([t_ground,t_wy,tb[1][1]],[o_ground,o_wy,float(P[:,1].max())])
        tf=np.mean([tw['1_1'][2],tw['2_1'][2]]); tr=np.mean([tw['1_2'][2],tw['2_2'][2]])
        of=np.mean([found['wheels']['1_1']['centre'][2],found['wheels']['2_1']['centre'][2]]); orr=np.mean([found['wheels']['1_2']['centre'][2],found['wheels']['2_2']['centre'][2]])
        self.z=([tb[0][2],tf,tr,tb[1][2]],[float(P[:,2].min()),of,orr,float(P[:,2].max())])

    @staticmethod
    def _interp(v,knots):
        a,b=knots
        for i in range(len(a)-1):
            if v<=a[i+1] or i==len(a)-2:
                t=(v-a[i])/(a[i+1]-a[i]) if a[i+1]!=a[i] else 0.0
                return b[i]+t*(b[i+1]-b[i])

    def point(self,p):
        x=math.copysign(self._interp(abs(p[0]),self.x),p[0]) if abs(p[0])>1e-9 else 0.0
        return [x,self._interp(p[1],self.y),self._interp(p[2],self.z)]


# ---------------------------------------------------------------- geometry
def _hull(points):
    """Convex hull as (vertices, faces); None for fewer than 4 points or a flat hull."""
    pts=np.unique(np.round(np.asarray(points,float),4),axis=0)
    if len(pts)<4 or np.linalg.matrix_rank(pts-pts.mean(0),tol=1e-3)<3: return None
    bm=bmesh.new()
    for p in pts: bm.verts.new(p)
    res=bmesh.ops.convex_hull(bm,input=bm.verts[:])
    loose=list({g for g in res['geom_interior']+res['geom_unused'] if isinstance(g,bmesh.types.BMVert)})
    if loose: bmesh.ops.delete(bm,geom=loose,context='VERTS')
    # leftovers off the hull (vertices without faces)
    stray=[v for v in bm.verts if not v.link_faces]
    if stray: bmesh.ops.delete(bm,geom=stray,context='VERTS')
    bmesh.ops.triangulate(bm,faces=bm.faces[:])
    bm.verts.ensure_lookup_table(); idx={v:i for i,v in enumerate(bm.verts)}
    verts=[tuple(v.co) for v in bm.verts]; faces=[[idx[v] for v in f.verts] for f in bm.faces]; bm.free()
    return (verts,faces) if len(faces)>=4 else None


def _right(tri):
    """The vertex with the right angle (origin of a proxy)."""
    T=np.asarray(tri,float)
    best=min(range(3),key=lambda o:abs(np.dot(*(T[[i for i in range(3) if i!=o]]-T[o]))))
    return best


def _box_pts(lo,hi):
    x0,y0,z0=lo; x1,y1,z1=hi
    return [(x0,y0,z0),(x1,y0,z0),(x1,y1,z0),(x0,y1,z0),(x0,y0,z1),(x1,y0,z1),(x1,y1,z1),(x0,y1,z1)]


def _cylinder(centre,radius,width,n=8):
    c=np.array(centre,float); out=[]
    for side in (-0.5,0.5):
        for i in range(n):
            a=2*math.pi*i/n; out.append((c[0]+side*width,c[1]+radius*math.sin(a),c[2]+radius*math.cos(a)))
    return out


def _pieces_lod(name,collection,pieces,lod_type,resolution,props=(),mass_total=None,rvmat=None,proxies=None):
    """Each piece as componentNN plus its own selections; more mass at the bottom (low centre of gravity as vanilla)."""
    verts=[]; faces=[]; groups={}
    k=0
    for piece in pieces:
        hull=_hull(piece['points'])
        if hull is None: continue
        k+=1; base=len(verts); v,f=hull; verts+=[_bl(p) for p in v]; faces+=[[base+i for i in reversed(ff)] for ff in f]
        ids=list(range(base,base+len(v)))
        for g in [f'component{k:02d}']+list(piece.get('names',())): groups.setdefault(g,[]).extend(ids)
    # crew and wheel proxies: the game looks for them in View and Fire Geometry too (as vanilla)
    for path,item in (proxies or {}).items():
        base=len(verts); pts=[_bl(p) for p in item['tri']]; verts+=[pts[0],pts[1],pts[2]]; faces.append([base,base+1,base+2])
        for g in ['proxy:'+path]+list(item['names']): groups.setdefault(g,[]).extend(range(base,base+3))
    obj=_mesh_obj(name,verts,faces,collection)
    for g,ids in groups.items(): _add_group(obj,g,ids)
    if mass_total is not None and verts:
        h=np.array([v[2] for v in verts]); w=1.0/(0.35+np.maximum(h,0.0)); w=w/w.sum()*mass_total
        attr=obj.data.attributes.new('p3d_mass','FLOAT','POINT')
        for item,m in zip(attr.data,w): item.value=float(m)
    if rvmat:
        m=bpy.data.materials.new(name+'_mat'); m['dayz_texture']=''; m['dayz_rvmat']=rvmat; obj.data.materials.append(m)
    _set_lod(obj,lod_type,resolution,props)
    return obj


def _layout(P,found):
    """Sections of the body: front before the cabin, cabin (seats), rear; cabin height up to the seats (open cars)."""
    front=float(P[:,2].min()); rear=float(P[:,2].max())
    seats=list(found['seats'].values())
    if seats:
        cab0=min(s['cushion_box'][0][2] for s in seats)-0.35; cab1=max(s['back_box'][1][2] for s in seats)+0.1
        sill=max(s['cushion_box'][1][1] for s in seats)
    else:
        fz=np.mean([found['wheels'][k]['centre'][2] for k in ('1_1','2_1')]); rz=np.mean([found['wheels'][k]['centre'][2] for k in ('1_2','2_2')])
        cab0=fz+0.35*(rz-fz); cab1=fz+0.75*(rz-fz); sill=float(np.percentile(P[:,1],60))
    return front,cab0,cab1,rear,sill


def body_pieces(P,body_ids,found,zones=False,floor=None):
    """Convex pieces for Geometry / Fire Geometry. A roof of frame and thin tubes is left out (top 8 % of the points
    of a section)."""
    B=P[body_ids]; front,cab0,cab1,rear,sill=_layout(P,found)
    segs=[('front',front-1,cab0),('cabin',cab0,cab1),('rear',cab1,rear+1)]
    pieces=[]
    for seg,z0,z1 in segs:
        S=B[(B[:,2]>=z0-0.02)&(B[:,2]<=z1+0.02)]
        if len(S)<8: continue
        cap=(floor if floor is not None else sill) if seg=='cabin' else float(np.percentile(S[:,1],92))
        S=S[S[:,1]<=cap+0.01]
        if len(S)<8: continue
        if not zones:
            if seg=='cabin':
                pieces.append({'points':S,'names':()}); continue
            # the wheels must not be inside the body (physics would hold them): the middle between the wheels, the top
            # above the axle, the bumpers before / behind the wheels
            W=found['wheels']; ks=('1_1','2_1') if seg=='front' else ('1_2','2_2')
            inner=min(abs(W[k]['centre'][0])-W[k]['width']*0.5 for k in ks)-0.04
            wy=max(W[k]['centre'][1] for k in ks); r=max(W[k]['radius'] for k in ks); wz=np.mean([W[k]['centre'][2] for k in ks])
            for part in (S[np.abs(S[:,0])<=inner],S[S[:,1]>=wy+0.13],S[S[:,2]<=wz-r-0.04] if seg=='front' else S[S[:,2]>=wz+r+0.04]):
                if len(part)>=8: pieces.append({'points':part,'names':()})
            continue
        if seg=='cabin':
            pieces.append({'points':S,'names':('dmgZone_chassis',)}); continue
        tip=front+0.3 if seg=='front' else rear-0.3
        end=S[(S[:,2]<=tip)] if seg=='front' else S[(S[:,2]>=tip)]
        rest=S[(S[:,2]>tip)] if seg=='front' else S[(S[:,2]<tip)]
        if len(end)>=8: pieces.append({'points':end,'names':('dmgZone_front',) if seg=='front' else ('dmgZone_back',)})
        for sign,side in ((1,'1'),(-1,'2')):
            half=rest[rest[:,0]*sign>=-0.01]
            if len(half)>=8: pieces.append({'points':half,'names':(f'dmgZone_fender_{side}_{"1" if seg=="front" else "2"}',)})
    return pieces


def face_zones(P,me,found):
    """Faces of the visual model into damage zones by position (for the material swap on damage)."""
    front,cab0,cab1,rear,_sill=_layout(P,found); out=[]
    for poly in me.polygons:
        c=P[list(poly.vertices)].mean(0)
        if c[2]<front+0.3: out.append('dmgzone_front')
        elif c[2]>rear-0.3: out.append('dmgzone_back')
        elif c[2]<cab0: out.append('dmgzone_fender_1_1' if c[0]>0 else 'dmgzone_fender_2_1')
        elif c[2]>cab1: out.append('dmgzone_fender_1_2' if c[0]>0 else 'dmgzone_fender_2_2')
        else: out.append('dmgzone_chassis')
    return out


# ---------------------------------------------------------------- main entry
def analyze_vehicle(objects,template_name,log):
    """The common start of the check and the build: orientation, wheels, steering wheel, seats, lights, doors / hood /
    trunk."""
    library=VT.load_library()
    if template_name not in library:
        raise RuntimeError(f'The car template {template_name} is not in the vanilla library: rebuild it or pick another template')
    template=library[template_name]
    objs=source_objects(objects)
    if not objs: raise RuntimeError('No usable car model (only empty, flat or helper objects)')
    me=WF.gather(objs); clean_mesh(me,log); V=np.array([v.co for v in me.vertices]); P=np.stack((V[:,0],V[:,2],V[:,1]),axis=1)
    label=_labels(me)
    P,mirrored=orient(P,label,log,name_hints(me,label))
    roles=[r for r in CREW_ORDER if r in template['crew']]  # seats of the template (Niva 2, Olga 4)
    doors=template['vanilla'].get('doors') or OPENINGS
    found=detect(P,label,roles); W=found['wheels']
    log['found']={'wheels':{k:{'r':round(w['radius'],3),'w':round(w['width'],3),'c':np.round(w['centre'],3).tolist(),'axis':np.round(w.get('axis',(1,0,0)),4).tolist(),'round_mm':w.get('roundness_mm'),'box_off_mm':w.get('box_offset_mm')} for k,w in W.items()},
                  'steering':bool(found['steering']),'seats':sorted(found['seats']),'lights':bool(found['lights'])}
    # doors, hood, trunk: separate parts on proxies as in vanilla (they open and can be taken off)
    openings=find_openings(P,label,me,found,tuple(doors))
    log['openings']={r:len(cs) for r,cs in openings.items()}
    return {'template':template,'me':me,'P':P,'label':label,'mirrored':mirrored,'roles':roles,'found':found,'openings':openings,'doors':doors}


def build_vehicle(context,objects,template_name,name,out_dir,game_prefix,slots,log):
    """Writes <name>.p3d (the car) and <name>_wheel.p3d (the wheel) into out_dir; returns the data for config, model.cfg
    and the script."""
    from . import host
    a=analyze_vehicle(objects,template_name,log)
    template=a['template']; van=template['vanilla']; me=a['me']; P=a['P']; label=a['label']; mirrored=a['mirrored']
    roles=a['roles']; found=a['found']; W=found['wheels']; openings=a['openings']; doors=a['doors']
    mapper=Mapper(template,found,P)
    open_comp={c:r for r,cs in openings.items() for c in cs}
    face_comp=np.array([label[p.vertices[0]] for p in me.polygons])
    wheel_comp={c:k for k,w in W.items() for c in w['components']}
    steer_c=found['steering']['component'] if found['steering'] else -1
    lights=found['lights'] or {}
    collection=bpy.data.collections.new(f'DayZ Vehicle - {name}'); context.scene.collection.children.link(collection)
    mats=[]
    for texture,rvmat in slots:
        m=bpy.data.materials.new(f'{name}_mat'); m['dayz_texture']=texture; m['dayz_rvmat']=rvmat; mats.append(m)
    face_mat=[min(p.material_index,len(mats)-1) for p in me.polygons]
    for p,mi in zip(me.polygons,face_mat): p.material_index=mi
    zones=face_zones(P,me,found)
    # ---- the wheel: the front codriver wheel (2_1, outer side on -x like the vanilla nivaWheel)
    ref=W['2_1']; wc=np.array(ref['centre'])
    wheel_faces=[p.index for p in me.polygons if wheel_comp.get(face_comp[p.index])=='2_1']
    # ---- the body: everything except the wheels; steering wheel and lights as their own selections
    names=[]
    for p in me.polygons:
        c=face_comp[p.index]
        if c in wheel_comp: names.append('')
        elif c in open_comp: names.append('open_'+open_comp[c])
        elif c==steer_c: names.append('drivewheel')
        elif lights and c==lights.get('left'): names.append('light_left')
        elif lights and c==lights.get('right'): names.append('light_right')
        else: names.append('body')
    parts=WF._split_mesh(me,_np_bl(P),names,['body','drivewheel','light_left','light_right'])
    zone_of={}
    for p in me.polygons:
        if names[p.index]: zone_of.setdefault(names[p.index],[]).append(zones[p.index])
    # proxies: wheels, crew, engine parts (battery, radiator, spark plug, bulbs)
    proxies={}
    wheel_path=f'\\{game_prefix}\\{name}_wheel'
    for i,k in enumerate(WHEELS):
        c=np.array(W[k]['centre']); r=0.42; s=0.21
        # as the template: origin in the wheel centre, the longer arm up, the shorter one back (left wheels) / forward
        # (right): the left ones are turned by 180 degrees
        tri=[c.tolist(),(c+np.array((0,0,-s if k[0]=='1' else s))).tolist(),(c+np.array((0,r,0))).tolist()]
        proxies[f'{wheel_path}.{i+1:03d}']={'tri':tri,'names':(f'wheel_{k}',)}
    crew_origin={}
    crew_paths=template.get('crew_paths') or {'driver':'\\dz\\vehicles\\wheeled\\proxies\\crew_driver.001','codriver':'\\dz\\vehicles\\wheeled\\proxies\\crew_cargo.001'}
    for role in roles:
        t=np.array(template['crew'][role]); seat=found['seats'].get(role); ts=template['seats'].get(role); ro=_right(t)
        if seat and ts:
            cb=seat['cushion_box']; bb=seat['back_box']
            # the cushion may only be the frame under the pad: the pad ends at the bottom of the backrest
            top=max(cb[1][1],bb[0][1]-0.05)
            o=np.array(((cb[0][0]+cb[1][0])*0.5,top+(t[ro][1]-ts['seat'][1][1]),bb[0][2]+(t[ro][2]-ts['back'][0][2])))
        else:
            o=np.array(mapper.point(t[ro]))
        crew_origin[role]=o
        proxies[crew_paths[role]]={'tri':(t-t[ro]+o).tolist(),'names':('crew'+role,)}
    open_parts=WF._split_mesh(me,_np_bl(P),names,['open_'+r for r in openings])
    open_info={}; lo_c,hi_c,_cnt=_stats(P,label)
    for role,comps in openings.items():
        if 'open_'+role not in open_parts: continue
        sel,slot,cls,_a=doors[role]
        L=lo_c[comps].min(0); Hh=hi_c[comps].max(0)
        # hinge from the panel (first piece), not from a mirror or handle; the height from the whole part
        m=comps[0]; hinge,angle=opening_hinge(role,np.array((lo_c[m][0],L[1],lo_c[m][2])),np.array((hi_c[m][0],Hh[1],hi_c[m][2])),doors)
        O=(L+Hh)*0.5
        proxies[f'\\{game_prefix}\\{name}_{role}.001']={'tri':[(O+np.array((0,0,0.262))).tolist(),O.tolist(),(O+np.array((0,0.525,0))).tolist()],'names':(sel,)}
        open_info[role]={'sel':sel,'slot':slot,'vanilla':cls,'angle':angle,'hinge':hinge,'origin':O.tolist(),'model':f'{name}_{role}',
                         'class':name+'_'+{'driver':'Door_Driver','codriver':'Door_CoDriver','cargo1':'Door_BackLeft','cargo2':'Door_BackRight','hood':'Hood','trunk':'Trunk'}[role]}
    for path,tri in template['parts'].items():
        t=np.array(tri); ro=_right(t); o=np.array(mapper.point(t[ro]))
        if 'replacement_headlight' in path and lights:
            side='left_centre' if t[ro][0]>0 else 'right_centre'; o=np.array(lights[side])+np.array((0,0,0.08))
        extra=('battery',) if 'battery' in path else ('radiator',) if 'radiator' in path else ()
        proxies[path]={'tri':(t-t[ro]+o).tolist(),'names':extra}
    # ---- visual LODs: full quality without decimation; what does not fit the binarize limit goes to proxies (proxy_split)
    from . import proxy_split as PS
    for k,data in parts.items(): data['zones']=list(zone_of.get(k,[]))
    def _measure(part_dict):
        o=_vehicle_lod(context,'dzob_tmp',part_dict,mats,collection,1.0,{},zone_of); n=WF.odol_vertices(o); bpy.data.objects.remove(o); return n
    main_parts,moved=PS.plan(parts,_measure,['body'],log)
    parts=main_parts; zone_of={k:d.get('zones',[]) for k,d in parts.items()}
    proxy_models=PS.make_models(moved,name,game_prefix,mats,collection,proxies,{},_mesh_obj,_add_group,_set_lod)
    visual=[]
    cap=1.0; log["lod0_scale"]=1.0
    for resolution,ratio in LOD_RATIOS:
        ratio=ratio*cap
        obj=_vehicle_lod(context,f'{name}_LOD{resolution:g}',parts,mats,collection,ratio,proxies,zone_of)
        count=WF.protect_and_fit(context,obj)  # no decimation: an error over the limit
        log.setdefault('lod_vertices',[]).append(count)
        _set_lod(obj,'RESOLUTION',resolution-1.0,[('lodnoshadow','1')] if resolution==1.0 else []); visual.append(obj)
    # ---- Geometry: body, seats (the get in action), hubs to land on without wheels
    body_ids=np.unique(np.concatenate([np.array(list(p.vertices)) for p in me.polygons if face_comp[p.index] not in wheel_comp]))
    geo=body_pieces(P,body_ids,found)
    seat_boxes={}
    for role in roles:
        seat=found['seats'].get(role); ts=template['seats'].get(role)
        if not seat and not ts: continue
        if seat:
            cb=np.array(seat['cushion_box']); bb=np.array(seat['back_box'])
            sb=[[cb[0][0],max(cb[0][1]-0.25,0.05),cb[0][2]],[cb[1][0],cb[1][1],cb[1][2]]]; kb=bb.tolist()
        else:
            sb=[mapper.point(ts['seat'][0]),mapper.point(ts['seat'][1])]; kb=[mapper.point(ts['back'][0]),mapper.point(ts['back'][1])]
        sb=np.sort(np.array(sb),axis=0).tolist(); kb=np.sort(np.array(kb),axis=0).tolist()
        seat_boxes[role]=(sb,kb)
        sel='seat_'+role; back='seatback_'+role
        geo.append({'points':_box_pts(*sb),'names':(sel,)}); geo.append({'points':_box_pts(*kb),'names':(back,)})
    for k in WHEELS:
        w=W[k]; geo.append({'points':_cylinder(w['centre'],min(0.18,w['radius']*0.5),max(w['width'],0.15)),'names':(f'wheel_{k}_damper_land',)})
    geo_props=[tuple(p) for p in template['geometry_props']]
    special=[_pieces_lod(f'{name}_GEO',collection,geo,'GEOMETRY',1.0e13,geo_props,mass_total=template['mass'])]
    # the get in action aims at the seat in View Geometry: the cabin only up to the floor, cushion and backrest stick out
    # (as vanilla)
    floor=min(seat_boxes[r][0][0][1] for r in seat_boxes)-0.02
    # doors have their own View Geometry on the proxy: the body must not cover them there, else the open action misses
    view_ids=np.unique(np.concatenate([np.array(list(p.vertices)) for p in me.polygons if face_comp[p.index] not in wheel_comp and face_comp[p.index] not in open_comp]))
    view=body_pieces(P,view_ids,found,floor=floor)
    for r in seat_boxes:
        sb,kb=seat_boxes[r]; sb=[list(sb[0]),list(sb[1])]; sb[1][1]+=0.03
        view.append({'points':_box_pts(*sb),'names':('seat_'+r,)})
        view.append({'points':_box_pts(*kb),'names':('seatback_'+r,)})
    seated={p:i for p,i in proxies.items() if 'crew_' in p or '_wheel.' in p or any(p.endswith(f'_{r}.001') for r in open_info)}
    special.append(_pieces_lod(f'{name}_VIEW',collection,view,'VIEW_GEOMETRY',6.0e15,proxies=seated))
    fire=body_pieces(P,body_ids,found,zones=True)
    front,cab0,_cab1,rear,_sill=_layout(P,found)
    wy=np.mean([W[k]['centre'][1] for k in WHEELS])
    hood_top=float(np.percentile(P[body_ids][P[body_ids][:,2]<cab0][:,1],90)) if (P[body_ids][:,2]<cab0).any() else wy+0.5
    fire.append({'points':_box_pts((-0.35,wy,front+0.35),(0.35,max(hood_top-0.05,wy+0.2),cab0-0.05)),'names':('dmgZone_engine',)})
    fire.append({'points':_box_pts((-0.4,max(wy-0.15,0.15),rear-0.9),(0.4,wy+0.05,rear-0.35)),'names':('dmgZone_fuelTank',)})
    if lights:
        for side,key in (('1_1','left_centre'),('2_1','right_centre')):
            c=np.array(lights[key]); fire.append({'points':_box_pts(c-0.09,c+0.09),'names':(f'dmgZone_lights_{side}',)})
    special.append(_pieces_lod(f'{name}_FIRE',collection,fire,'FIRE_GEOMETRY',7.0e15,rvmat='dz\\data\\data\\penetration\\metalplate.rvmat',proxies=seated))
    # ---- Memory
    memory=_memory_points(template,mapper,found,crew_origin,name,P)
    for role,oi in open_info.items(): memory[oi['sel']+'_axis']=[list(map(float,p)) for p in oi['hinge']]
    special.append(_memory_lod(f'{name}_MEM',collection,memory))
    files={}
    os.makedirs(utils.long_path(out_dir),exist_ok=True)
    path=os.path.join(out_dir,name+'.p3d'); host._export_p3d_objects(context.scene,visual+special,path,'CUSTOM'); files['vehicle']=path; collection['dzob_p3d']=path
    PS.export_models(host,context.scene,out_dir,proxy_models,files)
    # ---- the wheel as a part
    wheel=_wheel_p3d(context,me,P,wheel_faces,wc,ref,mats,collection,name)
    path=os.path.join(out_dir,name+'_wheel.p3d'); host._export_p3d_objects(context.scene,wheel,path,'CUSTOM'); files['wheel']=path
    for role,oi in open_info.items():
        objs_o=_opening_p3d(context,open_parts['open_'+role],np.array(oi['origin']),oi['sel'],mats,collection,oi['model'])
        path=os.path.join(out_dir,oi['model']+'.p3d'); host._export_p3d_objects(context.scene,objs_o,path,'CUSTOM'); files[role]=path
    light_faces=[face_mat[p.index] for p in me.polygons if names[p.index] in ('light_left','light_right')]
    light_slot=int(np.bincount(light_faces).argmax()) if light_faces else None
    bpy.data.meshes.remove(me)
    info={'light_slot':light_slot,'template':template,'found':found,'wheel_radius':ref['radius'],'wheel_width':ref['width'],'mirrored':mirrored,
          'engine':memory.get('dmgzone_engine',[[0,0.8,-1.2]])[0],'lights':bool(lights),'materials':len(mats),'openings':open_info,'roles':roles}
    log['lods']=len(visual)
    return files,info


def _opening_p3d(context,data,origin,sel,mats,collection,name,mass=20.0):
    """Door / hood / trunk as a model of its own (like the vanilla nivaDoors_Driver.p3d): coordinates relative to the proxy
    origin in the body, the part selection in every LOD, View Geometry for the open action, Geometry with mass for the
    item on the ground."""
    O=np.array(_bl(origin)); verts=np.asarray(data['verts'])-O; lods=[]
    # sheet metal from a model is often one sided (outer side only); an opened part is seen from inside: the back side as a
    # copy with flipped faces
    n=len(verts); verts=np.vstack((verts,verts))
    data=dict(data); data['faces']=list(data['faces'])+[[i+n for i in f][::-1] for f in data['faces']]
    if data.get('uvs') is not None: data['uvs']=list(data['uvs'])+[list(l)[::-1] for l in data['uvs']]
    data['mat']=list(data['mat'])+list(data['mat'])
    for res,ratio in ((0.0,1.0),):  # no decimation
        obj=_mesh_obj(f'{name}_LOD{res:g}',verts,data['faces'],collection,data['uvs'],mats,data['mat'])
        for g in (sel,'dmgzone_doors','camo'): _add_group(obj,g,range(len(obj.data.vertices)))
        _set_lod(obj,'RESOLUTION',res,[('lodnoshadow','1')]); lods.append(obj)
    lo=verts.min(0); hi=verts.max(0); thin=np.maximum(hi-lo,0.04); mid=(lo+hi)*0.5; lo=mid-thin*0.5; hi=mid+thin*0.5
    geo=_box_lod(f'{name}_GEO',collection,lo,hi,'GEOMETRY',1.0e13,[('autocenter','0')],mass=mass)
    view=_box_lod(f'{name}_VIEW',collection,lo,hi,'VIEW_GEOMETRY',6.0e15)
    fire=_box_lod(f'{name}_FIRE',collection,lo,hi,'FIRE_GEOMETRY',7.0e15,rvmat='dz\\data\\data\\penetration\\metalplate.rvmat')
    for o in (geo,view,fire): _add_group(o,sel,range(len(o.data.vertices)))
    _add_group(fire,'dmgzone_doors',range(len(fire.data.vertices)))
    p=lambda v:[float(v[0]),float(v[2]),float(v[1])]  # Blender -> P3D
    c=(lo+hi)*0.5; r=(hi-lo)*0.5
    mem=_memory_lod(f'{name}_MEM',collection,{'boundingbox_min':[p(lo)],'boundingbox_max':[p(hi)],'ce_center':[p(c)],'ce_radius':[p(r)],
                                                 'invview':[p(c+np.array((0.0,-1.0,0.0)))],sel:[p(c)]})
    return lods+[geo,view,fire,mem]


def _vehicle_lod(context,name,parts,mats,collection,ratio,proxies,zone_of):
    pieces=[]
    for part,data in parts.items():
        obj=_mesh_obj(f'{name}_{part}',data['verts'],data['faces'],collection,data['uvs'],mats,data['mat'])
        zones=data.get('zones') or zone_of.get(part,[])
        small=part!='body'
        # damage zones per face, as vertex groups
        for zone in sorted(set(zones)):
            ids={v for f,z in zip(obj.data.polygons,zones) if z==zone for v in f.vertices}
            _add_group(obj,zone,sorted(ids))
        _add_group(obj,'camo',range(len(obj.data.vertices)))
        if small: _add_group(obj,part,range(len(obj.data.vertices)))
        if part.startswith('light_'): _add_group(obj,'reflector_1_1' if part=='light_left' else 'reflector_2_1',range(len(obj.data.vertices)))
        pieces.append(obj)
    for path,item in proxies.items():
        pts=[_bl(p) for p in item['tri']]
        obj=_mesh_obj(f"{name}_proxy",[pts[0],pts[1],pts[2]],[[0,1,2]],collection)
        _add_group(obj,'proxy:'+path,range(3))
        for extra in item['names']: _add_group(obj,extra,range(3))
        pieces.append(obj)
    return _join(context,pieces,name)


def _memory_points(template,mapper,found,crew,name,P):
    """Every template point carried over to the car; wheels, steering wheel, lights, getting in and the hinges are
    measured on the model."""
    skip=('susp_','steer_hub','axis_doors','axis_seats','axis_speed','axis_rpm','axis_fuel','axis_temp','axis_drivewheel','proxy:','wheel_',
          'axis_wheel','axis_clock','axis_voltage','speed_','track_')
    # slot points of the vanilla parts (the action points of its doors and wheels): the new car has its own slots
    slots={str(d[1]).lower() for d in (template['vanilla'].get('doors') or {}).values()}
    mem={}
    for key,pts in template['memory'].items():
        k=key.lower()
        if any(k.startswith(s) for s in skip) or k in slots or k.startswith('niva'): continue
        if re.match(r'^\w+wheel_(\d_\d|spare_\d)$',k): continue  # nivawheel_1_1, civsedanwheel_spare_1, ...
        mem[k]=[mapper.point(p) for p in pts]
    W=found['wheels']
    for k in WHEELS:
        c=np.array(W[k]['centre']); half=0.1
        mem[f'wheel_{k}_axis']=[(c-np.array((half,0,0))).tolist(),(c+np.array((half,0,0))).tolist()]
        mem[f'wheel_{k}_damper_axis']=[c.tolist(),(c+np.array((0,1.0,0))).tolist()]
        if k.endswith('_1'): mem[f'wheel_{k}_steer_axis']=[(c+np.array((0,0.25,0))).tolist(),(c-np.array((0,0.25,0))).tolist()]
        side=1.0 if k[0]=='1' else -1.0
        mem[f'wheel_{k}_removing']=[[c[0]+side*0.3,0.28,c[2]]]
        mem[f'{name}_wheel_{k}'.lower()]=[[c[0]+side*0.25,c[1],c[2]]]
    s=found['steering']
    if s:
        c=np.array(s['centre']); n=np.array(s['normal'])
        if n[2]>0: n=-n
        mem['drivewheel_axis']=[c.tolist(),(c+n*0.065).tolist()]
    L=found['lights']
    if L:
        for side,key in (('light_left','left_centre'),('light_right','right_centre')):
            c=np.array(L[key]); p=c+np.array((0,0,-0.03))
            mem[side]=[p.tolist()]; mem[side+'_dir']=[(p+np.array((0,-0.03,-0.23))).tolist()]
            mem['dmgzone_lights_'+('1_1' if side=='light_left' else '2_1')]=[c.tolist()]
    half=float(np.abs(P[:,0]).max())
    for role,key in (('driver','pos_driver'),('codriver','pos_codriver')):
        o=crew[role]; side=1.0 if role=='driver' else -1.0
        mem[key]=[[side*(half+0.3),0.15,o[2]-0.17]]; mem[key+'_dir']=[[side*(half-0.05),0.15,o[2]-0.17]]
        mem['seat_con_'+('1_1' if role=='driver' else '2_1')]=[[side*(half+0.1),o[1]+0.2,o[2]]]
        mem['seat_'+role]=[[o[0],o[1]-0.05,o[2]-0.15]]; mem['seatback_'+role]=[[o[0],o[1]+0.3,o[2]+0.15]]
    return mem


def _wheel_p3d(context,me,P,faces,centre,ref,mats,collection,name):
    """The wheel in the proxy frame: centre at the origin, axis x, outer side on -x (vanilla nivaWheel)."""
    ids=sorted({v for f in faces for v in me.polygons[f].vertices}); remap={v:i for i,v in enumerate(ids)}
    local=P[ids]-centre; uv=me.uv_layers.active
    # the wheel axis exactly on x: a slightly tilted wheel in the model (camber, toe) would wobble when turning
    a=np.array(ref.get('axis',(1.0,0,0)),float); a/=np.linalg.norm(a); s=-1.0 if a[0]<0 else 1.0; a=a*s
    k=np.cross(a,(1.0,0,0)); sn=np.linalg.norm(k); cs=float(a[0])
    if sn>1e-6:
        k/=sn; K=np.array(((0,-k[2],k[1]),(k[2],0,-k[0]),(-k[1],k[0],0))); Rm=np.eye(3)+sn*K+(1-cs)*K@K
        local=local@Rm.T
    data={'verts':_np_bl(local),'faces':[[remap[v] for v in me.polygons[f].vertices] for f in faces],
          'uvs':[[tuple(uv.data[li].uv) for li in me.polygons[f].loop_indices] for f in faces] if uv else None,'mat':[me.polygons[f].material_index for f in faces]}
    lods=[]
    for resolution,ratio in WHEEL_LODS:
        obj=_lod_from_parts(context,f'{name}_wheel_LOD{resolution:g}',{'wheel':data},mats,collection)
        _set_lod(obj,'RESOLUTION',resolution-1.0,[('lodnoshadow','1')] if resolution==1.0 else []); lods.append(obj)
    r=ref['radius']; w=max(ref['width'],0.12)
    cyl=[{'points':_cylinder((0,0,0),r,w,12),'names':()}]
    lods.append(_pieces_lod(f'{name}_wheel_GEO',collection,cyl,'GEOMETRY',1.0e13,(('autocenter','0'),),mass_total=15.0))
    lods.append(_pieces_lod(f'{name}_wheel_VIEW',collection,cyl,'VIEW_GEOMETRY',6.0e15))
    lods.append(_pieces_lod(f'{name}_wheel_FIRE',collection,cyl,'FIRE_GEOMETRY',7.0e15,rvmat='dz\\data\\data\\penetration\\rubberplate.rvmat'))
    lo=local.min(0); hi=local.max(0); c=(lo+hi)*0.5; rr=(hi-lo)*0.5
    lods.append(_memory_lod(f'{name}_wheel_MEM',collection,{'boundingbox_min':[lo.tolist()],'boundingbox_max':[hi.tolist()],
                                                                'ce_center':[c.tolist()],'ce_radius':[rr.tolist()],'invview':[[-1.05,0.0,0.0]]}))
    return lods


# ---------------------------------------------------------------- texts
def model_cfg(name,info):
    bones=['drivewheel','',
           'wheel_1_1_damper','','wheel_1_1_steering','wheel_1_1_damper','wheel_1_1','wheel_1_1_steering',
           'wheel_2_1_damper','','wheel_2_1_steering','wheel_2_1_damper','wheel_2_1','wheel_2_1_steering',
           'wheel_1_2_damper','','wheel_1_2','wheel_1_2_damper',
           'wheel_2_2_damper','','wheel_2_2','wheel_2_2_damper',
           'crewdriver','','crewcodriver','']
    sections=['camo','drivewheel','light_left','light_right','light_brake_1_2','light_brake_2_2','light_reverse_1_2','light_reverse_2_2',
              'light_1_2','light_2_2','light_dashboard','reflector_1_1','reflector_2_1','dmgzone_chassis','dmgzone_front','dmgzone_back',
              'dmgzone_fender_1_1','dmgzone_fender_1_2','dmgzone_fender_2_1','dmgzone_fender_2_2']
    sus=info['template']['vanilla']['suspension']
    anims=[]
    for k,src in (('1_1','wheelfrontleft'),('2_1','wheelfrontright'),('1_2','wheelbackleft'),('2_2','wheelbackright')):
        anims.append(f'''\t\t\tclass wheel_{k}
\t\t\t{{
\t\t\t\ttype = "rotation";
\t\t\t\tsource = "{src}";
\t\t\t\tselection = "wheel_{k}";
\t\t\t\taxis = "wheel_{k}_axis";
\t\t\t\tminValue = 0;
\t\t\t\tmaxValue = 6.2831855;
\t\t\t\tangle0 = 0;
\t\t\t\tangle1 = -6.2831855;
\t\t\t}};''')
        s=sus['front' if k.endswith('_1') else 'rear']
        anims.append(f'''\t\t\tclass damper_{k}
\t\t\t{{
\t\t\t\ttype = "translation";
\t\t\t\tsource = "damper_{k}";
\t\t\t\tselection = "wheel_{k}_damper";
\t\t\t\taxis = "wheel_{k}_damper_axis";
\t\t\t\tminValue = 0;
\t\t\t\tmaxValue = 1;
\t\t\t\toffset0 = {-s["down"]:.4f};
\t\t\t\toffset1 = {s["up"]:.4f};
\t\t\t}};''')
    for k,src in (('1_1','turnfrontleft'),('2_1','turnfrontright')):
        anims.append(f'''\t\t\tclass steering_{k}
\t\t\t{{
\t\t\t\ttype = "rotation";
\t\t\t\tsource = "{src}";
\t\t\t\tselection = "wheel_{k}_steering";
\t\t\t\taxis = "wheel_{k}_steer_axis";
\t\t\t\tminValue = -1.5707964;
\t\t\t\tmaxValue = 1.5707964;
\t\t\t\tangle0 = 1.5707964;
\t\t\t\tangle1 = -1.5707964;
\t\t\t}};''')
    if info['found']['steering']:
        anims.append('''\t\t\tclass DrivingWheel
\t\t\t{
\t\t\t\ttype = "rotation";
\t\t\t\tsource = "steeringwheel";
\t\t\t\tselection = "drivewheel";
\t\t\t\taxis = "drivewheel_axis";
\t\t\t\tminValue = -1;
\t\t\t\tmaxValue = 1;
\t\t\t\tangle0 = 3.1415927;
\t\t\t\tangle1 = -3.1415927;
\t\t\t};''')
    # doors, hood, trunk: a bone on the proxy, rotation around the hinge; the animation sources are vanilla
    # (DoorsDriver ... in AnimationSources)
    sources={'driver':'doorsdriver','codriver':'doorscodriver','cargo1':'doorscargo1','cargo2':'doorscargo2','hood':'doorshood','trunk':'doorstrunk'}
    for role in info.get('roles',[]):
        if 'crew'+role not in bones: bones+=['crew'+role,'']
    openings=info.get('openings',{})
    for role,oi in openings.items():
        bones+=[oi['sel'],'']
        anims.append(f'''\t\t\tclass Doors_{role}
\t\t\t{{
\t\t\t\ttype = "rotation";
\t\t\t\tsource = "{sources[role]}";
\t\t\t\tselection = "{oi['sel']}";
\t\t\t\taxis = "{oi['sel']}_axis";
\t\t\t\tminValue = 0;
\t\t\t\tmaxValue = 1;
\t\t\t\tangle0 = 0;
\t\t\t\tangle1 = {oi['angle']:.7f};
\t\t\t}};''')
    door_models=''.join(f'''\tclass {oi['model']}: Default
\t{{
\t\tSkeletonName = "{name}_CarDoors";
\t\tSections[] = {{"{oi['sel']}", "dmgzone_doors", "camo"}};
\t}};
''' for oi in openings.values())
    b=',\n\t\t\t'.join(f'"{bones[i]}", "{bones[i+1]}"' for i in range(0,len(bones),2)); s=',\n\t\t\t'.join(f'"{x}"' for x in sections)
    a='\n'.join(anims)
    return f'''class CfgSkeletons
{{
\tclass {name}_skeleton
\t{{
\t\tIsDiscrete = 1;
\t\tSkeletonInherit = "";
\t\tSkeletonBones[] =
\t\t{{
\t\t\t{b}
\t\t}};
\t}};
\tclass {name}_CarDoors
\t{{
\t\tIsDiscrete = 1;
\t\tSkeletonInherit = "";
\t\tSkeletonBones[] = {{"doors", ""}};
\t}};
}};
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
\t\tSkeletonName = "{name}_skeleton";
\t\tSections[] =
\t\t{{
\t\t\t{s}
\t\t}};
\t\tclass Animations
\t\t{{
{a}
\t\t}};
\t}};
\tclass {name}_wheel: Default
\t{{
\t\tSections[] = {{"camo"}};
\t}};
{door_models}}};
'''


def _slots(name):
    return {k:f'{name}_Wheel_{k}' for k in WHEELS}


def config_cpp(name,display,info,game_prefix,slots,light_slot=None,description=''):
    t=info['template']; van=t['vanilla']; base=t['class']; slot=_slots(name)
    q=lambda xs:', '.join(f'"{x}"' for x in xs)
    rv=[r for _t,r in slots]; body=rv[0]
    lamp=rv[light_slot] if light_slot is not None and light_slot<len(rv) else body
    lamp_on=lamp.replace('.rvmat','_on.rvmat')
    hidden=['light_left','light_right','light_brake_1_2','light_brake_2_2','light_reverse_1_2','light_reverse_2_2','light_1_2','light_2_2','light_dashboard']
    radius=info['wheel_radius']*van['wheel_cfg']['radius']/t['wheel_visual']['radius']
    by_damage=f'0, {radius:.3f}, 0.3, {radius*0.83:.3f}, 0.9998, {radius*0.69:.3f}, 0.9999, {radius*0.55:.3f}'
    zones=[('Front','dmgZone_front',1200,'{"Fender_1_1", "Fender_2_1", "Engine"}','{0.1, 0.1, 0.15}',f'{{"CarRadiator", "{slot["1_1"]}", "{slot["2_1"]}"}}','{0.25, 0.1, 0.1}'),
           ('Back','dmgZone_back',1500,'{"Fender_1_2", "Fender_2_2", "FuelTank"}','{0.15, 0.15, 0.1}',f'{{"{slot["1_2"]}", "{slot["2_2"]}"}}','{0.1, 0.1}'),
           ('Fender_1_1','dmgZone_fender_1_1',1200,'{"Front", "Reflector_1_1", "Engine"}','{0.1, 0.05, 0.08}',f'{{"{slot["1_1"]}"}}','{0.1}'),
           ('Fender_2_1','dmgZone_fender_2_1',1200,'{"Front", "Reflector_2_1", "Engine"}','{0.1, 0.05, 0.08}',f'{{"{slot["2_1"]}"}}','{0.1}'),
           ('Fender_1_2','dmgZone_fender_1_2',1200,'{"Back", "FuelTank"}','{0.15, 0.2}',f'{{"{slot["1_2"]}"}}','{0.1}'),
           ('Fender_2_2','dmgZone_fender_2_2',1200,'{"Back", "FuelTank"}','{0.15, 0.2}',f'{{"{slot["2_2"]}"}}','{0.1}')]
    mats=', '.join(f'"{r}"' for r in rv); dam=', '.join(f'"{r.replace(".rvmat","_damage.rvmat")}"' for r in rv); des=', '.join(f'"{r.replace(".rvmat","_destruct.rvmat")}"' for r in rv)
    levels=f'{{{{1.0, {{{mats}}}}}, {{0.7, {{{mats}}}}}, {{0.5, {{{dam}}}}}, {{0.3, {{{dam}}}}}, {{0.0, {{{des}}}}}}}'
    zone_txt=''
    for zname,comp,hp,tz,tc,inv,invc in zones:
        zone_txt+=f'''
\t\t\t\tclass {zname}
\t\t\t\t{{
\t\t\t\t\tdisplayName = "$STR_CfgVehicleDmg_{'Bumper0' if zname in ('Front','Back') else 'Fender0'}";
\t\t\t\t\tfatalInjuryCoef = -1;
\t\t\t\t\tmemoryPoints[] = {{"{comp}"}};
\t\t\t\t\tcomponentNames[] = {{"{comp}"}};
\t\t\t\t\tclass Health
\t\t\t\t\t{{
\t\t\t\t\t\thitpoints = {hp};
\t\t\t\t\t\ttransferToGlobalCoef = 0;
\t\t\t\t\t\tRefTexsMats[] = {{{mats}}};
\t\t\t\t\t\thealthLevels[] = {levels};
\t\t\t\t\t}};
\t\t\t\t\ttransferToZonesNames[] = {tz};
\t\t\t\t\ttransferToZonesCoefs[] = {tc};
\t\t\t\t\tinventorySlots[] = {inv};
\t\t\t\t\tinventorySlotsCoefs[] = {invc};
\t\t\t\t}};'''
    sim=_sim_text(info,slot)
    # engine parts and reflectors of the template (a diesel takes a GlowPlug instead of the SparkPlug)
    engine_parts=[p for p in van.get('attachments') or ("CarBattery","Reflector_1_1","Reflector_2_1","CarRadiator","SparkPlug")]
    plug='GlowPlug' if 'GlowPlug' in engine_parts else 'SparkPlug'
    engine_slots=[p for p in ('CarBattery',plug) if p in engine_parts]
    # doors, hood, trunk: the vanilla part classes of the template with a model of their own, proxies into the slots,
    # slots on the car
    op=info.get('openings',{}); bs=chr(92)
    labels={'driver':'driver door','codriver':'codriver door','cargo1':'rear left door','cargo2':'rear right door','hood':'hood','trunk':'trunk'}
    made='made with DayZ Object Builder'
    door_proxies=''.join(f'\tclass Proxy{oi["model"]}: ProxyVehiclePart\n\t{{\n\t\tmodel = "{bs}{game_prefix}{bs}{oi["model"]}.p3d";\n\t\tinventorySlot[] = {{"{oi["slot"]}"}};\n\t}};\n' for oi in op.values())
    door_classes=''.join(f'''\tclass {oi["vanilla"]};
\tclass {oi["class"]}: {oi["vanilla"]}
\t{{
\t\tscope = 2;
\t\tdisplayName = "{display} - {labels[role]}";
\t\tdescriptionShort = "{labels[role].capitalize()} of the {display}, {made}.";
\t\tmodel = "{bs}{game_prefix}{bs}{oi["model"]}.p3d";
\t\tinventorySlot[] = {{"{oi["slot"]}"}};
\t\thiddenSelections[] = {{}};
\t\thiddenSelectionsTextures[] = {{}};
\t\thiddenSelectionsMaterials[] = {{}};
\t}};
''' for role,oi in op.items())
    door_slots=''.join(f', "{oi["slot"]}"' for oi in op.values())
    # back seats of the template (Olga): Cargo1 behind the driver, Cargo2 behind the codriver, as the vanilla Crew
    cargo_crew=''.join(f'''\t\t\tclass {r.capitalize()}
\t\t\t{{
\t\t\t\tactionSel = "seat_{r}";
\t\t\t\tproxyPos = "crew{r.capitalize()}";
\t\t\t\tgetInPos = "pos_{r}";
\t\t\t\tgetInDir = "pos_{r}_dir";
\t\t\t}};
''' for r in info.get('roles',[]) if r.startswith('cargo'))
    door_units=''.join(f', "{oi["class"]}"' for oi in op.values())
    return f'''class CfgPatches
{{
\tclass {name}
\t{{
\t\tunits[] = {{"{name}", "{name}_Wheel", "{name}_Wheel_Ruined"{door_units}}};
\t\tweapons[] = {{}};
\t\trequiredVersion = 0.1;
\t\trequiredAddons[] = {{{q(van['required'])}}};
\t}};
}};
class CfgMods
{{
\tclass {name}
\t{{
\t\tdir = "{game_prefix.split(chr(92))[0]}";
\t\tname = "{display}";
\t\ttype = "mod";
\t\tdependencies[] = {{"World"}};
\t\tclass defs
\t\t{{
\t\t\tclass worldScriptModule
\t\t\t{{
\t\t\t\tvalue = "";
\t\t\t\tfiles[] = {{"{game_prefix.replace(chr(92),'/')}/scripts/4_World"}};
\t\t\t}};
\t\t}};
\t}};
}};
class CfgSlots
{{
''' + ''.join(f'''\tclass Slot_{slot[k]}
\t{{
\t\tname = "{slot[k]}";
\t\tdisplayName = "{display} - wheel {k}";
\t\tselection = "wheel_{k}";
\t\tghostIcon = "set:dayz_inventory image:wheel";
\t}};
''' for k in WHEELS) + f'''}};
class CfgNonAIVehicles
{{
\tclass ProxyVehiclePart;
\tclass Proxy{name}_wheel: ProxyVehiclePart
\t{{
\t\tmodel = "\\{game_prefix}\\{name}_wheel.p3d";
\t\tinventorySlot[] = {{{q(slot[k] for k in WHEELS)}}};
\t}};
{door_proxies}}};
class CfgVehicles
{{
{door_classes}
\tclass {van['wheel_class']};
\tclass {name}_Wheel: {van['wheel_class']}
\t{{
\t\tscope = 2;
\t\tdisplayName = "{display} - wheel";
\t\tdescriptionShort = "Wheel of the {display}, {made}.";
\t\tmodel = "\\{game_prefix}\\{name}_wheel.p3d";
\t\tinventorySlot[] = {{{q(slot[k] for k in WHEELS)}}};
\t\tradius = {radius:.3f};
\t\twidth = {max(info["wheel_width"]*0.85,0.12):.3f};
\t\tradiusByDamage[] = {{{by_damage}}};
\t}};
\tclass {van['wheel_ruined']};
\tclass {name}_Wheel_Ruined: {van['wheel_ruined']}
\t{{
\t\tscope = 2;
\t\tdisplayName = "{display} - ruined wheel";
\t\tmodel = "\\{game_prefix}\\{name}_wheel.p3d";
\t\tinventorySlot[] = {{{q(slot[k] for k in WHEELS)}}};
\t\tradius = {radius*0.55:.3f};
\t\twidth = {max(info["wheel_width"]*0.85,0.12):.3f};
\t}};
\tclass {base};
\tclass {name}: {base}
\t{{
\t\tscope = 2;
\t\tdisplayName = "{display}";
\t\tdescriptionShort = "{description or f'{display}, {made} on the vanilla {base}.'}";
\t\tmodel = "\\{game_prefix}\\{name}.p3d";
\t\tattachments[] = {{{q(engine_parts)}, {q(slot[k] for k in WHEELS)}{door_slots}}};
\t\thiddenSelections[] = {{{q(hidden)}}};
\t\thiddenSelectionsTextures[] = {{{q([''] * len(hidden))}}};
\t\thiddenSelectionsMaterials[] = {{{q([lamp, lamp] + [body] * 7)}}};
\t\tfrontReflectorMatOn = "{lamp_on}";
\t\tfrontReflectorMatOff = "{lamp}";
\t\tbrakeReflectorMatOn = "{body}";
\t\tbrakeReflectorMatOff = "{body}";
\t\tReverseReflectorMatOn = "{body}";
\t\tReverseReflectorMatOff = "{body}";
\t\tTailReflectorMatOn = "{body}";
\t\tTailReflectorMatOff = "{body}";
\t\tdashboardMatOn = "{body}";
\t\tdashboardMatOff = "{body}";
\t\tclass Crew
\t\t{{
\t\t\tclass Driver
\t\t\t{{
\t\t\t\tactionSel = "seat_driver";
\t\t\t\tproxyPos = "crewDriver";
\t\t\t\tgetInPos = "pos_driver";
\t\t\t\tgetInDir = "pos_driver_dir";
\t\t\t\tisDriver = 1;
\t\t\t}};
\t\t\tclass CoDriver
\t\t\t{{
\t\t\t\tactionSel = "seat_coDriver";
\t\t\t\tproxyPos = "crewCoDriver";
\t\t\t\tgetInPos = "pos_coDriver";
\t\t\t\tgetInDir = "pos_coDriver_dir";
\t\t\t}};
{cargo_crew}\t\t}};
{sim}
\t\tclass DamageSystem
\t\t{{
\t\t\tclass GlobalHealth
\t\t\t{{
\t\t\t\tclass Health
\t\t\t\t{{
\t\t\t\t\thitpoints = 1000;
\t\t\t\t\thealthLevels[] = {{{{1.0, {{}}}}, {{0.7, {{}}}}, {{0.5, {{}}}}, {{0.3, {{}}}}, {{0.0, {{}}}}}};
\t\t\t\t}};
\t\t\t}};
\t\t\tclass DamageZones
\t\t\t{{
\t\t\t\tclass Chassis
\t\t\t\t{{
\t\t\t\t\tdisplayName = "$STR_CfgVehicleDmg_Chassis0";
\t\t\t\t\tfatalInjuryCoef = -1;
\t\t\t\t\tcomponentNames[] = {{"dmgZone_chassis"}};
\t\t\t\t\tclass Health
\t\t\t\t\t{{
\t\t\t\t\t\thitpoints = 3000;
\t\t\t\t\t\ttransferToGlobalCoef = 0;
\t\t\t\t\t\thealthLevels[] = {{{{1.0, {{}}}}, {{0.7, {{}}}}, {{0.5, {{}}}}, {{0.3, {{}}}}, {{0.0, {{}}}}}};
\t\t\t\t\t}};
\t\t\t\t\tinventorySlots[] = {{}};
\t\t\t\t}};{zone_txt}
\t\t\t\tclass Reflector_1_1
\t\t\t\t{{
\t\t\t\t\tdisplayName = "$STR_CfgVehicleDmg_Reflector0";
\t\t\t\t\tfatalInjuryCoef = -1;
\t\t\t\t\tcomponentNames[] = {{"dmgZone_lights_1_1"}};
\t\t\t\t\tmemoryPoints[] = {{"dmgZone_lights_1_1"}};
\t\t\t\t\tclass Health
\t\t\t\t\t{{
\t\t\t\t\t\thitpoints = 10;
\t\t\t\t\t\ttransferToGlobalCoef = 0;
\t\t\t\t\t\thealthLevels[] = {{{{1.0, {{}}}}, {{0.7, {{}}}}, {{0.5, {{}}}}, {{0.3, {{}}}}, {{0.0, {{}}}}}};
\t\t\t\t\t}};
\t\t\t\t\ttransferToZonesNames[] = {{"Front", "Fender_1_1"}};
\t\t\t\t\ttransferToZonesCoefs[] = {{1.0, 1.0}};
\t\t\t\t\tinventorySlots[] = {{"Reflector_1_1"}};
\t\t\t\t\tinventorySlotsCoefs[] = {{1.0}};
\t\t\t\t}};
\t\t\t\tclass Reflector_2_1: Reflector_1_1
\t\t\t\t{{
\t\t\t\t\tmemoryPoints[] = {{"dmgZone_lights_2_1"}};
\t\t\t\t\tcomponentNames[] = {{"dmgZone_lights_2_1"}};
\t\t\t\t\ttransferToZonesNames[] = {{"Front", "Fender_2_1"}};
\t\t\t\t\tinventorySlots[] = {{"Reflector_2_1"}};
\t\t\t\t}};
\t\t\t\tclass Engine
\t\t\t\t{{
\t\t\t\t\tdisplayName = "$STR_CfgVehicleDmg_Engine0";
\t\t\t\t\tfatalInjuryCoef = 0.001;
\t\t\t\t\tmemoryPoints[] = {{"dmgZone_engine"}};
\t\t\t\t\tcomponentNames[] = {{"dmgZone_engine"}};
\t\t\t\t\tclass Health
\t\t\t\t\t{{
\t\t\t\t\t\thitpoints = 1000;
\t\t\t\t\t\ttransferToGlobalCoef = 1;
\t\t\t\t\t\thealthLevels[] = {{{{1.0, {{}}}}, {{0.7, {{}}}}, {{0.5, {{}}}}, {{0.3, {{}}}}, {{0.0, {{}}}}}};
\t\t\t\t\t}};
\t\t\t\t\tinventorySlots[] = {{{q(engine_slots)}}};
\t\t\t\t\tinventorySlotsCoefs[] = {{{', '.join(('0.1','0.05')[:len(engine_slots)])}}};
\t\t\t\t}};
\t\t\t\tclass FuelTank
\t\t\t\t{{
\t\t\t\t\tdisplayName = "$STR_CfgVehicleDmg_FuelTank0";
\t\t\t\t\tfatalInjuryCoef = -1;
\t\t\t\t\tcomponentNames[] = {{"dmgZone_fuelTank"}};
\t\t\t\t\tclass Health
\t\t\t\t\t{{
\t\t\t\t\t\thitpoints = 500;
\t\t\t\t\t\ttransferToGlobalCoef = 0;
\t\t\t\t\t\thealthLevels[] = {{{{1.0, {{}}}}, {{0.7, {{}}}}, {{0.5, {{}}}}, {{0.3, {{}}}}, {{0.0, {{}}}}}};
\t\t\t\t\t}};
\t\t\t\t\tinventorySlots[] = {{}};
\t\t\t\t\tinventorySlotsCoefs[] = {{}};
\t\t\t\t}};
\t\t\t}};
\t\t}};
\t\tclass GUIInventoryAttachmentsProps
\t\t{{
\t\t\tclass Engine
\t\t\t{{
\t\t\t\tname = "$STR_attachment_Engine0";
\t\t\t\tdescription = "";
\t\t\t\ticon = "set:dayz_inventory image:cat_vehicle_engine";
\t\t\t\tattachmentSlots[] = {{{q(p for p in ('CarBattery','CarRadiator',plug) if p in engine_parts)}}};
\t\t\t}};
\t\t\tclass Body
\t\t\t{{
\t\t\t\tname = "$STR_attachment_Body0";
\t\t\t\tdescription = "";
\t\t\t\ticon = "set:dayz_inventory image:cat_vehicle_body";
\t\t\t\tattachmentSlots[] = {{"Reflector_1_1", "Reflector_2_1"}};
\t\t\t}};
\t\t\tclass Chassis
\t\t\t{{
\t\t\t\tname = "$STR_attachment_Chassis0";
\t\t\t\tdescription = "";
\t\t\t\ticon = "set:dayz_inventory image:cat_vehicle_chassis";
\t\t\t\tattachmentSlots[] = {{{q(slot[k] for k in WHEELS)}}};
\t\t\t}};
\t\t}};
\t}};
}};
'''


def _sim_text(info,slot):
    """Driving, animation sources and cargo of the template as full text (own wheel slots); binarize does not know the
    vanilla classes."""
    import copy
    cfg=copy.deepcopy(info['template']['config'])
    axles=cfg['SimulationModule']['classes']['Axles']['classes']
    for axle,suffix in (('Front','1'),('Rear','2')):
        wheels=axles[axle]['classes']['Wheels']['classes']
        for side,first in (('Left','1'),('Right','2')):
            k=f'{first}_{suffix}'; w=wheels[side]['values']; w['inventorySlot']=slot[k]; w['animDamper']=f'damper_{k}'; w['wheelHub']=f'wheel_{k}_damper_land'
    lines=[]
    for key in ('SimulationModule','AnimationSources','Cargo'):
        if key in cfg: lines+=VT.to_cpp(key,cfg[key],2)
    vals=info['template'].get('config_values',{})
    return chr(10).join([chr(9)*2+f'{k} = {v};' for k,v in vals.items()]+lines)


def _door_script(op,roles=('driver','codriver')):
    """Script parts by which doors / hood / trunk the model has and how many seats (logic as the vanilla Niva / Olga).
    A seat without doors of its own (a coupe with back seats) uses the front door on its side."""
    src={'driver':'DoorsDriver','codriver':'DoorsCoDriver','cargo1':'DoorsCargo1','cargo2':'DoorsCargo2','hood':'DoorsHood','trunk':'DoorsTrunk'}
    T='\t'
    cases=''.join(f'{T*3}case "{oi["slot"]}":\n{T*4}return TranslateAnimationPhaseToCarDoorState("{src[r]}");\n' for r,oi in op.items())
    sel_cases=''.join(f'{T*3}case "{oi["sel"]}":\n{T*4}return "{src[r]}";\n' for r,oi in op.items())
    side_front={'driver':'driver','cargo1':'driver','codriver':'codriver','cargo2':'codriver'}
    door_of={r:(r if r in op else side_front[r] if side_front[r] in op else None) for r in roles}
    def through(i,role):
        d=door_of[role]
        if d: return f'{T*3}case {i}:\n{T*4}return GetCarDoorsState("{op[d]["slot"]}") != CarDoorState.DOORS_CLOSED;\n'
        return f'{T*3}case {i}:\n{T*4}return true;\n'
    reach=''.join(f'{T*2}if (pCurrentSeat == {i})\n{T*3}return pDoorsSelection == "{src[door_of[r]]}";\n' for i,r in enumerate(roles) if door_of[r])
    seat_from_door=''.join(f'{T*2}if (pDoorSelection == "{src[r]}")\n{T*3}return {i};\n' for i,r in enumerate(roles) if r in op)
    seat_sel=''.join(f'{T*3}case {i}:\n{T*4}return "{op[door_of[r]]["sel"]}";\n' for i,r in enumerate(roles) if door_of[r])
    seat_slot=''.join(f'{T*3}case {i}:\n{T*4}return "{op[door_of[r]]["slot"]}";\n' for i,r in enumerate(roles) if door_of[r])
    logic=f'''\t// getting in: the door must be open or missing (as vanilla)
\toverride bool CrewCanGetThrough(int posIdx)
\t{{
\t\tswitch (posIdx)
\t\t{{
{''.join(through(i,r) for i,r in enumerate(roles))}\t\t}}
\t\treturn false;
\t}}

\toverride bool CanReachDoorsFromSeat(string pDoorsSelection, int pCurrentSeat)
\t{{
{reach}\t\treturn false;
\t}}
'''
    if op:
        logic+=f'''
\toverride int GetCarDoorsState(string slotType)
\t{{
\t\tCarDoor carDoor;
\t\tClass.CastTo(carDoor, FindAttachmentBySlotName(slotType));
\t\tif (!carDoor)
\t\t\treturn CarDoorState.DOORS_MISSING;
\t\tswitch (slotType)
\t\t{{
{cases}\t\t}}
\t\treturn CarDoorState.DOORS_MISSING;
\t}}

\toverride string GetAnimSourceFromSelection(string selection)
\t{{
\t\tswitch (selection)
\t\t{{
{sel_cases}\t\t}}
\t\treturn "";
\t}}

\toverride int GetSeatIndexFromDoor(string pDoorSelection)
\t{{
{seat_from_door}\t\treturn -1;
\t}}

\toverride string GetDoorSelectionNameFromSeatPos(int posIdx)
\t{{
\t\tswitch (posIdx)
\t\t{{
{seat_sel}\t\t}}
\t\treturn super.GetDoorSelectionNameFromSeatPos(posIdx);
\t}}

\toverride string GetDoorInvSlotNameFromSeatPos(int posIdx)
\t{{
\t\tswitch (posIdx)
\t\t{{
{seat_slot}\t\t}}
\t\treturn super.GetDoorInvSlotNameFromSeatPos(posIdx);
\t}}
'''
    if 'trunk' in op:
        logic+=f'''
\toverride bool CanDisplayCargo()
\t{{
\t\tif (!super.CanDisplayCargo())
\t\t\treturn false;
\t\treturn GetCarDoorsState("{op['trunk']['slot']}") != CarDoorState.DOORS_CLOSED;
\t}}
'''
    if 'hood' in op:
        logic+=f'''
\toverride bool CanDisplayAttachmentCategory(string category_name)
\t{{
\t\tif (!super.CanDisplayAttachmentCategory(category_name))
\t\t\treturn false;
\t\tcategory_name.ToLower();
\t\tif (category_name.Contains("engine") && GetCarDoorsState("{op['hood']['slot']}") == CarDoorState.DOORS_CLOSED)
\t\t\treturn false;
\t\treturn true;
\t}}
'''
    weights={'driver':0.5,'codriver':0.5,'cargo1':0.25,'cargo2':0.25,'trunk':0.3}
    sound=''.join(f'{T*3}if (GetCarDoorsState("{op[r]["slot"]}") == CarDoorState.DOORS_CLOSED)\n{T*4}value += {w};\n' for r,w in weights.items() if r in op)
    hood=f' || GetCarDoorsState("{op["hood"]["slot"]}") == CarDoorState.DOORS_CLOSED' if 'hood' in op else ''
    spawn=''.join(f'\n\t\tinventory.CreateInInventory("{oi["class"]}");' for oi in op.values())
    return logic,sound,hood,spawn


def script_c(name,info):
    """The car script: seats, battery, spark plug, radiator, lights and sounds of the template; doors, hood and trunk
    when the model has them."""
    van=info['template']['vanilla']; snd=van['sounds']; front,rear=van['lights']; short,long_=van['horn']
    e=info['engine']; engine=f'{-e[0]:.2f} {e[1]:.2f} {-e[2]:.2f}'  # the script has the front on +z
    plug='GlowPlug' if 'GlowPlug' in (van.get('attachments') or ()) else 'SparkPlug'
    sounds='\n'.join(f'\t\t{k} = "{v}";' for k,v in snd.items())
    wheels='\n'.join(f'\t\tinventory.CreateInInventory("{name}_Wheel");' for _k in WHEELS)
    roles=info.get('roles') or ['driver','codriver']
    door_logic,door_sound,hood_closed,door_spawn=_door_script(info.get('openings',{}),roles)
    wheels+=door_spawn
    seat_anim_map=van.get('seat_anim') or {'driver':'VEHICLESEAT_DRIVER','codriver':'VEHICLESEAT_CODRIVER'}
    T='\t'
    seat_anim=''.join(f'{T*3}case {i}:\n{T*4}return DayZPlayerConstants.{seat_anim_map.get(r,"VEHICLESEAT_PASSENGER_L")};\n' for i,r in enumerate(roles))
    crew_index=''.join(f'{T*3}case "seat_{r}":\n{T*3}case "seatback_{r}":\n{T*4}return {i};\n' for i,r in enumerate(roles))
    return f'''// Made with DayZ Object Builder on the vanilla {info['template']['class']}: crew, doors and hood as in vanilla, when the model has them.
class {name} extends CarScript
{{
\tprotected ref UniversalTemperatureSource m_UTSource;
\tprotected ref UniversalTemperatureSourceSettings m_UTSSettings;
\tprotected ref UniversalTemperatureSourceLambdaEngine m_UTSLEngine;

\tvoid {name}()
\t{{
{sounds}

\t\tm_LightsComponent.RegisterLight("Front", new VehicleLightData(new {front}()));
\t\tm_LightsComponent.RegisterLight("Rear", new VehicleLightData(new {rear}()));
\t\tm_HornComponent.RegisterSound(VehicleHornMode.SHORT, "{short}");
\t\tm_HornComponent.RegisterSound(VehicleHornMode.LONG, "{long_}");
\t\tSetEnginePos("{engine}");
\t}}

\toverride void EEInit()
\t{{
\t\tsuper.EEInit();
\t\tif (g_Game.IsServer() || !g_Game.IsMultiplayer())
\t\t{{
\t\t\tm_UTSSettings = new UniversalTemperatureSourceSettings();
\t\t\tm_UTSSettings.m_ManualUpdate = true;
\t\t\tm_UTSSettings.m_TemperatureItemCap = GameConstants.ITEM_TEMPERATURE_NEUTRAL_ZONE_MIDDLE;
\t\t\tm_UTSSettings.m_TemperatureCap = 0;
\t\t\tm_UTSSettings.m_RangeFull = 0.5;
\t\t\tm_UTSSettings.m_RangeMax = 2;
\t\t\tm_UTSLEngine = new UniversalTemperatureSourceLambdaEngine();
\t\t\tm_UTSource = new UniversalTemperatureSource(this, m_UTSSettings, m_UTSLEngine);
\t\t}}
\t}}

\toverride bool NeedElectricitySourceDevice()
\t{{
\t\treturn true;
\t}}

\toverride EntityAI GetElectricitySourceDevice()
\t{{
\t\tsuper.GetElectricitySourceDevice();
\t\treturn GetInventory().FindAttachment(CarBattery.SLOT_ID);
\t}}

\toverride string GetElectricitySourceDeviceType()
\t{{
\t\treturn "CarBattery";
\t}}

\toverride void OnEngineStart()
\t{{
\t\tsuper.OnEngineStart();
\t\tif ((g_Game.IsServer() || !g_Game.IsMultiplayer()) && m_UTSource)
\t\t\tm_UTSource.SetDefferedActive(true, 20.0);
\t}}

\toverride void OnEngineStop()
\t{{
\t\tsuper.OnEngineStop();
\t\tif ((g_Game.IsServer() || !g_Game.IsMultiplayer()) && m_UTSource)
\t\t\tm_UTSource.SetDefferedActive(false, 10.0);
\t}}

\toverride void EOnPostSimulate(IEntity other, float timeSlice)
\t{{
\t\tif ((g_Game.IsServer() || !g_Game.IsMultiplayer()) && m_UTSource && m_UTSource.IsActive())
\t\t\tm_UTSource.Update(m_UTSSettings, m_UTSLEngine);
\t}}

\toverride int GetAnimInstance()
\t{{
\t\treturn VehicleAnimInstances.{van['anim_instance']};
\t}}

\toverride float GetTransportCameraDistance()
\t{{
\t\treturn {van['camera']:.1f};
\t}}

\toverride int GetSeatAnimationType(int posIdx)
\t{{
\t\tswitch (posIdx)
\t\t{{
{seat_anim}\t\t}}
\t\treturn 0;
\t}}

\t// engine parts come off only with the engine off (and the hood open, when there is one)
\toverride bool CanReleaseAttachment(EntityAI attachment)
\t{{
\t\tif (!super.CanReleaseAttachment(attachment))
\t\t\treturn false;
\t\tif (EngineIsOn(){hood_closed})
\t\t{{
\t\t\tstring attType = attachment.GetType();
\t\t\tif (attType == "CarRadiator" || attType == "CarBattery" || attType == "{plug}")
\t\t\t\treturn false;
\t\t}}
\t\treturn true;
\t}}

{door_logic}
\toverride bool CanReachSeatFromSeat(int currentSeat, int nextSeat)
\t{{
\t\t// driver with codriver in front, cargo1 with cargo2 at the back (as vanilla)
\t\treturn (currentSeat == 0 && nextSeat == 1) || (currentSeat == 1 && nextSeat == 0) || (currentSeat == 2 && nextSeat == 3) || (currentSeat == 3 && nextSeat == 2);
\t}}

\toverride int GetCrewIndex(string selection)
\t{{
\t\tswitch (selection)
\t\t{{
{crew_index}\t\t}}
\t\treturn -1;
\t}}

\t// ambient sound: closed doors and trunk muffle it (full sound without doors)
\toverride float OnSound(CarSoundCtrl ctrl, float oldValue)
\t{{
\t\tif (ctrl == CarSoundCtrl.DOORS)
\t\t{{
\t\t\tfloat value = 0;
{door_sound}\t\t\treturn Math.Clamp(value, 0, 1);
\t\t}}
\t\treturn super.OnSound(ctrl, oldValue);
\t}}

\toverride bool IsVitalGlowPlug()
\t{{
\t\treturn {'true' if van['glow_plug'] else 'false'};
\t}}

\toverride void OnDebugSpawn()
\t{{
\t\tSpawnUniversalParts();
\t\tSpawnAdditionalItems();
\t\tFillUpCarFluids();
\t\tGameInventory inventory = GetInventory();
{wheels}
\t}}
}};
'''


def extra_rvmats(item_dir,slots,light_slot):
    """Damage and destruct (darker), lit lights (emission) next to the rvmats from write_materials."""
    data=os.path.join(item_dir,'data')
    for i,(_tex,rvmat) in enumerate(slots):
        src=os.path.join(data,os.path.basename(rvmat.replace('\\','/')))
        if not os.path.isfile(utils.long_path(src)): continue
        with utils.open_long(src,encoding='ascii',errors='replace') as handle: text=handle.read()
        for suffix,diffuse in (('_damage','0.75,0.72,0.7,1'),('_destruct','0.25,0.23,0.22,1')):
            # the texture writer already wrote damage materials as vanilla (generic_*_mc macro texture); this is a fallback
            if os.path.isfile(utils.long_path(src.replace('.rvmat',suffix+'.rvmat'))): continue
            t=re.sub(r'diffuse\[\]\s*=\s*\{[^}]*\};',f'diffuse[]={{{diffuse}}};',text); t=re.sub(r'ambient\[\]\s*=\s*\{[^}]*\};',f'ambient[]={{{diffuse}}};',t)
            with utils.open_long(src.replace('.rvmat',suffix+'.rvmat'),'w',encoding='ascii',newline='\n') as handle: handle.write(t)
        if i==light_slot or (light_slot is None and i==0):
            t=re.sub(r'emmisive\[\]\s*=\s*\{[^}]*\};','emmisive[]={6,6,5.5,1};',text)
            with utils.open_long(src.replace('.rvmat','_on.rvmat'),'w',encoding='ascii',newline='\n') as handle: handle.write(t)


def is_moto(template_name):
    from . import moto_templates as MT
    return template_name in MT.available()


def build(context,objs,template,item_dir,game_prefix,name,display,log,description=''):
    """The whole car package into item_dir: P3D (car, wheel, doors), data (textures, rvmats), config.cpp, model.cfg and
    scripts/4_World/<name>.c. A motorbike template goes to fit/moto_fit.py. Returns (files, info)."""
    if is_moto(template):
        from . import moto_fit as MF
        return MF.build(context,objs,template,item_dir,game_prefix,name,display,log,description)
    from . import vehicle_check
    vehicle_check.clear_preview()
    os.makedirs(utils.long_path(item_dir),exist_ok=True)
    objs=source_objects(objs)
    if not objs: raise RuntimeError('No usable car model (only empty, flat or helper objects)')
    folder=bpy.path.abspath(objs[0].get('dayz_source_folder','')) or ''
    holder=bpy.data.objects.new(name,bpy.data.meshes.new(name)); context.scene.collection.objects.link(holder)
    seen=[]
    for o in objs:
        for m in o.data.materials:
            if m and m not in seen:
                WF.attach_textures(m,[folder,os.path.join(folder,'textures')]); seen.append(m)
    # every material of every part, in the same order as WF.gather
    for o in objs:
        for m in (o.data.materials or [None]): holder.data.materials.append(m)
    try:
        # glass is recognised by the texture writer (transparent _ca colour and a glass rvmat, damage included)
        slots=host.write_materials(holder,item_dir,game_prefix,kind='vehicle')
    finally:
        mesh=holder.data; bpy.data.objects.remove(holder)
        if mesh.users==0: bpy.data.meshes.remove(mesh)
    files,info=build_vehicle(context,objs,template,name,item_dir,game_prefix,slots,log)
    extra_rvmats(item_dir,slots,info['light_slot'])
    with utils.open_long(os.path.join(item_dir,'config.cpp'),'w',encoding='utf-8',newline='\n') as h: h.write(config_cpp(name,display,info,game_prefix,slots,info['light_slot'],description))
    with utils.open_long(os.path.join(item_dir,'model.cfg'),'w',encoding='ascii',newline='\n') as h: h.write(model_cfg(name,info))
    scripts=os.path.join(item_dir,'scripts','4_World'); os.makedirs(utils.long_path(scripts),exist_ok=True)
    with utils.open_long(os.path.join(scripts,name+'.c'),'w',encoding='utf-8',newline='\n') as h: h.write(script_c(name,info))
    files['config']=os.path.join(item_dir,'config.cpp'); files['model_cfg']=os.path.join(item_dir,'model.cfg'); files['script']=os.path.join(scripts,name+'.c')
    return files,info


__all__=('build','build_vehicle','analyze_vehicle','model_cfg','config_cpp','script_c','extra_rvmats','source_objects','clean_mesh','is_moto')
