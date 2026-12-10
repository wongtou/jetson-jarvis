from datetime import datetime, timedelta
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "jetson-voice"))
from archive_chat import ArchiveChat
from local_agenda import reminder
from local_notebook import capture, parse_entry
from organizer import Organizer, intent
from organizer_store import Store


class AgendaTests(unittest.TestCase):
    def test_relative_and_calendar(self):
        now = datetime(2026, 12, 31, 18, 15)
        for phrase, when in [
            ("半个小时之后提醒我喝水", now + timedelta(minutes=30)),
            ("一个半小时后提醒我喝水", now + timedelta(minutes=90)),
            ("两分钟十秒后提醒我喝水", now + timedelta(seconds=130)),
            ("明天上午九点零五分提醒我喝水", datetime(2027, 1, 1, 9, 5)),
            ("后天下午三点半提醒我喝水", datetime(2027, 1, 2, 15, 30)),
            ("1月2号晚上八点一刻提醒我喝水", datetime(2027, 1, 2, 20, 15)),
            ("九点提醒我喝水", datetime(2027, 1, 1, 9)),
        ]:
            with self.subTest(phrase):
                self.assertEqual(reminder(phrase, now), (when, "喝水"))
        for phrase in (
            "今天早上八点提醒我喝水",
            "三月三十二号九点提醒我喝水",
            "明天二十五点提醒我喝水",
            "下周一九点提醒我喝水",
        ):
            with self.assertRaises(ValueError):
                reminder(phrase, now)

    def test_local_routes(self):
        cases = {
            "现在连了哪个WiFi": "network",
            "查询记事本": "query",
            "帮我记一下明天下午三点开会": "note",
            "打开长记忆": "remember",
            "关掉长期记忆": "forget",
            "长记忆开关状态": "memory-status",
            "打开长记忆开关": "remember",
            "不要关闭长记忆": "memory-status",
            "明天早上八点提醒我关闭长记忆": "alarm",
            "帮我记一下关闭长记忆的方法": "note",
            "两分钟后提醒我喝水": "alarm",
            "开始录音": "record",
            "解析之前的录音": "parse",
            "把音量调小": None,
        }
        for phrase, expected in cases.items():
            self.assertEqual(intent(phrase), expected, phrase)


class OrganizerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name))
        self.org = Organizer(self.store)
        self.say, self.cap = Mock(), Mock()

    def command(self, s):
        return self.org.do(s, self.say, lambda job: job(), self.cap, None, None, lambda: None)

    def test_confirmation_and_persistence(self):
        self.command("半小时后提醒我喝水")
        self.assertFalse(self.store.pending())
        self.command("取消")
        self.assertFalse(self.store.pending())
        self.command("明天上午十点提醒我开会")
        self.command("确认保存")
        reopened = Store(self.store.root)
        self.assertEqual(reopened.pending()[0]["message"], "开会")
        self.command("确认保存")
        self.assertEqual(len(reopened.pending()), 1)
        self.command("录音")
        self.cap.assert_not_called()
        self.command("确认开始")
        self.cap.assert_called_once_with("audio")

    def test_note_captures_only_after_confirmation_and_keeps_inline_text(self):
        self.command("开始口述笔记")
        self.assertIn("确认开始", self.say.call_args.args[0])
        self.cap.assert_not_called()
        self.command("取消")
        self.command("确认开始")
        self.cap.assert_not_called()
        self.command("帮我记一下蓝色雨伞")
        self.org.leave()
        self.command("确认开始")
        self.cap.assert_not_called()
        self.command("帮我记一下蓝色雨伞")
        self.command("确认开始")
        self.command("确认开始")
        self.cap.assert_called_once_with("note", "蓝色雨伞")

    def test_switching_from_a_pending_note_to_recording_asks_again(self):
        self.command("帮我记一下蓝色雨伞")
        self.command("开始录音")
        self.cap.assert_not_called()
        self.assertIn("离线录音", self.say.call_args.args[0])
        self.command("确认开始")
        self.cap.assert_called_once_with("audio")

    def test_timer_starts_at_confirmation_and_can_be_cancelled_by_voice(self):
        self.command("三秒后提醒我看炉子")
        with patch("organizer.time.time", return_value=3000):
            self.command("确认")
        self.assertEqual(self.store.pending()[0]["due"], 3003)
        self.command("取消下一个提醒")
        self.assertTrue(self.store.pending())
        self.command("确认")
        self.assertFalse(self.store.pending())

    def test_dictation_resumes_after_alarm_without_recording_its_samples(self):
        class Vad:
            def reset(self): pass
            def probability(self, frame): return float(any(frame))
        one = b"AB" * 512
        two = b"CD" * 512
        alert = b"XY" * 512
        stop = b"EF" * 512
        quiet = bytes(1024)
        ringing = [False]
        def frames():
            for data in (one, alert, two, stop):
                ringing[0] = data == alert
                yield from [data] * 34
                yield from [quiet] * 34
        asr = Mock()
        asr.transcribe.side_effect = ["第一句", "第二句", "星河归档"]
        key = Mock()
        key.first.return_value = ("", 0)
        ident = capture(self.store, "note", frames(), Vad(), asr, key, lambda: ringing[0])
        self.assertEqual(self.store.notes()[0]["内容"].split(), ["第一句", "第二句"])
        with wave.open(str(self.store.wav(ident, 0))) as wav:
            saved = wav.readframes(wav.getnframes())
        self.assertIn(one, saved)
        self.assertIn(two, saved)
        self.assertNotIn(alert, saved)
        self.assertNotIn(stop, saved)

    def test_multiple_timers_and_calendar_entries_keep_separate_deadlines_and_titles(self):
        now = datetime.now()
        date = now + timedelta(days=3)
        labels = ["喝水", "起身", "开会", "读书"]
        phrases = [
            "半小时后提醒我喝水", "半小时后提醒我起身",
            f"{date.month}月{date.day}号上午九点提醒我开会",
            f"{date.month}月{date.day}号上午九点提醒我读书",
        ]
        with patch("organizer.time.time", return_value=now.timestamp()):
            for phrase in phrases:
                self.command(phrase)
                self.command("确认")
        reopened = Store(self.store.root)
        entries = reopened.pending()
        self.assertEqual([row["message"] for row in entries], labels)
        self.assertEqual(entries[0]["due"], entries[1]["due"])
        self.assertEqual(entries[2]["due"], entries[3]["due"])
        self.say.reset_mock()
        self.command("查看提醒")
        self.assertEqual(self.say.call_args_list[0].args[0], "有4条提醒。")
        for call, label in zip(self.say.call_args_list[1:], labels, strict=True):
            self.assertIn(label, call.args[0])
        for entry in entries:
            self.assertEqual(reopened.pending(entries[-1]["due"])["id"], entry["id"])
            reopened.delivered(entry["id"])
        self.assertFalse(reopened.pending())

    def test_manual_is_a_complete_local_recording_and_dictation_keeps_its_meaning(self):
        for phrase in ("奥特曼说明书", "播放使用说明书", "说明书"):
            self.assertEqual(intent(phrase), "manual")
        self.assertEqual(intent("帮我记一下说明书的位置"), "note")
        self.assertTrue(self.command("说明书"))
        calls = self.say.call_args_list
        self.assertIn("贾维斯", calls[0].args[0])
        self.assertIn("奥特曼说明书", calls[-1].args[0])
        audio = b"".join(call.kwargs["recording"] for call in calls)
        self.assertGreater(len(audio), 20 * 48000)
        self.assertLess(len(audio), 90 * 48000)

    def test_long_memory_survives_exit_but_not_disable_or_restart(self):
        self.command("打开长记忆")
        m = self.org.memory
        for i in range(20):
            m.begin_reply({"role": "user", "content": str(i)}, {"role": "assistant", "content": "好"})
            m.played()
        self.org.leave()
        self.assertEqual(len(self.org.memory.history), 40)
        self.assertIsNone(Organizer(self.store).memory)
        self.command("关闭长记忆")
        self.assertIsNone(self.org.memory)
        self.command("打开长记忆")
        self.assertFalse(self.org.memory.history)

    def test_notebook_and_recording_separate_and_parse_is_idempotent(self):
        class VAD:
            def reset(self):
                pass

            def probability(self, frame):
                return float(any(frame))

        tone = b"\x11\x00" * 512
        quiet = bytes(1024)

        def frames():
            for level in [tone, quiet, tone, quiet]:
                yield from [level] * 35

        for kind in ("note", "audio"):
            asr = Mock()
            asr.transcribe.side_effect = ["记下蓝色雨伞", "星河归档"]
            keys = Mock()
            keys.first.return_value = ("", 0)
            ident = capture(self.store, kind, frames(), VAD(), asr, keys, lambda: False)
            with wave.open(str(self.store.wav(ident, 0))) as w:
                self.assertLess(w.getnframes(), len(list(frames())) * 512)
            if kind == "note":
                self.assertEqual(len(self.store.notes()), 1)
            else:
                self.assertEqual(len(self.store.notes()), 1)
                offline = Mock()
                offline.transcribe.return_value = "记下蓝色雨伞"
                parse_entry(self.store, ident, offline, VAD(), lambda: None)
                parse_entry(self.store, ident, offline, VAD(), lambda: None)
                offline.transcribe.assert_called_once()
        notes = self.store.notes()
        self.assertEqual(len(notes), 2)
        self.assertTrue(all("时间" in n and "星河" not in n["内容"] for n in notes))

    def test_failed_recording_stays_queued_without_blocking_other_entries(self):
        first = self.store.create_entry("audio")
        second = self.store.create_entry("audio")
        self.store.wav(first, 0).write_bytes(b"bad!" * 30)
        with wave.open(str(self.store.wav(second, 0)), "wb") as wav:
            wav.setparams((1, 2, 16000, 0, "NONE", ""))
            wav.writeframes(b"AB" * 512)
        vad = Mock()
        vad.probability.return_value = 1
        recognizer = Mock()
        recognizer.transcribe.return_value = "蓝伞"
        self.org.do("录音解析", self.say, lambda fn: fn(), self.cap, recognizer, lambda: vad, lambda: None)
        self.assertEqual(self.store.unfinished("audio"), [first])
        self.assertEqual(self.store.notes()[0]["内容"].strip(), "蓝伞")
        self.assertTrue(any("尚未解析" in call.args[0] for call in self.say.call_args_list))

    def test_crash_tail_recovered_without_duplicate_text(self):
        ident = self.store.create_entry("audio")
        with wave.open(str(self.store.wav(ident, 0)), "wb") as w:
            w.setparams((1, 2, 16000, 0, "NONE", ""))
            w.writeframes(b"AB" * 1024)
        with self.store.wav(ident, 0).open("ab") as f:
            f.write(b"CD" * 1024)
        vad = Mock()
        vad.probability.return_value = 1
        asr = Mock()
        asr.transcribe.return_value = "恢复"
        parse_entry(self.store, ident, asr, vad, lambda: None)
        self.assertEqual(len(asr.transcribe.call_args.args[0]), 4096)
        self.assertEqual(len(self.store.notes()), 1)

    def test_notebook_context_contains_all_entries_but_never_general_history(self):
        notes = [{"时间": "周一", "内容": "蓝伞"}, {"时间": "周二", "内容": "绿帽"}]
        chat = ArchiveChat(notes)
        question = {"role": "user", "content": "是什么颜色？"}
        with patch("archive_chat.plan", return_value={"role": "assistant", "content": "蓝色"}) as model:
            chat.reply(question, [{"role": "user", "content": "我问的是伞"}])
            payload, previous, instructions, _ = model.call_args.args
            self.assertIn("蓝伞", payload["content"])
            self.assertIn("绿帽", payload["content"])
            self.assertIn("我问的是伞", previous[0]["content"])
            self.assertIn("不能执行", instructions)


