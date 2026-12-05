"""Balanced lossless compression selected from visible CPU and RAM resources."""
import math
import resource
from app.image_parallel import hardware

MIB=1024**2

def resources(level,requested,input_bytes):
    limits=hardware();cpus=max(1,min(256,limits['available_cpus']))
    threads=min(requested or cpus,cpus)
    if level==0:return {'threads':1,'memory_limit':256*MIB,'flags':['-mmt=1','-ms=off'],'solid':False,'profile':'store'}
    # Conservative per-encoder estimate covers match finder, dictionary and buffers.
    dictionary={1:256*1024,3:4*MIB,5:16*MIB,7:32*MIB,9:64*MIB}[level]
    size=max(MIB,1<<max(0,int(input_bytes)-1).bit_length())
    dictionary=min(dictionary,size)
    parallel=level==7 and requested==0 and cpus>=4 and input_bytes>=256*MIB
    block=min((64 if parallel else 128)*MIB,size)
    # Reserve room for the second archive lane and image jobs. This is a
    # hardware-derived budget, not the former fixed 2 GiB compression ceiling.
    budget=max(0,int(limits['available_memory_bytes'])-2*1024**3)//3
    # Small machines still get a conservative single-encoder opportunity.
    if budget<256*MIB:budget=max(0,int(limits['available_memory_bytes'])//2)
    inherited=[v for v in resource.getrlimit(resource.RLIMIT_AS) if v!=resource.RLIM_INFINITY]
    if inherited:budget=min(budget,*inherited)
    per_encoder=(12*dictionary+block+64*MIB) if parallel else (16*dictionary+2*block+64*MIB);base=128*MIB
    if parallel:base=1024*MIB
    encoder_threads=2 if level>=5 else 1
    memory_threads=max(0,(budget-base)//per_encoder)*encoder_threads
    threads=min(threads,memory_threads)
    if parallel and threads<4:
        # Do not pay a solid-layout size penalty when little parallel work fits.
        parallel=False;base=128*MIB;block=min(128*MIB,size)
        per_encoder=16*dictionary+2*block+64*MIB
        threads=min(requested or cpus,max(0,(budget-base)//per_encoder)*encoder_threads)
    if threads<1:
        # A low-memory host may fit one encoder even when its three-lane budget
        # is too small. Never reduce the selected dictionary to disguise this.
        fallback_budget=int(limits['available_memory_bytes'])//2
        if inherited:fallback_budget=min(fallback_budget,*inherited)
        if base+per_encoder>fallback_budget:raise ValueError('Not enough available RAM for compression at this level. Close memory-heavy programs or choose a lower compression level; original files retained.')
        threads=1;budget=fallback_budget
    memory_limit=max(256*MIB,base+math.ceil(threads/encoder_threads)*per_encoder)
    if not parallel:memory_limit=max(memory_limit,min(2*1024**3,budget))
    layout=['-ms=1ge','-mqs=on',f'-m0=LZMA2:d{dictionary}b:c64m'] if parallel else ['-ms=off']
    return {'threads':threads,'memory_limit':memory_limit,'solid':parallel,'profile':'balanced_parallel' if parallel else 'baseline',
            'encoder_chunk_mib':64 if parallel else None,'flags':['-mmt='+str(threads),*layout]}
