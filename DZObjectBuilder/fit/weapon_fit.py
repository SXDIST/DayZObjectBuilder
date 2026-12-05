# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""A downloaded firearm into DayZ, fitted to a vanilla template: orientation, position, moving parts, LODs, Memory,
proxies, magazine, attachments, config.

The template (the "weapons" part of the vanilla library, fit/vanilla_weapons.py) says where the barrel, trigger, bolt and
magazine well are. The weapon inherits the template class, so in game the character holds, aims, reloads and fires it
with the vanilla animations. Template coordinates are P3D (x, y up, z), in Blender (x, z, y).

This module is also the shared core of the other fit modules (items, vehicles, motorbikes, buildings, melee, creatures):
gather, face_names, _parts, surface_points, attach_textures, fix_closed_normals, protect_and_fit, odol_vertices,
VertexLimitError, _set_lod, _mesh_obj, _add_group, _box_lod, _memory_lod, _split_mesh, _lod_from_parts, _decimated.
Keep their names and signatures."""
import math
import os
import re

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

from . import weapon_templates as WT

MOVING=('trigger','bolt','firemode','mag_release','hammer','slide','pump','charging','selector','boltrelease','bolthandle','boltbody')
# the model has its own stock and handguard: the template has proxies for them, the new weapon does not need them
DROP_PROXY=('buttstock','handguard')
# the model is never decimated (user requirement): only the full LOD; over the binarize limit it must be split, not simplified
LOD_RATIOS=((1.0,1.0),)


def _bl(p): return Vector((p[0],p[2],p[1]))


def _np_bl(p): return np.array((p[0],p[2],p[1]),float)


# ---------------------------------------------------------------- source
def fix_closed_normals(bm):
    """Turn the normals of closed pieces (wheel, barrel, box) outward; open surfaces (glass, leaves, patches) keep the
    author's direction. Returns the number of flipped faces."""
    seen=set(); flipped=0
    for f in bm.faces:
        if f in seen: continue
        comp=[]; stack=[f]; seen.add(f)
        while stack:
            g=stack.pop(); comp.append(g)
            for e in g.edges:
                for h in e.link_faces:
                    if h not in seen: seen.add(h); stack.append(h)
        if len(comp)<4: continue
        edges={e for g in comp for e in g.edges}
        if any(len(e.link_faces)!=2 for e in edges): continue  # open piece
        before=[g.normal.copy() for g in comp]
        bmesh.ops.recalc_face_normals(bm,faces=comp)
        flipped+=sum(1 for g,n in zip(comp,before) if g.normal.dot(n)<0)
    return flipped


def gather(objects):
    """One mesh of all parts in world coordinates, n-gons split, UVs and materials kept."""
    bm=bmesh.new(); mats=[]; names=[]
    for obj in objects:
        if obj.type!='MESH': continue
        depsgraph=bpy.context.evaluated_depsgraph_get(); ev=obj.evaluated_get(depsgraph); me=ev.to_mesh()
        part=bmesh.new(); part.from_mesh(me); ev.to_mesh_clear(); part.transform(obj.matrix_world)
        # mirrored object (negative scale): after the conversion the faces would be inside out, transparent or black in game
        if obj.matrix_world.determinant()<0: bmesh.ops.reverse_faces(part,faces=part.faces)
        fix_closed_normals(part)
        offset=len(mats); mats+=[m for m in obj.data.materials] or [None]
        layer=part.faces.layers.int.get('dmt_obj') or part.faces.layers.int.new('dmt_obj')
        for f in part.faces: f.material_index+=offset; f[layer]=len(names)
        names.append(obj.name)
        tmp=bpy.data.meshes.new('dmt_tmp'); part.to_mesh(tmp); part.free(); bm.from_mesh(tmp); bpy.data.meshes.remove(tmp)
    ngons=[f for f in bm.faces if len(f.verts)>4]
    if ngons: bmesh.ops.triangulate(bm,faces=ngons)
    me=bpy.data.meshes.new('dmt_weapon_src'); bm.to_mesh(me); bm.free()
    for m in mats: me.materials.append(m)
    me['dmt_obj_names']=names  # names of the source objects (face attribute dmt_obj): doors, hood, lights are found by name
    return me


def face_names(me):
    """For each face the text of its object and material name (lower case): doors, hood and lights are found by it."""
    names=list(me.get('dmt_obj_names',[])); attr=me.attributes.get('dmt_obj')
    obj=np.zeros(len(me.polygons),np.int64)
    if attr is not None: attr.data.foreach_get('value',obj)
    mats=[(m.name if m else '') for m in me.materials]
    return [((names[obj[i]] if obj[i]<len(names) else '')+' '+(mats[p.material_index] if p.material_index<len(mats) else '')).lower()
            for i,p in enumerate(me.polygons)]


def _parts(me):
    """Connected pieces of the mesh (trigger, magazine and bolt are usually separate). Returns a piece label per vertex."""
    n=len(me.vertices); parent=np.arange(n)
    def find(a):
        while parent[a]!=a: parent[a]=parent[parent[a]]; a=parent[a]
        return a
    for e in me.edges:
        a,b=find(e.vertices[0]),find(e.vertices[1])
        if a!=b: parent[a]=b
    roots=np.array([find(i) for i in range(n)]); _u,label=np.unique(roots,return_inverse=True)
    return label


# ---------------------------------------------------------------- orientation and position
def _face_normals(V,F):
    T=V[F]; n=np.cross(T[:,1]-T[:,0],T[:,2]-T[:,0]); a=np.linalg.norm(n,axis=1); ok=a>1e-14
    return n[ok]/a[ok,None],a[ok]*0.5,F[ok]


def _refine_frame(R,N,A,iters=8,window=12.0):
    """Refine the axes so flat faces (side of the receiver, top edge, front) lie exactly on the axes (Kabsch on the normals)."""
    for _ in range(iters):
        Rn=N@R.T; k=np.abs(Rn).argmax(1); near=np.abs(Rn).max(1)>math.cos(math.radians(window))
        if near.sum()<3: break
        t=np.zeros((int(near.sum()),3)); t[np.arange(len(t)),k[near]]=np.sign(Rn[near,k[near]])
        H=(Rn[near]*A[near,None]).T@t; U,_S,Wt=np.linalg.svd(H)
        D=np.diag((1.0,1.0,float(np.sign(np.linalg.det(Wt.T@U.T)) or 1.0))); R=(Wt.T@D@U.T)@R
    return R


def _flat_frame(V,F):
    """Weapon axes from its flat faces. The principal axis of the mass distribution of a pistol is off by 6-14 degrees
    (the grip pulls it down); the sides and the top of the slide hold the barrel direction exactly. None for round models."""
    N,A,_F=_face_normals(V,F)
    if len(N)<12: return None
    if len(N)>60000:
        keep=np.random.default_rng(1).choice(len(N),60000,replace=False); N,A=N[keep],A[keep]
    cos=math.cos(math.radians(4)); sin=math.sin(math.radians(4))
    def strength(n): return float(A[np.abs(N@n)>cos].sum())
    def distinct(cands,limit):
        out=[]
        for n in cands:
            if all(abs(float(n@m))<math.cos(math.radians(10)) for m in out): out.append(n)
            if len(out)>=limit: break
        return out
    big=np.argsort(-A)[:160]
    firsts=distinct(sorted((N[i] for i in big),key=lambda n:-strength(n)),3)
    best=None
    for n1 in firsts:
        perp=np.nonzero(np.abs(N@n1)<sin)[0]
        if not len(perp): continue
        cand=perp[np.argsort(-A[perp])[:120]]
        for n2 in distinct(sorted((N[i] for i in cand),key=lambda n:-strength(n)),3):
            n2=n2-n1*(n1@n2); n2/=np.linalg.norm(n2)
            R=_refine_frame(_refine_frame(np.stack((n1,n2,np.cross(n1,n2))),N,A),N,A,window=4.0)
            score=float(A[np.abs(N@R.T).max(1)>cos].sum()/A.sum())
            if best is None or score>best[0]: best=(score,R)
    global LAST_FRAME_SCORE
    LAST_FRAME_SCORE=best[0] if best else 0.0
    return best[1] if best and best[0]>=0.2 else None


