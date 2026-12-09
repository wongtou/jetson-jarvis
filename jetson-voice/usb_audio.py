"""USB device selection and PCM playback, available before speech models load."""
import os
import subprocess
import time


def pulse_device(kind, *, timeout=None):
    lines = subprocess.check_output(['pactl', 'list', 'short', kind], text=True,
                                    timeout=timeout).splitlines()
    names = [line.split('\t')[1] for line in lines]
    matches = [n for n in names if '.usb-' in n and 'USB_PnP_Audio_Device' in n and not n.endswith('.monitor')]
    if len(matches) != 1:
        raise RuntimeError(f'找不到唯一的 USB PnP 音频设备 ({kind})，请检查 USB 连接。')
    return matches[0]


def interrupt_devices(mic, sink):
    """Pair a cleaned microphone with the exact playback reference used by Jarvis."""
    source_name, sink_name = 'jarvis_aec_mic', 'jarvis_aec_out'
    args = [f'source_master={mic}', f'sink_master={sink}', f'source_name={source_name}',
            f'sink_name={sink_name}', 'aec_method=speex', 'rate=32000', 'channels=1',
            'aec_args="agc=0 denoise=0 echo_suppress=1 echo_suppress_attenuation=-40 '
            'echo_suppress_attenuation_active=-12 filter_size_ms=200"']

    def pactl(*params):
        return subprocess.check_output(['pactl', *params], text=True, timeout=5).strip()

    for row in pactl('list', 'short', 'modules').splitlines():
        fields = row.split('\t')
        if len(fields) >= 3 and fields[1] == 'module-echo-cancel' and all(
                arg in fields[2].split() for arg in args[:4]):
            return source_name, sink_name
    defaults = {kind: pactl('get-default-' + kind) for kind in ('sink', 'source')}
    pactl('load-module', 'module-echo-cancel', *args)
    for kind, virtual in (('sink', sink_name), ('source', source_name)):
        if pactl('get-default-' + kind) == virtual and defaults[kind] != virtual:
            pactl('set-default-' + kind, defaults[kind])
    return source_name, sink_name


def play(sink, pcm, *, yield_to=None):
    cmd = ['pacat', '--playback', '--raw', '--format=s16le', '--rate=24000', '--channels=1',
           '--device=' + sink, '--client-name=Jetson Voice', '--stream-name=Speech echo']
    timeout = len(pcm) / 48000 + 10
    if yield_to is None:
        subprocess.run(cmd, input=pcm, check=True, timeout=timeout)
        return True
    if yield_to():
        return False
    with os.fdopen(os.memfd_create('jarvis-cue'), 'w+b') as data:
        data.write(pcm)
        data.seek(0)
        with subprocess.Popen(cmd, stdin=data) as player:
            deadline = time.monotonic()+timeout
            try:
                while player.poll() is None:
                    if yield_to():
                        return False
                    if time.monotonic() >= deadline:
                        raise TimeoutError('播报超时')
                    time.sleep(.04)
                if player.returncode:
                    raise RuntimeError('播报失败')
                return True
            finally:
                if player.poll() is None:
                    player.kill()
                    player.wait()
