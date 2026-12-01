import sys
"""Persistent workspace features. Standard-library HTTP integration."""
from pathlib import Path
from urllib.parse import urlsplit,parse_qs,unquote
import json,mimetypes,uuid,time,threading,hashlib,sqlite3,math,urllib.request
ROOT=Path(__file__).resolve().parent
LOCK=threading.RLock()
def read(path,default=None):
 try:return json.loads(Path(path).read_text(encoding='utf-8'))
 except (OSError,ValueError):return default

def send(h,obj,status=200):
 data=json.dumps(obj,ensure_ascii=False).encode();h.send_response(status);h.send_header('Content-Type','application/json; charset=utf-8');h.send_header('Cache-Control','no-store');h.send_header('Content-Length',str(len(data)));h.end_headers();h.wfile.write(data)

def handle_get(h):
 url=urlsplit(h.path);parts=url.path.strip('/').split('/');q=parse_qs(url.query)
 if len(parts)==4 and parts[:2]==['api','document'] and len(parts[2])==32 and all(c in '0123456789abcdef' for c in parts[2]):
  job=ROOT/'data'/parts[2];meta=read(job/'job.json')
  if not meta:send(h,{'error':'文档不存在或已归档'},404);return True
  if parts[3] in ('source','asset'):
   if parts[3]=='source':
    normalized=list((job/'normalized').glob('*.pdf'));target=normalized[0] if normalized else Path(meta['source'])
   else:target=Path(q.get('path',[''])[0])
   target=target.resolve();allowed=any(base.resolve() in target.parents for base in [ROOT/'data',ROOT/'archive'])
   if not allowed or not target.is_file() or target.suffix.lower() not in ('.pdf','.png','.jpg','.jpeg','.webp','.bmp','.tiff','.tif'):
    send(h,{'error':'没有可预览的文件'},404);return True
   data=target.read_bytes();h.send_response(200);h.send_header('Content-Type',mimetypes.guess_type(str(target))[0] or 'application/octet-stream');h.send_header('Content-Length',str(len(data)));h.send_header('X-Content-Type-Options','nosniff');h.end_headers();h.wfile.write(data);return True
 return False

def chunks_for(job):
 blocks=read(job/'result.json',[])
 for block in blocks:
  text='\n'.join(str(block.get(k,'')) for k in ('text','table_body','latex','table_caption','image_caption')).strip()
  for offset in range(0,len(text),2200):
   chunk=text[offset:offset+2600]
   if chunk.strip():yield chunk

def connect():
 db=sqlite3.connect(ROOT/'vectors.sqlite',timeout=60);db.execute('PRAGMA journal_mode=WAL');db.execute('CREATE TABLE IF NOT EXISTS vectors(job_id TEXT, digest TEXT, vector TEXT, PRIMARY KEY(job_id,digest))');return db

def embed(texts):
 request=urllib.request.Request(__import__('os').getenv('EMBEDDING_HOST','http://127.0.0.1:11434').rstrip('/')+'/api/embed',data=json.dumps({'model':'bge-m3:latest','input':texts,'truncate':True,'keep_alive':'30m'}).encode(),headers={'Content-Type':'application/json'})
 with urllib.request.urlopen(request,timeout=180) as response:return json.load(response)['embeddings']

def index_job(job):
 try:
  result=job/'result.json'
  if not result.exists():return
  fingerprint=hashlib.sha256(result.read_bytes()).hexdigest();state=read(job/'index.json',{})
  if state.get('fingerprint')==fingerprint and state.get('status')=='complete':return
  texts=list(dict.fromkeys(chunks_for(job)));db=connect();done=0
  for start in range(0,len(texts),16):
   batch=texts[start:start+16];missing=[]
   for text in batch:
    digest=hashlib.sha256(text.encode()).hexdigest()
    if not db.execute('SELECT 1 FROM vectors WHERE job_id=? AND digest=?',(job.name,digest)).fetchone():missing.append((text,digest))
   if missing:
    vectors=embed([t for t,d in missing]);db.executemany('INSERT OR REPLACE INTO vectors VALUES(?,?,?)',[(job.name,d,json.dumps([round(v,6) for v in vector])) for (text,d),vector in zip(missing,vectors)]);db.commit()
   done+=len(batch);(job/'index.json').write_text(json.dumps({'status':'indexing','done':done,'total':len(texts),'model':'bge-m3:latest'}))
  db.close();(job/'index.json').write_text(json.dumps({'status':'complete','done':len(texts),'total':len(texts),'model':'bge-m3:latest','fingerprint':fingerprint}))
 except Exception as exc:
  if job.exists():(job/'index.json').write_text(json.dumps({'status':'failed','error':str(exc)}))

