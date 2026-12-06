# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""Weapon template library: what a vanilla weapon has in its LODs, Memory, selections and config.

Source: the vanilla configs (P:\\DZ\\weapons, readable text) and the vanilla models (binarized, converted to MLOD by the
vanilla library). Only names, point positions and numbers are kept, plus sparse point samples of the visual LOD for the
shape match; no geometry. The result is the "weapons" part of the vanilla library (weapon_templates.json), built on the
user's machine by fit/vanilla_weapons.py. Nothing here touches bpy: the builders run in a background thread."""
import os
import re

from . import p3d as P3

# parents that decide how the game handles the weapon (holding, reloading, mechanics)
CATEGORIES=(
    ('BoltActionRifle_ExternalMagazine_Base','bolt_external'),('BoltActionRifle_InnerMagazine_Base','bolt_inner'),('Mosin9130_Base','bolt_inner'),
    ('DoubleBarrel_Base','double_barrel'),('Shotgun_Base','shotgun'),('Pistol_Base','pistol'),('NonlethalPistol','pistol_nonlethal'),
    ('Archery_Base','archery'),('Launcher_Base','launcher'),('RifleSingleShot_Base','single_shot'),('Rifle_Base','rifle'),
)
FIELDS=('weight','itemSize','magazines','chamberableFrom','chamberSize','modes','attachments','weaponStateAnim','simpleHiddenSelections','hiddenSelections',
        'hiddenSelectionsTextures','PPDOFProperties','ironsightsExcludingOptics','recoilModifier','swayModifier','repairableWithKits','repairCosts','inventorySlot',
        'shotAction','value','initSpeedMultiplier','DisplayName','descriptionShort','barrelArmor','animName','handheld','opticsInfo','cursorAim','discreteDistance','discreteDistanceInitIndex')

# Inventory slot words of the vanilla attachment items -> the kinds weapon_fit separates (ATT_WORDS)
SLOT_KINDS=(('muzzle','muzzle'),('optic','optic'),('buttstock','buttstock'),('handguard','handguard'),('flashlight','light'))


# ---------------------------------------------------------------- config
def _strip(text):
    text=re.sub(r'//[^\n]*','',text); text=re.sub(r'/\*.*?\*/','',text,flags=re.S)
    return re.sub(r'^\s*#.*$','',text,flags=re.M)


def _value(raw):
    raw=raw.strip()
    if raw.startswith('{'):
        inner=raw[1:-1]; items=[]; depth=0; cur=''; quote=False
        for ch in inner:
            if ch=='"': quote=not quote
            if not quote and ch=='{': depth+=1
            if not quote and ch=='}': depth-=1
            if ch==',' and depth==0 and not quote: items.append(cur); cur=''
            else: cur+=ch
        if cur.strip(): items.append(cur)
        return [_value(x) for x in items]
    if raw.startswith('"') and raw.endswith('"'): return raw[1:-1]
    try: return float(raw) if ('.' in raw or 'e' in raw.lower()) else int(raw)
    except ValueError: return raw


def parse_config(text):
    """Config classes: {name: {'parent':..., 'values':{...}, 'classes':{...}}}, nested ones included."""
    text=_strip(text); pos=0; n=len(text)
    def body(end_at_brace):
        nonlocal pos
        values={}; classes={}
        while pos<n:
            m=re.compile(r'\s*').match(text,pos); pos=m.end()
            if pos>=n: break
            if text[pos]=='}':
                pos+=1; m=re.compile(r'\s*;?').match(text,pos); pos=m.end(); return values,classes
            m=re.compile(r'class\s+(\w+)\s*(?::\s*(\w+))?\s*(\{|;)').match(text,pos)
            if m:
                pos=m.end()
                if m.group(3)=='{':
                    v,c=body(True); classes[m.group(1)]={'parent':m.group(2),'values':v,'classes':c}
                else: classes.setdefault(m.group(1),{'parent':m.group(2),'values':{},'classes':{},'external':True})
                continue
            m=re.compile(r'(\w+)(\[\])?\s*(\+?=)\s*').match(text,pos)
            if m:
                pos=m.end(); start=pos; depth=0; quote=False
                while pos<n:
                    ch=text[pos]
                    if ch=='"': quote=not quote
                    elif not quote and ch=='{': depth+=1
                    elif not quote and ch=='}':
                        if depth==0: break
                        depth-=1
                    elif not quote and ch==';' and depth==0: break
                    pos+=1
                values[m.group(1)]=_value(text[start:pos]); pos+=1 if pos<n and text[pos]==';' else 0
                continue
            pos+=1
        return values,classes
    _v,classes=body(False)
    return classes


