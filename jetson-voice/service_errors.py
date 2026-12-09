"""Translate service failures to short, prerecorded prompts. No network I/O for playback."""

from contextlib import contextmanager
from concurrent.futures import CancelledError
import errno
import json
import socket
from urllib.error import HTTPError, URLError


class ProviderError(RuntimeError):
    def __init__(self, code, message=''):
        self.code = str(code)
        self.detail = str(message)[:1000]
        super().__init__(self.code)


class ServiceFailure(Exception):
    def __init__(self, stage, reason):
        self.stage = stage
        self.reason = reason
        super().__init__(f'{stage}/{reason}')

    def prompts(self):
        if self.reason == 'unclear':
            return ('reason-unclear',)
        label = 'dialogue' if self.stage in ('chat', 'web') else self.stage
        return ('stage-' + label, 'reason-' + self.reason)


def error_fields(body):
    if not body:
        return '', ''
    try:
        data = json.loads(body)
    except (ValueError, TypeError):
        return '', ''
    if not isinstance(data, dict):
        return '', ''
    detail = data.get('error')
    if not isinstance(detail, dict):
        detail = data
    code = detail.get('code') or detail.get('type') or ''
    return str(code), str(detail.get('message') or '')[:1000]


def classify(stage, exc):
    status = getattr(exc, 'status_code', None)
    if isinstance(exc, ProviderError):
        code, message = exc.code, exc.detail
    elif isinstance(exc, HTTPError):
        status = exc.code
        try:
            code, message = error_fields(exc.read(8192))
        except OSError:
            code, message = '', ''
        finally:
            exc.close()
    else:
        code, message = error_fields(getattr(exc, 'resp_body', None))

    info = (code + ' ' + message).lower()
    cause = exc.reason if isinstance(exc, URLError) else exc
    network = (
        isinstance(cause, (socket.gaierror, TimeoutError, ConnectionError))
        or getattr(cause, 'errno', None) in (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN)
        or type(cause).__name__ in ('WebSocketTimeoutException','WebSocketConnectionClosedException',
                                    'WebSocketAddressException','WebSocketProxyException')
    )
    if stage == 'web':
        if isinstance(cause, ConnectionRefusedError):
            return 'bridge'
        if code == 'auth_error':
            return 'bridge-key'
        if code == 'invalid_api_key' or 'auth_required' in info:
            return 'login'
        if code == 'lock_timeout' or status == 429:
            return 'limit'
        if network or status in (408, 504) or 'timed out' in info or 'err_timed_out' in info or 'err_internet_disconnected' in info:
            return 'web-timeout'
        if code == 'owned_tab_required' or 'chrome_crash' in info:
            return 'bridge'
        return 'service'

    if status == 402 or any(t in info for t in ('arrearage','accountoverdue','insufficient balance',
            'unpaid fees','out of credits','account is in good standing','欠费','余额不足')):
        return 'billing'
    if any(t in info for t in ('allocationquota.freetieronly','free allocated quota exceeded',
            'free tier of the model has been exhausted','免费额度已用完')):
        return 'free-quota'
    if status == 429 or any(t in info for t in ('throttling', 'limitrequests', 'rate_limit', 'rate limit',
            'limit_requests','too many requests','insufficient_quota','resourceexhausted')):
        return 'limit'
    if status in (401, 403) or any(t in info for t in ('invalidapikey','invalid_api_key','accessdenied',
            'access_denied','unauthorized','missing_api_key','invalid api key','forbidden')):
        return 'access'
    if network or status in (408, 504) or any(t in info for t in ('timed out','connection reset','network error')):
        return 'network'
    return 'service'


@contextmanager
def service_call(stage):
    try:
        yield
    except (ServiceFailure, CancelledError):
        raise
    except Exception as exc:
        raise ServiceFailure(stage, classify(stage, exc)) from exc
