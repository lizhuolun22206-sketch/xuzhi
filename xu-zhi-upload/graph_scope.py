import sys
"""Library-level graph retrieval with prefiltered per-document evidence and vectors."""
from pathlib import Path
import re
import features,library_graph
ROOT=Path(__file__).resolve().parent
def graph_rank(chunks,question,selected):
 selected=set(selected)
 if any(not re.fullmatch('[a-f0-9]{32}',x) for x in selected):raise ValueError('无效文档范围')
 if any(x['document'] not in selected for x in chunks):raise ValueError('候选片段超出所选范围')
 groups={}
 for doc in selected:
  meta=features.read(ROOT/'data'/doc/'job.json',{})
  if meta:groups.setdefault(meta.get('library','default'),[]).append(doc)
 vector=None
 try:
  import numpy as np
  vector=np.asarray(features.embed([question])[0],dtype=np.float32);vector/=max(float(np.linalg.norm(vector)),1e-12)
 except Exception:pass
 graph_rank.vector_ready=vector is not None
 supports={};names={};ready=set()
 library_graph.ROOT=ROOT
 for library,docs in groups.items():
  if not (ROOT/'library_graphs'/library/'knowledge.sqlite3').exists():continue
  evidence,entities,indexed=library_graph.retrieve(library,docs,vector,question);supports.update(evidence);names.update(entities);ready.update(indexed)
 def boost(c):
  text=c['text'].lower();return sum(1 for name in names.get(c['document'],[]) if name.lower() in text)+sum(3 for source in supports.get(c['document'],[]) if len(text)>40 and (text[:100] in source or source[:100] in text))
 return [c for _,c in sorted(enumerate(chunks),key=lambda v:(-min(boost(v[1]),8),v[0]))],len(ready)