def index_all():
 for job in sorted((ROOT/'data').glob('*'),key=lambda p:(p/'result.json').stat().st_size if (p/'result.json').exists() else 0):
  if read(job/'status.json',{}).get('status')=='complete':index_job(job)

def hybrid_rank(chunks,query,lexical):
 try:
  import numpy as np
  from vector_cache import document_vectors
  ids=list(dict.fromkeys(c['document'] for c in chunks));scores=[];q=None;norm=None
  lookup={}
  for i,c in enumerate(chunks):lookup.setdefault(c['document'],{}).setdefault(hashlib.sha256(c['text'].encode()).hexdigest(),[]).append(i)
  db=connect()
  try:
   for doc_id in ids:
    digests,matrix=document_vectors(ROOT,db,doc_id)
    if not len(digests):continue
    if q is None:q=np.asarray(embed([query])[0],dtype=np.float32);norm=max(float(np.linalg.norm(q)),1e-12)
    if matrix.shape[1]!=len(q):continue
    values=(matrix@q)/np.maximum(np.linalg.norm(matrix,axis=1)*norm,1e-12)
    for digest,value in zip(digests,values):
     for i in lookup[doc_id].get(str(digest),[]):scores.append((float(value),i))
  finally:db.close()
  if q is None:return lexical,'BM25（向量索引尚未就绪）'
  vector_order=[i for score,i in sorted(scores,reverse=True)[:80]]
  position={id(c):i for i,c in enumerate(chunks)};fused={}
  for order in [[position[id(c)] for c in lexical[:80]],vector_order]:
   for rank,i in enumerate(order):fused[i]=fused.get(i,0)+1/(60+rank+1)
  ordered=[chunks[i] for i in sorted(fused,key=fused.get,reverse=True)]
  return ordered,'BGE-M3 向量 + BM25 关键词（RRF 融合）'
 except Exception:return lexical,'BM25（向量服务暂不可用）'

def libraries():
 rows=read(ROOT/'libraries.json',[{'id':'default','name':'默认知识库'}])
 saved=read(ROOT/'library_order.json',{}) or {}
 positions={value:i for i,value in enumerate(saved.get('ids',[]))}
 rows.sort(key=lambda row:(positions.get(row['id'],len(positions)),row['name'].casefold()))
 return [dict(row,priority_index=positions.get(row['id']),order_mode=saved.get('mode','name')) for row in rows]

def library_priorities():
 rows=libraries()
 return {row['id']:i for i,row in enumerate(row for row in rows if row['id']!='default')}

def save_library_order(req):
 ids=req.get('ids')
 if not isinstance(ids,list) or any(not isinstance(value,str) for value in ids):raise ValueError('知识库排序格式错误')
 with LOCK:
  valid={row['id'] for row in libraries() if row['id']!='default'}
  if len(set(ids))!=len(ids) or set(ids)!=valid:raise ValueError('知识库已变化，请刷新排序后重试')
  target=ROOT/'library_order.json';temp=target.with_suffix('.tmp')
  temp.write_text(json.dumps({'ids':ids,'mode':'name' if req.get('mode')=='name' else 'manual'},ensure_ascii=False),encoding='utf-8');temp.replace(target)
 return libraries()

def catalog():
 jobs=[]
 for folder in (ROOT/'data').glob('*'):
  meta=read(folder/'job.json');state=read(folder/'status.json',{})
  if (folder/'blank.json').exists():state.update(blank=True,status='complete',message='空白文档，无需解析')
  if meta:jobs.append(dict(id=folder.name,name=meta['original_name'],size=meta['size'],parser=meta['parser'],engine=meta.get('engine'),actual_engine=meta.get('actual_parser') or (meta.get('engine') if meta.get('engine') in ('oxr','mineru','paddlevl') else meta['parser']),auto_channel=meta.get('auto_channel'),library=meta.get('library','default'),folder=meta.get('folder',''),version=meta.get('version',1),index=read(folder/'index.json',{}),quality=read(folder/'quality.json',{}),**state))
 return jobs

