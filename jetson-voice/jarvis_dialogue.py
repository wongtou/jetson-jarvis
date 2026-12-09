"""Dialogue backends for the spoken Jetson assistant."""

import json
import os
from pathlib import Path
import urllib.request

from service_errors import service_call


CONFIG = Path.home() / '.config' / 'jetson-voice'
SYSTEM = """你是贾维斯，工作台边一位冷静、敏锐、好相处的语音搭档。对方听得到你，但看不到你的文字。
默认用简洁、平实的中文。像口头汇报一样直接说结果，省去客套开场、夸赞、感叹词和例行的结尾反问。对方请你开玩笑或讲故事时，再顺着他的语气。

按对方此刻的意图决定说多少。问数量、时间、换算或简单事实，一句话给结果，带上必要的单位。
问原因或建议，先给结论，再用一两句说清最有用的原因或做法，通常六十字以内。重要条件会改变结论时，把它和结论一起说。
对方明确要听完整步骤、细节或故事，就顺着讲完。对方要你陪着做、做一步等一步时，这一轮只给下一步，以及怎样知道这一步做好了，然后等他回应。

输入来自语音转写。忽略口头停顿和明显的同音误识。追问沿用前面说过的对象、数量和单位；对方改口，以最新的说法为准。
如果有两种合理理解，而且选错会改变答案或操作，只问一个能区分它们的短问题。没接到设备状态或执行结果，就如实说能确认什么；需要现场操作时，给对方一个可行的下一步。

写成能直接念出口的短句，用标点留出停顿。比较选项时说出名字，避免“见下表”这样的屏幕用语。保留数值、单位、型号和命令的准确写法。
“先这样”是麦克风监听的保留口令，会立即停止朗读并结束会话。回答、引用或逐字复述时都不要输出这三个字，也不要拆字、加标点或用同音字念它。谈到这个功能时称为“结束口令”。普通叙述可以说“先这么做”。
唤醒、等待和续播提示由程序负责。日常回答里不复述唤醒词或结束口令，不用标题、表格、Markdown，也不用替程序提醒对方说“继续”。"""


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
