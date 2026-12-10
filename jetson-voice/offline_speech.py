"""Private, on-device Mandarin speech for settings and scheduled reminders."""
import io
import logging
from functools import lru_cache
from pathlib import Path
import re
import shutil
import subprocess
import threading
import wave

from spoken_numbers import spoken_numbers

MODEL = Path(__file__).resolve().parent / "models" / "reminder-voice"
VOICE_LOCK = threading.Lock()
LOG = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _mandarin_voice():
    files = [MODEL / name for name in ("vits-zh-hf-fanchen-wnj.onnx", "tokens.txt", "lexicon.txt")]
    if not all(path.is_file() for path in files):
        return None
    import sherpa_onnx

    vits = sherpa_onnx.OfflineTtsVitsModelConfig(
        model=str(files[0]), tokens=str(files[1]), lexicon=str(files[2]),
        noise_scale=.50, noise_scale_w=.65,
    )
    config = sherpa_onnx.OfflineTtsConfig(
        model=sherpa_onnx.OfflineTtsModelConfig(vits=vits, num_threads=3)
    )
    if not config.validate():
        raise ValueError("本地提醒音色配置无效")
    return sherpa_onnx.OfflineTts(config)


def _espeak(text, language):
    import audioop

    exe = shutil.which("espeak-ng") or str(Path.home()/".local/bin/espeak-ng")
    wav = subprocess.run([exe, "-v", language, "-s", "180", "--stdout", "--stdin"],
                         input=text.encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         timeout=30, check=True).stdout
    with wave.open(io.BytesIO(wav)) as stream:
        pcm = stream.readframes(stream.getnframes())
        return audioop.ratecv(pcm, 2, 1, stream.getframerate(), 24000, None)[0]


def local_pcm(text):
    import audioop
    import numpy as np

    text = spoken_numbers(text)
    try:
        with VOICE_LOCK:
            engine = _mandarin_voice()
            if engine is not None:
                parts = []
                # This voice has a Mandarin lexicon. Preserve Latin words in SSIDs and reminder titles.
                for part in re.split(r"([A-Za-z][A-Za-z0-9._-]*)", text):
                    if not part or not re.search(r"\w", part):
                        continue
                    if re.match(r"[A-Za-z]", part):
                        parts.append(_espeak(part, "en"))
                        continue
                    output = engine.generate(part, sid=0, speed=1.04)
                    samples = np.asarray(output.samples)
                    if not samples.size or not np.all(np.isfinite(samples)) or not samples.any():
                        raise ValueError("本地语音合成没有返回有效音频")
                    pcm = (np.clip(samples, -1, 1)*32767).astype("<i2").tobytes()
                    parts.append(audioop.ratecv(pcm, 2, 1, output.sample_rate, 24000, None)[0])
                if parts:
                    return b"".join(parts)
    except (ImportError, RuntimeError, ValueError) as exc:
        LOG.warning("本地神经语音不可用，启用备用播报 (%s)", type(exc).__name__)
    return _espeak(text, "cmn")
