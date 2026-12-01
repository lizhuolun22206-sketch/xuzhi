"""Incremental backfill. One graph worker, resumable original LightRAG storage."""
from pathlib import Path
import time,subprocess,json,hashlib,sys,fcntl
import features,library_graph,logging
from collections import defaultdict

def choose_library(groups, active):
 if active in groups:return active
 return min(groups,key=lambda k:(len(groups[k]),sum(x[1] for x in groups[k]),k))
ROOT=Path(__file__).resolve().parent

def run():
 lock=(ROOT/'graph-builder.lock').open('w');fcntl.flock(lock,fcntl.LOCK_EX)
 active_file=ROOT/'graph-active-library.json'
 active=features.read(active_file,{}).get('library')
 while True:
  groups=defaultdict(list);pending=defaultdict(int)
  choices=[];priority=features.library_priorities()
  for job in (ROOT/'data').glob('*'):
   state=features.read(job/'status.json',{});meta=features.read(job/'job.json',{});g=features.read(job/'graph.json',{})
   if not meta or state.get('status')!='complete' or not (job/'result.json').exists():continue
   if (job/'blank.json').exists():continue
   fingerprint=hashlib.sha256((job/'result.json').read_bytes()).hexdigest()
   if g.get('status')=='complete' and g.get('fingerprint')==fingerprint:
    try:library_graph.sync_document(job)
    except Exception:logging.exception('library graph sync failed')
    continue
   pending[meta.get('library','default')]+=1
   if g.get('status')=='failed' and (g.get('attempts',0)>=3 or time.time()-g.get('failed_at',0)<1800):continue
   groups[meta.get('library','default')].append((0,meta.get('size',0),job,g))
  if not groups:time.sleep(20);continue
  active=choose_library(groups,active)
  active_file.write_text(json.dumps({'library':active,'policy':'finish-library-smallest-first'}))
  choices=groups[active]
  _,_,job,g=min(choices,key=lambda x:(x[0],x[1],x[2].name));g.update(attempts=g.get('attempts',0)+1,status='queued');(job/'graph.json').write_text(json.dumps(g))
  with (job/'graph.log').open('a') as log:
   try:subprocess.run([sys.executable,str(ROOT/'graph_worker.py'),str(job)],stdout=log,stderr=log,timeout=86400)
   except subprocess.TimeoutExpired:(job/'graph.json').write_text(json.dumps({**g,'status':'failed','error':'图谱构建超时，可断点重试','failed_at':time.time()}))
if __name__=='__main__':run()
