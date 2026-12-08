import sys
import unittest
from pathlib import Path
from unittest.mock import call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "jetson-voice"))
import jarvis_buttons as buttons


class ButtonTests(unittest.TestCase):
    def setUp(self):
        self.right = buttons.Button("KEY2", "stop")
        self.left = buttons.Button("KEY1", "start")

    def test_short_presses_and_bounce(self):
        for button, expected in [(self.left, "start"), (self.right, "stop")]:
            with self.subTest(button=button.name):
                self.assertIsNone(button.edge(False, 0))
                self.assertIsNone(button.edge(True, 5_000_000))
                self.assertIsNone(button.edge(False, 10_000_000))
                self.assertEqual(button.edge(True, 150_000_000), expected)
                self.assertIsNone(button.edge(False, 155_000_000))
                self.assertIsNone(button.edge(True, 160_000_000))
                self.assertIsNone(button.hold_timeout())

    def test_early_release_and_left_hold_do_not_power_off(self):
        for button, duration in [(self.right, buttons.POWER_HOLD_NS - 1),
                                 (self.left, buttons.POWER_HOLD_NS)]:
            button.edge(False, 0)
            self.assertIsNone(button.edge(True, duration))
            self.assertIsNone(button.hold_timeout())

    def test_right_hold_fires_once_while_down_then_rearms(self):
        with patch.object(buttons.time, "monotonic_ns", return_value=0) as clock:
            self.right.edge(False, 0)
            self.assertEqual(self.right.hold_timeout(), 3)
            self.assertIsNone(self.right.fire_hold())
            clock.return_value = buttons.POWER_HOLD_NS
            self.assertEqual(self.right.hold_timeout(), 0)
            self.assertEqual(self.right.fire_hold(), "poweroff")
            self.assertIsNone(self.right.fire_hold())
            self.assertIsNone(self.right.edge(False, buttons.POWER_HOLD_NS))
            self.assertIsNone(self.right.hold_timeout())
            self.assertIsNone(self.right.edge(True, 4_000_000_000))
            self.right.edge(False, 5_000_000_000)
            self.assertEqual(self.right.edge(True, 5_200_000_000), "stop")

    def test_queued_release_at_threshold(self):
        self.right.edge(False, 0)
        self.assertEqual(self.right.edge(True, buttons.POWER_HOLD_NS), "poweroff")
        self.assertIsNone(self.right.hold_timeout())
        self.assertIsNone(self.right.edge(True, buttons.POWER_HOLD_NS + 1))

    def test_poweroff_plays_prompt_before_request(self):
        with patch.object(buttons, "pulse_device", return_value="usb"), \
                patch.object(buttons.subprocess, "run") as run:
            run.return_value.returncode = 0
            buttons.control(self.right, "poweroff")
        self.assertEqual(run.call_args_list, [
            call(["paplay", "--device=usb", str(buttons.POWEROFF_PROMPT)], check=True, timeout=6),
            call(["busctl", "--system", "call", "org.freedesktop.login1",
                  "/org/freedesktop/login1", "org.freedesktop.login1.Manager",
                  "PowerOff", "b", "false"]),
        ])

    def test_unavailable_speaker_still_allows_poweroff(self):
        with patch.object(buttons, "pulse_device", side_effect=RuntimeError("missing speaker")), \
                patch.object(buttons.subprocess, "run") as run:
            run.return_value.returncode = 0
            buttons.control(self.right, "poweroff")
        run.assert_called_once()
        self.assertIn("PowerOff", run.call_args.args[0])
