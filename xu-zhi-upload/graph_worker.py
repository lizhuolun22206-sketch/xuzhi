"""Build original RAG-Anything/LightRAG indexes in document-isolated workspaces."""
import sys,json,os,asyncio,hashlib,time
from pathlib import Path
from dotenv import load_dotenv
ROOT=Path(__file__).resolve().parent
load_dotenv(Path(__file__).resolve().parent.parent/'.env')
sys.path.insert(0,str(Path(__file__).resolve().parent.parent/'rag_yupei'))
import features

def save(job,**values):
 p=job/'graph.json';v=features.read(p,{}) or {};v.update(values);t=job/'graph.tmp';t.write_text(json.dumps(v,ensure_ascii=False),encoding='utf-8');t.replace(p)
async def build(job):
 import numpy as np
 from raganything import RAGAnything,RAGAnythingConfig
 from raganything.parser import register_parser
 from examples.oxr_parser import OXRAPIParser
 register_parser('oxr',OXRAPIParser)
 from lightrag.utils import EmbeddingFunc
 from lightrag.llm.openai import openai_complete_if_cache
 model=os.getenv('LLM_MODEL','qwen3:8b');host=os.getenv('GRAPH_LLM_HOST','http://127.0.0.1:11434/v1');key=os.getenv('LLM_BINDING_API_KEY','ollama')
 model_gate=asyncio.Semaphore(1)
 async def llm(prompt,system_prompt=None,history_messages=None,**kwargs):
  import urllib.request
  messages=([{'role':'system','content':system_prompt}] if system_prompt else [])+list(history_messages or [])+[{'role':'user','content':prompt}]
  def call():
   import urllib.request
   for allowance in (4096,8192,12288):
    payload={'model':model,'messages':messages,'stream':False,'think':False,'options':{'num_ctx':24576,'num_predict':allowance,'temperature':0},'keep_alive':'10m'}
    req=urllib.request.Request(host.rstrip('/').removesuffix('/v1')+'/api/chat',data=json.dumps(payload).encode(),headers={'Content-Type':'application/json','Authorization':'Bearer '+key})
    with urllib.request.urlopen(req,timeout=900) as response:data=json.load(response)
    if data.get('done_reason')!='length':return data['message']['content']
    print('实体关系输出达到上限，自动扩大额度重试：'+str(allowance),flush=True)
   raise RuntimeError('扩大输出额度后仍被截断，已保留成功分段等待重试')
  async with model_gate:
   return await asyncio.to_thread(call)
 async def vision(prompt,system_prompt=None,history_messages=None,image_data=None,messages=None,**kwargs):
  import urllib.request
  if not messages:messages=([{'role':'system','content':system_prompt}] if system_prompt else [])+[{'role':'user','content':prompt,**({'images':[image_data]} if image_data else {})}]
  converted=[]
  for message in messages:
   if not message:continue
   m=dict(message)
   if isinstance(m.get('content'),list):
    parts=m['content'];m['content']='\n'.join(p.get('text','') for p in parts if p.get('type')=='text');m['images']=[p['image_url']['url'].split(',',1)[-1] for p in parts if p.get('type')=='image_url']
   converted.append(m)
  def call():
   payload={'model':os.getenv('VISION_MODEL',model),'messages':converted,'stream':False,'think':False,'options':{'num_ctx':8192,'num_predict':4096,'temperature':0},'keep_alive':'10m'}
   req=urllib.request.Request(host.rstrip('/').removesuffix('/v1')+'/api/chat',data=json.dumps(payload).encode(),headers={'Content-Type':'application/json','Authorization':'Bearer '+key})
   with urllib.request.urlopen(req,timeout=900) as response:data=json.load(response)
   if data.get('done_reason')=='length':raise RuntimeError('模型输出达到长度上限，未将截断抽取标记成功')
   return data['message']['content']
  async with model_gate:
   return await asyncio.to_thread(call)
 async def embed(texts):
  rows=[]
  for start in range(0,len(texts),4):
   rows.extend(await asyncio.to_thread(features.embed,texts[start:start+4]))
  return np.asarray(rows,dtype=np.float32)
 fingerprint=hashlib.sha256((job/'result.json').read_bytes()).hexdigest();settings=features.read(job/'graph.json',{});chunk_size=int(settings.get('chunk_size',1200));revision=settings.get('rebuild_revision','')+('-c'+str(chunk_size) if chunk_size!=1200 else '');work=job/'knowledge'/(fingerprint[:16]+('-'+revision if revision else ''));work.mkdir(parents=True,exist_ok=True)
 blocks=json.loads((job/'result.json').read_text());meta=features.read(job/'job.json',{})
 save(job,status='building',stage='entities_relations_vectors',started_at=time.time(),fingerprint=fingerprint,workspace=str(work),model=model)
 rag=RAGAnything(config=RAGAnythingConfig(parser='oxr',working_dir=str(work),enable_image_processing=True,enable_table_processing=True,enable_equation_processing=True),llm_model_func=llm,vision_model_func=vision,embedding_func=EmbeddingFunc(embedding_dim=1024,max_token_size=8192,func=embed),lightrag_kwargs={'llm_model_max_async':1,'embedding_func_max_async':1,'embedding_batch_num':4,'max_parallel_insert':1,'chunk_token_size':chunk_size,'chunk_overlap_token_size':min(100,chunk_size//4),'entity_extract_max_gleaning':0,'default_llm_timeout':960,'default_embedding_timeout':240})
 try:
  await rag.insert_content_list(content_list=blocks,file_path=meta['original_name'],doc_id=job.name,display_stats=False)
  await rag.lightrag.finalize_storages()
  import xml.etree.ElementTree as ET
  graphs=list(work.glob('*.graphml'))
  if not graphs:raise RuntimeError('图谱文件未生成')
  tree=ET.parse(graphs[0]);ns={'g':'http://graphml.graphdrawing.org/xmlns'};nodes=len(tree.findall('.//g:node',ns));edges=len(tree.findall('.//g:edge',ns))
  statuses=features.read(work/'kv_store_doc_status.json',{})
  if statuses.get(job.name,{}).get('status')!='processed':raise RuntimeError('当前文档LightRAG入库未完成')
  for name in ('vdb_entities.json','vdb_relationships.json','vdb_chunks.json'):
   if not (work/name).exists():raise RuntimeError('缺少向量索引：'+name)
  save(job,status='complete',stage='complete',completed_at=time.time(),nodes=nodes,edges=edges,error='',fingerprint=fingerprint)
  import library_graph
  library_graph.sync_document(job)
  save(job,library_graph=meta.get('library','default'))
 finally:
  try:await rag.lightrag.finalize_storages()
  except Exception:pass
if __name__=='__main__':
 job=Path(sys.argv[1]).resolve()
 import fcntl
 lock=(job/'graph-build.lock').open('w');fcntl.flock(lock,fcntl.LOCK_EX)
 try:asyncio.run(build(job))
 except Exception as e:
  current=features.read(job/'graph.json',{});size=int(current.get('chunk_size',1200))
  if ('截断' in str(e) or '长度上限' in str(e)) and size>300:
   save(job,status='queued',stage='recovering',chunk_size=size//2,attempts=0,error='',detail='模型输出超限，自动缩小文本段后重建；原解析结果保留')
  else:save(job,status='failed',error=str(e),failed_at=time.time())
  raise
