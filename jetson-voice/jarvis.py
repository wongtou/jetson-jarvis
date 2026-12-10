"""Offline keyword-gated Chinese voice assistant for the Jetson USB audio device."""
from collections import deque
from concurrent.futures import CancelledError, ThreadPoolExecutor
from contextlib import closing, ExitStack
from dataclasses import dataclass
import os
from pathlib import Path
import queue
import re
import signal as process_signals
import subprocess
from threading import Event, Lock, Thread
import time

import numpy as np
import sherpa_onnx
import voice
import voice_admin
from jarvis_dialogue import request_reply
from service_errors import ServiceFailure, service_call
from spoken_reply import Conversation, FIRST_PAGE, NEXT_PAGE, wants_detail, wants_more
from turn_status import LastTurn
from usb_audio import interrupt_devices
from local_alarm import AlarmDue, AlarmGate
from local_agenda import local_pcm
from local_notebook import buffered_frames, capture
from organizer import Organizer, intent as organizer_intent

ROOT = Path(__file__).resolve().parent
RATE = 16000
STEP = voice.FRAME / RATE
WAKE, ADMIN, STOP = '贾维斯', '奥特曼', '先这样'
LOG_LOCK = Lock()
desktop_ready_requested = False
alarm_gate = None


def request_desktop_ready(signum, frame):
    global desktop_ready_requested
    desktop_ready_requested = True



def event(message):
    with LOG_LOCK:
        print(f"{time.strftime('%H:%M:%S')} {message}", flush=True)

class EndConversation(CancelledError):
    """The local stop command takes precedence over the current turn."""


def check_stopped(signal):
    if alarm_gate is not None and alarm_gate.active():
        raise AlarmDue()
    if signal is not None and signal.is_set():
        raise EndConversation()


INTERRUPT = re.compile(
    r'(?:贾维斯)?(?:请)?(先这样|先就这样|停一下|停止播放|暂停播放|暂停|打住|'
    r'别说了|别讲了|别念了|不用讲了)(?:吧|了)?'
)


def compact_text(text):
    return re.sub(r'[\W_]+', '', text).replace('這', '这').replace('樣', '样')


def interrupt_text(text, playback_text=''):
    match = INTERRUPT.fullmatch(compact_text(text))
    return bool(match and match[1] not in playback_text)


def stop_text(text):
    compact = compact_text(text)
    return STOP in compact or '先就这样' in compact or interrupt_text(text)


class Keywords:
    def __init__(self, stop_only=False, filename=None):
        folder = ROOT / 'models/kws'
        self.engine = sherpa_onnx.KeywordSpotter(
            tokens=str(folder / 'tokens.txt'), encoder=str(folder / 'encoder.onnx'),
            decoder=str(folder / 'decoder.onnx'), joiner=str(folder / 'joiner.onnx'),
            keywords_file=str(folder / (filename or ('stop.txt' if stop_only else 'keywords.txt'))), keywords_score=1.5,
            keywords_threshold=0.22 if stop_only else 0.25, num_trailing_blanks=1, num_threads=1)

    def first(self, pcm):
        stream = self.engine.create_stream()
        samples = np.frombuffer(pcm, '<i2').astype('float32') / 32768
        stream.accept_waveform(RATE, samples)
        stream.accept_waveform(RATE, np.zeros(10000, 'float32'))
        stream.input_finished()
        while self.engine.is_ready(stream):
            self.engine.decode_stream(stream)
            # The native result must be read once: another read can consume the hit.
            result = self.engine.keyword_spotter.get_result(stream)
            if result.keyword.strip() and result.timestamps:
                return result.keyword.strip(), result.timestamps[-1]
        return '', 0.0


class LocalCommands:
    def __init__(self):
        folder = ROOT / 'models/stop-asr'
        self.asr = sherpa_onnx.OfflineRecognizer.from_paraformer(
            tokens=str(folder / 'tokens.txt'), paraformer=str(folder / 'model.int8.onnx'),
            num_threads=2)
        self.lock = Lock()

    def transcribe(self, pcm):
        stream = self.asr.create_stream()
        stream.accept_waveform(RATE, np.frombuffer(pcm, '<i2').astype('float32') / 32768)
        with self.lock:
            self.asr.decode_stream(stream)
        return stream.result.text