previous_get=handle_get
def handle_get(h):
 path=urlsplit(h.path).path
 parts=path.strip('/').split('/')
 if len(parts)==4 and parts[:2]==['api','document'] and parts[3] in ('preview-info','preview-page'):
  try:
   import subprocess,re
   if len(parts[2])!=32 or any(c not in '0123456789abcdef' for c in parts[2]):raise ValueError('无效文档')
   job=ROOT/'data'/parts[2];meta=read(job/'job.json',{})
   if not meta:raise ValueError('文档不存在')
   converted=list((job/'normalized').glob('*.pdf'));source=(converted[0] if converted else Path(meta['source'])).resolve()
   if (ROOT/'data').resolve() not in source.parents or not source.is_file():raise ValueError('原文件不存在')
   ext=source.suffix.lower()
   if ext=='.pdf':
    info=subprocess.run(['pdfinfo',str(source)],capture_output=True,text=True,timeout=20,env={**__import__('os').environ,'LC_ALL':'C'},check=True).stdout
    pages=int(re.search(r'Pages:\s+(\d+)',info).group(1))
    if parts[3]=='preview-info':send(h,{'type':'pdf','pages':pages});return True
    page=int(parse_qs(urlsplit(h.path).query).get('page',['1'])[0])
    if not 1<=page<=pages:raise ValueError('页码超出范围')
    cache=job/'page-preview';cache.mkdir(exist_ok=True);target=cache/(str(page)+'.png')
    with LOCK:
     if not target.exists():subprocess.run(['pdftoppm','-f',str(page),'-l',str(page),'-singlefile','-scale-to','1500','-png',str(source),str(target.with_suffix(''))],capture_output=True,timeout=60,check=True)
    data=target.read_bytes();h.send_response(200);h.send_header('Content-Type','image/png');h.send_header('Content-Length',str(len(data)));h.end_headers();h.wfile.write(data);return True
   if ext in ('.png','.jpg','.jpeg','.webp','.bmp','.tif','.tiff'):send(h,{'type':'image'});return True
   if ext in ('.txt','.md','.csv','.tsv','.enw','.json','.log'):
    raw=source.read_bytes()[:2000000]
    if raw[:4]==bytes.fromhex('00051607'):raise ValueError('这是系统元数据，不是文档正文')
    for encoding in ('utf-8-sig','utf-16','gb18030'):
     try:text=raw.decode(encoding);break
     except UnicodeError:continue
    else:raise ValueError('无法识别原文编码')
    send(h,{'type':'text','text':text});return True
   send(h,{'type':'unsupported','message':'此格式暂不支持原文预览，请查看右侧解析结果。'});return True
  except Exception:send(h,{'error':'原文暂时无法预览，请查看解析结果或稍后重试。'},400);return True
 if path=='/api/libraries':send(h,libraries());return True
 if path=='/api/catalog':send(h,catalog());return True
 return previous_get(h)

