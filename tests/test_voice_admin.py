from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'jetson-voice'))
import voice_admin as admin
from voice_settings import MODELS, change_volume, read_profile, saved_volume


class SettingsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.config = Path(folder.name)
        self.path = self.config / 'chatgpt-plan.model'
        self.path.write_text(MODELS['medium'] + '\n')

    def apply(self, choice):
        return admin.execute(choice, 'test-output', self.config)

    def test_rejects_unlisted_or_ambiguous_model_output(self):
        for raw in ('{}', '[]', '{"action":"exec","command":"noop"}',
                    '{"action":"volume.get","action":"volume.up"}',
                    '{"action":"volume.get","value":50}', '{"action":"volume.set","value":true}',
                    '{"action":"profile.set","effort":["high"]}', '{"action":"profile.set","model":"other"}'):
            self.assertEqual(admin.validated(raw), {'action': 'clarify'})
        self.assertEqual(self.apply({'action': 'volume.set', 'value': 150})[1], ['range'])
        with patch.object(admin, 'change_volume') as change:
            self.assertEqual(self.apply({'action': 'volume.other'})[1], ['clarify'])
            change.assert_not_called()

    def test_legacy_model_selection_and_all_effort_profiles(self):
        self.assertEqual(read_profile(self.path), (MODELS['medium'], None))
        for tier in MODELS:
            for level in ('low', 'medium', 'high', 'default'):
                _, response = self.apply({'action': 'profile.set', 'model': tier, 'effort': level})
                self.assertEqual(response, ['model-' + tier, 'effort-' + level])
                self.assertEqual(read_profile(self.path), (MODELS[tier], None if level == 'default' else level))
        self.apply({'action': 'profile.set', 'model': 'small', 'effort': 'none'})
        self.assertEqual(self.apply({'action': 'profile.get'})[1], ['model-small', 'effort-none'])
        self.assertEqual(self.apply({'action': 'profile.set', 'model': 'large'})[1], ['incompatible'])
        self.assertEqual(read_profile(self.path), (MODELS['small'], 'none'))
        self.apply({'action': 'profile.set', 'model': 'large', 'effort': 'high'})
        self.assertEqual(read_profile(self.path), (MODELS['large'], 'high'))

    def test_volume_steps_and_persistence(self):
        with patch.object(admin, 'volume_status', return_value=(95, False)), \
             patch.object(admin, 'change_volume', return_value=(100, False)) as write:
            self.assertEqual(self.apply({'action': 'volume.up'})[1], ['volume', 'n100'])
            write.assert_called_once_with('test-output', 100, self.config / 'speaker-volume')
        self.assertEqual(admin.volume_clips(42, True), ['volume','n40','n2','muted'])
        path = self.config / 'speaker-volume'
        with patch('voice_settings.volume_status', side_effect=[(30, False), (40, False)]), \
             patch('voice_settings.pulse'):
            change_volume('test-output', 40, path)
        self.assertEqual(saved_volume(path), 40)

    def test_failed_readback_rolls_back_the_speaker(self):
        with patch('voice_settings.volume_status', side_effect=[(30, True), (10, False)]), \
             patch('voice_settings.pulse') as pulse:
            with self.assertRaises(RuntimeError):
                change_volume('test-output', 40, self.config / 'speaker-volume')
            self.assertEqual(pulse.call_args_list[-2].args, ('set-sink-volume', 'test-output', '30%'))
            self.assertEqual(pulse.call_args_list[-1].args, ('set-sink-mute', 'test-output', '1'))
            self.assertFalse((self.config / 'speaker-volume').exists())


@unittest.skipUnless(sys.platform.startswith('linux'), 'Jetson audio runtime')
class WakeTests(unittest.TestCase):
    def test_admin_is_separate_from_chat_and_works_if_kws_misses_short_wake(self):
        import jarvis
        for keyword, text, active, settings, expected in [
                ('', '奥特曼', False, False, 'admin-wake'),
                ('奥特曼', '奥特曼把音量调小', False, False, 'admin-command'),
                ('奥特曼', '我喜欢奥特曼', False, False, 'timeout'),
                ('奥特曼', '我喜欢奥特曼', True, False, 'ask'),
                ('', '把音量调大', False, False, 'timeout'),
                ('', '把音量调大', True, False, 'ask'),
                ('', '把音量调大', True, True, 'admin-command'),
                ('', '先这样', True, True, 'stop')]:
            keys, local = Mock(), Mock()
            keys.first.return_value = keyword, .5
            local.transcribe.return_value = text
            frames = (u for u in [jarvis.Utterance(b'test', 1.2)])
            with patch.object(jarvis, 'utterances', return_value=frames):
                action, _ = jarvis.conversation_input(None, None, keys, local, 10 if active else None,
                                                      settings_mode=settings)
            self.assertEqual(action, expected)

    def test_cancel_before_classifier_returns_cannot_apply_a_setting(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        import jarvis
        cancelled = Event()
        def choose(*args):
            cancelled.set()
            return {'action': 'volume.up'}
        with ThreadPoolExecutor(max_workers=1) as worker, \
             patch.object(admin, 'choose', side_effect=choose), patch.object(admin, 'execute') as write:
            with self.assertRaises(jarvis.EndConversation):
                jarvis.admin_turn('调大一点', None, 'test', worker, cancelled, Mock(), Mock())
            write.assert_not_called()
