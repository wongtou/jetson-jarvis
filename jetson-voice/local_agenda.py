"""Local Mandarin calendar expressions, Wi-Fi status and offline speech."""

from datetime import datetime, timedelta
import io
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import urllib.request
import wave

from spoken_numbers import spoken_numbers

DIGITS = "零一二三四五六七八九"
NUM = r"[0-9零〇一二两三四五六七八九十百千]+"
REL = re.compile(
    rf"(?:(?P<h>{NUM}|半)个?(?:小时|钟头)(?P<hhalf>半)?|(?P<half>{NUM})个?半小时)?"
    rf"(?:(?P<m>{NUM})分钟?)?(?:(?P<s>{NUM})秒钟?)?(?:以|之|过)?[后後]"
)
CLOCK = re.compile(
    rf"(?:(?P<day>今天|明天|后天|大后天)|(?:(?P<year>{NUM})年)?(?P<month>{NUM})月(?P<date>{NUM})(?:日|号))?"
    rf"(?P<period>凌晨|早上|早晨|上午|中午|下午|傍晚|晚上|夜里)?"
    rf"(?P<h>{NUM})(?:点钟?|时|[:：])(?P<m>半|一刻|三刻|{NUM})?分?"
)
FILLER = re.compile(
    r"^(?:请|帮我|给我|麻烦|设(?:置)?(?:一个|个)?(?:闹钟|提醒|定时器)|提醒我|叫我|通知我|在|到|于)+"
)


def number(s):
    if s.isdecimal():
        return int(s)
    s = s.replace("两", "二").replace("〇", "零")
    if all(c in DIGITS for c in s):
        return int("".join(str(DIGITS.index(c)) for c in s))
    total = digit = 0
    for c in s:
        if c in DIGITS:
            digit = DIGITS.index(c)
        else:
            total += (digit or 1) * {"十": 10, "百": 100, "千": 1000}[c]
            digit = 0
    return total + digit


def reminder(text, now=None, *, include_delay=False):
    """Return a future local time and label. Reject ambiguity before saving anything."""
    now = now or datetime.now()
    text = re.sub(r"[\s，,。！？!?]", "", text).replace("礼拜", "星期")
    text = (
        text.replace("明早", "明天早上")
        .replace("明晚", "明天晚上")
        .replace("后天的", "后天")
        .replace("明天的", "明天")
    )
    if "后" not in text and re.search(r"(计时器|定时器|倒计时)", text):
        text = re.sub(
            r"(个?(?:小时|钟头|分钟|秒钟|秒))(?:的)?(?:计时器|定时器|倒计时|$)", r"\1后", text
        )
    if re.search(r"每天|每周|每星期|星期|下周|周[一二三四五六日天]|昨天", text):
        raise ValueError("请说一次具体日期和时间，例如明天下午三点。")
    match = next(
        (m for m in REL.finditer(text) if any(m.group(k) for k in ("h", "half", "m", "s"))), None
    )
    delay = None
    if match:
        h = match["h"]
        hours = 0.5 if h == "半" else number(h) if h else 0
        if match["half"]:
            hours = number(match["half"]) + 0.5
        if match["hhalf"]:
            hours += 0.5
        delta = timedelta(
            hours=hours, minutes=number(match["m"] or "0"), seconds=number(match["s"] or "0")
        )
        if delta <= timedelta(0):
            raise ValueError("请说一个大于零的时长。")
        when = now + delta
        delay = delta.total_seconds()
    else:
        match = CLOCK.search(text)
        if not match:
            raise ValueError("请说时间和提醒内容，例如半小时后提醒我喝水。")
        h = number(match["h"])
        minute = match["m"] or "零"
        m = {"半": 30, "一刻": 15, "三刻": 45}.get(minute)
        m = number(minute) if m is None else m
        period = match["period"]
        if period and not 0 <= h <= 12:
            raise ValueError("时段和小时不一致，请重新说时间。")
        if period in ("下午", "傍晚", "晚上", "夜里") and 0 < h < 12:
            h += 12
        if period == "中午" and 1 <= h <= 3:
            h += 12
        if period in ("凌晨", "晚上", "夜里") and h == 12:
            h = 0
        try:
            when = now.replace(hour=h, minute=m, second=0, microsecond=0)
            if match["month"]:
                year = number(match["year"]) if match["year"] else now.year
                when = when.replace(year=year, month=number(match["month"]), day=number(match["date"]))
                if not match["year"] and when <= now:
                    when = when.replace(year=year + 1)
            else:
                when += timedelta(days={"明天": 1, "后天": 2, "大后天": 3}.get(match["day"], 0))
                if not match["day"] and when <= now:
                    when += timedelta(days=1)
        except ValueError as exc:
            raise ValueError("日期或时间无效，请再说一次。") from exc
        if when <= now:
            raise ValueError("这个时间已经过去了，请换个时间。")
    before = FILLER.sub("", text[: match.start()]).strip("的")
    after = FILLER.sub("", text[match.end() :]).strip("的")
    # Refuse an unparsed date/time prefix instead of silently scheduling a different day.
    if re.search(r"[年月日号点时分秒周]|[0-9]", before):
        raise ValueError("时间没有听清，请把日期、时间和事项再说一次。")
    result = (when, after or before or "闹钟到点了")
    return (*result, delay) if include_delay else result