def handle_post(h):
 url=urlsplit(h.path);parts=url.path.strip('/').split('/')
 if len(parts)==4 and parts[:2]==['api','libraries'] and parts[3]=='delete':
  try:
   with LOCK:
    library_id=parts[2]
    if library_id=='default':raise ValueError('默认知识库不能删除')
    rows=libraries()
    if not any(row['id']==library_id for row in rows):raise ValueError('知识库不存在')
    documents=[]
    for folder in (ROOT/'data').glob('*'):
     meta=read(folder/'job.json',{})
     if meta.get('library','default')!=library_id:continue
     if read(folder/'status.json',{}).get('status') in ('queued','parsing'):raise ValueError('知识库还有排队或解析任务，请先完成或取消后再删除')
     documents.append((folder,meta))
    for folder,meta in documents:
     meta['library']='default'
     target=folder/'job.json';temp=folder/'job.library.tmp';temp.write_text(json.dumps(meta,ensure_ascii=False),encoding='utf-8');temp.replace(target)
    rows=[row for row in rows if row['id']!=library_id]
    target=ROOT/'libraries.json';temp=target.with_suffix('.tmp');temp.write_text(json.dumps(rows,ensure_ascii=False),encoding='utf-8');temp.replace(target)
   send(h,{'ok':True,'moved':len(documents)})
  except Exception as e:send(h,{'error':str(e)},400)
  return True
 if len(parts)==4 and parts[:2]==['api','libraries'] and parts[3]=='rename':
  try:
   req=json.loads(h.rfile.read(min(int(h.headers.get('Content-Length','0')),10000)));name=req.get('name','').strip()
   if not name or len(name)>80:raise ValueError('知识库名称应为 1–80 字')
   with LOCK:
    rows=libraries();row=next((r for r in rows if r['id']==parts[2]),None)
    if row is None:raise ValueError('知识库不存在')
    if any(r['id']!=row['id'] and r['name']==name for r in rows):raise ValueError('已有同名知识库，请换一个名称')
    row['name']=name
    target=ROOT/'libraries.json';temporary=target.with_suffix('.tmp');temporary.write_text(json.dumps(rows,ensure_ascii=False),encoding='utf-8');temporary.replace(target)
   send(h,row)
  except Exception as e:send(h,{'error':str(e)},400)
  return True
 if url.path=='/api/libraries':
  try:
   req=json.loads(h.rfile.read(min(int(h.headers.get('Content-Length','0')),10000)));name=req.get('name','').strip()
   if not name or len(name)>80:raise ValueError('知识库名称应为 1–80 字')
   with LOCK:
    rows=libraries();row={'id':uuid.uuid4().hex,'name':name};rows.append(row);(ROOT/'libraries.json').write_text(json.dumps(rows,ensure_ascii=False),encoding='utf-8')
   send(h,row)
  except Exception as e:send(h,{'error':str(e)},400)
  return True
 if len(parts)==4 and parts[:2]==['api','document'] and parts[3]=='meta' and len(parts[2])==32 and all(c in '0123456789abcdef' for c in parts[2]):
  try:
   req=json.loads(h.rfile.read(min(int(h.headers.get('Content-Length','0')),10000)));job=ROOT/'data'/parts[2];meta=read(job/'job.json')
   if not meta:raise ValueError('文档不存在')
   if req.get('library') not in [r['id'] for r in libraries()]:raise ValueError('知识库不存在')
   meta.update(library=req['library'],folder=str(req.get('folder',''))[:300]);(job/'job.json').write_text(json.dumps(meta,ensure_ascii=False),encoding='utf-8');send(h,{'ok':True})
  except Exception as e:send(h,{'error':str(e)},400)
  return True
 return False

previous_post=handle_post
def handle_post(h):
 parts=urlsplit(h.path).path.strip('/').split('/')
 if len(parts)==4 and parts[:2]==['api','answers'] and parts[3]=='cancel' and len(parts[2])==32 and all(c in '0123456789abcdef' for c in parts[2]):
  job=ROOT/'answers'/parts[2]
  if not job.exists():send(h,{'error':'任务不存在'},404);return True
  (job/'cancelled').write_text('1');send(h,{'ok':True});return True
 return previous_post(h)

def family(meta):return meta.get('family') or hashlib.sha256((meta.get('library','default')+'|'+meta.get('folder','')+'|'+meta['original_name']).encode()).hexdigest()[:32]
def attach_version(meta,job):
 key=family(meta);versions=[]
 for folder in (ROOT/'data').glob('*'):
  old=read(folder/'job.json')
  if old and folder!=job and family(old)==key:versions.append(int(old.get('version',1)))
 meta.update(family=key,version=max(versions,default=0)+1)
 with LOCK:
  current=read(ROOT/'current_versions.json',{});current[key]=job.name;(ROOT/'current_versions.json').write_text(json.dumps(current))

base_catalog=catalog
def catalog():
 rows=base_catalog();chosen=read(ROOT/'current_versions.json',{});groups={}
 for row in rows:
  meta=read(ROOT/'data'/row['id']/'job.json',{});row['family']=family(meta);row['uploaded_at']=meta.get('uploaded_at',0);groups.setdefault(row['family'],[]).append(row)
 for key,versions in groups.items():
  current=chosen.get(key)
  if current not in [r['id'] for r in versions]:current=max(versions,key=lambda r:(r['version'],r['uploaded_at']))['id']
  for row in versions:row['is_latest']=row['id']==current;row['version_count']=len(versions)
 return rows