def _read_text(path):
    with open(path,encoding='utf-8',errors='replace') as handle:
        return handle.read()


def config_files(folder):
    """Every config.cpp below folder."""
    out=[]
    for root,_dirs,files in os.walk(folder):
        for name in files:
            if name.lower()=='config.cpp': out.append(os.path.join(root,name))
    return sorted(out)


def load_section(folder,section,subfolder=None,parsed=None):
    """All classes of one config section (cfgWeapons, cfgVehicles) from every config.cpp below folder, with the file
    they come from. parsed: {path: parse_config result} cache shared between calls."""
    out={}
    root=os.path.join(folder,subfolder) if subfolder else folder
    for path in config_files(root):
        if parsed is not None and path in parsed: classes=parsed[path]
        else:
            try: classes=parse_config(_read_text(path))
            except Exception: classes={}
            if parsed is not None: parsed[path]=classes
        # the config language ignores case: cfgWeapons and CfgWeapons
        block=next((v for k,v in classes.items() if k.lower()==section.lower()),{})
        for cls,data in block.get('classes',{}).items():
            if data.get('external') and cls in out: continue
            data=dict(data); data['file']=path; out[cls]=data
    return out


def load_configs(weapons_dir,parsed=None):
    """Every CfgWeapons class of every config.cpp below the folder, with the path of its file."""
    return load_section(weapons_dir,'CfgWeapons',parsed=parsed)


_CANON={k.lower():k for k in ('model','scope')+FIELDS}


def _canon(key):
    return _CANON.get(key.lower(),key)


def resolve(configs,name,depth=0):
    """Values of a class with the inherited ones, and the chain of parents."""
    data=configs.get(name)
    if not data or depth>30: return {},[]
    values,chain=resolve(configs,data.get('parent'),depth+1) if data.get('parent') else ({},[])
    merged=dict(values)
    for key,value in data.get('values',{}).items(): merged[_canon(key)]=value
    return merged,[name]+chain


def merge_tree(base,node,siblings=None):
    """A config class with everything inherited, nested classes included (class Front: Front = the parent's class of the
    same name, class damper_2_1: damper_1_1 = a sibling)."""
    out={'values':dict((base or {}).get('values',{})),'classes':{k:v for k,v in (base or {}).get('classes',{}).items()}}
    out['values'].update(node.get('values',{}))
    for name,child in node.get('classes',{}).items():
        if child.get('external'):
            continue
        parent=child.get('parent')
        if parent==name: b=(base or {}).get('classes',{}).get(name)
        elif parent: b=out['classes'].get(parent)
        else: b=None  # a nested class declared without a parent replaces the inherited one
        out['classes'][name]=merge_tree(b,child,out['classes'])
    return out


def resolve_tree(classes,name,depth=0):
    """Full inherited tree {'values', 'classes'} of a class (nested classes resolved too)."""
    node=classes.get(name)
    if not node or depth>30: return {'values':{},'classes':{}}
    base=resolve_tree(classes,node['parent'],depth+1) if node.get('parent') else None
    return merge_tree(base,node,classes)


def scope_of(value):
    """scope as a number (scope = public / protected / private are the macro names of 2 / 1 / 0)."""
    if isinstance(value,(int,float)): return int(value)
    return {'public':2,'protected':1,'private':0}.get(str(value or '').strip().lower(),0)


def category(chain):
    for base,kind in CATEGORIES:
        if base in chain: return kind
    return 'other'


def norm_model(path):
    """Game path of a model for comparing: lower case, backslashes, no leading backslash, no .p3d, no proxy suffix."""
    path=str(path or '').strip().replace('/','\\').lower()
    if path.startswith('proxy:'): path=path[6:]
    path=re.sub(r'\.\d+$','',path)
    if path.endswith('.p3d'): path=path[:-4]
    return path.lstrip('\\')


