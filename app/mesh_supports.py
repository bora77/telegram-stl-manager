"""Conservative support hints. Absence of a raft never proves unsupported."""
from array import array
from collections import deque
import math
import mmap
from pathlib import Path,PurePosixPath
import re
import struct
import time

VERSION=1
TRI=struct.Struct('<12fH')
Z=struct.Struct('<20xf8xf8xf2x')

def named_support(name):
    parts=PurePosixPath(str(name).replace('\\','/')).parts
    for index,part in enumerate(reversed(parts)):
        value=re.sub(r'([a-z])([A-Z])',r'\1 \2',part)
        value=re.sub(r'[^a-z0-9]+',' ',value.lower())
        negative=r'\b(?:unsupported|un supported|non supported|no supports?|without supports?|not supported|supportless|original stls?)\b'
        unsupported=bool(re.search(negative,value))
        supported=bool(re.search(r'\b(?:presupported|pre supported|supported|supports?)\b',re.sub(negative,'',value)))
        if unsupported or supported:
            state='unknown' if unsupported and supported else 'unsupported' if unsupported else 'supported'
            return {'state':state,'method':'filename' if index==0 else 'folder','reason':('Conflicting support labels in ' if state=='unknown' else 'Explicit support label in ')+part}
    return None

class InspectionLimit(ValueError):pass

