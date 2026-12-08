"""USB device selection and PCM playback, available before speech models load."""
import subprocess


def pulse_device(kind, *, timeout=None):
    lines = subprocess.check_output(['pactl', 'list', 'short', kind], text=True,
                                    timeout=timeout).splitlines()
    names = [line.split('\t')[1] for line in lines]
    matches = [n for n in names if '.usb-' in n and 'USB_PnP_Audio_Device' in n and not n.endswith('.monitor')]
    if len(matches) != 1:
        raise RuntimeError(f'找不到唯一的 USB PnP 音频设备 ({kind})，请检查 USB 连接。')
    return matches[0]


def play(sink, pcm):
    subprocess.run(['pacat', '--playback', '--raw', '--format=s16le', '--rate=24000', '--channels=1',
                    '--device=' + sink, '--client-name=Jetson Voice', '--stream-name=Speech echo'],
                   input=pcm, check=True, timeout=len(pcm) / 48000 + 10)
