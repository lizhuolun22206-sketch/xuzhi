import sys,os,time,json
from pathlib import Path
from collections import Counter
os.environ['PADDLE_PDX_MODEL_SOURCE']='BOS';os.environ['PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK']='True'
from paddleocr import PaddleOCRVL
def load_pipeline():
 return PaddleOCRVL(device=os.getenv('PADDLE_DEVICE','cpu'))
def parse_document(source,out,pipeline):
 source=Path(source);out=Path(out);out.mkdir(parents=True,exist_ok=True)
 started=time.time();blocks=[];pages=0
 for result in pipeline.predict(str(source)):
  result.save_to_json(save_path=out);result.save_to_markdown(save_path=out);pages+=1;print('page',pages,flush=True)
 for file in sorted(out.glob('*_res.json')):
  data=json.loads(file.read_text());page=data.get('page_index',0)
  for b in data.get('parsing_res_list',[]):
   label=b.get('block_label','text');content=b.get('block_content','')
   if label in ('header','footer','number','aside_text'):continue
   block={'type':'text','text':content,'page_idx':page,'bbox':b.get('block_bbox')}
   if label=='table':block.update(type='table',table_body=content)
   elif label in ('formula','display_formula','inline_formula','equation'):block.update(type='equation',latex=content)
   elif label in ('image','chart','figure'):
    block.update(type='image',image_caption=content)
    try:
     import pypdfium2 as pdfium
     from PIL import Image
     doc=pdfium.PdfDocument(str(source));bitmap=doc[page].render(scale=2);image=bitmap.to_pil();box=b.get('block_bbox')
     if box:
      sx=image.width/data['width'];sy=image.height/data['height'];crop=image.crop((int(box[0]*sx),int(box[1]*sy),int(box[2]*sx),int(box[3]*sy)));target=out/f'image_{page}_{b.get("block_id",len(blocks))}.png';crop.save(target);block['img_path']=str(target)
     doc.close()
    except Exception as exc: print('image crop:',exc,flush=True)
   blocks.append(block)
 (out/'result.json').write_text(json.dumps(blocks,ensure_ascii=False,indent=2),encoding='utf-8')
 report={'pages':pages,'seconds':round(time.time()-started,2),'blocks':len(blocks),'types':dict(Counter(b['type'] for b in blocks))}
 (out/'benchmark.json').write_text(json.dumps(report));print(json.dumps(report),flush=True)
 return report

if __name__=='__main__':parse_document(Path(sys.argv[1]),Path(sys.argv[2]),load_pipeline())
