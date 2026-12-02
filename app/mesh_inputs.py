"""Conservative OBJ / mesh-only 3MF inputs for the bundled Draco codec."""
import math
from pathlib import Path,PurePosixPath
import struct
import xml.etree.ElementTree as ET
import zipfile

CORE='http://schemas.microsoft.com/3dmanufacturing/core/2015/02'
MAX_XML=64*1024*1024
IDENTITY=(1,0,0,0,1,0,0,0,1,0,0,0)

def coordinates(values,preserve):
    result=[]
    for text in values:
        value=float(text)
        if not math.isfinite(value):raise ValueError('Non-finite mesh coordinate; original retained.')
        try:single=struct.unpack('<f',struct.pack('<f',value))[0]
        except OverflowError:raise ValueError('Coordinate exceeds Draco float32 range; original retained.') from None
        if preserve and single!=value:raise ValueError('Coordinates require more than float32 precision; original retained in Preserve geometry mode.')
        result.append(single)
    return result

def validate_obj(path,members,entries,preserve,stopped):
    vertices=faces=0;libraries=[];uses_material=False;counts=[0,0,0];maximum=[0,0,0]
    with path.open('r',encoding='utf-8-sig',errors='strict') as source:
        for number,line in enumerate(source):
            if number%4096==0 and stopped():raise ValueError('Mesh conversion stopped.')
            parts=line.split('#',1)[0].split()
            if not parts:continue
            kind=parts[0]
            if kind=='v':
                if len(parts) not in (4,5) or (len(parts)==5 and float(parts[4])!=1):raise ValueError('OBJ vertex colours or weighted coordinates are unsupported; original retained.')
                coordinates(parts[1:4],preserve);vertices+=1;counts[0]+=1
            elif kind in ('vn','vt'):
                expected=(4,) if kind=='vn' else (3,4)
                if len(parts) not in expected:raise ValueError('Unsupported OBJ attribute layout; original retained.')
                coordinates(parts[1:],preserve)
                counts[2 if kind=='vn' else 1]+=1
                if kind=='vt' and len(parts)==4 and float(parts[3])!=0:raise ValueError('3D texture coordinates are unsupported; original retained.')
            elif kind=='f':
                if len(parts)!=4:raise ValueError('Non-triangular OBJ faces require triangulation; original retained.')
                for vertex in parts[1:]:
                    indices=vertex.split('/')
                    if len(indices)>3 or not indices[0]:raise ValueError('Invalid OBJ face.')
                    for slot,raw in enumerate(indices):
                        if not raw:continue
                        index=int(raw)
                        if not index or (index<0 and -index>counts[slot]):raise ValueError('Invalid OBJ face index.')
                        maximum[slot]=max(maximum[slot],index)
                faces+=1
            elif kind=='mtllib':
                if len(parts)!=2:raise ValueError('OBJ needs one unambiguous material library; original retained.')
                reference=PurePosixPath(parts[1])
                if reference.is_absolute() or any(p in ('.','..') for p in reference.parts) or '\\' in parts[1] or ':' in parts[1]:raise ValueError('Unsafe OBJ material path; original retained.')
                material=path.parent/str(reference)
                if material.is_symlink() or not material.is_file() or not material.resolve().is_relative_to(members.resolve()):raise ValueError('OBJ material library is missing or outside the staged release.')
                if str(material.relative_to(members)) not in entries:raise ValueError('OBJ material library is not part of this release.')
                libraries.append(parts[1])
            elif kind=='usemtl':uses_material=True
            elif kind not in ('o','g','s'):raise ValueError('Unsupported OBJ directive '+kind+'; original retained.')
    if not vertices or not faces:raise ValueError('OBJ contains no triangle mesh.')
    if any(n>count for n,count in zip(maximum,counts)):raise ValueError('OBJ face refers to a missing vertex/attribute.')
    if len(set(libraries))>1 or (uses_material and not libraries):raise ValueError('OBJ material information cannot be preserved; original retained.')

