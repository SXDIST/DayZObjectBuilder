# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""Clothing Fit 2: fit clothing onto the DayZ character without clipping.

Steps: alignment and scale, straightening sleeves and trouser legs onto the skeleton joints,
fitting to the body with a slow field (model details stay), pushing out clipping, and
weight transfer by body region. All in the REST pose, in Blender space.
"""
import math
import numpy as np
import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

# Joints from P:\DZ\characters\bodies\player_testing.xob (left side = +X, front = -Y).
ARM_JOINTS=((0.160,0.010,1.430),(0.376,0.078,1.249),(0.586,0.073,1.072))
LEG_JOINTS=((0.103,0.000,0.920),(0.134,0.004,0.501),(0.163,0.077,0.104))

# layer order from the body outward: a piece over another must stay over it
LAYER_RANK={'PANTS':1,'SHIRT':2,'JACKET':3,'VEST':4,'BELT':5}
# rigid pieces: the shape stays, they are only seated and pushed out above whatever is under them
RIGID={
    'BELT':{'bones':('pelvis',),'min_gap':0.004},
    'VEST':{'bones':('spine2','spine3','spine1'),'min_gap':0.004},
    'HEADGEAR':{'bones':('head',),'min_gap':0.004},
    'GLASSES':{'bones':('head',),'min_gap':0.001},
}
# default thickness of the trouser waist under the top piece when the scene has none
DEFAULT_WAIST=((0.84,1.12),0.020)
LAYER_CAP=0.040
# trousers by the reference: waist height and extension of the trouser leg towards the foot
PANTS_WAIST=1.065; PANTS_CUFF_EXTRA=0.05
# jacket hem: above the crotch, unless it is a coat
HEM_TOP=0.885; HEM_COAT=0.70; HEM_PIVOT=1.25
# bottom of the top piece from the body; SFM has 42 mm, here as close as possible above the lower layer
HEM_LIMIT=0.028
HEM_EDGE=0.020
SLEEVE_MIN_X=0.30
# trouser legs under the boot edge; vanilla and SFM boots are 6 mm or more from the body
BOOT_TUCK=0.22; PANTS_TUCK_GAP=0.004

PUSH_ONLY=('neck','neck1','head','lefthand','righthand')

GARMENTS={
    # hip_gap: the hem of the top piece lies over the trousers, which are at most pant_max from the body at the waist
    # sleeve_tube: sleeve radius in metres, measured on the arm axis
    'JACKET': {'kind':'top','gap':0.009,'min_gap':0.005,'tight':1.0,'layered':True,'relax':40,'sigma':0.024,'sleeve_tube':0.062},
    'SHIRT': {'kind':'top','gap':0.007,'min_gap':0.004,'tight':1.0,'layered':True,'relax':40,'sigma':0.024,'sleeve_tube':0.056},
    'VEST': {'kind':'vest','gap':0.032,'min_gap':0.020,'tight':0.8,'layered':True},
    # trousers: wide field and less smoothing so they copy neither the seam nor the body shape; the waist is pulled in separately
    'PANTS': {'kind':'pants','gap':0.012,'min_gap':0.005,'tight':0.9,'pant_max':0.022,'sigma':0.055,'relax':70},
}


def _smoothstep(a,b,x):
    t=np.clip((x-a)/max(b-a,1e-6),0.0,1.0)
    return t*t*(3.0-2.0*t)


class Grid:
    """Normalized blur of values in space; independent of mesh density and topology."""
    def __init__(self,pts,cell):
        self.cell=cell; self.origin=pts.min(0)-cell*14
        self.dims=np.ceil((pts.max(0)+cell*14-self.origin)/cell).astype(int)+2

    def _corners(self,pts):
        # a point may move outside the original range during fitting; it stays at the grid edge
        f=np.clip((pts-self.origin)/self.cell,0.0,self.dims-1.001); i=np.floor(f).astype(int); f=f-i
        out=[]
        for dx in (0,1):
            for dy in (0,1):
                for dz in (0,1):
                    w=(f[:,0] if dx else 1-f[:,0])*(f[:,1] if dy else 1-f[:,1])*(f[:,2] if dz else 1-f[:,2])
                    out.append((np.ravel_multi_index((i[:,0]+dx,i[:,1]+dy,i[:,2]+dz),self.dims),w))
        return out

    def _blur(self,a,sigma):
        r=max(1,int(math.ceil(2.5*sigma/self.cell)))
        k=np.exp(-0.5*(np.arange(-r,r+1)*self.cell/sigma)**2); k/=k.sum()
        for axis in range(3):
            b=np.zeros_like(a)
            for off,w in zip(range(-r,r+1),k):
                b+=np.roll(a,off,axis=axis)*w
            a=b
        return a

    def smooth_at(self,pts,values,weights,sigma,sample=None):
        """Blurs the values at points pts (n,k) and returns them at the points sample (default pts)."""
        values=np.asarray(values,dtype=np.float64); weights=np.asarray(weights,dtype=np.float64)
        k=values.shape[1]; size=int(np.prod(self.dims)); corners=self._corners(pts)
        read=corners if sample is None else self._corners(sample); m=len(pts) if sample is None else len(sample)
        den=np.zeros(size); num=np.zeros((k,size))
        for idx,w in corners:
            den+=np.bincount(idx,w*weights,size)
            for c in range(k):
                num[c]+=np.bincount(idx,w*weights*values[:,c],size)
        den_f=self._blur(den.reshape(self.dims),sigma).ravel(); out=np.zeros((m,k)); cov=np.zeros(m)
        for idx,w in read: cov+=w*den_f[idx]
        for c in range(k):
            blurred=self._blur(num[c].reshape(self.dims),sigma).ravel()
            for idx,w in read: out[:,c]+=w*blurred[idx]
        return out/np.maximum(cov,1e-9)[:,None],cov


class Body:
    """Reference body from DayzSkeleton.p3d: distance, normals and bones."""
    def __init__(self,ref):
        mesh=ref.data; world=ref.matrix_world
        self.verts=np.array([world@v.co for v in mesh.vertices])
        self.bones=sorted(g.name.lower() for g in ref.vertex_groups); self.bone_index={b:i for i,b in enumerate(self.bones)}
        remap={g.index:self.bone_index[g.name.lower()] for g in ref.vertex_groups}
        self.weights=np.zeros((len(self.verts),len(self.bones)))
        for v in mesh.vertices:
            for e in v.groups:
                if e.group in remap: self.weights[v.index,remap[e.group]]=e.weight
        self.weights=self.weights/np.maximum(self.weights.sum(1,keepdims=True),1e-9)
        skip=set()
        for i,m in enumerate(mesh.materials):
            tex=str(m.get('dayz_texture','')).lower() if m else ''
            # hair and beards have a transparent _ca texture; the head texture is called body_bearded_co and stays
            if tex.endswith('_ca.paa'): skip.add(i)
        self.polys=[tuple(p.vertices) for p in mesh.polygons if p.material_index not in skip]
        self.tree=BVHTree.FromPolygons([tuple(p) for p in self.verts],self.polys,all_triangles=False,epsilon=0.0)
        self.layer=None
        self.poly_bone=np.array([int(np.argmax(self.weights[list(p)].sum(0))) for p in self.polys])
        self.push_only=[self.bone_index[b] for b in PUSH_ONLY if b in self.bone_index]
        normals=np.zeros_like(self.verts)
        for poly in self.polys:
            a,b,c=self.verts[poly[0]],self.verts[poly[1]],self.verts[poly[2]]
            normals[list(poly)]+=np.cross(b-a,c-a)
        self.normals=normals/np.maximum(np.linalg.norm(normals,axis=1,keepdims=True),1e-9)

    def set_layers(self,under,default_waist=False):
        """Map on the body surface: how far from it the lower layers reach at each point."""
        T=np.zeros(len(self.verts))
        if default_waist:
            (z0,z1),value=DEFAULT_WAIST
            T[(self.verts[:,2]>z0)&(self.verts[:,2]<z1)]=value
        kd=KDTree(len(self.verts))
        for i,co in enumerate(self.verts): kd.insert(co,i)
        kd.balance()
        for U in under:
            sd,_n,_near,_p=self.query(U)
            for p,d in zip(U,sd):
                if d<=0: continue
                for _co,index,_dist in kd.find_range(Vector(p),max(0.025,float(d)*1.2)):
                    if d>T[index]: T[index]=d
        if T.any():
            # individual bulging pieces of the lower layer (chest pocket) must not make waves in the fabric
            T=np.minimum(T,LAYER_CAP)
            soft,_=Grid(self.verts,0.015).smooth_at(self.verts,T[:,None],np.ones(len(T)),0.045)
            T=np.maximum(soft[:,0],T*0.75)
        self.layer=np.array([T[list(p)].max() for p in self.polys])
        return float(T.max())

    def gaps(self,poly,base,margin):
        return np.maximum(base,self.layer[poly]+margin) if self.layer is not None else np.full(len(poly),base)

    def query(self,pts):
        n=len(pts); sd=np.zeros(n); nrm=np.zeros((n,3)); near=np.zeros((n,3)); poly=np.zeros(n,dtype=int)
        find=self.tree.find_nearest
        for i,p in enumerate(pts):
            point=Vector(p); loc,normal,index,dist=find(point)
            near[i]=loc; nrm[i]=normal; poly[i]=index
            sd[i]=dist if (point-loc).dot(normal)>=0 else -dist
        return sd,nrm,near,poly


def _central_run(values,bin_size):
    """Contiguous stretch around zero (torso without sleeves)."""
    lo=values.min(); bins=((values-lo)/bin_size).astype(int); occ=np.zeros(bins.max()+2,dtype=bool); occ[bins]=True
    zero=min(max(int((0-lo)/bin_size),0),len(occ)-1); a=zero; b=zero
    while a>0 and occ[a-1]: a-=1
    while b<len(occ)-1 and occ[b+1]: b+=1
    return lo+a*bin_size,lo+(b+1)*bin_size


def _limb_axis(V,side,root_guess,tip,steps=24):
    """Centre axis of a limb from a cross-section of its outer half; returns the root and the tip."""
    root=np.array(root_guess,dtype=float); tip=np.array(tip,dtype=float)
    length=np.linalg.norm(tip-root); radius=max(0.24*length,1e-6)
    sided=V[V[:,0]*side>0]
    for _ in range(4):
        axis=(tip-root)/max(np.linalg.norm(tip-root),1e-9); rel=sided-root; t=rel@axis
        radial=np.linalg.norm(rel-np.outer(t,axis),axis=1); keep=(t>=0)&(t<=length*1.02)&(radial<radius)
        if keep.sum()<8: break
        pts=sided[keep]; bins=np.minimum((t[keep]/length*steps).astype(int),steps-1); centers=[]
        for b in range(steps//2,steps):
            sel=pts[bins==b]
            if len(sel)>=3: centers.append((sel.min(0)+sel.max(0))*0.5)
        if len(centers)<3: break
        arr=np.array(centers); center=arr.mean(0); direction=np.linalg.svd(arr-center)[2][0]
        if direction@(tip-root)<0: direction=-direction
        tip=center+direction*((tip-center)@direction); root=center+direction*((root-center)@direction); length=np.linalg.norm(tip-root)
    return root,tip


def _swing(a,b):
    return Vector(a).normalized().rotation_difference(Vector(b).normalized())


def _edges(polys):
    edges=set()
    for f in polys:
        for a,c in zip(f,f[1:]+f[:1]): edges.add((min(a,c),max(a,c)))
    return np.array(sorted(edges))


def _smooth_scalar(values,edges,iterations=30,factor=0.6):
    """Smooths a value along the mesh edges; the transition has no sharp edge."""
    n=len(values); count=np.bincount(edges.ravel(),minlength=n).astype(float); count[count==0]=1.0; out=values.astype(float).copy()
    for _ in range(iterations):
        avg=np.bincount(edges[:,0],out[edges[:,1]],n)+np.bincount(edges[:,1],out[edges[:,0]],n)
        out=out+factor*(avg/count-out)
    return out


def _map_limb(V,side,src_root,src_tip,joints,blend,polys,stretch=True,tube_target=None,extend=0.0):
    """Converts a limb into a chain of body joints; blend is the transition band from the torso in metres.

    The chain starts at the limb root where the model already is: no jump or edge appears at the transition from the torso.
    """
    _j0,j1,j2=[np.array((p[0]*side,p[1],p[2])) for p in joints]
    start=np.array(src_root,dtype=float)
    up=j1-start; fore=j2-j1; upper_len=np.linalg.norm(up); fore_len=np.linalg.norm(fore); up=up/upper_len; fore=fore/fore_len
    fore_len+=extend
    tgt_len=upper_len+fore_len; elbow=upper_len/tgt_len
    axis=src_tip-src_root; src_len=np.linalg.norm(axis); axis=axis/max(src_len,1e-9)
    scale_len=tgt_len/src_len if stretch else 1.0
    q_up=_swing(axis,up); q_fore=_swing(axis,fore)
    rel=V-src_root; t=rel@axis; radial=rel-np.outer(t,axis); radial_len=np.linalg.norm(radial,axis=1)
    on_side=V[:,0]*side>0
    outer=on_side&(t>src_len*0.45)&(t<src_len*0.95)&(radial_len<src_len*0.3)
    tube=float(np.percentile(radial_len[outer],90)) if outer.sum()>8 else src_len*0.12
    squeeze=min(1.0,tube_target/tube) if tube_target else 1.0
    along=t*scale_len
    # the back and side of the torso are not a sleeve, even if they lie at the same height along the axis
    weight=_smoothstep(blend[0],blend[1],along)*(1.0-_smoothstep(tube*1.3,tube*2.2,radial_len))*on_side
    weight=_smooth_scalar(weight,_edges(polys))*on_side
    out=V.copy()
    for i in np.nonzero(weight>1e-4)[0]:
        u=along[i]/tgt_len; k=float(_smoothstep(elbow-0.12,elbow+0.12,u)); q=q_up.slerp(q_fore,k)
        if along[i]<=tgt_len*elbow: center=start+up*along[i]
        else: center=start+up*(tgt_len*elbow)+fore*(along[i]-tgt_len*elbow)
        out[i]=V[i]*(1.0-weight[i])+(center+np.array(q@Vector(radial[i]*(1.0+(squeeze-1.0)*weight[i]))))*weight[i]
    return out,weight


def surface_samples(V,polys):
    """Vertices plus points on faces, so a sparse mesh does not make false gaps in cross-sections."""
    out=[V]
    for f in polys:
        p=V[list(f)]; c=p.mean(0); out.append(c[None,:]); out.append((p+c)*0.5); out.append((p+np.roll(p,1,axis=0))*0.5)
    return np.concatenate(out)


def detect_top(V,polys=None):
    """Finds the torso centre and the sleeve axes of a jacket or shirt."""
    S=surface_samples(V,polys) if polys else V
    zmin=V[:,2].min(); zmax=V[:,2].max(); height=zmax-zmin
    band=S[(S[:,2]>zmin+0.03*height)&(S[:,2]<zmin+0.20*height)]
    if len(band)<4: band=S
    cx=float(np.median(band[:,0]))
    left,right=_central_run(band[:,0]-cx,height/40.0); cx+=(left+right)*0.5; half=(right-left)*0.5
    rel=V-np.array((cx,0,0)); arms={}
    for side in (1,-1):
        s=rel[rel[:,0]*side>half*1.05]
        if len(s)<20: continue
        reach=s[:,0]*side
        if reach.max()<half*1.35: continue
        tip=s[reach>reach.max()-height*0.03].mean(0)
        root_guess=np.array((side*half*0.95,float(np.median(rel[:,1])),zmax-0.15*height))
        arms[side]=_limb_axis(rel,side,root_guess,tip)
    return {'cx':cx,'torso_half':half,'zmin':zmin,'zmax':zmax,'arms':arms}


def detect_pants(V):
    """Finds the crotch and the trouser leg axes."""
    zmin=V[:,2].min(); zmax=V[:,2].max(); height=zmax-zmin
    cx=float((V[:,0].min()+V[:,0].max())*0.5); rel=V-np.array((cx,0,0)); crotch=zmin
    half_w=(rel[:,0].max()-rel[:,0].min())*0.5
    for z in np.linspace(zmin,zmax,60):
        band=rel[np.abs(rel[:,2]-z)<height/60.0]
        if len(band) and np.abs(band[:,0]).min()>half_w*0.03: crotch=z
        elif z>zmin+0.3*height and len(band): break
    legs={}
    for side in (1,-1):
        s=rel[(rel[:,0]*side>0)&(rel[:,2]<crotch)]
        if len(s)<20: continue
        tip=s[s[:,2]<s[:,2].min()+height*0.03].mean(0)
        top=s[s[:,2]>crotch-height*0.08]
        legs[side]=(top.mean(0) if len(top) else np.array((side*half_w*0.5,0,crotch)),tip)
    return {'cx':cx,'zmin':zmin,'zmax':zmax,'crotch':crotch,'half':half_w,'legs':legs}


def _torso_depth(body):
    """Front-to-back extent of the chest and belly of the reference body."""
    v=body.verts; band=v[(v[:,2]>1.0)&(v[:,2]<1.35)&(np.abs(v[:,0])<0.17)]
    return float(band[:,1].min()),float(band[:,1].max())


def stage_align_top(V,polys,body,cfg):
    """Scale by shoulder width, sleeves onto the body joints."""
    d=detect_top(V,polys); arms=d['arms']; rel=V-np.array((d['cx'],0,0)); height=d['zmax']-d['zmin']
    if len(arms)==2:
        center=(arms[1][0]+arms[-1][0])*0.5; scale=0.45/max(d['torso_half']*2,1e-6)
    else:
        center=np.array((0.0,float(np.median(rel[:,1])),d['zmax']-height*0.14)); scale=0.47/max(d['torso_half']*2,1e-6)
    target=np.array((0.0,0.012,1.425))
    P=(rel-center)*scale+target; result=P.copy(); weight={1:np.zeros(len(V)),-1:np.zeros(len(V))}; sleeve={}
    for side,(root,tip) in arms.items():
        src_root=(root-center)*scale+target; src_tip=(tip-center)*scale+target; length=np.linalg.norm(src_tip-src_root); sleeve[side]=float(length)
        mapped,w=_map_limb(P,side,src_root,src_tip,ARM_JOINTS,(-0.07,0.13),polys,length>0.34,cfg.get('sleeve_tube'))
        result=np.where((w>0)[:,None],mapped,result); weight[side]=w
    body_part=(weight[1]+weight[-1])<0.05
    hem=float(np.percentile(result[body_part,2],1)) if body_part.any() else 1.0
    if HEM_COAT<hem<HEM_TOP:
        # shortening only below the chest, sleeves do not change
        k=(HEM_PIVOT-HEM_TOP)/(HEM_PIVOT-hem); free=1.0-np.clip(weight[1]+weight[-1],0.0,1.0)
        low=result[:,2]<HEM_PIVOT
        result[low,2]+=((HEM_PIVOT-(HEM_PIVOT-result[low,2])*k)-result[low,2])*free[low]
    # torso depth: the model shape may be deeper than the body, sleeves do not change
    free=1.0-np.clip(weight[1]+weight[-1],0.0,1.0); torso=free>0.95
    if torso.sum()>8:
        lo,hi=np.percentile(result[torso,1],(1,99)); front,back=_torso_depth(body); wanted=(back-front)+2*0.018
        k=min(1.0,wanted/max(hi-lo,1e-6)); src_c=(lo+hi)*0.5; dst_c=(front+back)*0.5
        result[:,1]+=(((result[:,1]-src_c)*k+dst_c)-result[:,1])*free
    return result,{'arm_l':weight[1],'arm_r':weight[-1],'uniform':P},{'scale':float(scale),'arms':len(arms),'sleeve_m':sleeve,'hem':round(hem,3)}


def stage_align_pants(V,polys):
    """Scale by the sides, crotch to body height, trouser legs onto the joints."""
    d=detect_pants(V); rel=V-np.array((d['cx'],0,0)); crotch=d['crotch']; waist=d['zmax']
    hip_band=rel[(rel[:,2]>crotch)&(rel[:,2]<crotch+(waist-crotch)*0.6)]
    src_hip=(hip_band[:,0].max()-hip_band[:,0].min()) if len(hip_band) else d['half']*2
    scale=0.40/max(src_hip,1e-6); center_y=float(np.median(hip_band[:,1])) if len(hip_band) else float(np.median(rel[:,1]))
    target_crotch=0.815
    def place(p): return np.array((p[0]*scale,(p[1]-center_y)*scale+0.005,(p[2]-crotch)*scale+target_crotch))
    P=np.apply_along_axis(place,1,rel); result=P.copy(); weight={1:np.zeros(len(V)),-1:np.zeros(len(V))}
    for side,(root,tip) in d['legs'].items():
        mapped,w=_map_limb(P,side,place(root),place(tip),LEG_JOINTS,(-0.05,0.25),polys,True,extend=PANTS_CUFF_EXTRA)
        result=np.where((w>0)[:,None],mapped,result); weight[side]=w
    # waist by the vanilla and SFM trousers, only above the crotch
    top=float(result[:,2].max())
    if top>PANTS_WAIST:
        above=result[:,2]>target_crotch+0.03; pivot=target_crotch+0.03
        result[above,2]=pivot+(result[above,2]-pivot)*(PANTS_WAIST-pivot)/(top-pivot)
    return result,{'leg_l':weight[1],'leg_r':weight[-1],'crotch':target_crotch,'uniform':P},{'scale':float(scale),'crotch':float(crotch),'legs':len(d['legs'])}


def _face_points(P,polys):
    """Face centres: the gap must hold even in the middle of large triangles, not only at vertices."""
    return np.array([P[list(f)].mean(0) for f in polys])


def relax_displacement(base,P,polys,iterations=120,factor=0.6):
    """Smooths the offset over the model mesh: the fabric does not break and pockets keep their shape."""
    e=_edges(polys); D=P-base; count=np.bincount(e.ravel(),minlength=len(P)).astype(float); count[count==0]=1.0
    for _ in range(iterations):
        avg=np.zeros_like(D)
        for c in range(3):
            avg[:,c]=np.bincount(e[:,0],D[e[:,1],c],len(P))+np.bincount(e[:,1],D[e[:,0],c],len(P))
        D=D+factor*(avg/count[:,None]-D)
    return base+D


def _relax_delta(P,polys,iterations=6,factor=0.35):
    """Offset towards the average of neighbours: evens out bumps after pushing out, the model shape stays."""
    e=_edges(polys); n=len(P); count=np.bincount(e.ravel(),minlength=n).astype(float); count[count==0]=1.0; Q=P.copy()
    for _ in range(iterations):
        avg=np.stack([np.bincount(e[:,0],Q[e[:,1],c],n)+np.bincount(e[:,1],Q[e[:,0],c],n) for c in range(3)],axis=1)
        moved=factor*(avg/count[:,None]-Q)
        # only where there is a bump: small details (pocket, zip) have a small offset and stay
        size=np.linalg.norm(moved,axis=1,keepdims=True)
        Q=Q+moved*np.clip((size-0.002)/0.006,0.0,1.0)
    return Q-P


def _soft_zone(P,cfg):
    if cfg['kind']=='pants': return _smoothstep(0.70,0.78,P[:,2])*(1.0-_smoothstep(0.94,1.02,P[:,2]))
    return _hem_blend(P,cfg)


def _hem_blend(P,cfg):
    """0 above the waist, 1 at the sides: the gap and hem looseness change smoothly with height."""
    if not cfg.get('layered'): return np.zeros(len(P))
    return 1.0-_smoothstep(0.93,1.10,P[:,2])


def stage_conform(V,polys,body,cfg,kind,rounds=8,sigma=0.03,max_step=0.05):
    """Fits the model to the body with a slow field: silhouette yes, pockets and zips stay."""
    sigma=cfg.get('sigma',sigma); tight=cfg['tight']; grid=Grid(V,sigma/2.0); P=V.copy()
    for _ in range(rounds):
        S=np.concatenate((P,_face_points(P,polys)))
        sd,nrm,_near,poly=body.query(S)
        bones=body.poly_bone[poly]; loose=np.isin(bones,body.push_only)
        if cfg.get('hug'): loose=sd>cfg['hug']+cfg['gap']
        hem=_hem_blend(S,cfg); gap=body.gaps(poly,cfg['gap'],0.006)
        # trouser legs below the knee hang loose as in the reference, not narrowed to the calf
        calf=1.0-_smoothstep(0.22,0.50,S[:,2]) if kind=='pants' else np.zeros(len(S))
        gap=gap+0.014*calf
        nrm[:,2]*=1.0-hem
        excess=sd-gap
        # the whole fabric snug to the body; at the hem there is only a bigger gap because of the trousers
        pull=tight*(1.0-0.6*calf)
        amount=np.where(excess<0,-excess,-excess*pull); amount=np.where(loose&(excess>0),0.0,amount)
        amount=np.clip(amount,-max_step,max_step)
        weight=np.where(excess<0,3.0,np.exp(-(np.maximum(excess,0)/0.2)**2)); weight=np.where(loose&(excess>0),0.05,weight)
        field,_cov=grid.smooth_at(S,nrm*amount[:,None],weight,sigma,sample=P)
        P=P+field*0.85
    return relax_displacement(V,P,polys,iterations=cfg.get('relax',120))


def body_pokes(P,polys,body,covered,reach=0.12,same_side=False):
    """Body vertices that passed through the fabric: the fabric is below them, above them it is not."""
    tree=BVHTree.FromPolygons([tuple(p) for p in P],polys,all_triangles=False,epsilon=0.0); out=[]
    for i in np.nonzero(covered)[0]:
        n=Vector(body.normals[i]); o=Vector(body.verts[i])+n*0.0005
        if tree.ray_cast(o,n,reach)[0] is not None: continue
        hit=tree.ray_cast(o,-n,0.06)
        # on a thin arm the ray reaches the fabric on the opposite side, that is not a pierce
        if hit[0] is not None and (not same_side or hit[1].dot(n)>0): out.append((int(i),hit[3],hit[2]))
    if same_side:
        # stricter check: also face centres of the body, since the vertices alone may miss the tip under the fabric
        for poly in body.polys:
            if not all(covered[i] for i in poly): continue
            p=body.verts[list(poly)]; c=p.mean(0); n=np.cross(p[1]-p[0],p[2]-p[0]); size=np.linalg.norm(n)
            if size<1e-12: continue
            n=Vector(n/size); o=Vector(c)+n*0.0005
            if tree.ray_cast(o,n,reach)[0] is not None: continue
            hit=tree.ray_cast(o,-n,0.06)
            if hit[0] is not None and hit[1].dot(n)>0: out.append((int(poly[0]),hit[3],hit[2]))
    return out


def stage_collide(V,polys,body,cfg,covered,rounds=14):
    """No fabric vertex under the minimum gap, no body point through the fabric."""
    grid=Grid(V,0.008); P=V.copy(); stats=[]; attempts={}
    for _ in range(rounds):
        sd,nrm,_n,poly=body.query(P); g=body.gaps(poly,cfg['min_gap'],0.004)
        bad=sd<g
        nrm[:,2]*=1.0-_hem_blend(P,cfg)
        delta=np.zeros_like(P); delta[bad]=nrm[bad]*(g-sd)[bad][:,None]
        pokes=body_pokes(P,polys,body,covered,same_side=cfg['kind']!='pants')
        for vi,dist,face in pokes:
            # the same body spot is pushed only a few times; otherwise inner faces of the model would run off into a spike
            attempts[vi]=attempts.get(vi,0)+1
            if cfg['kind']!='pants' and attempts[vi]>5: continue
            n=body.normals[vi]; amount=dist+cfg['min_gap']
            for index in polys[face]:
                if delta[index]@n<amount: delta[index]=n*amount; bad[index]=True
        stats.append((int(bad.sum()),len(pokes)))
        if not bad.any() and not pokes: break
        field,_=grid.smooth_at(P,delta,np.where(bad,1.0,0.25),0.012)
        strong=np.linalg.norm(delta,axis=1)>np.linalg.norm(field,axis=1)
        field[bad&strong]=delta[bad&strong]
        soft=_soft_zone(P,cfg)
        if soft.any():
            # at the hem and in the crotch the pushing out spreads over a wider area, so the fabric does not ripple or imprint the body
            wide,_=grid.smooth_at(P,delta,np.where(bad,1.0,0.1),0.035)
            field=field*(1.0-soft[:,None])+wide*(1.6 if cfg['kind']=='pants' else 1.0)*soft[:,None]
        if cfg['kind']!='pants':
            size=np.linalg.norm(field,axis=1,keepdims=True); field=field*np.minimum(1.0,0.02/np.maximum(size,1e-9))
        P=P+field
        if cfg['kind']!='pants':
            # the total offset has a cap, otherwise a spike grows from one face
            total=P-V; size=np.linalg.norm(total,axis=1,keepdims=True); P=V+total*np.minimum(1.0,0.03/np.maximum(size,1e-9))
    return P,stats


def covered_body_mask(body,kind):
    """Body vertices that a piece of clothing really covers (without hands, head, feet)."""
    if kind=='top': keys=('spine','shoulder','pelvis','arm','elbow')
    elif kind=='vest': keys=('spine2','spine3')
    elif kind=='pants': keys=('upleg','hipextra','knee','pelvis','leftleg','rightleg')
    else: return np.zeros(len(body.verts),dtype=bool)
    allowed=[i for b,i in body.bone_index.items() if any(k in b for k in keys) and 'hand' not in b]
    return np.isin(np.argmax(body.weights,axis=1),allowed)


def _bone_mask(body,kind,P,labels):
    """Which bones a vertex may use: no side across the centre, sleeve without torso, torso without arm."""
    idx=body.bone_index; names=body.bones; mask=np.ones((len(P),len(names)))
    left=[idx[b] for b in names if b.startswith('left')]; right=[idx[b] for b in names if b.startswith('right')]
    arm_tail=('arm','armextra','armroll','elbowextra','forearm','forearmextra','forearmroll','wristextra','hand')
    leg_tail=('upleg','uplegroll','kneeextra','leg','legroll','foot','toebase','hipextra')
    def group(tails,side):
        prefix='left' if side>0 else 'right'
        return [idx[prefix+t] for t in tails if prefix+t in idx]
    mask[np.ix_(P[:,0]<-0.065,left)]=0.0
    mask[np.ix_(P[:,0]>0.065,right)]=0.0
    spine=[idx[b] for b in ('pelvis','spine','spine1','spine2','spine3') if b in idx]
    if kind in ('top','vest'):
        for side,key in ((1,'arm_l'),(-1,'arm_r')):
            w=labels.get(key)
            if w is None: continue
            mask[:,spine]*=(1.0-_smoothstep(0.45,1.0,w))[:,None]
            mask[:,group(arm_tail,side)]*=_smoothstep(0.0,0.35,w)[:,None]
        lower=[idx[p+t] for p in ('left','right') for t in ('kneeextra','leg','legroll','foot','toebase') if p+t in idx]
        mask[:,lower]=0.0
        # the hem goes mainly with the pelvis; the thigh only lifts it slightly, otherwise it would form a wing at the side
        thigh=[idx[p+t] for p in ('left','right') for t in ('upleg','uplegroll','hipextra') if p+t in idx]
        mask[:,thigh]*=0.3
    if kind=='pants':
        upper=[idx[b] for b in names if any(s in b for s in ('arm','hand','shoulder','neck','head','spine2','spine3','wrist','elbow'))]
        mask[:,upper]=0.0
        below=P[:,2]<labels.get('crotch',0.8)
        for side in (1,-1):
            mask[np.ix_(below&(P[:,0]*side<0),group(leg_tail,side))]=0.0
        mask[:,[idx[p+'toebase'] for p in ('left','right') if p+'toebase' in idx]]=0.0
    return mask


def _components(count,polys):
    parent=list(range(count))
    def find(a):
        while parent[a]!=a:
            parent[a]=parent[parent[a]]; a=parent[a]
        return a
    for poly in polys:
        root=find(poly[0])
        for v in poly[1:]: parent[find(v)]=root
    return np.array([find(i) for i in range(count)])


def _top_k_normalize(W,k=4,threshold=0.02):
    W=np.where(W<threshold,0.0,W)
    order=np.argpartition(W,-k,axis=1)[:,-k:]; keep=np.zeros_like(W,dtype=bool); np.put_along_axis(keep,order,True,axis=1); W=np.where(keep,W,0.0)
    return W/np.maximum(W.sum(1,keepdims=True),1e-9)


def stage_weights(P,polys,body,kind,labels,sigma=0.022):
    """Weights from the nearest body spot, smoothed in space and limited to the correct region."""
    _sd,_n,near,poly=body.query(P); W=np.zeros((len(P),len(body.bones)))
    for i,index in enumerate(poly):
        face=list(body.polys[index]); dist=np.linalg.norm(body.verts[face]-near[i],axis=1); w=1.0/np.maximum(dist,1e-4)
        W[i]=(body.weights[face]*(w/w.sum())[:,None]).sum(0)
    raw=W.copy(); mask=_bone_mask(body,kind,P,labels); W=W*mask
    used=np.nonzero(W.sum(0)>0)[0]
    smoothed,_=Grid(P,sigma/1.5).smooth_at(P,W[:,used],np.ones(len(P)),sigma)
    edges=_edges(polys)
    for c in range(smoothed.shape[1]): smoothed[:,c]=_smooth_scalar(smoothed[:,c],edges,iterations=12)
    W=np.zeros_like(W); W[:,used]=smoothed; W=W*mask
    empty=W.sum(1)<1e-6
    if empty.any(): W[empty]=raw[empty]
    # small parts (zip, loop, button) move as a whole, otherwise they would warp
    comp=_components(len(P),polys); ids,counts=np.unique(comp,return_counts=True); rigid=0
    for c,size in zip(ids,counts):
        sel=comp==c
        if size<len(P)*0.2 and np.linalg.norm(P[sel].max(0)-P[sel].min(0))<0.08:
            W[sel]=W[sel].mean(0); rigid+=1
    # jacket: like the reference mostly 2-3 bones per point, sharper and less rubbery bends
    return _top_k_normalize(W,threshold=0.05 if kind=='pants' else 0.07),{'rigid_parts':rigid,'components':len(ids)}


def apply_weights(obj,W,bones):
    existing={g.name.lower():g for g in obj.vertex_groups}
    for name in bones:
        if name in existing: obj.vertex_groups.remove(existing[name])
    for bi,name in enumerate(bones):
        idx=np.nonzero(W[:,bi]>0)[0]
        if not len(idx): continue
        group=obj.vertex_groups.new(name=name)
        for i in idx: group.add([int(i)],float(W[i,bi]),'REPLACE')


def stage_pants_waist(P,polys,body,cfg):
    """The trouser waist must add to the body: the jacket hem goes over it without clipping and the waist does not stick out."""
    limit=cfg.get('pant_max')
    if not limit: return P
    Q=P.copy(); grid=Grid(P,0.01)
    for _ in range(6):
        sd,nrm,_near,_poly=body.query(Q)
        zone=_smoothstep(0.84,0.92,Q[:,2])
        over=np.maximum(sd-limit,0.0)*zone
        if over.max()<0.0005: break
        field,_=grid.smooth_at(Q,-nrm*over[:,None],np.where(over>0,1.0,0.2),0.02)
        Q=Q+field*1.3
    return Q


def _signed_to(tree,points):
    """Signed distance of points from the surface and the average normal of the nearest spots."""
    dist=[]; normal=np.zeros(3)
    for p in points:
        loc,n,_i,_d=tree.find_nearest(Vector(p))
        if loc is None: continue
        dist.append((Vector(p)-loc).dot(n)); normal+=np.array(n)
    length=np.linalg.norm(normal)
    return np.array(dist) if dist else np.zeros(1),(normal/length if length>1e-9 else np.array((0.0,-1.0,0.0)))


def scene_layer(kind):
    """Points of the last finished piece of the given type (gloves, boots) that the next piece must go over."""
    latest=None
    for obj in bpy.data.objects:
        if obj.type=='MESH' and obj.get('dayz_clothing_working',False) and obj.get('dayz_clothing_type','')==kind: latest=obj
    if latest is None: return None
    world=np.array(latest.matrix_world); return get_verts(latest)@world[:3,:3].T+world[:3,3]


def limit_tube(P,mask,a,b,body,bones,allow,blend,under=None,keep=0.12):
    """End of a sleeve, trouser leg or cuff must not stick out from the limb: the excess is squeezed towards the axis.

    allow and blend are functions of position along the axis (0 at a, 1 at b)."""
    a=np.asarray(a,dtype=float); axis=np.asarray(b,dtype=float)-a; length2=float(axis@axis); index=[body.bone_index[n] for n in bones if n in body.bone_index]
    bins=np.arange(-0.4,1.81,0.05); part=body.verts[np.isin(np.argmax(body.weights,axis=1),index)]; t0=(part-a)@axis/length2; r0=np.linalg.norm(part-a-t0[:,None]*axis,axis=1)
    radius=np.full(len(bins),np.nan)
    for i,edge in enumerate(bins):
        k=np.abs(t0-edge)<0.05
        if k.any(): radius[i]=r0[k].max()
    ok=~np.isnan(radius); radius=np.interp(bins,bins[ok],radius[ok])
    if under is not None and len(under):
        tu=(under-a)@axis/length2; ru=np.linalg.norm(under-a-tu[:,None]*axis,axis=1); near=(ru<0.14)&(tu<0.95)
        for i,edge in enumerate(bins):
            k=near&(np.abs(tu-edge)<0.05)
            if k.any(): radius[i]=max(radius[i],ru[k].max()+0.003-float(allow(np.array((edge,)))[0]))
    t=(P-a)@axis/length2; foot=a+t[:,None]*axis; radial=P-foot; r=np.linalg.norm(radial,axis=1)
    R=np.interp(t,bins,radius)+allow(t); fitted=np.where(r>R,R+(r-R)*keep,r); mix=(blend(t)*mask)[:,None]
    return P*(1.0-mix)+(foot+radial*(fitted/np.maximum(r,1e-9))[:,None])*mix


def _part_query(tree,points):
    sd=np.zeros(len(points)); nrm=np.zeros((len(points),3))
    for i,p in enumerate(points):
        point=Vector(p); loc,normal,_index,dist=tree.find_nearest(point)
        nrm[i]=normal; sd[i]=dist if (point-loc).dot(normal)>=0 else -dist
    return sd,nrm


def pull_to_gap(P,mask,limit,body,rounds=10,bones=None):
    """Fabric farther from the body than the limit is pulled towards it; smoothed so no edges appear on it.

    bones limits what is measured from: the bottom of the jacket from the torso, not from the arm hanging beside it."""
    Q=P.copy(); grid=Grid(Q,0.012); tree=None
    if bones:
        index=[body.bone_index[b] for b in bones if b in body.bone_index]
        tree=BVHTree.FromPolygons([tuple(p) for p in body.verts],[p for p,b in zip(body.polys,body.poly_bone) if b in index],all_triangles=False,epsilon=0.0)
    for _ in range(rounds):
        if tree: sd,nrm=_part_query(tree,Q)
        else: sd,nrm,_near,_poly=body.query(Q)
        nrm[:,2]=0.0
        excess=np.maximum(sd-limit,0.0)*mask
        if not excess.any(): break
        field,_c=grid.smooth_at(Q,nrm*excess[:,None],np.where(excess>0,1.0,0.03),0.014)
        Q=Q-field*mask[:,None]*0.9
    return Q


def pull_hem(P,body,labels):
    """Bottom of the top piece towards the torso; the edge tightest, so it does not stick out like a collar on a jacket with no back."""
    arm=np.zeros(len(P))
    for key in ('arm_l','arm_r'):
        if key in labels: arm=arm+labels[key]
    torso=(np.abs(P[:,0])<SLEEVE_MIN_X)&(P[:,2]<1.15); arm=np.where(torso,0.0,arm)
    low=(1.0-_smoothstep(0.1,0.5,arm))*(1.0-_smoothstep(1.02,1.14,P[:,2]))
    bottom=float(np.percentile(P[low>0.5,2],1)) if (low>0.5).any() else 0.9
    limit=HEM_EDGE+(HEM_LIMIT-HEM_EDGE)*_smoothstep(bottom,bottom+0.07,P[:,2])
    hips=('pelvis','spine','spine1','leftupleg','rightupleg','leftuplegroll','rightuplegroll','lefthipextra','righthipextra')
    return pull_to_gap(P,low,limit,body,bones=hips)


def stage_limit_ends(P,polys,body,cfg,kind,labels):
    """Sleeves and trouser legs at the end, bottom of the top piece at the body; applies to all models."""
    Q=P.copy()
    if kind=='top':
        gloves=scene_layer('GLOVES')
        for side,key,prefix in ((1.0,'arm_l','left'),(-1.0,'arm_r','right')):
            if key not in labels: continue
            flip=np.array((side,1.0,1.0)); elbow=np.array(ARM_JOINTS[1])*flip; wrist=np.array(ARM_JOINTS[2])*flip
            bones=[prefix+n for n in ('forearm','forearmroll','forearmextra','wristextra')]
            under=gloves[gloves[:,0]*side>0] if gloves is not None else None
            Q=limit_tube(Q,_smoothstep(0.3,0.7,labels[key]),elbow,wrist,body,bones,lambda t:np.full(np.shape(t),0.011),lambda t:_smoothstep(0.3,0.7,t),under)
        arm=np.zeros(len(Q))
        for key in ('arm_l','arm_r'):
            if key in labels: arm=arm+labels[key]
        Q=pull_hem(Q,body,labels)
        # a trouser pocket no longer widens the bottom: the look of the top piece decides, as in vanilla
        if body.layer is not None: body.layer=np.minimum(body.layer,HEM_EDGE-0.006)
    elif kind=='pants':
        # as in vanilla: the trouser leg is tight to the leg at the bottom and the boot goes over it, for every boot and on both legs the same
        top=BOOT_TUCK
        boots=scene_layer('BOOTS')
        if boots is not None: top=max(top,float(boots[:,2].max()))
        limit=PANTS_TUCK_GAP+(0.032-PANTS_TUCK_GAP)*_smoothstep(top-0.01,top+0.11,Q[:,2])
        Q=pull_to_gap(Q,1.0-_smoothstep(top+0.10,top+0.20,Q[:,2]),limit,body)
    for _ in range(2): Q=relax_displacement(Q,Q+_relax_delta(Q,polys),polys,iterations=1)
    return Q


def stage_tighten(P,polys,body,cfg,rounds=6):
    """Pulls the fabric directly to the body; smoothing along the mesh holds the faces together, it is not shrinking."""
    edges=_edges(polys); Q=P.copy()
    for _ in range(rounds):
        sd,nrm,_near,poly=body.query(Q)
        gap=body.gaps(poly,cfg['gap'],0.006)
        amount=np.maximum(sd-gap,0.0); amount[np.isin(body.poly_bone[poly],body.push_only)]=0.0
        move=-nrm*amount[:,None]
        for c in range(3): move[:,c]=_smooth_scalar(move[:,c],edges,iterations=5)
        Q=Q+move*0.8
    return Q


def stage_attach_parts(P,P0,polys,cfg,body):
    """A small separate piece (zip, loop) goes with the spot of the fabric where it was and stays rigid."""
    comp=_components(len(P),polys); ids,counts=np.unique(comp,return_counts=True); main_id=ids[np.argmax(counts)]
    main_polys=[f for f in polys if comp[f[0]]==main_id]
    tree0=BVHTree.FromPolygons([tuple(p) for p in P0],main_polys,all_triangles=False,epsilon=0.0)
    out=P.copy(); moved=0
    for c,size in zip(ids,counts):
        sel=comp==c
        if c==main_id or size>len(P)*0.25 or size<3 or np.linalg.norm(P0[sel].max(0)-P0[sel].min(0))>0.40: continue
        shift=np.zeros(3); hits=0
        for p in P0[sel]:
            _loc,_n,index,_d=tree0.find_nearest(Vector(p))
            if index is None: continue
            face=list(main_polys[index]); shift+=(P[face]-P0[face]).mean(0); hits+=1
        a=P0[sel]-P0[sel].mean(0); b_=P[sel]-P[sel].mean(0)
        u,_s,vt=np.linalg.svd(a.T@b_); flip=np.sign(np.linalg.det(vt.T@u.T)); R=vt.T@np.diag((1.0,1.0,flip))@u.T
        Q=(R@a.T).T+P0[sel].mean(0)+shift/max(hits,1)
        for _ in range(3):
            sd,nrm,_near,_poly=body.query(Q); worst=int(np.argmin(sd))
            if sd[worst]>=cfg['min_gap']: break
            Q=Q+nrm[worst]*(cfg['min_gap']-sd[worst])
        out[sel]=Q; moved+=1
    return out,moved


def stage_rigid_parts(P,P0,polys,cfg,body):
    """Separate small pieces (pocket, zip, loop) move as a rigid whole and stay on the fabric surface."""
    comp=_components(len(P),polys); ids,counts=np.unique(comp,return_counts=True); moved=0
    main_id=ids[np.argmax(counts)]; main_polys=[f for f in polys if comp[f[0]]==main_id]
    tree=BVHTree.FromPolygons([tuple(p) for p in P],main_polys,all_triangles=False,epsilon=0.0)
    tree0=BVHTree.FromPolygons([tuple(p) for p in P0],main_polys,all_triangles=False,epsilon=0.0)
    out=P.copy()
    for c,size in zip(ids,counts):
        sel=comp==c
        if c==main_id or size>len(P)*0.25 or size<3 or np.linalg.norm(P0[sel].max(0)-P0[sel].min(0))>0.40: continue
        a=P0[sel]-P0[sel].mean(0); b_=P[sel]-P[sel].mean(0)
        u,_s,vt=np.linalg.svd(a.T@b_); flip=np.sign(np.linalg.det(vt.T@u.T)); R=vt.T@np.diag((1.0,1.0,flip))@u.T
        Q=(R@a.T).T+P[sel].mean(0)
        height0=float(_signed_to(tree0,P0[sel])[0].mean()); now,normal=_signed_to(tree,Q)
        Q=Q+normal*(height0-float(now.mean()))
        sd,nrm,_near,_poly=body.query(Q); low=float(sd.min())
        if low<cfg['min_gap']: Q=Q+nrm.mean(0)*(cfg['min_gap']-low)
        out[sel]=Q; moved+=1
    return out,moved


def add_openings(context,target,body,kind):
    """Inner side of the fabric at openings and filler under the neckline: the play under the top piece hides the torso."""
    bm=bmesh.new(); bm.from_mesh(target.data); bm.verts.ensure_lookup_table(); bm.faces.ensure_lookup_table()
    # only real openings; small edges on the mesh need no lining and in folds it would poke through
    edges=[e for e in bm.edges if e.is_boundary]; parent={}; added=0; plug=0
    def find(a):
        parent.setdefault(a,a)
        while parent[a]!=a:
            parent[a]=parent[parent[a]]; a=parent[a]
        return a
    for e in edges: parent[find(e.verts[0].index)]=find(e.verts[1].index)
    loops={}
    for index in list(parent): loops.setdefault(find(index),[]).append(bm.verts[index].co.copy())
    boundary=[]
    for points in loops.values():
        if np.linalg.norm(np.ptp(np.array(points),axis=0))>0.05: boundary+=points
    if boundary:
        kd=KDTree(len(boundary))
        for i,co in enumerate(boundary): kd.insert(co,i)
        kd.balance()
        faces=[f for f in bm.faces if kd.find(f.calc_center_median())[2]<0.035]
        result=bmesh.ops.duplicate(bm,geom=faces)
        new_faces=[g for g in result['geom'] if isinstance(g,bmesh.types.BMFace)]; new_verts=[g for g in result['geom'] if isinstance(g,bmesh.types.BMVert)]
        normals={v:v.normal.copy() for v in new_verts}
        bmesh.ops.reverse_faces(bm,faces=new_faces)
        for v in new_verts: v.co-=normals[v]*0.003
        added=len(new_faces)
    if kind=='top':
        plug=_add_neck_plug(bm,body,{g.name.lower():g.index for g in target.vertex_groups})
    bm.to_mesh(target.data); bm.free(); target.data.update()
    return {'lining_faces':added,'plug_faces':plug}


def _add_neck_plug(bm,body,group_index):
    """Copy of the part of the torso that the fabric does not cover (neckline), with the collar colour."""
    bm.verts.ensure_lookup_table(); bm.faces.ensure_lookup_table()
    tree=BVHTree.FromBMesh(bm); exposed=set()
    for i,(co,n) in enumerate(zip(body.verts,body.normals)):
        if not (1.15<co[2]<1.535 and abs(co[0])<0.13 and n[1]<0.2): continue
        if tree.ray_cast(Vector(co)+Vector(n)*0.001,Vector(n),0.15)[0] is None: exposed.add(i)
    if not exposed: return 0
    polys=[p for p in body.polys if any(i in exposed for i in p)]
    ring={i for p in polys for i in p}
    polys=[p for p in body.polys if any(i in ring for i in p) and all(body.verts[i][2]<1.56 for i in p)]
    used=sorted({i for p in polys for i in p})
    uv_layer=bm.loops.layers.uv.active; deform=bm.verts.layers.deform.verify()
    center=Vector(body.verts[used].mean(0)); hit=tree.find_nearest(center)
    uv=None
    if uv_layer is not None and hit[2] is not None: uv=bm.faces[hit[2]].loops[0][uv_layer].uv.copy()
    mapping={}
    for i in used:
        v=bm.verts.new(Vector(body.verts[i])+Vector(body.normals[i])*0.002); mapping[i]=v
        for bi in np.nonzero(body.weights[i]>0.02)[0]:
            index=group_index.get(body.bones[bi])
            if index is not None: v[deform][index]=float(body.weights[i][bi])
    count=0
    for p in polys:
        try: face=bm.faces.new([mapping[i] for i in p])
        except ValueError: continue
        if uv is not None:
            for loop in face.loops: loop[uv_layer].uv=uv
        count+=1
    return count


def get_verts(obj):
    out=np.zeros(len(obj.data.vertices)*3); obj.data.vertices.foreach_get('co',out); return out.reshape(-1,3)


def set_verts(obj,V):
    obj.data.vertices.foreach_set('co',V.ravel()); obj.data.update()


def merge_parts(context,parts,name):
    """Copy of all parts into one mesh in world space; the FBX parent and scale are baked in."""
    objs=[]
    for src in parts:
        mesh=src.data.copy(); obj=bpy.data.objects.new(src.name+'_tmp',mesh); context.collection.objects.link(obj)
        mesh.transform(src.matrix_world); obj.matrix_world.identity()
        if mesh.has_custom_normals:
            with context.temp_override(object=obj,active_object=obj,selected_objects=[obj]):
                bpy.ops.mesh.customdata_custom_splitnormals_clear()
        if mesh.uv_layers: mesh.uv_layers[0].name='UVMap'
        if mesh.shape_keys: obj.shape_key_clear()
        # weights of a foreign FBX skeleton must not get into the P3D
        obj.vertex_groups.clear()
        objs.append(obj)
    target=max(objs,key=lambda o:len(o.data.vertices))
    if len(objs)>1:
        with context.temp_override(object=target,active_object=target,selected_objects=objs,selected_editable_objects=objs):
            bpy.ops.object.join()
    target.name=name; target.data.name=name
    from .compat import smooth_by_angle
    smooth_by_angle(target.data,math.radians(60.0))
    bm=bmesh.new(); bm.from_mesh(target.data)
    ngons=[f for f in bm.faces if len(f.verts)>4]
    if ngons: bmesh.ops.triangulate(bm,faces=ngons)
    bm.to_mesh(target.data); bm.free()
    return target


def align_posed(V,polys,body):
    """The model already stands in the DayZ pose per the skeleton: marks only sleeves and trouser legs by position on the body."""
    _sd,_n,_near,poly=body.query(V); edges=_edges(polys); bones=[body.bones[i] for i in body.poly_bone[poly]]; labels={'uniform':V.copy(),'crotch':0.815}
    arm_words=('arm','elbow','wrist','hand'); leg_words=('upleg','knee','leg','foot','toe')
    for key,prefix,words in (('arm_l','left',arm_words),('arm_r','right',arm_words),('leg_l','left',leg_words),('leg_r','right',leg_words)):
        raw=np.array([1.0 if b.startswith(prefix) and any(w in b for w in words) else 0.0 for b in bones])
        # the jacket bottom at the side is near the hanging hand but is not a sleeve: without this it would move with the hand and not go to the torso
        if words is arm_words: raw[(np.abs(V[:,0])<SLEEVE_MIN_X)&(V[:,2]<1.15)]=0.0
        labels[key]=_smooth_scalar(raw,edges,iterations=8)
    return V.copy(),labels,{'posed':True}


def _fit_rigid(target,V,polys,body,clothing_type,under):
    """Rigid piece: one offset out from the body and lower layers, weights on the torso or head."""
    rule=RIGID[clothing_type]; P=V.copy()
    # on the head the piece moves as one whole; on the torso each pouch seats itself
    comp=np.zeros(len(P),dtype=int) if clothing_type in ('HEADGEAR','GLASSES') else _components(len(P),polys); ids=np.unique(comp)
    # helmet and goggle straps lie inside the head; pushing out would send the whole piece sideways
    for _ in range(0 if clothing_type in ('HEADGEAR','GLASSES') else 6):
        sd,nrm,_near,poly=body.query(P); gap=body.gaps(poly,rule['min_gap'],0.003); moved=False
        for c in ids:
            sel=comp==c; short=gap[sel]-sd[sel]
            if short.max()<=0.0005: continue
            i=int(np.argmax(short)); direction=nrm[sel][i]; direction[2]*=0.25; P[sel]+=direction*short[i]; moved=True
        if not moved: break
    W=np.zeros((len(P),len(body.bones))); use=[body.bone_index[b] for b in rule['bones'] if b in body.bone_index]
    if clothing_type=='VEST':
        # the plate goes with the chest, the bottom lightly with the waist; no bending in the arms
        W[:,use[0]]=_smoothstep(1.0,1.3,P[:,2])*0.0+(1.0-_smoothstep(1.15,1.35,P[:,2]))
        W[:,use[1]]=_smoothstep(1.15,1.35,P[:,2])
    else:
        W[:,use[0]]=1.0
    return P,W


def _close_vest(P,body,under):
    """Front and back plate to the body or jacket: a rigid piece otherwise stands on its highest point and sticks out at the bottom."""
    reference=np.vstack(list(under.values())) if under else None
    middle=float(np.median(P[:,1])); front=P[:,1]<middle; Q=P.copy(); floor=0.006 if under else 0.014
    # the plates are in the middle of the body, straps and pouches line up with them
    span=max(float(np.ptp(P[:,1])),1e-6); side_mix=_smoothstep(0.0,0.35,np.abs(P[:,1]-middle)/(span*0.5))
    for sign,part in ((-1.0,front),(1.0,~front)):
        points=P[part&(np.abs(P[:,0])<0.16)&(P[:,2]>1.0)&(P[:,2]<1.4)]
        if len(points)<8: continue
        depth=points[:,1]; plate=points[(depth-np.percentile(depth,50))*sign>=0]
        limit=None
        if reference is not None:
            ref=reference[(np.abs(reference[:,0])<0.16)&(reference[:,2]>1.0)&(reference[:,2]<1.4)]
            ref=ref[(ref[:,1]-float(np.median(ref[:,1])))*sign>0]
            if len(ref): limit=float(np.percentile(ref[:,1]*sign,99))
        if limit is None:
            torso=body.verts[(np.abs(body.verts[:,0])<0.16)&(body.verts[:,2]>1.0)&(body.verts[:,2]<1.4)]
            limit=float((torso[:,1]*sign).max())
        inner=float(np.percentile(plate[:,1]*sign,2))
        gap=inner-(limit+floor)
        if gap>0: Q[part,1]-=sign*gap*side_mix[part]
    return Q


def under_layers(clothing_type):
    """Finished lower layers in the scene (world space); each only in its latest version."""
    rank=LAYER_RANK.get(clothing_type,0); latest={}
    for obj in bpy.data.objects:
        kind=obj.get('dayz_clothing_type','')
        if obj.type=='MESH' and obj.get('dayz_clothing_working',False) and LAYER_RANK.get(kind,99)<rank:
            latest[kind]=obj
    out={}
    for kind,obj in latest.items():
        world=np.array(obj.matrix_world); V=get_verts(obj)
        out[kind]=V@world[:3,:3].T+world[:3,3]
    return out


def layer_conflicts(P,polys,under,body):
    """How many points of the lower layer pass through this piece."""
    tree=BVHTree.FromPolygons([tuple(p) for p in P],polys,all_triangles=False,epsilon=0.0); top=float(P[:,2].max()); low=float(np.percentile(P[:,2],1))+0.015; count=0
    for U in under:
        check=U[(U[:,2]>low)&(U[:,2]<top)]
        _sd,nrm,_near,_poly=body.query(check)
        for p,n in zip(check,nrm):
            n=Vector(n)
            if tree.ray_cast(Vector(p)+n*0.0005,n,0.15)[0] is None: count+=1
    return count


def fit_posed_item(context,parts,ref,clothing_type,name):
    """Rigid pieces and limbs of a model that is already in the DayZ pose per the skeleton."""
    target=merge_parts(context,parts,name); V=get_verts(target); polys=[tuple(p.vertices) for p in target.data.polygons]; body=Body(ref); log={'type':clothing_type,'verts':len(V)}
    under=under_layers(clothing_type)
    if under: log['layers']={'pod':sorted(under),'max_mm':round(body.set_layers(list(under.values()))*1000,1)}
    if clothing_type in RIGID:
        P,W=_fit_rigid(target,V,polys,body,clothing_type,under)
        if clothing_type=='VEST': P=_close_vest(P,body,under); log['vest_closed']=True
    else:
        if clothing_type=='MASK': P=V.copy(); kind='head'
        else:
            cfg={'kind':'limb','gap':0.004,'min_gap':0.0015,'tight':0.0,'sigma':0.012,'relax':10}
            P=stage_conform(V,polys,body,cfg,'limb',rounds=3); P,_s=stage_collide(P,polys,body,cfg,np.zeros(len(body.verts),bool),rounds=6); kind='limb'
        W,_w=stage_weights(P,polys,body,kind,{})
    set_verts(target,P); apply_weights(target,W,body.bones)
    target['dayz_clothing_type']=clothing_type; target['dayz_clothing_working']=True
    sd=body.query(P)[0]; log['final']={'inside_pct':round(float(100*(sd<0).mean()),2),'min_mm':round(float(sd.min()*1000),1),'median_mm':round(float(np.median(sd)*1000),1),'pokes':0}
    return target,log


def fit_garment(context,parts,ref,clothing_type='JACKET',flip=False,name=None,ease=0.0,posed=False):
    """Main entry. Returns a new object and diagnostics; the original parts stay untouched.

    ease: extra looseness in metres. 0 = snug to the body, vanilla and SFM jackets correspond to about 0.010.
    """
    cfg=dict(GARMENTS[clothing_type]); kind=cfg['kind']
    if kind!='pants' and ease:
        cfg['gap']+=ease; cfg['min_gap']+=ease*0.5
        if cfg.get('sleeve_tube'): cfg['sleeve_tube']+=ease
    target=merge_parts(context,parts,name or (parts[0].name.split('.')[0]+'_DAYZ'))
    V=get_verts(target); polys=[tuple(p.vertices) for p in target.data.polygons]; body=Body(ref); log={'type':clothing_type,'verts':len(V)}
    under={}
    if cfg.get('layered'):
        under=under_layers(clothing_type)
        log['layers']={'pod':sorted(under),'max_mm':round(body.set_layers(list(under.values()),default_waist='PANTS' not in under)*1000,1)}
    if flip: V=V*np.array((-1.0,-1.0,1.0))
    if posed: P,labels,info=align_posed(V,polys,body)
    else: P,labels,info=stage_align_pants(V,polys) if kind=='pants' else stage_align_top(V,polys,body,cfg)
    log['align']=info
    P=stage_conform(P,polys,body,cfg,kind)
    if kind!='pants': P=stage_tighten(P,polys,body,cfg)
    covered=covered_body_mask(body,kind)
    P,stats=stage_collide(P,polys,body,cfg,covered)
    for _ in range(3):
        P=relax_displacement(P,P+_relax_delta(P,polys),polys,iterations=1)
        P,stats=stage_collide(P,polys,body,cfg,covered,rounds=14 if kind=='pants' else 24)
    log['collide']=stats[-2:]
    if kind=='pants': P=stage_pants_waist(P,polys,body,cfg); P,_s=stage_collide(P,polys,body,cfg,covered,rounds=6)
    if kind in ('top','pants'):
        P=stage_limit_ends(P,polys,body,cfg,kind,labels); P,_s=stage_collide(P,polys,body,cfg,covered,rounds=4)
        # check of clipping pushes the bottom away again, the last word belongs to the pull-in
        if kind=='top': P=pull_hem(P,body,labels)
    parts_stage=stage_rigid_parts if kind=='pants' else stage_attach_parts
    P,log['rigid_moved']=parts_stage(P,labels['uniform'],polys,cfg,body)
    set_verts(target,P)
    W,wlog=stage_weights(P,polys,body,kind,labels); log['weights']=wlog
    apply_weights(target,W,body.bones)
    target['dayz_clothing_type']=clothing_type; target['dayz_clothing_working']=True
    for attr,key in (('dz_limb_l','arm_l'),('dz_limb_r','arm_r')):
        if key in labels:
            layer=target.data.attributes.new(attr,'FLOAT','POINT'); layer.data.foreach_set('value',labels[key].astype(np.float32))
    sd=body.query(P)[0]
    log['openings']=add_openings(context,target,body,kind)
    remaining=body_pokes(P,polys,body,covered,same_side=kind!='pants')
    if remaining:
        ids_,n_=np.unique(np.argmax(body.weights[[r[0] for r in remaining]],axis=1),return_counts=True)
        log['poke_bones']={body.bones[int(i)]:int(c) for i,c in zip(ids_,n_)}
    if 'arm_l' in labels:
        arm=(labels['arm_l']+labels['arm_r'])>0.8; chest=(~arm)&(P[:,2]>1.0)&(P[:,2]<1.4)
        log['gap_mm']={'rukav':round(float(np.median(sd[arm])*1000),1),'trup':round(float(np.median(sd[chest])*1000),1),'lem':round(float(np.median(sd[(~arm)&(P[:,2]<1.0)])*1000),1)}
    if under: log['through_layers']=layer_conflicts(P,polys,list(under.values()),body)
    log['final']={'inside_pct':round(float(100*(sd<0).mean()),2),'min_mm':round(float(sd.min()*1000),1),'median_mm':round(float(np.median(sd)*1000),1),'pokes':len(remaining)}
    return target,log


__all__=('fit_garment','GARMENTS','Body')
