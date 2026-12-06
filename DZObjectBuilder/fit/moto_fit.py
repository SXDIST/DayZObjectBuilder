# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""A downloaded motorbike into DayZ 1.30, fitted to the vanilla Motorbike_01 / Motorbike_02: rider, steering, wheels,
dampers, LODs, config, script.

The rider is held by the vanilla animation (MOTO1 / MOTO2) relative to the crew proxy; hands and pelvis are fixed to it.
So the rider is not moved, the motorbike is: the fit finds the handlebar (grips) and the seat and computes the scale
and the proxy position that put the hands on the grips and the pelvis on the seat (automatic pose). The moving parts
get bones and animations as vanilla (automatic animations):
  drivewheel  - handlebar, fork, headlight, front mudguard and front wheel around the steering axis (source turnfront)
  damper_1    - front suspension along the fork axis (damperfront), the front wheel rides on it
  wheel_1/2   - wheel spin (wheelfront / wheelback); the wheels are separate parts on proxies as in vanilla
  damper_2    - rear swing arm around the pivot in front of the rear wheel (damperback)
Driving, engine, gearbox, sounds and lights are inherited from the vanilla class (the config SimulationModule is
written out in full, binarize does not know the vanilla classes).

The vanilla data (where the rider has hands and pelvis, damper axes and angles, the driving config, the rider clip)
comes from the vanilla library (fit/vanilla_vehicles.py, moto_templates.json) built from the user's own game data.

