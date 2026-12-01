import sys
"""Exact derived chunk cache; invalidated when the parsed source changes."""
import json,pickle,os,re
from pathlib import Path
from collections import Counter
ROOT=Path(__file__).resolve().parent
CACHE=ROOT/'qa-cache';CACHE.mkdir(exist_ok=True)
def chunks(doc_id):
 doc=ROOT/'data'/doc_id;p=doc/'result.json';m=doc/'job.json';a=p.stat();b=m.stat();stamp=(a.st_mtime_ns,a.st_size,b.st_mtime_ns,b.st_size,1);cache=CACHE/(doc_id+'.pickle')
 try:
  with cache.open('rb') as f:old,rows=pickle.load(f)
  if old==stamp:return rows
 except (OSError,ValueError,EOFError,pickle.UnpicklingError):pass
 meta=json.loads(m.read_text());rows=[]
 for block in json.loads(p.read_text()):
  text='\n'.join(str(block.get(k,'')) for k in ('text','table_body','latex','table_caption','image_caption')).strip()
  if not text:continue
  for offset in range(0,len(text),2200):
   t=text[offset:offset+2600];tokens=re.findall(r'[a-z0-9]+|[\u4e00-\u9fff]',t.lower())
   if tokens:rows.append(dict(document=doc_id,name=meta['original_name'],page=int(block.get('page_idx',0))+1,text=t,tokens=Counter(tokens),length=len(tokens)))
 tmp=cache.with_name(cache.name+'.'+str(os.getpid())+'.tmp')
 with tmp.open('wb') as f:pickle.dump((stamp,rows),f,protocol=5)
 tmp.replace(cache);return rows
