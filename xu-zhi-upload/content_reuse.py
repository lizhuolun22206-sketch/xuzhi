import sys
"""Content-addressed cross-library parse result reuse."""
import hashlib,json,shutil,os
from pathlib import Path

def fingerprint(path):
 h=hashlib.sha256()
 with Path(path).open('rb') as f:
  for chunk in iter(lambda:f.read(1048576),b''):h.update(chunk)
 return h.hexdigest()

def reuse(job,meta):
 job=Path(job);key=fingerprint(meta['source'])
 for other in job.parent.iterdir():
  if other==job or not (other/'result.json').exists():continue
  try:
   state=json.loads((other/'status.json').read_text());old=json.loads((other/'job.json').read_text())
   if state.get('status')!='complete' and not (other/'parse_success.json').exists():continue
   if fingerprint(old['source'])!=key:continue
   blocks=json.loads((other/'result.json').read_text())
   if not isinstance(blocks,list):continue
   if not blocks and not (other/'blank.json').exists():continue
   assets=job/'reused-assets';assets.mkdir(exist_ok=True)
   def localize(value):
    if isinstance(value,dict):return {k:localize(v) for k,v in value.items()}
    if isinstance(value,list):return [localize(v) for v in value]
    if isinstance(value,str) and value.startswith('/') and len(value)<4096:
     source=Path(value)
     if source.is_file():
      target=assets/(hashlib.sha256(value.encode()).hexdigest()[:16]+source.suffix)
      shutil.copyfile(source,target);return str(target)
    return value
   blocks=localize(blocks)
   temp=job/'reuse-result.tmp';temp.write_text(json.dumps(blocks,ensure_ascii=False),encoding='utf-8');temp.replace(job/'result.json')
   if (other/'blank.json').exists():shutil.copyfile(other/'blank.json',job/'blank.json')
   meta.update(reused_from=other.name,reused_sha256=key,actual_parser=old.get('actual_parser',old.get('parser')))
   (job/'reuse.json').write_text(json.dumps({'source_job':other.name,'sha256':key}),encoding='utf-8')
   return True
  except (OSError,ValueError,KeyError):continue
 return False
