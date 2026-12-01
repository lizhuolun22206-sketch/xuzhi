import sys
"""Recover truncated uploads only from byte-matching originals in the dataset."""
from pathlib import Path
import os,shutil
DATASET=Path(__file__).resolve().parent/'local-import'
def repair_upload(path,name):
 path=Path(path)
 if path.suffix.lower()!='.pdf':return None
 data=path.read_bytes()
 if not data.startswith(b'%PDF-') or b'%%EOF' in data[-2048:]:return None
 for directory,_,files in os.walk(DATASET):
  if name not in files:continue
  source=(Path(directory)/name).resolve()
  if not source.is_relative_to(DATASET.resolve()) or source.stat().st_size<=len(data):continue
  with source.open('rb') as f:
   if f.read(len(data))!=data:continue
  with source.open('rb') as f:f.seek(max(0,source.stat().st_size-2048));tail=f.read()
  if b'%%EOF' not in tail:continue
  shutil.copyfile(path,path.with_suffix('.truncated.bak'));shutil.copyfile(source,path)
  return '检测到文件截断，已匹配服务器完整原件并自动恢复'
 return None
