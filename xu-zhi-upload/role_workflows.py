import sys
"""Account-persistent role workspaces using the existing scoped evidence QA pipeline."""
from pathlib import Path
from urllib.parse import urlsplit,parse_qs
import json,time,uuid,re,threading,http.client,os
import auth
ROOT=Path(__file__).resolve().parent
LOCK=threading.RLock()
PROMPTS={
'quiz':'你是学习辅导员。根据所选资料围绕主题生成3道练习，包含理解题、应用题和一道综合题。标明题号、题目和考查知识点，不要给出答案或解析，以便用户先作答。每题标注文档引用。题目必须能依据所选资料作答，不能凭常识补出资料没有的考点。',
'compare':'你是科研文献分析助手。逐篇阅读所选资料，输出Markdown文献对比表：文献、研究问题、方法、数据与实验、主要结果、局限和引用依据。未披露的信息写未说明，不捏造指标或将推测写成论文结论。表格后给出共性、分歧、可验证的研究问题和下一步阅读建议。',
'checklist':'你是业务资料分析助手。把所选资料中明确的交付、技术、验收或规程要求整理为可核对清单，每项必须以“- [ ] ”开头，写明检查内容、已知的阈值或交付物、原文依据编号。责任人、时间、参数未说明就写未说明，不擅自编造合规要求。最后列出需要用户补充或人工核验的事项。'}
def read(p,default=None):
 try:return json.loads(p.read_text())
 except (OSError,ValueError):return default

def write(p,v):
 t=p.with_suffix('.tmp');t.write_text(json.dumps(v,ensure_ascii=False),encoding='utf-8');t.replace(p)
def answer(id):return read(ROOT/'answers'/id/'answer.json',{'status':'queued'})
def ask(h,payload):
 c=http.client.HTTPConnection('127.0.0.1',int(os.environ.get('UPLOAD_PORT','8765')),timeout=30)
 try:
  c.request('POST','/api/ask',body=json.dumps(payload).encode(),headers={'Cookie':h.headers.get('Cookie',''),'Content-Type':'application/json'});r=c.getresponse();body=r.read()
  if r.status!=202:raise ValueError('无法开始任务，请确认所选文件已解析完成')
  return json.loads(body)['id']
 finally:c.close()
def handle(h):
 path=urlsplit(h.path).path
 if not path.startswith('/api/role-tasks'):return False
 user=auth.session(h)
 if not user:auth.reply(h,{'error':'请先登录'},401);return True
 base=ROOT/'role_tasks'/str(user[0]);base.mkdir(parents=True,exist_ok=True);parts=path.strip('/').split('/');task=None;file=None
 if len(parts)>2:
  id=parts[2]
  if not re.fullmatch('[a-f0-9]{32}',id):auth.reply(h,{'error':'无效任务'},400);return True
  file=base/(id+'.json');task=read(file)
  if not task:auth.reply(h,{'error':'任务不存在'},404);return True
 try:
  if h.command=='GET':
   if task:
    a=answer(task['answer_id']);task['answer']=a;task['items']=re.findall(r'^\s*[-*]\s*\[\s*\]\s*(.+)$',a.get('answer',''),re.M)
    if task.get('grade_id'):task['grade']=answer(task['grade_id'])
    auth.reply(h,task)
   else:
    rows=[read(p) for p in base.glob('*.json')];auth.reply(h,sorted([r for r in rows if r],key=lambda r:r['created'],reverse=True))
   return True
  if h.command!='POST':raise ValueError('方法不支持')
  size=int(h.headers.get('Content-Length',0))
  if not 0<size<=24000:raise ValueError('请求过大')
  data=json.loads(h.rfile.read(size))
  if task and parts[-1]=='checks':
   checks=data.get('checks',[])
   if not isinstance(checks,list) or len(checks)>1000 or any(not isinstance(i,int) or not 0<=i<1000 for i in checks):raise ValueError('无效检查项')
   with LOCK:
    current=read(file);current['checks']=checks;write(file,current)
   auth.reply(h,{'ok':True});return True
  if task and parts[-1]=='notes':
   note=str(data.get('note',''))
   if len(note)>4000:raise ValueError('笔记请控制在4000字内')
   task['review_note']=note;write(file,task);auth.reply(h,{'ok':True});return True
  if task and parts[-1]=='grade':
   if task['mode']!='quiz' or answer(task['answer_id']).get('status')!='complete':raise ValueError('请先等待题目生成完成')
   response=str(data.get('response','')).strip()
   if not response or len(response)>2500:raise ValueError('请输入2500字以内的答案')
   if task.get('grade_id') and answer(task['grade_id']).get('status') in ('queued','answering'):raise ValueError('正在批改，请稍候')
   question='用户已完成上轮练习。逐题评价以下作答，给出正确或需改进之处、解释、对应知识点和原文引用。评分仅为学习参考；资料不足时明确说明。用户作答：\n'+response
   id=ask(h,{'question':question,'documents':task['documents'],'parent_id':task['answer_id']});task.update(grade_id=id,response=response);write(file,task);auth.reply(h,task,202);return True
  if task:raise ValueError('无效操作')
  mode=data.get('mode');topic=str(data.get('topic','')).strip();docs=data.get('documents')
  if mode not in PROMPTS or len(topic)>600:raise ValueError('无效任务或主题过长')
  if not isinstance(docs,list) or not docs or len(docs)>100 or any(not isinstance(d,str) or not re.fullmatch('[a-f0-9]{32}',d) for d in docs):raise ValueError('请选择1至100份资料')
  if mode=='compare' and len(set(docs))<2:raise ValueError('文献对比至少选择两份资料')
  for doc in docs:
   if read(ROOT/'data'/doc/'status.json',{}).get('status')!='complete' or (ROOT/'data'/doc/'blank.json').exists():raise ValueError('所选资料尚未完成解析或为空白')
  id=uuid.uuid4().hex;aid=ask(h,{'question':PROMPTS[mode]+'\n主题：'+(topic or '根据所选资料确定主题'),'documents':list(dict.fromkeys(docs))})
  record={'id':id,'mode':mode,'topic':topic,'documents':list(dict.fromkeys(docs)),'answer_id':aid,'created':time.time(),'checks':[]};write(base/(id+'.json'),record);auth.reply(h,record,202);return True
 except (ValueError,TypeError,KeyError) as e:auth.reply(h,{'error':str(e)},400);return True
 except (OSError,http.client.HTTPException):auth.reply(h,{'error':'任务服务暂时不可用，请稍后重试'},503);return True