P3D coordinates: x = side, y up, z = front (-). Blender has (x, z, y)."""
import math
import os

import bpy
import numpy as np

from ..utilities import generic as utils
from . import host
from . import moto_templates as MT
from . import vehicle_fit as VF
from . import weapon_fit as WF

LOD_RATIOS=((1.0,1.0),(2.0,0.5),(3.0,0.25),(4.0,0.12))
SCALE_RANGE=(0.8,1.2)
LIGHT_WORDS=('light','lamp','headl','fara','svetl','reflector','lens','glass')


def _bl(p): return (float(p[0]),float(p[2]),float(p[1]))


def _np_bl(P): return np.stack((P[:,0],P[:,2],P[:,1]),axis=1)


def template_of(name):
    lib=MT.load_library()  # raises a readable LibraryMissing when the vanilla library is not built
    if name not in lib: raise RuntimeError(f'The motorbike template {name} is not in the vanilla library (Paths & Vanilla Library: build "Motorbike templates")')
    return lib[name]


def is_moto(name):
    return name in MT.available()


def _origin(tri):
    T=np.array(tri,float); return T[VF._right(T)]


# ---------------------------------------------------------------- finding the parts
def _units(P,log):
    ext=np.percentile(P,99.5,axis=0)-np.percentile(P,0.5,axis=0); m=float(ext.max()); scale=1.0
    # a motorbike is 1.2 to 4 m long
    if m>1500: scale=0.001
    elif m>25: scale=0.01
    elif m<0.8: scale=next((f for f in (10.0,100.0,1000.0,39.37) if 1.2<=m*f<=4.0),100.0)
    if scale!=1.0: log.setdefault('notes',[]).append(f'source units x{scale:g}')
    return P*scale


def find_wheels(P,label):
    """Two wheels: the largest round pieces at the ground, far apart along the length. Everything inside the tyre
    and within its width belongs to the wheel (rim, spokes, hub, disc); the fork and the swing arm reach outside and stay."""
    lo,hi,count=VF._stats(P,label); size=hi-lo; ground=float(P[:,1].min())
    cand=[]
    for c in range(len(count)):
        if count[c]<12: continue
        d=(size[c][1]+size[c][2])*0.5
        if not 0.25<d<1.4 or abs(size[c][1]-size[c][2])>0.12*d or size[c][0]>0.6*d: continue
        if lo[c][1]>ground+0.1*d: continue
        cand.append((d,c))
    cand.sort(reverse=True)
    if not cand: return None
    d0,a=cand[0]; za=(lo[a][2]+hi[a][2])*0.5
    other=next(((d,c) for d,c in cand[1:] if abs((lo[c][2]+hi[c][2])*0.5-za)>0.6*max(d,d0)),None)
    if other is None: return None
    out=[]
    for d,c in ((d0,a),other):
        fc,_fa,fr,dev=VF.wheel_fit(P[label==c]); box=(lo[c]+hi[c])*0.5
        if np.linalg.norm(fc-box)>0.12*d: fc=box
        R=max(float(fr),d*0.5); half=size[c][0]*0.5*1.15+0.01
        members=[]
        for k in range(len(count)):
            if lo[k][0]<fc[0]-half or hi[k][0]>fc[0]+half: continue
            if lo[k][1]<fc[1]-R*1.05 or hi[k][1]>fc[1]+R*1.05 or lo[k][2]<fc[2]-R*1.05 or hi[k][2]>fc[2]+R*1.05: continue
            Q=P[label==k]
            if np.hypot(Q[:,1]-fc[1],Q[:,2]-fc[2]).max()<=R*1.04: members.append(k)
        kept=_drop_chain(members,lo,hi,fc,R,P,label); chain=[k for k in members if k not in set(kept)]; members=kept
        out.append({'components':members,'chain':chain,'tyre':c,'centre':np.asarray(fc,float).tolist(),'radius':R,'width':float(size[c][0]),'roundness_mm':round(dev*1000,1)})
    return out


def _drop_chain(members,lo,hi,fc,R,P,label,gap=0.004,small=0.06):
    """A chain is made of small separate links; the ones inside the wheel would spin with it. A link that touches
    (through more small pieces) a small piece outside the wheel belongs to the chain, not to the wheel. The chain runs
    around the sprocket and does not go inwards: it does not spread into pieces closer to the axle than their
    neighbour (sprocket teeth)."""
    fc=np.asarray(fc,float); size=(hi-lo).max(axis=1)
    near=np.where((size<small)&np.all(hi>fc-R*1.6,axis=1)&np.all(lo<fc+R*1.6,axis=1))[0]
    if not len(near): return members
    r=np.hypot(P[:,1]-fc[1],P[:,2]-fc[2]); rmin=np.full(len(hi),np.inf); np.minimum.at(rmin,label,r)
    mem=set(members); idx=list(near); L=lo[near]-gap; H=hi[near]+gap; rn=rmin[near]
    # the chain continues out of the wheel (to the engine sprocket): start only from small pieces beyond the tyre,
    # not from the brake caliper
    ctr=(lo[near]+hi[near])*0.5; outside=np.hypot(ctr[:,1]-fc[1],ctr[:,2]-fc[2])>R*1.02
    out=np.array([k not in mem for k in idx],bool)&outside; stack=list(np.where(out)[0])
    while stack:
        i=stack.pop()
        touch=np.where(np.all(L<=hi[idx[i]],axis=1)&np.all(H>=lo[idx[i]],axis=1)&~out&(rn>=rn[i]-0.006))[0]
        out[touch]=True; stack.extend(touch.tolist())
    chain={idx[i] for i in np.where(out)[0]}&mem
    return [k for k in members if k not in chain]


def find_handlebar(P,label,lo,hi,count,wheels,skip):
    """Handlebar: the widest piece above the wheels (a tube across), with the grips, levers and mirrors around it."""
    top=max(w['centre'][1]+w['radius'] for w in wheels)
    best=None
    for c in range(len(count)):
        if c in skip or count[c]<8: continue
        wid=hi[c][0]-lo[c][0]
        if wid<0.3 or lo[c][1]<top*0.85 or (hi[c][1]-lo[c][1])>0.6*wid: continue
        if best is None or wid>best[0]: best=(wid,c)
    if best is None: return None
    c=best[1]; a=lo[c]-np.array((0.06,0.02,0.08)); b=hi[c]+np.array((0.06,0.25,0.08))
    group=[k for k in range(len(count)) if k not in skip and (lo[k]>=a).all() and (hi[k]<=b).all()]
    Q=P[np.isin(label,group)]; X=np.abs(Q[:,0]); edge=X.max()-0.08
    ends=[]
    for sign in (1.0,-1.0):
        S=Q[(Q[:,0]*sign>0)&(X>=edge)]
        if len(S): ends.append(np.array((abs(S[:,0]).mean(),S[:,1].mean(),S[:,2].mean())))
    if not ends: return None
    E=np.array(ends); grip=np.array((E[:,0].mean(),E[:,1].mean(),E[:,2].mean()))
    mid=Q[np.abs(Q[:,0])<0.1]; clamp=mid.mean(0) if len(mid) else np.array((0.0,grip[1],grip[2]))
    return {'bar':c,'components':group,'grip':grip.tolist(),'clamp':clamp.tolist(),'width':float(best[0])}


def orient(P,label,log,hints=None):
    """Metres, length along z, wheels on the ground and centred, front (the wheel at the handlebar) on -z."""
    P=_units(P,log)
    if np.ptp(P[:,0])>np.ptp(P[:,2])*1.05: P=np.stack((-P[:,2],P[:,1],P[:,0]),axis=1)
    wheels=find_wheels(P,label)
    if not wheels: raise RuntimeError('2 wheels not found. The wheels must be separate mesh pieces (the tyre not merged with the frame).')
    lo,hi,count=VF._stats(P,label); skip={c for w in wheels for c in w['components']}
    bar=find_handlebar(P,label,lo,hi,count,wheels,skip)
    za,zb=wheels[0]['centre'][2],wheels[1]['centre'][2]
    if bar:
        front_z=za if abs(za-bar['grip'][2])<abs(zb-bar['grip'][2]) else zb; how='handlebar'
    elif hints is not None and hints['front'].sum()>20:
        front_z=za if abs(np.median(P[hints['front'],2])-za)<abs(np.median(P[hints['front'],2])-zb) else zb; how='names'
    else:
        front_z=min(za,zb); how='guess'
    log['front_by']=how
    if front_z>min(za,zb):  # the front wheel is on +z: turn by 180 degrees around the vertical axis
        P=np.stack((-P[:,0],P[:,1],-P[:,2]),axis=1)
    wheels=find_wheels(P,label); wheels.sort(key=lambda w:w['centre'][2])  # the front one (smaller z) first
    xs=[w['centre'][0] for w in wheels]; zs=[w['centre'][2] for w in wheels]
    bottom=min(w['centre'][1]-w['radius'] for w in wheels)
    move=np.array((-(xs[0]+xs[1])*0.5,-bottom,-(zs[0]+zs[1])*0.5)); P=P+move
    log['pose']={'move':move.round(3).tolist()}
    return P


def detect(P,label,me=None):
    lo,hi,count=VF._stats(P,label)
    wheels=find_wheels(P,label); wheels.sort(key=lambda w:w['centre'][2])
    W={'1':wheels[0],'2':wheels[1]}
    skip={c for w in wheels for c in w['components']}
    bar=find_handlebar(P,label,lo,hi,count,wheels,skip)
    return {'wheels':W,'handlebar':bar,'lo':lo,'hi':hi,'count':count,'ground':float(P[:,1].min())}


def _seat_profile(P,mask):
    """Top of the body in the middle (|x| < 8 cm) along the length: z -> highest y."""
    B=P[mask&(np.abs(P[:,0])<0.08)]
    def top(z,half=0.04):
        S=B[np.abs(B[:,2]-z)<half]
        return float(S[:,1].max()) if len(S) else None
    return top


def fit_rider(P,found,body_mask,template,log):
    """Scale and position of the rider proxy: hands on the grips, pelvis on the seat (the vanilla animation is fixed
    to the proxy). Tries scales 0.8 to 1.2; the proxy position along the length comes from the grips, the height is a
    compromise of the grips and the seat."""
    bar=found['handlebar']
    if not bar: raise RuntimeError('Handlebar not found (a wide piece above the wheels). Without it the rider cannot be seated.')
    O_t=_origin(template['crew']['driver']['tri']); G=np.array(template['grip'])-np.array((0.0,O_t[1],O_t[2])); H=np.array(template['seat'])-O_t
    g=np.array(bar['grip']); top=_seat_profile(P,body_mask)
    best=None
    for s in np.arange(SCALE_RANGE[0],SCALE_RANGE[1]+1e-9,0.005):
        oz=s*g[2]-G[2]; oy_grip=s*g[1]-G[1]; zh=oz+H[2]
        y=top(zh/s)
        if y is None: continue
        oy_seat=s*y-H[1]
        err=(oy_grip-oy_seat)**2+0.25*(s*g[0]-G[0])**2+0.02*(s-1.0)**2
        if best is None or err<best[0]: best=(err,float(s),oy_grip,oy_seat,oz)
    if best is None: raise RuntimeError('No seat found behind the handlebar (where the rider has the pelvis).')
    _e,s,oy_grip,oy_seat,oz=best
    oy=0.6*oy_seat+0.4*oy_grip
    O=np.array((0.0,oy,oz))
    log['rider']={'scale':round(s,3),'hands_cm':round((oy-oy_grip)*100,1),'seat_cm':round((oy_seat-oy)*100,1),
                  'grip_width_cm':round((s*g[0]-G[0])*100,1),'origin':O.round(3).tolist()}
    return s,O


def steering_axis(found):
    """Steering axis: from the front wheel centre to the handlebar clamp (bikes with the steering head above the fork)."""
    A=np.array(found['wheels']['1']['centre']); B=np.array(found['handlebar']['clamp'])
    d=B-A; d[0]=0.0; d/=np.linalg.norm(d)
    n=np.array((0.0,d[2],-d[1]))  # perpendicular in the yz plane, pointing forward (-z)
    if n[2]>0: n=-n
    return A,d,n


def _rear_arm(P,label,lo,hi,count,W,role,steer,gap=0.004,small=0.06):
    """Parts that move up and down with the rear wheel: the whole chain (from the links taken out of the wheel along
    the small connected pieces), and pieces that reach the wheel axle (nuts, swing arm struts) unless they lead into
    the front half."""
    w=W['2']; fc=np.asarray(w['centre'],float); R=w['radius']; z_mid=0.5*(fc[2]+W['1']['centre'][2])
    size=(hi-lo).max(axis=1); free=np.array([c not in role and c not in steer for c in range(len(count))])
    smallc=np.where((size<small)&free)[0]; L=lo[smallc]-gap; H=hi[smallc]+gap
    hit=np.zeros(len(smallc),bool); stack=[]
    for k in w.get('chain',[]):
        t=np.where(np.all(L<=hi[k],axis=1)&np.all(H>=lo[k],axis=1)&~hit)[0]; hit[t]=True; stack+=t.tolist()
    while stack:
        i=stack.pop(); c=smallc[i]
        t=np.where(np.all(L<=hi[c],axis=1)&np.all(H>=lo[c],axis=1)&~hit)[0]; hit[t]=True; stack+=t.tolist()
    arm=set(w.get('chain',[]))|{int(smallc[i]) for i in np.where(hit)[0]}
    r=np.hypot(P[:,1]-fc[1],P[:,2]-fc[2]); rmin=np.full(len(count),np.inf); np.minimum.at(rmin,label,r)
    for c in np.where(free&(rmin<0.25*R))[0]:
        if lo[c][2]>z_mid and hi[c][1]<fc[1]+1.2*R and hi[c][2]<fc[2]+R: arm.add(int(c))
    return sorted(arm)


def split_parts(P,label,found,me):
    """Every mesh piece into a role: wheel 1/2, steering (drivewheel), front suspension (damper_1), lights, the rest (body)."""
    lo,hi,count=found['lo'],found['hi'],found['count']; W=found['wheels']; bar=found['handlebar']
    role={}
    for k,w in W.items():
        for c in w['components']: role[c]='wheel_'+k
    A,d,n=steering_axis(found); R1=W['1']['radius']
    steer=set(bar['components'])
    blo=lo[bar['bar']]-np.array((0.15,0.0,0.15)); bhi=hi[bar['bar']]+np.array((0.15,0.3,0.15))
    # around the front wheel: the mudguard and the lower fork wrap the wheel and reach behind the steering axis; the
    # frame goes on backwards from there
    wlo=np.array((-0.25,A[1]-0.6*R1,A[2]-R1-0.15)); whi=np.array((0.25,A[1]+R1+0.2,A[2]+R1+0.15))
    for c in range(len(count)):
        if c in role or c in steer: continue
        Q=P[label==c]; sd=(Q-A)@n
        if (lo[c]>=blo).all() and (hi[c]<=bhi).all(): steer.add(c); continue  # mirrors, gauges, levers at the handlebar
        if (lo[c]>=wlo).all() and (hi[c]<=whi).all() and hi[c][1]<=A[1]+R1+0.12 and lo[c][1]<=A[1]+0.3*R1: steer.add(c); continue
        if sd.mean()>-0.03 and sd.min()>-0.12 and hi[c][1]>A[1]-0.5*R1: steer.add(c)
    names=WF.face_names(me) if me is not None else None
    damper=set()
    for c in steer:
        if hi[c][1]<=A[1]+R1+0.15 and lo[c][1]<=A[1]+0.3*R1 and c not in bar['components']: damper.add(c)
    # headlight: a steering piece above the wheel, the most forward one, the size of a lamp; a material/object name wins
    comp_names={}
    if names:
        for p,t in zip(me.polygons,names): comp_names.setdefault(label[p.vertices[0]],t)
    def lamp_score(c):
        diag=float(np.linalg.norm(hi[c]-lo[c]))
        if not 0.05<diag<0.45 or lo[c][1]<A[1]+R1*0.8: return None
        bonus=-0.3 if any(w in comp_names.get(c,'') for w in LIGHT_WORDS) else 0.0
        return (lo[c][2]+hi[c][2])*0.5+bonus
    lamps=[(lamp_score(c),c) for c in steer-damper-set(bar['components'])]
    lamps=[x for x in lamps if x[0] is not None]
    front_light=[]
    if lamps:
        c=min(lamps)[1]; a=lo[c]-0.03; b=hi[c]+0.03
        front_light=[k for k in steer if (lo[k]>=a).all() and (hi[k]<=b).all()]
    # rear swing arm (damper_2): the wheel rises under load; the chain, the axle nuts and the struts holding the axle go with it
    W2=np.array(W['2']['centre']); R2=W['2']['radius']; rear=None
    for c in _rear_arm(P,label,lo,hi,count,W,role,steer): role[c]='damper_2'
    # tail light: a small piece behind the rear axle, above the wheel, the rearmost one
    for c in range(len(count)):
        if c in role or c in steer: continue
        diag=float(np.linalg.norm(hi[c]-lo[c])); cz=(lo[c][2]+hi[c][2])*0.5
        if 0.03<diag<0.3 and cz>W2[2]-0.05 and hi[c][1]>W2[1]+0.3*R2 and abs((lo[c][0]+hi[c][0])*0.5)<0.12:
            if rear is None or cz>rear[0]: rear=(cz,c)
    rear_light=[]
    if rear:
        c=rear[1]; a=lo[c]-0.03; b=hi[c]+0.03
        rear_light=[k for k in range(len(count)) if k not in role and k not in steer and (lo[k]>=a).all() and (hi[k]<=b).all()]
    for c in steer: role[c]='damper_1' if c in damper else 'drivewheel'
    for c in front_light: role[c]='lights_front'
    for c in rear_light: role[c]='lights_rear'
    return role,{'axis':(A,d,n),'front_light':front_light,'rear_light':rear_light,'steer':sorted(steer),'damper':sorted(damper)}


def _level_by_wheels(P,label,me,found,log):
    """Levels the model by the wheel axes: the wheels spin around an exactly horizontal x axis; when the source is
    tilted (even by 1 degree) the wheel would wobble when spinning. Turns the whole model so the mean wheel axis lies on x."""
    W=found.get('wheels')
    if not W: return P,found
    axes=[]
    for w in W.values():
        a=np.asarray(VF.wheel_fit(P[label==w['tyre']])[1],float); a/=np.linalg.norm(a)
        axes.append(a if a[0]>=0 else -a)
    a=np.mean(axes,0); a/=np.linalg.norm(a)
    tilt=math.degrees(math.acos(min(1.0,abs(float(a[0])))))
    log['wheel_tilt_deg']=round(tilt,2)
    if tilt<0.05: return P,found
    k=np.cross(a,(1.0,0.0,0.0)); sn=np.linalg.norm(k); k/=sn; cs=float(a[0])
    K=np.array(((0,-k[2],k[1]),(k[2],0,-k[0]),(-k[1],k[0],0))); R=np.eye(3)+sn*K+(1-cs)*K@K
    c=np.array((0.0,float(P[:,1].min()),0.0)); P=(P-c)@R.T+c; P[:,1]-=P[:,1].min()-c[1]
    return P,detect(P,label,me)


def analyze_moto(objects,template_name,log):
    """The common start of the check and the build: orientation, wheels, handlebar, seating the rider, part roles."""
    template=template_of(template_name)
    objs=VF.source_objects(objects)
    if not objs: raise RuntimeError('No usable motorbike model (only empty, flat or helper objects)')
    me=WF.gather(objs); VF.clean_mesh(me,log); V=np.array([v.co for v in me.vertices]); P=np.stack((V[:,0],V[:,2],V[:,1]),axis=1)
    label=VF._labels(me)
    P=orient(P,label,log,VF.name_hints(me,label))
    found=detect(P,label,me)
    P,found=_level_by_wheels(P,label,me,found,log)
    if not found['handlebar']: raise RuntimeError('Handlebar not found (a wide piece above the wheels).')
    wheel_c={c for w in found['wheels'].values() for c in w['components']}
    role0,_info0=split_parts(P,label,found,me)
    body_mask=np.array([role0.get(int(l),'body')=='body' for l in label])
    s,O=fit_rider(P,found,body_mask,template,log)
    if abs(s-1.0)>1e-6:
        P=P*s; found=detect(P,label,me)
    role,info=split_parts(P,label,found,me)
    W=found['wheels']
    log['found']={'wheels':{k:{'r':round(w['radius'],3),'w':round(w['width'],3),'c':np.round(w['centre'],3).tolist(),'parts':len(w['components']),'round_mm':w['roundness_mm']} for k,w in W.items()},
                  'handlebar':True,'steer_parts':len(info['steer']),'front_suspension_parts':len(info['damper']),
                  'front_light':bool(info['front_light']),'rear_light':bool(info['rear_light']),'wheelbase':round(W['2']['centre'][2]-W['1']['centre'][2],3)}
    return {'template':template,'me':me,'P':P,'label':label,'found':found,'role':role,'info':info,'scale':s,'origin':O,'wheel_comp':wheel_c}


# ---------------------------------------------------------------- build
def _drop_loose(obj):
    """Loose vertices without faces (left by decimating small pieces: chain links, bolts) count into the binarize limit."""
    import bmesh
    bm=bmesh.new(); bm.from_mesh(obj.data); loose=[v for v in bm.verts if not v.link_faces]
    if loose: bmesh.ops.delete(bm,geom=loose,context='VERTS'); bm.to_mesh(obj.data); obj.data.update()
    bm.free()


def _split_to_proxies(context,parts,mats,collection,groups_of,zone_of,proxies,name,game_prefix,log):
    """When the whole model does not fit into one LOD, the excess goes into models on proxies (fit/proxy_split.py):
    first the swing arm with the chain, the steering and the damper, the body last (only the main model has the
    hidden selections and the damage materials). Changes parts, zone_of and proxies in place; returns
    [(file name, [LOD objects])]."""
    from . import proxy_split as PS
    for k,data in parts.items(): data['zones']=list(zone_of.get(k,[]))
    def measure(part_dict):
        o=_moto_lod(context,'dzob_tmp',part_dict,mats,collection,1.0,{},groups_of,zone_of); n=WF.odol_vertices(o)
        me_=o.data; bpy.data.objects.remove(o)
        if me_.users==0: bpy.data.meshes.remove(me_)
        return n
    main,moved=PS.plan(parts,measure,[k for k in ('damper_2','drivewheel','damper_1','body') if k in parts],log)
    parts.clear(); parts.update(main)
    zone_of.clear(); zone_of.update({k:d.get('zones',[]) for k,d in main.items()})
    out=PS.make_models(moved,name,game_prefix,mats,collection,proxies,groups_of,VF._mesh_obj,VF._add_group,VF._set_lod)
    if out: print('DZOB motorbike parts on proxies:',', '.join(f for f,_o in out),'| main model',log.get('main_vertices'))
    return out


def _moto_lod(context,name,parts,mats,collection,ratio,proxies,groups_of,zone_of):
    pieces=[]
    for part,data in parts.items():
        obj=VF._mesh_obj(f'{name}_{part}',data['verts'],data['faces'],collection,data['uvs'],mats,data['mat'])
        zones=data.get('zones') or zone_of.get(part,[])
        for zone in sorted(set(zones)):
            ids={v for f,z in zip(obj.data.polygons,zones) if z==zone for v in f.vertices}
            VF._add_group(obj,zone,sorted(ids))
        for g in groups_of.get(part,()): VF._add_group(obj,g,range(len(obj.data.vertices)))
        VF._add_group(obj,'camo',range(len(obj.data.vertices)))
        # no decimation (DMT turned it off: the model keeps its full quality; ratio stays for the call signature)
        _drop_loose(obj)
        pieces.append(obj)
    for path,item in proxies.items():
        pts=[_bl(p) for p in item['tri']]
        obj=VF._mesh_obj(f"{name}_proxy",[pts[0],pts[1],pts[2]],[[0,1,2]],collection)
        VF._add_group(obj,'proxy:'+path,range(3))
        for extra in item['names']: VF._add_group(obj,extra,range(3))
        pieces.append(obj)
    return VF._join(context,pieces,name)


def _hull_piece(points,names=()):
    return {'points':np.asarray(points,float),'names':tuple(names)}


def build_moto(context,objects,template_name,name,out_dir,game_prefix,slots,log):
    """Writes <name>.p3d (the motorbike) and <name>_wheel_1/2.p3d (the wheels) into out_dir; returns the data for
    config, model.cfg and the script."""
    a=analyze_moto(objects,template_name,log)
    t=a['template']; me=a['me']; P=a['P']; label=a['label']; found=a['found']; role=a['role']; info=a['info']
    W=found['wheels']; O=a['origin']; s=a['scale']; A,d,n=info['axis']
    collection=bpy.data.collections.new(f'DayZ Motorbike - {name}'); context.scene.collection.children.link(collection)
    collection['dzob_moto_origin']=[float(x) for x in O]; collection['dzob_moto_template']=template_name
    collection['dzob_moto_wheels']={k:[float(x) for x in W[k]['centre']] for k in W}
    mats=[]
    for texture,rvmat in slots:
        m=bpy.data.materials.new(f'{name}_mat'); m['dayz_texture']=texture; m['dayz_rvmat']=rvmat; mats.append(m)
    face_mat=[min(p.material_index,len(mats)-1) for p in me.polygons]
    for p,mi in zip(me.polygons,face_mat): p.material_index=mi
    face_comp=np.array([label[p.vertices[0]] for p in me.polygons])
    face_role=[role.get(int(c),'body') for c in face_comp]
    # ---- damage zones per face (material swap on damage)
    zr=W['2']['centre'][2]; R2=W['2']['radius']
    zones=[]
    for p,r in zip(me.polygons,face_role):
        c=P[list(p.vertices)].mean(0)
        if r in ('drivewheel','damper_1','lights_front'): zones.append('dmgzone_front')
        elif c[2]>zr-0.2*R2: zones.append('dmgzone_back')
        else: zones.append('dmgzone_chassis')
    names=['' if r.startswith('wheel_') else r for r in face_role]
    part_names=['body','drivewheel','damper_1','damper_2','lights_front','lights_rear']
    parts=WF._split_mesh(me,_np_bl(P),names,part_names)
    zone_of={}
    for p,nm in zip(me.polygons,names):
        if nm: zone_of.setdefault(nm,[]).append(zones[p.index])
    groups_of={'drivewheel':('drivewheel',),'damper_1':('damper_1',),'damper_2':('damper_2',),'lights_front':('lights_front','drivewheel','dmgzone_lights_1_1'),
               'lights_rear':('lights_rear','lights_brake')}
    # ---- proxies: wheels, crew, headlight bulb, spark plug
    proxies={}
    for k in ('1','2'):
        c=np.array(W[k]['centre']); r=0.19; sh=0.095
        proxies[f'\\{game_prefix}\\{name}_wheel_{k}.001']={'tri':[c.tolist(),(c+np.array((0,0,sh))).tolist(),(c+np.array((0,r,0))).tolist()],'names':(f'wheel_{k}',)}
    O_t=_origin(t['crew']['driver']['tri'])
    for role_name in ('driver','codriver'):
        cr=t['crew'][role_name]; tri=np.array(cr['tri'])-O_t+O
        proxies[cr['path']]={'tri':tri.tolist(),'names':('crew'+role_name,)}
    body=P[[i for i in range(len(P)) if role.get(int(label[i]),'body')=='body']]
    lamp=P[np.isin(label,info['front_light'])] if info['front_light'] else None
    lamp_c=lamp.mean(0) if lamp is not None and len(lamp) else np.array((0.0,A[1]+W['1']['radius']+0.35,A[2]+0.1))
    for path,tri in t['parts'].items():
        T=np.array(tri); ro=VF._right(T)
        if 'replacement_headlight' in path:
            o=lamp_c; names_=('reflector_1_1','drivewheel')
        else:
            # spark plug in the cylinder head: the engine centre (lower half of the body between the wheels)
            mid=body[(body[:,2]>W['1']['centre'][2]+W['1']['radius'])&(body[:,2]<W['2']['centre'][2]-W['2']['radius'])]
            o=np.array((0.0,np.percentile(mid[:,1],60),np.median(mid[:,2]))) if len(mid) else np.array((0.0,0.5,0.0)); names_=()
            if path.endswith('.002'): continue
        proxies[path]={'tri':(T-T[ro]+o).tolist(),'names':names_}
    # ---- visual LOD: full quality, no decimation. Over the binarize limit (65535 vertices per LOD) big parts go into
    # separate models on proxies (each has its own limit); the proxy of a moving part carries its bone, so it moves along.
    proxy_models=_split_to_proxies(context,parts,mats,collection,groups_of,zone_of,proxies,name,game_prefix,log)
    visual=[]
    obj=_moto_lod(context,f'{name}_LOD1',parts,mats,collection,1.0,proxies,groups_of,zone_of)
    count=WF.protect_and_fit(context,obj); log['lod0_odol']=count; log['lod_vertices']=[count]
    VF._set_lod(obj,'RESOLUTION',0.0,[('lodnoshadow','1')]); visual.append(obj)
    # ---- Geometry: steering above the wheel, the middle between the wheels, the rear above the wheel; wheel hubs for
    # landing without wheels (as vanilla)
    z1=W['1']['centre'][2]; R1=W['1']['radius']; y1=W['1']['centre'][1]; y2=W['2']['centre'][1]
    steer_pts=P[np.isin(label,info['steer'])]
    front=steer_pts[steer_pts[:,1]>y1+R1+0.04]
    middle=body[(body[:,2]>z1+R1+0.03)&(body[:,2]<zr-R2-0.03)&(body[:,1]>0.12)]
    back=body[(body[:,2]>=zr-R2-0.03)&(body[:,1]>y2+R2+0.04)]
    seat_pts=body[(np.abs(body[:,2]-(O[2]+(np.array(t['seat'])-O_t)[2]))<0.3)]
    pieces=[]
    for pts,zone in ((front,'dmgZone_front'),(middle,'dmgZone_chassis'),(back,'dmgZone_back')):
        if len(pts)>=8: pieces.append(_hull_piece(pts,(zone,)))
    # Geometry as vanilla Motorbike_02: narrow boxes (+-13 cm), the handlebar separately wide, frame and engine only from
    # about half the wheel height above the ground (they must not scrape the terrain when the suspension compresses,
    # or the bike gets stuck and the engine does not rev up); only the hubs go lower
    clear=0.95*min(R1,R2)
    def box(pts,xh=0.13,ymin=None):
        lo=pts.min(0).copy(); hi=pts.max(0).copy()
        if ymin is not None: lo[1]=max(lo[1],ymin)
        lo[0]=max(lo[0],-xh); hi[0]=min(hi[0],xh)
        if hi[1]-lo[1]<0.04 or hi[2]-lo[2]<0.04: return None
        return _hull_piece(VF._box_pts(lo,hi))
    bar_pts=P[np.isin(label,found['handlebar']['components'])]
    upper=steer_pts[steer_pts[:,1]>y1+R1+0.04]
    upper=upper[upper[:,1]<float(bar_pts[:,1].min())] if len(bar_pts) else upper
    mid_all=body[(body[:,2]>z1+R1+0.03)&(body[:,2]<zr-R2-0.03)&(body[:,1]>clear)]
    geo=[g for g in (box(bar_pts,xh=0.45),box(upper) if len(upper)>=8 else None,box(mid_all,ymin=clear) if len(mid_all)>=8 else None,
                     box(back) if len(back)>=8 else None) if g is not None]
    for k in ('1','2'):
        w=W[k]; geo.append(_hull_piece(VF._cylinder(w['centre'],min(0.09,w['radius']*0.3),0.09),(f'wheel_{k}_damper_land',)))
    special=[VF._pieces_lod(f'{name}_GEO',collection,geo,'GEOMETRY',1.0e13,[tuple(p) for p in t['geometry_props']],mass_total=t['mass'])]
    # ---- View Geometry: the get-in action aims at seat_driver (the seat); crew and wheel proxies as vanilla
    hip=O+(np.array(t['seat'])-O_t)
    seat_box=(np.array((-0.13,hip[1]-0.12,hip[2]-0.28)),np.array((0.13,hip[1]+0.05,hip[2]+0.28)))
    view=[_hull_piece(p['points']) for p in pieces]+[_hull_piece(VF._box_pts(*seat_box),('seat_driver',))]
    seated={p:i for p,i in proxies.items() if 'crew_driver' in p or '_wheel_' in p}
    special.append(VF._pieces_lod(f'{name}_VIEW',collection,view,'VIEW_GEOMETRY',6.0e15,proxies=seated))
    # ---- Fire Geometry: damage zones (engine low between the wheels, fuel tank before the seat, headlight)
    fire=list(pieces)
    if len(middle):
        ylo=float(np.percentile(middle[:,1],5)); yhi=float(np.percentile(middle[:,1],95)); split=ylo+0.45*(yhi-ylo)
        eng=middle[middle[:,1]<=split]
        if len(eng)>=8: fire.append(_hull_piece(eng,('dmgZone_engine',)))
        tank=middle[(middle[:,1]>split)&(middle[:,2]<hip[2]-0.12)]
        if len(tank)>=8: fire.append(_hull_piece(tank,('dmgZone_fuelTank',)))
    fire.append(_hull_piece(VF._box_pts(lamp_c-0.09,lamp_c+0.09),('dmgZone_lights_1_1',)))
    special.append(VF._pieces_lod(f'{name}_FIRE',collection,fire,'FIRE_GEOMETRY',7.0e15,rvmat='dz\\data\\data\\penetration\\metalplate.rvmat',proxies=seated))
    # ---- Memory
    memory=_memory_points(t,found,info,O,O_t,P,body,lamp_c,hip,middle if len(middle) else body)
    special.append(VF._memory_lod(f'{name}_MEM',collection,memory))
    files={}
    os.makedirs(utils.long_path(out_dir),exist_ok=True)
    path=os.path.join(out_dir,name+'.p3d'); host._export_p3d_objects(context.scene,visual+special,path,'CUSTOM'); files['vehicle']=path
    collection['dzob_p3d']=path
    from . import proxy_split as PS
    PS.export_models(host,context.scene,out_dir,proxy_models,files)
    # ---- the wheels as parts (centre at the origin, axis x)
    for k in ('1','2'):
        wf=[p.index for p in me.polygons if face_role[p.index]=='wheel_'+k]
        w=dict(W[k]); w['axis']=(1.0,0.0,0.0)
        objs_w=VF._wheel_p3d(context,me,P,wf,np.array(w['centre']),w,mats,collection,f'{name}_{k}')
        path=os.path.join(out_dir,f'{name}_wheel_{k}.p3d'); host._export_p3d_objects(context.scene,objs_w,path,'CUSTOM'); files['wheel_'+k]=path
    light_faces=[face_mat[p.index] for p in me.polygons if face_role[p.index]=='lights_front']
    light_slot=int(np.bincount(light_faces).argmax()) if light_faces else None
    bpy.data.meshes.remove(me)
    eng=memory.get('dmgzone_engine',[[0,0.5,0]])[0]
    out={'template':t,'found':found,'wheel_radius':{k:W[k]['radius'] for k in W},'wheel_width':{k:W[k]['width'] for k in W},
         'light_slot':light_slot,'engine':eng,'materials':len(mats),'scale':s,'origin':O.tolist(),'axis':(A.tolist(),d.tolist()),
         'has_front_light':bool(info['front_light']),'has_rear_light':bool(info['rear_light'])}
    log['lods']=len(visual)
    return files,out


def _memory_points(t,found,info,O,O_t,P,body,lamp_c,hip,middle):
    """Template points carried over relative to the rider proxy (getting on, exhaust, tank) or measured on the model
    (wheels, axes)."""
    W=found['wheels']; A,d,n=info['axis']; mem={}
    rel=lambda key,i=0:(np.array(t['memory'][key][i])-O_t+O).tolist()
    for key in ('pos_driver','pos_driver_dir','pos_codriver','pos_codriver_dir'):
        if key in t['memory']: mem[key]=[rel(key)]
    mem['seat_driver']=[hip.tolist()]
    for k in ('1','2'):
        c=np.array(W[k]['centre']); h=0.15
        mem[f'wheel_{k}_axis']=[(c-np.array((h,0,0))).tolist(),(c+np.array((h,0,0))).tolist()]
    # steering axis (vanilla: top point, then bottom) and the front damper axis (from the hub up, length as vanilla)
    clamp=np.array(found['handlebar']['clamp']); top=A+d*float((clamp-A)@d)
    mem['axis_drivewheel']=[top.tolist(),(top-d*0.2).tolist()]
    L1=float(np.linalg.norm(np.subtract(*t['memory']['damper_1_axis'][:2])))
    mem['damper_1_axis']=[A.tolist(),(A+d*L1).tolist()]
    # swing arm pivot in front of the rear wheel: position relative to the wheel as vanilla, stretched by the wheelbase
    tw=np.array(t['wheels']['2']); tf=np.array(t['wheels']['1']); wb_t=tw[2]-tf[2]
    w2=np.array(W['2']['centre']); wb=w2[2]-np.array(W['1']['centre'])[2]
    piv_t=np.mean(np.array(t['memory']['damper_2_axis']),0); piv=w2+(piv_t-tw)*np.array((0.0,wb/wb_t,wb/wb_t))
    half=0.08; ax=t['memory']['damper_2_axis']; sgn=1.0 if ax[0][0]>ax[1][0] else -1.0
    mem['damper_2_axis']=[(piv+np.array((sgn*half,0,0))).tolist(),(piv-np.array((sgn*half,0,0))).tolist()]
    # lights
    mem['light_1_1']=[lamp_c.tolist()]; mem['light_1_1_dir']=[(lamp_c+np.array((0,-0.03,-0.25))).tolist()]
    mem['reflector_1_1']=[lamp_c.tolist()]; mem['dmgzone_lights_1_1']=[lamp_c.tolist()]
    rear=body[body[:,2]>w2[2]]
    rl=np.array((0.0,float(np.percentile(rear[:,1],90)) if len(rear) else w2[1]+0.4,float(rear[:,2].max()) if len(rear) else w2[2]+0.4))
    mem['light_1_2']=[rl.tolist()]; mem['light_1_2_reverse']=[rl.tolist()]
    # exhaust: the end of the longest pipe low on the side (otherwise from the template)
    low=body[(np.abs(body[:,0])>0.06)&(body[:,1]<w2[1]+0.25)]
    if len(low)>20:
        e=low[np.argmax(low[:,2])]; mem['ptcexhaust_start']=[e.tolist()]; mem['ptcexhaust_end']=[(e+np.array((0,0,0.45))).tolist()]
    else:
        mem['ptcexhaust_start']=[rel('ptcexhaust_start')]; mem['ptcexhaust_end']=[rel('ptcexhaust_end')]
    mem['ptcdustpos']=[[0.0,0.07,float(P[:,2].max())]]
    # engine, fuel tank, zones
    ylo=float(np.percentile(middle[:,1],5)); yhi=float(np.percentile(middle[:,1],95))
    eng=np.array((0.0,ylo+0.3*(yhi-ylo),float(np.median(middle[:,2]))))
    tank=middle[(middle[:,1]>ylo+0.6*(yhi-ylo))&(middle[:,2]<hip[2]-0.12)]
    tk=np.array((0.0,float(tank[:,1].max()),float(np.median(tank[:,2])))) if len(tank) else eng+np.array((0,0.3,0))
    for key in ('engine','starter_lever'): mem[key]=[(eng+np.array((-0.013,0,0))).tolist(),(eng+np.array((0.013,0,0))).tolist()]
    mem['axis_kickstart']=mem['engine']
    mem['refill']=[tk.tolist()]; mem['dmgzone_fueltank']=[tk.tolist()]; mem['sparkplug']=[eng.tolist()]
    mem['dmgzone_engine']=[eng.tolist()]
    fz=np.array(W['1']['centre']); mem['dmgzone_front']=[(fz+np.array((0,0.3,0))).tolist(),clamp.tolist()]
    mem['dmgzone_back']=[(w2+np.array((0,0.35,0))).tolist(),rl.tolist()]
    mem['dmgzone_chassis']=[eng.tolist(),hip.tolist()]
    # the other template points (kickstand, kick starter, gear lever, ...): the engine uses some directly, e.g. the
    # kickstand (axis_kickstand) - without it the bike "stands on its kickstand" under the centre and does not move.
    # Carried over along the length between the wheel axles, the height by the wheel radius.
    zf_t=float(tf[2]); zr_t=float(tw[2]); zf=float(np.array(W['1']['centre'])[2]); zr=float(w2[2])
    ry=float(W['2']['radius'])/float(t['wheel_visual']['2']['radius'])
    def mapp(p):
        u=(p[2]-zf_t)/(zr_t-zf_t); return [float(p[0])*ry,float(p[1])*ry,zf+u*(zr-zf)]
    for key,pts in t['memory'].items():
        if key in mem or key.startswith('proxy') or key in ('camo','zbytek'): continue
        mem[key]=[mapp(p) for p in pts]
    return mem


# ---------------------------------------------------------------- texts
def model_cfg(name,info):
    t=info['template']; van=t['vanilla']
    bones=['drivewheel','','damper_1','drivewheel','wheel_1','damper_1','damper_2','','wheel_2','damper_2','crewdriver','','crewcodriver','']
    sections=['camo','lights_front','lights_rear','lights_brake','dmgzone_chassis','dmgzone_front','dmgzone_back','dmgzone_lights_1_1']
    tr=t['travel']
    # front damper along its axis (axis length as vanilla, offset in metres of the template travel); rear swing arm:
    # the vanilla angles recomputed for the arm length of this bike (the same wheel travel)
    ax=t['memory']['damper_2_axis']; piv_t=np.mean(np.array(ax),0); arm_t=float(np.linalg.norm(np.array(t['wheels']['2'])[1:]-piv_t[1:]))
    A2,_d=info['axis']
    angles=t.get('damper2_angles') or (-0.34912965,0.52361065)
    wb_t=t['wheels']['2'][2]-t['wheels']['1'][2]; wb=info['found']['wheels']['2']['centre'][2]-info['found']['wheels']['1']['centre'][2]
    k=1.0/max(wb/wb_t,0.3)
    a0,a1=angles[0]*k,angles[1]*k
    anims=f'''\t\t\tclass TurnFront
\t\t\t{{
\t\t\t\ttype = "rotation";
\t\t\t\tsource = "turnfront";
\t\t\t\tselection = "drivewheel";
\t\t\t\taxis = "axis_drivewheel";
\t\t\t\tminValue = -1.5707964;
\t\t\t\tmaxValue = 1.5707964;
\t\t\t\tangle0 = 1.5707964;
\t\t\t\tangle1 = -1.5707964;
\t\t\t}};
\t\t\tclass wheel_1
\t\t\t{{
\t\t\t\ttype = "rotation";
\t\t\t\tsource = "wheelfront";
\t\t\t\tselection = "wheel_1";
\t\t\t\taxis = "wheel_1_axis";
\t\t\t\tminValue = 0;
\t\t\t\tmaxValue = 6.2831855;
\t\t\t\tangle0 = 0;
\t\t\t\tangle1 = -6.2831855;
\t\t\t}};
\t\t\tclass wheel_2
\t\t\t{{
\t\t\t\ttype = "rotation";
\t\t\t\tsource = "wheelback";
\t\t\t\tselection = "wheel_2";
\t\t\t\taxis = "wheel_2_axis";
\t\t\t\tminValue = 0;
\t\t\t\tmaxValue = 6.2831855;
\t\t\t\tangle0 = 0;
\t\t\t\tangle1 = -6.2831855;
\t\t\t}};
\t\t\tclass damper_1
\t\t\t{{
\t\t\t\ttype = "translation";
\t\t\t\tsource = "damperfront";
\t\t\t\tselection = "damper_1";
\t\t\t\taxis = "damper_1_axis";
\t\t\t\tminValue = 0;
\t\t\t\tmaxValue = 1;
\t\t\t\toffset0 = {-tr['1']['down']:.4f};
\t\t\t\toffset1 = {tr['1']['up']:.4f};
\t\t\t}};
\t\t\tclass damper_2
\t\t\t{{
\t\t\t\ttype = "rotation";
\t\t\t\tsource = "damperback";
\t\t\t\tselection = "damper_2";
\t\t\t\taxis = "damper_2_axis";
\t\t\t\tminValue = 0;
\t\t\t\tmaxValue = 1;
\t\t\t\tangle0 = {a0:.6f};
\t\t\t\tangle1 = {a1:.6f};
\t\t\t}};'''
    b=',\n\t\t\t'.join(f'"{bones[i]}", "{bones[i+1]}"' for i in range(0,len(bones),2)); s=',\n\t\t\t'.join(f'"{x}"' for x in sections)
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
{anims}
\t\t}};
\t}};
\tclass {name}_wheel_1: Default
\t{{
\t\tSections[] = {{"camo"}};
\t}};
\tclass {name}_wheel_2: Default
\t{{
\t\tSections[] = {{"camo"}};
\t}};
}};
'''



def _slots(name):
    return {'1':f'{name}_Wheel_1','2':f'{name}_Wheel_2'}


def config_cpp(name,display,info,game_prefix,slots,description=''):
    import copy
    from . import vehicle_templates as VT
    t=info['template']; van=t['vanilla']; base=t['class']; slot=_slots(name); bs=chr(92)
    made='made with DayZ Object Builder'
    q=lambda xs:', '.join(f'"{x}"' for x in xs)
    rv=[r for _t,r in slots]; tx=[tt for tt,_r in slots]; body=rv[0]
    ls=info['light_slot'] if info['light_slot'] is not None and info['light_slot']<len(rv) else 0
    lamp=rv[ls]; lamp_tex=tx[ls]; lamp_on=lamp.replace('.rvmat','_on.rvmat')
    # the vanilla script swaps the material at a fixed hiddenSelections index; the other indices get names the model
    # does not have
    n=int(van['hidden_count']); li=van['light_index']
    hidden=[f'dzob_unused_{i}' for i in range(n)]; htex=['']*n; hmat=['']*n
    for key,sel in (('front','lights_front'),('rear','lights_rear'),('brake','lights_brake')):
        i=int(li[key]); hidden[i]=sel; htex[i]=lamp_tex if key=='front' else tx[0]; hmat[i]=lamp if key=='front' else body
    mats=', '.join(f'"{r}"' for r in rv); dam=', '.join(f'"{r.replace(".rvmat","_damage.rvmat")}"' for r in rv); des=', '.join(f'"{r.replace(".rvmat","_destruct.rvmat")}"' for r in rv)
    levels=f'{{{{1.0, {{{mats}}}}}, {{0.7, {{{mats}}}}}, {{0.5, {{{dam}}}}}, {{0.3, {{{dam}}}}}, {{0.0, {{{des}}}}}}}'
    empty='{{1.0, {}}, {0.7, {}}, {0.5, {}}, {0.3, {}}, {0.0, {}}}'
    cfg=copy.deepcopy(t['config'])
    wheels=cfg['SimulationModule']['classes']['Wheels']['classes']
    for k,side in (('1','Front'),('2','Rear')):
        w=wheels[side]['values']; w['inventorySlot']=slot[k]; w['wheelHub']=f'wheel_{k}_damper_land'
    # a bigger rear wheel than vanilla = less pulling force (the engine stalls at idle when starting off): the drive
    # ratio is evened out by the radius ratio, so starting off and top speed stay as vanilla
    rr=info['wheel_radius']['2']/t['wheel_visual']['2']['radius']
    rv=wheels['Rear']['values']
    if 'driveRatio' in rv: rv['driveRatio']=round(float(rv['driveRatio'])*rr,4)
    sim='\n'.join(VT.to_cpp('SimulationModule',cfg['SimulationModule'],2)+VT.to_cpp('AnimationSources',cfg['AnimationSources'],2))
    vals='\n'.join(f'\t\t{k} = {v};' for k,v in t.get('config_values',{}).items())
    radius={k:info['wheel_radius'][k]*t['wheel_cfg'][k]['radius']/t['wheel_visual'][k]['radius'] for k in ('1','2')}
    def zone(zname,comp,hp,glob,slots_,coefs,mem=True,levels_=levels):
        mp=f'\n\t\t\t\t\tmemoryPoints[] = {{"{comp}"}};' if mem else ''
        return f'''
\t\t\t\tclass {zname}
\t\t\t\t{{
\t\t\t\t\tdisplayName = "{ {'Chassis':'$STR_CfgVehicleDmg_Chassis0','Front':'$STR_CfgVehicleDmg_Bumper0','Back':'$STR_Motorbike_Back0','Engine':'$STR_CfgVehicleDmg_Engine0','FuelTank':'$STR_CfgVehicleDmg_FuelTank0','Reflector_1_1':'$STR_CfgVehicleDmg_Reflector0'}[zname]}";
\t\t\t\t\tfatalInjuryCoef = {0.001 if zname=='Engine' else -1};{mp}
\t\t\t\t\tcomponentNames[] = {{"{comp}"}};
\t\t\t\t\tclass Health
\t\t\t\t\t{{
\t\t\t\t\t\thitpoints = {hp};
\t\t\t\t\t\ttransferToGlobalCoef = {glob};
\t\t\t\t\t\tRefTexsMats[] = {{{mats}}};
\t\t\t\t\t\thealthLevels[] = {levels_};
\t\t\t\t\t}};
\t\t\t\t\tinventorySlots[] = {{{q(slots_)}}};
\t\t\t\t\tinventorySlotsCoefs[] = {{{', '.join(str(c) for c in coefs)}}};
\t\t\t\t}};'''
    zones=(zone('Chassis','dmgZone_chassis',1000,0,(),(),False)+zone('Front','dmgZone_front',1000,0,(slot['1'],),(0.15,))+
           zone('Reflector_1_1','dmgZone_lights_1_1',10,0,('Reflector_1_1',),(1.0,))+zone('Back','dmgZone_back',1000,0,(slot['2'],),(0.15,))+
           zone('Engine','dmgZone_engine',1500,1,('SparkPlug',),(0.03,))+zone('FuelTank','dmgZone_fuelTank',400,0,(),(),False))
    wheel_txt=''
    for k in ('1','2'):
        vc=van['wheel_class'][k]; r=radius[k]
        wheel_txt+=f'''\tclass {vc};
\tclass {name}_Wheel_{k}: {vc}
\t{{
\t\tscope = 2;
\t\tdisplayName = "{display} - {'front' if k=='1' else 'rear'} wheel";
\t\tdescriptionShort = "{'Front' if k=='1' else 'Rear'} wheel of the {display}, {made}.";
\t\tmodel = "{bs}{game_prefix}{bs}{name}_wheel_{k}.p3d";
\t\tinventorySlot[] = {{"{slot[k]}"}};
\t\tradius = {r:.3f};
\t\tradiusByDamage[] = {{0, {r*1.08:.3f}, 0.3, {r*0.95:.3f}, 0.9998, {r*0.8:.3f}, 0.9999, {r*0.64:.3f}}};
\t}};
\tclass {vc}_Ruined;
\tclass {name}_Wheel_{k}_Ruined: {vc}_Ruined
\t{{
\t\tscope = 2;
\t\tdisplayName = "{display} - ruined wheel";
\t\tmodel = "{bs}{game_prefix}{bs}{name}_wheel_{k}.p3d";
\t\tinventorySlot[] = {{"{slot[k]}"}};
\t\tradius = {r*0.86:.3f};
\t}};
'''
    return f'''class CfgPatches
{{
\tclass {name}
\t{{
\t\tunits[] = {{"{name}", "{name}_Wheel_1", "{name}_Wheel_2"}};
\t\tweapons[] = {{}};
\t\trequiredVersion = 0.1;
\t\trequiredAddons[] = {{{q(van['required'])}}};
\t}};
}};
class CfgMods
{{
\tclass {name}
\t{{
\t\tdir = "{game_prefix.split(bs)[0]}";
\t\tname = "{display}";
\t\ttype = "mod";
\t\tdependencies[] = {{"World"}};
\t\tclass defs
\t\t{{
\t\t\tclass worldScriptModule
\t\t\t{{
\t\t\t\tvalue = "";
\t\t\t\tfiles[] = {{"{game_prefix.replace(bs,'/')}/scripts/4_World"}};
\t\t\t}};
\t\t}};
\t}};
}};
class CfgSlots
{{
''' + ''.join(f'''\tclass Slot_{slot[k]}
\t{{
\t\tname = "{slot[k]}";
\t\tdisplayName = "{display} - {'front' if k=='1' else 'rear'} wheel";
\t\tselection = "wheel_{k}";
\t\tghostIcon = "set:dayz_inventory image:wheel";
\t}};
''' for k in ('1','2')) + f'''}};
class CfgNonAIVehicles
{{
\tclass ProxyVehiclePart;
''' + ''.join(f'''\tclass Proxy{name}_wheel_{k}: ProxyVehiclePart
\t{{
\t\tmodel = "{bs}{game_prefix}{bs}{name}_wheel_{k}.p3d";
\t\tinventorySlot[] = {{"{slot[k]}"}};
\t}};
''' for k in ('1','2')) + f'''}};
class CfgVehicles
{{
{wheel_txt}\tclass {base};
\tclass {name}: {base}
\t{{
\t\tscope = 2;
\t\tdisplayName = "{display}";
\t\tdescriptionShort = "{description or f'{display}, {made} on the vanilla {base}.'}";
\t\tmodel = "{bs}{game_prefix}{bs}{name}.p3d";
\t\tattachments[] = {{"SparkPlug", "Reflector_1_1", "{slot['1']}", "{slot['2']}"}};
\t\thiddenSelections[] = {{{q(hidden)}}};
\t\thiddenSelectionsTextures[] = {{{q(htex)}}};
\t\thiddenSelectionsMaterials[] = {{{q(hmat)}}};
\t\tfrontReflectorMatOn = "{lamp_on}";
\t\tfrontReflectorMatOff = "{lamp}";
\t\tbrakeReflectorMatOn = "{body}";
\t\tbrakeReflectorMatOff = "{body}";
\t\tspeedGeoms[] = {{}};
{vals}
{sim}
\t\tclass DamageSystem
\t\t{{
\t\t\tclass GlobalHealth
\t\t\t{{
\t\t\t\tclass Health
\t\t\t\t{{
\t\t\t\t\thitpoints = 1000;
\t\t\t\t\thealthLevels[] = {empty};
\t\t\t\t}};
\t\t\t}};
\t\t\tclass DamageZones
\t\t\t{{{zones}
\t\t\t}};
\t\t}};
\t\tclass GUIInventoryAttachmentsProps
\t\t{{
\t\t\tclass Engine
\t\t\t{{
\t\t\t\tname = "$STR_attachment_Engine0";
\t\t\t\tdescription = "";
\t\t\t\ticon = "set:dayz_inventory image:cat_vehicle_engine";
\t\t\t\tattachmentSlots[] = {{"SparkPlug"}};
\t\t\t}};
\t\t\tclass Body
\t\t\t{{
\t\t\t\tname = "$STR_attachment_Body0";
\t\t\t\tdescription = "";
\t\t\t\ticon = "set:dayz_inventory_additional image:motorcycle_body";
\t\t\t\tattachmentSlots[] = {{"Reflector_1_1"}};
\t\t\t}};
\t\t\tclass Chassis
\t\t\t{{
\t\t\t\tname = "$STR_attachment_Chassis0";
\t\t\t\tdescription = "";
\t\t\t\ticon = "set:dayz_inventory_additional image:motorcycle_chassis";
\t\t\t\tattachmentSlots[] = {{"{slot['1']}", "{slot['2']}"}};
\t\t\t}};
\t\t}};
\t}};
}};
'''


def script_c(name,info):
    t=info['template']; van=t['vanilla']; base=t['class']; e=info['engine']
    seat='''
\t// the template has a hinged seat; this bike does not (the action would "open" the seat and getting on would fail)
\toverride string GetAnimSourceFromSelection(string selection)
\t{
\t\tif (selection == "seat_driver")
\t\t\treturn "";
\t\treturn super.GetAnimSourceFromSelection(selection);
\t}
''' if van.get('seat_anim') else ''
    return f'''// Made with DayZ Object Builder on the vanilla {base}: driving, sounds, lights and the rider (animation {van['anim_instance']}) as vanilla.

class {name} extends {base}
{{
\tvoid {name}()
\t{{
\t\tSetEnginePos("{e[0]:.2f} {e[1]:.2f} {e[2]:.2f}");
\t}}
{seat}
\toverride void OnDebugSpawn()
\t{{
\t\tSpawnUniversalParts();
\t\tFill(MotorbikeFluid.FUEL, GetFluidCapacity(MotorbikeFluid.FUEL));
\t\tGetInventory().CreateInInventory("{name}_Wheel_1");
\t\tGetInventory().CreateInInventory("{name}_Wheel_2");
\t}}
}};
'''


def build(context,objs,template,item_dir,game_prefix,name,display,log,description=''):
    """The whole motorbike package into item_dir: P3D, wheels, data (textures, rvmats), config.cpp, model.cfg and
    scripts/4_World/<name>.c. Returns (files, info)."""
    from . import vehicle_check
    vehicle_check.clear_preview()
    os.makedirs(utils.long_path(item_dir),exist_ok=True)
    objs=VF.source_objects(objs)
    if not objs: raise RuntimeError('No usable motorbike model (only empty, flat or helper objects)')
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
        slots=host.write_materials(holder,item_dir,game_prefix,kind='vehicle')
    finally:
        mesh=holder.data; bpy.data.objects.remove(holder)
        if mesh.users==0: bpy.data.meshes.remove(mesh)
    files,info=build_moto(context,objs,template,name,item_dir,game_prefix,slots,log)
    VF.extra_rvmats(item_dir,slots,info['light_slot'])
    with utils.open_long(os.path.join(item_dir,'config.cpp'),'w',encoding='utf-8',newline='\n') as h: h.write(config_cpp(name,display,info,game_prefix,slots,description))
    with utils.open_long(os.path.join(item_dir,'model.cfg'),'w',encoding='ascii',newline='\n') as h: h.write(model_cfg(name,info))
    scripts=os.path.join(item_dir,'scripts','4_World'); os.makedirs(utils.long_path(scripts),exist_ok=True)
    with utils.open_long(os.path.join(scripts,name+'.c'),'w',encoding='utf-8',newline='\n') as h: h.write(script_c(name,info))
    files['config']=os.path.join(item_dir,'config.cpp'); files['model_cfg']=os.path.join(item_dir,'model.cfg'); files['script']=os.path.join(scripts,name+'.c')
    return files,info


# ---------------------------------------------------------------- rider preview
# The rider pose while driving: 21 frames, 0 full lock left, 10 straight, 20 right (an absolute clip, not additive).
# The game path of the clip is in the template (rider_anm), found by the library builder.
RIDER_COLLECTION='DayZ Rider Preview'


def moto_collection(context=None):
    """The collection of the last motorbike built in this file, or None."""
    return next((c for c in reversed(bpy.data.collections) if c.get('dzob_moto_origin')),None)


def _remove_rider():
    col=next((c for c in bpy.data.collections if c.get('dzob_rider_preview')),None)
    if col is None: return
    for o in list(col.objects):
        data=o.data; bpy.data.objects.remove(o)
        if data is not None and data.users==0:
            (bpy.data.armatures if isinstance(data,bpy.types.Armature) else bpy.data.meshes).remove(data)
    bpy.data.collections.remove(col)


def _load_rider(context):
    """The DayZ character (armature with the most bones and its skinned body) from the add-on's master rig."""
    blend=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),'data','dayz_master_rig.blend')
    if not os.path.isfile(blend): raise RuntimeError('The add-on master rig (data/dayz_master_rig.blend) is missing')
    with bpy.data.libraries.load(blend,link=False) as (src,dst):
        dst.objects=list(src.objects)
    loaded=[o for o in dst.objects if o is not None]
    arms=sorted([o for o in loaded if o.type=='ARMATURE'],key=lambda o:-len(o.data.bones))
    if not arms: raise RuntimeError('The master rig has no armature')
    arm=arms[0]
    body=[o for o in loaded if o.type=='MESH' and any(m.type=='ARMATURE' and m.object==arm for m in o.modifiers)
          and len(o.data.vertices)>1000]
    col=bpy.data.collections.new(RIDER_COLLECTION); col['dzob_rider_preview']=True; context.scene.collection.children.link(col)
    keep=[arm]+body
    for o in keep: col.objects.link(o)
    for o in loaded:
        if o in keep: continue
        data=o.data; bpy.data.objects.remove(o)
        if data is not None and data.users==0:
            try: getattr(bpy.data,{'MESH':'meshes','ARMATURE':'armatures','CAMERA':'cameras'}.get(o.type,'meshes')).remove(data)
            except Exception: pass
    return arm,body