# ---------------------------------------------------------------- model
def _model(source):
    return source if isinstance(source,P3.P3D) else P3.read_p3d(source)


def _points(lod,sel):
    return [list(round(c,4) for c in lod.points[i]) for i,b in enumerate(sel.point_weights) if b]


def model_layout(source):
    """LODs, Memory points, selections and proxies of one weapon (an MLOD path or a fit.p3d.P3D)."""
    m=_model(source); lods=[]; memory={}; sections=set(); proxies={}; bbox=None
    for lod in m.lods:
        kind=P3.lod_type(lod.resolution); lods.append({'type':kind,'resolution':float(lod.resolution),'points':len(lod.points),'faces':len(lod.faces),'properties':lod.properties,
                                                   'selections':sorted(s.name for s in lod.selections if not s.name.lower().startswith('proxy:'))})
        if kind=='MEMORY':
            for s in lod.selections: memory[s.name]=_points(lod,s)
        elif kind=='RESOLUTION':
            for s in lod.selections:
                if s.name.lower().startswith('proxy:'): proxies.setdefault(re.sub(r'\.\d+$','',s.name[6:]),0); proxies[re.sub(r'\.\d+$','',s.name[6:])]+=1
                else: sections.add(s.name)
            if bbox is None and lod.points:
                xs=[p[0] for p in lod.points]; ys=[p[1] for p in lod.points]; zs=[p[2] for p in lod.points]
                bbox=[[round(min(xs),4),round(min(ys),4),round(min(zs),4)],[round(max(xs),4),round(max(ys),4),round(max(zs),4)]]
    out={'lods':lods,'memory':memory,'sections':sorted(sections),'proxies':sorted(proxies),'bbox_lod0':bbox}
    # LOD 0: where each part lies (by faces, part selections have no points of their own) and the proxy triangles; P3D coordinates (x, y up, z)
    first=next((l for l in m.lods if P3.lod_type(l.resolution)=='RESOLUTION'),None); regions={}; tris={}
    if first is not None:
        for s in first.selections:
            faces=[first.faces[i] for i,b in enumerate(s.face_selected) if b]
            if not faces: continue
            if s.name.lower().startswith('proxy:'):
                tris[s.name[6:]]=[list(round(c,4) for c in first.points[v]) for v in faces[0].vertices[:3]]
            else:
                pts=[first.points[v] for f in faces for v in f.vertices]
                regions[s.name]={'min':[round(min(p[i] for p in pts),4) for i in range(3)],'max':[round(max(p[i] for p in pts),4) for i in range(3)],'faces':len(faces)}
    geometry=next((l for l in m.lods if P3.lod_type(l.resolution)=='GEOMETRY'),None)
    usti=memory.get('usti hlavne')
    if first is not None and usti:
        near=[p for p in first.points if p[0]<usti[0][0]+0.09]
        if near: out['front_sight_top']=round(max(p[1] for p in near),4)
    out['regions']=regions; out['proxy_tris']=tris; out['mass']=round(sum(geometry.mass),3) if geometry is not None and geometry.mass else None
    muzzle=memory.get('usti hlavne'); breech=memory.get('konec hlavne')
    if muzzle and breech:
        a=muzzle[0]; b=breech[0]; out['barrel_length']=round(sum((a[i]-b[i])**2 for i in range(3))**0.5,4)
    return out


def _frame(tri):
    import numpy as np
    T=np.array(tri,float)
    for o in range(3):
        a,b=[i for i in range(3) if i!=o]; u=T[a]-T[o]; v=T[b]-T[o]
        if abs(u@v)<1e-4*np.linalg.norm(u)*np.linalg.norm(v)+1e-9:
            long_,short=(u,v) if np.linalg.norm(u)>=np.linalg.norm(v) else (v,u)
            Y=long_/np.linalg.norm(long_); Z=short/np.linalg.norm(short)
            return T[o],np.stack((np.cross(Y,Z),Y,Z),axis=1)
    return None,None


