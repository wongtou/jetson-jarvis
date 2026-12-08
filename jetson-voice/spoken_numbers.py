"""Prepare Chinese numbers for speech without modifying the chat transcript."""

import re


DIGITS = '零一二三四五六七八九'
DIGIT_TABLE = str.maketrans('0123456789', DIGITS)
GROUP_UNITS = ('', '万', '亿', '万亿')
TOKEN = re.compile(
    r'(?P<literal>https?://[^\s\u3000-\u9fff]+|\x60[^\x60\n]+\x60|'
    r'[A-Za-z][A-Za-z0-9_]*(?:[.-][A-Za-z0-9_]+)*)'
    r'|(?P<date>[0-9]{4}-[0-9]{2}-[0-9]{2})(?![0-9])'
    r'|(?P<dotted>[0-9]+(?:\.[0-9]+){2,})'
    r'|(?P<sign>(?<![A-Za-z0-9])[-+−])?'
    r'(?P<whole>[0-9]{1,3}(?:,[0-9]{3})+(?![0-9])|[0-9]+)'
    r'(?:\.(?P<fraction>[0-9]+))?(?P<percent>[%％])?'
)
IDENTIFIER = re.compile(r'(?:验证码|邮编|邮政编码|编号|手机号码?|电话号码?|账号|密码)\s*(?:是|为|[:：])?\s*$')


def group_words(number):
    words = []
    skipped_zero = False
    for place, unit in ((1000, '千'), (100, '百'), (10, '十'), (1, '')):
        digit, number = divmod(number, place)
        if digit:
            if skipped_zero:
                words.append('零')
            words.append(DIGITS[digit] + unit)
            skipped_zero = False
        elif words:
            skipped_zero = True
    return ''.join(words)


def cardinal(digits):
    if digits == '0':
        return '零'
    if digits.startswith('0') or len(digits) > 16:
        return digits.translate(DIGIT_TABLE)
    value = int(digits)
    groups = []
    while value:
        value, group = divmod(value, 10000)
        groups.append(group)
    words = []
    previous_index = None
    for index in reversed(range(len(groups))):
        group = groups[index]
        if not group:
            continue
        if previous_index is not None and (previous_index > index + 1 or group < 1000):
            words.append('零')
        words.append(group_words(group) + GROUP_UNITS[index])
        previous_index = index
    result = ''.join(words)
    return result[1:] if result.startswith('一十') else result


def spoken_numbers(text):
    def replace(match):
        if match['literal']:
            return match[0]
        if match['date']:
            year, month, day = match[0].split('-')
            if 1 <= int(month) <= 12 and 1 <= int(day) <= 31:
                return year.translate(DIGIT_TABLE) + '年' + cardinal(str(int(month))) + '月' + cardinal(str(int(day))) + '日'
            return match[0]
        if match['dotted']:
            return match[0].translate(DIGIT_TABLE).replace('.', '点')
        whole = match['whole'].replace(',', '')
        before = text[max(0, match.start() - 15):match.start()]
        after = text[match.end():]
        is_year = len(whole) == 4 and after.startswith('年') and not match['fraction']
        by_digit = is_year or IDENTIFIER.search(before)
        value = whole.translate(DIGIT_TABLE) if by_digit else cardinal(whole)
        if whole == '2' and not match['fraction'] and after.startswith(('个', '只', '张', '台', '本', '辆', '位', '件', '份', '瓶', '杯')):
            value = '两'
        if match['fraction']:
            value += '点' + match['fraction'].translate(DIGIT_TABLE)
        sign = {'-':'负', '−':'负', '+':'正'}.get(match['sign'], '')
        return sign + ('百分之' if match['percent'] else '') + value

    spoken = TOKEN.sub(replace, text)
    # A lone syllable is easy to mishear; give bare single-digit replies a Chinese lead-in.
    if re.fullmatch(r'\s*[0-9][。.!！]?\s*', text):
        return '答案是' + spoken.strip().rstrip('。.!！') + '。'
    return spoken
