from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
from threading import Event
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'jetson-voice'))
from service_errors import ServiceFailure
from spoken_reply import CHUNK, FIRST_PAGE, Conversation, split_speech, wants_detail, wants_more


class SpeechPolicyTests(unittest.TestCase):
    def test_reserved_stop_is_removed_before_chunking_and_from_spoken_history(self):
        question = {'role': 'user', 'content': '解释“先这样”。'}
        reply = {'role': 'assistant', 'content': '甲' * (CHUNK - 1) + '先这样。也有人写作先、這 樣。'}
        conversation = Conversation()
        conversation.begin_reply(question, reply)
        spoken = ''.join(conversation.remaining)
        self.assertEqual(spoken, '甲' * (CHUNK - 1) + '结束口令。也有人写作结束口令。')
        while conversation.remaining:
            conversation.played()
        self.assertEqual(conversation.history[0]['content'], '解释“先这样”。')
        self.assertEqual(conversation.history[-1]['content'], spoken)

    def test_split_is_lossless_with_and_without_punctuation(self):
        for text in ['这是一个长句' * 97, '先从第一步开始。再来解释第二步，慢一点讲。' * 30,
                     '结果是 3.14。版本为 1.2.3。', '林' * 61 + '192.168.1.2 可以使用。']:
            pieces = split_speech(text)
            self.assertEqual(''.join(pieces), text)
            self.assertTrue(all(0 < len(piece) <= CHUNK for piece in pieces))
        self.assertIn('192.168.1.2', pieces[-1])

    def test_followup_commands_are_distinct_from_new_questions(self):
        self.assertTrue(wants_more('嗯，接着讲吧。'))
        self.assertFalse(wants_more('继续开着空调会耗多少电？'))
        self.assertTrue(wants_detail('详细介绍一下月相变化。'))
        self.assertFalse(wants_detail('不用详细讲，一句话就行。'))


@unittest.skipUnless(sys.platform.startswith('linux'), 'requires Jetson audio dependencies')
class SpeechSessionTests(unittest.TestCase):
    def test_style_is_separate_from_spoken_text_and_socket_is_reused(self):
        import voice
        socket = Mock()
        sent = []
        socket.send.side_effect = lambda frame: sent.append(json.loads(frame))
        def event(kind):
            return json.dumps({'header': {'event': kind, 'task_id': sent[-1]['header']['task_id']}})
        packets = iter([lambda: event('task-started'), lambda: b'12', lambda: b'34',
                        lambda: event('task-finished')] * 2)
        socket.recv.side_effect = lambda: next(packets)()
        with patch.dict(os.environ, DASHSCOPE_API_KEY='test'), \
                patch.object(voice.websocket, 'create_connection', return_value=socket) as connect:
            session = voice.SpeechSession()
            try:
                for _ in range(2):
                    self.assertEqual(session.synthesize('当前为24度。'), b'1234')
            finally:
                session.close()
        connect.assert_called_once()
        self.assertEqual(sent[0]['payload']['parameters']['instruction'], voice.TTS_INSTRUCTIONS)
        self.assertEqual(sent[1]['payload']['input'], {'text': '当前为二十四度。'})
        self.assertNotEqual(sent[0]['header']['task_id'], sent[3]['header']['task_id'])

    def test_failed_task_surfaces_provider_error_without_playing_partial_audio(self):
        import voice
        from service_errors import ProviderError
        socket = Mock()
        session = voice.SpeechSession()
        session.ws = socket
        def failure():
            task = json.loads(socket.send.call_args.args[0])['header']['task_id']
            return json.dumps({'header': {'event': 'task-failed', 'task_id': task, 'error_code': 'Throttling'}})
        packets = iter([lambda: b'12', failure])
        socket.recv.side_effect = lambda: next(packets)()
        with self.assertRaises(ProviderError) as error:
            session.synthesize('测试。')
        self.assertEqual(error.exception.code, 'Throttling')


