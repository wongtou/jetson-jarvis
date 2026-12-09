"""Continuous private WAV capture, utterance boundaries and resumable local dictation."""

from contextlib import closing
import os
import queue
from threading import Event, Thread
import re
import shutil
import struct
import wave

RATE = 16000
FRAME = 512
PART_LIMIT = RATE * 30 * 60


def buffered_frames(source, ringing):
    """Drain the real-time microphone while the offline decoder works on a previous phrase."""
    chunks = queue.Queue(maxsize=512)
    closed = Event()
    failed = []

    def collect():
        paused = False
        try:
            with closing(source):
                for frame in source:
                    if closed.is_set():
                        break
                    if ringing():
                        if paused:
                            continue
                        paused = True
                        frame = None
                    else:
                        paused = False
                    chunks.put(frame, timeout=1)
        except Exception as exc:
            failed.append(exc)
        finally:
            closed.set()

    thread = Thread(target=collect, daemon=True)
    thread.start()
    try:
        while not closed.is_set() or not chunks.empty():
            try:
                frame = chunks.get(timeout=0.1)
            except queue.Empty:
                continue
            yield frame
        if failed:
            raise OSError("麦克风缓冲中断。") from failed[0]
    finally:
        closed.set()
        thread.join(3)


def end_words(text):
    return re.sub(r"[\W_]+", "", text) in (
        "星河归档",
        "星河归挡",
        "星河归党",
        "星河归檔",
        "星河规档",
        "星河归当",
    )


class Boundary:
    """Cut at a pause or 12 seconds. The recording itself retains silence."""

    def __init__(self, vad):
        self.vad = vad
        vad.reset()
        self.reset()

    def reset(self):
        self.data = bytearray()
        self.first = self.last = None

    def feed(self, frame):
        pos = len(self.data)
        self.data.extend(frame)
        if self.vad.probability(frame) >= 0.35:
            if self.first is None:
                self.first = pos
            self.last = len(self.data)
        return (
            self.last is not None
            and len(self.data) - self.last >= RATE * 2 * 0.65
            or len(self.data) >= RATE * 2 * 12
        )

    def speech(self):
        if self.first is None:
            return b""
        return bytes(self.data[max(0, self.first - RATE // 2) : self.last + RATE // 2])


def repair_wav(path, frames=None):
    # All files here are standard PCM WAVs created by this module (44-byte header).
    with path.open("r+b") as f:
        size = f.seek(0, 2)
        if size < 44:
            return 0
        f.seek(0)
        signature = f.read(4)
        f.seek(36)
        if signature != b"RIFF" or f.read(4) != b"data":
            raise ValueError("录音文件头异常，原文件已保留。")
        size = min(size, 44 + frames * 2) if frames is not None else size
        size -= (size - 44) % 2
        f.truncate(size)
        f.seek(4)
        f.write(struct.pack("<I", size - 8))
        f.seek(40)
        f.write(struct.pack("<I", size - 44))
        f.flush()
        os.fsync(f.fileno())
        return (size - 44) // 2


def capture(store, kind, frames, vad, recognizer, end_keys, ringing, *, initial=""):
    ident = store.create_entry(kind)
    if initial:
        store.segment(ident, 0, -1, 1, initial)
    part = position = 0
    cuts = Boundary(vad)
    completed = False

    def finish_interval(allow_end):
        size = len(cuts.data) // 2
        if not size:
            return None
        speech = cuts.speech()
        text = "" if not speech else None
        short = 0 < len(speech) < RATE * 2 * 4
        first = cuts.first
        if speech and (kind == "note" or short and allow_end):
            text = recognizer.transcribe(speech).strip()
        words = re.sub(r"[\W_]+", "", text or "")
        is_end = (
            allow_end
            and short
            and (end_words(words) or len(words) <= 5 and end_keys.first(speech)[0] == "星河归档")
        )
        cuts.reset()
        if is_end:
            # Exclude the isolated spoken command, keep any earlier silence in the interval.
            return max(position - size, position - size + max(0, first // 2 - RATE // 4))
        store.segment(
            ident, part, position - size, size, text if kind == "note" or not speech else None
        )
        return None

    try:
        with closing(frames) as stream:
            while not completed:
                path = store.wav(ident, part)
                trim = None
                with path.open("xb") as raw, wave.open(raw, "wb") as dest:
                    dest.setparams((1, 2, RATE, 0, "NONE", ""))
                    dest.writeframes(b"")
                    paused = False
                    for frame in stream:
                        if frame is None or ringing():
                            if not paused:
                                finish_interval(False)
                                vad.reset()
                            paused = True
                            continue
                        paused = False
                        dest.writeframes(frame)
                        position += len(frame) // 2
                        if (position // FRAME) % 64 == 0:
                            raw.flush()
                            os.fsync(raw.fileno())
                            if shutil.disk_usage(path.parent).free < 64 * 1024**2:
                                raise OSError("录音空间不足。")
                        if cuts.feed(frame) or position >= PART_LIMIT:
                            trim = finish_interval(True)
                            if trim is not None:
                                completed = True
                                break
                        if position >= PART_LIMIT:
                            break
                    else:
                        raise OSError("麦克风录音中断。")
                if trim is not None:
                    repair_wav(path, trim)
                    checked = store.checked_to(ident, part)
                    if trim > checked:
                        store.segment(ident, part, checked, trim - checked, "")
                part += 1
                position = 0
    finally:
        store.close_entry(ident)
    if kind == "note":
        store.mark_parsed(ident)
    return ident


def parse_entry(store, ident, recognizer, vad, checkpoint):
    """Repair a crash tail, then commit each decoded interval once. Retain the source WAV."""
    for path in sorted((store.root / ident).glob("*.wav")):
        checkpoint()
        part = int(path.stem)
        total = repair_wav(path)
        start = store.checked_to(ident, part)
        if start >= total:
            continue
        cuts = Boundary(vad)
        with wave.open(str(path), "rb") as wav:
            wav.setpos(start)
            while wav.tell() < total:
                checkpoint()
                frame = wav.readframes(FRAME)
                padded = frame.ljust(FRAME * 2, b"\0")
                if cuts.feed(padded) or wav.tell() >= total:
                    end = wav.tell()
                    store.segment(ident, part, start, end - start, None if cuts.speech() else "")
                    start = end
                    cuts.reset()
    for segment in store.segments(ident):
        checkpoint()
        with wave.open(str(store.wav(ident, segment["part"])), "rb") as wav:
            wav.setpos(segment["start"])
            pcm = wav.readframes(segment["frames"])
        text = recognizer.transcribe(pcm).strip()
        store.save_text(ident, segment["part"], segment["start"], text)
    store.close_entry(ident)
    store.mark_parsed(ident)