def detect_raft(path,stopped=lambda:False,budget_seconds=2.0):
    started=time.monotonic()
    def check():
        if stopped():raise InspectionLimit('Support inspection stopped.')
        if time.monotonic()-started>budget_seconds:raise InspectionLimit('Raft inspection time limit reached.')
    def unknown(reason):return {'state':'unknown','method':'raft','reason':reason,'seconds':round(time.monotonic()-started,3)}
    try:
        path=Path(path)
        if path.suffix.lower()=='.obj':
            points=array('d');faces=array('I')
            with path.open(encoding='utf-8-sig') as source:
                for number,line in enumerate(source):
                    if number%4096==0:check()
                    parts=line.split('#',1)[0].split()
                    if not parts:continue
                    if parts[0]=='v':points.extend(float(v) for v in parts[1:4])
                    elif parts[0]=='f':
                        if len(parts)!=4:return unknown('OBJ is not a triangle mesh.')
                        for token in parts[1:]:
                            i=int(token.split('/')[0]);faces.append(i-1 if i>0 else len(points)//3+i)
            count=len(faces)//3
            def triangle(i):return tuple(tuple(points[j*3:j*3+3]) for j in faces[i*3:i*3+3])
            def zs():
                for i in range(count):yield tuple(points[faces[i*3+j]*3+2] for j in range(3))
            return _raft(count,triangle,zs,check,unknown,started)
        with path.open('rb') as source:
            header=source.read(84)
            if len(header)!=84:return unknown('No binary triangle mesh available for raft inspection.')
            count=struct.unpack('<I',header[80:])[0]
            if not count or path.stat().st_size!=84+count*50:return unknown('No binary triangle mesh available for raft inspection.')
            with mmap.mmap(source.fileno(),0,access=mmap.ACCESS_READ) as data:
                def triangle(i):
                    v=TRI.unpack_from(data,84+i*50)
                    return (v[3:6],v[6:9],v[9:12])
                def zs():
                    for i in range(count):yield Z.unpack_from(data,84+i*50)
                return _raft(count,triangle,zs,check,unknown,started)
    except (InspectionLimit,OSError,ValueError,IndexError,OverflowError,struct.error) as error:return unknown(str(error))

def _raft(count,triangle,zs,check,unknown,started):
    if not count:return unknown('Empty mesh.')
    lo=[math.inf]*3;hi=[-math.inf]*3
    for i in range(0,count,max(1,count//20000)):
        if i%1024==0:check()
        for vertex in triangle(i):
            if len(vertex)!=3 or not all(math.isfinite(v) for v in vertex):return unknown('Invalid mesh coordinates.')
            for axis,v in enumerate(vertex):lo[axis]=min(lo[axis],v);hi[axis]=max(hi[axis],v)
    height=hi[2]-lo[2];tol=max(height*1e-5,1e-9)
    if height<=tol:return unknown('Mesh is flat; no support structure can be inferred.')
    bottom=math.inf;top=-math.inf;flat_z=math.inf;area=0;bx=[math.inf,math.inf,-math.inf,-math.inf]
    for i,z in enumerate(zs()):
        if i%4096==0:check()
        low=min(z);high=max(z);bottom=min(bottom,low);top=max(top,high)
        if high-low>tol or low>flat_z+tol:continue
        points=triangle(i)
        if low<flat_z-tol:flat_z=low;area=0;bx=[math.inf,math.inf,-math.inf,-math.inf]
        a,b,c=points;area+=abs((b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0]))*.5
        for p in points:bx=[min(bx[0],p[0]),min(bx[1],p[1]),max(bx[2],p[0]),max(bx[3],p[1])]
    width=bx[2]-bx[0];depth=bx[3]-bx[1]
    if abs(flat_z-bottom)>tol*2 or width<=tol or depth<=tol or area<width*depth*.3:return unknown('No broad flat base at the bottom of the mesh.')
    if width<(hi[0]-lo[0])*.45 or depth<(hi[1]-lo[1])*.45:return unknown('Bottom plane is too small to identify a raft.')
    grid=128;levels=[bottom+(top-bottom)*f for f in (.03,.06,.10,.15)];occupied=[set() for _ in levels]
    for i,z in enumerate(zs()):
        if i%4096==0:check()
        low=min(z);high=max(z)
        if high==low:continue
        for n,level in enumerate(levels):
            if not low<=level<high:continue
            points=triangle(i);cross=[]
            for a,b in zip(points,(points[1],points[2],points[0])):
                if (a[2]<=level<b[2]) or (b[2]<=level<a[2]):
                    t=(level-a[2])/(b[2]-a[2]);cross.append(((a[0]+t*(b[0]-a[0])-bx[0])/width*(grid-1),(a[1]+t*(b[1]-a[1])-bx[1])/depth*(grid-1)))
            if len(cross)!=2:continue
            a,b=cross;steps=max(1,math.ceil(max(abs(a[0]-b[0]),abs(a[1]-b[1]))))
            if steps>grid*4:continue
            for step in range(steps+1):
                x=round(a[0]+(b[0]-a[0])*step/steps);y=round(a[1]+(b[1]-a[1])*step/steps)
                if 0<=x<grid and 0<=y<grid:occupied[n].add((x,y))
    counts=[]
    for cells in occupied:
        check();remaining=set(cells);narrow=[]
        while remaining:
            start=remaining.pop();queue=deque([start]);component=[start]
            while queue:
                x,y=queue.popleft()
                for dx,dy in ((-1,-1),(-1,0),(-1,1),(0,-1),(0,1),(1,-1),(1,0),(1,1)):
                    p=(x+dx,y+dy)
                    if p in remaining:remaining.remove(p);queue.append(p);component.append(p)
            xx=[p[0] for p in component];yy=[p[1] for p in component]
            if max(xx)-min(xx)<=grid*.08 and max(yy)-min(yy)<=grid*.08:narrow.append(((min(xx)+max(xx))/2,(min(yy)+max(yy))/2))
        spread=bool(narrow) and max(p[0] for p in narrow)-min(p[0] for p in narrow)>=grid*.25 and max(p[1] for p in narrow)-min(p[1] for p in narrow)>=grid*.25
        counts.append(len(narrow) if spread else 0)
    if sum(c>=4 for c in counts)>=2:
        return {'state':'supported','method':'raft','reason':'Likely raft: broad flat bottom plus multiple separated narrow columns at several heights.',
                'columns_by_height':counts,'seconds':round(time.monotonic()-started,3)}
    return unknown('No clear raft-and-pillars pattern; absence of a raft does not prove unsupported.')

def support_hint(name,path,stopped=lambda:False):
    named=named_support(name)
    return named if named is not None else detect_raft(path,stopped)
