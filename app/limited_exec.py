"""Apply archive resource limits in a fresh process, then exec the fixed tool."""
import os
import resource
import sys

arguments=sys.argv[1:];memory=2*1024**3
if arguments[:1]==['--memory-limit']:
    memory=int(arguments[1]);arguments=arguments[2:]
    if memory<256*1024**2:raise ValueError('Invalid compression memory limit.')
for kind,requested in ((resource.RLIMIT_AS,memory),(resource.RLIMIT_FSIZE,32*1024**3)):
    inherited=[v for v in resource.getrlimit(kind) if v!=resource.RLIM_INFINITY]
    limit=min(requested,*inherited) if inherited else requested
    resource.setrlimit(kind,(limit,limit))
current=os.getpriority(os.PRIO_PROCESS,0)
if current<10:os.nice(10-current)
os.execv(arguments[0],arguments)
