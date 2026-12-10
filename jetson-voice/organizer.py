"""Local admin intents and short-lived confirmation state."""

import hashlib
import json
from pathlib import Path
import re
import time
import unicodedata
import wave

from archive_chat import ArchiveChat
from local_agenda import duration_words, network_status, reminder, time_words
from local_notebook import parse_entry
from organizer_store import Store


def normalized(text):
    return re.sub(r"[\s，,。！？!?、“”]", "", unicodedata.normalize("NFKC", text)).lower()


def guide_sections():
    folder = Path(__file__).resolve().parent / "guide"
    text = (folder / "使用说明书.md").read_text(encoding="utf8")
    paragraphs = text.strip().split("\n\n")[1:]
    index = json.loads((folder / "sections.json").read_text(encoding="utf8"))
    sizes = index["frames"]
    if (index["text_sha256"] != hashlib.sha256(text.encode()).hexdigest()
            or len(sizes) != len(paragraphs) or not all(isinstance(n, int) and n > 0 for n in sizes)):
        raise ValueError("说明书文字和录音版本不一致")
    with wave.open(str(folder / "使用说明书.wav"), "rb") as stream:
        if (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) != (1, 2, 24000):
            raise ValueError("说明书录音格式异常")
        if stream.getnframes() != sum(sizes):
            raise ValueError("说明书录音不完整")
        for paragraph, size in zip(paragraphs, sizes):
            yield paragraph, stream.readframes(size)


def intent(text):
    s = normalized(text)
    if re.fullmatch(r"(?:奥特曼)?(?:请|帮我|我想)?(?:播放|播一下|听听|听|读一下|打开|念一下)?(?:使用|操作)?说明书(?:吧)?", s):
        return "manual"
    if s in ("帮助", "设置帮助", "你能做什么", "有哪些设置", "有什么功能", "设置能做什么"):
        return "help"
    # An action mentioned inside dictated text or a reminder is content, not a second command.
    if re.match(r"^(?:请|麻烦|请你)?(?:帮我记(?:一?下|住)|开始口述|开始记录|写(?:个|一条|一篇)?笔记)", s):
        return "note"
    if ("提醒我" in s or "叫我" in s) and not re.match(r"^(?:查|问|取消)", s):
        return "alarm"
    if re.search(r"录音.*(?:解析|转写|转成|转为|转文字|整理|识别)|(?:解析|转写|整理|转换).*录音", s):
        return "parse"
    if re.search(
        r"(?:查|问|搜索|检索|翻看|查看|阅读).*(?:笔记|记事本|备忘录)|(?:记事本|笔记|备忘录).*(?:查询|问答|里.*写)",
        s,
    ):
        return "query"
    if re.search(r"(?:长(?:期|程)?记忆|长记性|常记忆|长期记住|长记忆模式)", s):
        if re.search(r"状态|是否|有没有|了吗|着吗|没有开|不要|别关|查询|查看", s):
            return "memory-status"
        change = s.replace("开关", "")
        if re.search(r"关|清空|忘掉|停用", change):
            return "forget"
        if re.search(r"开|启用|开始|记住", change):
            return "remember"
        return "memory-status"
    if re.search(r"帮我记(?:一?下|住)|开始口述|开始记录|写(?:个|一条|一篇)?笔记", s):
        return "note"
    if re.search(r"网络|联网|无线网|wi[-‑]?fi|网名|(?<![a-z])ip(?![a-z])|爱皮地址|网际网路|互联网", s):
        if not re.search(r"提醒|闹钟|分钟后|点.*叫我|帮我记", s):
            return "network"
    if "取消" in s and re.search(r"提醒|闹钟|定时器|倒计时", s):
        return "cancel-alarm"
    if re.search(r"(?:查看|查询|有哪些|列出|看看).*(?:提醒|闹钟|定时器|倒计时|日历)|(?:提醒|闹钟|倒计时)列表", s):
        return "agenda"
    if re.search(
        r"提醒|定时器|计时器|倒计时|闹钟|叫我|(?:分钟|小时|秒)(?:以|之)?后|(?:明天|后天|[月号日]).*[点时]|[点时].*(?:分|半)",
        s,
    ):
        return "alarm"
    if re.search(r"录(?:个|一段)?音|声音录下来", s):
        return "record"
    if re.search(
        r"记事本|备忘录|(?:开始|口述|写|记|做)(?:个|一条|一篇)?笔记|开始记录|帮我记(?:一?下|住)", s
    ):
        return "note"
    return None


