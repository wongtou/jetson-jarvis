#!/usr/bin/env python3
"""USB speech echo for Jetson. Local Silero VAD, DashScope realtime ASR and TTS."""
import argparse
import base64
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
import fcntl
import json
import os
from pathlib import Path
import queue
import select
import subprocess
import sys
import time
from uuid import uuid4

import numpy as np
import onnxruntime as ort
import websocket

from usb_audio import play, pulse_device
from service_errors import ProviderError
from spoken_numbers import spoken_numbers


ASR = 'qwen3-asr-flash-realtime'
TTS = 'qwen-audio-3.1-tts-flash'
TTS_URL = 'wss://dashscope.aliyuncs.com/api-ws/v1/inference'
TTS_VOICE = 'longshuo_v3.1'
TTS_INSTRUCTIONS = ('像一位在工作台旁汇报情况的专业助手。语气冷静、自然、克制，音量和语速平稳。'
                    '音调起伏小，重点只作轻微强调，陈述句末自然收住。数字和单位读清楚，短句之间稍作停顿。')
BASE = 'wss://dashscope.aliyuncs.com/api-ws/v1/realtime?model='
FRAME = 512  # 32 milliseconds at 16 kHz


class VoiceActivity:
    def __init__(self):
        options = ort.SessionOptions()
        options.intra_op_num_threads = options.inter_op_num_threads = 1
        options.log_severity_level = 3
        model = Path(__file__).parent / 'models/silero_vad_16k_op15.onnx'
        self.net = ort.InferenceSession(str(model), sess_options=options,
                                        providers=['CPUExecutionProvider'])
        self.rate = np.array(16000, dtype=np.int64)
        self.reset()

    def reset(self):
        self.state = np.zeros((2, 1, 128), dtype=np.float32)
        self.context = np.zeros(64, dtype=np.float32)

    def probability(self, pcm):
        samples = np.frombuffer(pcm, dtype='<i2').astype(np.float32) / 32768
        data = np.concatenate((self.context, samples))[None, :]
        output, self.state = self.net.run(None, {'input': data, 'sr': self.rate, 'state': self.state})
        self.context = samples[-64:]
        return float(output.item())


def send(ws, kind, **fields):
    ws.send(json.dumps({'type': kind, 'event_id': uuid4().hex, **fields}, ensure_ascii=False))


def receive(ws, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('语音服务等候超时')
    ws.settimeout(min(15, remaining))
    packet = ws.recv()
    if not packet:
        raise ConnectionResetError('语音连接已关闭')
    event = json.loads(packet)
    details = (event.get('response') or {}).get('status_details') or {}
    error = event.get('error') or details.get('error')
    if error or event['type'] in ('error', 'conversation.item.input_audio_transcription.failed'):
        info = error if isinstance(error, dict) else {}
        raise ProviderError(info.get('code') or info.get('type') or event.get('code') or event['type'],
                            info.get('message') or event.get('message') or error or '')
    return event


def wait_for(ws, kind, timeout=30):
    deadline = time.monotonic() + timeout
    while True:
        event = receive(ws, deadline)
        if event['type'] == kind:
            ws.settimeout(15)
            return event
        if event['type'] == 'session.finished':
            raise RuntimeError(f'会话提前结束 ({kind})')


@contextmanager
def cloud(model, settings):
    key = os.environ.get('DASHSCOPE_API_KEY')
    if not key:
        raise ProviderError('missing_api_key')
    ws = websocket.create_connection(BASE + model, timeout=15, suppress_origin=True,
                                     header={'Authorization': 'Bearer ' + key})
    try:
        wait_for(ws, 'session.created')
        send(ws, 'session.update', session=settings)
        wait_for(ws, 'session.updated')
        yield ws
    finally:
        with suppress(websocket.WebSocketException, OSError):
            ws.close(timeout=1)


def transcribe(chunks):
    settings = {'input_audio_format': 'pcm', 'sample_rate': 16000,
                'input_audio_transcription': {'language': 'zh'}, 'turn_detection': None}
    with cloud(ASR, settings) as ws:
        while True:
            chunk = chunks.get(timeout=12)
            if chunk is None:
                break
            send(ws, 'input_audio_buffer.append', audio=base64.b64encode(chunk).decode('ascii'))
        send(ws, 'input_audio_buffer.commit')
        return wait_for(ws, 'conversation.item.input_audio_transcription.completed', timeout=60).get('transcript', '').strip()


class SpeechSession:
    """Send one speech task per segment and reuse the connection between segments."""
    def __init__(self):
        self.ws = None

    def close(self):
        if self.ws is not None:
            with suppress(websocket.WebSocketException, OSError):
                self.ws.close(timeout=1)
            self.ws = None

    def synthesize(self, text, *, checkpoint=None):
        if checkpoint:
            checkpoint()
        if self.ws is None:
            key = os.environ.get('DASHSCOPE_API_KEY')
            if not key:
                raise ProviderError('missing_api_key')
            self.ws = websocket.create_connection(TTS_URL, timeout=15, suppress_origin=True,
                                                  header={'Authorization': 'Bearer ' + key})
        task = uuid4().hex

        def command(action, payload):
            self.ws.send(json.dumps({'header': {'action': action, 'task_id': task, 'streaming': 'duplex'},
                                     'payload': payload}, ensure_ascii=False))

        parameters = {'voice': TTS_VOICE, 'format': 'pcm', 'sample_rate': 24000,
                      'text_type': 'PlainText', 'instruction': TTS_INSTRUCTIONS}
        command('run-task', {'task_group': 'audio', 'task': 'tts', 'function': 'SpeechSynthesizer',
                             'model': TTS, 'parameters': parameters, 'input': {}})
        audio = bytearray()
        deadline = time.monotonic() + 120
        while True:
            if checkpoint:
                checkpoint()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('语音合成等候超时')
            self.ws.settimeout(min(15, remaining))
            packet = self.ws.recv()
            if not packet:
                raise ConnectionResetError('语音合成连接已关闭')
            if isinstance(packet, bytes):
                audio.extend(packet)
                continue
            header = json.loads(packet)['header']
            if header.get('task_id') != task:
                raise RuntimeError('语音合成返回了其他任务的事件')
            event = header['event']
            if event == 'task-failed':
                raise ProviderError(header.get('error_code'), header.get('error_message'))
            if event == 'task-started':
                command('continue-task', {'input': {'text': spoken_numbers(text)}})
                command('finish-task', {'input': {}})
            elif event == 'task-finished':
                if not audio or len(audio) % 2:
                    raise RuntimeError('语音合成没有返回完整音频。')
                return bytes(audio)


def synthesize(text):
    session = SpeechSession()
    try:
        return session.synthesize(text)
    finally:
        session.close()


def frames(mic, wait, first_frame_timeout=None):
    cmd = ['parec', '--raw', '--format=s16le', '--channels=1', '--rate=16000',
           '--latency-msec=40', '--device=' + mic, '--client-name=Jetson Voice', '--stream-name=USB microphone']
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, bufsize=0)
    try:
        fd = proc.stdout.fileno()
        pending = bytearray()
        deadline = time.monotonic() + wait if wait else None
        first_deadline = time.monotonic() + first_frame_timeout if first_frame_timeout else None
        while True:
            if first_deadline and time.monotonic() >= first_deadline:
                raise TimeoutError('USB 麦克风启动超时。')
            if deadline and time.monotonic() >= deadline:
                raise TimeoutError('等待语音超时。')
            if not select.select([fd], [], [], 2)[0]:
                if proc.poll() is not None:
                    raise RuntimeError('USB 麦克风录音意外停止。')
                continue
            block = os.read(fd, FRAME * 2 - len(pending))
            if not block:
                raise RuntimeError('USB 麦克风没有返回音频。')
            pending.extend(block)
            if len(pending) == FRAME * 2:
                first_deadline = None
                yield bytes(pending)
                pending.clear()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        proc.stdout.close()


