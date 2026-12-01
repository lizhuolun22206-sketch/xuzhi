import sys
"""Exact per-document binary cache; every in-scope vector is still searched."""
from pathlib import Path
import json,os,numpy as np

def document_vectors(root,db,ident):
 cache=root/'qa-cache';cache.mkdir(exist_ok=True);state=root/'data'/ident/'index.json'
 try:stamp=state.read_text();complete=json.loads(stamp).get('status')=='complete'
 except (OSError,ValueError):stamp='';complete=False
 target=cache/(ident+'-vectors.npz')
 if complete:
  try:
   with np.load(target,allow_pickle=False) as a:
    if str(a['stamp'])==stamp:return a['digests'],a['vectors']
  except (OSError,ValueError,EOFError):pass
 rows=db.execute('SELECT digest,vector FROM vectors WHERE job_id=?',(ident,)).fetchall()
 digests=np.asarray([x[0] for x in rows],dtype='U64');vectors=np.asarray([json.loads(x[1]) for x in rows],dtype=np.float32)
 if complete and len(rows):
  temp=target.with_name(target.name+'.'+str(os.getpid())+'.tmp')
  with temp.open('wb') as f:np.savez(f,stamp=np.asarray(stamp),digests=digests,vectors=vectors)
  temp.replace(target)
 return digests,vectors