base_get_versions=handle_get
def handle_get(h):
 parts=urlsplit(h.path).path.strip('/').split('/')
 if len(parts)==4 and parts[:2]==['api','document'] and parts[3]=='versions':
  rows=catalog();target=next((r for r in rows if r['id']==parts[2]),None)
  send(h,sorted([r for r in rows if target and r['family']==target['family']],key=lambda r:r['version'],reverse=True));return True
 return base_get_versions(h)

base_post_versions=handle_post
def handle_post(h):
 parts=urlsplit(h.path).path.strip('/').split('/')
 if len(parts)==4 and parts[:2]==['api','document'] and parts[3]=='activate':
  row=next((r for r in catalog() if r['id']==parts[2]),None)
  if not row:send(h,{'error':'版本不存在'},404);return True
  if row['status']!='complete':send(h,{'error':'只能将已完成解析的版本设为当前版本'},400);return True
  with LOCK:
   config=read(ROOT/'current_versions.json',{});config[row['family']]=row['id'];(ROOT/'current_versions.json').write_text(json.dumps(config))
  send(h,{'ok':True});return True
 return base_post_versions(h)

def quality_job(job):
 try:
  blocks=read(job/'result.json',[]);meta=read(job/'job.json',{});warnings=[];counts={};pages=set();seen=set();duplicates=0;missing=0;text_length=0
  for block in blocks:
   kind=block.get('type','unknown');counts[kind]=counts.get(kind,0)+1
   pages.add(int(block.get('page_idx',0)))
   text=' '.join(str(block.get(k,'')) for k in ('text','table_body','latex'))
   text_length+=len(text.strip());normalized=''.join(text.split())
   if normalized:
    if normalized in seen:duplicates+=1
    seen.add(normalized)
   if block.get('img_path') and not Path(block['img_path']).exists():missing+=1
  source=Path(meta.get('source',''));normalized=list((job/'normalized').glob('*.pdf'));source=normalized[0] if normalized else source
  count=None
  if source.suffix.lower()=='.pdf':
   try:
    from pypdf import PdfReader
    count=len(PdfReader(str(source)).pages)
   except Exception:pass
  empty=[i+1 for i in range(count or 0) if i not in pages]
  if not blocks:warnings.append('未提取到任何内容')
  if empty:warnings.append('以下页面没有解析块，建议对照原文检查：'+','.join(map(str,empty)))
  if missing:warnings.append(str(missing)+' 个图片引用文件缺失')
  if duplicates:warnings.append(str(duplicates)+' 个文本块内容完全重复，可能包含重复页眉或重复识别')
  if text_length<40:warnings.append('可检索文字较少，请核对扫描件、图片或公式是否已充分识别')
  report={'status':'warning' if warnings else 'passed','checked_at':time.time(),'counts':counts,'source_pages':count,'recognized_pages':len(pages),'text_characters':text_length,'warnings':warnings,'note':'自动结构检查，不代表识别准确率或人工校对结果'}
  (job/'quality.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');return report
 except Exception as exc:return {'status':'failed','error':str(exc)}

base_quality_get=handle_get
def handle_get(h):
 parts=urlsplit(h.path).path.strip('/').split('/')
 if len(parts)==4 and parts[:2]==['api','document'] and parts[3]=='quality' and len(parts[2])==32 and all(c in '0123456789abcdef' for c in parts[2]):
  job=ROOT/'data'/parts[2]
  if not job.exists():send(h,{'error':'文档不存在'},404);return True
  send(h,read(job/'quality.json',{'status':'pending','note':'等待质量检查'}));return True
 return base_quality_get(h)

