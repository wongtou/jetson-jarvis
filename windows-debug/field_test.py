"""Inspect Jarvis over SSH and run the original bench scenarios on the installed service."""
import argparse
from contextlib import contextmanager
from pathlib import Path
import queue
import shlex
import subprocess
import threading
import time

UNIT = 'jarvis.service'
SOUNDS = Path(__file__).resolve().parents[1] / 'jetson-voice' / 'sounds'


def ssh_args(args):
    if not args.target or args.target.startswith('-'):
        raise ValueError('Supply --target with a Jetson SSH alias or user@host.')
    cmd = ['ssh', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
           '-o', 'ConnectTimeout=8']
    if args.identity:
        cmd.extend(['-o', 'IdentitiesOnly=yes', '-i', str(args.identity)])
    return cmd + [args.target]


def remote(ssh, command, timeout=100):
    return subprocess.check_output(ssh + [command], text=True, encoding='utf-8', timeout=timeout).strip()


def control(ssh, action):
    remote(ssh, f'systemctl --user {action} {UNIT}')


class Journal:
    def __init__(self, process):
        self.lines = []
        self.pending = queue.Queue()
        def read():
            for line in process.stdout:
                line = line.rstrip()
                self.lines.append(line)
                self.pending.put(line)
            self.pending.put(None)
        self.reader = threading.Thread(target=read, daemon=True)
        self.reader.start()

    def wait(self, needle, timeout=25):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                line = self.pending.get(timeout=max(.001, end - time.monotonic()))
            except queue.Empty:
                break
            if line is None:
                raise RuntimeError('SSH log stream closed.')
            if 'OFFLINE TEST: cloud call attempted' in line:
                raise RuntimeError('Local input recognition attempted to call the cloud. The test blocked the call.')
            if needle in line:
                print(line, flush=True)
                return
        raise RuntimeError(f'Did not see {needle!r} within {timeout}s. Last events: {self.lines[-5:]}')

    def no_cloud(self, since):
        if any('调用语音识别' in s or '调用对话模型' in s or '调用语音合成' in s for s in self.lines[since:]):
            raise RuntimeError('Unexpected cloud call during an offline test interval.')


@contextmanager
def watch(ssh, unit=UNIT):
    cursor = remote(ssh, "journalctl -b -n 1 --show-cursor -o cat --no-pager | sed -n 's/^-- cursor: //p'")
    if not cursor:
        raise RuntimeError('Cannot read the journal cursor for this SSH user.')
    cmd = (f'journalctl -b _SYSTEMD_USER_UNIT={unit} _UID=$(id -u) -f -o cat '
           '--after-cursor=' + shlex.quote(cursor))
    with subprocess.Popen(ssh + [cmd], stdout=subprocess.PIPE, text=True, encoding='utf-8',
                          errors='replace') as proc:
        try:
            yield Journal(proc)
        finally:
            proc.terminate()


def offline_wake_test(ssh, speaker):
    """Exercise the installed application with cloud functions disabled for this process."""
    import audio
    from uuid import uuid4

    unit = 'jarvis-wake-check-' + uuid4().hex + '.service'
    program = """from jarvis_startup import main
def run_offline(*args):
    import jarvis
    def blocked(*args, **kwargs):
        print('OFFLINE TEST: cloud call attempted', flush=True)
        raise RuntimeError('cloud disabled in the physical wake test')
    jarvis.voice.transcribe = blocked
    jarvis.voice.synthesize = blocked
    jarvis.voice.SpeechSession.synthesize = blocked
    jarvis.request_reply = blocked
    jarvis.run(*args)
main(run=run_offline)
"""
    cmd = ('systemd-run --user --quiet --collect --property=Type=notify '
           '--property=RuntimeMaxSec=120 --working-directory="$HOME/jetson-voice" '
           f'--unit={unit} "$HOME/jetson-voice/.venv/bin/python" -u -c ' + shlex.quote(program))
    with watch(ssh, unit) as log:
        try:
            remote(ssh, cmd)
            log.wait('离线待命', 90)
            time.sleep(1)
            audio.speak('ordinary', speaker)
            time.sleep(2)
            audio.speak('wake', speaker)
            log.wait('等待问题 5 秒')
            log.wait('等待超时', 10)
            log.wait('离线待命')
            time.sleep(.65)
            audio.speak('wake', speaker)
            log.wait('等待问题 5 秒')
            time.sleep(.5)
            audio.speak('stop', speaker)
            log.wait('本地结束')
            log.wait('离线待命')
            time.sleep(.65)
            audio.speak('ordinary', speaker)
            time.sleep(2)
            log.no_cloud(0)
            if sum('本地唤醒' in line for line in log.lines) != 2:
                raise RuntimeError('Unexpected wake event during ordinary speech.')
        finally:
            subprocess.run(ssh + ['systemctl --user stop ' + unit], timeout=20, check=False)


