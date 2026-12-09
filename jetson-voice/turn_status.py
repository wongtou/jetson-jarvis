"""Retain only the last normal voice turn's stage and outcome, never its contents."""
from service_errors import ServiceFailure
from voice_settings import CONFIG, write_setting


STAGES = {'asr': 'stage-asr', 'chat': 'stage-dialogue', 'web': 'stage-dialogue',
          'tts': 'stage-tts', 'play': 'd-play'}
REASONS = {'unclear', 'network', 'service', 'access', 'billing', 'limit', 'login', 'free-quota',
           'bridge', 'bridge-key', 'web-timeout'}


class LastTurn:
    def __init__(self, config=CONFIG):
        self.path = config / 'last-turn.status'
        self.stage = None

    def save(self, state):
        try:
            write_setting(self.path, state + '\n')
        except OSError:
            pass  # A read-only disk must not interrupt speech.

    def progress(self, stage):
        if self.stage != stage:
            self.stage = stage
            self.save('running ' + stage)

    def finish(self, outcome):
        if self.stage is not None:
            self.save(outcome)
            self.stage = None

    def fail(self, exc=None):
        if isinstance(exc, ServiceFailure):
            self.finish(f'failed {exc.stage} {exc.reason}')
        else:
            self.finish('audio' if self.stage == 'play' else 'unknown')


def diagnostic_clips(config=CONFIG):
    try:
        state = (config / 'last-turn.status').read_text().split()
    except OSError:
        return ['d-none']
    if len(state) == 1:
        return [{'ok': 'd-ok', 'stopped': 'd-stop', 'timeout': 'd-timeout',
                 'audio': 'd-audio'}.get(state[0], 'd-other')]
    if len(state) == 2 and state[0] == 'running' and state[1] in STAGES:
        return ['d-interrupted', STAGES[state[1]]]
    if len(state) == 3 and state[0] == 'failed' and state[1] in STAGES and state[2] in REASONS:
        return ['d-prefix', *ServiceFailure(*state[1:]).prompts()]
    return ['d-other']