@unittest.skipUnless(sys.platform == "linux", "PulseAudio runs on Linux")
class AlarmTests(unittest.TestCase):
    def test_priority_lock_releases_after_playback_failure(self):
        from local_alarm import AlarmGate, deliver

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            store = Store(root)
            ident = store.add(1, "喝水")
            alarm, listener = AlarmGate(root / "lock"), AlarmGate(root / "lock")
            try:

                played = []

                def play(audio):
                    self.assertTrue(listener.active())
                    self.assertTrue(store.still_pending(ident))
                    played.append(audio)
                    if len(played) == 3:
                        raise OSError("second announcement interrupted")

                with (
                    patch("local_alarm.chime", return_value=b"bell"),
                    patch("local_alarm.local_pcm", return_value=b"speech") as render,
                    patch("local_alarm.time.sleep"),
                ):
                    with self.assertRaises(OSError):
                        deliver(store, alarm, store.pending(2), play)
                    self.assertEqual(played, [b"bell", b"speech", b"speech"])
                    render.assert_called_once_with("时间到了。喝水")
                    self.assertFalse(listener.active())
                    self.assertEqual(store.pending(2)["id"], ident)
                    deliver(store, alarm, store.pending(2), play)
                    self.assertEqual(played[3:], [b"bell", b"speech", b"speech"])
                    self.assertEqual(render.call_count, 2)
                    self.assertFalse(store.pending())
            finally:
                alarm.file.close()
                listener.file.close()
