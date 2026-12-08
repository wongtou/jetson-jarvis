"""Restore the Chinese local stop-phrase model and verify the Jetson build's hash."""
import hashlib
import os
from pathlib import Path
import shutil
import tempfile
from urllib.request import urlopen

DEST = Path(__file__).resolve().parents[1] / 'jetson-voice/models/stop-asr/model.int8.onnx'
URL = ('https://huggingface.co/csukuangfj/sherpa-onnx-paraformer-zh-small-2024-03-09/'
       'resolve/63ddc3cd0f2810b68289a7b3876e62ef5d53d6df/model.int8.onnx')
SHA256 = '3ef6c19369b912f7caf3cef8e545c5ccd1a33d9d7ec792a46668dc41c4b229ec'


def checksum(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def main():
    if DEST.is_file() and checksum(DEST) == SHA256:
        print('Local stop model verified.')
        return
    DEST.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=DEST.parent, delete=False) as tmp:
        name = Path(tmp.name)
    try:
        with urlopen(URL, timeout=90) as response, name.open('wb') as output:
            shutil.copyfileobj(response, output)
        if checksum(name) != SHA256:
            raise ValueError('Downloaded model differs from the Jetson copy.')
        os.replace(name, DEST)
        print('Local stop model restored and verified.')
    finally:
        name.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