def listen(vad, mic, wait):
    vad.reset()
    # Keep quiet opening syllables when the microphone is across the room.
    preroll = deque(maxlen=48)
    stream = frames(mic, wait)
    active = None
    chunks = queue.Queue()
    voiced = quiet = count = 0
    print('正在聆听，请说一句话。', flush=True)
    with ThreadPoolExecutor(max_workers=1) as worker:
        try:
            for pcm in stream:
                probability = vad.probability(pcm)
                if active is None:
                    preroll.append(pcm)
                    voiced = voiced + 1 if probability >= 0.50 else 0
                    if voiced < 3:
                        continue
                    chunks.put(b''.join(preroll))
                    active = worker.submit(transcribe, chunks)
                else:
                    if active.done():
                        return active.result()
                    chunks.put(pcm)
                quiet = quiet + 1 if probability < 0.35 else 0
                count += 1
                if quiet >= 25 or count >= 937:  # 0.8 s trailing silence, 30 s maximum utterance
                    break
        finally:
            stream.close()
            chunks.put(None)
        return active.result() if active else ''


def main():
    parser = argparse.ArgumentParser(description='USB 麦克风中文识别并原速复读，Ctrl+C 停止。')
    parser.add_argument('--once', action='store_true', help='成功复读一句后退出')
    parser.add_argument('--wait', type=int, default=0, help='单轮录音最长秒数，默认持续等待')
    parser.add_argument('--volume', type=int, choices=range(30, 51), default=30, metavar='30..50')
    args = parser.parse_args()
    if args.wait < 0:
        parser.error('--wait 必须为非负数')
    lock = open(f'/run/user/{os.getuid()}/jetson-voice.lock', 'a')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise RuntimeError('语音复读已经在运行。')
    mic, sink = pulse_device('sources'), pulse_device('sinks')
    subprocess.run(['pactl', 'set-sink-volume', sink, f'{args.volume}%'], check=True)
    for kind, name in [('source', mic), ('sink', sink)]:
        subprocess.run(['pactl', f'set-{kind}-mute', name, '0'], check=True)
    vad = VoiceActivity()
    print(f'USB 麦克风和喇叭已就绪，播放音量 {args.volume}%。Ctrl+C 停止。', flush=True)
    while True:
        text = listen(vad, mic, args.wait)
        if not text:
            print('没有识别到清晰的文字。', flush=True)
            if args.once:
                raise RuntimeError('本次识别为空。')
            continue
        print('识别：' + text, flush=True)
        audio = synthesize(text)
        print('开始复读。', flush=True)
        play(sink, audio)
        print('复读完成。', flush=True)
        if args.once:
            break
        time.sleep(0.35)  # Let the speaker tail fade before reopening the microphone.


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print('\n已停止。')
    except Exception as exc:
        print('语音复读失败：' + str(exc).replace(os.getenv('DASHSCOPE_API_KEY') or '\0', '[已隐藏]'), file=sys.stderr)
        sys.exit(1)