def _magazine_seat(entry,read_model):
    """Where the vanilla magazine sits in the weapon: its top edge and extent. The new weapon is aligned by them (the
    magazine well decides how it is held, not the muzzle). read_model(game path) -> fit.p3d.P3D or None."""
    import numpy as np
    for path,tri in entry.get('proxy_tris',{}).items():
        if 'magazine' not in path.lower(): continue
        origin,R=_frame(tri)
        if origin is None: continue
        try:
            model=read_model(re.sub(r'\.\d+$','',path)+'.p3d')
            pts=np.array(model.lods[0].points) if model is not None and model.lods else None
        except Exception: pts=None
        if pts is None or not len(pts): continue
        placed=pts@R.T+origin; top=placed[placed[:,1]>placed[:,1].max()-0.02]
        entry['magazine_seat']={'proxy':path,'top_centre':[round(float(x),4) for x in top.mean(0)],'min':[round(float(x),4) for x in placed.min(0)],'max':[round(float(x),4) for x in placed.max(0)]}
        return


def surface_samples(source,count=700):
    """Points spread over the faces of LOD 0 by area, without proxy triangles (P3D coordinates). weapon_fit tells by them
    where the muzzle and the bottom of a downloaded weapon are (shape match)."""
    import numpy as np
    m=_model(source); lod=next((l for l in m.lods if P3.lod_type(l.resolution)=='RESOLUTION'),None)
    if lod is None or not lod.faces: return []
    proxy=np.zeros(len(lod.faces),bool)
    for s in lod.selections:
        if s.name.lower().startswith('proxy:'):
            proxy|=np.frombuffer((s.face_selected+b'\0'*len(lod.faces))[:len(lod.faces)],np.uint8)>0
    P=np.array(lod.points,float); tris=[]
    # lone triangles are proxies even without a "proxy:" selection (AK101 has two over 2 m); by area they would take almost every sample
    parent=list(range(len(P)))
    def find(a):
        while parent[a]!=a: parent[a]=parent[parent[a]]; a=parent[a]
        return a
    for f in lod.faces:
        v=list(f.vertices)
        for b in v[1:]:
            ra,rb=find(v[0]),find(b)
            if ra!=rb: parent[ra]=rb
    comp=np.array([find(i) for i in range(len(P))]); size=np.bincount(comp,minlength=len(P))
    for i,f in enumerate(lod.faces):
        if size[comp[f.vertices[0]]]<=3: proxy[i]=True
    for i,f in enumerate(lod.faces):
        if proxy[i]: continue
        v=list(f.vertices)
        for k in range(1,len(v)-1): tris.append((v[0],v[k],v[k+1]))
    if not tris: return []
    T=P[np.array(tris)]; area=0.5*np.linalg.norm(np.cross(T[:,1]-T[:,0],T[:,2]-T[:,0]),axis=1)
    if area.sum()<=0: return []
    rng=np.random.default_rng(7); pick=rng.choice(len(T),size=count,p=area/area.sum())
    r1=np.sqrt(rng.random(count)); r2=rng.random(count)
    pts=T[pick,0]*(1-r1)[:,None]+T[pick,1]*(r1*(1-r2))[:,None]+T[pick,2]*(r1*r2)[:,None]
    return [[round(float(c),4) for c in p] for p in pts]


def _as_list(value):
    if value is None: return []
    return [str(x) for x in value] if isinstance(value,list) else [str(value)]


def slot_kind(slots):
    """Attachment kind of an item by its inventory slots (weaponMuzzleAK -> muzzle, pistolOptics -> optic...), or None."""
    for slot in slots:
        low=slot.lower()
        for word,kind in SLOT_KINDS:
            if word in low: return kind
    return None


def attachment_index(vehicles):
    """{model: [(name, slots, defines model itself)]} of every vanilla attachment item (CfgVehicles with scope 2, an
    inventory slot of a weapon attachment kind)."""
    index={}
    for name,data in vehicles.items():
        values,_chain=resolve(vehicles,name)
        model=values.get('model')
        if not isinstance(model,str) or scope_of(values.get('scope',0))<2: continue
        slots=_as_list(values.get('inventorySlot'))
        if not slot_kind(slots): continue
        own=any(k.lower()=='model' for k in data.get('values',{}))
        index.setdefault(norm_model(model),[]).append((name,slots,own))
    return index


