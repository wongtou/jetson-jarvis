"""Persistent settings shared by startup, spoken administration and dialogue."""
import os
from pathlib import Path
import re
import subprocess
import tempfile


CONFIG = Path.home() / '.config' / 'jetson-voice'
MODELS = {'large': 'gpt-6.2-astra', 'medium': 'gpt-6.2-sol', 'small': 'gpt-6-luna'}
EFFORTS = ('low', 'medium', 'high', 'none', 'default')


def write_setting(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    f = tempfile.NamedTemporaryFile(mode='w', dir=path.parent, encoding='utf-8', delete=False)
    tmp = Path(f.name)
    try:
        with f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def read_profile(path):
    lines = path.read_text().strip().splitlines()
    if len(lines) not in (1, 2) or not lines[0].strip():
        raise ValueError('模型配置无效')
    effort = None
    if len(lines) == 2:
        key, sep, effort = lines[1].strip().partition('=')
        if key != 'reasoning' or not sep or effort not in (*EFFORTS[:-1], 'xhigh', 'max'):
            raise ValueError('思考设置无效')
    return lines[0].strip(), effort


def save_profile(path, model, effort):
    text = model + '\n'
    if effort:
        text += 'reasoning=' + effort + '\n'
    write_setting(path, text)


def saved_volume(path):
    try:
        value = int(path.read_text().strip())
        if 0 <= value <= 100:
            return value
    except (FileNotFoundError, ValueError):
        pass
    return 30


def pulse(*args):
    return subprocess.check_output(['pactl', *args], env=dict(os.environ, LC_ALL='C'),
                                   text=True, timeout=4)


def volume_status(sink):
    levels = re.findall(r'(\d+)%', pulse('get-sink-volume', sink))
    if not levels:
        raise ValueError('无法读取输出音量')
    return round(sum(map(int, levels)) / len(levels)), pulse('get-sink-mute', sink).strip() == 'Mute: yes'


def change_volume(sink, target, path):
    previous, muted = volume_status(sink)
    try:
        pulse('set-sink-volume', sink, f'{target}%')
        pulse('set-sink-mute', sink, '0')
        actual, is_muted = volume_status(sink)
        if actual != target or is_muted:
            raise RuntimeError('音量回读不符')
        write_setting(path, f'{actual}\n')
    except Exception:
        pulse('set-sink-volume', sink, f'{previous}%')
        pulse('set-sink-mute', sink, str(int(muted)))
        raise
    return actual, is_muted
