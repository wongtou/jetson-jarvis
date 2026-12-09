import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "jetson-voice"))


@unittest.skipUnless(sys.platform.startswith("linux"), "uses the Jetson OAuth environment")
class PlanTests(unittest.TestCase):
    def test_missing_model_in_plan_mode_never_uses_paid_fallback(self):
        import jarvis_dialogue as dialog
        from service_errors import ServiceFailure
        with tempfile.TemporaryDirectory() as d, patch.object(dialog, "CONFIG", Path(d)), \
                patch.dict(os.environ, {"JARVIS_DIALOGUE_BACKEND": "chatgpt-plan"}), \
                patch.object(dialog, "_request_reply") as legacy:
            with self.assertRaises(ServiceFailure):
                dialog.request_reply({"role": "user", "content": "test"}, [])
            legacy.assert_not_called()

    def test_limit_after_partial_reply_is_reported(self):
        from plan_dialogue import read_reply
        from service_errors import ServiceFailure
        events = [{"type": "response.output_text.delta", "delta": "部分"},
                  {"type": "response.failed", "response": {"error": {
                      "code": "subscription_sharing_usage_limit_exceeded"}}}]
        with self.assertRaises(ServiceFailure) as err:
            read_reply(b"data: " + json.dumps(event).encode() for event in events)
        self.assertEqual(err.exception.reason, "limit")

    def test_missing_plan_permission_rejected(self):
        from plan_auth import PlanAuthError, record
        with self.assertRaises(PlanAuthError):
            record("example", "user", {"scope": "openid profile", "access_token": "example"})