@unittest.skipUnless(sys.platform.startswith('linux'), 'requires Jetson audio dependencies')
class PlaybackTests(unittest.TestCase):
    def setUp(self):
        import jarvis
        self.jarvis = jarvis
        self.conversation = Conversation()
        self.signal = Event()
        self.spoken = []
        self.cues = []
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.addCleanup(self.worker.shutdown)
        self.text = '海面会随风起伏，波浪一路传向岸边。' * 19
        self.recognize = self.enter_patch(jarvis, 'recognize', return_value='讲讲海浪。')
        self.model = self.enter_patch(jarvis, 'request_reply', return_value={
            'role': 'assistant', 'content': self.text})
        self.tts = self.enter_patch(jarvis.voice.SpeechSession, 'synthesize', side_effect=lambda part, **kw: part)

    def enter_patch(self, target, name, **kwargs):
        patcher = patch.object(target, name, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def output(self, name, pcm=None, signal=None):
        if name == 'answer':
            self.spoken.append(pcm)
        else:
            self.cues.append(name)

    def ask(self):
        self.jarvis.answer(b'', self.conversation, self.output, self.worker, False, self.signal)

    def test_progressive_reply_and_local_continuation(self):
        self.ask()
        self.assertIn('more', self.cues)
        self.assertLessEqual(len(''.join(self.spoken)), FIRST_PAGE)
        self.assertEqual(self.conversation.history[-1]['content'], ''.join(self.spoken))
        self.recognize.return_value = '继续'
        while self.conversation.remaining:
            self.ask()
        self.assertEqual(self.model.call_count, 1)
        self.assertEqual(''.join(self.spoken), self.text)
        self.assertEqual(len(self.conversation.history), 2)

    def test_offline_resume_requires_a_cached_reply_and_a_whole_command(self):
        keys = Mock()
        keys.first.return_value = ('', 0)
        local = Mock()
        audio = b'fixture'
        for transcript, pending, expected in [
                ('继续。', True, ('resume', '继续。')),
                ('全部讲完', True, ('resume', '全部讲完')),
                ('继续开着灯会耗多少电？', True, ('ask', audio)),
                ('继续。', False, ('ask', audio)),
                ('先这样', True, ('stop', None)), ('停一下。', True, ('stop', None)),
                ('怎么停止播放音乐？', True, ('ask', audio))]:
            local.transcribe.return_value = transcript
            frames = (u for u in [self.jarvis.Utterance(audio, 1.0)])
            with patch.object(self.jarvis, 'utterances', return_value=frames):
                result = self.jarvis.conversation_input(None, None, keys, local, 10,
                                                        has_remainder=pending)
            self.assertEqual(result, expected)

    def test_monitor_falls_back_to_short_local_command_if_keyword_is_missed(self):
        import jarvis
        frame = (512).to_bytes(2, 'little') * 512
        for words, expected in [('请停一下。', True), ('停止播放', True), ('别说了', True),
                                ('怎么停止播放音乐？', False)]:
            keys, local = Mock(), Mock()
            keys.engine.is_ready.return_value = False
            local.transcribe.return_value = words
            with patch.object(jarvis.voice, 'frames', return_value=(frame for _ in range(90))):
                monitor = jarvis.StopMonitor('clean-mic', keys, local)
                try:
                    monitor.thread.join(2)
                    self.assertFalse(monitor.thread.is_alive())
                    self.assertEqual(monitor.signal.is_set(), expected)
                    self.assertTrue(local.transcribe.called)
                    self.assertLessEqual(len(local.transcribe.call_args.args[0]), 52 * len(frame))
                finally:
                    monitor.close()

    def test_spoken_wait_message_only_when_actually_waiting_for_model(self):
        for model, expected in [(False, ['pending']), (True, ['pending', 'waiting'])]:
            self.cues.clear()
            task = Mock()
            task.done.side_effect = [False, False, True]
            with patch.object(self.jarvis.time, 'monotonic', side_effect=[0, 3, 11]):
                self.jarvis.await_stage(task, self.output, self.signal, waiting_for_model=model)
            self.assertEqual(self.cues, expected)

    def test_failed_segment_resumes_without_replaying_completed_audio(self):
        self.recognize.return_value = '请详细讲讲。'
        self.tts.side_effect = [split_speech(self.text)[0], TimeoutError(), TimeoutError()]
        with self.assertRaises(ServiceFailure) as failure:
            self.ask()
        self.assertEqual(failure.exception.reason, 'network')
        self.assertEqual(len(self.spoken), 1)
        self.assertEqual(self.tts.call_count, 3)
        self.recognize.return_value = '全部讲完'
        self.tts.side_effect = lambda part, **kw: part
        self.ask()
        self.assertEqual(''.join(self.spoken), self.text)
        self.model.assert_called_once()

    def test_interrupt_discards_unplayed_audio(self):
        def interrupted(name, pcm=None, signal=None):
            if name == 'answer':
                signal.set()
                self.jarvis.check_stopped(signal)
        self.output = interrupted
        with self.assertRaises(self.jarvis.EndConversation):
            self.ask()
        self.assertFalse(self.conversation.history)

    def test_live_keyword_interrupts_with_sentence_recognition_disabled(self):
        jarvis = self.jarvis
        keys = Mock()
        keys.engine.is_ready.side_effect = [True]
        keys.engine.get_result.return_value = '先这样'
        local = Mock()
        with patch.object(jarvis.voice, 'frames', return_value=iter([bytes(1024)])) as capture:
            monitor = jarvis.StopMonitor('echo-cancelled-mic', keys, local)
            try:
                monitor.thread.join(2)
                self.assertTrue(monitor.signal.is_set())
                capture.assert_called_once_with('echo-cancelled-mic', 0)
                local.transcribe.assert_not_called()
            finally:
                monitor.close()

    def test_a_stop_phrase_quoted_in_the_reply_does_not_interrupt_itself(self):
        spoken = self.jarvis.compact_text('你可以说“停一下”来打断我。')
        self.assertFalse(self.jarvis.interrupt_text('停一下。', spoken))
        self.assertTrue(self.jarvis.interrupt_text('先这样。', spoken))

    def test_button_stops_the_current_player_and_discards_the_queue(self):
        proc = Mock()
        proc.poll.return_value = None
        player = self.enter_patch(self.jarvis.subprocess, 'Popen')
        player.return_value.__enter__.return_value = proc
        self.enter_patch(self.jarvis, 'desktop_ready_requested', new=True)
        self.conversation.begin_reply({'role': 'user', 'content': '问题'},
                                      {'role': 'assistant', 'content': self.text})

        def play(name, pcm=None, signal=None):
            if name == 'answer':
                self.spoken.append(pcm)
                self.jarvis.play_until_stopped('test', b'\x00' * 2048, signal, allow_button=True)

        with self.assertRaises(self.jarvis.EndConversation):
            self.jarvis.resume_reply('全部讲完', self.conversation, play, self.worker,
                                     self.signal, local=True)
        proc.kill.assert_called_once()
        self.assertTrue(self.signal.is_set())
        self.assertFalse(self.jarvis.desktop_ready_requested)
        self.assertEqual(len(self.spoken), 1)
        self.model.assert_not_called()

    def test_billing_error_does_not_retry(self):
        self.tts.side_effect = ServiceFailure('tts', 'billing')
        with self.assertRaises(ServiceFailure):
            self.ask()
        self.tts.assert_called_once()
        self.assertFalse(self.spoken)

    def test_next_part_can_be_prepared_while_first_part_plays(self):
        self.recognize.return_value = '详细讲讲。'
        second_started = Event()
        count = 0
        def synth(part, **kwargs):
            nonlocal count
            count += 1
            if count == 2:
                second_started.set()
            return part
        self.tts.side_effect = synth
        def play(name, pcm=None, signal=None):
            if name == 'answer' and not self.spoken:
                self.assertTrue(second_started.wait(timeout=2))
            if name == 'answer':
                self.spoken.append(pcm)
        self.output = play
        self.ask()
        self.assertEqual(''.join(self.spoken), self.text)

    def test_new_question_discards_previous_remainder(self):
        self.ask()
        first_page = ''.join(self.spoken)
        self.assertTrue(self.conversation.remaining)
        self.recognize.return_value = '二加二等于几？'
        self.model.return_value = {'role': 'assistant', 'content': '四。'}
        self.ask()
        self.assertEqual(self.model.call_args.args[1][-1]['content'], first_page)
        self.assertFalse(self.conversation.remaining)
        self.assertEqual(self.conversation.history[-1]['content'], '四。')
