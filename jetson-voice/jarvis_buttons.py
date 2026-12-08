#!/usr/bin/python3
"""Use the two momentary buttons on the JetArm header adapter to control Jarvis."""
import subprocess

BUTTONS = {
    "PY.01": ("KEY1", "start"),  # Header pin 22, BCM 25
    "PAC.06": ("KEY2", "stop"),  # Header pin 7, BCM 4
}
MIN_PRESS_NS = 30_000_000
MAX_PRESS_NS = 2_000_000_000
BOUNCE_NS = 100_000_000


class Button:
    def __init__(self, name, action):
        self.name = name
        self.action = action
        self.pressed_at = None
        self.last_release = None

    def edge(self, rising, timestamp):
        if not rising:
            if self.pressed_at is None:
                self.pressed_at = timestamp
            return False

        started = self.pressed_at
        self.pressed_at = None
        if started is None or timestamp - started < MIN_PRESS_NS:
            return False
        previous = self.last_release
        self.last_release = timestamp
        return (timestamp - started <= MAX_PRESS_NS
                and (previous is None or started - previous >= BOUNCE_NS))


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


def control(button):
    # The reload hook asks a running assistant to announce readiness when idle.
    verb = "reload-or-restart" if button.action == "start" else button.action
    result = subprocess.run(
        ["systemctl", "--user", "--no-block", verb, "jarvis.service"]
    )
    print(f"{button.name}: {button.action} jarvis.service, rc={result.returncode}",
          flush=True)


def main():
    chip, buttons = locate_buttons()
    command = ["gpiomon", "--line-buffered", "--format=%o %e %s %n", chip]
    command.extend(str(offset) for offset in buttons)
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as monitor:
        print("Watching JetArm KEY1 (start) and KEY2 (stop)", flush=True)
        for line in monitor.stdout:
            offset, rising, seconds, nanos = map(int, line.split())
            button = buttons[offset]
            if button.edge(rising, seconds * 1_000_000_000 + nanos):
                control(button)
        raise RuntimeError(f"GPIO monitor exited with status {monitor.wait()}")


if __name__ == "__main__":
    main()
