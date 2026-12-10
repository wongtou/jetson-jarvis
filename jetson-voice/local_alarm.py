"""Priority gate and independent systemd user service for persistent offline reminders."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import fcntl
import math
import os
from pathlib import Path
import struct
import subprocess
import time

from local_agenda import local_pcm
from organizer_store import Store


class AlarmDue(Exception):
    pass


class AlarmGate:
    def __init__(self, path=None):
        runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
        self.file = open(path or runtime / "jarvis-alarm.lock", "a+b")

    def active(self):
        # The alarm daemon holds an exclusive lock only while announcing a reminder.
        try:
            fcntl.flock(self.file, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(self.file, fcntl.LOCK_UN)
        return False

    @contextmanager
    def ringing(self):
        fcntl.flock(self.file, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(self.file, fcntl.LOCK_UN)


def chime():
    pcm = bytearray()
    for hz in (659, 880, 988):
        for i in range(4800):
            envelope = min(1, i / 250, (4800 - i) / 600)
            pcm.extend(struct.pack("<h", int(9500 * envelope * math.sin(2 * math.pi * hz * i / 24000))))
        pcm.extend(bytes(1200))
    return bytes(pcm)


def deliver(store, gate, row, play):
    with gate.ringing():
        if not store.still_pending(row["id"]):
            return
        # Start the chime on time even on the neural voice's first (cold) synthesis.
        with ThreadPoolExecutor(max_workers=1) as worker:
            speech = worker.submit(local_pcm, "时间到了。" + row["message"])
            time.sleep(0.25)
            play(chime())
            message = speech.result()
            play(message)
            time.sleep(0.6)
            play(message)
        time.sleep(0.4)  # Drain room echo before the microphone resumes.
        store.delivered(row["id"])


def run():
    from usb_audio import play, pulse_device

    store, gate = Store(), AlarmGate()
    while True:
        row = store.pending(time.time())
        if row is None:
            time.sleep(0.4)
            continue
        try:
            deliver(store, gate, row, lambda pcm: play(pulse_device("sinks", timeout=3), pcm))
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            print("提醒尚未播完，将重试：" + type(exc).__name__, flush=True)
            time.sleep(5)


if __name__ == "__main__":
    run()