class StopMonitor:
    """Spot stop words continuously; confirm short commands locally during a reply."""
    def __init__(self, mic, keys, commands):
        self.signal = Event()
        self.closed = Event()
        self.busy = Event()
        self.busy.set()
        self.playback = ('', 0.)
        self.thread = Thread(target=self.listen, args=(mic, keys.engine, commands), daemon=True)
        self.thread.start()

    def hears_interrupt(self, text):
        spoken, until = self.playback
        return interrupt_text(text, spoken if time.monotonic() < until else '')

    def listen(self, mic, engine, commands):
        try:
            stream = engine.create_stream()
            recent = deque(maxlen=52)  # 1.66 seconds; overlapping windows do not require a quiet gap.
            hop = 0
            pending = None
            with ThreadPoolExecutor(max_workers=1) as verifier, closing(voice.frames(mic, 0)) as frames:
                for frame in frames:
                    if self.closed.is_set():
                        return
                    samples = np.frombuffer(frame, '<i2').astype('float32') / 32768
                    stream.accept_waveform(RATE, samples)
                    while engine.is_ready(stream):
                        engine.decode_stream(stream)
                        hit = engine.get_result(stream)
                        if hit and (hit == STOP or self.busy.is_set()) and self.hears_interrupt(hit):
                            event('本地中断：离线关键词')
                            self.signal.set()
                            return
                        if hit:
                            engine.reset_stream(stream)
                    if pending is not None and pending.done():
                        try:
                            text = pending.result()
                        except Exception as exc:
                            event('本地短句复核不可用：' + type(exc).__name__)
                            commands = None
                        else:
                            if self.busy.is_set() and self.hears_interrupt(text):
                                event('本地中断：离线短句')
                                self.signal.set()
                                return
                        pending = None
                    if not self.busy.is_set():
                        recent.clear()
                        hop = 0
                        continue
                    recent.append(frame)
                    hop += 1
                    if hop < 18 or pending is not None or commands is None:
                        continue
                    hop = 0
                    pcm = np.frombuffer(b''.join(recent), '<i2').astype('float32')
                    peak = np.max(np.abs(pcm))
                    if peak < 150:
                        continue
                    # The echo canceller can leave a distant speaker quiet. Apply bounded,
                    # window-wide gain to preserve Mandarin syllables and avoid clipping.
                    pcm *= min(8., 16000. / peak)
                    # Keep reading the live keyword stream while the larger model decodes.
                    pending = verifier.submit(commands.transcribe, pcm.astype('<i2').tobytes())
        except Exception as exc:
            event('本地结束监听异常：' + type(exc).__name__)

    def close(self):
        self.signal.set()
        self.closed.set()
        self.thread.join(timeout=3)


def play_until_stopped(sink, pcm, signal, *, allow_button=False):
    global desktop_ready_requested
    check_stopped(signal)
    if signal is None and alarm_gate is None:
        voice.play(sink, pcm)
        return
    if signal is None:
        signal = Event()
    cmd = ['pacat', '--playback', '--raw', '--format=s16le', '--rate=24000',
           '--channels=1', '--latency-msec=60', '--device=' + sink, '--client-name=Jarvis']
    with os.fdopen(os.memfd_create('jarvis-playback'), 'w+b') as source:
        source.write(pcm)
        source.seek(0)
        with subprocess.Popen(cmd, stdin=source) as proc:
            deadline = time.monotonic() + len(pcm) / 48000 + 10
            try:
                while proc.poll() is None:
                    check_stopped(signal)
                    if allow_button and desktop_ready_requested:
                        desktop_ready_requested = False
                        signal.set()
                    if signal.wait(.04):
                        raise EndConversation()
                    if time.monotonic() >= deadline:
                        raise TimeoutError('扬声器播放超时')
                if proc.returncode:
                    raise RuntimeError('扬声器播放失败')
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()


@dataclass
class Utterance:
    pcm: bytes
    speech_end: float


