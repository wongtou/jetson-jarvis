"""Windows speaker fixtures and room-microphone comparison, adapted from the bench tests."""
from contextlib import contextmanager
from pathlib import Path
import wave

import numpy as np
import sounddevice as sd

HERE = Path(__file__).resolve().parent
RATE = 48000


def read_wav(path):
    with wave.open(str(path), 'rb') as wav:
        if wav.getsampwidth() != 2 or wav.getnchannels() != 1:
            raise ValueError(f'Expected a mono, 16-bit WAV: {path}')
        return wav.getframerate(), np.frombuffer(wav.readframes(wav.getnframes()), '<i2')


def speak(name, device):
    path = HERE / 'fixtures' / (name + '.wav')
    if not path.exists():
        raise FileNotFoundError(f'{path.name} is missing. Run make-fixtures.ps1 first.')
    rate, pcm = read_wav(path)
    audible = np.flatnonzero(np.abs(pcm.astype(float)) > 80)
    if not len(audible):
        raise ValueError(f'Fixture is silent: {path}')
    pcm = pcm[:audible[-1] + int(rate * .03)]
    samples = np.interp(np.arange(0, len(pcm), rate / RATE), np.arange(len(pcm)), pcm)
    samples = (samples * (.36 / np.max(np.abs(samples)))).astype('float32')
    channels = min(4, sd.query_devices(device, 'output')['max_output_channels'])
    with sd.OutputStream(device=device, samplerate=RATE, channels=channels, dtype='float32') as out:
        out.write(np.repeat(samples[:, None], channels, axis=1))


@contextmanager
def record(device):
    blocks = []
    def collect(data, frames, timing, status):
        blocks.append(data[:, 0].copy())
    with sd.InputStream(device=device, samplerate=RATE, channels=1, callback=collect):
        yield blocks


def match(recording, reference):
    # The original acoustic test compares speech in the 300–3400 Hz band at 8 kHz.
    def band(samples, stride):
        samples = samples[:len(samples) // stride * stride].reshape(-1, stride).mean(axis=1)
        frequencies = np.fft.rfftfreq(len(samples), 1 / 8000)
        spectrum = np.fft.rfft(samples)
        spectrum[(frequencies < 300) | (frequencies > 3400)] = 0
        return np.fft.irfft(spectrum, n=len(samples))

    audio = band(np.concatenate(recording), 6)
    ref = band(reference, 3)  # Jetson prompts are 24 kHz mono.
    if len(audio) < len(ref):
        raise RuntimeError('Recording is shorter than the expected prompt.')
    size = 1 << (len(audio) + len(ref) - 2).bit_length()
    corr = np.fft.irfft(np.fft.rfft(audio, size) * np.fft.rfft(ref[::-1], size), size)
    energy = np.r_[0, np.cumsum(audio * audio)]
    norm = np.sqrt(np.maximum(energy[len(ref):] - energy[:-len(ref)], 1e-15) * np.dot(ref, ref))
    scores = np.abs(corr[len(ref)-1:len(audio)]) / norm
    best = int(np.argmax(scores))
    return best / 8000, float(scores[best])
