"""PCM buffer, read cursor and input quality independent of the capture driver."""
import array
import math
import time
from collections import deque

from ..config import SOFT_LEVEL


class InputQuality:
    """Summarize the input before padding and before Chrome's own gain control."""

    def __init__(self, channel=None):
        self.channel = channel
        self.asr = False
        self.volume = None
        self.muted = False
        self.peak = 0
        self.frames = self.audible = self.strong = 0
        self.hot = deque(maxlen=24)
        self.overloaded = False
        self.gap_ms = self.gaps = self.quiet_frames = self.longest_quiet = 0

    def interval(self, seconds):
        # A delayed read can also be a scheduling pause. Report it separately
        # from actual sample loss and never throw away audio based on it.
        self.gap_ms = max(self.gap_ms, round(seconds * 1000))
        self.gaps += seconds >= .2

    def settings(self, volume, muted):
        self.volume = round(100 * volume)
        self.muted = bool(muted)

    def observe(self, level):
        # Approximately 40 ms per observation. A single click is not sustained sound.
        self.peak = max(self.peak, level)
        self.frames += 1
        self.audible += level >= .001
        # The fixed-gain ASR signal is quieter. Scale only the meter, never the PCM.
        strong = self.meter_level(level) >= SOFT_LEVEL
        self.strong += strong
        self.quiet_frames = 0 if strong else self.quiet_frames + 1
        self.longest_quiet = max(self.longest_quiet, self.quiet_frames)
        self.hot.append(level >= .999)
        self.overloaded |= sum(self.hot) >= 3

    def meter_level(self, level):
        return min(1.0, level * 10) if self.asr else level

    def issue(self):
        if self.muted or self.volume == 0:
            return 'muted'
        if self.volume is not None and self.volume < 20:
            return 'lowVolume'
        if self.frames < 3:
            return 'short'
        if self.overloaded:
            return 'hot'
        if self.audible < 3:
            return 'silent'
        return 'quiet' if self.strong < 3 else 'ok'

    def warning(self, elapsed):
        if sum(self.hot) >= 3:
            return '输入接近满幅，请稍远离麦克风'
        if self.muted or self.volume == 0:
            return '麦克风已静音，请检查系统输入'
        if self.volume is not None and self.volume < 20:
            return f'麦克风输入仅 {self.volume}%，建议调高'
        if elapsed >= 2.5 and self.strong < 3:
            if self.audible < 3:
                return '几乎没有声音，请检查麦克风'
            return '录音声音偏小，请靠近麦克风'
        if self.strong >= 3 and self.quiet_frames >= 100:
            return '连续数秒声音偏小，请检查收音'
        return ''

    def summary(self):
        return {'channel': {'FL': 'left', 'FR': 'right'}.get(self.channel, 'default'),
                'profile': ('asr' if self.asr else 'enhanced') if self.channel else 'system',
                'volumePct': self.volume, 'maxReadGapMs': self.gap_ms, 'readGaps': self.gaps,
                'quietRunMs': self.longest_quiet * 40,
                'peakDbfs': round(20 * math.log10(self.peak), 1) if self.peak else None,
                'issue': self.issue()}


class AudioBuffer:
    RATE = 48000
    BYTES_PER_SECOND = RATE * 2
    MAX_BYTES = 482 * BYTES_PER_SECOND

    def __init__(self, key_at, channel=None):
        self.quality = InputQuality(channel)
        self.key_at = key_at
        self.stop_at = None
        self.stop_reason = None
        self.ready = False
        self.sent_stop = False
        # One buffer, one read cursor. Keep already played samples until delivery is confirmed.
        # Reserve a short lead-in so the browser can attach before the first speech sample.
        self.pcm = bytearray(self.BYTES_PER_SECOND // 12)
        self.offset = 0
        self.detached = False
        self.samples = self.captured_bytes = 0
        self.peak = 0
        self.first_ms = None
        self.started = self.last_read = self.last_write = time.monotonic()

    @property
    def duration_ms(self):
        return round(self.captured_bytes * 1000 / self.BYTES_PER_SECOND)

    @property
    def data(self):
        return memoryview(self.pcm)[self.offset:]

    def consume(self, chunk):
        now = time.monotonic()
        if self.first_ms is not None:
            self.quality.interval(now - self.last_read)
        self.last_read = now
        if self.first_ms is None:
            self.first_ms = round((time.time() - self.key_at) * 1000)
        self.pcm.extend(chunk)
        self.captured_bytes += len(chunk)
        self.samples += len(chunk)
        self.peak = max(self.peak, max(map(abs, array.array('h', chunk))))
        if self.samples >= self.BYTES_PER_SECOND // 25:
            level = self.peak / 32768
            self.quality.observe(level)
            self.peak = self.samples = 0
            return self.quality.meter_level(level)

    def play(self):
        self.ready = True
        self.last_write = time.monotonic()
