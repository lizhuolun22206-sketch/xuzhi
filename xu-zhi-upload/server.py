import sys
"""Local upload receiver. Bind only to loopback; not an internet deployment."""
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
import json, uuid, os, subprocess, threading, time, html, hashlib
import features
import auth
import role_workflows
import notifications
import dataset_import
from upload_recovery import repair_upload
UPLOAD_LOCK=threading.Lock()
from concurrent.futures import ThreadPoolExecutor
from parser_channels import ParserChannelPool
def assign_parser_channel(job,lane):
    meta=features.read(job/'job.json',{})
    suffix=Path(meta.get('source','')).suffix.lower()
    if lane=='native':return
    meta.setdefault('requested_parser',meta.get('parser','native'))
    meta['parser']=lane if suffix=='.pdf' else 'native'
    meta['engine']=lane
    meta['auto_channel']=lane
    temp=job/'job.route.tmp';temp.write_text(json.dumps(meta,ensure_ascii=False),encoding='utf-8');temp.replace(job/'job.json')
POOL = ParserChannelPool(priorities=features.library_priorities,read=features.read,assign=assign_parser_channel)
QA_POOL = ThreadPoolExecutor(max_workers=1)
INDEX_POOL=ThreadPoolExecutor(max_workers=2)
def answer_job(job):
    if (job/'cancelled').exists():
        (job/'answer.json').write_text(json.dumps({'status':'cancelled'}));return
    try:
        with (job/'qa.log').open('w') as log:
            run = subprocess.run([sys.executable,str(ROOT/'qa_worker.py'),str(job)],stdout=log,stderr=log,timeout=660)
        if run.returncode: raise RuntimeError('问答进程执行失败')
    except Exception as exc:
        (job/'answer.json').write_text(json.dumps({'status':'failed','error':str(exc)}),encoding='utf-8')
TASK_LOCK=threading.RLock()
TASKS={}
PROCESSES={}
CANCELLED=set()
def submit_parse(job):
    with TASK_LOCK:
        CANCELLED.discard(job.name)
        TASKS[job.name]=POOL.submit(parse_job,job)
def stop_parse(job):
    with TASK_LOCK:
        CANCELLED.add(job.name)
        future=TASKS.get(job.name)
        process=PROCESSES.get(job.name)
        if future:future.cancel()
        if process and process.poll() is None:
            import signal
            os.killpg(process.pid,signal.SIGTERM)
    if future and not future.cancelled():
        try:future.result(timeout=15)
        except Exception:pass
        if not future.done():raise ValueError('Task still stopping')
def parse_job(job):
    if job.name in CANCELLED or not job.exists():return
    status = job / "status.json"
    status.write_text(json.dumps({"status":"parsing", "stage":"starting", "message":"已自动分配空闲解析通道："+features.read(job/"job.json",{}).get("engine","native"), "started_at":time.time()}))
    try:
        with (job/"parse.log").open("w") as log:
            with TASK_LOCK:
                if job.name in CANCELLED:return
                run = subprocess.Popen([sys.executable, str(ROOT/"worker.py"), str(job)], cwd=str(Path(__file__).resolve().parent.parent/'rag_yupei'), stdout=log, stderr=log, start_new_session=True)
                PROCESSES[job.name]=run
            try:run.wait(timeout=3600)
            except subprocess.TimeoutExpired:
                import signal
                os.killpg(run.pid,signal.SIGKILL);run.wait();raise
            finally:
                with TASK_LOCK:PROCESSES.pop(job.name,None)
        if job.name in CANCELLED:return
        if run.returncode: raise RuntimeError((job/"parse.log").read_text()[-1800:])
        INDEX_POOL.submit(features.index_job,job)
        result = {"status":"complete", "stage":"complete", "message":"解析完成，可查看结果和提问", "completed_at":time.time()}
        if (job/'reuse.json').exists():result.update(reused=True,message='文件内容完全重复，已复用解析结果，无需再次解析')
    except Exception as exc:
        from recovery_policy import plan
        meta=features.read(job/'job.json',{});retry=plan(meta,str(exc))
        if retry and job.name not in CANCELLED:
            meta.update(recovery_attempts=retry['attempt'],recovery_channel=retry['channel'])
            history=meta.get('recovery_history',[]);history.append({'time':time.time(),'channel':retry['channel'],'error':str(exc)[-500:]});meta['recovery_history']=history[-6:]
            temp=job/'recovery-meta.tmp';temp.write_text(json.dumps(meta,ensure_ascii=False),encoding='utf-8');temp.replace(job/'job.json')
            status.write_text(json.dumps({'status':'queued','stage':'recovering','message':retry['reason']+'（自动恢复 '+str(retry['attempt'])+'/3），等待 '+retry['channel']+' 通道','recovery_attempt':retry['attempt']},ensure_ascii=False),encoding='utf-8')
            def retry_later():
                if job.exists() and job.name not in CANCELLED:submit_parse(job)
            timer=threading.Timer(retry['delay'],retry_later);timer.daemon=True;timer.start();return
        message=str(exc)
        if '429' in message: message='OXR 服务请求限流，已自动等待重试；仍未恢复，请稍后重新解析或选择其他解析器。'
        elif 'Timeout' in message or 'timed out' in message: message='解析服务响应超时，请稍后重试。'
        result = {"status":"failed", "error":message}
    status.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    notifications.observe_job(job)
