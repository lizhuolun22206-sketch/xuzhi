import sys
"""Retry transient OXR transport errors without weakening TLS validation."""
import http.client
import socket
import ssl
import time
import urllib.error


def transient_error(exc):
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in (408, 429, 500, 502, 503, 504)
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    if isinstance(reason, ssl.SSLCertVerificationError):
        return False
    return isinstance(reason, (ssl.SSLEOFError, ssl.SSLZeroReturnError,
                               ConnectionError, TimeoutError, socket.timeout,
                               http.client.RemoteDisconnected)) or (
        isinstance(exc, urllib.error.URLError) and any(
            word in str(reason).lower() for word in
            ('eof occurred', 'timed out', 'connection reset', 'temporary failure')))


def retry_oxr(call, report, sleep=time.sleep):
    for attempt in range(4):
        try:
            return call()
        except (OSError, http.client.HTTPException) as exc:
            if attempt == 3 or not transient_error(exc):
                raise
            delay = (5, 15, 30)[attempt]
            if isinstance(exc, urllib.error.HTTPError):
                try:
                    delay = max(delay, min(120, int(exc.headers.get('Retry-After', '0'))))
                except (AttributeError, TypeError, ValueError):
                    pass
            report('retrying', f'OXR连接中断或服务繁忙，{delay}秒后自动重试（{attempt+1}/3）')
            sleep(delay)
