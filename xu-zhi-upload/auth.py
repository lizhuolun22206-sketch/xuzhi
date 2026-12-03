import sys
"""Local account and server-side session authentication."""
from pathlib import Path
from contextlib import contextmanager
import hashlib,secrets,sqlite3,time,json,re,threading,hmac,base64,struct,zlib
from http.cookies import SimpleCookie
from urllib.parse import urlsplit
ROOT=Path(__file__).resolve().parent
DB=ROOT/'accounts.sqlite3'
LOCK=threading.RLock();ATTEMPTS={}
PUBLIC_ASSETS = {
 '/assets/ai-robot-v1.png': 'image/png',
 '/assets/knowledge-books-v1.png': 'image/png',
 '/assets/data-chip-v1.png': 'image/png',
 '/assets/locale-en.js': 'text/javascript; charset=utf-8',
 '/assets/locale.js': 'text/javascript; charset=utf-8',
 '/assets/workspace.js': 'text/javascript; charset=utf-8',
 '/assets/workspace.css': 'text/css; charset=utf-8',
}

@contextmanager
def db():
 c=sqlite3.connect(DB,timeout=10)
 c.execute('CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,username TEXT NOT NULL UNIQUE COLLATE NOCASE,salt TEXT NOT NULL,password_hash TEXT NOT NULL,created REAL NOT NULL)')
 c.execute('CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY,user_id INTEGER NOT NULL,expires REAL NOT NULL)')
 try:
  with c:
   c.execute('CREATE TABLE IF NOT EXISTS avatars(user_id INTEGER PRIMARY KEY,image TEXT NOT NULL)')
   yield c
 finally:c.close()

def validate_avatar(value):
 if value is None:return None
 if not isinstance(value,str) or not value.startswith('data:image/png;base64,') or len(value)>240000:raise ValueError('头像格式不支持，请重新选择图片')
 try:
  data=base64.b64decode(value.split(',',1)[1],validate=True)
  if data[:8]!=b'\x89PNG\r\n\x1a\n':raise ValueError()
  width,height=struct.unpack('>II',data[16:24])
  if not 1<=width<=512 or not 1<=height<=512:raise ValueError()
  pos=8;ended=False
  while pos<len(data):
   size=struct.unpack('>I',data[pos:pos+4])[0];kind=data[pos+4:pos+8];end=pos+12+size
   if end>len(data) or zlib.crc32(data[pos+4:pos+8+size])&0xffffffff!=struct.unpack('>I',data[pos+8+size:end])[0]:raise ValueError()
   pos=end
   if kind==b'IEND':ended=True;break
  if not ended or pos!=len(data):raise ValueError()
 except Exception:raise ValueError('头像图片无效，请重新选择')
 return value

def password_hash(password,salt):return hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=16384,r=8,p=1).hex()
def session(h):
 try:
  cookies=SimpleCookie();cookies.load(h.headers.get('Cookie',''));token=cookies['xuzhi_session'].value
  with db() as c:row=c.execute('SELECT users.id,users.username FROM sessions JOIN users ON users.id=sessions.user_id WHERE token_hash=? AND expires>?',(hashlib.sha256(token.encode()).hexdigest(),time.time())).fetchone()
  return row
 except (KeyError,ValueError):return None

def reply(h,value,status=200,cookie=None):
 data=json.dumps(value,ensure_ascii=False).encode();h.send_response(status);h.send_header('Content-Type','application/json; charset=utf-8');h.send_header('Cache-Control','no-store');h.send_header('X-Content-Type-Options','nosniff')
 if cookie:h.send_header('Set-Cookie',cookie)
 h.send_header('Content-Length',str(len(data)));h.end_headers();h.wfile.write(data)

def gate(h):
 path=urlsplit(h.path).path
 if h.command=='POST':
  origin=h.headers.get('Origin')
  if origin and urlsplit(origin).netloc!=h.headers.get('Host'):reply(h,{'error':'请求来源不匹配，请重新打开页面'},403);return True
 if path=='/login' and h.command=='GET':
  data=(ROOT/'login.html').read_bytes();h.send_response(200);h.send_header('Content-Type','text/html; charset=utf-8');h.send_header('Cache-Control','no-store');h.send_header('Content-Length',str(len(data)));h.end_headers();h.wfile.write(data);return True
 if path in PUBLIC_ASSETS and h.command=='GET':return False
 if path in ('/api/auth/login','/api/auth/register') and h.command=='POST':
  key=h.client_address[0];now=time.time()
  with LOCK:
   recent=[t for t in ATTEMPTS.get(key,[]) if t>now-60];ATTEMPTS[key]=recent
   if len(recent)>=12:reply(h,{'error':'尝试过于频繁，请一分钟后重试'},429);return True
   recent.append(now)
  try:
   size=int(h.headers.get('Content-Length','0'))
   if not 0<size<=262144:raise ValueError('请求格式错误')
   req=json.loads(h.rfile.read(size));avatar=validate_avatar(req.get('avatar'));username=str(req.get('username','')).strip();password=req.get('password','')
   if not re.fullmatch(r'[\w.\-]{3,40}',username) or not isinstance(password,str) or not 8<=len(password)<=128:raise ValueError('账号为3–40位字母、数字、中文或下划线；密码为8–128位')
   with LOCK,db() as c:
    if path.endswith('register'):
     salt=secrets.token_hex(16)
     try:uid=c.execute('INSERT INTO users(username,salt,password_hash,created) VALUES(?,?,?,?)',(username,salt,password_hash(password,salt),now)).lastrowid
     except sqlite3.IntegrityError:raise ValueError('该账号已注册，请直接登录或换一个账号')
    else:
     row=c.execute('SELECT id,salt,password_hash FROM users WHERE username=?',(username,)).fetchone()
     actual=password_hash(password,row[1] if row else '00'*16)
     if not row or not hmac.compare_digest(actual,row[2]):raise ValueError('账号或密码不正确')
     uid=row[0]
    if avatar is not None:c.execute('INSERT INTO avatars VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET image=excluded.image',(uid,avatar))
    token=secrets.token_urlsafe(36);c.execute('DELETE FROM sessions WHERE expires<?',(now,));c.execute('INSERT INTO sessions VALUES(?,?,?)',(hashlib.sha256(token.encode()).hexdigest(),uid,now+604800))
   reply(h,{'ok':True,'username':username},cookie='xuzhi_session='+token+'; Path=/; HttpOnly; SameSite=Lax; Max-Age=604800');return True
  except (ValueError,TypeError) as exc:reply(h,{'error':str(exc)},400);return True
 user=session(h)
 if not user:
  if path.startswith('/api/'):reply(h,{'error':'请先登录','login_required':True},401)
  else:h.send_response(302);h.send_header('Location','/login');h.send_header('Cache-Control','no-store');h.send_header('Content-Length','0');h.end_headers()
  return True
 if path=='/api/auth/me' and h.command=='GET':
  with db() as c:row=c.execute('SELECT image FROM avatars WHERE user_id=?',(user[0],)).fetchone()
  reply(h,{'username':user[1],'avatar':row[0] if row else None});return True
 if path=='/api/auth/logout' and h.command=='POST':
  cookies=SimpleCookie();cookies.load(h.headers.get('Cookie',''));token=cookies['xuzhi_session'].value
  with db() as c:c.execute('DELETE FROM sessions WHERE token_hash=?',(hashlib.sha256(token.encode()).hexdigest(),))
  reply(h,{'ok':True},cookie='xuzhi_session=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0');return True
 return False
