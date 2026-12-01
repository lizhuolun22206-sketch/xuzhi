import sys
"""Import an explicitly selected file from the configured dataset only."""
from pathlib import Path,PurePosixPath
from urllib.parse import urlsplit,urlencode
import json,os,http.client,threading
import auth,features
from upload_recovery import DATASET
LIMIT=threading.BoundedSemaphore(2)
def source_for(relative):
 if not isinstance(relative,str) or not relative or '\\' in relative or relative.startswith('/') or ':' in relative:raise ValueError('无效文件路径')
 pieces=relative.split('/')
 if len(pieces)<2 or any(x in ('','..','.') for x in pieces):raise ValueError('请提供数据集内完整相对路径')
 base=DATASET.resolve();source=(base/relative).resolve()
 if not source.is_relative_to(base) or not source.is_file():raise FileNotFoundError('服务器数据集中没有对应原件')
 size=source.stat().st_size
 if not 0<size<=1024*1048576:raise ValueError('文件为空或超过1 GB')
 return source,size

def handle(h):
 if urlsplit(h.path).path!='/api/import-dataset-file':return False
 if h.command!='POST':auth.reply(h,{'error':'方法不支持'},405);return True
 try:
  size=int(h.headers.get('Content-Length','0'))
  if not 0<size<=8192:raise ValueError('请求过大')
  req=json.loads(h.rfile.read(size));relative=req.get('relative_path');source,size=source_for(relative)
  library=req.get('library','default');parser=req.get('parser','native')
  if library not in {x['id'] for x in features.libraries()}:raise ValueError('知识库不存在')
  if parser not in ('native','oxr','mineru','paddlevl'):raise ValueError('解析器无效')
  parts=PurePosixPath(relative);query=urlencode({'name':parts.name,'folder':str(parts.parent),'library':library,'parser':parser,'audience':str(req.get('audience',''))[:100]})
  with LIMIT:
   connection=http.client.HTTPConnection('127.0.0.1',int(os.environ.get('UPLOAD_PORT','8765')),timeout=300)
   try:
    connection.putrequest('POST','/api/upload?'+query);connection.putheader('X-Xuzhi-Dataset-Import','1');connection.putheader('Cookie',h.headers.get('Cookie',''));connection.putheader('Content-Length',str(size));connection.putheader('Content-Type','application/octet-stream');connection.endheaders()
    with source.open('rb') as f:
     remaining=size
     while remaining:
      chunk=f.read(min(1048576,remaining))
      if not chunk:raise OSError('原文件读取中断')
      connection.send(chunk);remaining-=len(chunk)
    response=connection.getresponse();body=response.read(65536)
    if response.status!=201:raise OSError('保存文件未成功，HTTP '+str(response.status))
    data=json.loads(body);data.update(imported_from_dataset=True,size=size)
   finally:connection.close()
  auth.reply(h,data,201)
 except FileNotFoundError as e:auth.reply(h,{'error':str(e),'needs_reselect':True},404)
 except (ValueError,TypeError,KeyError) as e:auth.reply(h,{'error':str(e)},400)
 except (OSError,http.client.HTTPException) as e:auth.reply(h,{'error':'服务器导入暂未完成，请重试：'+str(e)},503)
 return True
