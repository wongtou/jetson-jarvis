"""Start the assistant with local audio feedback before importing speech libraries."""
import argparse
import fcntl
import os
from pathlib import Path
import select
import socket
import subprocess
import sys

from usb_audio import play, pulse_device

SOUNDS = Path(__file__).resolve().parent / 'sounds'


def feedback(sink):
    def cue(name):
        play(sink, (SOUNDS / ('startup-' + name + '.pcm')).read_bytes())

    def read_command(timeout):
        if select.select([sys.stdin.buffer], [], [], timeout)[0]:
            return sys.stdin.buffer.readline()
        return None

    def tick():
        print('启动提示音', flush=True)
        cue('tick')

    print('启动播报：正在加载唤醒词和语音识别模型。', flush=True)
    cue('intro')
    # The first pair marks the transition from the announcement. Repeat only
    # while the parent is still loading. EOF means startup was abandoned.
    command = read_command(0)
    if command == b'':
        return
    tick()
    while command is None:
        command = read_command(2.5)
        if command is None:
            tick()
    if command != b'READY\n':
        return
    print('就绪播报：可以开始对话。', flush=True)
    cue('ready')


def main(run=None):
    parser = argparse.ArgumentParser(description='贾维斯中文语音助手')
    parser.add_argument('--show-text', action='store_true', help='在当前终端显示问答文字')
    args = parser.parse_args()
    lock_path = Path(f'/run/user/{os.getuid()}/jetson-voice.lock')
    with lock_path.open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        sink = pulse_device('sinks')
        subprocess.run(['pactl', 'set-sink-volume', sink, '30%'], check=True)
        subprocess.run(['pactl', 'set-sink-mute', sink, '0'], check=True)
        cmd = [sys.executable, '-S', '-u', str(Path(__file__).resolve()), '--feedback', sink]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE) as player:
            def announce_ready(frames):
                print('模型已加载，USB 麦克风已收到音频。', flush=True)
                player.stdin.write(b'READY\n')
                player.stdin.close()
                # Discard our own prompts from this live microphone. Keep the
                # same stream for the first user utterance so its onset is kept.
                while player.poll() is None:
                    next(frames)
                if player.returncode:
                    raise RuntimeError('启动语音播放失败。')
                address = os.environ.get('NOTIFY_SOCKET')
                if address:
                    if address.startswith('@'):
                        address = '\0' + address[1:]
                    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as notifier:
                        notifier.sendto(b'READY=1', address)
            try:
                if run is None:
                    from jarvis import run
                run(sink, args.show_text, announce_ready)
            finally:
                if not player.stdin.closed:
                    player.stdin.close()


if __name__ == '__main__':
    if sys.argv[1:] == ['--shutdown']:
        if os.environ.get('SERVICE_RESULT') == 'success':
            sink = pulse_device('sinks')
            subprocess.run(['paplay', '--device=' + sink, str(SOUNDS / 'shutdown.wav')],
                           check=True, timeout=4)
            print('关闭播报已播放：贾维斯已下线。', flush=True)
    elif len(sys.argv) == 3 and sys.argv[1] == '--feedback':
        feedback(sys.argv[2])
    else:
        try:
            main()
        except KeyboardInterrupt:
            pass

