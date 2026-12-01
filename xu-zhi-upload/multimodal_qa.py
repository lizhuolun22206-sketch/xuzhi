import sys
"""Bounded source media for selected, screened evidence pages."""
import json,base64,io,re
from pathlib import Path
from PIL import Image
ROOT=Path(__file__).resolve().parent

def attach(sources):
 images=[]
 for src in sources:
  src['media']=[];doc=(ROOT/'data'/src['document']).resolve()
  try:blocks=json.loads((doc/'result.json').read_text())
  except (OSError,ValueError):continue
  for b in blocks:
   if int(b.get('page_idx',0))+1!=src['page']:continue
   kind=b.get('type');caption=' '.join(str(b.get(k,'')) for k in ('image_caption','table_caption','text','latex'))[:2500]
   media={'type':kind,'caption':caption,'page':src['page']}
   if kind=='table':media['html']=str(b.get('table_body',''))[:25000]
   if kind=='equation':media['latex']=str(b.get('latex') or b.get('text',''))[:6000]
   path=b.get('img_path')
   if path and kind in ('image','table','equation'):
    p=Path(path);p=p if p.is_absolute() else doc/p
    try:
     p=p.resolve()
     if not p.is_relative_to(doc) or p.stat().st_size>20000000:continue
     with Image.open(p) as im:
      im=im.convert('RGB');im.thumbnail((1400,1400));buf=io.BytesIO();im.save(buf,format='JPEG',quality=85)
     media['image']='data:image/jpeg;base64,'+base64.b64encode(buf.getvalue()).decode()
     if len(images)<6:images.append((src['number'],media['image']))
    except (OSError,ValueError):pass
   if kind in ('image','table','equation') and (media.get('image') or media.get('html') or media.get('latex')):
    if len(src['media'])<8:src['media'].append(media)
 return images

def enrich(payload,images):
 if not images:return
 msg=payload['messages'][-1];msg['content']=[{'type':'text','text':msg['content']+'\n以下图片来自已筛选的引用页。结合原图回答，图像不能辨认时明确说明。区分原文插图和你自己的推断。'}]+[part for n,url in images for part in ({'type':'text','text':'引用['+str(n)+']的原图'}, {'type':'image_url','image_url':{'url':url}})]
