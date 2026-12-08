#!/usr/bin/python3
"""Use the two momentary buttons on the JetArm header adapter to control Jarvis."""
import select
import subprocess
import time
from pathlib import Path

from usb_audio import pulse_device

BUTTONS = {
    "PY.01": ("KEY1", "start"),  # Header pin 22, BCM 25
    "PAC.06": ("KEY2", "stop"),  # Header pin 7, BCM 4
}
MIN_PRESS_NS = 30_000_000
MAX_PRESS_NS = 2_000_000_000
BOUNCE_NS = 100_000_000
POWER_HOLD_NS = 3_000_000_000
POWEROFF_PROMPT = Path(__file__).resolve().parent / "sounds" / "poweroff.wav"


class Button:
    def __init__(self, name, action):
        self.name = name
        self.action = action
        self.pressed_at = None
        self.last_release = None
        self.poweroff_deadline = None
        self.long_press_sent = False

    def edge(self, rising, timestamp):
        if not rising:
            if self.pressed_at is not None:
                return None
            if self.last_release is not None and timestamp - self.last_release < BOUNCE_NS:
                return None
            self.pressed_at = timestamp
            self.long_press_sent = False
            if self.action == "stop":
                self.poweroff_deadline = time.monotonic_ns() + POWER_HOLD_NS
            return None

        started = self.pressed_at
        self.pressed_at = None
        self.poweroff_deadline = None
        if started is None or timestamp - started < MIN_PRESS_NS:
            return None
        self.last_release = timestamp
        if self.long_press_sent:
            return None
        duration = timestamp - started
        # The release can already be in the pipe when a busy listener runs again.
        if self.action == "stop" and duration >= POWER_HOLD_NS:
            return "poweroff"
        if duration <= MAX_PRESS_NS:
            return self.action
        return None

    def hold_timeout(self):
        if self.poweroff_deadline is None:
            return None
        return max(0, self.poweroff_deadline - time.monotonic_ns()) / 1_000_000_000

    def fire_hold(self):
        if self.poweroff_deadline is None or time.monotonic_ns() < self.poweroff_deadline:
            return None
        self.poweroff_deadline = None
        self.long_press_sent = True
        return "poweroff"


def locate_buttons():
    chips = set()
    buttons = {}
    for line, (name, action) in BUTTONS.items():
        chip, offset = subprocess.check_output(
            ["gpiofind", line], text=True
        ).split()
        chips.add(chip)
        buttons[int(offset)] = Button(name, action)
    if len(chips) != 1 or len(buttons) != len(BUTTONS):
        raise RuntimeError("Unexpected GPIO mapping for the JetArm adapter")
    return chips.pop(), buttons


def control(button, action):
    if action == "poweroff":
        try:
            sink = pulse_device("sinks", timeout=2)
            subprocess.run(["paplay", "--device=" + sink, str(POWEROFF_PROMPT)],
                           check=True, timeout=6)
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            print(f"{button.name}: poweroff announcement unavailable: {exc}", flush=True)
        command = ["busctl", "--system", "call", "org.freedesktop.login1",
                   "/org/freedesktop/login1", "org.freedesktop.login1.Manager",
                   "PowerOff", "b", "false"]
    else:
        # The reload hook asks a running assistant to announce readiness when idle.
        verb = "reload-or-restart" if action == "start" else action
        command = ["systemctl", "--user", "--no-block", verb, "jarvis.service"]
    print(f"{button.name}: {action}", flush=True)
    result = subprocess.run(command)
    if result.returncode:
        print(f"{button.name}: {action} failed, rc={result.returncode}", flush=True)


def main():
    chip, buttons = locate_buttons()
    right = next(button for button in buttons.values() if button.action == "stop")
    command = ["gpiomon", "--line-buffered", "--format=%o %e %s %n", chip]
    command.extend(str(offset) for offset in buttons)
    # No read-ahead: select must also see a release queued immediately after a press.
    with subprocess.Popen(command, stdout=subprocess.PIPE, bufsize=0) as monitor:
        print("Watching JetArm KEY1 (start) and KEY2 (stop; hold 3s to power off)", flush=True)
        while True:
            readable, _, _ = select.select([monitor.stdout], [], [], right.hold_timeout())
            if readable:
                line = monitor.stdout.readline()
                if not line:
                    break
                offset, rising, seconds, nanos = map(int, line.split())
                button = buttons[offset]
                action = button.edge(rising, seconds * 1_000_000_000 + nanos)
            else:
                button = right
                action = button.fire_hold()
            if action:
                control(button, action)
        raise RuntimeError(f"GPIO monitor exited with status {monitor.wait()}")


if __name__ == "__main__":
    main()