# Words the file name of an attachment proxy must have to be separated as that kind: a compensator or an improvised
# (bottle) suppressor is not something a downloaded weapon brings as an item
KIND_FILE_WORDS={'muzzle':('suppressor','silencer'),'optic':('optic','scope'),'buttstock':('buttstock','stock'),'handguard':('handguard',),'light':('light',)}


def proxy_items(entry,index):
    """The proxies of LOD 0 that are vanilla attachment items (P:\\DZ\\weapons\\attachments): {proxy: {kind, class, slots}}.
    weapon_fit separates the matching parts of a downloaded weapon into such items. Parts built into the weapon (Groza
    receiver and barrel, the AUG and SSG82 scopes) and the improvised suppressor are not separable."""
    wanted={str(a).lower() for a in _as_list((entry.get('config') or {}).get('attachments'))}
    out={}
    for path in entry.get('proxy_tris',{}):
        model=norm_model(path)
        if 'magazine' in model or not model.startswith('dz\\weapons\\attachments\\'): continue
        rows=index.get(model)
        if not rows: continue
        stem=model.rsplit('\\',1)[-1]
        rows=[r for r in rows if not any('impro' in s.lower() for s in r[1])]
        rows=[r for r in rows if 'bottle' not in stem and any(w in stem for w in KIND_FILE_WORDS.get(slot_kind(r[1]),()))]
        if not rows: continue
        # the class closest to the file name (handguard_ak_wood -> AK_WoodHndgrd), fitting a weapon slot, defining the
        # model itself, with the shortest name (AK_WoodBttstck before AK_WoodBttstck_Black)
        tokens=[t for t in re.split(r'[^a-z0-9]+',stem) if len(t)>=3]
        def rank(row):
            name,slots,own=row
            return (-sum(1 for t in tokens if t in name.lower()),not any(s.lower() in wanted for s in slots),not own,len(name),name)
        name,slots,_own=sorted(rows,key=rank)[0]
        out[path]={'kind':slot_kind(slots),'class':name,'slots':slots}
    return out


class ModelReader():
    """Reads vanilla models by game path through the library context, once each; finds a proxy model by its file name
    when its folder moved (\\dz\\trunk\\...)."""

    def __init__(self,ctx,log=print):
        self.ctx=ctx; self.log=log; self.cache={}; self._names=None

    def _by_name(self,game_path):
        if self._names is None:
            self._names={}
            weapons=self.ctx.resolve('DZ\\weapons')
            for root,_dirs,files in os.walk(weapons or ''):
                for name in files:
                    if name.lower().endswith('.p3d'): self._names.setdefault(name.lower(),os.path.join(root,name))
        return self._names.get(os.path.basename(game_path.replace('\\','/')).lower(),'')

    def real(self,game_path):
        path=game_path if game_path.lower().endswith('.p3d') else game_path+'.p3d'
        return self.ctx.resolve(path) or ''

    def __call__(self,game_path,by_name=True):
        real=self.real(game_path) or (self._by_name(game_path if game_path.lower().endswith('.p3d') else game_path+'.p3d') if by_name else '')
        if not real: return None
        if real not in self.cache:
            try: self.cache[real]=self.ctx.read_p3d(real)
            except Exception as error:
                self.log('cannot read %s: %s'%(game_path,error)); self.cache[real]=None
        return self.cache[real]