# Pipeline completion is separate from parser completion.
_catalog_before_graph=catalog
def catalog():
 rows=_catalog_before_graph()
 for row in rows:
  g=read(ROOT/'data'/row['id']/'graph.json',{}) or {}
  row['graph']={k:g[k] for k in ('status','stage','nodes','edges','error','attempts','started_at','completed_at') if k in g}
  if row.get('blank'):row['graph']={'status':'not_applicable'}
  elif not g:row['graph']={'status':'queued' if row.get('status')=='complete' else 'waiting_parse'}
  if row['graph'].get('status')=='building':
   try:
    import re
    with (ROOT/'data'/row['id']/'graph.log').open('rb') as f:f.seek(0,2);f.seek(max(0,f.tell()-12000));tail=f.read().decode('utf-8',errors='replace')
    matches=re.findall(r'Chunk (\d+) of (\d+) extracted',tail)
    if matches:row['graph'].update(chunks_done=int(matches[-1][0]),chunks_total=int(matches[-1][1]))
    row['graph']['detail']='正在抽取实体关系并写入向量'
    if 'multimodal content processing' in tail.lower():row['graph']['detail']='正在构建图片、表格、公式关联'
   except OSError:pass
  row['pipeline_complete']=row.get('status')=='complete' and row['graph'].get('status') in ('complete','not_applicable')
 return rows

_get_before_graph_view=handle_get
def handle_get(h):
 parts=urlsplit(h.path).path.strip('/').split('/')
 if len(parts)==4 and parts[:2]==['api','document'] and parts[3]=='graph':
  id=parts[2]
  if len(id)!=32 or any(c not in '0123456789abcdef' for c in id):send(h,{'error':'无效文档'},400);return True
  job=ROOT/'data'/id;g=read(job/'graph.json',{})
  if not (job/'job.json').exists() or g.get('status')!='complete':send(h,{'error':'此文档的图谱尚未完成'},409);return True
  work=Path(g.get('workspace','')).resolve()
  if not work.is_relative_to((job/'knowledge').resolve()):send(h,{'error':'无效图谱目录'},400);return True
  import xml.etree.ElementTree as ET
  files=list(work.glob('*.graphml'))
  if not files:send(h,{'error':'图谱文件不存在'},404);return True
  ns={'g':'http://graphml.graphdrawing.org/xmlns'};tree=ET.parse(files[0]);keys={k.attrib['id']:k.attrib.get('attr.name') for k in tree.findall('g:key',ns)}
  nodes=[]
  for n in tree.findall('.//g:node',ns)[:120]:nodes.append({'id':n.attrib['id'],'description':' '.join(d.text or '' for d in n.findall('g:data',ns) if keys.get(d.attrib['key'])=='description')})
  ids={n['id'] for n in nodes};edges=[{'source':e.attrib['source'],'target':e.attrib['target']} for e in tree.findall('.//g:edge',ns) if e.attrib['source'] in ids and e.attrib['target'] in ids][:240]
  send(h,{'nodes':nodes,'edges':edges,'total_nodes':g.get('nodes',0),'total_edges':g.get('edges',0),'limited':g.get('nodes',0)>120});return True
 return _get_before_graph_view(h)

_post_before_graph_rebuild=handle_post
def handle_post(h):
 parts=urlsplit(h.path).path.strip('/').split('/')
 if len(parts)==4 and parts[:2]==['api','document'] and parts[3]=='rebuild-graph':
  id=parts[2]
  if len(id)!=32 or any(c not in '0123456789abcdef' for c in id):send(h,{'error':'无效文档'},400);return True
  job=ROOT/'data'/id
  if not (job/'result.json').exists() or read(job/'status.json',{}).get('status')!='complete':send(h,{'error':'请先完成文档解析'},409);return True
  with LOCK:
   g=read(job/'graph.json',{}) or {}
   if g.get('status')=='building':send(h,{'error':'正在建图，请等待当前任务完成'},409);return True
   g.update(status='queued',attempts=0,error='',rebuild_revision=uuid.uuid4().hex[:8]);temp=job/'graph-rebuild.tmp';temp.write_text(json.dumps(g,ensure_ascii=False),encoding='utf-8');temp.replace(job/'graph.json')
  send(h,{'ok':True,'message':'已排队重新构建图谱，保留原解析结果'});return True
 return _post_before_graph_rebuild(h)
