import sys
"""One SQLite knowledge graph per library; every fact/vector retains document evidence."""
from pathlib import Path
import sqlite3,json,hashlib,base64,xml.etree.ElementTree as ET,time
ROOT=Path(__file__).resolve().parent
SCHEMA='''CREATE TABLE IF NOT EXISTS documents(doc TEXT PRIMARY KEY,fingerprint TEXT,updated REAL);CREATE TABLE IF NOT EXISTS entities(key TEXT PRIMARY KEY,name TEXT,type TEXT);CREATE TABLE IF NOT EXISTS facts(doc TEXT,kind TEXT,row_id TEXT,source TEXT,target TEXT,description TEXT,source_ids TEXT,PRIMARY KEY(doc,kind,row_id));CREATE TABLE IF NOT EXISTS vectors(doc TEXT,kind TEXT,row_id TEXT,content TEXT,source_ids TEXT,source TEXT,target TEXT,dimension INTEGER,vector BLOB,PRIMARY KEY(doc,kind,row_id));CREATE TABLE IF NOT EXISTS chunks(doc TEXT,id TEXT,content TEXT,PRIMARY KEY(doc,id));CREATE INDEX IF NOT EXISTS vector_scope ON vectors(doc,kind);CREATE INDEX IF NOT EXISTS facts_scope ON facts(doc,source,target);'''
def read(p,default=None):
 try:return json.loads(Path(p).read_text(encoding='utf-8'))
 except (OSError,ValueError):return default

def db(library):
 if library!='default' and (len(library)!=32 or any(c not in '0123456789abcdef' for c in library)):raise ValueError('无效知识库')
 p=ROOT/'library_graphs'/library;p.mkdir(parents=True,exist_ok=True);c=sqlite3.connect(p/'knowledge.sqlite3',timeout=60);c.execute('PRAGMA journal_mode=WAL');c.executescript(SCHEMA);return c

def key(name,typ='UNKNOWN'):return hashlib.sha256((name.strip().casefold()+'\n'+typ.strip().casefold()).encode()).hexdigest()
def sync_document(job,force=False):
 meta=read(job/'job.json',{});g=read(job/'graph.json',{})
 if not meta or g.get('status')!='complete':return False
 work=Path(g.get('workspace','')).resolve()
 if not work.is_relative_to((job/'knowledge').resolve()):raise ValueError('无效抽取目录')
 fingerprint=g.get('fingerprint','')+'|'+str(g.get('completed_at'))
 library=meta.get('library','default');c=db(library)
 try:
  if not force and c.execute('SELECT fingerprint FROM documents WHERE doc=?',(job.name,)).fetchone()==(fingerprint,):return False
  ns={'g':'http://graphml.graphdrawing.org/xmlns'};tree=ET.parse(next(work.glob('*.graphml')));keys={x.attrib['id']:x.attrib.get('attr.name','') for x in tree.findall('g:key',ns)};names={};entities=[];facts=[]
  def attrs(x):return {keys.get(d.attrib['key'],''):d.text or '' for d in x.findall('g:data',ns)}
  for n in tree.findall('.//g:node',ns):
   a=attrs(n);name=n.attrib['id'];typ=a.get('entity_type','UNKNOWN');k=key(name,typ);names[name]=k;entities.append((k,name,typ));facts.append((job.name,'entity',name,k,'',a.get('description',''),a.get('source_id','')))
  for i,e in enumerate(tree.findall('.//g:edge',ns)):
   a=attrs(e);facts.append((job.name,'relation',str(i),names.get(e.attrib['source'],key(e.attrib['source'])),names.get(e.attrib['target'],key(e.attrib['target'])),a.get('description',''),a.get('source_id','')))
  vectors=[]
  for filename,kind in [('vdb_chunks.json','chunk'),('vdb_entities.json','entity'),('vdb_relationships.json','relation')]:
   data=read(work/filename,{});entries=data.get('data',[]);dim=int(data.get('embedding_dim',0));raw=base64.b64decode(data.get('matrix',''));width=len(raw)//max(1,len(entries)*dim)
   if entries and (width not in (2,4) or len(raw)!=len(entries)*dim*width):raise ValueError('向量矩阵长度不匹配')
   for i,e in enumerate(entries):
    source=names.get(e.get('entity_name',e.get('src_id','')),'');target=names.get(e.get('tgt_id',''),'');sources=e.get('source_id',e.get('__id__','') if kind=='chunk' else '')
    vectors.append((job.name,kind,e['__id__'],e.get('content',''),sources,source,target,dim,raw[i*dim*width:(i+1)*dim*width]))
  chunks=read(work/'kv_store_text_chunks.json',{})
  with c:
   for t in ('facts','vectors','chunks','documents'):c.execute('DELETE FROM '+t+' WHERE '+('doc' if t!='documents' else 'doc')+'=?',(job.name,))
   c.executemany('INSERT OR IGNORE INTO entities VALUES(?,?,?)',entities);c.executemany('INSERT INTO facts VALUES(?,?,?,?,?,?,?)',facts);c.executemany('INSERT INTO vectors VALUES(?,?,?,?,?,?,?,?,?)',vectors);c.executemany('INSERT INTO chunks VALUES(?,?,?)',[(job.name,k,v.get('content','')) for k,v in chunks.items()]);c.execute('INSERT INTO documents VALUES(?,?,?)',(job.name,fingerprint,time.time()))
  return True
 finally:c.close()

