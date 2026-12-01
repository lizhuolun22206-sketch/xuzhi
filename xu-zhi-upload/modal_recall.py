import sys
"""Recall source pages with visual assets, including uncaptioned images."""
import re,json,math,pickle,os
from collections import Counter,defaultdict
from pathlib import Path
ROOT=Path(__file__).resolve().parent

def tokens(s):return set(re.findall(r'[a-z0-9]+|[\u4e00-\u9fff]',s.lower()))
def pages(ident):
 doc=ROOT/'data'/ident;p=doc/'result.json';st=p.stat();stamp=(st.st_mtime_ns,st.st_size,1);cache=ROOT/'qa-cache'/(ident+'-pages.pickle')
 try:
  with cache.open('rb') as f:old,value=pickle.load(f)
  if old==stamp:return value
 except (OSError,EOFError,ValueError,pickle.UnpicklingError):pass
 out=defaultdict(lambda:{'texts':[],'images':0,'tables':0,'equations':0})
 for b in json.loads(p.read_text()):
  v=out[int(b.get('page_idx',0))+1];kind=b.get('type');v['images']+=bool(b.get('img_path'));v['tables']+=kind=='table';v['equations']+=kind=='equation'
  text='\n'.join(str(b.get(k,'')) for k in ('text','table_body','latex','table_caption','image_caption')).strip()
  if text:v['texts'].append(text)
 value={n:{**v,'text':'\n'.join(dict.fromkeys(v['texts']))[:9000]} for n,v in out.items()};temp=cache.with_name(cache.name+'.'+str(os.getpid())+'.tmp')
 with temp.open('wb') as f:pickle.dump((stamp,value),f,protocol=5)
 temp.replace(cache);return value

def recall(question,selected):
 wants_image=bool(re.search(r'图片|原图|示意图|框架图|结构图|图像',question));wants_table=bool(re.search(r'表格|性能表|对比表',question));wants_formula=bool(re.search(r'公式|表达式',question))
 if not (wants_image or wants_table or wants_formula):return []
 q=tokens(question);docs=[]
 for ident in selected:
  try:m=json.loads((ROOT/'data'/ident/'job.json').read_text());docs.append((ident,m,tokens(Path(m['original_name']).stem)))
  except (OSError,ValueError):pass
 df=Counter(t for _,_,ts in docs for t in ts)
 def name_score(item):
  title=re.sub(r'[^a-z0-9\u4e00-\u9fff]','',Path(item[1]['original_name']).stem.lower());question_text=re.sub(r'[^a-z0-9\u4e00-\u9fff]','',question.lower());longest=0
  for width in range(2,min(16,len(title))+1):
   if any(title[start:start+width] in question_text for start in range(len(title)-width+1)):longest=width
  focus=re.search(r'(?:找到|查找|展示)([^，。；]{2,20}?)(?:示意图|框架图|结构图)',question)
  focus_text=re.sub(r'[^a-z0-9\u4e00-\u9fff]','',focus.group(1).lower()) if focus else ''
  return (1000 if len(focus_text)>=2 and focus_text in title else 0)+longest*longest*5+sum(math.log(1+len(docs)/(1+df[t])) for t in q.intersection(item[2]))
 ordered=sorted(docs,key=name_score,reverse=True);candidates=[]
 for ident,m,ts in ordered[:16]:
  ns=name_score((ident,m,ts))
  if not ns:continue
  for page,v in pages(ident).items():
   if not (wants_image and v['images'] or wants_table and v['tables'] or wants_formula and v['equations']):continue
   overlap=q.intersection(tokens(v['text']));score=sum(math.log(1+len(docs)/(1+df[t])) for t in overlap)+ns*3
   kind=('原图 '+str(v['images'])+' 张；' if v['images'] else '')+('表格 '+str(v['tables'])+' 张；' if v['tables'] else '')+('公式 '+str(v['equations'])+' 项；' if v['equations'] else '')
   text='[多模态原文页：'+kind+'图像将在回答阶段提供视觉模型核验；不能仅因图片无文字说明就判断原图不存在]\n'+v['text'][:5600]
   row=dict(document=ident,name=m['original_name'],page=page,text=text,tokens=Counter(re.findall(r'[a-z0-9]+|[\u4e00-\u9fff]',text.lower())));row['length']=sum(row['tokens'].values());candidates.append((score,row))
 result=[];perdoc=Counter()
 for _,row in sorted(candidates,key=lambda v:v[0],reverse=True):
  if perdoc[row['document']]>=2:continue
  result.append(row);perdoc[row['document']]+=1
  if len(result)>=6:break
 if result:
  primary=result[0]['document'];primary_pages=pages(primary);companions=[]
  for needed,field in ((wants_table,'tables'),(wants_formula,'equations')):
   if not needed:continue
   options=[(score,row) for score,row in candidates if row['document']==primary and primary_pages[row['page']].get(field)]
   if options:
    companion=max(options,key=lambda v:v[0])[1]
    if not any(x['document']==primary and x['page']==companion['page'] for x in result+companions):companions.append(companion)
  result=result[:1]+companions+result[1:]
 return result[:8]