class Organizer:
    def __init__(self, store=None):
        self.store = store or Store()
        self.memory = None
        self.notes = None
        self.pending = None

    def leave(self):
        self.pending = self.notes = None
        if self.memory is not None:
            self.memory.remaining.clear()

    def do(self, text, say, wait, capture_entry, recognizer, new_vad, checkpoint):
        """Return False for existing admin actions. Never send recognized local actions to a model."""
        s = normalized(text)
        act = intent(text)
        if self.pending:
            action, data = self.pending
            if s in ("取消", "算了", "不要", "不用", "取消设置", "取消录音", "不录了", "取消笔记", "不记了"):
                self.pending = None
                say("已取消。")
                return True
            confirmations = ("确认", "确定", "好的", "好", "是的", "开始", "确认开始", "确定开始", "可以", "对")
            if action == "record":
                confirmations += ("开始录音", "确认录音")
            if action in ("alarm", "cancel-alarm"):
                confirmations += ("确认保存",)
            if s in confirmations:
                self.pending = None
                if action == "record":
                    capture_entry("audio")
                elif action == "note":
                    capture_entry("note", data)
                elif action == "cancel-alarm":
                    say("这条提醒已取消。" if self.store.cancel(data) else "这条提醒已经不在待办中。")
                else:
                    due, message, delay = data
                    if delay is not None:
                        due = time.time() + delay
                    if due <= time.time():
                        say("确认时时间已过，请重新设置。")
                    else:
                        self.store.add(due, message)
                        say("提醒已保存。")
                return True
            self.pending = None
            if not act:
                say("没有收到确认，已取消。")
                return True
        if not act:
            return False
        if act == "manual":
            for paragraph, pcm in guide_sections():
                checkpoint()
                say(paragraph, recording=pcm)
        elif act == "help":
            say("可以查网络、设提醒、开关长记忆、口述或查询笔记，也可以离线录音和解析录音。原有的音量、模型和账户查询也可以用。")
        elif act == "network":
            say(wait(network_status))
        elif act == "alarm":
            try:
                when, message, delay = reminder(unicodedata.normalize("NFKC", text), include_delay=True)
            except (ValueError, OverflowError):
                say("时间没有听清。请说明天上午九点提醒我喝水，或半小时后提醒我喝水。")
            else:
                self.pending = ("alarm", (when.timestamp(), message, delay))
                timing = (
                    "确认后" + duration_words(delay)
                    if delay is not None
                    else time_words(when.timestamp())
                )
                say(timing + "提醒你，" + message + "。说确认保存，或说取消。")
        elif act == "cancel-alarm":
            rows = self.store.pending()
            if not rows:
                say("没有待办提醒。")
            else:
                row = rows[0]
                if "刚才" in s or "刚设" in s:
                    row = max(rows, key=lambda r: r["id"])
                self.pending = ("cancel-alarm", row["id"])
                say(
                    "要取消"
                    + time_words(row["due"])
                    + "的提醒，"
                    + row["message"]
                    + "吗？请说确认，或说取消。"
                )
        elif act == "agenda":
            rows = self.store.pending()
            say(f"有{len(rows)}条提醒。" if rows else "没有待办提醒。")
            for row in rows:
                checkpoint()
                say(time_words(row["due"]) + "，" + row["message"] + "。")
        elif act in ("remember", "forget", "memory-status"):
            if act == "remember" and self.memory is None:
                self.memory = ArchiveChat()
            elif act == "forget":
                self.memory = None
            say("长记忆已打开。" if self.memory is not None else "长记忆已关闭。")
        elif act == "record":
            self.pending = ("record", None)
            say("要开始离线录音吗？请说确认开始，或说取消。")
        elif act == "note":
            first = re.search(r"(?:帮我记一下|帮我记下|帮我记住)[，,:： ]*(.+)", text)
            self.pending = ("note", first[1].strip() if first else "")
            say("要开始口述笔记吗？请说确认开始，或说取消。")
        elif act == "parse" or act == "query":

            def parse():
                count = failed = 0
                for kind in ("note", "audio") if act == "parse" else ("note",):
                    for ident in self.store.unfinished(kind):
                        checkpoint()
                        try:
                            parse_entry(self.store, ident, recognizer, new_vad(), checkpoint)
                        except (OSError, EOFError, ValueError, RuntimeError, wave.Error):
                            failed += 1
                            continue
                        if kind == "audio":
                            count += 1
                return count, failed

            count, failed = wait(parse)
            if failed:
                say(f"有{failed}条记录尚未解析完成，原录音已保留。")
            if act == "parse":
                if count or not failed:
                    say(f"已将{count}段录音转成笔记。" if count else "没有待解析的录音。")
            else:
                notes = self.store.notes()
                if notes:
                    self.notes = ArchiveChat(notes)
                    say(f"已打开笔记问答，共{len(notes)}条。请提问。")
                else:
                    say("记事本暂时没有文字。")
        return True