def utterances(mic, vad, deadline, signal=None, on_start=None):
    """A deadline applies to starting speech; a turn in progress can finish."""
    vad.reset()
    pre = deque(maxlen=46)
    current = []
    voiced = quiet = last_voice = 0
    last_hint = float('-inf')
    source = voice.frames(mic, 0, first_frame_timeout=8) if on_start else voice.frames(mic, 0)
    with closing(source) as stream:
        if on_start:
            vad.probability(next(stream))
            on_start(stream)
            vad.reset()
            event('离线待命')
        for frame in stream:
            if desktop_ready_requested and deadline is None and not current:
                return
            check_stopped(signal)
            probability = vad.probability(frame)
            if not current:
                now = time.monotonic()
                if deadline is not None:
                    if now < deadline and probability >= .15:
                        last_hint = now
                    if now >= deadline and (last_hint < deadline - .24 or now > deadline + .24):
                        return
                pre.append(frame)
                voiced = voiced + 1 if probability >= 0.40 else 0
                if voiced < 2:
                    continue
                current = list(pre)
                pre.clear()
                last_voice = len(current)
            else:
                current.append(frame)
            if probability >= 0.35:
                last_voice = len(current)
                quiet = 0
            else:
                quiet += 1
            if quiet < 25 and len(current) < 938:
                continue
            yield Utterance(b''.join(current), last_voice * STEP)
            current = []
            quiet = voiced = 0
            vad.reset()


def conversation_input(mic, vad, keys, local_commands, deadline, signal=None, on_start=None,
                       *, has_remainder=False, settings_mode=False, notebook=False):
    active = deadline is not None
    with closing(utterances(mic, vad, deadline, signal, on_start)) as segments:
        for utterance in segments:
            if notebook:
                check_stopped(signal)
                command = local_commands.transcribe(utterance.pcm)
                if interrupt_text(command):
                    return 'stop', None
                if has_remainder and wants_more(command):
                    return 'resume', command
                return 'ask', utterance.pcm
            keyword, end = keys.first(utterance.pcm)
            local_text = None
            # A standalone three-syllable wake word is sometimes too short for KWS.
            if keyword == ADMIN or (not keyword and utterance.speech_end <= 3.5):
                local_text = local_commands.transcribe(utterance.pcm)
                match = re.match(r'^\s*(?:嘿|喂|你好)?[\s，,。！!]*[奥奧]\s*特\s*曼[\s，,。！!？?]*', local_text)
                if match:
                    command = local_text[match.end():].strip()
                    if not command:
                        return 'admin-wake', None
                    if organizer_intent(command) or voice_admin.local_query(command) or re.search(r'设置|音量|声音|模型|思考|回答|调[大小高低]', command):
                        return 'admin-command', command
            if keyword == STOP:
                if active:
                    return 'stop', None
                continue
            if keyword == WAKE:
                if utterance.speech_end - end < 0.40:
                    return 'wake', None
                # Start near the last wake syllable so a joined question is not clipped.
                pcm = utterance.pcm[int((end + .08) * RATE) * 2:]
                if keys.first(pcm)[0] == STOP:
                    return 'stop', None
            elif active:
                pcm = utterance.pcm
            else:
                continue
            text = local_text if local_text is not None else local_commands.transcribe(pcm)
            check_stopped(signal)
            if stop_text(text):
                return 'stop', None
            if settings_mode and keyword != WAKE:
                return 'admin-command', text
            if has_remainder and wants_more(text):
                return 'resume', text
            return 'ask', pcm
    if not active and desktop_ready_requested:
        return 'desktop-ready', None
    return 'timeout', None


def recognize(audio, show_text, signal):
    check_stopped(signal)
    event('调用语音识别')
    chunks = queue.Queue()
    for i in range(0, len(audio), 6400):
        chunks.put(audio[i:i + 6400])
    chunks.put(None)
    with service_call('asr'):
        text = voice.transcribe(chunks).strip()
    check_stopped(signal)
    if stop_text(text):
        signal.set()
        raise EndConversation()
    if not text:
        raise ServiceFailure('asr', 'unclear')
    if show_text:
        event('问题：' + text)
    return text


def synthesize_part(speech, part, signal):
    for attempt in range(2):
        check_stopped(signal)
        try:
            with service_call('tts'):
                return speech.synthesize(part, checkpoint=lambda: check_stopped(signal))
        except ServiceFailure as exc:
            speech.close()
            if attempt or exc.reason != 'network':
                raise
            event('语音合成连接中断，重试当前段')