def surface_points(V,F,count=1500):
    T=V[F]; area=0.5*np.linalg.norm(np.cross(T[:,1]-T[:,0],T[:,2]-T[:,0]),axis=1)
    if area.sum()<=0: return V
    rng=np.random.default_rng(7); pick=rng.choice(len(T),size=count,p=area/area.sum())
    r1=np.sqrt(rng.random(count)); r2=rng.random(count)
    return T[pick,0]*(1-r1)[:,None]+T[pick,1]*(r1*(1-r2))[:,None]+T[pick,2]*(r1*r2)[:,None]


def _chamfer_box(P,C):
    """Shape match after aligning the length and centre of both clouds (mean distance both ways)."""
    P=P*(np.ptp(C[:,0])/max(np.ptp(P[:,0]),1e-9)); P=P-(P.min(0)+P.max(0))*0.5+(C.min(0)+C.max(0))*0.5
    def one(a,b):
        d=np.empty(len(a))
        for i in range(0,len(a),500): d[i:i+500]=np.sqrt(((a[i:i+500,None,:]-b[None,:,:])**2).sum(2)).min(1)
        return d.mean()
    return float(one(P,C)+one(C,P))


LAST_FRAME_SCORE=0.0


def _icp_rotation(P,C,iters=25):
    """Small rotation after which cloud P (length and centre aligned as in _chamfer_box) lies best on the template C."""
    k=np.ptp(C[:,0])/max(np.ptp(P[:,0]),1e-9); P=P*k; P=P-(P.min(0)+P.max(0))*0.5+(C.min(0)+C.max(0))*0.5
    P=P[::max(len(P)//700,1)]; total=np.eye(3)
    for _ in range(iters):
        d=((P[:,None,:]-C[None,:,:])**2).sum(2)
        A=np.vstack((P,P[d.argmin(0)])); B=np.vstack((C[d.argmin(1)],C))
        ca=A.mean(0); cb=B.mean(0); U,_s,Wt=np.linalg.svd((A-ca).T@(B-cb))
        D=np.diag((1.0,1.0,float(np.sign(np.linalg.det(Wt.T@U.T))) or 1.0)); dR=Wt.T@D@U.T
        P=(P-ca)@dR.T+cb; total=dR@total
        if abs(np.trace(dR)-3)<1e-8: break
    # refinement only: a large rotation means ICP slid to another shape
    return total if math.degrees(math.acos(max(-1.0,min(1.0,(np.trace(total)-1)/2))))<15 else np.eye(3)


def orient(V,template,faces=None):
    """Length along X, muzzle at -X as in vanilla, magazine and grip down; scaled only when the source is clearly not in
    metres. Axes from the flat faces of the model; which end is the front and which side is up is decided by the shape
    match with the vanilla template."""
    centre=V.mean(0); F=np.asarray(faces,int) if faces is not None and len(faces) else None
    frame=_flat_frame(V,F) if F is not None else None
    if frame is None:
        _u,_s,vt=np.linalg.svd(V-centre,full_matrices=False)
        # models are usually drawn along the axes; the magazine would tilt the principal axis by a few degrees
        for i in range(3):
            k=int(np.argmax(np.abs(vt[i])))
            if abs(vt[i][k])>0.97: axis=np.zeros(3); axis[k]=np.sign(vt[i][k]); vt[i]=axis
    else:
        ext=np.ptp((V-centre)@frame.T,axis=0); vt=frame[np.argsort(-ext)]  # length, height, thickness
    long=vt[0]
    coords=(V-centre)@vt.T; length=float(np.ptp(coords[:,0]))
    surface=template.get('surface')
    if F is not None and surface:
        # four options (muzzle forward/back x up/down); the one whose shape matches the vanilla weapon wins
        C=np.array([_np_bl(p) for p in surface]); S=surface_points(V,F)-centre; best=None
        if str(template.get('category',''))=='archery':
            # bows and crossbows: the longest dimension is often the limb, not the shot direction; all 24 poses are tried
            cands=[]
            for a in range(3):
                for b in range(3):
                    if a==b: continue
                    for sa in (1.0,-1.0):
                        for sb in (1.0,-1.0):
                            X=vt[a]*sa; Z=vt[b]*sb; cands.append(np.stack((X,np.cross(Z,X),Z)))
        else:
            heights=[vt[1],vt[2]] if np.ptp(coords[:,2])>0.7*np.ptp(coords[:,1]) else [vt[1]]
            cands=[]
            for h in heights:
                for sx in (1.0,-1.0):
                    for sz in (1.0,-1.0):
                        X=long*sx; Z=h*sz; Z=Z-X*(Z@X); Z/=np.linalg.norm(Z); cands.append(np.stack((X,np.cross(Z,X),Z)))
        weak=frame is None or LAST_FRAME_SCORE<0.3 or str(template.get('category',''))=='archery'
        for Rc in cands:
            # round models (shotguns, bows): the axes from the faces are off by a few degrees, the template shape refines them
            if weak: Rc=_icp_rotation(S@Rc.T,C)@Rc
            score=_chamfer_box(S@Rc.T,C)
            if best is None or score<best[0]: best=(score,Rc)
        R=best[1]
        Q=(V-centre)@R.T
        length=float(np.ptp(Q[:,0]))
        return _place(Q,R,length,template,centre)
    def end_area(sign):
        x=coords[:,0]*sign; k=x>x.max()-0.06*length; c=coords[k]
        return float(np.ptp(c[:,1])*np.ptp(c[:,2])) if k.sum()>3 else 1e9
    # muzzle: the thinner end
    muzzle_sign=1.0 if end_area(1.0)<end_area(-1.0) else -1.0
    X=-long*muzzle_sign  # muzzle at -X
    # up: the barrel is on top, magazine and grip hang down; height is larger than thickness
    second,third=vt[1],vt[2]
    ext2=float(np.ptp(coords[:,1])); ext3=float(np.ptp(coords[:,2])); up=second if ext2>=ext3 else third
    x=(V-centre)@long*muzzle_sign; tip=V[x>x.max()-0.04*length].mean(0); h=(V-centre)@up; tip_h=(tip-centre)@up
    if tip_h<(h.min()+h.max())*0.5: up=-up
    Z=up-X*(up@X); Z/=np.linalg.norm(Z); Y=np.cross(Z,X)
    R=np.stack((X,Y,Z))  # rows: the new axes
    Q=(V-centre)@R.T
    return _place(Q,R,length,template,centre)


def _grip_shift(Q,S,template):
    """Shift along X that puts the grip of the model (everything below the barrel) best onto the grip of the vanilla pistol."""
    C=np.array([_np_bl(p) for p in template['surface']]); bore=_np_bl(template['memory']['usti hlavne'][0])[2]
    a=S[S[:,2]<bore-0.03]; b=C[C[:,2]<bore-0.03]
    if len(a)<20 or len(b)<20: return 0.0
    a=a[::max(len(a)//500,1)]
    def cost(dx):
        d=np.sqrt((((a+np.array((dx,0,0)))[:,None,:]-b[None,:,:])**2).sum(2))
        return float(d.min(1).mean()+d.min(0).mean())
    grid=np.arange(-0.10,0.1001,0.004); best=min(grid,key=cost)
    fine=np.arange(best-0.004,best+0.0041,0.0005); return float(min(fine,key=cost))


UNIT_FACTORS=(1.0,0.01,0.001,0.0254,0.1,0.3048,10.0,100.0)


def _place(Q,R,length,template,centre):
    """Scale (only for clearly different units: cm, mm, inches) and the shift of the muzzle onto the template muzzle."""
    surface=template.get('surface')
    t_len=float(np.ptp(np.array(surface)[:,0])) if surface else float(template.get('barrel_length',0.4))*2.2
    scale=1.0
    if not 0.4<length/max(t_len,1e-6)<2.5:
        scale=min(UNIT_FACTORS,key=lambda f:abs(math.log(max(length*f,1e-9)/t_len)))
        Q=Q*scale
    # muzzle: a pistol ends in front with both the slide and the frame below it; the barrel is in the slide, not between them
    usti=_np_bl(template['memory']['usti hlavne'][0])
    x=Q[:,0]; tip=Q[x<x.min()+0.012]
    if len(tip)<4: tip=Q[x<x.min()+0.03]
    width=float(np.ptp(tip[:,1])); top=float(tip[:,2].max())
    if np.ptp(tip[:,2])>2.2*max(width,0.004):
        bore=np.array((tip[:,0].min(),float(np.median(tip[:,1])),top-width*0.55))
    else:
        bore=np.array((tip[:,0].min(),float(np.median(tip[:,1])),float(np.median(tip[:,2]))))
    move=usti-bore; Q=Q+move
    return Q,{'rotation':R.tolist(),'scale':scale,'move':move.tolist(),'length':length*scale}


# ---------------------------------------------------------------- parts
def _box(region,margin):
    lo=_np_bl(region['min'])-margin; hi=_np_bl(region['max'])+margin
    return np.minimum(lo,hi),np.maximum(lo,hi)


def _proxy_frame(tri):
    """Origin at the right angle corner, Y along the longer leg, Z along the shorter (verified on the AKM magazine)."""
    T=np.array(tri,float)
    for o in range(3):
        a,b=[i for i in range(3) if i!=o]; u=T[a]-T[o]; v=T[b]-T[o]
        if abs(u@v)<1e-4*np.linalg.norm(u)*np.linalg.norm(v)+1e-9:
            long_,short=(u,v) if np.linalg.norm(u)>=np.linalg.norm(v) else (v,u)
            Yp=long_/np.linalg.norm(long_); Zp=short/np.linalg.norm(short); Xp=np.cross(Yp,Zp)
            return T[o],np.stack((Xp,Yp,Zp),axis=1)
    raise RuntimeError('proxy triangle without a right angle')


MAG_WORDS=('magazine','magazin','zasobnik','stanag','=mag','=clip')
ATT_WORDS={'muzzle':('suppressor','supressor','silencer','tlumic','muffler','moderator'),
           'optic':('acog','scope','optic','reflex','holo','eotech','aimpoint','reddot','killflash','=kill','sunshade','=pso','kobra','zamerovac','dalekohled'),
           'buttstock':('stock','buttstock','=butt','pazba'),
           'handguard':('=rail','handguard','=ris','quadrail','predpazbi','=rails','frontgrip','foregrip','verticalgrip','vertgrip','=afg'),
           'light':('flashlight','=light','torch','laser','=peq','svitiln','=lamp')}


def comp_text(me,label):
    """Object and material name text for each mesh piece (from the first face of the piece)."""
    names=face_names(me); text=['']*(label.max()+1)
    for p,t in zip(me.polygons,names):
        c=label[p.vertices[0]]
        if not text[c]: text[c]=t
    return text


def _has_words(text,words):
    """'=word' = whole word (short words: mag, ris, peq), otherwise the start of a word."""
    ws=[w for w in re.split(r'[^a-z0-9]+',text.lower()) if w]
    for k in words:
        if k.startswith('='):
            if k[1:] in ws: return True
        elif any(w.startswith(k) for w in ws) or k in text.lower().replace(' ','').replace('_',''): return True
    return False


def assign_attachments(Q,me,label,part_name,template,log):
    """Attachments of the downloaded weapon (suppressor, optic, stock, handguard, flashlight) as separate items in the
    template slots. 1) by object/material name, 2) the stock by its position behind the template stock proxy, 3) unnamed
    small bits (grip, chemlight, tape, switch) go with the part they sit on. Returns {piece: kind}."""
    items=template.get('proxy_items') or {}
    kinds={it['kind']:path for path,it in items.items()}
    if not kinds: return {}
    n=label.max()+1; lo=np.full((n,3),np.inf); hi=np.full((n,3),-np.inf)
    np.minimum.at(lo,label,Q); np.maximum.at(hi,label,Q); count=np.bincount(label,minlength=n)
    text=comp_text(me,label); out={}
    free=[c for c in range(n) if not part_name[c] and count[c]>=3]
    for c in free:
        for kind,words in ATT_WORDS.items():
            if kind in kinds and _has_words(text[c],words): out[c]=kind; break
    # unnamed stock: pieces behind the start of the template stock (a downloaded stock is often longer, reaching further
    # forward); the buffer tube (a long thin cylinder) stays on the weapon as in vanilla
    if 'buttstock' in kinds and 'buttstock' not in out.values():
        o,R=_proxy_frame([_np_bl(p) for p in template['proxy_tris'][kinds['buttstock']]])
        size=hi-lo; centre=(lo+hi)*0.5
        for c in free:
            if c in out or count[c]<3: continue
            tube=size[c][1]<0.045 and size[c][2]<0.045 and size[c][0]>0.08
            if centre[c][0]>o[0]-0.08 and lo[c][0]>o[0]-0.3 and not tube: out[c]='buttstock'
    # small unnamed bits: an object (not the main body) touching an attachment goes with it
    attr=me.attributes.get('dmt_obj'); obj=np.zeros(len(me.polygons),np.int64)
    if attr is not None: attr.data.foreach_get('value',obj)
    comp_obj=np.zeros(n,np.int64)
    for p,o_ in zip(me.polygons,obj): comp_obj[label[p.vertices[0]]]=o_
    faces_per_obj=np.bincount(obj,minlength=comp_obj.max()+1)
    main=int(np.argmax(faces_per_obj)) if len(faces_per_obj) else -1
    boxes={}
    for c,k in out.items():
        b=boxes.setdefault(k,[np.full(3,np.inf),np.full(3,-np.inf)]); b[0]=np.minimum(b[0],lo[c]); b[1]=np.maximum(b[1],hi[c])
    by_obj={}
    for c in free:
        if c not in out: by_obj.setdefault(int(comp_obj[c]),[]).append(c)
    for o_,comps in by_obj.items():
        if o_==main or any(comp_obj[c]==o_ for c in out): continue  # main body; an object already partly assigned is not split
        olo=lo[comps].min(0)-0.005; ohi=hi[comps].max(0)+0.005
        best=None
        for k,(blo,bhi) in boxes.items():
            inter=np.clip(np.minimum(ohi,bhi)-np.maximum(olo,blo),0,None); v=float(np.prod(inter))
            if v>0 and np.prod(ohi-olo)<np.prod(bhi-blo)*1.5 and (best is None or v>best[0]): best=(v,k)
        if best:
            for c in comps: out[c]=best[1]
    log['attachments']={k:int(sum(count[c] for c in out if out[c]==k)) for k in set(out.values())}
    return out


def classify(Q,me,label,template,log):
    """Each mesh piece into a template part by its position; the magazine below the magazine well in front of the trigger."""
    regions=template.get('regions',{}); out=np.full(label.max()+1,'',dtype=object)
    lo=np.full((label.max()+1,3),np.inf); hi=np.full((label.max()+1,3),-np.inf)
    np.minimum.at(lo,label,Q); np.maximum.at(hi,label,Q); centre=(lo+hi)*0.5; size=hi-lo
    count=np.bincount(label)
    total_len=float(np.ptp(Q[:,0]))
    for name in MOVING:
        if name not in regions: continue
        # the part lies entirely inside the template region (with a margin for a different model); the centre alone is not enough, the handguard would go with the bolt
        rlo,rhi=_box(regions[name],0.016)
        for p in range(len(out)):
            if out[p] or count[p]<8: continue
            if (lo[p]>=rlo).all() and (hi[p]<=rhi).all() and size[p].max()<0.35*total_len:
                # the bolt is at the receiver, not along the gas tube (rings, upper handguard)
                if name=='bolt' and hi[p][0]<_np_bl(regions[name]['max'])[0]-0.06: continue
                out[p]=name
    # magazine: first by object/material name (Magazine, mag, ...); then by position in the template magazine well
    seat=template.get('magazine_seat'); mag_tri=next((t for k,t in template.get('proxy_tris',{}).items() if 'magazine' in k.lower()),None)
    text=comp_text(me,label)
    named=[p for p in range(len(out)) if not out[p] and count[p]>=4 and _has_words(text[p],MAG_WORDS)]
    if named:
        for p in named: out[p]='magazine'
    elif seat:
        slo=_np_bl(seat['min']); shi=_np_bl(seat['max']); slo,shi=np.minimum(slo,shi)-np.array((0.06,0.03,0.06)),np.maximum(slo,shi)+np.array((0.06,0.03,0.0))
        bore=_np_bl(template['memory']['usti hlavne'][0])[2]
        raw=np.abs(_np_bl(seat['max'])-_np_bl(seat['min'])); seat_top=float(max(_np_bl(seat['min'])[2],_np_bl(seat['max'])[2]))
        pistol=str(template.get('category','')).startswith('pistol')
        if pistol:
            # a pistol grip wraps the magazine well: the magazine is only a part lying almost entirely in the well (trigger guard and frame are in front of it)
            tlo=np.minimum(_np_bl(seat['min']),_np_bl(seat['max'])); thi=np.maximum(_np_bl(seat['min']),_np_bl(seat['max']))
            pad=np.array((0.02+0.15*raw[0],0.012,0.03)); vin=((Q>=tlo-pad)&(Q<=thi+pad)).all(1)
            frac=np.bincount(label,weights=vin.astype(float),minlength=len(out))/np.maximum(count,1)
        for p in range(len(out)):
            if out[p]: continue
            # behind the well are the trigger guard and trigger, they are not the magazine
            behind=centre[p][0]>_np_bl(seat['max'])[0]+0.008
            # sized like a magazine and mostly inside the well; on a pistol the whole frame with grip and trigger guard surrounds the well
            fits=size[p][0]<=raw[0]*1.7+0.03 and size[p][1]<=raw[1]*2.0+0.02
            inter=np.clip(np.minimum(hi[p],shi)-np.maximum(lo[p],slo),0,None); vol=np.prod(np.maximum(size[p],1e-4))
            inside=float(np.prod(np.maximum(inter,1e-4))/vol)>0.6
            if pistol:
                # the magazine is inside the grip: not wider than the vanilla magazine and centred; grip panels are on the sides or wider
                mid_y=float(_np_bl(seat['min'])[1]+_np_bl(seat['max'])[1])*0.5
                inside=inside and frac[p]>=0.85 and size[p][1]<=raw[1]+0.004 and abs(centre[p][1]-mid_y)<=0.006
                # and it is a magazine-like piece, not a trigger bar or a grip strip
                inside=inside and size[p][2]>=0.5*raw[2] and float(np.prod(np.maximum(size[p],1e-4)))>=0.2*float(np.prod(np.maximum(raw,1e-4)))
            # the magazine does not rise above the top of the vanilla magazine in the well; the well and receiver are higher and stay on the weapon
            below_seat=hi[p][2]<=seat_top+0.015
            if not behind and fits and inside and below_seat and (centre[p]>=slo).all() and (centre[p]<=shi).all() and centre[p][2]<bore-0.03 and size[p].max()>0.01: out[p]='magazine'
    elif mag_tri:
        origin,_R=_proxy_frame([_np_bl(p) for p in mag_tri])
        trig=regions.get('trigger'); front=_np_bl(trig['min'])[0] if trig else origin[0]+0.1
        bore=_np_bl(template['memory']['usti hlavne'][0])[2]
        for p in range(len(out)):
            if out[p]: continue
            below=centre[p][2]<bore-0.03 and hi[p][2]<bore+0.015
            near=abs(centre[p][0]-origin[0])<0.16 and centre[p][0]<front+0.005 and abs(centre[p][1]-origin[1])<0.05
            if below and near and size[p][0]<0.45*total_len: out[p]='magazine'
    found={n:int(sum(count[p] for p in range(len(out)) if out[p]==n)) for n in set(out) if n}
    log['part_boxes']=[(int(p),out[p] or '-',int(count[p]),[round(float(x),3) for x in lo[p]],[round(float(x),3) for x in hi[p]]) for p in np.argsort(-count)[:30]]
    log['parts']=found
    return out


# ---------------------------------------------------------------- building the LOD objects
def _set_lod(obj,lod_type,resolution,props=()):
    """Mark obj as a LOD (DMT type name, resolution, named properties) in the Object Builder properties."""
    from . import host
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


def _decimated(context,obj,ratio):
    return obj  # no decimation: the model keeps its full quality
    if ratio>=0.999: return obj
    mod=obj.modifiers.new('dmt_dec','DECIMATE'); mod.ratio=ratio; mod.use_collapse_triangulate=False
    with context.temp_override(object=obj,active_object=obj,selected_objects=[obj]): bpy.ops.object.modifier_apply(modifier=mod.name)
    tri=[p for p in obj.data.polygons if len(p.vertices)>4]
    if tri:
        bm=bmesh.new(); bm.from_mesh(obj.data); bmesh.ops.triangulate(bm,faces=[f for f in bm.faces if len(f.verts)>4]); bm.to_mesh(obj.data); bm.free()
    return obj


ODOL_VERTEX_BUDGET=45000  # binarize refuses a LOD over 65535 vertices ("Too many vertices"); headroom for splits by normals


def render_vertices(data):
    """How many vertices a part has after binarizing: every vertex x UV combination is its own vertex."""
    if not data.get('uvs'): return len(data['verts'])
    seen=set()
    for face,loops in zip(data['faces'],data['uvs']):
        for v,uv in zip(face,loops): seen.add((v,round(float(uv[0]),5),round(float(uv[1]),5)))
    return len(seen)


def budget_scale(parts,fixed=()):
    """Decimation factor that fits the LOD into the binarize limit; parts in fixed are not decimated."""
    return 1.0  # no decimation
    est={k:render_vertices(v) for k,v in parts.items()}
    keep=sum(n for k,n in est.items() if k in fixed); rest=sum(n for k,n in est.items() if k not in fixed)
    if keep+rest<=ODOL_VERTEX_BUDGET or rest<=0: return 1.0
    return max(0.02,(ODOL_VERTEX_BUDGET-keep)/rest)


def odol_vertices(obj):
    """Vertices of a finished LOD as binarize counts them: vertex x UV x normal combinations."""
    me=obj.data
    from .compat import ensure_corner_normals
    ensure_corner_normals(me)
    n=len(me.loops)
    if not n: return 0
    vi=np.zeros(n,np.int64); me.loops.foreach_get('vertex_index',vi)
    nor=np.zeros(n*3); me.loops.foreach_get('normal',nor)
    cols=[vi[:,None].astype(float),np.round(nor.reshape(-1,3),3)]
    uv=me.uv_layers.active
    if uv:
        u=np.zeros(n*2); uv.data.foreach_get('uv',u); cols.append(np.round(u.reshape(-1,2),5))
    return int(len(np.unique(np.hstack(cols),axis=0)))


def fit_vertex_budget(context,obj,limit=60000):
    """Simplify the LOD until binarize accepts it (at most 65535 vertices). Disabled: the model is never decimated."""
    count=odol_vertices(obj); steps=6  # no decimation
    while count>limit and steps<6:
        _decimated(context,obj,max(0.05,limit/count*0.92)); count=odol_vertices(obj); steps+=1
    return count


BINARIZE_VERTEX_LIMIT=65535


class VertexLimitError(RuntimeError):
    pass


def protect_and_fit(context,obj,limit=BINARIZE_VERTEX_LIMIT):
    """Check the binarize limit. The model is not simplified: over the limit the export stops with a clear error."""
    count=odol_vertices(obj)
    if count<=limit: return count
    raise VertexLimitError(f'{obj.name}: {count} vertices, binarize accepts at most {limit} in one LOD. The model is not simplified; split it into several parts (proxies) or reduce it.')
    me=obj.data; n=len(me.vertices)
    keep=np.zeros(n,bool)
    proxy={g.index for g in obj.vertex_groups if g.name.lower().startswith('proxy')}
    if proxy:
        for v in me.vertices:
            if any(x.group in proxy and x.weight>0 for x in v.groups): keep[v.index]=True
    label=_parts(me); size=np.bincount(label); keep|=size[label]<200
    group=obj.vertex_groups.new(name='dmt_decimate_free')
    free=[int(i) for i in np.nonzero(~keep)[0]]
    if free: group.add(free,1.0,'REPLACE')
    for _try in range(6):
        mod=obj.modifiers.new('dmt_budget','DECIMATE'); mod.ratio=max(0.05,limit/count*0.92); mod.use_collapse_triangulate=False
        mod.vertex_group=group.name; mod.vertex_group_factor=1.0
        with context.temp_override(object=obj,active_object=obj,selected_objects=[obj]): bpy.ops.object.modifier_apply(modifier=mod.name)
        count=odol_vertices(obj)
        if count<=limit: break
    obj.vertex_groups.remove(obj.vertex_groups['dmt_decimate_free'])
    ngons=[p for p in obj.data.polygons if len(p.vertices)>4]
    if ngons:
        bm=bmesh.new(); bm.from_mesh(obj.data); bmesh.ops.triangulate(bm,faces=[f for f in bm.faces if len(f.verts)>4]); bm.to_mesh(obj.data); bm.free()
    print(f'DZOB: {obj.name} simplified to {count} vertices (binarize limit 65535)')
    return count


def _split_mesh(me,Q,face_part,names):
    """Each part as its own data: vertices, faces, UVs and material indices."""
    uv=me.uv_layers.active; out={}
    for name in names:
        faces=[p for p in me.polygons if face_part[p.index]==name]
        if not faces: continue
        ids=sorted({v for p in faces for v in p.vertices}); remap={v:i for i,v in enumerate(ids)}
        out[name]={'verts':Q[ids],'faces':[[remap[v] for v in p.vertices] for p in faces],
                   'uvs':[[tuple(uv.data[li].uv) for li in p.loop_indices] for p in faces] if uv else None,'mat':[p.material_index for p in faces]}
    return out


def _lod_from_parts(context,name,parts,mats,collection,ratio,proxies,keep_small):
    """One LOD: the parts (each its own selection), proxy triangles, and camo over everything."""
    pieces=[]
    for part,data in parts.items():
        if not keep_small and part=='zbytek' and False: pass
        obj=_mesh_obj(f'{name}_{part}',data['verts'],data['faces'],collection,data['uvs'],mats,data['mat'])
        moving=part!='zbytek'
        # small moving parts are decimated less, otherwise they vanish
        _decimated(context,obj,min(1.0,ratio*(2.5 if moving else 1.0)))
        _add_group(obj,'camo',range(len(obj.data.vertices)))
        _add_group(obj,part if moving else 'zbytek',range(len(obj.data.vertices)))
        pieces.append(obj)
    for path,tri in proxies.items():
        pts=[_bl(p) for p in tri]
        obj=_mesh_obj(f'{name}_proxy',[pts[2],pts[1],pts[0]],[[0,1,2]],collection)  # export reverses the order: the result matches the template
        _add_group(obj,'proxy:'+path,range(3))
        if 'magazine' in path.lower(): _add_group(obj,'magazine',range(3))
        pieces.append(obj)
    for o in pieces: o.select_set(False)
    for o in pieces: o.select_set(True)
    context.view_layer.objects.active=pieces[0]
    with context.temp_override(active_object=pieces[0],selected_editable_objects=pieces,selected_objects=pieces): bpy.ops.object.join()
    obj=pieces[0]; obj.name=name
    return obj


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
    verts=[]; groups=[]
    for key,pts in points.items():
        ids=[]
        for p in pts: ids.append(len(verts)); verts.append(tuple(_bl(p)))
        groups.append((key,ids))
    obj=_mesh_obj(name,verts,[],collection)
    for key,ids in groups: _add_group(obj,key,ids)
    _set_lod(obj,'MEMORY',1.0e15,(('autocenter','0'),))
    return obj


# ---------------------------------------------------------------- textures
GENERIC_WORDS={'diffuse','albedo','basecolor','base','color','colour','normal','nrm','nohq','texture','tex','map','mat','material',
               'materials','max','default','lambert','phong','blinn','standard','surface','shader','png','jpg','tga','car','gun',
               'weapon','model','mesh','low','high','final','new','the','and','set','seta','setb','opaque','smooth','rough','2k','4k'}
TEX_KINDS=(('Base Color',('albedo','basecolor','base_color','diffuse','_co','color','_d.')),('Normal',('normal','_nohq','_nrm','_n.')))


_TEX_CACHE={}


def _texture_files(folders):
    """Images in the folders and their subfolders (3 levels deep); for a source/model folder also the folder above it (Sketchfab: source + textures)."""
    roots=[]
    for folder in folders:
        if not folder or not os.path.isdir(folder): continue
        roots.append(os.path.normpath(folder))
        if os.path.basename(os.path.normpath(folder)).lower() in ('source','sources','model','models','mesh','meshes','fbx','obj'):
            roots.append(os.path.dirname(os.path.normpath(folder)))
    key=tuple(sorted(set(roots)))
    if key in _TEX_CACHE: return _TEX_CACHE[key]
    seen={};
    for root in key:
        base=root.count(os.sep)
        for folder,dirs,names in os.walk(root):
            if folder.count(os.sep)-base>=3: dirs[:]=[]
            for f in names:
                if f.lower().endswith(('.png','.jpg','.jpeg','.tga','.tif','.tiff','.bmp','.dds')):
                    p=os.path.normcase(os.path.join(folder,f)); seen.setdefault(p,os.path.join(folder,f))
    _TEX_CACHE[key]=list(seen.values())
    return _TEX_CACHE[key]


def attach_textures(material,folders):
    """Downloaded models keep their textures next to the FBX or in a textures folder, and the FBX often does not find them.
    Connects the base color and the normal map. Returns the image files used."""
    if material is None: return []
    material.use_nodes=True; nodes=material.node_tree.nodes; links=material.node_tree.links
    bsdf=next((n for n in nodes if n.type=='BSDF_PRINCIPLED'),None)
    if bsdf is None: return []
    files=_texture_files(folders)
    used=[]
    # words from the names of the other materials and objects: a texture with such a word belongs to another part
    split=lambda s:{t for t in re.split(r'[^a-z0-9]+',re.sub(r'\.\d+$','',s).lower()) if len(t)>=3 and t not in GENERIC_WORDS}
    mine=split(material.name)|{t for o in bpy.data.objects if o.type=='MESH' and any(m is not None and m.name==material.name for m in o.data.materials) for t in split(o.name)}
    foreign=set()
    for o in bpy.data.objects:
        if o.type!='MESH': continue
        foreign|=split(o.name)
        for m in o.data.materials:
            if m is not None and m.name!=material.name: foreign|=split(m.name)
    foreign-=mine
    for socket,keys in TEX_KINDS:
        current=bsdf.inputs[socket]
        if current.is_linked:
            node=current.links[0].from_node
            if node.type=='TEX_IMAGE' and node.image and node.image.size[0]: continue
        # several materials in the folder: the texture sharing most words with the material name (LittleBuilding_Door -> ..._Door_BaseColor)
        tokens=[t for t in re.split(r'[^a-z0-9]+',material.name.lower()) if len(t)>=3]
        # strong words first: "_co" would otherwise also catch "_Concrete_AO"
        cands=[]
        for tier in (keys[:4],keys[4:]):
            cands=[f for f in files if any(k in os.path.basename(f).lower() for k in tier) and not re.search(r'_(ao|rough|roughness|metal|metallic|height|opacity)\b',os.path.splitext(os.path.basename(f).lower())[0])]
            if cands: break
        def score(f,toks=None):
            # whole words (Engine = ..._Engine_D); substrings only for longer words, otherwise "car" would join CarPaint and Car_Dodge_Badge
            stem=os.path.splitext(os.path.basename(f).lower())[0]
            words={w for w in re.split(r'[^a-z0-9]+',stem) if len(w)>=3 and w not in GENERIC_WORDS}
            own=[t for t in (tokens if toks is None else toks) if t not in GENERIC_WORDS]
            # the file carries the word of another part (Glock_Slide_Normal for the frame Glock_Frame): it belongs there, not here
            if words & (foreign-set(own)): return -1
            return sum(1 for t in own if t in words or (len(t)>=5 and any(t in w or (len(w)>=5 and w in t) for w in words)))
        pick=max(cands,key=lambda f:(score(f),-cands.index(f))) if cands else None
        if not pick: continue
        if score(pick)<=0:
            # generic material name (Material.001, lambert2, phong4): the texture by the name of the object using the material
            hint=[t for o in bpy.data.objects if o.type=='MESH' and any(m is not None and m.name==material.name for m in o.data.materials)
                  for t in re.split(r'[^a-z0-9]+',re.sub(r'\.\d+$','',o.name).lower()) if len(t)>=3]
            if hint:
                alt=max(cands,key=lambda f:(score(f,hint),-cands.index(f)))
                if score(alt,hint)>0: pick=alt; tokens=hint
        if score(pick)<=0:
            # no shared word: a foreign texture (a decal logo, windows...); only when it is the only one in the folder
            # and the material has no colour of its own does it belong to the whole model. Otherwise keep the colour.
            base=tuple(bsdf.inputs['Base Color'].default_value[:3])
            plain=min(base)>0.75 and max(base)-min(base)<0.05
            if socket!='Base Color' or len(cands)!=1 or not plain: continue
        tex=nodes.new('ShaderNodeTexImage'); tex.image=bpy.data.images.load(pick,check_existing=True); used.append(pick)
        if socket=='Normal':
            tex.image.colorspace_settings.name='Non-Color'; nm=nodes.new('ShaderNodeNormalMap'); links.new(tex.outputs['Color'],nm.inputs['Color']); links.new(nm.outputs['Normal'],bsdf.inputs['Normal'])
        else: links.new(tex.outputs['Color'],bsdf.inputs[socket])
    return used


# ---------------------------------------------------------------- main entry
def analyze_weapon(objects,template_name,log):
    """Shared start of the check and the build: orientation to the template, magazine, attachments."""
    lib=WT.load_library(); template=lib[template_name]
    me=gather(objects); V=np.array([v.co for v in me.vertices])
    tris=[(p.vertices[0],p.vertices[k],p.vertices[k+1]) for p in me.polygons for k in range(1,len(p.vertices)-1)]
    Q,pose=orient(V,template,tris); log['pose']=pose
    label=_parts(me); part_name=classify(Q,me,label,template,log)
    # second alignment by the magazine: the hands hold the grip and the well, the barrel length may differ
    seat=template.get('magazine_seat'); mag_ids=np.nonzero(np.isin(label,[p for p in range(len(part_name)) if part_name[p]=='magazine']))[0]
    if str(template.get('category','')).startswith('pistol') and template.get('surface'):
        # pistol: the hand holds the grip; the bottom of the model is laid onto the bottom of the vanilla pistol (the magazine is hidden or missing)
        dx=_grip_shift(Q,surface_points(Q,np.asarray(tris,int)),template)
        Q=Q+np.array((dx,0.0,0.0)); log['grip_shift_mm']=round(dx*1000,1)
        part_name=classify(Q,me,label,template,log)
    elif seat and len(mag_ids):
        M=Q[mag_ids]; top=M[M[:,2]>M[:,2].max()-0.02]; want=_np_bl(seat['top_centre'])
        dx=float(want[0]-top[:,0].mean()); Q=Q+np.array((dx,0.0,0.0)); log['seat_shift_mm']=round(dx*1000,1)
        part_name=classify(Q,me,label,template,log)
    att=assign_attachments(Q,me,label,part_name,template,log)  # suppressor, optic, stock, handguard, flashlight as items
    return {'template':template,'me':me,'Q':Q,'label':label,'part_name':part_name,'att':att,'tris':tris}


def build_weapon(context,objects,template_name,name,out_dir,game_prefix,textures,log,sight_cfg=None):
    """Build the weapon and its magazine and attachments as P3Ds in out_dir. Returns ({what: path}, template)."""
    from . import host
    A=analyze_weapon(objects,template_name,log); template=A['template']; me=A['me']; Q=A['Q']; label=A['label']; part_name=A['part_name']; att=A['att']
    face_part=['']*len(me.polygons)
    for p in me.polygons:
        c=label[p.vertices[0]]; n=part_name[c]
        face_part[p.index]=('att_'+att[c]) if c in att else (n if n else 'zbytek')
    collection=bpy.data.collections.new(f'DayZ Weapon - {name}'); context.scene.collection.children.link(collection)
    # materials: texture and rvmat per slot as written by host.write_materials
    shell=_mesh_obj(name,Q,[list(p.vertices) for p in me.polygons],collection); shell.data.materials.append(me.materials[0] if me.materials else None)
    slots=textures or [('#(argb,8,8,3)color(0.3,0.3,0.3,1,CO)',f'{game_prefix}\\data\\{name}.rvmat')]
    mats=[]
    for texture,rvmat in slots:
        m=bpy.data.materials.new(f'{name}_mat'); m['dayz_texture']=texture; m['dayz_rvmat']=rvmat; mats.append(m)
    bpy.data.objects.remove(shell)
    mat_count=len(mats); face_mat=[min(p.material_index,mat_count-1) for p in me.polygons]
    for p,mi in zip(me.polygons,face_mat): p.material_index=mi
    names=sorted(set(face_part)); parts=_split_mesh(me,Q,face_part,[n for n in names if n!='magazine' and not n.startswith('att_')])
    mag=_split_mesh(me,Q,face_part,['magazine']).get('magazine')
    # the template has stock and handguard proxies, the new weapon has them in the model; when they were separated as items the proxy stays
    extracted={template['proxy_items'][k]['kind'] for k in template.get('proxy_items',{}) if template['proxy_items'][k]['kind'] in set(att.values())}
    keep_proxy=lambda k:not any(d in k.lower() for d in DROP_PROXY) or template.get('proxy_items',{}).get(k,{}).get('kind') in extracted
    proxies={k:t for k,t in template.get('proxy_tris',{}).items() if keep_proxy(k)}
    weapon=[]
    cap=budget_scale(parts); log["lod0_scale"]=round(cap,3)  # always 1.0: the model is not simplified
    for resolution,ratio in LOD_RATIOS:
        ratio=ratio*cap
        obj=_lod_from_parts(context,f'{name}_LOD{resolution:g}',parts,mats,collection,ratio,proxies,resolution<3)
        protect_and_fit(context,obj)  # no decimation: over the limit it is an error
        props=[(k,v) for k,v in template['lods'][0].get('properties',[])] if resolution==1.0 else []
        _set_lod(obj,'RESOLUTION',resolution-1.0,props or ([('lodnoshadow','1')] if resolution==1.0 else [])); weapon.append(obj)
    body=np.vstack([d['verts'] for d in parts.values()]); lo=body.min(0); hi=body.max(0)
    geo_props=[tuple(x) for x in next((l['properties'] for l in template['lods'] if l['type']=='GEOMETRY'),[('autocenter','0')])]
    weapon.append(_box_lod(f'{name}_GEO',collection,lo,hi,'GEOMETRY',1.0e13,geo_props,mass=template_mass(template,4.0)))
    weapon.append(_box_lod(f'{name}_VIEW',collection,lo,hi,'VIEW_GEOMETRY',6.0e15))
    weapon.append(_box_lod(f'{name}_FIRE',collection,lo,hi,'FIRE_GEOMETRY',7.0e15,rvmat='dz\\data\\data\\penetration\\metalplate.rvmat'))
    # Memory: the template points (the weapon is aligned to it), the barrel from the model, aiming by the front sight height.
    # Proxies belong to a LOD with faces; binarize refuses them in Memory (vanilla has them there only from the editor)
    memory={k:v for k,v in template['memory'].items() if not k.lower().startswith('proxy:') and not any(d in k.lower() for d in DROP_PROXY)}
    usti=Q[Q[:,0]<Q[:,0].min()+0.02]; bore_y=float(np.median(usti[:,1])); bore_z=float(np.median(usti[:,2]))
    for key in ('usti hlavne','konec hlavne'):
        if key in memory:
            p=list(memory[key][0]); p[1]=bore_z; p[2]=bore_y; memory[key]=[p]
    if 'usti hlavne' in memory: memory['usti hlavne'][0][0]=float(Q[:,0].min())
    front=Q[(Q[:,0]<Q[:,0].min()+0.09)]; sight=float(front[:,2].max())
    if 'eye' in memory and template.get('front_sight_top') is not None:
        e=list(memory['eye'][0]); e[1]=e[1]+(sight-template['front_sight_top']); memory['eye']=[e]
    lo_p=(float(lo[0]),float(lo[2]),float(lo[1])); hi_p=(float(hi[0]),float(hi[2]),float(hi[1]))
    memory['boundingbox_min']=[list(lo_p)]; memory['boundingbox_max']=[list(hi_p)]
    weapon.append(_memory_lod(f'{name}_MEM',collection,memory))
    files={}
    os.makedirs(out_dir,exist_ok=True)
    path=os.path.join(out_dir,name+'.p3d'); host._export_p3d_objects(context.scene,weapon,path,'CUSTOM'); files['weapon']=path; collection['dmt_p3d']=path; context.scene['dmt_last_p3d_WEAPON']=path
    # magazine: its own model in the frame of the template proxy
    mag_tri=next((t for k,t in template.get('proxy_tris',{}).items() if 'magazine' in k.lower()),None)
    if mag and mag_tri:
        origin,R=_proxy_frame([_np_bl(p) for p in mag_tri])
        # the proxy frame is in P3D; the part goes to P3D, into the proxy frame and back to Blender axes
        P3=np.stack((mag['verts'][:,0],mag['verts'][:,2],mag['verts'][:,1]),axis=1)
        O3=np.array((origin[0],origin[2],origin[1])); R3=_p3d_frame(mag_tri)
        local=(P3-O3)@R3; local_bl=np.stack((local[:,0],local[:,2],local[:,1]),axis=1)
        mlods=[]
        for resolution,ratio in ((0.0,1.0),(1.0,0.45),(2.0,0.2),(3.0,0.1)):
            data={'verts':local_bl,'faces':mag['faces'],'uvs':mag['uvs'],'mat':mag['mat']}
            obj=_lod_from_parts(context,f'{name}_mag_LOD{resolution:g}',{'magazine':data},mats,collection,ratio/2.5,{},True)
            _set_lod(obj,'RESOLUTION',resolution,[('lodnoshadow','1')] if resolution==0 else []); mlods.append(obj)
        mlo=local_bl.min(0); mhi=local_bl.max(0)
        mlods.append(_box_lod(f'{name}_mag_GEO',collection,mlo,mhi,'GEOMETRY',1.0e13,[('autocenter','0')],mass=0.43))
        mlods.append(_box_lod(f'{name}_mag_VIEW',collection,mlo,mhi,'VIEW_GEOMETRY',6.0e15))
        mlods.append(_box_lod(f'{name}_mag_FIRE',collection,mlo,mhi,'FIRE_GEOMETRY',7.0e15,rvmat='dz\\data\\data\\penetration\\metalplate.rvmat'))
        c=(mlo+mhi)*0.5; r=(mhi-mlo)*0.5
        mlods.append(_memory_lod(f'{name}_mag_MEM',collection,{'boundingbox_min':[[mlo[0],mlo[2],mlo[1]]],'boundingbox_max':[[mhi[0],mhi[2],mhi[1]]],
                                                                'ce_center':[[c[0],c[2],c[1]]],'ce_radius':[[r[0],r[2],r[1]]],'invview':[[0.12,-0.038,0.22]]}))
        path=os.path.join(out_dir,name+'_mag.p3d'); host._export_p3d_objects(context.scene,mlods,path,'CUSTOM'); files['magazine']=path
    # attachments: each part its own model in the frame of the template proxy, the class inherits the vanilla item
    files['attachments']=[]
    for path,it in (template.get('proxy_items') or {}).items():
        kind=it['kind']; data=_split_mesh(me,Q,face_part,['att_'+kind]).get('att_'+kind)
        if not data or any(a['kind']==kind for a in files['attachments']): continue
        fname=f'{name}_{kind}'
        objs_a=_attachment_p3d(context,data,template['proxy_tris'][path],kind,mats,collection,fname)
        apath=os.path.join(out_dir,fname+'.p3d'); host._export_p3d_objects(context.scene,objs_a,apath,'CUSTOM')
        files['attachments'].append({'kind':kind,'class':fname,'vanilla':it['class'],'model':fname,'slots':it['slots'],'path':apath})
    # optic: a 2D eyepiece with a reticle (vanilla from the template or from the panel), otherwise you would aim into the opaque glass of the model
    from . import optic_sight as OS
    for a in files['attachments']:
        if a['kind']=='optic':
            a['sight']=OS.make_sight(a['vanilla'],sight_cfg,out_dir,a['class'],game_prefix,(sight_cfg or {}).get('tools',''))
            if a['sight']: log['sight']=(a['sight']['label'],a['sight']['zoom'])
    log['lods']=len(weapon); log['proxies']=sorted(proxies)
    bpy.data.meshes.remove(me)
    return files,template


ATT_MASS={'muzzle':0.35,'optic':0.45,'buttstock':0.4,'handguard':0.3,'light':0.15}


def template_mass(template,default):
    """Geometry mass (kg) for a weapon built on template: the mass of the vanilla Geometry LOD, else the config weight
    (binarized vanilla models often carry no Geometry mass), else default."""
    mass=template.get('mass')
    if mass:
        return float(mass)
    try: weight=float((template.get('config') or {}).get('weight') or 0)
    except (TypeError,ValueError): weight=0.0
    return weight/1000.0 if weight>0 else default


def _attachment_p3d(context,data,tri,kind,mats,collection,name):
    """An attachment as its own model in the frame of the template proxy (like the magazine): in game it sits exactly where it
    was on the downloaded weapon. Memory: the bounds, and by kind the muzzle (suppressor), eye and aim direction (optic) or
    the beam (flashlight)."""
    origin,_R=_proxy_frame([_np_bl(p) for p in tri])
    sw=lambda A:np.stack((A[:,0],A[:,2],A[:,1]),axis=1)
    P3=sw(np.asarray(data['verts'])); O3=np.array((origin[0],origin[2],origin[1])); R3=_p3d_frame(tri)
    to_local=lambda X:(np.atleast_2d(X)-O3)@R3
    local_bl=sw(to_local(P3))
    part='light_body' if kind=='light' else 'zbytek'  # flashlight: the vanilla hiddenSelections zbytek/reflector would replace the texture
    lods=[]
    for resolution,ratio in ((0.0,1.0),(1.0,0.45),(2.0,0.2),(3.0,0.1)):
        obj=_lod_from_parts(context,f'{name}_LOD{resolution:g}',{part:{'verts':local_bl,'faces':data['faces'],'uvs':data['uvs'],'mat':data['mat']}},
                            mats,collection,ratio/2.5,{},True)
        _set_lod(obj,'RESOLUTION',resolution,[('lodnoshadow','1')] if resolution==0 else []); lods.append(obj)
    lo=local_bl.min(0); hi=local_bl.max(0); thick=np.maximum(hi-lo,0.01); mid=(lo+hi)*0.5; lo=mid-thick*0.5; hi=mid+thick*0.5
    lods.append(_box_lod(f'{name}_GEO',collection,lo,hi,'GEOMETRY',1.0e13,[('autocenter','0')],mass=ATT_MASS.get(kind,0.3)))
    lods.append(_box_lod(f'{name}_VIEW',collection,lo,hi,'VIEW_GEOMETRY',6.0e15))
    lods.append(_box_lod(f'{name}_FIRE',collection,lo,hi,'FIRE_GEOMETRY',7.0e15,rvmat='dz\\data\\data\\penetration\\metalplate.rvmat'))
    c=(lo+hi)*0.5; r=(hi-lo)*0.5; p=lambda v:[float(v[0]),float(v[2]),float(v[1])]
    mem={'boundingbox_min':[p(lo)],'boundingbox_max':[p(hi)],'ce_center':[p(c)],'ce_radius':[p(r)],'invview':[p(c+np.array((0,-0.35,0)))]}
    # points in the weapon (P3D: x along the barrel, muzzle at -x, y up) -> into the proxy frame
    x=P3[:,0]; L=float(np.ptp(x)); front=P3[x<x.min()+max(0.01,0.12*L)]; rear=P3[x>x.max()-max(0.01,0.12*L)]
    def centre(S):
        if kind=='optic':  # without the mount: only the upper two thirds of the section (the lens)
            S=S[S[:,1]>=S[:,1].min()+0.35*np.ptp(S[:,1])]
        return np.array((S[:,0].mean(),(S[:,1].min()+S[:,1].max())*0.5,(S[:,2].min()+S[:,2].max())*0.5))
    if kind=='muzzle':
        f=centre(front); mem['usti hlavne']=[to_local(np.array((x.min(),f[1],f[2])))[0].tolist()]
    elif kind=='optic':
        f=centre(front); b=centre(rear); hy=(f[1]+b[1])*0.5; hz=(f[2]+b[2])*0.5  # optical axis horizontal, along the barrel
        top=float(P3[:,1].max())+0.004
        mem['eyescope']=[to_local(np.array((x.max()+0.25,hy,hz)))[0].tolist()]
        mem['cameradir']=[to_local(np.array((x.min(),hy,hz)))[0].tolist()]
        mem['eyeironsights']=[to_local(np.array((x.max()+0.07,top,hz)))[0].tolist()]
        mem['cameradirironsights']=[to_local(np.array((x.min()-0.16,top,hz)))[0].tolist()]
        # camera of the 2D eyepiece (optic_sight): in front of the front lens, so the opaque glass of the downloaded model does not block the view
        mem['eyescope2d']=[to_local(np.array((x.min()-0.012,hy,hz)))[0].tolist()]
        mem['cameradir2d']=[to_local(np.array((x.min()-0.4,hy,hz)))[0].tolist()]
    elif kind=='light':
        f=centre(front); mem['beamstart']=[to_local(np.array((x.min(),f[1],f[2])))[0].tolist()]
        mem['beamend']=[to_local(np.array((x.min()-0.04,f[1],f[2])))[0].tolist()]
    lods.append(_memory_lod(f'{name}_MEM',collection,mem))
    return lods


def _p3d_frame(tri):
    T=np.array(tri,float)
    for o in range(3):
        a,b=[i for i in range(3) if i!=o]; u=T[a]-T[o]; v=T[b]-T[o]
        if abs(u@v)<1e-4*np.linalg.norm(u)*np.linalg.norm(v)+1e-9:
            long_,short=(u,v) if np.linalg.norm(u)>=np.linalg.norm(v) else (v,u)
            Y=long_/np.linalg.norm(long_); Z=short/np.linalg.norm(short); X=np.cross(Y,Z)
            return np.stack((X,Y,Z),axis=1)
    raise RuntimeError('proxy triangle without a right angle')


def model_cfg(name,template,attachments=None):
    att_models=''.join(f'\tclass {a["model"]}: Default\n\t{{\n\t\tSections[] = {{"camo", "zbytek", "light_body"}};\n\t}};\n' for a in (attachments or []))
    bones=[s for s in ('magazine','trigger','bolt','firemode','mag_release','bullet','hammer','slide','pump','charging','selector','boltrelease','bolthandle','boltbody') if s in template['sections'] or s=='magazine']
    sections=sorted(set(bones)|{'camo','zbytek'})
    b=',\n\t\t\t'.join(f'"{x}", ""' for x in bones); s=',\n\t\t\t'.join(f'"{x}"' for x in sections)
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
\t}};
\tclass {name}_mag: Default
\t{{
\t\tSections[] = {{"camo","magazine"}};
\t}};
{att_models}}};
'''


ATT_LABEL={'muzzle':'suppressor','optic':'optic','buttstock':'stock','handguard':'handguard','light':'flashlight'}


def _attachment_classes(name,display,game_prefix,attachments):
    """Classes of the separated parts: they inherit the vanilla item (slot, behaviour, suppressor sound, optic zoom) with
    their own model. hiddenSelections empty: the vanilla camo would replace the model textures (the flashlight keeps its
    own, its model has no camo)."""
    from . import optic_sight as OS
    out=''
    # a flashlight only goes onto a handguard with a rail (vanilla UniversalLight: hasRailFunctionality); when the model has one, the rail is there
    rail=any(a['kind']=='light' for a in attachments or [])
    for a in attachments or []:
        keep_hidden=a['kind']=='light'
        out+=f'''\tclass {a["vanilla"]};
