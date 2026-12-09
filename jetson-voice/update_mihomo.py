"""Refresh subscription routing without replacing local ports or controller settings."""
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
from urllib.request import build_opener, ProxyHandler, Request

import yaml


DIRECTORY = Path.home() / '.config/mihomo'
ROUTING = ('proxies', 'proxy-groups', 'rules', 'proxy-providers', 'rule-providers', 'sub-rules')


class Controller(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(DIRECTORY / 'control.sock'))


def reload_config(path, secret):
    client = Controller('localhost', timeout=15)
    try:
        headers = {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + secret}
        client.request('PUT', '/configs?force=true', json.dumps({'path': str(path)}), headers)
        response = client.getresponse()
        if response.status != 204:
            raise RuntimeError('proxy reload failed')
    finally:
        client.close()


def refresh():
    path = DIRECTORY / 'config.yaml'
    previous = path.read_bytes()
    config = yaml.safe_load(previous)
    url = (DIRECTORY / 'subscription.url').read_text().strip()
    if not url.startswith('https://'):
        raise ValueError('HTTPS subscription required')
    request = Request(url, headers={'User-Agent': 'clash-verge/v2.5.10'})
    with build_opener(ProxyHandler({})).open(request, timeout=20) as response:
        if not response.geturl().startswith('https://'):
            raise ValueError('insecure subscription response')
        raw = response.read(8 * 1024 * 1024 + 1)
    if len(raw) > 8 * 1024 * 1024:
        raise ValueError('subscription too large')
    subscription = yaml.safe_load(raw)
    if (not isinstance(subscription, dict) or not (subscription.get('proxies') or subscription.get('proxy-providers'))
            or not subscription.get('rules') or not subscription.get('proxy-groups')):
        raise ValueError('incomplete subscription')
    if all(config.get(k) == subscription.get(k) for k in ROUTING):
        print('Subscription checked. Routing is current.')
        return
    for key in ROUTING:
        if key in subscription:
            config[key] = subscription[key]
        else:
            config.pop(key, None)
    binary = Path.home() / '.local/bin/mihomo'
    with tempfile.TemporaryDirectory(dir=DIRECTORY) as tmp:
        candidate = Path(tmp) / 'candidate.yaml'
        candidate.write_text(yaml.safe_dump(config, allow_unicode=True, sort_keys=False))
        candidate.chmod(0o600)
        subprocess.run([binary, '-t', '-d', DIRECTORY, '-f', candidate], check=True, timeout=30,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if path.read_bytes() != previous:
            raise RuntimeError('local configuration changed')
        backup = Path(tmp) / 'previous.yaml'
        shutil.copy2(path, backup)
        os.replace(candidate, path)
        try:
            reload_config(path, config.get('secret') or '')
        except Exception:
            os.replace(backup, path)
            reload_config(path, config.get('secret') or '')
            raise
    print('Subscription updated.')


if __name__ == '__main__':
    try:
        refresh()
    except Exception as exc:
        # Provider URLs and node credentials must not appear in the journal.
        print('Subscription check failed (' + type(exc).__name__ + ').', file=sys.stderr)
        sys.exit(1)
