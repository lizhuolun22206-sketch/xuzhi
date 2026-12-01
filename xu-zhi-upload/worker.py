import json, sys, hashlib, time, shutil, urllib.error, logging, os
from pathlib import Path
from oxr_retry import retry_oxr, transient_error
repo = Path(__file__).resolve().parent.parent/'rag_yupei'
sys.path.insert(0, str(repo))
os.environ['PATH']=os.pathsep.join([str(Path(__file__).resolve().parent/'bin'),str(Path(sys.executable).parent),os.environ.get('PATH','')])
os.environ.setdefault('MINERU_MODEL_SOURCE','modelscope')
from raganything.parser import get_parser, register_parser
from examples.oxr_parser import OXRAPIParser
logging.basicConfig(level=logging.INFO)
def progress(stage,message,**extra):
    path=job/'status.json'
    try: previous=json.loads(path.read_text())
    except (OSError,ValueError): previous={}
    previous.update(status='parsing',stage=stage,message=message,**extra)
    tmp=job/'status.tmp';tmp.write_text(json.dumps(previous,ensure_ascii=False),encoding='utf-8');tmp.replace(path)
class ResilientOXR(OXRAPIParser):
    def parse_pdf(self,pdf_path,**kwargs):
        import math
        self.done_chunks=0
        self.total_chunks=max(1,math.ceil(self._count_pages(Path(pdf_path))/self.SPLIT_TARGET))
        return super().parse_pdf(pdf_path,**kwargs)
    def _parse_chunk(self,chunk_pdf,out_dir):
        progress('recognizing',f'OXR 正在识别第 {self.done_chunks+1}/{self.total_chunks} 个分段（包含版面分析、文字和图片提取）',completed_chunks=self.done_chunks,total_chunks=self.total_chunks)
        blocks=super()._parse_chunk(chunk_pdf,out_dir)
        self.done_chunks+=1
        progress('extracting',f'已完成 {self.done_chunks}/{self.total_chunks} 个分段',completed_chunks=self.done_chunks,total_chunks=self.total_chunks)
        return blocks
    def _http_post_form(self, *args, **kwargs):
        parent=super()._http_post_form
        return retry_oxr(lambda:parent(*args,**kwargs),progress)
register_parser('oxr', ResilientOXR)
job = Path(sys.argv[1]); root=job.parent
meta = json.loads((job/'job.json').read_text())
with Path(meta['source']).open('rb') as source_check: source_magic=source_check.read(4)
if Path(meta.get('original_name','')).name.startswith('._') or source_magic==bytes.fromhex('00051607'):
    raise ValueError('这是 macOS 附带的 AppleDouble 元数据文件，不是文档正文。请上传不带 ._ 前缀的同名文件。')
def digest(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda:f.read(1048576),b''):h.update(chunk)
    return h.hexdigest()
def cached():
    from content_reuse import reuse
    if reuse(job,meta):
        progress('cached','文件内容完全重复，已复用其他知识库的成功结果，无需再次解析')
        return True
    return False