\tclass {a["class"]}: {a["vanilla"]}
\t{{
\t\tscope = 2;
\t\tdisplayName = "{display} - {ATT_LABEL.get(a["kind"],a["kind"])}";
\t\tdescriptionShort = "{ATT_LABEL.get(a["kind"],a["kind"]).capitalize()} of the {display}.";
\t\tmodel = "\\{game_prefix}\\{a["model"]}.p3d";
''' + ('' if keep_hidden else '\t\thiddenSelections[] = {};\n\t\thiddenSelectionsTextures[] = {};\n\t\thiddenSelectionsMaterials[] = {};\n') + \
              ('\t\thasRailFunctionality = 1;\n' if rail and a['kind']=='handguard' else '') + \
              (OS.optics_info_cpp(a['vanilla'],a['sight'],a['sight']['view']) if a.get('sight') else '') + '\t};\n'
    return out


def config_cpp(name,display,template,game_prefix,texture,rvmat,mag_class,attachments=None,slots=None,description=''):
    # one texture: camo as in vanilla; several textures: each face has its own in the model, and the inherited vanilla camo
    # (e.g. M4A1 m4_body_co + m4_body.rvmat) would replace them all - in game the weapon body would then vanish
    hidden=(f'\t\thiddenSelections[] = {{"camo"}};\n\t\thiddenSelectionsTextures[] = {{"{texture}"}};\n\t\thiddenSelectionsMaterials[] = {{"{rvmat}"}};\n') if texture else \
        '\t\thiddenSelections[] = {};\n\t\thiddenSelectionsTextures[] = {};\n\t\thiddenSelectionsMaterials[] = {};\n'
    parent=template['chain'][1] if len(template['chain'])>1 else template['class']
    base=template['class']; cfg=template['config']
    from . import rvmat_builder as RB
    damage=RB.damage_system(slots or [(texture,rvmat)],RB.vanilla_hitpoints(template.get('chain') or [base],100))
    extracted_slots={s.lower() for a in (attachments or []) for s in a['slots']}
    keep=[a for a in (cfg.get('attachments') or []) if not any(d in a.lower() for d in ('buttstock','handguard')) or a.lower() in extracted_slots]
    att_block=('class CfgVehicles\n{\n'+_attachment_classes(name,display,game_prefix,attachments)+'};\n') if attachments else ''
    # without its own magazine (pistols often have it only as a proxy) the weapon takes the vanilla magazines
    mags=([mag_class] if mag_class else [])+[m for m in (cfg.get('magazines') or []) if 'test' not in m.lower()]
    mag_parent=(cfg.get('magazines') or ['Mag_AKM_30Rnd'])[0]
    q=lambda xs:', '.join(f'"{x}"' for x in xs)
    mag_block=f'''class CfgMagazines
{{
\tclass {mag_parent};
\tclass {mag_class}: {mag_parent}
\t{{
\t\tscope = 2;
\t\tdisplayName = "{display} Magazine";
\t\tmodel = "\\{game_prefix}\\{name}_mag.p3d";
{hidden}\t}};
}};
''' if mag_class else ''
    return f'''class CfgPatches
{{
\tclass {name}
\t{{
		units[] = {{{q(a["class"] for a in (attachments or []))}}};
\t\tweapons[] = {{"{name}"}};
\t\trequiredVersion = 0.1;
		requiredAddons[] = {{"DZ_Data","DZ_Weapons_Firearms","DZ_Weapons_Magazines","DZ_Pistols","DZ_Weapons_Muzzles","DZ_Weapons_Optics","DZ_Weapons_Supports","DZ_Weapons_Lights"}};
\t}};
}};
class CfgWeapons
{{
\tclass {base};
\tclass {name}: {base}
\t{{
\t\tscope = 2;
\t\tdisplayName = "{display}";
\t\tdescriptionShort = "{description or display}";
\t\tmodel = "\\{game_prefix}\\{name}.p3d";
\t\tattachments[] = {{{q(keep)}}};
\t\tmagazines[] = {{{q(mags)}}};
{hidden}{damage}\t}};
}};
{mag_block}{att_block}'''


__all__=('gather','orient','classify','build_weapon','model_cfg','config_cpp')