def rider_preview(context,collection=None):
    """The vanilla rider on the finished motorbike: the DayZ character of the add-on's master rig with the vanilla
    steering clip, the origin on the rider proxy, turned by 180 degrees as in the game. Returns the armature."""
    from . import library
    col=collection or moto_collection(context)
    if col is None: raise RuntimeError('Create the motorbike first (Create Motorbike)')
    template=col.get('dzob_moto_template','')
    t=MT.load_library().get(template)
    if t is None: raise RuntimeError(f'The motorbike template {template} is not in the vanilla library')
    path=library.resolve(t.get('rider_anm') or '') if t.get('rider_anm') else ''
    if not path or not os.path.isfile(utils.long_path(path)):
        raise RuntimeError('The vanilla rider animation is missing (DZ\\anims under the project root)')
    O=list(col['dzob_moto_origin'])
    if context.mode!='OBJECT' and bpy.ops.object.mode_set.poll(): bpy.ops.object.mode_set(mode='OBJECT')
    # only the first visual LOD of the motorbike stays visible
    for o in col.objects:
        if host.is_lod(o) and not (host.lod_type_of(o)=='RESOLUTION' and abs(host.lod_resolution(o))<1e-6):
            o.hide_set(True); o.hide_render=True
    _remove_rider()
    arm,body=_load_rider(context)
    for o in context.selected_objects: o.select_set(False)
    arm.hide_set(False); arm.select_set(True); context.view_layer.objects.active=arm
    if 'FINISHED' not in bpy.ops.dzob.import_anm(filepath=path): raise RuntimeError('The rider animation could not be imported')
    if context.mode!='OBJECT' and bpy.ops.object.mode_set.poll(): bpy.ops.object.mode_set(mode='OBJECT')
    arm.data.pose_position='POSE'
    # the wheels are separate models with the centre at the origin: in the preview at their proxy
    for k,c in (col.get('dzob_moto_wheels') or {}).items():
        for o in col.objects:
            if o.name.split('.')[0].endswith(f'_{k}_wheel_LOD1'): o.location=(c[0],c[2],c[1])
    # parts on proxies (a big model split for the binarize limit) have the centre at the origin: at their proxy
    for o in col.objects:
        if 'dzob_proxy_at' in o: o.location=tuple(o['dzob_proxy_at'])
    for o in bpy.data.objects:
        if o in body: o.hide_set(False); o.display_type='SOLID'; o.hide_render=False
        elif o.type=='MESH' and o.name not in col.objects and o.name in context.view_layer.objects:
            # the source model stands elsewhere and turned differently: the preview would show the bike twice
            o.hide_set(True); o.hide_render=True
    arm.location=(O[0],O[2],O[1]); arm.rotation_euler=(0.0,0.0,math.pi)
    sc=context.scene; sc.frame_start=0; sc.frame_end=20; sc.frame_set(10)
    return arm


__all__=('build','build_moto','rider_preview','analyze_moto','is_moto','model_cfg','config_cpp','script_c','moto_collection','template_of')