_get_before_vector_view=handle_get
def handle_get(h):
 parts=urlsplit(h.path).path.strip('/').split('/')
 if len(parts)==4 and parts[:2]==['api','document'] and parts[3]=='vectors':
  id=parts[2]
  if len(id)!=32 or any(c not in '0123456789abcdef' for c in id):send(h,{'error':'无效文档'},400);return True
  job=ROOT/'data'/id;g=read(job/'graph.json',{})
  if not (job/'job.json').exists() or g.get('status')!='complete':send(h,{'error':'图谱向量尚未全部完成'},409);return True
  work=Path(g.get('workspace','')).resolve()
  if not work.is_relative_to((job/'knowledge').resolve()):send(h,{'error':'无效目录'},400);return True
  import base64,struct,math
  rows=[]
  for filename,label in [('vdb_chunks.json','文档块'),('vdb_entities.json','实体'),('vdb_relationships.json','关系')]:
   data=read(work/filename,{}) or {};entries=data.get('data',[]);dim=int(data.get('embedding_dim',0));sample=[]
   raw=base64.b64decode(data.get('matrix',''))
   if entries and dim:
    width=len(raw)//(len(entries)*dim)
    if width in (2,4) and len(raw)==len(entries)*dim*width:sample=list(struct.unpack('<'+('e' if width==2 else 'f')*min(32,dim),raw[:min(32,dim)*width]))
   rows.append({'type':label,'count':len(entries),'dimensions':dim,'first_vector_prefix':[round(v,7) for v in sample if math.isfinite(v)],'preview_dimensions':len(sample)})
  send(h,{'model':'bge-m3:latest','indexes':rows,'note':'显示每类索引第一条向量的前32维真实数值，不是识别准确率或图谱坐标。'});return True
 return _get_before_vector_view(h)

_get_before_library_graph=handle_get
def handle_get(h):
 parts=urlsplit(h.path).path.strip('/').split('/')
 if len(parts)==4 and parts[0]=='api' and parts[1] in ('libraries','document') and parts[3]=='graph':
  id=parts[2]
  if id!='default' and (len(id)!=32 or any(c not in '0123456789abcdef' for c in id)):send(h,{'error':'无效范围'},400);return True
  import library_graph
  if parts[1]=='document':
   meta=read(ROOT/'data'/id/'job.json',{})
   if not meta:send(h,{'error':'文件不存在'},404);return True
   library=meta.get('library','default');docs=[id]
  else:
   library=id
   if library not in {r['id'] for r in libraries()}:send(h,{'error':'知识库不存在'},404);return True
   docs=[r['id'] for r in catalog() if r.get('library','default')==library and r.get('is_latest',True)]
  if not (ROOT/'library_graphs'/library/'knowledge.sqlite3').exists():send(h,{'error':'库级图谱正在迁移，请稍后查看'},409);return True
  data=library_graph.summary(library,docs);data.update(scope='document' if parts[1]=='document' else 'library');send(h,data);return True
 return _get_before_library_graph(h)

_catalog_before_library_ready=catalog
def catalog():
 rows=_catalog_before_library_ready();indexed={}
 for row in rows:
  if row.get('graph',{}).get('status')!='complete':continue
  library=row.get('library','default')
  if library not in indexed:
   path=ROOT/'library_graphs'/library/'knowledge.sqlite3';found={}
   if path.exists():
    try:
     c=sqlite3.connect(path,timeout=5);found=dict(c.execute('SELECT doc,fingerprint FROM documents'));c.close()
    except sqlite3.Error:pass
   indexed[library]=found
  g=read(ROOT/'data'/row['id']/'graph.json',{})
  expected=g.get('fingerprint','')+'|'+str(g.get('completed_at'))
  if indexed[library].get(row['id'])!=expected:row['graph']['status']='syncing';row['pipeline_complete']=False
 return rows