ROOT = Path(__file__).resolve().parent
STORE = ROOT / 'data'
class Handler(SimpleHTTPRequestHandler):
    def do_HEAD(self):
        self.send_error(405)

    def do_GET(self):
        if auth.gate(self):return
        if role_workflows.handle(self):return
        if notifications.handle(self):return
        if dataset_import.handle(self):return
        asset_path = urlsplit(self.path).path
        content_type = auth.PUBLIC_ASSETS.get(asset_path)
        if content_type:
            asset = ROOT / 'assets' / Path(asset_path).name
            if not asset.is_file():
                self.send_error(404)
                return
            data = asset.read_bytes()
            self.send_response(200)
            self.send_header('Content-Type', content_type)
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Cache-Control', 'public, max-age=86400')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if features.handle_get(self):return
        if urlsplit(self.path).path == '/api/history':
            records=[]
            for folder in (ROOT/'answers').glob('*'):
                try:
                    req=json.loads((folder/'request.json').read_text())
                    answer=json.loads((folder/'answer.json').read_text())
                    records.append(dict(id=folder.name,kind='question',title=req['question'],documents=req.get('documents',[]),parent_id=req.get('parent_id'),status=answer.get('status'),time=req.get('created_at',(folder/'request.json').stat().st_mtime)))
                except (OSError,ValueError,KeyError):pass
            for archived,folders in [(False,STORE.glob('*')),(True,(ROOT/'archive').glob('*/*'))]:
                for folder in folders:
                    try:
                        meta=json.loads((folder/'job.json').read_text())
                        state=json.loads((folder/'status.json').read_text())
                        records.append(dict(id=folder.name,kind='document',title=meta['original_name'],parser=meta['parser'],status='archived' if archived else state.get('status'),time=meta.get('uploaded_at',(folder/'job.json').stat().st_mtime)))
                    except (OSError,ValueError,KeyError):pass
            data=json.dumps(sorted(records,key=lambda r:r['time'],reverse=True),ensure_ascii=False).encode()
            self.send_response(200);self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data);return
        parts = urlsplit(self.path).path.strip('/').split('/')
        if len(parts)==3 and parts[:2]==['api','answers'] and len(parts[2])==32 and all(c in '0123456789abcdef' for c in parts[2]):
            path=ROOT/'answers'/parts[2]/'answer.json'
            if not path.exists(): self.send_error(404); return
            data=path.read_bytes();self.send_response(200);self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data);return
        if urlsplit(self.path).path == '/api/jobs':
            jobs = []
            for folder in sorted(STORE.glob('*'), key=lambda x:x.stat().st_mtime, reverse=True)[:100]:
                try:
                    meta = json.loads((folder/'job.json').read_text(encoding='utf-8'))
                    state = json.loads((folder/'status.json').read_text(encoding='utf-8')) if (folder/'status.json').exists() else {'status':'uploaded'}
                    jobs.append(dict(id=folder.name, name=meta['original_name'], size=meta['size'], parser=meta['parser'], **state))
                except (OSError, ValueError, KeyError): pass
            data = json.dumps(jobs,ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header('Content-Type','application/json; charset=utf-8')
            self.send_header('Cache-Control','no-store')
            self.send_header('Content-Length',str(len(data)))
            self.end_headers(); self.wfile.write(data); return
        parts = urlsplit(self.path).path.strip('/').split('/')
        if len(parts) == 4 and parts[:2] == ['api','jobs'] and len(parts[2]) == 32 and all(c in '0123456789abcdef' for c in parts[2]) and parts[3] in ('status','result'):
            job = STORE / parts[2]
            path = job / ('status.json' if parts[3] == 'status' else 'result.json')
            if not path.exists():
                self.send_error(404); return
            data = path.read_bytes()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            if parts[3] == 'result': self.send_header('Content-Disposition','attachment; filename="result.json"')
            self.end_headers(); self.wfile.write(data); return
        if urlsplit(self.path).path not in ('/', '/client-live-3'):
            self.send_error(404)
            return
        page = (ROOT / 'index.html').read_text(encoding='utf-8-sig')
        initial=[]
        for folder in sorted(STORE.glob('*'),key=lambda x:x.stat().st_mtime,reverse=True)[:100]:
            try:
                m=json.loads((folder/'job.json').read_text())
                state=json.loads((folder/'status.json').read_text())
                initial.append(dict(id=folder.name,name=m['original_name'],size=m['size'],parser=m['parser'],library=m.get('library','default'),version=m.get('version',1),**state))
            except (OSError,ValueError,KeyError): pass
        rows=[]
        labels={'complete':'解析完成','parsing':'正在解析','queued':'已上传，排队中','failed':'解析失败','uploaded':'已上传'}
        for j in initial:
            link='<a href="/api/jobs/'+j['id']+'/result">下载结果</a>' if j['status']=='complete' else ''
            rows.append('<tr><td>'+html.escape(j['name'])+'</td><td>'+str(round(j['size']/1048576,2))+' MB</td><td>'+html.escape(j['parser'])+'</td><td>'+labels.get(j['status'],html.escape(j['status']))+'</td><td>'+link+'</td></tr>')
        page=page.replace('<tbody id="rows"></tbody>','<tbody id="rows">'+''.join(rows)+'</tbody>')
        if initial: page=page.replace('id="empty" class="empty"','id="empty" class="empty" style="display:none"')
        bootstrap='<script>window.__INITIAL_JOBS__='+json.dumps(initial,ensure_ascii=False).replace('<','\\u003c')+';</script>'
        page=page.replace('<script>',bootstrap+'<script>',1)
        data = page.encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    def do_POST(self):
        if auth.gate(self):return
        if role_workflows.handle(self):return
        if notifications.handle(self):return
        if dataset_import.handle(self):return
        if urlsplit(self.path).path == '/api/libraries/order':
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<100000:raise ValueError('排序请求过大')
                rows=features.save_library_order(json.loads(self.rfile.read(size)))
                features.send(self,{'ok':True,'libraries':rows,'message':'排队任务已按知识库顺序调整，正在识别的任务继续执行'})
            except (ValueError,TypeError) as exc:features.send(self,{'error':str(exc)},400)
            return
        if features.handle_post(self):return
        if urlsplit(self.path).path == '/api/clear-all':
            folders=[f for f in STORE.glob('*') if f.is_dir()]
            busy=False
            for folder in folders:
                try:
                    if json.loads((folder/'status.json').read_text()).get('status') in ('queued','parsing'): busy=True
                except (OSError,ValueError): pass
            if busy:
                data=json.dumps({'error':'还有解析任务运行中，请完成后再全部清空。'},ensure_ascii=False).encode()
                self.send_response(409)
            else:
                archive=ROOT/'archive'/uuid.uuid4().hex
                archive.mkdir(parents=True)
                count=0
                for folder in folders:
                    if folder.resolve().parent != STORE.resolve(): continue
                    folder.rename(archive/folder.name);count+=1
                data=json.dumps({'cleared':count,'archive':archive.name}).encode()
                self.send_response(200)
            self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data);return
        if urlsplit(self.path).path == '/api/ask':
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<=1048576: raise ValueError('提问范围过大，请缩小文档范围后重试')
                req=json.loads(self.rfile.read(size))
                if not isinstance(req.get('question'),str) or not req['question'].strip() or len(req['question'])>4000: raise ValueError('请输入 4000 字以内的问题')
                ids=req.get('documents',[])
                if ids == 'all':
                    ids=[]
                    for folder in STORE.glob('*'):
                        try:
                            if (folder/'result.json').exists() and json.loads((folder/'status.json').read_text()).get('status')=='complete' and any(r['id']==folder.name and r.get('is_latest') for r in features.catalog()): ids.append(folder.name)
                        except (OSError,ValueError): pass
                    req['documents']=ids
                if not isinstance(ids,list) or not ids: raise ValueError('请选择已完成解析的文档')
                for id in ids:
                    if not isinstance(id,str) or len(id)!=32 or any(c not in '0123456789abcdef' for c in id) or not (STORE/id/'result.json').exists(): raise ValueError('文档尚未完成解析')
                req['created_at']=time.time()
                job=ROOT/'answers'/uuid.uuid4().hex;job.mkdir(parents=True)
                (job/'request.json').write_text(json.dumps(req,ensure_ascii=False),encoding='utf-8')
                (job/'answer.json').write_text(json.dumps({'status':'queued','stage':'queued','message':'文件已上传，等待解析任务调度','uploaded_at':time.time()}))
                QA_POOL.submit(answer_job,job)
                data=json.dumps({'id':job.name}).encode();self.send_response(202);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
            except (ValueError,TypeError) as e:
                data=json.dumps({'error':str(e)},ensure_ascii=False).encode();self.send_response(400);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
            return
        parts = urlsplit(self.path).path.strip('/').split('/')
        if len(parts)==4 and parts[:2]==['api','jobs'] and parts[3]=='archive' and len(parts[2])==32 and all(c in '0123456789abcdef' for c in parts[2]):
            folder=STORE/parts[2]
            if not folder.exists(): self.send_response(204);self.end_headers();return
            try: busy=json.loads((folder/'status.json').read_text()).get('status') in ('queued','parsing')
            except (OSError,ValueError): busy=False
            try:stop_parse(folder)
            except ValueError as e:self.send_error(409,str(e));return
            archive=ROOT/'archive'/uuid.uuid4().hex;archive.mkdir(parents=True)
            folder.rename(archive/folder.name)
            self.send_response(204);self.end_headers();return
        if len(parts) == 4 and parts[:2] == ['api','jobs'] and parts[3] == 'parse' and len(parts[2]) == 32 and all(c in '0123456789abcdef' for c in parts[2]):
            old = STORE / parts[2]
            parser = parse_qs(urlsplit(self.path).query).get('parser',[''])[0]
            if parser not in ('oxr','native','mineru','paddlevl') or not (old/'job.json').exists():
                self.send_error(400); return
            selected_engine=parser
            meta = json.loads((old/'job.json').read_text(encoding="utf-8"))
            if Path(meta['source']).suffix.lower() in ('.csv','.tsv','.xlsx','.txt','.md','.json','.log','.py','.js','.ts','.css','.yaml','.yml','.xml','.sql','.java','.c','.cpp','.h','.sh','.docx','.pptx','.doc','.ppt','.xls','.html','.htm','.rtf','.odt','.ods','.odp','.png','.jpg','.jpeg','.webp','.bmp','.tif','.tiff'): parser='native'
            if parser=='native' and Path(meta['source']).suffix.lower()=='.pdf': parser='oxr'
            if parser == 'oxr' and Path(meta['source']).suffix.lower() != '.pdf':
                self.send_error(400,'OXR supports PDF only'); return
            job = old
            try: active=json.loads((job/'status.json').read_text()).get('status') in ('queued','parsing')
            except (OSError,ValueError): active=False
            if active:
                state=json.loads((job/'status.json').read_text())
                if state.get('status')!='queued' and state.get('stage') not in ('waiting','starting'):
                    self.send_error(409,'Recognition already started');return
                try:stop_parse(job)
                except ValueError as e:self.send_error(409,str(e));return
            meta.pop('recovery_channel',None);meta.pop('recovery_attempts',None)
            meta.update(id=job.name,parser=parser,engine=selected_engine)
            (job/'job.json').write_text(json.dumps(meta,ensure_ascii=False),encoding='utf-8')
            (job/'status.json').write_text(json.dumps({'status':'queued','stage':'queued','message':'文件已上传，等待解析任务调度','uploaded_at':time.time()}))
            submit_parse(job)
            body=json.dumps({'id':job.name}).encode()
            self.send_response(201);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body);return
        if urlsplit(self.path).path != '/api/upload':
            self.send_error(404); return
        q = parse_qs(urlsplit(self.path).query)
        parser = q.get('parser', [''])[0]
        try: size = int(self.headers.get('Content-Length', '-1'))
        except ValueError: size = -1
        max_upload=(1024 if self.client_address[0]=='127.0.0.1' and self.headers.get('X-Xuzhi-Dataset-Import')=='1' else 200)*1048576
        if parser not in ('oxr', 'native','mineru','paddlevl') or not 0 <= size <= max_upload:
            self.send_error(400, 'Invalid parser or file size'); return
        selected_engine=parser
        name = q.get('name', ['document'])[0]
        if Path(name).suffix.lower() in ('.csv','.tsv','.xlsx','.txt','.md','.json','.log','.py','.js','.ts','.css','.yaml','.yml','.xml','.sql','.java','.c','.cpp','.h','.sh','.docx','.pptx','.doc','.ppt','.xls','.html','.htm','.rtf','.odt','.ods','.odp','.png','.jpg','.jpeg','.webp','.bmp','.tif','.tiff'): parser='native'
        elif parser=='native' and Path(name).suffix.lower()=='.pdf': parser='oxr'
        elif parser=='oxr' and Path(name).suffix.lower()!='.pdf':
            self.send_error(400,'OXR supports PDF only; select automatic processing');return
        job = STORE / uuid.uuid4().hex
        job.mkdir(parents=True)
        # Use a generated storage name; the original name is metadata only.
        suffix = Path(name).suffix
        if not suffix[1:].isalnum() or len(suffix) > 16: suffix = '.bin'
        path = job / ('source' + suffix.lower())
        try:
            self.connection.settimeout(120)
            with path.open('wb') as f:
                remaining = size
                while remaining:
                    chunk = self.rfile.read(min(1048576, remaining))
                    if not chunk: raise IOError('Incomplete upload')
                    f.write(chunk); remaining -= len(chunk)
            recovery_message=repair_upload(path,name)
            if recovery_message:size=path.stat().st_size
            with UPLOAD_LOCK:
                from content_reuse import fingerprint as file_fingerprint
                fingerprint=file_fingerprint(path)
                existing=None
                for other in STORE.glob('*'):
                    if other==job:continue
                    try:
                        old=json.loads((other/'job.json').read_text())
                        if old['original_name']!=name or old.get('library','default')!=q.get('library',['default'])[0] or old.get('folder','')!=q.get('folder',[''])[0][:300]:continue
                        source=Path(old['source'])
                        old_hash=old.get('sha256') or hashlib.sha256(source.read_bytes()).hexdigest()
                        if old_hash==fingerprint:existing=other;break
                    except (OSError,ValueError,KeyError):continue
                if existing:
                    archive=ROOT/'archive'/uuid.uuid4().hex;archive.mkdir(parents=True)
                    job.rename(archive/job.name)
                    body=json.dumps({'id':existing.name,'reused':True}).encode()
                    self.send_response(201);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body);return
                metadata = dict(id=job.name, original_name=name, parser=parser,
                                audience=q.get('audience', [''])[0], size=size,
                                status='uploaded', engine=selected_engine, source=str(path), sha256=fingerprint, library=q.get('library',['default'])[0],folder=q.get('folder',[''])[0][:300],uploaded_at=time.time())
                features.attach_version(metadata,job)
                (job / 'job.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding='utf-8')
                (job/'status.json').write_text(json.dumps({'status':'queued','stage':'queued','message':'文件已上传，等待解析任务调度','uploaded_at':time.time()}))
                submit_parse(job)
                body = json.dumps({'id':job.name, 'status':'queued'}).encode()
                self.send_response(201)
                self.send_header('Content-Type','application/json')
                self.send_header('Content-Length',str(len(body)))
                self.end_headers(); self.wfile.write(body)
        except (OSError, TimeoutError):
            path.unlink(missing_ok=True)
            self.send_error(500, 'Upload interrupted')
def recover_pending_jobs():
    priorities=features.library_priorities()
    waiting=sorted(STORE.glob('*'),key=lambda folder:priorities.get(features.read(folder/'job.json',{}).get('library','default'),len(priorities)))
    for folder in waiting:
        path=folder/'status.json'
        try:
            state=json.loads(path.read_text())
            if state.get('status') in ('queued','parsing'):
                state.update(status='queued',stage='queued',message='服务更新后已自动恢复排队');state.pop('error',None)
                path.write_text(json.dumps(state,ensure_ascii=False),encoding='utf-8')
                submit_parse(folder)
        except (OSError,ValueError):pass

if __name__ == '__main__':
    # Bind before restoring thousands of background jobs, so the UI remains available.
    httpd=ThreadingHTTPServer((os.environ.get('UPLOAD_HOST','127.0.0.1'),int(os.environ.get('UPLOAD_PORT','8765'))),Handler)
    threading.Thread(target=recover_pending_jobs,daemon=True).start()
    threading.Thread(target=notifications.monitor,daemon=True).start()
    INDEX_POOL.submit(features.index_all)
    print('Xuzhi HTTP ready',flush=True)
    httpd.serve_forever()
