"""Read account status on demand and build a reply from local audio clips."""
from datetime import datetime
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import selectors
import shutil
import subprocess
import time
from zoneinfo import ZoneInfo

from spoken_numbers import DIGITS, cardinal
from voice_settings import CONFIG


UNITS = {'十': 'n10', '百': 'hundred', '千': 'thousand', '万': 'wan', '亿': 'yi'}


def number_clips(whole):
    return [f'n{DIGITS.index(c)}' if c in DIGITS else UNITS[c] for c in cardinal(str(whole))]


def quota_clips(result, now=None):
    now = time.time() if now is None else now
    buckets = result.get('rateLimitsByLimitId') or {}
    snap = buckets.get('codex') if buckets else result.get('rateLimits')
    if not isinstance(snap, dict) or snap.get('limitId') not in (None, 'codex'):
        return ['q-failed']
    windows = {w.get('windowDurationMins'): w for w in (snap.get('primary'), snap.get('secondary'))
               if isinstance(w, dict)}
    clips = ['q-source']
    for duration, label in ((300, 'five'), (10080, 'week')):
        w = windows.get(duration, {})
        used = w.get('usedPercent')
        if type(used) is not int or not 0 <= used <= 100:
            clips.append('q-missing-' + label)
            continue
        clips.extend(['q-' + label, *number_clips(100 - used)])
        reset = w.get('resetsAt')
        if type(reset) is not int or not now < reset < 253402214400:
            clips.append('q-no-reset')
            continue
        dt = datetime.fromtimestamp(reset, ZoneInfo('Asia/Shanghai'))
        clips.extend(['q-reset', *number_clips(dt.month), 'q-month', *number_clips(dt.day), 'q-day',
                      *number_clips(dt.hour), 'q-hour', *number_clips(dt.minute), 'q-minute'])
    return clips


def read_quota_rpc(binary, home):
    """Speak the official stdio protocol. Never start a model turn."""
    env = dict(os.environ, CODEX_HOME=str(home))
    for key in ('OPENAI_API_KEY', 'CODEX_API_KEY'):
        env.pop(key, None)
    args = [binary, '-c', 'cli_auth_credentials_store="file"', 'app-server', '--listen', 'stdio://']
    proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            env=env, cwd=home)
    deadline = time.monotonic() + 18
    buffer = b''
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout, selectors.EVENT_READ)

            def send(message):
                proc.stdin.write(json.dumps(message).encode() + b'\n')
                proc.stdin.flush()

            def request(i, method, params):
                nonlocal buffer
                send({'id': i, 'method': method, 'params': params})
                while time.monotonic() < deadline:
                    if b'\n' not in buffer:
                        if not selector.select(max(0, deadline - time.monotonic())):
                            break
                        data = os.read(proc.stdout.fileno(), 65536)
                        if not data or len(buffer) > 2_000_000:
                            raise OSError('invalid RPC stream')
                        buffer += data
                        continue
                    line, buffer = buffer.split(b'\n', 1)
                    msg = json.loads(line)
                    if msg.get('id') != i or 'method' in msg:
                        continue
                    if not isinstance(msg.get('result'), dict):
                        raise ValueError('quota RPC failed')
                    return msg['result']
                raise TimeoutError()

            request(1, 'initialize', {'clientInfo': {'name': 'jarvis_quota', 'version': '1'}})
            send({'method': 'initialized'})
            account = request(2, 'account/read', {'refreshToken': False}).get('account') or {}
            if account.get('type') != 'chatgpt':
                return ['q-login']
            return quota_clips(request(3, 'account/rateLimits/read', {}))
    finally:
        try:
            proc.stdin.close()
        except BrokenPipeError:
            pass
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        proc.stdout.close()


def codex_limits(config=CONFIG):
    home = config / 'codex-quota'
    if not (home / 'auth.json').is_file():
        return ['q-login']
    binary = Path.home() / '.local/bin/codex'
    try:
        return read_quota_rpc(str(binary) if binary.is_file() else shutil.which('codex') or 'codex', home)
    except (OSError, ValueError, TypeError, AttributeError):
        return ['q-failed']


def balance_clips(amount, currency):
    unit = {'CNY': 'yuan', 'USD': 'usd'}.get(currency)
    try:
        value = Decimal(str(amount).replace(',', ''))
        if (not unit or not value.is_finite() or abs(value.adjusted()) > 32
                or abs(value.as_tuple().exponent) > 32):
            return ['b-failed']
        whole, _, fraction = format(value.copy_abs(), 'f').partition('.')
    except (ValueError, InvalidOperation):
        return ['b-failed']
    fraction = fraction.rstrip('0')
    return (['b-cash'] + (['negative'] if value < 0 else []) + number_clips(whole)
            + (['point', *['n' + d for d in fraction]] if fraction else []) + [unit])


def aliyun_balance(config=CONFIG):
    """Only the named OAuth profile is used. Do not prompt from the voice service."""
    binary = Path.home() / '.local/bin/aliyun'
    args = [str(binary) if binary.is_file() else shutil.which('aliyun') or 'aliyun',
            'bssopenapi', 'QueryAccountBalance', '--region', 'cn-qingdao', '--profile', 'jarvis-billing',
            '--language', 'en']
    env = {k: v for k, v in os.environ.items() if not k.startswith(('ALIBABA_CLOUD_', 'ALICLOUD_'))}
    try:
        result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                env=env, timeout=14)
        if result.returncode:
            message = (result.stderr + result.stdout).lower()
            if any(s in message for s in ('forbidden', 'denied', 'permission', 'unauthorized', 'not authorized')):
                return ['b-denied']
            if any(s in message for s in ('unknown profile', 'invalid_grant', 'refresh token',
                                          'refresh_token', 'login', 'expired', 'authenticate mode')):
                return ['b-auth']
            return ['b-failed']
        body = json.loads(result.stdout)
        if body.get('Success') is True and isinstance(body.get('Data'), dict):
            return balance_clips(body['Data'].get('AvailableCashAmount'), body['Data'].get('Currency'))
        code = str(body.get('Code', '')).lower()
        return ['b-denied' if any(s in code for s in ('forbidden', 'denied', 'unauthor', 'permission')) else 'b-failed']
    except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired):
        return ['b-failed']
