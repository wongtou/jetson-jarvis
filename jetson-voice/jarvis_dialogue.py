"""Dialogue backends for the spoken Jetson assistant."""

import json
import os
from pathlib import Path
import urllib.request

from service_errors import service_call


CONFIG = Path.home() / '.config' / 'jetson-voice'
SYSTEM = (
    '你是贾维斯，正在和面前的人语音交谈。回答会直接念出来。'
    '默认说简体中文，第一句就给答案。算术、确认和简单事实只说结果和必要单位。'
    '一般问题用一两句口语，尽量六十字以内。复杂问题先说结论和最重要的理由。'
    '明确要求详细解释、讲故事或逐步指导时按所需长度讲完，每句话短一些。'
    '保留必要的条件和安全信息。追问只接着说新内容。'
    '不要每轮都反问要不要继续。不要写标题、Markdown、表格或网址。'
    '结合本轮追问。无法确认的事实就说明，不编造设备状态或已经执行的动作。'
)


def request_reply(question, history, *, checkpoint=None):
    if checkpoint:
        checkpoint()
    plan = CONFIG / 'chatgpt-plan.model'
    if os.environ.get('JARVIS_DIALOGUE_BACKEND') == 'chatgpt-plan' or plan.exists():
        from plan_dialogue import request_plan_reply
        with service_call('chat'):
            return request_plan_reply(question, history, SYSTEM, plan, checkpoint=checkpoint)
    web = (CONFIG / 'web-dialogue.enabled').exists()
    with service_call('web' if web else 'chat'):
        return _request_reply(question, history, web)


def _request_reply(question, history, web):
    config_file = CONFIG / 'web-bridge.json'
    prior = [{'role': item['role'], 'content': item['content']} for item in history]
    messages = [{'role': 'system', 'content': SYSTEM}]
    if web:
        config = json.loads(config_file.read_text(encoding='utf-8'))
        url = f"http://127.0.0.1:{config['port']}/v1/chat/completions"
        key = config['api_keys'][0]
        body = {'model': 'auto', 'stream': False}
        conversation = history[-1].get('web_conversation_id') if history else None
        if conversation:
            body['conversation_id'] = conversation
        else:
            messages.extend(prior)
        timeout = config['request_timeout'] + 30
    else:
        url = 'https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions'
        key = os.environ['DASHSCOPE_API_KEY']
        body = {'model': 'qwen-flash', 'max_tokens': 280, 'enable_thinking': False}
        messages.extend(prior)
        timeout = 22
    body['messages'] = [*messages, question]
    request = urllib.request.Request(url, data=json.dumps(body).encode(), headers={
        'Content-Type': 'application/json', 'Authorization': 'Bearer ' + key})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        result = json.load(response)
    reply = {'role': 'assistant', 'content': result['choices'][0]['message']['content'].strip()}
    if not reply['content']:
        raise ValueError('回答为空')
    if web and result.get('conversation_id'):
        reply['web_conversation_id'] = result['conversation_id']
    return reply
