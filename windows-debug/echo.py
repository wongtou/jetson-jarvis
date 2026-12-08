"""Run the original one-turn ASR/TTS echo bench and compare the real speaker output."""
import base64
import shlex
import subprocess
import time

import numpy as np
import audio


def run(ssh, args):
    # Return the generated reference in memory so the Windows microphone can verify it.
    program = """import base64, voice
play = voice.play
def reference(sink, pcm):
    print('REFERENCE ' + base64.b64encode(pcm).decode('ascii'), flush=True)
    play(sink, pcm)
voice.play = reference
voice.main()
"""
    command = ('cd "$HOME/jetson-voice" && set -a && . "$HOME/.config/jetson-voice/env" '
               '&& . "$HOME/.config/jetson-voice/jetson-clash.env" && set +a '
               '&& exec timeout 155 .venv/bin/python -u -c ' + shlex.quote(program) +
               ' --once --wait 24')
    pcm = None
    with audio.record(args.input_device) as blocks:
        with subprocess.Popen(ssh + [command], stdout=subprocess.PIPE, text=True,
                              encoding='utf-8', errors='replace') as process:
            try:
                for line in process.stdout:
                    if line.startswith('REFERENCE '):
                        pcm = np.frombuffer(base64.b64decode(line.split()[1], validate=True), '<i2')
                    else:
                        print(line.rstrip(), flush=True)
                    if '正在聆听' in line:
                        time.sleep(.3)
                        audio.speak('ordinary', args.output_device)
                if process.wait() or pcm is None:
                    raise RuntimeError('One-turn echo did not produce a TTS reference.')
            finally:
                if process.poll() is None:
                    process.terminate()
        time.sleep(.4)
    offset, score = audio.match(blocks, pcm)
    print(f'Synthesized reply: room match {score:.3f}, offset {offset:.2f}s')
    if score < .15:
        raise RuntimeError('Could not identify the synthesized reply at the Windows microphone.')
