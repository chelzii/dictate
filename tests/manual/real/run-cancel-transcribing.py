"""Real desktop F8 during transcription, at several moments, followed by more dictation.

ChatGPT cannot stop a transcription in flight, so its late result must be removed from the
backend page in the background: nothing is pasted, a confirmed clean page is reused,
the next F9 is never blocked by a draft, and F9 right after F8 queues behind the discard.
Run in the initialized user's X11 desktop with a known Mandarin WAV. No chat messages sent.
"""
import time

from harness import (VirtualMic, activate, clear, correct, desktop_text, fixtures, key, save,
                     start_recording, status, timings, wait_for)

rows = []


def discard_entries(since):
    return [e for e in timings() if e.get('outcome') == 'discarded' and e['at'] >= since]


def dictate_once(mic):
    """A normal dictation; the result must be pasted exactly once."""
    start_recording(mic)
    mic.play()
    before = time.time()
    key('F9')
    wait_for(lambda: status().get('phase') in ['done', 'error'] and status().get('lastKeyAt', 0) >= before, 90)
    text = desktop_text()
    assert status()['phase'] == 'done' and correct(text), status().get('status')
    assert text.count('资料') == 1, f'pasted more than once: {text!r}'
    return text


with fixtures(), VirtualMic() as mic:
    for delay, immediate in [(0.05, False), (0.8, False), (1.6, False), (0.3, True), (1.2, True)]:
        activate('后台听写桌面验收')
        clear()
        since = time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime())
        start_recording(mic)
        mic.play()
        key('F9')
        wait_for(lambda: status().get('phase') == 'transcribing', 10, interval=.01)
        time.sleep(delay)
        key('F8')
        wait_for(lambda: status().get('phase') == 'cancelled', 15)
        if not immediate:
            entry = wait_for(lambda: discard_entries(since), 30)[-1]
            assert entry['result'] in ['cleared', 'empty'], entry
        assert desktop_text() == '', 'cancelled transcript must not be inserted'
        clear()
        text = dictate_once(mic)
        entry = discard_entries(since)[-1]
        cold = [e for e in timings() if e.get('outcome') == 'done'][-1].get('coldStart')
        assert entry['result'] in ['cleared', 'empty'], entry
        if entry['result'] == 'empty':
            assert cold, 'an empty editor can still receive the cancelled transcript'
        elif not immediate or entry['discardMs'] < 15000:
            assert not cold, 'the clean warm backend page should be reused'
        rows.append({'f8AfterS': delay, 'f9RightAfterF8': immediate, 'discard': entry['result'],
                     'discardMs': entry['discardMs'], 'nextTranscript': text, 'pass': True})
        print('PASS', rows[-1], flush=True)
        time.sleep(1.5)
save('results-cancel-transcribing.json', {'rows': rows, 'pass': True})
