import sys
"""Durable task notifications with per-account read cursor and paged history."""
from pathlib import Path
import sqlite3,json,time,threading,logging
from contextlib import contextmanager
from urllib.parse import urlsplit,parse_qs
import auth
ROOT=Path(__file__).resolve().parent
DB=ROOT/'notifications.sqlite3'
LOCK=threading.RLock()
SCAN_TIMES={}
@contextmanager
def database():
 c=sqlite3.connect(DB,timeout=20)
 try:
  with c:
   c.execute('CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT,event_key TEXT UNIQUE,title TEXT,body TEXT,view TEXT,level TEXT,time REAL,user_id INTEGER DEFAULT 0)')
   c.execute('CREATE TABLE IF NOT EXISTS readers(user_id INTEGER PRIMARY KEY,through_id INTEGER NOT NULL)')
   yield c
 finally:c.close()
def record(key,title,body,view,level='info',timestamp=None,user_id=0):
 with LOCK,database() as c:
  c.execute('INSERT OR IGNORE INTO events(event_key,title,body,view,level,time,user_id) VALUES(?,?,?,?,?,?,?)',(key,title,body[:2200],view,level,timestamp or time.time(),user_id))
def observe_job(folder):
 try:
  m=json.loads((folder/'job.json').read_text());p=folder/'status.json';s=json.loads(p.read_text());name=m['original_name']
  record(folder.name,'文件上传完成',name+' 已保存到服务器。','upload',timestamp=m.get('uploaded_at',(folder/'job.json').stat().st_mtime))
  status=s.get('status')
  if status in ('complete','failed'):
   stamp=s.get('completed_at',p.stat().st_mtime)
   record(folder.name+'-'+status+'-'+str(round(stamp,3)),'文档解析完成' if status=='complete' else '文档解析失败',name+'：'+(s.get('message','可查看结果或提问。') if status=='complete' else s.get('error','请查看任务详情')),'results','info' if status=='complete' else 'error',stamp)
 except (OSError,ValueError,KeyError):pass
def observe_answer(folder):
 try:
  p=folder/'answer.json';s=json.loads(p.read_text());req=json.loads((folder/'request.json').read_text());status=s.get('status')
  if status not in ('complete','failed','cancelled'):return
  record(folder.name+'-answer-'+status,'回答已生成' if status=='complete' else '回答已停止' if status=='cancelled' else '回答未完成',req.get('question','')+'：'+('可前往知识问答查看。' if status=='complete' else s.get('error','已停止生成')),'qa','error' if status=='failed' else 'info',p.stat().st_mtime)
 except (OSError,ValueError,KeyError):pass
def observe_graph(folder):
 try:
  p=folder/'graph.json';g=json.loads(p.read_text());m=json.loads((folder/'job.json').read_text());status=g.get('status')
  if status not in ('complete','failed'):return
  stamp=g.get('completed_at',g.get('failed_at',p.stat().st_mtime))
  record(folder.name+'-graph-'+status+'-'+str(stamp),'知识图谱构建完成' if status=='complete' else '知识图谱构建未完成',m['original_name']+'：'+(str(g.get('nodes',0))+'实体 / '+str(g.get('edges',0))+'关系；可用于限定范围图谱检索。' if status=='complete' else g.get('error','后台将按规则重试')),'results','info' if status=='complete' else 'error',stamp)
 except (OSError,ValueError,KeyError):pass
def scan():
 with LOCK:
  live=set()
  for directory,filename,observe in [('data','status.json',observe_job),('answers','answer.json',observe_answer),('data','graph.json',observe_graph)]:
   for folder in (ROOT/directory).glob('*'):
    p=folder/filename
    try:stamp=p.stat().st_mtime_ns
    except OSError:continue
    key=str(p);live.add(key)
    if SCAN_TIMES.get(key)!=stamp:observe(folder);SCAN_TIMES[key]=stamp
  for key in list(SCAN_TIMES):
   if key not in live:del SCAN_TIMES[key]
def monitor():
 while True:
  try:scan()
  except Exception:logging.exception('notification scan failed')
  time.sleep(5)
def handle(h):
 path=urlsplit(h.path).path
 if path not in ('/api/notifications','/api/notifications/read','/api/notifications/client'):return False
 user=auth.session(h)
 if not user:auth.reply(h,{'error':'请先登录'},401);return True
 uid=user[0]
 if path=='/api/notifications' and h.command=='GET':
  q=parse_qs(urlsplit(h.path).query)
  try:before=max(0,int(q.get('before',['0'])[0]));limit=min(100,max(1,int(q.get('limit',['100'])[0])))
  except ValueError:auth.reply(h,{'error':'分页参数错误'},400);return True
  with database() as c:
   cursor=c.execute('SELECT through_id FROM readers WHERE user_id=?',(uid,)).fetchone();cursor=cursor[0] if cursor else 0
   total,unread,failed,maxid=c.execute("SELECT count(*),coalesce(sum(id>?),0),coalesce(sum(id>? AND level='error'),0),coalesce(max(id),0) FROM events WHERE user_id IN (0,?)",(cursor,cursor,uid)).fetchone()
   rows=c.execute('SELECT id,event_key,title,body,view,level,time FROM events WHERE user_id IN (0,?) AND (?=0 OR id<?) ORDER BY id DESC LIMIT ?',(uid,before,before,limit+1)).fetchall()
  items=[dict(id=r[0],key=r[1],title=r[2],body=r[3],view=r[4],level=r[5],time=r[6]*1000,read=r[0]<=cursor) for r in rows[:limit]]
  auth.reply(h,dict(items=items,unread=unread,failures=failed,total=total,max_id=maxid,has_more=len(rows)>limit));return True
 if h.command=='POST':
  try:
   size=int(h.headers.get('Content-Length','0'))
   if not 0<size<=16384:raise ValueError('请求过大')
   data=json.loads(h.rfile.read(size))
   if path.endswith('/read'):
    through=max(0,int(data['through']))
    with LOCK,database() as c:
     ceiling=c.execute('SELECT coalesce(max(id),0) FROM events WHERE user_id IN (0,?)',(uid,)).fetchone()[0];through=min(through,ceiling)
     c.execute('INSERT INTO readers VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET through_id=max(through_id,excluded.through_id)',(uid,through))
   elif path.endswith('/client'):
    title=str(data['title'])[:100];body=str(data['body'])[:2200];view=data.get('view','upload')
    if view not in ('upload','results','qa'):raise ValueError('无效通知')
    record('client-'+str(uid)+'-'+str(data['key'])[:180],title,body,view,'error' if data.get('level')=='error' else 'info',user_id=uid)
   else:raise ValueError('不支持的请求')
   auth.reply(h,{'ok':True})
  except (ValueError,KeyError,TypeError):auth.reply(h,{'error':'通知参数无效'},400)
  return True
 auth.reply(h,{'error':'方法不支持'},405);return True
