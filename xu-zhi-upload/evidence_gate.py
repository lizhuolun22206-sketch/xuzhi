import sys
"""Bounded, recoverable evidence screening for the document QA worker."""
import json
import re


def parse_keep(body, valid_ids):
    choice = body['choices'][0]
    if choice.get('finish_reason') == 'length':
        raise ValueError('screening response truncated')
    content = choice['message'].get('content') or ''
    if not isinstance(content, str):
        raise ValueError('screening content is not text')
    content = re.sub(r'<think>[\s\S]*?</think>', '', content).strip()
    decoder = json.JSONDecoder()
    for start, char in enumerate(content):
        if char != '{':
            continue
        try:
            value, _ = decoder.raw_decode(content[start:])
        except ValueError:
            continue
        keep = value.get('keep') if isinstance(value, dict) else None
        if not isinstance(keep, list):
            continue
        if any(type(v) is not int or v not in valid_ids for v in keep):
            continue
        return set(keep)
    raise ValueError('screening response has no valid keep list')


def screen(payload, sources, call, fallback, cancelled=lambda: False):
    """Retry once. Preserve a valid empty decision; fallback only on errors."""
    diagnostics = []
    for attempt in range(2):
        if cancelled():
            raise InterruptedError('cancelled')
        current = dict(payload)
        current['response_format'] = {'type': 'json_object'}
        current['max_tokens'] = 2048
        if attempt:
            current['messages'] = payload['messages'] + [{
                'role': 'user',
                'content': '仅输出一个JSON对象，格式为 {"keep":[整数编号]}。不要输出解释或思考过程。无相关证据时返回 {"keep":[]}。',
            }]
        try:
            body = call(current)
            keep = parse_keep(body, {s['number'] for s in sources})
            return [s for s in sources if s['number'] in keep], {
                'mode': 'model', 'attempts': attempt + 1, 'errors': diagnostics,
            }
        except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
            diagnostics.append(type(exc).__name__ + ': ' + str(exc)[:180])
    if cancelled():
        raise InterruptedError('cancelled')
    return fallback(), {'mode': 'retrieval_fallback', 'attempts': 2, 'errors': diagnostics}