def build_library(ctx,log=print,parsed=None):
    """A template for every vanilla firearm that has a model of its own and can be found in the game (scope 2).
    Returns {class: entry}."""
    weapons_dir=ctx.resolve('DZ\\weapons')
    if not weapons_dir: raise FileNotFoundError('P:\\DZ\\weapons not found: unpack the game data first')
    parsed={} if parsed is None else parsed
    configs=load_configs(weapons_dir,parsed); library={}; cache={}
    index=attachment_index(load_section(weapons_dir,'CfgVehicles',parsed=parsed))
    read=ModelReader(ctx,log)
    for name,data in sorted(configs.items()):
        values,chain=resolve(configs,name)
        model=values.get('model')
        if not isinstance(model,str) or not model.lower().endswith('.p3d') or scope_of(values.get('scope',0))<2: continue
        if data.get('values',{}).get('model') is None and any(library.get(c,{}).get('model')==model for c in chain[1:]): continue
        real=read.real(model)
        if not real: log(f'no model: {name} {model}'); continue
        if real not in cache:
            try:
                p3d=read(model,by_name=False)
                if p3d is None: raise RuntimeError('unreadable')
                cache[real]=model_layout(p3d); cache[real]['cloud']=_melee_cloud(p3d); cache[real]['surface']=surface_samples(p3d)
            except Exception as error: log(f'error {model}: {error}'); cache[real]=None
        if not cache[real]: continue
        entry={'class':name,'chain':chain,'category':category(chain),'model':model,'config_file':os.path.relpath(data['file'],weapons_dir),
               'config':{k:values[k] for k in FIELDS if k in values}}
        entry.update(cache[real]); _magazine_seat(entry,read)
        items=proxy_items(entry,index)
        if items: entry['proxy_items']=items
        library[name]=entry
    return library


def load_library(path=None):
    """The weapon templates {class: entry} (firearms and melee). Without path: the vanilla library, which tells the user
    to build it when it is missing."""
    if path:
        import json
        with open(path,encoding='utf-8') as handle: return json.load(handle)
    from . import library
    return library.load_json('weapon_templates.json',key='weapons')


__all__=('build_library','build_melee_library','load_library','parse_config','load_configs','load_section','model_layout','category','resolve','resolve_tree')


# ---------------------------------------------------------------- melee weapons
MELEE_FIELDS=('weight','itemSize','inventorySlot','animClass','rotationFlags','canSkinBodies','RestrainUnlockType','itemInfo','openItemSpillRange','isMeleeWeapon',
              'suicideAnim','soundImpactType','repairableWithKits','repairCosts','lootTag','lootCategory','hiddenSelections','hiddenSelectionsTextures','debug_ItemCategory')


def _melee_cloud(source,count=400):
    """Sparse point cloud of LOD 0 for recognising the orientation (P3D coordinates)."""
    m=_model(source); pts=m.lods[0].points; step=max(len(pts)//count,1)
    return [[round(c,4) for c in p] for p in pts[::step]]


def build_melee_library(ctx,library,log=print,parsed=None):
    """Knives, axes, bats and other melee weapons from CfgVehicles of P:\\DZ\\weapons\\melee, added to library.
    Returns how many were added."""
    weapons_dir=ctx.resolve('DZ\\weapons')
    melee_dir=ctx.resolve('DZ\\weapons\\melee')
    if not melee_dir: raise FileNotFoundError('P:\\DZ\\weapons\\melee not found')
    classes=load_section(weapons_dir,'CfgVehicles',subfolder=os.path.relpath(melee_dir,weapons_dir),parsed=parsed)
    read=ModelReader(ctx,log); cache={}; added=0
    for name,data in sorted(classes.items()):
        values,chain=resolve(classes,name)
        model=values.get('model')
        if not isinstance(model,str) or scope_of(values.get('scope',0))<2: continue
        real=read.real(model)
        if not real: log(f'no model: {name} {model}'); continue
        if real not in cache:
            try:
                p3d=read(model,by_name=False)
                if p3d is None: raise RuntimeError('unreadable')
                layout=model_layout(p3d); layout['cloud']=_melee_cloud(p3d); layout['surface']=surface_samples(p3d); cache[real]=layout
            except Exception as error: log(f'error {model}: {error}'); cache[real]=None
        if not cache[real]: continue
        kind=os.path.basename(os.path.dirname(data['file'])).lower()
        entry={'class':name,'chain':chain,'category':'melee_'+kind,'model':model,'config_file':os.path.relpath(data['file'],weapons_dir),
               'config':{k:values[k] for k in MELEE_FIELDS if k in values},'melee_modes':data.get('classes',{}).get('MeleeModes',{}).get('classes',{})}
        modes=entry['melee_modes'] or next((classes[c].get('classes',{}).get('MeleeModes',{}).get('classes',{}) for c in chain[1:] if c in classes),{})
        entry['melee_modes']={k:v.get('values',{}) for k,v in modes.items()}
        entry.update(cache[real]); library[name]=entry; added+=1
    return added