def await_stage(task, output, signal, *, waiting_for_model=False):
    start = time.monotonic()
    cues = deque([(3, 'pending')])
    if waiting_for_model:
        cues.append((10, 'waiting'))
    while not task.done():
        check_stopped(signal)
        if cues and time.monotonic() - start >= cues[0][0]:
            output(cues.popleft()[1], signal=signal)
        else:
            signal.wait(.05)
    check_stopped(signal)
    return task.result()


def answer(audio, conversation, output, worker, show_text, signal, *, progress=lambda stage: None):
    progress('asr')
    task = worker.submit(recognize, audio, show_text, signal)
    output('ack', signal=signal)
    text = await_stage(task, output, signal)
    if conversation.remaining and wants_more(text):
        resume_reply(text, conversation, output, worker, signal, local=False, progress=progress)
        return
    question = {'role': 'user', 'content': text}
    event('调用对话模型')
    progress('chat')
    task = worker.submit(getattr(conversation, 'reply', request_reply), question, list(conversation.history),
                         checkpoint=lambda: check_stopped(signal))
    reply = await_stage(task, output, signal, waiting_for_model=True)
    if show_text:
        event('回答：' + reply['content'])
    conversation.begin_reply(question, reply)
    play_page(conversation, None if wants_detail(text) else FIRST_PAGE, output, worker, signal,
              progress=progress)


def resume_reply(text, conversation, output, worker, signal, *, local, progress=lambda stage: None):
    event('从上一段之后续播：' + ('本地识别' if local else '云端识别'))
    budget = None if wants_detail(text) or '全部' in text or '一口气' in text else NEXT_PAGE
    play_page(conversation, budget, output, worker, signal, acknowledge=local, progress=progress)


def play_page(conversation, budget, output, worker, signal, *, acknowledge=False, progress=lambda stage: None):
    progress('tts')
    parts = conversation.page(budget)
    event(f'调用语音合成，本次播报 {len(parts)} 段')
    speech = voice.SpeechSession()
    task = worker.submit(synthesize_part, speech, parts[0], signal)
    try:
        if acknowledge:
            output('ack', signal=signal)
        for index, part in enumerate(parts):
            progress('tts')
            pcm = await_stage(task, output, signal)
            if index + 1 < len(parts):
                task = worker.submit(synthesize_part, speech, parts[index + 1], signal)
            progress('play')
            output('answer', pcm, signal)
            conversation.played()
            event(f'播完 {index + 1}/{len(parts)} 段，{len(part)} 字')
    finally:
        # Close on the single audio worker, after any in-flight synthesis.
        worker.submit(speech.close)
    if conversation.remaining:
        output('more', signal=signal)


def admin_turn(text, topic, sink, worker, signal, output, feedback):
    if not text.strip():
        feedback(['clarify'], signal)
        return topic
    action = voice_admin.local_query(text)
    output('ack', signal=signal)
    if action:
        choice = {'action': action}
    else:
        task = worker.submit(voice_admin.choose, text, topic, lambda: check_stopped(signal))
        choice = await_stage(task, output, signal, waiting_for_model=True)
    if choice['action'] == 'exit':
        raise EndConversation()
    check_stopped(signal)
    try:
        if choice['action'] in voice_admin.QUERIES:
            task = worker.submit(voice_admin.execute, choice, sink)
            new_topic, names = await_stage(task, output, signal)
        else:
            new_topic, names = voice_admin.execute(choice, sink)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        event('设置操作异常：' + type(exc).__name__)
        new_topic, names = None, ['failed']
    feedback(names, signal)
    return new_topic or topic


