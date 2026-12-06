# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""Reader for DayZ AnimSet5 / AnimSet6 ``.anm`` clips.

Follows the parser of the SA Anim Editor; returns only what is needed to build a Blender action, without bpy.
DZOB's own .anm importer (io/import_anm.py, dzob.import_anm) is the full one; this small reader stays for the
fit modules ported from DMT that read a clip as plain data.
"""
from __future__ import annotations
import struct

ANIMSET5=3842772606135127617
ANIMSET6=3914830200173055553
SCALE=1.52590219e-05
SIG_DATA=1096040772


class Reader:
    def __init__(self,data): self.data=data; self.pos=0
    def take(self,n):
        if self.pos+n>len(self.data): raise ValueError('The ANM file is truncated')
        out=self.data[self.pos:self.pos+n];self.pos+=n;return out
    def u8(self): return self.take(1)[0]
    def u16(self): return struct.unpack('<H',self.take(2))[0]
    def i16(self): return struct.unpack('<h',self.take(2))[0]
    def u32(self): return struct.unpack('<I',self.take(4))[0]
    def i32(self): return struct.unpack('<i',self.take(4))[0]
    def be32(self): return struct.unpack('>I',self.take(4))[0]
    def u64(self): return struct.unpack('<Q',self.take(8))[0]
    def f32(self): return struct.unpack('<f',self.take(4))[0]
    def text(self,n): return self.take(n).split(b'\0',1)[0].decode('ascii','replace').strip()


def _open(path):
    try:
        from ..utilities.generic import open_long
        return open_long(path,'rb')
    except ImportError:  # loaded outside the add-on (tests)
        return open(path,'rb')


def read_anm(path):
    """{'fps', 'frames', 'tracks': {bone: {'positions', 'rotations', 'scales', 'additive'}}} of an .anm file."""
    with _open(path) as stream: r=Reader(stream.read())
    r.u32();r.be32();magic=r.u64()
    if magic not in (ANIMSET5,ANIMSET6): raise ValueError('Not a DayZ AnimSet5/AnimSet6 .anm file')
    v6=magic==ANIMSET6; r.be32();r.u32();r.be32();fps=max(1,r.i32());r.u32();table_size=r.be32(); metas=[]
    if not v6:
        for _ in range(table_size//56):
            name=r.text(32); pb=r.f32();pm=r.f32()*SCALE;rb=r.f32();rm=r.f32()*SCALE;frames=r.i16();tc=r.i16();rc=r.i16();flags=r.i16()
            metas.append((name,pb,pm,rb,rm,0,0,frames,tc,rc,0,flags>0))
    else:
        table=Reader(r.take(table_size))
        while table.pos<len(table.data):
            pb=table.f32();pm=table.f32()*SCALE;rb=table.f32();rm=table.f32()*SCALE;sb=table.f32();sm=table.f32()*SCALE
            frames=table.i16();tc=table.i16();rc=table.i16();sc=table.i16();flags=table.u8();name=table.text(table.u8())
            metas.append((name,pb,pm,rb,rm,sb,sm,frames,tc,rc,sc,flags>0))
    if r.u32()!=SIG_DATA: raise ValueError('The ANM file has no DATA section')
    data_length=r.be32(); end=r.pos+data_length; tracks={};max_frame=0
    for name,pb,pm,rb,rm,sb,sm,frames,tc,rc,sc,additive in metas:
        tframes=[r.u16() for _ in range(max(0,tc))]; positions={}
        for f in tframes: positions[f]=tuple(r.u16()*pm+pb for _ in range(3));max_frame=max(max_frame,f)
        sframes=[r.u16() for _ in range(max(0,sc))]; scales={}
        for f in sframes: scales[f]=tuple(r.u16()*sm+sb for _ in range(3));max_frame=max(max_frame,f)
        rframes=[r.u16() for _ in range(max(0,rc))]; rotations={}
        for f in rframes:
            q=tuple(r.u16()*rm+rb for _ in range(4)); length=sum(x*x for x in q)**.5; rotations[f]=tuple(x/length for x in q) if length>1e-8 else (0,0,0,1);max_frame=max(max_frame,f)
        tracks[name]={'positions':positions,'rotations':rotations,'scales':scales,'additive':additive};max_frame=max(max_frame,max(0,frames-1))
    if r.pos>end: raise ValueError('The DATA section of the ANM file is damaged')
    return {'fps':fps,'frames':max_frame+1,'tracks':tracks}


__all__=('read_anm',)
