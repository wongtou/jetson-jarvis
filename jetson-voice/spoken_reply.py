"""Keep a spoken reply and its playback position for the current conversation."""
from collections import deque
import re


CHUNK = 64
FIRST_PAGE = 100
NEXT_PAGE = 180
SENTENCE = re.compile(r'[。！？!?\n]+[”’」』）]*|\.(?=\s|$)')
# Filter before splitting, so even a phrase across a chunk boundary is covered.
RESERVED_STOP = re.compile(r'先[\W_]*[这這][\W_]*[样樣]')
CLAUSE = re.compile(r'[，；：、;:]|,(?!\d)|\s+')
DETAIL = re.compile(r'详细|仔细讲|展开|完整|从头到尾|讲完|说完|逐步|一步一步|'
                    r'分步骤|讲.{0,6}故事|读.{0,3}全文')
BRIEF = re.compile(r'简短|简要|简洁|简单说|一句话|说重点|不用.{0,2}详细|不[要必用].{0,2}展开')
MORE = re.compile(r'(?:好的?|嗯)?(?:那就?|请)?(?:继续(?:讲|说|播放|读|往下讲)?|接着(?:讲|说|读)|往下(?:讲|说|读)|'
                  r'(?:全部|一口气)(?:读完|说完|讲完))(?:吧|下去|一下|好吗)?')


def wants_detail(text):
    return bool(DETAIL.search(text) and not BRIEF.search(text))


def wants_more(text):
    return bool(MORE.fullmatch(re.sub(r'[\W_]+', '', text)))


def split_speech(text):
    """Prefer sentence ends, then clauses. Keep every character of the reply."""
    parts = []
    while len(text) > CHUNK:
        cut = CHUNK
        for pattern in (SENTENCE, CLAUSE):
            ends = [m.end() for m in pattern.finditer(text, 0, CHUNK + 1)
                    if m.end() <= CHUNK and m.end() >= 8]
            if ends:
                cut = ends[-1]
                break
        else:
            # Move before an ASCII token crossing the boundary (a date, IP, or word).
            token = re.search(r'[A-Za-z0-9.,_+%-]+$', text[:cut])
            if token and token.start() and re.match(r'[A-Za-z0-9.,_+%-]', text[cut]):
                cut = token.start()
        parts.append(text[:cut])
        text = text[cut:]
    if text:
        parts.append(text)
    return parts


class Conversation:
    def __init__(self):
        self.history = deque(maxlen=12)
        self.remaining = deque()

    def begin_reply(self, question, reply):
        spoken = RESERVED_STOP.sub('结束口令', reply['content'])
        self.remaining = deque(split_speech(spoken))
        self.question = question
        self.heard = dict(reply, content='')

    def page(self, budget):
        parts = []
        length = 0
        for part in self.remaining:
            if budget and parts and length + len(part) > budget:
                break
            parts.append(part)
            length += len(part)
        return parts

    def played(self):
        if not self.heard['content']:
            self.history.extend((self.question, self.heard))
        self.heard['content'] += self.remaining.popleft()