def simple_3mf_to_stl(path,output,preserve,stopped):
    """Only one millimetre mesh and one untransformed build item are accepted."""
    with zipfile.ZipFile(path) as archive:
        files=[i for i in archive.infolist() if not i.is_dir()]
        names=[i.filename for i in files]
        if len(set(names))!=len(names):raise ValueError('Duplicate 3MF members; original retained.')
        models=[n for n in names if n.lower().endswith('.model')]
        allowed={'[Content_Types].xml','_rels/.rels',*models}
        if len(models)!=1 or set(names)!=allowed:raise ValueError('Complex 3MF project/resources retained unchanged.')
        if any('\\' in n or PurePosixPath(n).is_absolute() or '..' in PurePosixPath(n).parts for n in names):raise ValueError('Unsafe 3MF member name.')
        def xml(name):
            info=archive.getinfo(name)
            if info.file_size>MAX_XML:raise ValueError('3MF XML exceeds the mesh-only conversion limit; original retained.')
            with archive.open(info) as f:data=f.read(MAX_XML+1)
            if len(data)>MAX_XML or b'\x00' in data or b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():raise ValueError('Unsupported 3MF XML declarations/size; original retained.')
            return ET.fromstring(data)
        relationships=xml('_rels/.rels')
        if len(relationships)!=1:raise ValueError('Complex 3MF relationships retained unchanged.')
        relationship=relationships[0]
        if relationship.get('Type')!='http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel' or relationship.get('TargetMode','Internal')!='Internal' or relationship.get('Target','').lstrip('/')!=models[0]:raise ValueError('Unsupported 3MF model relationship.')
        model=xml(models[0])
    if stopped():raise ValueError('Mesh conversion stopped.')
    if model.tag!='{'+CORE+'}model' or model.get('unit','millimeter')!='millimeter':raise ValueError('Only millimetre mesh-only 3MF models are converted; original retained.')
    attributes={'model':{'unit','{http://www.w3.org/XML/1998/namespace}lang'},'resources':set(),'object':{'id','type','name','partnumber'},'mesh':set(),
                'vertices':set(),'vertex':{'x','y','z'},'triangles':set(),'triangle':{'v1','v2','v3'},'build':set(),'item':{'objectid','transform'}}
    children={'model':('resources','build'),'resources':('object',),'object':('mesh',),'mesh':('vertices','triangles'),
              'vertices':('vertex',),'triangles':('triangle',),'build':('item',),'vertex':(),'triangle':(),'item':()}
    for node in model.iter():
        if not node.tag.startswith('{'+CORE+'}'):raise ValueError('3MF extensions are retained unchanged.')
        kind=node.tag.split('}',1)[1]
        if kind not in attributes or set(node.attrib)-attributes[kind]:raise ValueError('3MF metadata/materials/project settings retained unchanged.')
        actual=[c.tag.removeprefix('{'+CORE+'}') for c in node]
        if any(c not in children[kind] for c in actual) or (kind not in ('vertices','triangles') and sorted(actual)!=sorted(children[kind])):
            raise ValueError('Complex or malformed 3MF model structure retained unchanged.')
    ns={'m':CORE};objects=model.findall('m:resources/m:object',ns);items=model.findall('m:build/m:item',ns)
    if len(objects)!=1 or len(items)!=1 or items[0].get('objectid')!=objects[0].get('id') or objects[0].get('type','model')!='model':raise ValueError('Multi-object 3MF project retained unchanged.')
    transform=tuple(float(v) for v in items[0].get('transform',' '.join(map(str,IDENTITY))).split())
    if transform!=IDENTITY:raise ValueError('Transformed 3MF project retained unchanged.')
    meshes=objects[0].findall('m:mesh',ns)
    if len(meshes)!=1:raise ValueError('3MF components/assemblies retained unchanged.')
    vertices=[]
    for index,node in enumerate(meshes[0].findall('m:vertices/m:vertex',ns)):
        if index%4096==0 and stopped():raise ValueError('Mesh conversion stopped.')
        vertices.append(coordinates([node.attrib[k] for k in ('x','y','z')],preserve))
    triangles=meshes[0].findall('m:triangles/m:triangle',ns)
    if not vertices or not triangles:raise ValueError('3MF contains no triangle mesh.')
    with output.open('wb') as out:
        out.write(bytes(80));out.write(struct.pack('<I',len(triangles)))
        for index,node in enumerate(triangles):
            if index%4096==0 and stopped():raise ValueError('Mesh conversion stopped.')
            indices=[int(node.attrib[k]) for k in ('v1','v2','v3')]
            if any(i<0 or i>=len(vertices) for i in indices):raise ValueError('Invalid 3MF triangle index.')
            values=[value for i in indices for value in vertices[i]]
            out.write(struct.pack('<12fH',0,0,0,*values,0))
