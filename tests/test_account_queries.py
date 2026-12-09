from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'jetson-voice'))
import account_queries as accounts
from service_errors import ServiceFailure
import turn_status
import voice_admin


class ReadOnlyQueries(unittest.TestCase):
    def test_intents_work_without_a_model(self):
        for text, action in [('查一下 ChatGPT 额度', 'quota.get'), ('五小时限额什么时候重置', 'quota.get'),
                             ('阿里云账户还剩多少钱', 'balance.get'), ('查余额', 'balance.get'),
                             ('刚才为什么没回答', 'diagnosis.get'), ('刚刚怎么没有声音', 'diagnosis.get'),
                             ('查阿里云免费额度', None), ('查询银行卡余额', None), ('每天提醒我查额度', None)]:
            self.assertEqual(voice_admin.local_query(text), action)

    def test_quota_selects_by_duration_and_beijing_time(self):
        reset = int(datetime(2026, 1, 1, 17, 4, tzinfo=timezone.utc).timestamp())
        snap = {'primary': {'windowDurationMins': 10080, 'usedPercent': 100},
                'secondary': {'windowDurationMins': 300, 'usedPercent': 0, 'resetsAt': reset}}
        result = {'rateLimitsByLimitId': {'other': {}, 'codex': snap}}
        self.assertEqual(accounts.quota_clips(result, reset - 100),
                         ['q-source', 'q-five', 'n1', 'hundred', 'q-reset', 'n1', 'q-month',
                          'n2', 'q-day', 'n1', 'q-hour', 'n4', 'q-minute', 'q-week', 'n0', 'q-no-reset'])
        self.assertNotIn('q-reset', accounts.quota_clips({'rateLimits': snap}, reset + 10))
        self.assertEqual(accounts.quota_clips({'rateLimitsByLimitId': {'other': snap}}), ['q-failed'])
        snap['secondary']['usedPercent'] = True
        self.assertIn('q-missing-five', accounts.quota_clips({'rateLimits': snap}))

    def test_cash_balance_and_currency_only(self):
        body = {'Success': True, 'Data': {'AvailableCashAmount': '-1,024.05', 'Currency': 'CNY',
                                         'AvailableAmount': '9999.99'}}
        with patch.object(accounts.subprocess, 'run', return_value=Mock(returncode=0, stdout=json.dumps(body))) as cli:
            self.assertEqual(accounts.aliyun_balance(), ['b-cash', 'negative', 'n1', 'thousand', 'n0',
                                                        'n2', 'n10', 'n4', 'point', 'n0', 'n5', 'yuan'])
            cmd = cli.call_args.args[0]
            self.assertIn('cn-qingdao', cmd)
            self.assertIn('jarvis-billing', cmd)
            self.assertIn('QueryAccountBalance', cmd)
            self.assertIs(cli.call_args.kwargs['stdin'], subprocess.DEVNULL)
        self.assertEqual(accounts.balance_clips('0.00', 'USD'), ['b-cash', 'n0', 'usd'])
        for amount, currency in [(None, 'CNY'), ('NaN', 'USD'), ('1.00', '???')]:
            self.assertEqual(accounts.balance_clips(amount, currency), ['b-failed'])
        for error, clip in [('unknown profile: not found', 'b-auth'), ('Forbidden.RAM', 'b-denied'),
                            ('network failure', 'b-failed')]:
            with patch.object(accounts.subprocess, 'run', return_value=Mock(returncode=1, stderr=error, stdout='')):
                self.assertEqual(accounts.aliyun_balance(), [clip])

    @unittest.skipUnless(sys.platform.startswith('linux'), 'stdio pipes on Jetson')
    def test_stdio_queries_read_only_requests_with_notifications(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cli = root / 'test-cli'
            cli.write_text("""#!/usr/bin/env python3
import json, sys
for line in sys.stdin:
    msg = json.loads(line)
    method = msg['method']
    if method == 'initialized':
        continue
    result = {'initialize': {}, 'account/read': {'account': {'type': 'chatgpt'}},
              'account/rateLimits/read': {'rateLimits': {'primary': {'windowDurationMins': 300,
                                                                     'usedPercent': 99}}}}[method]
    print(json.dumps({'method': 'notice'}), flush=True)
    print(json.dumps({'id': msg['id'], 'result': result}), flush=True)
""")
            cli.chmod(0o700)
            self.assertEqual(accounts.read_quota_rpc(str(cli), root),
                             ['q-source', 'q-five', 'n1', 'q-no-reset', 'q-missing-week'])

    def test_diagnosis_is_private_local_and_survives_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory)
            tracker = turn_status.LastTurn(config)
            self.assertEqual(turn_status.diagnostic_clips(config), ['d-none'])
            tracker.progress('asr')
            tracker.fail(ServiceFailure('asr', 'network'))
            tracker.fail(ServiceFailure('chat', 'access'))  # settings actions cannot replace a normal turn
            self.assertEqual(voice_admin.execute({'action': 'diagnosis.get'}, None, config)[1],
                             ['d-prefix', 'stage-asr', 'reason-network'])
            tracker.progress('play')
            self.assertEqual(turn_status.diagnostic_clips(config), ['d-interrupted', 'd-play'])
            tracker.fail()
            self.assertEqual(turn_status.diagnostic_clips(config), ['d-audio'])
            tracker.progress('tts')
            tracker.finish('ok')
            self.assertEqual(turn_status.diagnostic_clips(config), ['d-ok'])
            self.assertEqual(tracker.path.read_text().strip(), 'ok')
            if sys.platform.startswith('linux'):
                self.assertEqual(tracker.path.stat().st_mode & 0o077, 0)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Jetson speech runtime')
    def test_admin_feedback_uses_no_cloud_for_diagnostics(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        import jarvis
        feedback = Mock()
        with ThreadPoolExecutor(1) as worker, patch.object(voice_admin, 'choose', side_effect=AssertionError):
            topic = jarvis.admin_turn('刚才为什么没回答', None, 'sink', worker, Event(), Mock(), feedback)
        self.assertEqual(topic, 'diagnosis.get')
        feedback.assert_called_once()