def run(sink, show_text, on_start):
    global desktop_ready_requested, alarm_gate
    alarm_gate = AlarmGate()
    organizer = Organizer()
    archive_keys = None
    process_signals.signal(process_signals.SIGUSR1, request_desktop_ready)
    mic = voice.pulse_device('sources')
    subprocess.run(['pactl', 'set-source-mute', mic, '0'], check=True)
    try:
        stop_mic, playback_sink = interrupt_devices(mic, sink)
        event('播放中断已启用回声消除')
    except (OSError, subprocess.SubprocessError) as exc:
        event('回声消除不可用，使用 USB 原声监听：' + type(exc).__name__)
        stop_mic, playback_sink = mic, sink
    vad, keys = voice.VoiceActivity(), Keywords()
    stop_keys, local_commands = Keywords(stop_only=True), LocalCommands()
    sounds = {p.stem: p.read_bytes() for p in (ROOT / 'sounds').glob('*.pcm')
              if not p.name.startswith('startup-')}
    admin_sounds = {p.stem: p.read_bytes() for p in (ROOT / 'sounds/admin').glob('*.pcm')}

    def output(name, pcm=None, signal=None, *, spoken_text=""):
        if signal is None and alarm_gate.active():
            return
        if signal is not None:
            check_stopped(signal)
        event('播放 ' + name)
        spoken = compact_text(conversation.remaining[0] if name == 'answer' else spoken_text)
        if spoken and monitor:
            monitor.playback = (spoken, float('inf'))
        try:
            play_until_stopped(playback_sink, sounds[name] if pcm is None else pcm, signal,
                               allow_button=(name in ('answer', '说明书', '本地设置')))
        except AlarmDue:
            if signal is not None:
                raise
        except (OSError, RuntimeError, subprocess.SubprocessError):
            last_turn.finish('audio')
            raise
        finally:
            if spoken and monitor:
                # The recognizer can still be decoding the tail after the speaker stops.
                monitor.playback = (spoken, time.monotonic() + 1.7)

    def settings_feedback(names, signal):
        pcm = b''.join(admin_sounds[name] if name in admin_sounds else sounds[name] for name in names)
        output('设置反馈', pcm, signal)

    def say(text, *, recording=None):
        signal = monitor.signal if monitor else None
        if recording is not None:
            output('说明书', recording, signal, spoken_text=text)
            return
        if signal is None:
            pcm = local_pcm(text)
        else:
            task = worker.submit(local_pcm, text)
            while not task.done():
                check_stopped(signal)
                signal.wait(.05)
            check_stopped(signal)
            pcm = task.result()
        output('本地设置', pcm, signal, spoken_text=text)

    def capture_entry(kind, initial=''):
        nonlocal archive_keys, monitor
        if archive_keys is None:
            archive_keys = Keywords(filename='archive.txt')
        capture_vad = voice.VoiceActivity()
        say(('开始离线录音。' if kind=='audio' else '开始口述笔记。')+'结束时请单独说，星河归档。')
        session.close()
        monitor = None
        try:
            source = buffered_frames(voice.frames(mic,0),alarm_gate.active)
            capture(organizer.store,kind,source,capture_vad,
                    local_commands,archive_keys,alarm_gate.active,initial=initial)
        except (OSError,ValueError,RuntimeError) as exc:
            event('记录中断：'+type(exc).__name__)
            say('记录中断。已经写入的内容留在本机。')
            return
        say('录音已保存。' if kind=='audio' else '笔记已保存。')

    def ready_once(stream):
        nonlocal on_start
        callback,on_start=on_start,None
        callback(stream)

    deadline = None
    monitor = None
    conversation = Conversation()
    settings_mode = False
    settings_topic = None
    last_turn = LastTurn()
    waiting_for_question = False
    with ExitStack() as session:
        while True:
            try:
                if monitor:
                    monitor.busy.clear()
                action, value = conversation_input(
                    mic, vad, keys, local_commands, deadline, monitor.signal if monitor else None,
                    ready_once if on_start else None, has_remainder=bool(conversation.remaining),
                    settings_mode=settings_mode, notebook=organizer.notes is not None)
                on_start = None
                if action == 'desktop-ready':
                    desktop_ready_requested = False
                    output('桌面就绪播报', (ROOT / 'sounds/startup-ready.pcm').read_bytes())
                    continue
                if action in ('wake', 'ask', 'admin-wake', 'admin-command') and monitor is None:
                    monitor = StopMonitor(stop_mic, stop_keys, local_commands)
                    worker = ThreadPoolExecutor(max_workers=1)
                    session.callback(worker.shutdown, wait=False)
                    session.callback(monitor.close)
                if monitor:
                    monitor.busy.set()
                if action in ('admin-wake', 'admin-command'):
                    waiting_for_question = False
                    if not settings_mode:
                        conversation = Conversation()
                        settings_topic = None
                    settings_mode = True
                    if action == 'admin-wake':
                        organizer.pending = None
                        settings_feedback(['ready'], monitor.signal)
                    else:
                        turn_signal = monitor.signal
                        def wait_local(job):
                            return await_stage(worker.submit(job),output,turn_signal)
                        handled = organizer.do(value,say,wait_local,capture_entry,local_commands,
                                               voice.VoiceActivity,lambda signal=turn_signal: check_stopped(signal))
                        if organizer.notes is not None:
                            conversation = organizer.notes
                            deadline = float('inf')
                            continue
                        if handled:
                            settings_topic = None
                            deadline = time.monotonic()+20
                            continue
                        settings_topic = admin_turn(value, settings_topic, sink, worker,
                                                    monitor.signal, output, settings_feedback)
                    deadline = time.monotonic() + 20
                    event('设置入口等待 20 秒')
                    continue
                if action in ('ask','wake') and organizer.notes is None and organizer.memory is not None:
                    conversation = organizer.memory
                if action in ('ask', 'wake'):
                    organizer.pending = None
                    settings_mode = False
                    settings_topic = None
                if action in ('ask', 'resume'):
                    waiting_for_question = False
                    if action == 'resume':
                        resume_reply(value, conversation, output, worker, monitor.signal,
                                     local=True, progress=last_turn.progress)
                    else:
                        answer(value, conversation, output, worker, show_text, monitor.signal,
                               progress=last_turn.progress)
                    last_turn.finish('ok')
                    deadline = float('inf') if organizer.notes is not None else time.monotonic() + 15
                    event('笔记问答待命' if organizer.notes is not None else '续聊 15 秒')
                    continue
                if action == 'wake':
                    waiting_for_question = True
                    event('本地唤醒')
                    output('ready', signal=monitor.signal)
                    deadline = time.monotonic() + 5
                    event('等待问题 5 秒')
                    continue
            except AlarmDue:
                action = 'alarm'
            except EndConversation:
                last_turn.finish('stopped')
                action = 'stop'
            except ServiceFailure as exc:
                if monitor and monitor.signal.is_set():
                    last_turn.finish('stopped')
                    action = 'stop'
                else:
                    last_turn.fail(exc)
                    action = 'service-error'
                    failure_prompts = exc.prompts()
                    event('本轮服务故障：' + str(exc))
                    retry_prompt = None
                    if exc.stage == 'tts' and exc.reason in ('network', 'service') and conversation.remaining:
                        retry_prompt = 'more'
                    elif exc.reason in ('network', 'web-timeout', 'unclear') and exc.stage in ('chat', 'web', 'asr'):
                        retry_prompt = 'again'
                    if retry_prompt:
                        try:
                            for prompt in (*failure_prompts, retry_prompt):
                                output(prompt, signal=monitor.signal)
                        except AlarmDue:
                            action = 'alarm'
                        except EndConversation:
                            action = 'stop'
                        else:
                            deadline = float('inf') if organizer.notes is not None else time.monotonic() + 15
                            event('故障提示播完，续聊 15 秒')
                            continue
            except Exception as exc:
                last_turn.fail()
                if monitor is None:
                    raise
                action = 'error'
                event('本轮未完成：' + type(exc).__name__)
            if organizer.notes is not None and action in ('service-error','error'):
                for prompt in failure_prompts if action=='service-error' else ['error']:
                    output(prompt)
                deadline=float('inf')
                continue
            if action == 'timeout' and waiting_for_question:
                last_turn.save('timeout')
            waiting_for_question = False
            if monitor:
                session.close()
                monitor = None
            if action=='alarm':
                while alarm_gate.active():
                    time.sleep(.05)
                conversation.remaining.clear()
                if organizer.notes is not None:
                    monitor = StopMonitor(stop_mic,stop_keys,local_commands)
                    worker = ThreadPoolExecutor(max_workers=1)
                    session.callback(worker.shutdown,wait=False)
                    session.callback(monitor.close)
                    deadline=float('inf')
                    continue
            organizer.leave()
            conversation = Conversation()
            settings_mode = False
            settings_topic = None
            deadline = None
            if action == 'stop':
                event('本地结束')
                output('end')
            elif action == 'service-error':
                for prompt in failure_prompts:
                    output(prompt)
            elif action == 'error':
                output('error')
            else:
                event('等待超时')
            event('离线待命')


def main():
    from jarvis_startup import main as start
    start(run)


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        pass