_get_before_library_vectors=handle_get
def handle_get(h):
 parts=urlsplit(h.path).path.strip('/').split('/')
 if len(parts)==4 and parts[:2]==['api','libraries'] and parts[3]=='vectors':
  id=parts[2]
  if id not in {r['id'] for r in libraries()}:send(h,{'error':'请选择具体知识库'},404);return True
  import library_graph,struct,math
  c=library_graph.db(id)
  try:
   docs=[r['id'] for r in catalog() if r.get('library','default')==id and r.get('is_latest',True)];library_graph.allowed(c,docs);indexes=[]
   for kind,label in [('chunk','文档块'),('entity','实体'),('relation','关系')]:
    count=c.execute('SELECT count(*) FROM vectors JOIN allowed USING(doc) WHERE kind=?',(kind,)).fetchone()[0];row=c.execute('SELECT dimension,vector FROM vectors JOIN allowed USING(doc) WHERE kind=? LIMIT 1',(kind,)).fetchone();dim=row[0] if row else 0;sample=[]
    if row:
     width=len(row[1])//dim
     if width in (2,4):sample=list(struct.unpack('<'+('e' if width==2 else 'f')*min(dim,32),row[1][:min(dim,32)*width]))
    indexes.append({'type':label,'count':count,'dimensions':dim,'preview_dimensions':len(sample),'first_vector_prefix':[round(v,7) for v in sample if math.isfinite(v)]})
   send(h,{'model':'bge-m3:latest','indexes':indexes,'note':'当前知识库的来源向量；每条向量保留文档ID。展示样本前32维。'})
  finally:c.close()
  return True
 return _get_before_library_vectors(h)
_post_before_library_rebuild=handle_post
def handle_post(h):
 parts=urlsplit(h.path).path.strip('/').split('/')
 if len(parts)==4 and parts[:2]==['api','libraries'] and parts[3]=='rebuild-graph':
  id=parts[2]
  if id not in {r['id'] for r in libraries()}:send(h,{'error':'请选择具体知识库'},404);return True
  import library_graph
  marker=ROOT/'library_graphs'/id/'rebuild.json';marker.parent.mkdir(parents=True,exist_ok=True)
  with LOCK:
   if read(marker,{}).get('status')=='running':send(h,{'error':'此库正在重建，请稍候'},409);return True
   marker.write_text(json.dumps({'status':'running','started_at':time.time()}))
  def rebuild():
   try:
    count=0;queued=0
    for job in (ROOT/'data').glob('*'):
     meta=read(job/'job.json',{});g=read(job/'graph.json',{}) or {}
     if meta.get('library','default')!=id:continue
     if g.get('status')=='complete':library_graph.sync_document(job,force=True);count+=1
     elif g.get('status')=='failed':
      g.update(status='queued',attempts=0,error='');(job/'graph.json').write_text(json.dumps(g));queued+=1
    marker.write_text(json.dumps({'status':'complete','documents':count,'retry_queued':queued,'completed_at':time.time()}))
   except Exception as e:marker.write_text(json.dumps({'status':'failed','error':str(e)}))
  threading.Thread(target=rebuild,daemon=True).start();send(h,{'ok':True,'message':'已启动库图谱重建：复用已有抽取与向量，失败文件重新排队'});return True
 return _post_before_library_rebuild(h)

_catalog_before_empty_separation=catalog
def catalog():
 rows=_catalog_before_empty_separation()
 for row in rows:
  if row.get('blank') or row.get('graph',{}).get('status')=='not_applicable':row['pipeline_complete']=False;row['excluded_blank']=True
 return rows

_get_before_library_results=handle_get
def handle_get(h):
 if urlsplit(h.path).path=='/api/knowledge-results':
  import library_graph
  rows=catalog();out=[]
  for lib in libraries():
   docs=[r for r in rows if r.get('library','default')==lib['id'] and r.get('is_latest',True)]
   if lib['id']=='default' and not docs:continue
   ids=[r['id'] for r in docs];stats={'total_nodes':0,'total_edges':0,'vectors':{}}
   if (ROOT/'library_graphs'/lib['id']/'knowledge.sqlite3').exists():stats=library_graph.summary(lib['id'],ids,limit=0)
   out.append({'id':lib['id'],'name':lib['name'],'documents':len(docs),'parsed':sum(r.get('status')=='complete' for r in docs),'ready':sum(bool(r.get('pipeline_complete')) for r in docs),'processing':sum(r.get('graph',{}).get('status')=='building' for r in docs),'failed':sum(r.get('graph',{}).get('status')=='failed' for r in docs),'nodes':stats.get('total_nodes',0),'edges':stats.get('total_edges',0),'vectors':stats.get('vectors',{})})
  send(h,out);return True
 return _get_before_library_results(h)

_catalog_before_blank_done=catalog
def catalog():
 rows=_catalog_before_blank_done()
 for r in rows:
  if r.get('blank') or r.get('excluded_blank'):r['pipeline_complete']=True;r['processing_complete']=True
 return rows