def run_bench(args, ssh):
    import audio
    import numpy as np

    action = args.action
    state = remote(ssh, f'systemctl --user show {UNIT} -p ActiveState --value')
    if state not in ('active', 'inactive'):
        raise RuntimeError(f'Jarvis is {state}. Retry after the current transition.')
    fixtures = {'wake-stop': ('ordinary', 'wake', 'stop'),
                'conversation': ('remember', 'follow', 'stop'),
                'interrupt': ('long-answer', 'stop', 'ordinary'), 'echo': ('ordinary',)}
    for name in fixtures.get(action, ()):
        audio.read_wav(audio.HERE / 'fixtures' / (name + '.wav'))

    def prompt_check(name, blocks):
        if name == 'shutdown':
            _, ref = audio.read_wav(SOUNDS / 'shutdown.wav')
        else:
            ref = np.fromfile(SOUNDS / (name + '.pcm'), '<i2')
        when, score = audio.match(blocks, ref)
        print(f'{name}: room match {score:.3f}, offset {when:.2f}s')
        if score < .15:
            raise RuntimeError(f'{name}: check the Windows microphone and Jetson speaker.')
        return when

    try:
        if state == 'active':
            control(ssh, 'stop')
        if action == 'wake-stop':
            offline_wake_test(ssh, args.output_device)
            return
        if action == 'echo':
            import echo
            echo.run(ssh, args)
            return
        with watch(ssh) as log:
            if action == 'startup':
                with audio.record(args.input_device) as blocks:
                    control(ssh, 'start')
                    log.wait('离线待命', 90)
                    time.sleep(.4)
                first, tick, ready = [prompt_check(n, blocks) for n in
                                      ('startup-intro', 'startup-tick', 'startup-ready')]
                if not first < tick < ready:
                    raise RuntimeError('Startup cues played out of order.')
                log.no_cloud(0)
                return
            control(ssh, 'start')
            log.wait('离线待命', 90)
            if action == 'shutdown':
                with audio.record(args.input_device) as blocks:
                    time.sleep(.3)
                    control(ssh, 'stop')
                    log.wait('关闭播报已播放')
                    time.sleep(.4)
                prompt_check('shutdown', blocks)
                if remote(ssh, f'systemctl --user show {UNIT} -p ActiveState --value') != 'inactive':
                    raise RuntimeError('Jarvis is still active after stop.')
                return

            def say(name):
                audio.speak(name, args.output_device)

            if action == 'interrupt':
                say('long-answer')
                log.wait('播放 answer', 210)
                time.sleep(.45)
                mark = len(log.lines)
                say('stop')
                log.wait('本地结束', 12)
                log.wait('离线待命')
                say('ordinary')
                time.sleep(2)
                log.no_cloud(mark)
                return
            for name in ('remember', 'follow'):
                say(name)
                log.wait('调用语音识别')
                log.wait('播放 answer', 210)
                log.wait('续聊 15 秒', 90)
                if name == 'remember':
                    time.sleep(12)
            mark = len(log.lines)
            say('stop')
            log.wait('本地结束')
            log.wait('离线待命')
            log.no_cloud(mark)
    finally:
        control(ssh, 'start' if state == 'active' else 'stop')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('status', 'devices', 'startup', 'shutdown', 'wake-stop', 'conversation', 'interrupt', 'echo'))
    parser.add_argument('--target', help='SSH alias or user@host')
    parser.add_argument('--identity', type=Path, help='optional OpenSSH private key path')
    parser.add_argument('--input-device', type=int, help='Windows microphone index')
    parser.add_argument('--output-device', type=int, help='Windows speaker index')
    args = parser.parse_args()
    if args.action == 'devices':
        import sounddevice
        print(sounddevice.query_devices())
        return
    ssh = ssh_args(args)
    if args.action == 'status':
        print(remote(ssh, "systemctl --user show jarvis.service jarvis-buttons.service "
                     "jarvis-web-bridge.service -p Id -p ActiveState -p SubState; "
                     "pactl list short sources; pactl list short sinks"))
        return
    run_bench(args, ssh)
    print('PASS:', args.action)


if __name__ == '__main__':
    main()
