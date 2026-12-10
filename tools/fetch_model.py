"""Restore pinned Mandarin recognition and speech models for the Jetson."""
import hashlib
import os
from pathlib import Path
import shutil
import tempfile
from urllib.request import urlopen

MODELS = Path(__file__).resolve().parents[1] / 'jetson-voice/models'
STOP_URL = ('https://huggingface.co/csukuangfj/sherpa-onnx-paraformer-zh-small-2024-03-09/'
            'resolve/63ddc3cd0f2810b68289a7b3876e62ef5d53d6df/model.int8.onnx')
STOP_HASH = '3ef6c19369b912f7caf3cef8e545c5ccd1a33d9d7ec792a46668dc41c4b229ec'
MALE_BASE = ('https://huggingface.co/csukuangfj/vits-zh-hf-fanchen-wnj/'
             'resolve/75a59ed26f999226f412eb9e1dff31c86b42f082/')
MALE_FILES = {
    'lexicon.txt': '9af2824e49e731bf615927c768fdc36bbbe894cac57d8e0088d9c94331b07320',
    'tokens.txt': '34b035b9aeb070df6188b022f29c00e0e142c7ade9f25611ced65db5e9cc8402',
    'vits-zh-hf-fanchen-wnj.onnx': 'ccd592a5f6fa3f7e8840405c3422ffed9eba58db253d4abd82c75280db98c644',
}


def checksum(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def restore(dest, url, expected):
    if dest.is_file() and checksum(dest) == expected:
        print(f'{dest.name} verified.')
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as tmp:
        name = Path(tmp.name)
    try:
        with urlopen(url, timeout=120) as response, name.open('wb') as output:
            shutil.copyfileobj(response, output)
        if checksum(name) != expected:
            raise ValueError(f'Checksum mismatch for {dest.name}')
        os.replace(name, dest)
        print(f'{dest.name} restored and verified.')
    finally:
        name.unlink(missing_ok=True)


def main():
    restore(MODELS / 'stop-asr/model.int8.onnx', STOP_URL, STOP_HASH)
    for name, expected in MALE_FILES.items():
        restore(MODELS / 'reminder-voice' / name, MALE_BASE + name, expected)


if __name__ == '__main__':
    main()
