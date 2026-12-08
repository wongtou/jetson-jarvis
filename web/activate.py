"""Switch Jarvis after its first two authenticated web turns succeed."""
import json
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path.home() / 'jetson-voice'))
from jarvis_dialogue import CONFIG, SYSTEM

config = json.loads((CONFIG / 'web-bridge.json').read_text())
base = f"http://127.0.0.1:{config['port']}"
marker = CONFIG / 'web-dialogue.enabled'
if marker.exists():
    sys.exit(0)
while True:
    try:
        with urllib.request.urlopen(base + '/health', timeout=3) as response:
            health = json.load(response)
        if health.get('status') in ('healthy', 'starting'):
            break
    except (OSError, ValueError):
        pass
    time.sleep(8)

conversation = None
for prompt, answers in [('17加25等于多少？只说数字。', ('42','四十二')), ('再加一呢？只说数字。', ('43','四十三'))]:
    data = {'model':'auto', 'stream':False, 'messages':[{'role':'system', 'content':SYSTEM}, {'role':'user', 'content':prompt}]}
    if conversation:
        data['conversation_id'] = conversation
    request = urllib.request.Request(base + '/v1/chat/completions', data=json.dumps(data).encode(), headers={
        'Content-Type':'application/json','Authorization':'Bearer '+config['api_keys'][0]})
    with urllib.request.urlopen(request, timeout=config['request_timeout']+30) as response:
        result = json.load(response)
    text = result['choices'][0]['message']['content'].strip()
    expected = any(answer in text for answer in answers)
    current = result.get('conversation_id')
    if not expected or not current or (conversation and conversation != current):
        sys.exit('Web conversation validation did not pass; current voice backend preserved.')
    conversation = current
marker.touch(mode=0o600)
subprocess.run(['systemctl','--user','start','jarvis.service'],check=True)
print('Two real web replies verified; voice backend switched to the ChatGPT web bridge.')
