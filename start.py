from pathlib import Path
import os,sys,subprocess
root=Path(__file__).resolve().parent
try:
 from dotenv import load_dotenv
 load_dotenv(root/'.env')
except ImportError: pass
os.environ.setdefault('UPLOAD_HOST','127.0.0.1')
os.environ.setdefault('UPLOAD_PORT','8765')
(root/'xu-zhi-upload/data').mkdir(exist_ok=True)
print('Local workspace: http://127.0.0.1:'+os.environ['UPLOAD_PORT'],flush=True)
subprocess.run([sys.executable,str(root/'xu-zhi-upload/server.py')],cwd=root/'xu-zhi-upload',check=True)
