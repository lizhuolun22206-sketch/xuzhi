import os,shutil
import os,shutil
import sys
from concurrent.futures import Future
import threading,socket
from pathlib import Path

class ParserChannelPool:
 def __init__(self,priorities,read,assign):
  self.priorities=priorities;self.read=read;self.assign=assign;self.cv=threading.Condition();self.pending=[];self.seq=0
  for lane in ('oxr','mineru','paddlevl','native'):threading.Thread(target=self.worker,args=(lane,),daemon=True).start()
 def submit(self,fn,job):
  future=Future()
  with self.cv:self.seq+=1;self.pending.append((future,fn,job,self.seq));self.cv.notify_all()
  return future
 def eligible(self,job,lane):
  if lane=='oxr' and os.getenv('XUZHI_ALLOW_CLOUD_PARSING')!='1':return False
  if lane=='oxr' and os.getenv('XUZHI_ALLOW_CLOUD_PARSING')!='1':return False
  meta=self.read(job/'job.json',{});suffix=Path(meta.get('source','')).suffix.lower()
  preferred=meta.get('recovery_channel')
  if preferred and lane!=preferred:return False
  visual={'.pdf','.zip','.docx','.pptx','.doc','.ppt','.xls','.xlsx','.png','.jpg','.jpeg','.webp','.bmp','.tif','.tiff','.odt','.odp','.ods','.rtf','.html','.htm'}
  if suffix not in visual:return lane=='native'
  if suffix=='.zip':return lane in ('mineru','paddlevl')
  return lane in ('oxr','mineru','paddlevl')
 def worker(self,lane):
  while True:
   with self.cv:
    self.pending=[e for e in self.pending if not e[0].cancelled()]
    eligible=[e for e in self.pending if self.eligible(e[2],lane)]
    if lane in ('mineru','paddlevl') and not (lane=='mineru' and shutil.which('mineru')):
     port=18766 if lane=='mineru' else 18767
     try:
      proc=Path('/proc/net/tcp')
      if proc.exists():
       listening=any(line.split()[3]=='0A' and int(line.split()[1].split(':')[1],16)==port for line in proc.read_text().splitlines()[1:])
       if not listening:eligible=[]
      else:
       with socket.create_connection(('127.0.0.1',port),timeout=.5):pass
     except OSError:eligible=[]
    if not eligible:self.cv.wait(timeout=2);continue
    priorities=self.priorities()
    entry=min(eligible,key=lambda e:(priorities.get(self.read(e[2]/'job.json',{}).get('library','default'),len(priorities)),e[3]))
    self.pending.remove(entry);future,fn,job,_=entry
    if not future.set_running_or_notify_cancel():continue
   try:
    self.assign(job,lane);future.set_result(fn(job))
   except BaseException as exc:future.set_exception(exc)
   finally:
    with self.cv:self.cv.notify_all()
