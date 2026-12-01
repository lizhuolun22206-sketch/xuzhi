import sys
"""Bounded, persistent parser recovery policy."""
import re
MAX_RETRIES=3
def plan(meta,error):
 error=str(error);attempt=int(meta.get('recovery_attempts',0))
 transient=bool(re.search(r'timed?\s*out|timeout|超时|HTTP Error (408|413|429|500|502|503|504)|Connection (reset|refused)|All connection attempts failed|Failed to establish a new connection|Cannot connect to host|RemoteDisconnected|EOF|BrokenPipe',error,re.I))
 layout_error=bool(re.search(r'expanded size of the tensor|Tensor sizes:|non-singleton dimension|CUDA out of memory',error,re.I))
 if not (transient or layout_error) or attempt>=MAX_RETRIES:return None
 current=meta.get('engine',meta.get('parser','oxr'))
 channel='mineru' if '413' in error else ('paddlevl' if current=='mineru' else 'mineru')
 return {'attempt':attempt+1,'channel':channel,'delay':[15,45,120][attempt],'reason':'请求体超限，改用本地解析' if '413' in error else '解析通道暂时异常，自动更换通道'}
