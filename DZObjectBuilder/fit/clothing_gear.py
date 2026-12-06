# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""Gloves, boots, helmets, masks and glasses from a foreign model: rotation, scale, seating and weights.

Target dimensions are measured on SFM MLOD references (gap from the body, median):
boots 12-23 mm and length 0.29-0.34 m, gloves 2 mm, masks 7-14 mm, helmets 20-30 mm.
The hand split works only with the mesh shape, so it does not depend on the pose or skeleton of the source.
"""
import heapq
import math
import os

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

from . import clothing_fit as fit

GEAR=('GLOVES','BOOTS','HEADGEAR','MASK','GLASSES')
FINGERS=('thumb','index','middle','ring','pinky')
BOOT_LENGTH=0.31; BOOT_SOLE=-0.010
HELMET_GAP=0.008
HAND_MIN_VERTS=1200
# outer shell above the skull in the SFM references: crown 18-30 mm, sides 8-28 mm
HELMET_SHELL=0.024; HELMET_SHELL_MIN=0.008
HEAD_CENTER=np.array((0.0,-0.015,1.69))
_smooth=fit._smoothstep


def _safe_tree(points,faces,**_k):
    """BVH only from valid faces: a face with a point outside the selection (-1) or with only two points crashes Blender."""
    pts=np.asarray([tuple(p) for p in points],dtype=float).reshape(-1,3); n=len(pts); finite=np.isfinite(pts).all(1)
    good=[tuple(int(i) for i in f) for f in faces if len(f)>=3 and min(f)>=0 and max(f)<n and len(set(f))==len(f) and finite[list(f)].all()]
    if os.environ.get('DMT_DEBUG') and (len(good)<len(faces) or not finite.all()): print('safe_tree: dropped faces',len(faces)-len(good),'invalid points',int((~finite).sum()))
    return BVHTree.FromPolygons([tuple(p) for p in np.nan_to_num(pts)],good,all_triangles=False,epsilon=0.0)


def _load_rig():
    # The finger joints of the vanilla hand, built from P:\DZ by the "clothing_reference" library builder
    from . import library, vanilla_clothing  # noqa: F401 (registers the builder)
    return library.load_json("hand_rig.json", key="clothing_reference")


def _unit(v):
    return v/max(float(np.linalg.norm(v)),1e-9)


def _rotation_between(a,b):
    a=_unit(a); b=_unit(b); v=np.cross(a,b); c=float(a@b)
    if c<-0.999999:
        ortho=_unit(np.cross(a,(1.0,0.0,0.0)) if abs(a[0])<0.9 else np.cross(a,(0.0,1.0,0.0)))
        return 2.0*np.outer(ortho,ortho)-np.eye(3)
    K=np.array(((0,-v[2],v[1]),(v[2],0,-v[0]),(-v[1],v[0],0)))
    return np.eye(3)+K+K@K/(1.0+c)


def _rot_z(angle):
    c,s=math.cos(angle),math.sin(angle)
    return np.array(((c,-s,0.0),(s,c,0.0),(0.0,0.0,1.0)))


def _weld(V):
    """Joins points on all UVs: for the mesh shape the model is one piece even when it is split by texture."""
    tol=max(float(np.linalg.norm(V.max(0)-V.min(0)))*2e-4,1e-7); count=len(V); tree=KDTree(count)
    for i,co in enumerate(V): tree.insert(co,i)
    tree.balance(); parent=np.arange(count)
    # groups by distance, not by rounding: the result must not depend on the rotation of the model
    for i,co in enumerate(V):
        for _co,j,_d in tree.find_range(co,tol):
            if j<i and parent[i]==i: parent[i]=parent[j]
    labels,first,ids=np.unique(parent,return_index=True,return_inverse=True)
    return ids.ravel(),V[first]


def _split_pair(V,polys):
    """Two pieces side by side: the axis and the place where nothing passes between them; otherwise None."""
    ids,_W=_weld(V); mapped=[tuple(ids[list(p)]) for p in polys]; comp=fit._components(int(ids.max())+1,mapped)[ids]
    labels,inverse=np.unique(comp,return_inverse=True); best=None
    for axis in range(3):
        low=np.full(len(labels),np.inf); high=np.full(len(labels),-np.inf)
        np.minimum.at(low,inverse,V[:,axis]); np.maximum.at(high,inverse,V[:,axis])
        size=np.bincount(inverse,minlength=len(labels)); order=np.argsort(low); reach=np.maximum.accumulate(high[order]); done=np.cumsum(size[order])
        for i in range(len(order)-1):
            gap=low[order[i+1]]-reach[i]
            if gap<=0: continue
            share=done[i]/len(V)
            if 0.2<share<0.8 and (best is None or gap>best[0]): best=(float(gap),axis,float(reach[i]+gap*0.5))
    return best


def _hit_all(tree,origin,directions,reach):
    out=np.full(len(directions),np.nan); origin=Vector(origin)
    for i,d in enumerate(directions):
        loc,_n,_i,dist=tree.ray_cast(origin,Vector(d),reach)
        if loc is not None: out[i]=dist
    return out


def _sphere(count=400):
    i=np.arange(count)+0.5; z=1.0-2.0*i/count; r=np.sqrt(1.0-z*z); a=i*math.pi*(3.0-math.sqrt(5.0))
    return np.stack((r*np.cos(a),r*np.sin(a),z),axis=1)


def _result_log(body,P,log):
    sd=body.query(P)[0]
    log['final']={'inside_pct':round(float(100*(sd<0).mean()),2),'min_mm':round(float(sd.min()*1000),1),'median_mm':round(float(np.median(sd)*1000),1),'pokes':0}
    return log


def _mirror_copy(obj):
    """Adds a mirrored copy across the X axis; returns the indices of the new points in the order of the originals."""
    bm=bmesh.new(); bm.from_mesh(obj.data); bm.verts.ensure_lookup_table(); old=list(bm.verts)
    made=bmesh.ops.duplicate(bm,geom=old+list(bm.edges)+list(bm.faces)); vmap=made['vert_map']
    copies=[vmap[v] for v in old]
    for v in copies: v.co.x=-v.co.x
    bmesh.ops.reverse_faces(bm,faces=[f for f in made['geom'] if isinstance(f,bmesh.types.BMFace)])
    bm.verts.index_update(); order=np.array([v.index for v in copies]); bm.to_mesh(obj.data); bm.free(); obj.data.update()
    return order


# ---------------------------------------------------------------- boots

def _boot_orientation(V,flip):
    """Boot rotation: a long sole at the bottom, a narrower shaft above, the shaft lies above the heel."""
    span=V.max(0)-V.min(0); best=None
    for axis in range(3):
        for sign in (1.0,-1.0):
            up=np.zeros(3); up[axis]=sign; h=V@up; low,high=h.min(),h.max(); size=max(high-low,1e-9)
            bottom=V[h<low+0.15*size]; top=V[h>high-0.15*size]; others=[a for a in range(3) if a!=axis]
            if len(bottom)<3 or len(top)<3: continue
            score=max(np.ptp(bottom[:,a]) for a in others)/max(max(np.ptp(top[:,a]) for a in others),1e-9)
            # the vertical Z axis wins unless there is a clear reason to change it: a tall boot has its shaft almost as long as its sole
            if axis==2 and sign>0: score*=1.7
            if best is None or score>best[0]: best=(score,up,others,bottom,top)
    _score,up,others,bottom,top=best
    length=max(others,key=lambda a:np.ptp(bottom[:,a])); toe=np.zeros(3)
    centre=(bottom[:,length].min()+bottom[:,length].max())*0.5; offset=top[:,length].mean()-centre
    toe[length]=-1.0 if offset>0 else 1.0
    if abs(offset)<0.05*span[length]:
        # without a clear heel the original direction stays, if the model points along the Y axis
        toe[length]=-1.0 if length==1 else toe[length]
    y=-toe; z=up; x=np.cross(y,z); R=np.stack((x,y,z))
    return _rot_z(math.pi)@R if flip else R


def _foot_target(body,side):
    prefix='left' if side>0 else 'right'
    index=[body.bone_index[prefix+b] for b in ('foot','toebase')]
    foot=body.verts[np.isin(np.argmax(body.weights,axis=1),index)]; sole=foot[foot[:,2]<0.05]
    centre=(sole.min(0)+sole.max(0))*0.5; flat=sole[:,:2]-sole[:,:2].mean(0); _u,_s,vt=np.linalg.svd(flat,full_matrices=False); axis=vt[0]*np.sign(-vt[0][1])
    return centre,math.atan2(axis[0],-axis[1])


def _leg_axis(side,z):
    (_x0,_y0,_z0),knee,ankle=fit.LEG_JOINTS
    t=(z-ankle[2])/(knee[2]-ankle[2])
    return np.stack((side*(ankle[0]+(knee[0]-ankle[0])*t),ankle[1]+(knee[1]-ankle[1])*t),axis=1)


def _seat_boot(Q,body,side):
    """One boot already upright: toe direction, length, position on the foot and the shaft along the leg."""
    centre,yaw=_foot_target(body,side)
    low=Q[Q[:,2]<Q[:,2].min()+0.25*np.ptp(Q[:,2])]; flat=low[:,:2]-low[:,:2].mean(0); _u,_s,vt=np.linalg.svd(flat,full_matrices=False)
    axis=vt[0]*np.sign(-vt[0][1]); own=math.atan2(axis[0],-axis[1]); turn=np.clip(own-yaw,-0.6,0.6)
    middle=Q.mean(0); Q=(Q-middle)@_rot_z(-turn).T+middle
    low=Q[Q[:,2]<Q[:,2].min()+0.25*np.ptp(Q[:,2])]; scale=BOOT_LENGTH/max(np.ptp(low[:,1]),1e-6); Q=Q*scale
    low=Q[Q[:,2]<Q[:,2].min()+0.25*np.ptp(Q[:,2])]; shift=np.array((centre[0]-(low[:,0].min()+low[:,0].max())*0.5,centre[1]-(low[:,1].min()+low[:,1].max())*0.5,BOOT_SOLE-Q[:,2].min())); Q=Q+shift
    # shaft: the centre of each height above the ankle onto the leg axis, the bottom unchanged
    edges=np.arange(0.10,max(float(Q[:,2].max()),0.11)+0.03,0.02); levels=[]; centres=[]
    for a in edges:
        band=Q[(Q[:,2]>=a)&(Q[:,2]<a+0.03)]
        if len(band)>4: levels.append(a+0.015); centres.append((band[:,:2].min(0)+band[:,:2].max(0))*0.5)
    if len(levels)>1:
        levels=np.array(levels); centres=np.array(centres); wanted=_leg_axis(side,levels); need=wanted-centres; need=need-need[0]
        blend=_smooth(0.10,0.16,Q[:,2]); Q[:,0]+=np.interp(Q[:,2],levels,need[:,0])*blend; Q[:,1]+=np.interp(Q[:,2],levels,need[:,1])*blend
    return Q,scale


def fit_boots(context,target,V,polys,body,flip,ease,log):
    split=_split_pair(V,polys); R=_boot_orientation(V[V[:,split[1]]<split[2]] if split else V,flip); Q=V@R.T
    single=split is None
    if single: sides=np.ones(len(Q))
    else:
        rotated=np.zeros(3); rotated[split[1]]=1.0; along=R@rotated; axis=int(np.argmax(np.abs(along)))
        # side only after the rotation: the left leg in DayZ is on +X
        sides=np.where(Q[:,axis]>(split[2]*along[axis]),1.0,-1.0)
        if axis!=0: sides=np.where(Q[:,0]>Q[:,0].mean(),1.0,-1.0)
    P=Q.copy(); scales=[]
    for side in (1.0,-1.0):
        sel=sides==side
        if not sel.any(): continue
        P[sel],scale=_seat_boot(Q[sel],body,side); scales.append(round(scale,3))
    fit.set_verts(target,P)
    if single:
        order=_mirror_copy(target); log['mirrored']=True; P=fit.get_verts(target); polys=[tuple(p.vertices) for p in target.data.polygons]; _order=order
    # the boot goes over the trouser leg: the gap must be enough for the tucked fabric
    cfg={'kind':'limb','gap':0.010+ease,'min_gap':0.008+ease*0.5,'tight':0.0,'sigma':0.012,'relax':12}
    P=fit.stage_conform(P,polys,body,cfg,'limb',rounds=4); P,_s=fit.stage_collide(P,polys,body,cfg,np.zeros(len(body.verts),bool),rounds=10)
    W,_w=fit.stage_weights(P,polys,body,'limb',{})
    fit.set_verts(target,P); fit.apply_weights(target,W,body.bones)
    log['scale']=scales; log['orient']=np.round(R,2).tolist()
    sd=np.ptp(P[:,1]); log['length_m']=round(float(sd),3)
    return P


# ---------------------------------------------------------------- hands

def _analyse_hand(V,polys):
    """Geodesic distance from the hem: the fingertips are its peaks, the finger root is where they merge."""
    ids,W=_weld(V); n=len(W); adjacency=[[] for _ in range(n)]; edge_count={}
    mapped=[tuple(ids[list(p)]) for p in polys]
    for face in mapped:
        for a,b in zip(face,face[1:]+face[:1]):
            if a==b: continue
            key=(a,b) if a<b else (b,a); edge_count[key]=edge_count.get(key,0)+1
    for a,b in edge_count:
        length=float(np.linalg.norm(W[a]-W[b])); adjacency[a].append((b,length)); adjacency[b].append((a,length))
    comp=fit._components(n,mapped); labels,counts=np.unique(comp,return_counts=True); main=comp==labels[np.argmax(counts)]
    diag=float(np.linalg.norm(W[main].max(0)-W[main].min(0)))
    # hem: the largest open loop; the finger openings of fingerless gloves are smaller
    border=[k for k,c in edge_count.items() if c==1 and main[k[0]]]; parent={}
    def find(a):
        parent.setdefault(a,a)
        while parent[a]!=a:
            parent[a]=parent[parent[a]]; a=parent[a]
        return a
    for a,b in border: parent[find(a)]=find(b)
    loops={}
    for v in list(parent): loops.setdefault(find(v),[]).append(v)
    seeds=None; best=0.12*diag
    for loop in loops.values():
        size=float(np.linalg.norm(W[loop].max(0)-W[loop].min(0)))
        if size>best: best=size; seeds=loop
    def dijkstra(start):
        d=np.full(n,np.inf); heap=[(0.0,int(s)) for s in start]
        for _d,s in heap: d[s]=0.0
        heapq.heapify(heap)
        while heap:
            dist,a=heapq.heappop(heap)
            if dist>d[a]: continue
            for b,length in adjacency[a]:
                if dist+length<d[b]: d[b]=dist+length; heapq.heappush(heap,(dist+length,b))
        return d
    if seeds is None:
        # closed model: the farthest pair, the hem is the wider of the two ends
        first=int(np.nonzero(main)[0][0]); d0=dijkstra([first]); a=int(np.argmax(np.where(np.isfinite(d0),d0,-1))); da=dijkstra([a]); b=int(np.argmax(np.where(np.isfinite(da),da,-1))); db=dijkstra([b])
        radius=da[b]*0.12; end_a=W[da<radius]; end_b=W[db<radius]
        wide_a=float(np.linalg.norm(end_a.max(0)-end_a.min(0))); wide_b=float(np.linalg.norm(end_b.max(0)-end_b.min(0)))
        seeds=np.nonzero(da<radius*0.5)[0].tolist() if wide_a>wide_b else np.nonzero(db<radius*0.5)[0].tolist()
    d=dijkstra(seeds); valid=np.isfinite(d); top=float(d[valid].max()); cuff=W[seeds].mean(0)
    # where the regions with peaks merge: the significance of a peak is the finger length
    owner=np.full(n,-1); root=list(range(n)); peak={}
    def group(a):
        while root[a]!=a:
            root[a]=root[root[a]]; a=root[a]
        return a
    found=[]
    for v in np.argsort(-np.where(valid,d,-1.0)):
        v=int(v)
        if not valid[v]: break
        groups={group(b) for b,_l in adjacency[v] if owner[b]>=0}
        owner[v]=v
        if not groups: peak[v]=v; continue
        winner=max(groups,key=lambda g:d[peak[g]])
        for other in groups-{winner}:
            found.append((float(d[peak[other]]-d[v]),peak[other],float(d[v]))); root[other]=winner
        root[v]=winner
    found=[item for item in found if item[0]>0.10*top]
    found.sort(key=lambda item:-item[0])
    tip_max=int(np.argmax(np.where(valid,d,-1.0)))
    if len(found)<4: return None
    found=found[:4]; bases=sorted(f[2] for f in found)
    # the longest finger has no merge point of its own: it starts at the highest saddle of its neighbours, otherwise its axis would go into the palm and it would take points of the adjacent finger
    tips=[(tip_max,float(bases[-1]))]+[(f[1],f[2]) for f in found]
    finger=np.full(n,-1); param=np.zeros(n); curves=[]
    for number,(tip,base) in enumerate(tips):
        region=[]; stack=[tip]; seen={tip}
        while stack:
            a=stack.pop(); region.append(a)
            for b,_l in adjacency[a]:
                if b not in seen and valid[b] and d[b]>base: seen.add(b); stack.append(b)
        region=np.array(region); t=(d[region]-base)/max(d[tip]-base,1e-9); finger[region]=number; param[region]=t
        bins=np.linspace(0.0,1.0,11); centre_t=[]; centre_p=[]
        for a,b in zip(bins,bins[1:]):
            k=(t>=a)&(t<b)
            if k.any(): centre_t.append(t[k].mean()); centre_p.append(W[region[k]].mean(0))
        if len(centre_t)<3: return None
        centre_t=np.array(centre_t); centre_p=np.array(centre_p)
        start=centre_p[0]-(centre_p[1]-centre_p[0])*centre_t[0]/max(centre_t[1]-centre_t[0],1e-6)
        curves.append(np.vstack((start,centre_p,W[tip])))
        curves[-1]=(np.concatenate(((0.0,),centre_t,(1.0,))),curves[-1])
    # finger by axis, not by distance from the hem: the underside of a finger is closer to the hem than the top and would otherwise stay on the palm
    fine=np.linspace(0.0,1.0,41); dense=[]; radii=[]
    for number,curve in enumerate(curves):
        path=np.stack([np.interp(fine,curve[0],curve[1][:,c]) for c in range(3)],axis=1); dense.append(path)
        region=np.nonzero(finger==number)[0]; near=np.linalg.norm(W[region][:,None,:]-path[None,:,:],axis=2); radii.append(float(np.median(near.min(1))))
    candidates=np.nonzero(valid)[0]; best=np.full(len(candidates),np.inf); owner_f=np.full(len(candidates),-1); owner_t=np.zeros(len(candidates))
    for number,path in enumerate(dense):
        near=np.linalg.norm(W[candidates][:,None,:]-path[None,:,:],axis=2); index=np.argmin(near,axis=1); dist=near[np.arange(len(candidates)),index]
        # same reach for all fingers: a finger with a region reaching into the palm would otherwise take the neighbours' points
        take=(dist<min(radii[number],float(np.median(radii)))*3.0)&(index>1)&(dist<best)
        best[take]=dist[take]; owner_f[take]=number; owner_t[take]=fine[index[take]]
    finger[candidates]=owner_f; param[candidates]=owner_t
    # the thumb is at the edge of the row of roots: a bigger gap to its neighbour, the root closer to the hem and a different direction than the others
    roots=np.array([curves[i][1][0] for i in range(5)]); middle=roots.mean(0); _u,_s,vt=np.linalg.svd(roots-middle,full_matrices=False); along=(roots-middle)@vt[0]; ranked=np.argsort(along)
    size=max(float(np.ptp(along)),1e-9); heading=np.array([_unit(curves[i][1][-1]-curves[i][1][0]) for i in range(5)]); scores={}
    for end,near in ((ranked[0],ranked[1]),(ranked[-1],ranked[-2])):
        others=[i for i in range(5) if i!=end]; turned=math.acos(float(np.clip(heading[end]@_unit(heading[others].mean(0)),-1.0,1.0)))
        depth=(float(np.mean([tips[i][1] for i in others]))-tips[end][1])/max(top,1e-9)
        scores[int(end)]=abs(along[end]-along[near])/size+turned*0.6+depth*2.0
    thumb=max(scores,key=scores.get); rest=[i for i in range(5) if i!=thumb]
    knuckle=roots[rest].mean(0); L=_unit(knuckle-cuff)
    toward=roots[thumb]-knuckle; toward=toward-L*(toward@L)
    rest.sort(key=lambda i:-(roots[i]-knuckle)@_unit(toward))
    order=[thumb]+rest; lookup=np.zeros(5,int); lookup[order]=np.arange(5)
    has=finger>=0; finger[has]=lookup[finger[has]]; curves=[curves[i] for i in order]
    return {'ids':ids,'W':W,'finger':finger[ids],'t':param[ids],'curves':curves,'cuff':cuff,'main':main[ids],'distance':d[ids]}


def _hand_frame(curves,cuff):
    roots=np.array([c[1][0] for c in curves]); tips=np.array([c[1][-1] for c in curves]); knuckle=roots[1:].mean(0)
    L=_unit(knuckle-cuff); W=roots[1]-roots[4]; W=_unit(W-L*(W@L)); N=np.cross(L,W)
    score=float(((tips[1:]-knuckle)@N).sum()+2.0*(tips[0]-knuckle)@N); size=max(float(np.linalg.norm(tips[2]-cuff)),1e-9)
    return {'L':L,'W':W,'N':N,'knuckle':knuckle,'chirality':1.0 if score>0 else -1.0,'strength':abs(score)/size,'spread':float(np.linalg.norm(roots[1]-roots[4]))}


def _rig_curves(rig,side):
    """DayZ finger curves from where the finger leaves the palm (40 % of the first segment) to the tip."""
    flip=np.array((side,1.0,1.0)); out=[]; joints_t=[]
    for name in FINGERS:
        J=np.array(rig[name])*flip
        # the root on the mesh is where the finger separates from the palm: for the thumb only after the first joint
        web=J[1]+(J[2]-J[1])*0.25 if name=='thumb' else J[0]+(J[1]-J[0])*0.4
        points=np.vstack((web,J[2:])) if name=='thumb' else np.vstack((web,J[1:])); lengths=np.linalg.norm(np.diff(points,axis=0),axis=1); t=np.concatenate(((0.0,),np.cumsum(lengths)))/lengths.sum()
        out.append((t,points)); joints_t.append(t[1:3] if len(t)>3 else np.array((0.0,t[1])))
    return out,joints_t,float(np.mean([np.linalg.norm(np.diff(c[1],axis=0),axis=1).sum() for c in out[1:]]))


def _smooth_curve(curve,grid,degree=3):
    """Smooth finger axis: centres from a coarse mesh are zigzag and would twist the finger."""
    t,points=curve; degree=min(degree,len(t)-1)
    return np.stack([np.polyval(np.polyfit(t,points[:,c],degree),grid) for c in range(3)],axis=1)


def _body_hand(body,side,rig):
    """The joints determine the finger and direction, the centre and thickness are measured on the body: the glove then really wraps the finger."""
    bone=body.bone_index['lefthand' if side>0 else 'righthand']; points=body.verts[np.argmax(body.weights,axis=1)==bone]
    flip=np.array((side,1.0,1.0)); rig_curves=_rig_curves(rig,side)[0]; distance=[]
    for name in FINGERS:
        J=np.array(rig[name])*flip; distance.append(np.min([_segment_distance(points,J[i],J[i+1]) for i in range(1,3)],axis=0))
    distance=np.array(distance); nearest=np.argmin(distance,axis=0); curves=[]; radius=[]; grid=np.linspace(0.0,1.0,13)
    for number in range(5):
        members=points[(nearest==number)&(distance[number]<0.022)]; path=_curve_at(rig_curves[number],grid); centres=path.copy()
        for i in range(len(grid)):
            tangent=_unit(path[min(i+1,12)]-path[max(i-1,0)]); offset=(members-path[i])@tangent; slab=members[np.abs(offset)<0.008]
            if len(slab)<3: continue
            # centre of the cross-section outline; the mean would pull towards the denser side of the mesh
            helper=_unit(np.cross(tangent,(0.0,0.0,1.0)) if abs(tangent[2])<0.9 else np.cross(tangent,(1.0,0.0,0.0))); other=np.cross(tangent,helper)
            a=slab@helper; b=slab@other; centres[i]=path[i]+helper*((a.min()+a.max())*0.5-path[i]@helper)+other*((b.min()+b.max())*0.5-path[i]@other)
        smooth=_smooth_curve((grid,centres),grid,3); curves.append((grid,smooth))
        reach=np.linalg.norm(members[:,None,:]-smooth[None,:,:],axis=2).min(1) if len(members) else np.zeros(1); radius.append(float(np.median(reach)) if len(members) else 0.009)
    return {'curves':curves,'cuff':np.array(rig['wrist'])*flip,'radius':radius}


def _curve_at(curve,t):
    return np.stack([np.interp(t,curve[0],curve[1][:,c]) for c in range(3)],axis=-1)


def _transport(points,N):
    """Arms along the curve: the initial normal is carried over without needless twisting."""
    frames=[]; tangent=None; normal=None
    for i in range(len(points)):
        next_t=_unit(points[min(i+1,len(points)-1)]-points[max(i-1,0)])
        if tangent is None: normal=_unit(N-next_t*(N@next_t))
        else: normal=_unit(_rotation_between(tangent,next_t)@normal)
        tangent=next_t; frames.append(np.stack((tangent,normal,np.cross(tangent,normal)),axis=1))
    return frames


def _linked_edges(polys,ids):
    """Mesh edges where points split by two textures share neighbours: downloaded models are often cut like this and the mesh would open there."""
    edges=fit._edges(polys); counts=np.bincount(ids)
    if (counts<=1).all(): return edges
    groups={}
    for vertex,key in enumerate(ids):
        if counts[key]>1: groups.setdefault(int(key),[]).append(vertex)
    out=set()
    for a,b in edges:
        for x in groups.get(int(ids[a]),(int(a),)):
            for y in groups.get(int(ids[b]),(int(b),)):
                if x!=y: out.add((min(x,y),max(x,y)))
    return np.array(sorted(out),dtype=edges.dtype)


def _snap(values,ids):
    """Points of one place to the same value."""
    total=np.zeros((ids.max()+1,)+values.shape[1:]); np.add.at(total,ids,values); count=np.bincount(ids).astype(float)
    return (total/count.reshape((-1,)+(1,)*(values.ndim-1)))[ids]


def _unit_rows(A):
    return A/np.maximum(np.linalg.norm(A,axis=1,keepdims=True),1e-9)


def _smooth_values(values,edges,mask,iterations,factor=1.0):
    """Values on the mesh: each point from mask approaches the average of its neighbours, the others hold. Without mask[edge] the neighbour is not counted."""
    out=np.array(values,float); wide=out.ndim==2; touched=edges[mask[edges[:,0]]|mask[edges[:,1]]]
    count=np.bincount(touched.ravel(),minlength=len(out)).astype(float); count[count==0]=1.0; shape=(-1,1) if wide else (-1,)
    for _ in range(iterations):
        total=np.zeros_like(out); np.add.at(total,touched[:,0],out[touched[:,1]]); np.add.at(total,touched[:,1],out[touched[:,0]])
        out[mask]+=((total/count.reshape(shape)-out)*factor)[mask]
    return out


def _along_curve(points,curve):
    """Continuous position on the curve 0..1 and the distance from it: the nearest point on its segments."""
    start=curve[:-1]; ab=curve[1:]-start; rel=points[:,None,:]-start[None,:,:]; part=np.clip((rel*ab[None,:,:]).sum(2)/np.maximum((ab*ab).sum(1),1e-12)[None,:],0.0,1.0)
    gap=((rel-part[:,:,None]*ab[None,:,:])**2).sum(2); k=np.argmin(gap,axis=1); row=np.arange(len(points))
    return (k+part[row,k])/float(len(start)),np.sqrt(gap[row,k])


def _ring_centres(points,u,stop,bands=7):
    """Geometric median of a cross-section along the finger: independent of rotation and stray points do not pull it away."""
    edges=np.linspace(0.1,stop,bands+1); keys=[]; values=[]
    for low,high in zip(edges,edges[1:]):
        ring=points[(u>=low)&(u<high)]
        if len(ring)<5: continue
        c=ring.mean(0)
        for _ in range(12):
            w=1.0/np.maximum(np.linalg.norm(ring-c,axis=1),1e-9); c=(ring*w[:,None]).sum(0)/w.sum()
        keys.append((low+high)*0.5); values.append(c)
    if len(keys)<2: return np.zeros_like(points)
    keys=np.array(keys); values=np.array(values)
    # smooth course along the finger: no jump between cross-sections
    fit_=np.polyfit(keys,values,min(2,len(keys)-1))
    return np.stack([np.polyval(fit_[:,c],np.clip(u,keys[0],keys[-1])) for c in range(2)],axis=1)


def _finger_table(T,frames,cast,stop,rows=22,cols=24):
    """Radius of the body finger around its axis: rows along the finger, columns around; mesh faces are smoothed."""
    table=np.full((rows,cols),np.nan); count=len(T)-1
    for a,u in enumerate(np.linspace(0.0,stop,rows)):
        pos=u*count; low=min(int(pos),count-1); mix=pos-low; origin=T[low]*(1.0-mix)+T[low+1]*mix; F=frames[low]*(1.0-mix)+frames[low+1]*mix
        for b,angle in enumerate(np.linspace(0.0,2.0*math.pi,cols,endpoint=False)):
            d=_unit(F[:,1]*math.cos(angle)+F[:,2]*math.sin(angle)); hit=cast(Vector(origin+d*0.035),Vector(-d),0.06)
            if hit[0] is not None: table[a,b]=0.035-hit[3]
    typical=float(np.nanmedian(table)) if np.isfinite(table).any() else 0.009
    table=np.where(np.isfinite(table),table,typical); table=np.clip(table,0.002,typical*1.5)
    for _ in range(3):
        table=(np.roll(table,1,axis=1)+2.0*table+np.roll(table,-1,axis=1))*0.25
        up=np.vstack((table[:1],table[:-1])); down=np.vstack((table[1:],table[-1:])); table=(up+2.0*table+down)*0.25
    return table


def _tube_fingers(V,info,palm,goals,rig_curves,rig_frame,src,polys,trees,thickness):
    """A finger as a smooth sleeve onto the DayZ finger, the root is computed as a smooth fill between the finger and the palm.

    Continuous position along the axis and smoothed radius: no steps, no body faces. No jump between the finger and the palm
    where the mesh would tear."""
    edges=_linked_edges(polys,info['ids']); grid=np.linspace(0.0,1.0,81); finger=info['finger']; stop=0.86; main=info['main']
    param=np.zeros(len(V)); anchor=np.zeros(len(V),bool); D=np.zeros_like(V)
    for number in range(5):
        sel=np.nonzero(finger==number)[0]
        if not len(sel) or trees[number] is None: continue
        inside=np.zeros(len(V),bool); inside[sel]=True; own=edges[inside[edges[:,0]]&inside[edges[:,1]]]
        S=_smooth_curve(info['curves'][number],grid); T=_smooth_curve(rig_curves[number],grid); Fb=np.array(_transport(T,rig_frame['N']))
        u,_reached=_along_curve(V[sel],S)
        Fa=np.array(_transport(S,src['N']))
        held=np.minimum(u,stop); pos=held*80.0; low=np.minimum(pos.astype(int),79); mix=(pos-low)[:,None]
        Sp=S[low]*(1.0-mix)+S[low+1]*mix; Tp=T[low]*(1.0-mix)+T[low+1]*mix; A=Fa[low]*(1.0-mix[:,:,None])+Fa[low+1]*mix[:,:,None]; B=Fb[low]*(1.0-mix[:,:,None])+Fb[low+1]*mix[:,:,None]
        local=np.einsum('ij,ijk->ik',V[sel]-Sp,A); local[u<stop,0]=0.0
        # centre of the finger cross-section in its own plane: rays then always go all the way around, even when the source axis lies off-centre
        local[:,1:]-=_ring_centres(local[:,1:],held,stop)
        # the tip is a hemisphere on the axis: the source may be elongated or off-axis and the finger would end in a pointed wedge
        cap_ids=np.nonzero(u>=stop)[0]
        if len(cap_ids)>2:
            apex=local[cap_ids[np.argmax(local[cap_ids,0])]].copy(); height=max(float(apex[0]),1e-9); level=np.clip(local[cap_ids,0]/height,0.0,1.0)
            local[cap_ids,1:]-=apex[1:]*level[:,None]
            ring=float(np.median(np.linalg.norm(local[(u>0.6)&(u<stop),1:],axis=1))) if ((u>0.6)&(u<stop)).any() else height
            local[cap_ids,0]*=ring/height
        rho=np.linalg.norm(local,axis=1); direction=np.einsum('ijk,ik->ij',B,local)/np.maximum(rho,1e-9)[:,None]
        full=np.zeros((len(V),3)); full[sel]=direction; full=_smooth_values(full,own,inside,12,0.5); direction=_unit_rows(full[sel])
        # finger shape entirely from the body: radius around the axis as a smooth table, the source determines only the position of points on the finger
        table=_finger_table(T,Fb,trees[number].ray_cast,stop)
        turn=np.arctan2((direction*B[:,:,2]).sum(1),(direction*B[:,:,1]).sum(1))%(2.0*math.pi)
        rows=np.clip(held/stop,0.0,1.0)*(table.shape[0]-1); r0=np.minimum(rows.astype(int),table.shape[0]-2); fr=rows-r0
        cols=turn/(2.0*math.pi)*table.shape[1]; c0=cols.astype(int)%table.shape[1]; c1=(c0+1)%table.shape[1]; fc=cols-np.floor(cols)
        reach=(table[r0,c0]*(1.0-fc)+table[r0,c1]*fc)*(1.0-fr)+(table[r0+1,c0]*(1.0-fc)+table[r0+1,c1]*fc)*fr
        # tip: a ray from outside, the table ends at the last segment
        cap=np.nonzero(u>=stop)[0]; cast=trees[number].ray_cast
        for i in cap:
            hit=cast(Vector(Tp[i]+direction[i]*0.035),Vector(-direction[i]),0.06)
            if hit[0] is not None: reach[i]=min(0.035-hit[3],float(table[-1].max())*1.1)
        value=np.zeros(len(V)); value[sel]=reach; soft=_smooth_values(value,own,inside,10,0.6)[sel]
        own_size=max(float(np.median(rho)),1e-6)
        D[sel]=Tp+direction*(soft+thickness)[:,None]-palm[sel]; param[sel]=u
        anchor[sel]=(u>0.10)&(rho<own_size*2.2)
    # the palm stays out of the vicinity of the roots; everything between is a smooth fill
    near_root=np.min(np.linalg.norm(palm[:,None,:]-goals[None,:,:],axis=2),axis=1)<0.022
    anchor|=(finger<0)&~near_root; anchor|=~main; free=~anchor
    D=_smooth_values(D,edges,free,500)
    return palm+D,param,anchor,free


def _deform_hand(V,info,rig_curves,rig_frame,wrist,forearm,polys,trees,thickness):
    """Palm rigidly onto the DayZ hand, fingers along the DayZ curves; returns the new position and scale."""
    src=_hand_frame(info['curves'],info['cuff']); lengths=[np.linalg.norm(np.diff(c[1],axis=0),axis=1).sum() for c in info['curves'][1:]]
    rig_len=[np.linalg.norm(np.diff(c[1],axis=0),axis=1).sum() for c in rig_curves[1:]]
    scale=float(np.mean(np.array(rig_len)/np.maximum(lengths,1e-9)))
    Fs=np.stack((src['L'],src['W'],src['N']),axis=1); Ft=np.stack((rig_frame['L'],rig_frame['W'],rig_frame['N']),axis=1)
    if src['chirality']!=rig_frame['chirality']: pass
    widen=float(np.clip(rig_frame['spread']/max(src['spread']*scale,1e-9),0.8,1.25))
    def palm_map(points):
        local=(points-src['knuckle'])@Fs*scale; local[...,1]*=widen
        return local,rig_frame['knuckle']+local@Ft.T
    coords,palm=palm_map(V)
    # beyond the wrist the hem points along the forearm
    behind=float(-np.linalg.norm(rig_frame['knuckle']-wrist)); axis=Ft[:,0]; turn=_rotation_between(axis,_unit(wrist-forearm))
    bent=wrist+(palm-wrist)@turn.T; blend=_smooth(0.0,0.05,behind-coords[:,0])[:,None]; palm=palm*(1.0-blend)+bent*blend
    # the palm around the finger roots is gently moved onto the DayZ joints: the finger then comes out where it should and nothing tears
    starts=np.array([_smooth_curve(c,np.zeros(1))[0] for c in info['curves']]); goals=np.array([_smooth_curve(c,np.zeros(1))[0] for c in rig_curves])
    placed=palm_map(starts)[1]; moved=goals-placed
    near=np.exp(-((palm[:,None,:]-placed[None,:,:])**2).sum(2)/(2.0*0.024**2)); total=near.sum(1,keepdims=True)
    palm=palm+(near@moved)/np.maximum(total,1e-9)*np.minimum(total,1.0)
    P,param,anchor,free=_tube_fingers(V,info,palm,goals,rig_curves,rig_frame,src,polys,trees,thickness)
    return P,scale,src,param,anchor,free


def _attach_pieces(P,V,polys,main):
    """Separate hand pieces go rigidly with the nearest spot of the main mesh."""
    if main.all(): return P,0
    ids=np.nonzero(main)[0]; faces=[f for f in polys if main[f[0]]]; tree=_safe_tree([tuple(p) for p in V],faces,all_triangles=False,epsilon=0.0)
    other=np.nonzero(~main)[0]; local=np.full(len(V),-1); local[other]=np.arange(len(other)); pieces=fit._components(len(other),[tuple(local[list(f)]) for f in polys if not main[f[0]]]); moved=0
    for piece in np.unique(pieces):
        sel=other[pieces==piece]; a=[]; b=[]
        for index in sel:
            _loc,_n,face,_d=tree.find_nearest(Vector(V[index]))
            if face is None: continue
            vertices=list(faces[face]); a.append(V[vertices].mean(0)); b.append(P[vertices].mean(0))
        if not a: continue
        a=np.array(a); b=np.array(b); ca=a.mean(0); cb=b.mean(0); u,_s,vt=np.linalg.svd((a-ca).T@(b-cb)); d=np.sign(np.linalg.det(vt.T@u.T)); R=vt.T@np.diag((1.0,1.0,d))@u.T
        scale=float(np.sqrt(((b-cb)**2).sum()/max(((a-ca)**2).sum(),1e-12))) if len(a)>2 else 1.0
        P[sel]=cb+(V[sel]-ca)@R.T*scale; moved+=1
    return P,moved


def _rigid_hand(V,side,rig):
    """Without recognized fingers (mitten, bad mesh): the whole piece by length and direction onto the hand."""
    flip=np.array((side,1.0,1.0)); wrist=np.array(rig['wrist'])*flip; tip=np.array(rig['middle'][-1])*flip
    centre=V.mean(0); _u,_s,vt=np.linalg.svd(V-centre,full_matrices=False); axis=vt[0]
    h=(V-centre)@axis
    if (h>0).sum()>(h<0).sum(): axis=-axis; h=-h
    goal=tip-wrist; scale=float(np.linalg.norm(goal))/max(np.ptp(h),1e-9); R=_rotation_between(axis,goal)
    return (wrist+goal*0.5)+((V-centre)@R.T)*scale,scale


def _segment_distance(P,a,b):
    ab=b-a; t=np.clip((P-a)@ab/max(float(ab@ab),1e-12),0.0,1.0)
    return np.linalg.norm(P-(a+t[:,None]*ab),axis=1)


def _hug_palm(P,polys,body,finger,t,palm_gap,cuff_gap,rounds=8):
    """Palm and cuff onto the hand: the source is often bulky, the reference is 2-4 mm from the hand. Small relief stays."""
    Q=P.copy(); grid=fit.Grid(Q,0.005); hand=[body.bone_index[n] for n in ('lefthand','righthand')]
    # finger root together with the palm, otherwise a step would form between them
    move=np.where(finger<0,1.0,1.0-_smooth(0.15,0.35,t))
    for _ in range(rounds):
        sd,nrm,_near,poly=body.query(Q); on_hand=np.isin(body.poly_bone[poly],hand)
        limit=np.where(on_hand,palm_gap,cuff_gap); excess=np.maximum(sd-limit,0.0)*move
        if not excess.any(): break
        field,_c=grid.smooth_at(Q,nrm*excess[:,None],np.where(excess>0,1.0,0.05),0.008)
        Q=Q-field*move[:,None]*0.85
    # after the transfer nothing may stay under the skin
    sd,nrm,_near,_poly=body.query(Q); low=(sd<0.0012)&(move>0.5); Q[low]+=nrm[low]*(0.0012-sd[low])[:,None]
    for _ in range(2):
        delta=fit._relax_delta(Q,polys,iterations=2,factor=0.3); Q+=delta*move[:,None]
    return Q


def _finger_trees(body,side,rig):
    """Each body finger separately: a ray from the finger axis must not end on the adjacent one."""
    prefix='left' if side>0 else 'right'; own=np.argmax(body.weights,axis=1)==body.bone_index[prefix+'hand']; index=np.nonzero(own)[0]; flip=np.array((side,1.0,1.0)); distance=[]
    for name in FINGERS:
        J=np.array(rig[name])*flip; distance.append(np.min([_segment_distance(body.verts[index],J[i],J[i+1]) for i in range(0 if name=='thumb' else 1,3)],axis=0))
    distance=np.array(distance); label=np.full(len(body.verts),-1); label[index]=np.argmin(distance,axis=0); trees=[]
    for number in range(5):
        faces=[p for p in body.polys if any(label[v]==number for v in p) and all(own[v] for v in p)]
        trees.append(_safe_tree([tuple(v) for v in body.verts],faces,all_triangles=False,epsilon=0.0) if faces else None)
    return trees


def _fold_faces(Q,tris,edges,count):
    """Faces turned against their surroundings: teeth and folds on the surface. Returns their mask."""
    n=np.cross(Q[tris[:,1]]-Q[tris[:,0]],Q[tris[:,2]]-Q[tris[:,0]]); normal=np.zeros_like(Q)
    for c in range(3): np.add.at(normal,tris[:,c],n)
    for _ in range(6):
        total=np.zeros_like(Q); np.add.at(total,edges[:,0],normal[edges[:,1]]); np.add.at(total,edges[:,1],normal[edges[:,0]]); normal=normal+total/count[:,None]
    normal=_unit_rows(normal); unit=_unit_rows(n)
    return (unit*_unit_rows(normal[tris].sum(1))).sum(1)<0.25


def _unfold(Q,polys,edges,count,body,gap,log=None):
    """Folded faces and their surroundings are straightened and returned to the hand surface; the rest of the surface does not move."""
    tris=np.array([(p[0],p[i],p[i+1]) for p in polys for i in range(1,len(p)-1)]); first=None; hand=[body.bone_index[n] for n in ('lefthand','righthand')]; touched=np.zeros(len(Q),bool)
    for cycle in range(4):
        for _ in range(16):
            bad=_fold_faces(Q,tris,edges,count); amount=int(bad.sum())
            if first is None: first=amount
            if not amount: break
            move=np.zeros(len(Q),bool); move[tris[bad].ravel()]=True
            for _grow in range(2):
                wider=move.copy(); wider[edges[:,0]]|=move[edges[:,1]]; wider[edges[:,1]]|=move[edges[:,0]]; move=wider
            touched|=move; Q=_smooth_values(Q,edges,move,3,0.7)
        if cycle==3 or not touched.any(): break
        # straightening pulls the surface inward: the corrected spot back onto the hand, only partly, so it does not fold again
        sd,nrm,_near,poly=body.query(Q); back=touched&np.isin(body.poly_bone[poly],hand)&(np.abs(sd)<0.03)
        Q=Q.copy(); Q[back]-=nrm[back]*(sd[back]-gap)[:,None]*0.6
    if log is not None: log['folds']=(first,int(_fold_faces(Q,tris,edges,count).sum()),int(touched.sum()))
    return Q


def _settle_fingers(P,fitted,polys,finger,anchor,free,body,gap,ids,param,log=None):
    """Fingers back onto their sleeve, the root again as a fill. Then a smooth surface: the detail is carried by the texture, as in vanilla."""
    edges=_linked_edges(polys,ids); D=P-fitted; D[anchor&(finger>=0)]=0.0; Q=fitted+_smooth_values(D,edges,free,300)
    Q=_smooth_values(Q,edges,free,10,0.5)
    count=np.bincount(edges.ravel(),minlength=len(Q)).astype(float); count[count==0]=1.0; weight=np.where((finger>=0)|free,1.0,0.5)
    # alternating back and forth: edges vanish and the finger does not narrow
    for step in range(24):
        avg=np.stack([np.bincount(edges[:,0],Q[edges[:,1],c],len(Q))+np.bincount(edges[:,1],Q[edges[:,0],c],len(Q)) for c in range(3)],axis=1)/count[:,None]
        Q=Q+(avg-Q)*(0.45 if step%2==0 else -0.47)*weight[:,None]
    Q=_onto_hand(Q,edges,count,body,gap,free|((finger>=0)&(param<0.35)))
    return _snap(_unfold(Q,polys,edges,count,body,gap,log),ids)


def _onto_hand(Q,edges,count,body,gap,roots,rounds=4):
    """Glove surface onto the DayZ hand surface at fabric thickness: the hand shape is then directly the body shape.

    At the finger roots the points are first spread over the surface, since crowded ones would fold over. Body faces are smoothed."""
    hand=[body.bone_index[n] for n in ('lefthand','righthand')]
    def average(X):
        return np.stack([np.bincount(edges[:,0],X[edges[:,1],c],len(X))+np.bincount(edges[:,1],X[edges[:,0],c],len(X)) for c in range(3)],axis=1)/count[:,None]
    # a finer mesh needs more steps over the same piece of surface
    steps=int(np.clip(len(Q)/3000.0,1,4))
    for _ in range(rounds):
        sd,nrm,_near,poly=body.query(Q)
        # the cuff keeps its own offset, only the hand is concerned
        moved=np.isin(body.poly_bone[poly],hand)&(np.abs(sd)<0.03); Q=Q.copy(); Q[moved]-=(nrm[moved]*(sd[moved]-gap)[:,None])*0.8
        spread=moved&roots
        for _step in range(10*steps):
            delta=average(Q)-Q; delta-=nrm*(delta*nrm).sum(1,keepdims=True); Q[spread]+=delta[spread]*0.6
        for step in range(8*steps):
            Q=Q+(average(Q)-Q)*(0.45 if step%2==0 else -0.47)*moved[:,None]
    return Q


def _hand_armature(rig,side,prefix):
    """Temporary DayZ hand skeleton: the hand and three segments of each finger, same names as in the game."""
    flip=np.array((side,1.0,1.0)); data=bpy.data.armatures.new('dmt_hand'); arm=bpy.data.objects.new('dmt_hand',data); bpy.context.scene.collection.objects.link(arm)
    previous=bpy.context.view_layer.objects.active; bpy.context.view_layer.objects.active=arm; bpy.ops.object.mode_set(mode='EDIT')
    hand=data.edit_bones.new(prefix+'hand'); hand.head=Vector(np.array(rig['wrist'])*flip); hand.tail=Vector(np.array(rig['middle'][0])*flip)
    for name in FINGERS:
        J=np.array(rig[name])*flip; parent=hand
        for i in (1,2,3):
            bone=data.edit_bones.new(f'{prefix}hand{name}{i}'); bone.head=Vector(J[i-1]); bone.tail=Vector(J[i]); bone.parent=parent; bone.use_connect=False; parent=bone
    bpy.ops.object.mode_set(mode='OBJECT'); bpy.context.view_layer.objects.active=previous
    return arm


def _heat_weights(P,polys,members,rig,side,prefix):
    """Blender automatic weights (heat from the bone) on one hand: smooth in the web and between segments, independent of the source mesh."""
    local=np.full(len(P),-1); local[members]=np.arange(len(members)); faces=[tuple(local[list(f)]) for f in polys if (local[list(f)]>=0).all()]
    me=bpy.data.meshes.new('dmt_glove_heat'); me.from_pydata([tuple(p) for p in P[members]],[],faces); me.update(); obj=bpy.data.objects.new('dmt_glove_heat',me); bpy.context.scene.collection.objects.link(obj)
    arm=_hand_armature(rig,side,prefix); names=[prefix+'hand']+[f'{prefix}hand{n}{i}' for n in FINGERS for i in (1,2,3)]; out=None
    try:
        for other in bpy.context.selected_objects: other.select_set(False)
        obj.select_set(True); arm.select_set(True); previous=bpy.context.view_layer.objects.active; bpy.context.view_layer.objects.active=arm
        bpy.ops.object.parent_set(type='ARMATURE_AUTO'); bpy.context.view_layer.objects.active=previous
        W=np.zeros((len(members),len(names))); index={n:i for i,n in enumerate(names)}
        for v in me.vertices:
            for g in v.groups:
                name=obj.vertex_groups[g.group].name
                if name in index: W[v.index,index[name]]=g.weight
        total=W.sum(1)
        if (total>0).mean()>0.9:
            W[total<=0,0]=1.0; out=W/np.maximum(W.sum(1,keepdims=True),1e-9)
    finally:
        bpy.data.objects.remove(obj); bpy.data.meshes.remove(me); data=arm.data; bpy.data.objects.remove(arm); bpy.data.armatures.remove(data)
    return out,names


def _glove_weights(P,polys,body,side,finger,t,rig,free,ids):
    """Body weights for the cuff and forearm; the hand share is split into the hand and finger segments by automatic weights from the DayZ hand skeleton."""
    W,_log=fit.stage_weights(P,polys,body,'limb',{})
    names=list(body.bones)
    for prefix in ('left','right'):
        for name in FINGERS:
            names+=[f'{prefix}hand{name}{i}' for i in (1,2,3)]
        names.append(f'{prefix}handring')
    index={n:i for i,n in enumerate(names)}; out=np.zeros((len(P),len(names))); out[:,:W.shape[1]]=W
    for hand in (1.0,-1.0):
        sel=np.nonzero(side==hand)[0]
        if not len(sel): continue
        prefix='left' if hand>0 else 'right'; heat,heat_names=_heat_weights(P,polys,sel,rig,hand,prefix)
        if heat is None: continue
        cols=[index[n] for n in heat_names]; share=out[sel,index[prefix+'hand']].copy()
        # fingers belong wholly to the hand, even if the body near the tip weights slightly to the forearm
        share=np.where(finger[sel]>=0,1.0,share); rest=out[sel]*(1.0-share)[:,None]/np.maximum(out[sel].sum(1,keepdims=True)-share[:,None],1e-9)*(out[sel].sum(1,keepdims=True)>share[:,None]+1e-6)
        rest[:,index[prefix+'hand']]=0.0; mixed=rest; mixed[:,cols]+=heat*share[:,None]; out[sel]=mixed
    out=_snap(_smooth_values(out,_linked_edges(polys,ids),free,10,0.5),ids)
    return fit._top_k_normalize(out,threshold=0.03),names


def _densify(target,V,polys,hands,log):
    """Sparse mesh: fingers would be unrecognizable and the joints would have nowhere to bend. Subdivision keeps the shape and texture."""
    rounds=0
    while len(V)/hands<HAND_MIN_VERTS and rounds<2:
        bm=bmesh.new(); bm.from_mesh(target.data); bmesh.ops.subdivide_edges(bm,edges=bm.edges[:],cuts=1,use_grid_fill=True); bm.to_mesh(target.data); bm.free(); target.data.update()
        V=fit.get_verts(target); polys=[tuple(p.vertices) for p in target.data.polygons]; rounds+=1
    if rounds: log['densified']=rounds
    return V,polys


def _drop_vertices(target,keep):
    """Keeps only the selected points; the order of the rest does not change."""
    bm=bmesh.new(); bm.from_mesh(target.data); bm.verts.ensure_lookup_table(); bmesh.ops.delete(bm,geom=[v for v in bm.verts if not keep[v.index]],context='VERTS'); bm.to_mesh(target.data); bm.free(); target.data.update()
    return fit.get_verts(target),[tuple(p.vertices) for p in target.data.polygons]


def fit_gloves(context,target,V,polys,body,flip,ease,log):
    rig=_load_rig(); split=_split_pair(V,polys)
    V,polys=_densify(target,V,polys,2 if split else 1,log)
    if split: split=_split_pair(V,polys)
    if split: groups=[np.nonzero(V[:,split[1]]>split[2])[0],np.nonzero(V[:,split[1]]<=split[2])[0]]
    else: groups=[np.arange(len(V))]
    results=[]
    for group in groups:
        local=np.full(len(V),-1); local[group]=np.arange(len(group)); faces=[tuple(local[list(f)]) for f in polys if (local[list(f)]>=0).all()]
        info=_analyse_hand(V[group],faces); results.append((group,faces,info))
    # one hand cannot be recognized: the other is mirrored, better than a deformed piece
    if len(results)==2 and (results[0][2] is None)!=(results[1][2] is None):
        good=results[0] if results[0][2] is not None else results[1]; keep=np.zeros(len(V),bool); keep[good[0]]=True
        V,polys=_drop_vertices(target,keep); split=None; results=[(np.arange(len(V)),polys,_analyse_hand(V,polys))]; log['mirrored_bad_hand']=True
    # side by chirality; when the shape does not decide it, the position in the model does
    hands={side_:_body_hand(body,side_,rig) for side_ in (1.0,-1.0)}
    rig_left=_hand_frame(hands[1.0]['curves'],hands[1.0]['cuff']) if hands[1.0] else _hand_frame(_rig_curves(rig,1.0)[0],np.array(rig['wrist'])); sides=[]
    for group,_faces,info in results:
        chosen=None
        if info is not None:
            frame=_hand_frame(info['curves'],info['cuff'])
            if frame['strength']>0.15: chosen=1.0 if frame['chirality']==rig_left['chirality'] else -1.0
        sides.append(chosen)
    if len(sides)==2 and (sides[0] is None or sides[0]==sides[1]):
        # the pair must be left and right: the less certain hand follows the position
        positions=[float(V[g[0]][:,0].mean()) if False else float(V[g,0].mean()) for g,_f,_i in results]
        sides=[1.0,-1.0] if positions[0]>positions[1] else [-1.0,1.0]
        if flip: sides=[-sides[0],-sides[1]]
    elif len(sides)==1 and sides[0] is None: sides=[1.0]
    elif len(sides)==2 and sides[1] is None: sides[1]=-sides[0]
    P=V.copy(); side=np.zeros(len(V)); finger=np.full(len(V),-1); param=np.zeros(len(V)); anchor=np.ones(len(V),bool); free=np.zeros(len(V),bool); done=[]; ids=_weld(V)[0]
    for (group,faces,info),hand in zip(results,sides):
        side[group]=hand; flip_side=np.array((hand,1.0,1.0)); wrist=np.array(rig['wrist'])*flip_side; forearm=np.array(rig['forearm'])*flip_side
        if info is None:
            P[group],scale=_rigid_hand(V[group],hand,rig); done.append({'side':hand,'fingers':False,'scale':round(scale,3)}); continue
        shape=hands[hand]
        curves=shape['curves'] if shape else _rig_curves(rig,hand)[0]; frame=_hand_frame(curves,shape['cuff'] if shape else wrist)
        Q,scale,src,u,fixed,loose=_deform_hand(V[group],info,curves,frame,wrist,forearm,faces,_finger_trees(body,hand,rig),0.0012+ease); Q,pieces=_attach_pieces(Q,V[group],faces,info['main'])
        P[group]=Q; finger[group]=info['finger']; param[group]=u; anchor[group]=fixed; free[group]=loose
        done.append({'side':hand,'fingers':True,'scale':round(scale,3),'pieces':pieces,'palm_evidence':round(src['strength'],2)})
    fit.set_verts(target,P)
    if not split:
        order=_mirror_copy(target); log['mirrored']=True; P=fit.get_verts(target); polys=[tuple(p.vertices) for p in target.data.polygons]
        count=len(P); s=np.zeros(count); f=np.full(count,-1); t=np.zeros(count); s[:len(V)]=side; f[:len(V)]=finger; t[:len(V)]=param; s[order]=-side; f[order]=finger; t[order]=param; side,finger,param=s,f,t
        a=np.ones(count,bool); e=np.zeros(count,bool); a[:len(V)]=anchor; e[:len(V)]=free; a[order]=anchor; e[order]=free; anchor,free=a,e
        k=np.zeros(count,int); k[:len(V)]=ids; k[order]=ids+len(V); ids=k
    fitted=P.copy(); cfg={'kind':'limb','gap':0.002+ease,'min_gap':0.0012+ease*0.5,'tight':0.0,'sigma':0.008,'relax':6}
    # without pushing out body points: it would tear faces at the fingers, the finger axis and thickness are already from the body
    # cuff tight around the forearm, the sleeve then goes over it
    for hand,prefix in ((1.0,'left'),(-1.0,'right')):
        flip_side=np.array((hand,1.0,1.0)); elbow=np.array(fit.ARM_JOINTS[1])*flip_side; joint=np.array(fit.ARM_JOINTS[2])*flip_side
        P=fit.limit_tube(P,(side==hand)*(finger<0).astype(float),elbow,joint,body,[prefix+n for n in ('forearm','forearmroll','forearmextra','wristextra')],lambda t:np.full(np.shape(t),0.007),lambda t:1.0-_smooth(0.92,1.04,t),keep=0.25)
    # the finger already lies on the axis of its body finger; pushing out would move it away from the neighbouring finger and expose that one
    P=fit.stage_conform(P,polys,body,cfg,'limb',rounds=3); P,_s=fit.stage_collide(P,polys,body,cfg,np.zeros(len(body.verts),bool),rounds=6)
    P=_hug_palm(P,polys,body,finger,param,0.0025+ease,0.0045+ease)
    P=_settle_fingers(P,fitted,polys,finger,anchor,free,body,0.0012+ease,ids,param,log)
    W,names=_glove_weights(P,polys,body,side,finger,param,rig,free,ids)
    fit.set_verts(target,P); fit.apply_weights(target,W,names); log['hands']=done
    return P


# ---------------------------------------------------------------- head

def _head_body(body):
    used=sorted({i for p,b in zip(body.polys,body.poly_bone) if b==body.bone_index['head'] for i in p})
    return body.verts[used]


def _open_loops(V,polys):
    """Open mesh loops: (centre, diameter) from the largest; the head opening and the face openings."""
    ids,W=_weld(V); count={}
    for poly in polys:
        face=[int(ids[i]) for i in poly]
        for a,b in zip(face,face[1:]+face[:1]):
            if a!=b:
                key=(a,b) if a<b else (b,a); count[key]=count.get(key,0)+1
    parent={}
    def find(a):
        parent.setdefault(a,a)
        while parent[a]!=a:
            parent[a]=parent[parent[a]]; a=parent[a]
        return a
    for (a,b),c in count.items():
        if c==1: parent[find(a)]=find(b)
    groups={}
    for v in list(parent): groups.setdefault(find(v),[]).append(v)
    out=[(W[g].mean(0),float(np.linalg.norm(W[g].max(0)-W[g].min(0)))) for g in groups.values()]
    return sorted(out,key=lambda item:-item[1])


def _helmet_orientation(V,polys,flip):
    """A helmet does not fit the head by shape: an opening at the bottom, a visor at the front, a lower edge at the back."""
    tree=_safe_tree([tuple(p) for p in V],polys,all_triangles=False,epsilon=0.0); centre=(V.min(0)+V.max(0))*0.5; span=float((V.max(0)-V.min(0)).max())
    dirs=_sphere(320); hits=_hit_all(tree,centre,dirs,span*2.0); free=np.isnan(hits); axes=np.vstack((np.eye(3),-np.eye(3))); escape=np.array([free[dirs@a>0.82].mean() for a in axes])
    down=int(np.argmax(escape)); low_z=5
    # the vertical Z axis applies until another direction is open by much more
    if escape[low_z]>=escape[down]-0.3: down=low_z
    up=-axes[down]; sides=[a for a in axes if abs(a@up)<0.5]; h=V@up; low_part=V[h<h.min()+0.2*np.ptp(h)]; score={}
    for a in sides:
        opening=float(free[dirs@a>0.82].mean()); back=(low_part.mean(0)-centre)@a/max(span,1e-9); score[tuple(a)]=opening-back*1.5
    if abs(up[2])>0.5:
        # model standing upright: the -Y view stays until the front is clearly elsewhere
        key=(0.0,-1.0,0.0)
        for candidate in list(score):
            if abs(candidate[1]+1.0)<0.01: score[candidate]+=0.25
    front=np.array(max(score,key=score.get)); y=-front; x=np.cross(y,up); R=np.stack((x,y,up))
    return (_rot_z(math.pi)@R if flip else R),{'escape':np.round(escape,2).tolist()}


def _head_orientation(V,polys,flip,kind,body):
    """Each of the 24 rotations is fitted to the DayZ head; the best shape match wins, the original position has priority."""
    if kind=='HEADGEAR': return _helmet_orientation(V,polys,flip)
    axes=np.vstack((np.eye(3),-np.eye(3))); head=_head_body(body); goal_c,goal_s,goal_top=_skull_box(head)
    sample=V[::max(len(V)//700,1)]; table=[]
    for up in axes:
        for front in axes:
            if abs(up@front)>0.5: continue
            y=-front; x=np.cross(y,up); R=np.stack((x,y,up)); Q=sample@R.T
            height=max(float(np.ptp(Q[:,2])),1e-9); box_c,box_s,_top=_skull_box(Q,depth=height*0.55)
            scale=float(np.mean(goal_s[:2]/np.maximum(box_s[:2],1e-9))); Q=Q*scale; box_c,_box,top=_skull_box(Q,depth=np.ptp(Q[:,2])*0.55)
            Q=Q+np.array((goal_c[0]-box_c[0],goal_c[1]-box_c[1],goal_top-top)); sd=body.query(Q)[0]
            cost=float(np.minimum(np.abs(sd),0.05).mean())+0.1*float((sd<-0.004).mean())
            if np.allclose(R,np.eye(3)): cost*=0.8
            table.append((cost,R))
    table.sort(key=lambda item:item[0]); R=table[0][1]
    return (_rot_z(math.pi)@R if flip else R),{'cost':round(table[0][0],4),'next':round(table[1][0],4)}


def _skull_box(points,depth=0.14):
    top=points[:,2].max(); part=points[points[:,2]>top-depth]
    return (part.min(0)+part.max(0))*0.5,part.max(0)-part.min(0),float(top)


def _tube_axis(V,polys):
    """A balaclava and neck gaiter are a tube: two large openings opposite each other. A hood has the neck and face at a right angle."""
    loops=_open_loops(V,polys); span=float(np.ptp(V,axis=0).max())
    if len(loops)<2 or loops[1][1]<0.35*span: return None
    between=loops[0][0]-loops[1][0]; length=float(np.linalg.norm(between))
    if length<0.15*span: return None
    axes=np.vstack((np.eye(3),-np.eye(3))); index=int(np.argmax(axes@_unit(between)))
    if float(axes[index]@_unit(between))<0.8: return None
    up=axes[index]
    # no dome above the upper opening and the piece is no taller than twice its width
    h=V@up; width=max(float(np.ptp(V@a)) for a in axes[:3] if abs(a@up)<0.5)
    if float(np.ptp(h))>2.0*width: return None
    return up if abs(up[2])<0.5 else np.array((0.0,0.0,1.0))


def fit_scarf(context,target,V,polys,body,flip,ease,log,up):
    """Neck gaiter: no crown, so by the neck and the bottom of the face; a tall piece covers the nose, a low one only the neck."""
    front=np.array((0.0,-1.0,0.0)) if abs(up[1])<0.5 else np.array((0.0,0.0,-1.0))*np.sign(up[1])*-1.0
    y=-front; x=np.cross(y,up); R=np.stack((x,y,up)); R=_rot_z(math.pi)@R if flip else R; Q=V@R.T
    neck=body.verts[np.isin(np.argmax(body.weights,axis=1),[body.bone_index[n] for n in ('neck','neck1')])]; head=_head_body(body); jaw=head[head[:,2]<1.66]
    width=float(np.ptp(np.vstack((neck,jaw))[:,0])); scale=(width+0.018)/max(float(np.ptp(Q[:,0])),1e-9); Q=Q*scale
    height=float(np.ptp(Q[:,2])); bottom=float(neck[:,2].min())-0.01; top=bottom+height
    # a tall gaiter ends under the eyes, it must not block the view
    if top>1.675: bottom-=top-1.675
    centre=(Q.min(0)+Q.max(0))*0.5; column=np.vstack((neck,jaw)); goal=(column.min(0)+column.max(0))*0.5
    P=Q+np.array((goal[0]-centre[0],goal[1]-centre[1],bottom-Q[:,2].min()))
    cfg={'kind':'limb','gap':0.006+ease,'min_gap':0.002+ease*0.5,'tight':1.0,'sigma':0.014,'relax':24,'hug':0.04}
    P=fit.stage_conform(P,polys,body,cfg,'limb',rounds=8); P,_s=fit.stage_collide(P,polys,body,cfg,np.zeros(len(body.verts),bool),rounds=12)
    W,_w=fit.stage_weights(P,polys,body,'head',{})
    fit.set_verts(target,P); fit.apply_weights(target,W,body.bones); log['scarf']=True
    return P


def fit_mask(context,target,V,polys,body,flip,ease,log):
    """Hood as a thin layer: by the skull, then glued to the head; a protruding filter keeps its shape."""
    tube=_tube_axis(V,polys)
    if tube is not None: return fit_scarf(context,target,V,polys,body,flip,ease,log,tube)
    R,log['escape']=_head_orientation(V,polys,flip,'MASK',body); Q=V@R.T; head=_head_body(body)
    # scale from large dimensions: the first estimate is only rough, so that the 14 cm depth holds even with a foreign scale
    height=max(np.ptp(Q[:,2]),1e-9); rough=_skull_box(Q,depth=height*0.55)[1][:2]; target_box=_skull_box(head)[1][:2]; Q=Q*float(np.mean(target_box/np.maximum(rough,1e-9)))
    box_c,box_s,top=_skull_box(Q); goal_c,goal_s,goal_top=_skull_box(head); scale=float(np.mean(goal_s[:2]/np.maximum(box_s[:2],1e-6)))*1.02; Q=Q*scale; box_c,_b,top=_skull_box(Q)
    P=Q+np.array((goal_c[0]-box_c[0],goal_c[1]-box_c[1],goal_top+0.004-top))
    cfg={'kind':'limb','gap':0.005+ease,'min_gap':0.002+ease*0.5,'tight':1.0,'sigma':0.014,'relax':24,'hug':0.03}
    P=fit.stage_conform(P,polys,body,cfg,'limb',rounds=8); P,_s=fit.stage_collide(P,polys,body,cfg,np.zeros(len(body.verts),bool),rounds=12)
    W,_w=fit.stage_weights(P,polys,body,'head',{})
    fit.set_verts(target,P); fit.apply_weights(target,W,body.bones)
    return P


def _cavity(tree,origin,reach):
    dirs=_sphere(500); dirs=dirs[dirs[:,2]>0.34]; dist=_hit_all(tree,origin,dirs,reach); ok=~np.isnan(dist)
    return origin+dirs[ok]*dist[ok][:,None],dirs,ok


def _snug_shell(P,polys,obstacles,ease,log):
    """Thick source: by the cavity it would come out huge. The size is decided by the outer shell above the skull, as in the references."""
    dirs=_sphere(400); dirs=dirs[dirs[:,2]>0.4]; tree=_safe_tree([tuple(p) for p in P],polys,all_triangles=False,epsilon=0.0); outer=np.full(len(dirs),np.nan)
    for i,d in enumerate(dirs):
        hit=tree.ray_cast(Vector(HEAD_CENTER+d*0.6),Vector(-d),0.6)
        if hit[0] is not None: outer[i]=0.6-hit[3]
    ok=np.isfinite(outer)
    if ok.sum()<40: return P
    dirs=dirs[ok]; outer=outer[ok]; support=((obstacles-HEAD_CENTER)@dirs.T).max(0); target=HELMET_SHELL+ease
    # lower percentile: a tall hat crown or a mount at the front does not determine the size
    excess=float(np.percentile(outer-support,35)); factor=1.0-(excess-target)/float(np.median(outer))
    # the shell must not touch the skull anywhere
    factor=float(np.clip(max(factor,np.percentile((support+HELMET_SHELL_MIN+ease)/outer,95)),0.82,1.0))
    Q=HEAD_CENTER+(P-HEAD_CENTER)*factor
    # crown to its own gap: the helmet sits on the head, not above it
    top=dirs[:,2]>0.9; drop=0.0
    if top.any(): drop=float(np.clip(np.median(outer[top]*factor-support[top])-target,0.0,0.02)); Q[:,2]-=drop
    log['shell']={'factor':round(factor,3),'excess_mm':round(excess*1000,1),'drop_mm':round(drop*1000,1)}
    return Q


def fit_helmet(context,target,V,polys,body,flip,ease,log,under=None):
    """The head must fit into the inner cavity: scale and position by it, the outer shape does not decide."""
    R,log['escape']=_head_orientation(V,polys,flip,'HEADGEAR',body); Q=V@R.T; gap=HELMET_GAP+ease
    # above the nose: the skull decides for the cavity, not the face
    head=_head_body(body); skull=head[head[:,2]>1.72]; obstacles=skull
    if under is not None and len(under): obstacles=np.vstack((skull,under[under[:,2]>1.72]))
    high=obstacles.max(0); low=obstacles.min(0)
    tree=_safe_tree([tuple(p) for p in Q],polys,all_triangles=False,epsilon=0.0)
    origin=(Q.min(0)+Q.max(0))*0.5; origin[2]=Q[:,2].min()+0.42*np.ptp(Q[:,2]); span=float(np.ptp(Q,0).max())
    C,dirs,ok=_cavity(tree,origin,span*2.0)
    if len(C)<20: raise RuntimeError('The helmet has no recognisable inner cavity')
    x0,x1=np.percentile(C[:,0],(2,98)); y0,y1=np.percentile(C[:,1],(2,98)); top=float(np.percentile(C[:,2],98))
    forward=dirs[:,1]<-0.45; open_face=forward.any() and ok[forward].mean()<0.55
    ratio_x=(high[0]-low[0]+2*gap)/max(x1-x0,1e-9); ratio_y=(high[1]-low[1]+2*gap)/max(y1-y0,1e-9)
    # a helmet without a front has no front wall, so no cavity depth either
    scale=float(ratio_x if open_face else max(ratio_x,ratio_y))
    # the outer dimension must stay realistic if the cavity is badly recognized
    outer=float(np.ptp(Q[:,0]))*scale
    if outer<0.205: scale*=0.205/outer
    elif outer>0.34: scale*=0.34/outer
    # a narrow cover (earphones, headband) without an upper cavity has no room for the skull: it holds to the side
    P=Q*scale
    centre_x=(low[0]+high[0])*0.5-(x0+x1)*0.5*scale
    centre_y=(high[1]+gap-y1*scale) if open_face else (low[1]+high[1])*0.5-(y0+y1)*0.5*scale
    P=P+np.array((centre_x,centre_y,high[2]+gap-top*scale)); source=P.copy()
    # fine tuning: neither the skull nor the hood may pass from inside through the shell
    shell=_safe_tree([tuple(p) for p in P],polys,all_triangles=False,epsilon=0.0); cast=shell.ray_cast; move=np.zeros(3); worst=0.0
    probes=obstacles[::max(len(obstacles)//600,1)]; rounds=0
    for rounds in range(8):
        worst=0.0; push=np.zeros(3); count=0
        for p in probes:
            vector=p-HEAD_CENTER; length=float(np.linalg.norm(vector))
            if length<0.03: continue
            direction=Vector(vector/length); origin_v=Vector(HEAD_CENTER-move)
            loc,_n,_i,dist=cast(origin_v,direction,length+0.08)
            if loc is None: continue
            deficit=gap*0.5-(dist-length)
            if deficit>0.0005:
                push+=np.array(direction)*deficit; count+=1; worst=max(worst,deficit)
        if not count: break
        move=move+_unit(push)*min(worst,0.006)
    P=_snug_shell(P+move,polys,obstacles,ease,log); log['seat']={'scale':round(scale,3),'open_face':bool(open_face),'moved_mm':np.round(move*1000,1).tolist(),'left_mm':round(worst*1000,1),'cavity':len(C)}
    # straps and padding inside: only local pushing out, the shell stays
    cfg={'kind':'limb','gap':0.002,'min_gap':0.0015,'tight':0.0,'sigma':0.01,'relax':6}
    P,_s=fit.stage_collide(P,polys,body,cfg,np.zeros(len(body.verts),bool),rounds=6)
    W=np.zeros((len(P),len(body.bones))); W[:,body.bone_index['head']]=1.0
    if P[:,2].min()<1.48:
        # shoulder hood: the bottom goes with the body
        lower,_w=fit.stage_weights(P,polys,body,'head',{}); blend=(1.0-_smooth(1.48,1.60,P[:,2]))[:,None]; W=W*(1.0-blend)+lower*blend
    fit.set_verts(target,P); fit.apply_weights(target,W,body.bones)
    return P


def fit_glasses(context,target,V,polys,body,flip,ease,log):
    """Rigid piece: width by the face at eye height, the front in front of the nose."""
    Q=V@(_rot_z(math.pi) if flip else np.eye(3)); head=_head_body(body); eyes=head[(head[:,2]>1.66)&(head[:,2]<1.73)]
    scale=float(np.ptp(eyes[:,0])*1.04/max(np.ptp(Q[:,0]),1e-9)); P=Q*scale; centre=(P.min(0)+P.max(0))*0.5
    P=P+np.array((-centre[0],0.0,1.695-centre[2])); P[:,1]+=eyes[:,1].min()-0.008-P[:,1].min()
    W=np.zeros((len(P),len(body.bones))); W[:,body.bone_index['head']]=1.0
    fit.set_verts(target,P); fit.apply_weights(target,W,body.bones); log['scale']=round(scale,3)
    return P


def _scene_mask():
    import bpy
    latest=None
    for obj in bpy.data.objects:
        if obj.type=='MESH' and obj.get('dayz_clothing_working',False) and obj.get('dayz_clothing_type','')=='MASK': latest=obj
    if latest is None: return None
    world=np.array(latest.matrix_world); return fit.get_verts(latest)@world[:3,:3].T+world[:3,3]


def fit_gear(context,parts,ref,clothing_type,name,flip=False,ease=0.0):
    """Main entry for pieces without muscles: like fit_garment returns the object and diagnostics."""
    target=fit.merge_parts(context,parts,name); V=fit.get_verts(target); polys=[tuple(p.vertices) for p in target.data.polygons]; body=fit.Body(ref); log={'type':clothing_type,'verts':len(V)}
    if clothing_type=='BOOTS': P=fit_boots(context,target,V,polys,body,flip,ease,log)
    elif clothing_type=='GLOVES': P=fit_gloves(context,target,V,polys,body,flip,ease,log)
    elif clothing_type=='MASK': P=fit_mask(context,target,V,polys,body,flip,ease,log)
    elif clothing_type=='HEADGEAR': P=fit_helmet(context,target,V,polys,body,flip,ease,log,_scene_mask())
    elif clothing_type=='GLASSES': P=fit_glasses(context,target,V,polys,body,flip,ease,log)
    else: raise ValueError(clothing_type)
    target['dayz_clothing_type']=clothing_type; target['dayz_clothing_working']=True
    return target,_result_log(body,P,log)