def duration_words(seconds):
    mins, sec = divmod(int(seconds), 60)
    hours, mins = divmod(mins, 60)
    return "".join(f"{n}{u}" for n, u in ((hours, "小时"), (mins, "分钟"), (sec, "秒")) if n)


def time_words(ts):
    value = datetime.fromtimestamp(ts)
    return f"{value.month}月{value.day}日{value.hour}点{value.minute:02d}分" + (
        f"{value.second}秒" if value.second else ""
    )


def local_pcm(text):
    import audioop  # Jetson voice runtime uses Python 3.10.

    exe = shutil.which("espeak-ng") or str(Path.home() / ".local/bin/espeak-ng")
    wav = subprocess.run(
        [exe, "-v", "cmn", "-s", "180", "--stdout", "--stdin"],
        input=spoken_numbers(text).encode(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=30,
        check=True,
    ).stdout
    with wave.open(io.BytesIO(wav)) as stream:
        pcm = stream.readframes(stream.getnframes())
        return audioop.ratecv(pcm, 2, 1, stream.getframerate(), 24000, None)[0]


def internet_available():
    # Bypass application proxies to test the board's own route. No user data is sent.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for url in (
        "https://connect.rom.miui.com/generate_204",
        "https://connectivitycheck.gstatic.com/generate_204",
    ):
        try:
            with opener.open(url, timeout=2) as response:
                if response.status == 204 and response.geturl() == url:
                    return True
        except OSError:
            continue
    return False


def network_status():
    def cmd(*args):
        return subprocess.check_output(args, text=True, env=dict(os.environ, LC_ALL="C"), timeout=5)

    devices = json.loads(cmd("ip", "-j", "address", "show"))
    wireless = []
    ips = []
    for dev in devices:
        name = dev["ifname"]
        for address in dev.get("addr_info", []):
            if address["scope"] == "global" and address["family"] in ("inet", "inet6"):
                ips.append((name, ipaddress.ip_address(address["local"])))
        if not (
            (Path("/sys/class/net") / name / "wireless").exists()
            or (Path("/sys/class/net") / name / "phy80211").exists()
        ):
            continue
        result = cmd("iw", "dev", name, "link")
        ssid = re.search(r"^\s*SSID: (.*)$", result, re.M)
        if ssid:
            # iw can escape non-ASCII SSID bytes as \xNN.
            raw = re.sub(
                rb"\\x([0-9A-Fa-f]{2})", lambda m: bytes([int(m[1], 16)]), ssid[1].strip().encode()
            )
            wireless.append((name, raw.decode("utf8", errors="replace")))
    details = []
    for name, ssid in wireless:
        addresses = [ip for iface, ip in ips if iface == name]
        addr = [str(ip) for ip in addresses if ip.version == 4] or [str(ip) for ip in addresses]
        details.append("无线网络是" + ssid + "，无线地址是" + ("，".join(addr) if addr else "尚未分配"))
    if not wireless:
        details.append("没有连接无线网络")
        routes = json.loads(cmd("ip", "-j", "route", "show", "default"))
        active = {r.get("dev") for r in routes}
        details.extend("当前线路地址是" + str(ip) for name, ip in ips if name in active)
    details.append("可以访问互联网" if internet_available() else "互联网连通性检测未通过")
    return "。".join(details) + "。"
