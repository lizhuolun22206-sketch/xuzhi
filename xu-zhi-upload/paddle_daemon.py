import sys
from http.server import HTTPServer,BaseHTTPRequestHandler
from pathlib import Path
import json,traceback
from paddle_worker import parse_document,load_pipeline
pipeline=load_pipeline()
class Handler(BaseHTTPRequestHandler):
 def do_POST(self):
  try:
   req=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
   root=Path(__file__).resolve().parent
   source=Path(req['source']).resolve();out=Path(req['output']).resolve()
   if root.resolve() not in source.parents or root.resolve() not in out.parents:raise ValueError('Invalid path')
   result=parse_document(source,out,pipeline)
   data=json.dumps(result).encode();self.send_response(200)
  except Exception as e:
   traceback.print_exc();data=json.dumps({'error':str(e)}).encode();self.send_response(500)
  self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
HTTPServer.request_queue_size=128
HTTPServer(('127.0.0.1',18767),Handler).serve_forever()