def summary(library,selected=None,limit=120):
 c=db(library)
 try:
  docs=selected if selected is not None else [x[0] for x in c.execute('SELECT doc FROM documents')]
  allowed(c,docs)
  nodes=c.execute('SELECT DISTINCT e.key,e.name,e.type FROM entities e JOIN facts f ON f.source=e.key OR f.target=e.key JOIN allowed a ON a.doc=f.doc LIMIT ?',(limit,)).fetchall()
  edges=c.execute("SELECT DISTINCT f.source,f.target FROM allowed a CROSS JOIN facts f INDEXED BY facts_scope WHERE f.doc=a.doc AND f.kind='relation'").fetchall();ids={x[0] for x in nodes}
  total_nodes=c.execute('SELECT count(DISTINCT e.key) FROM entities e JOIN facts f ON f.source=e.key OR f.target=e.key JOIN allowed a ON a.doc=f.doc').fetchone()[0]
  total_edges=c.execute("SELECT count(*) FROM (SELECT DISTINCT source,target FROM facts JOIN allowed USING(doc) WHERE kind='relation')").fetchone()[0]
  return {'total_nodes':total_nodes,'total_edges':total_edges,'nodes':[{'id':k,'name':n,'description':t} for k,n,t in nodes],'edges':[{'source':a,'target':b} for a,b in edges if a in ids and b in ids],'documents':len(docs),'vectors':dict(c.execute('SELECT kind,count(*) FROM vectors JOIN allowed USING(doc) GROUP BY kind')),'limited':len(nodes)>=limit}
 finally:c.close()
def allowed(c,docs):
 c.execute('CREATE TEMP TABLE allowed(doc TEXT PRIMARY KEY)');c.executemany('INSERT OR IGNORE INTO allowed VALUES(?)',[(d,) for d in docs])

def retrieve(library,docs,query_vector,question):
 import numpy as np,re
 c=db(library);scores={};names={};supports={};ready=[]
 try:
  allowed(c,docs);ready=[x[0] for x in c.execute('SELECT doc FROM documents JOIN allowed USING(doc)')]
  rows=c.execute('SELECT v.doc,v.kind,v.content,v.source_ids,v.source,v.target,v.dimension,v.vector FROM allowed a CROSS JOIN vectors v INDEXED BY vector_scope WHERE v.doc=a.doc');ranked=[]
  terms=set(re.findall(r'[a-z0-9]{2,}|[\u4e00-\u9fff]{2}',question.lower()))
  for doc,kind,content,source_ids,source,target,dim,raw in rows:
   if query_vector is not None and dim==len(query_vector):
    v=np.frombuffer(raw,dtype='<f2' if len(raw)==dim*2 else '<f4');score=float(v@query_vector/max(float(np.linalg.norm(v)),1e-12))
   else:score=len(terms&set(re.findall(r'[a-z0-9]{2,}|[\u4e00-\u9fff]{2}',content.lower())))
   if score>=(0.2 if query_vector is not None else 1):ranked.append((score,doc,kind,source_ids,source,target))
  chosen=[]
  for kind in ('chunk','entity','relation'):chosen.extend(sorted([r for r in ranked if r[2]==kind],reverse=True)[:24])
  seeds=set()
  for score,doc,kind,source_ids,source,target in chosen:
   seeds.update(k for k in (source,target) if k)
   for chunk_id in source_ids.split('<SEP>'):
    row=c.execute('SELECT content FROM chunks WHERE doc=? AND id=?',(doc,chunk_id)).fetchone()
    if row:supports.setdefault(doc,[]).append(row[0].lower())
  # Expand a shared library entity across selected documents only.
  for doc,source,target,description,source_ids in c.execute("SELECT f.doc,f.source,f.target,f.description,f.source_ids FROM allowed a CROSS JOIN facts f INDEXED BY facts_scope WHERE f.doc=a.doc AND f.kind='relation'"):
   if source not in seeds and target not in seeds:continue
   for k in (source,target):
    row=c.execute('SELECT name FROM entities WHERE key=?',(k,)).fetchone()
    if row:names.setdefault(doc,set()).add(row[0])
   for chunk_id in source_ids.split('<SEP>'):
    row=c.execute('SELECT content FROM chunks WHERE doc=? AND id=?',(doc,chunk_id)).fetchone()
    if row:supports.setdefault(doc,[]).append(row[0].lower())
  return supports,names,ready
 finally:c.close()