def native_blocks(path):
    import csv, io
    suffix=path.suffix.lower()
    if suffix=='.zip':
        import zipfile,stat
        extracted=job/'unpacked';extracted.mkdir(exist_ok=True)
        if meta.get('engine') not in ('mineru','paddlevl'):meta['engine']='mineru'
        blocks=[]
        supported={'.pdf','.txt','.md','.csv','.tsv','.json','.docx','.pptx','.xlsx','.doc','.ppt','.xls','.png','.jpg','.jpeg','.webp','.bmp','.tif','.tiff','.html','.htm','.rtf','.odt','.ods','.odp','.enw'}
        with zipfile.ZipFile(path) as archive:
            entries=[e for e in archive.infolist() if not e.is_dir() and not Path(e.filename).name.startswith('._') and '__MACOSX' not in Path(e.filename).parts and Path(e.filename).suffix.lower() in supported]
            if not entries:raise ValueError('压缩包内没有可解析文档，请上传 PDF、Office、图片或文本文件')
            if len(entries)>500 or sum(e.file_size for e in entries)>2*1024**3:raise ValueError('压缩包解开后过大，请拆成较小批次')
            for number,entry in enumerate(entries,1):
                if entry.flag_bits&1:raise ValueError('压缩包已加密，请先解密后上传')
                if entry.file_size>200*1048576 or (entry.compress_size and entry.file_size/entry.compress_size>1000):raise ValueError('压缩包内文件过大或压缩比例异常')
                suffix_child=Path(entry.filename).suffix.lower();target=extracted/(str(number)+suffix_child)
                with archive.open(entry) as src,target.open('wb') as dst:shutil.copyfileobj(src,dst)
                if target.read_bytes()[:4]==bytes.fromhex('00051607'):continue
                progress('recognizing','正在解析压缩包内第 '+str(number)+'/'+str(len(entries))+' 份：'+entry.filename,completed_files=number-1,total_files=len(entries))
                checkpoint=extracted/(str(number)+'-'+str(entry.CRC)+'-'+meta['engine']+'.json')
                if checkpoint.exists():
                    child=json.loads(checkpoint.read_text(encoding='utf-8'))
                    blocks.append(dict(type='text',text='【压缩包内文件】'+entry.filename,page_idx=0,source_file=entry.filename));blocks.extend(child);continue
                if suffix_child=='.pdf':
                    import fcntl
                    engine=meta.get('engine','native');engine=engine if engine in ('mineru','paddlevl') else 'oxr'
                    if engine=='oxr':
                        with (root.parent/'oxr.lock').open('a') as lock:
                            progress('waiting','压缩包内文档等待 OXR 通道');fcntl.flock(lock,fcntl.LOCK_EX)
                            child=get_parser('oxr').parse_document(file_path=str(target),output_dir=str(extracted/(str(number)+'-parsed')))
                    elif engine=='paddlevl':
                        out=extracted/(str(number)+'-paddle');out.mkdir(exist_ok=True)
                        import urllib.request
                        req=urllib.request.Request('http://127.0.0.1:18767',data=json.dumps({'source':str(target),'output':str(out)}).encode(),headers={'Content-Type':'application/json'})
                        with urllib.request.urlopen(req,timeout=1800) as response:json.load(response)
                        child=json.loads((out/'result.json').read_text())
                    else:child=get_parser(engine).parse_document(file_path=str(target),output_dir=str(extracted/(str(number)+'-parsed')))
                else:child=native_blocks(target)
                for block in child:block['source_file']=entry.filename
                temporary=checkpoint.with_suffix('.tmp');temporary.write_text(json.dumps(child,ensure_ascii=False),encoding='utf-8');temporary.replace(checkpoint)
                blocks.append(dict(type='text',text='【压缩包内文件】'+entry.filename,page_idx=0,source_file=entry.filename));blocks.extend(child)
        return blocks
    if suffix in ('.docx','.pptx','.xlsx','.doc','.ppt','.xls','.rtf','.odt','.ods','.odp','.png','.jpg','.jpeg','.webp','.bmp','.tif','.tiff'):
        import tempfile,subprocess,fcntl
        # Keep converted artifacts alongside the job so extracted image paths remain valid.
        converted_dir=job/'normalized';converted_dir.mkdir(exist_ok=True)
        pdf=converted_dir/(path.stem+'.pdf')
        progress('normalizing','正在保留版式转换文档，准备多模态解析（文字、表格、图片、公式）')
        if suffix in ('.png','.jpg','.jpeg','.webp','.bmp','.tif','.tiff'):
            from PIL import Image,ImageSequence
            with Image.open(path) as image:
                frames=[frame.convert('RGB') for frame in ImageSequence.Iterator(image)]
                frames[0].save(pdf,format='PDF',save_all=True,append_images=frames[1:],resolution=150)
        else:
            with tempfile.TemporaryDirectory() as temp:
                profile=(Path(temp)/'profile').as_uri()
                result=subprocess.run(['libreoffice','-env:UserInstallation='+profile,'--headless','--convert-to','pdf','--outdir',str(converted_dir),str(path)],capture_output=True,timeout=1800)
                if result.returncode or not pdf.exists():raise ValueError('版式转换失败；请导出 PDF 后重试，未降级为纯文字解析')
        engine=meta.get('engine','oxr')
        if engine=='mineru':
            progress('recognizing','使用常驻 MinerU 识别转换后的文档')
            try:
                return get_parser('mineru').parse_document(file_path=str(pdf),output_dir=str(job/'parsed'))
            except Exception as exc:
                if not any(t in str(exc).lower() for t in ('tensor','non-singleton','out of memory')):raise
                engine='paddlevl'
        if engine=='paddlevl':
            import urllib.request
            out=job/'paddle';out.mkdir(exist_ok=True)
            progress('recognizing','使用常驻 PaddleOCR-VL 识别转换后的文档')
            req=urllib.request.Request('http://127.0.0.1:18767',data=json.dumps({'source':str(pdf),'output':str(out)}).encode(),headers={'Content-Type':'application/json'})
            with urllib.request.urlopen(req,timeout=1800) as response:json.load(response)
            return json.loads((out/'result.json').read_text())
        with (root.parent/'oxr.lock').open('a') as lock:
            progress('waiting','版式转换完成，等待多模态解析通道')
            fcntl.flock(lock,fcntl.LOCK_EX)
            return ResilientOXR().parse_pdf(pdf,output_dir=str(job/'parsed'))
    if suffix in ('.doc','.ppt','.xls','.rtf','.odt','.ods','.odp'):
        import tempfile,subprocess
        target={'.doc':'docx','.rtf':'docx','.odt':'docx','.ppt':'pptx','.odp':'pptx','.xls':'xlsx','.ods':'xlsx'}[suffix]
        with tempfile.TemporaryDirectory() as temp:
            profile=Path(temp)/'profile'
            result=subprocess.run(['libreoffice','-env:UserInstallation='+profile.as_uri(),'--headless','--convert-to',target,'--outdir',temp,str(path)],capture_output=True,timeout=180)
            converted=Path(temp)/(path.stem+'.'+target)
            if result.returncode or not converted.exists():raise ValueError('Office 格式转换失败，请另存为 DOCX/PPTX/XLSX 后重试')
            return native_blocks(converted)
    if suffix=='.docx':
        from docx import Document
        doc=Document(path)
        blocks=[dict(type='text',text=p.text,page_idx=0) for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            blocks.append(dict(type='table',table_body='\n'.join(' | '.join(c.text for c in row.cells) for row in table.rows),page_idx=0))
        return blocks
    if suffix=='.pptx':
        from pptx import Presentation
        blocks=[]
        for i,slide in enumerate(Presentation(path).slides):
            for shape in slide.shapes:
                if shape.has_text_frame and shape.text.strip():blocks.append(dict(type='text',text=shape.text,page_idx=i))
                if shape.has_table:blocks.append(dict(type='table',table_body='\n'.join(' | '.join(c.text for c in row.cells) for row in shape.table.rows),page_idx=i))
        return blocks
    if suffix in ('.png','.jpg','.jpeg','.webp','.bmp','.tif','.tiff'):
        import base64,urllib.request,io
        from PIL import Image
        image=Image.open(path).convert('RGB');image.thumbnail((2000,2000))
        buffer=io.BytesIO();image.save(buffer,format='JPEG')
        payload={'model':'llava:7b','stream':False,'messages':[{'role':'user','content':'Transcribe all visible text accurately, then describe the image. Do not invent missing text.','images':[base64.b64encode(buffer.getvalue()).decode()]}]}
        req=urllib.request.Request(os.getenv('GRAPH_LLM_HOST','http://127.0.0.1:11434/v1').rstrip('/').removesuffix('/v1')+'/api/chat',data=json.dumps(payload).encode(),headers={'Content-Type':'application/json'})
        with urllib.request.urlopen(req,timeout=600) as response:result=json.load(response)
        return [dict(type='text',text=result['message']['content'],page_idx=0)]
    if suffix=='.xlsx':
        import openpyxl
        book=openpyxl.load_workbook(path,read_only=True,data_only=True)
        blocks=[]
        try:
            for sheet_index,sheet in enumerate(book.worksheets):
                buffer=[]
                for row in sheet.iter_rows(values_only=True):
                    buffer.append(' | '.join('' if v is None else str(v) for v in row))
                    if len(buffer)>=100:
                        blocks.append(dict(type='text',text='工作表：'+sheet.title+'\n'+'\n'.join(buffer),page_idx=sheet_index));buffer=[]
                if buffer:blocks.append(dict(type='text',text='工作表：'+sheet.title+'\n'+'\n'.join(buffer),page_idx=sheet_index))
        finally:book.close()
        return blocks
    raw=path.read_bytes()
    for encoding in ('utf-8-sig','gb18030','utf-16'):
        try:text=raw.decode(encoding);break
        except UnicodeError:continue
    else:raise ValueError('文本编码无法识别，请转换为 UTF-8 后上传')
    if suffix in ('.csv','.tsv'):
        rows=csv.reader(io.StringIO(text),delimiter='\t' if suffix=='.tsv' else ',')
        blocks=[];buffer=[]
        for row in rows:
            buffer.append(' | '.join(row))
            if len(buffer)>=100:blocks.append(dict(type='text',text='\n'.join(buffer),page_idx=0));buffer=[]
        if buffer:blocks.append(dict(type='text',text='\n'.join(buffer),page_idx=0))
        return blocks
    return [dict(type='text',text=text[i:i+6000],page_idx=0) for i in range(0,len(text),6000)]

def confirmed_blank_pdf(path):
    if Path(path).suffix.lower()!='.pdf':return False
    try:
        import subprocess
        from pypdf import PdfReader
        from PIL import Image,ImageChops
        reader=PdfReader(str(path))
        if not reader.pages or len(reader.pages)>20:return False
        if any(page.extract_text().strip() for page in reader.pages):return False
        for number in range(1,len(reader.pages)+1):
            prefix=job/('blank-check-'+str(number))
            subprocess.run(['pdftoppm','-f',str(number),'-l',str(number),'-singlefile','-scale-to','900','-png',str(path),str(prefix)],capture_output=True,timeout=30,check=True)
            with Image.open(str(prefix)+'.png') as image:
                rgb=image.convert('RGB')
                if ImageChops.difference(rgb,Image.new('RGB',rgb.size,'white')).getbbox():return False
        return True
    except Exception:return False

def run():
    if Path(meta['source']).suffix.lower()=='.zip':meta['parser']='native'
    if cached():return
    progress('recognizing',meta['parser']+' 正在解析文档；该解析器未提供页级进度')
    if meta['parser']=='paddlevl':
        import subprocess,fcntl
        out=job/'paddle';out.mkdir(exist_ok=True)
        with (root.parent/'paddle.lock').open('a') as lock:
            progress('waiting','等待 PaddleOCR-VL 本地 GPU 通道')
            fcntl.flock(lock,fcntl.LOCK_EX)
            progress('recognizing','PaddleOCR-VL-1.6 正在进行版面、文字、表格与公式识别')
            import urllib.request
            req=urllib.request.Request('http://127.0.0.1:18767',data=json.dumps({'source':meta['source'],'output':str(out)}).encode(),headers={'Content-Type':'application/json'})
            with urllib.request.urlopen(req,timeout=1800) as response:json.load(response)
        blocks=json.loads((out/'result.json').read_text())
    elif meta['parser']=='native':blocks=native_blocks(Path(meta['source']))
    else:
        try:blocks=get_parser(meta['parser']).parse_document(file_path=meta['source'],output_dir=str(job/'parsed'))
        except Exception as exc:
            if meta['parser']!='mineru':raise
            logging.warning('MinerU failed; trying local PaddleOCR-VL: %s',exc)
            progress('recovering','MinerU识别异常，正在自动切换PaddleOCR-VL多模态通道')
            import socket
            try:
                with socket.create_connection(('127.0.0.1',18767),timeout=1):pass
            except OSError:raise RuntimeError('本地 MinerU 解析失败；未配置 Paddle 服务，请检查本机解析模型和依赖') from exc
            meta.update(parser='paddlevl',engine='paddlevl',fallback_from='mineru')
            (job/'job.json').write_text(json.dumps(meta,ensure_ascii=False),encoding='utf-8')
            return run()
    if not blocks:
        if not confirmed_blank_pdf(meta['source']):raise ValueError('解析器未返回内容，请检查文件是否包含可识别内容')
        (job/'blank.json').write_text(json.dumps({'blank':True}),encoding='utf-8')
    progress('saving','内容提取完成，正在保存解析结果')
    (job/'result.json').write_text(json.dumps(blocks,ensure_ascii=False,indent=2),encoding='utf-8')
import fcntl
from content_reuse import fingerprint
locks=root.parent/'content-locks';locks.mkdir(exist_ok=True)
(job/'parse_success.json').unlink(missing_ok=True)
with (locks/(fingerprint(meta['source'])+'.lock')).open('a') as content_lock:
    progress('waiting','正在检查跨知识库重复文件；相同内容已有任务时等待复用结果')
    fcntl.flock(content_lock,fcntl.LOCK_EX)
    suffix=Path(meta['source']).suffix.lower()
    if suffix in ('.csv','.tsv','.xlsx','.txt','.md','.json','.log','.py','.js','.ts','.css','.yaml','.yml','.xml','.sql','.java','.c','.cpp','.h','.sh','.docx','.pptx','.doc','.ppt','.xls','.html','.htm','.rtf','.odt','.ods','.odp','.png','.jpg','.jpeg','.webp','.bmp','.tif','.tiff'):
        meta['parser']='native'
        (job/'job.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf-8')
    if meta['parser']=='native' and suffix=='.pdf':
        meta['parser']='oxr'
        (job/'job.json').write_text(json.dumps(meta,ensure_ascii=False),encoding='utf-8')
    if meta['parser']=='oxr':
        import fcntl
        try:
            with (root.parent/'oxr.lock').open('a') as lock:
                logging.info('Waiting for OXR serial queue')
                progress('waiting','文件已上传，等待 OXR 解析通道（防止限流）')
                fcntl.flock(lock,fcntl.LOCK_EX)
                run()
        except Exception as exc:
            if not (transient_error(exc) or isinstance(exc,urllib.error.HTTPError) and exc.code in (400,413,422) or isinstance(exc,AttributeError) and 'NoneType' in str(exc)):raise
            logging.warning('OXR network retries exhausted; switching to local MinerU: %s',exc)
            progress('recognizing','OXR云端请求失败，已自动切换本地MinerU多模态识别',completed_chunks=0,total_chunks=0)
            meta.update(parser='mineru',engine='mineru',fallback_from='oxr',fallback_reason='云端连接中断，自动切换本地多模态解析')
            (job/'job.json').write_text(json.dumps(meta,ensure_ascii=False),encoding='utf-8')
            run()
    else:run()
    
    meta["pipeline_version"]="resident-v3"
    (job/"job.json").write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding="utf-8")
    
    import features
    features.quality_job(job)
    
    (job/'parse_success.json').write_text('{"ok":true}',encoding='utf-8')
