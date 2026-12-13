"""Local capture, a temporary PipeWire microphone and the browser-only level meter."""
import array
import math
import os
import subprocess
import time
from collections import deque

from .config import SOFT_LEVEL

try:
    import pulsectl
except (ImportError, OSError):  # pulsectl may exist while the optional libpulse is absent.
    pulsectl = None

class Meter:
    """Peak level of the microphone Chrome records from, via a parallel pw-record stream.

    Audio is only reduced to a peak value per chunk; nothing is stored.
    """

    def __init__(self):
        self.proc = None
        self.source = None
        self.pulse = None
        self.rest = b''

    def refresh(self):
        source = self._chrome_source()
        if source != self.source or (source and self.proc is None):
            self._kill()
            self.source = source
            if source:
                self._start(source)

    def _chrome_source(self):
        if pulsectl is None:
            return None
        try:
            if self.pulse is None:
                self.pulse = pulsectl.Pulse('chatgpt-dictation-meter')
            streams = [s for s in self.pulse.source_output_list()
                       if 'chrome' in s.proplist.get('application.name', '').lower()]
            sources = {s.source for s in streams}
            # Do not end a dictation based on the level of another Chrome microphone.
            return self.pulse.source_info(sources.pop()).name if len(sources) == 1 else None
        except Exception:
            self._close_pulse()
            return None

    def _start(self, source):
        args = ['pw-record', '--rate', '8000', '--channels', '1', '--format', 's16', '--latency', '50ms']
        if source.endswith('.monitor'):
            args += ['--target', source[:-len('.monitor')], '-P', '{ stream.capture.sink=true }']
        else:
            args += ['--target', source]
        try:
            self.proc = subprocess.Popen(args + ['-'], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except FileNotFoundError:
            self.proc = None
        self.rest = b''

    def fileno(self):
        return self.proc.stdout.fileno() if self.proc else None

    def read(self):
        chunk = os.read(self.proc.stdout.fileno(), 8192)
        if not chunk:
            self._kill()
            return None
        data = self.rest + chunk
        even = len(data) // 2 * 2
        self.rest = data[even:]
        samples = array.array('h', data[:even])
        return max(map(abs, samples)) / 32768 if samples else None

    def _kill(self):
        if self.proc:
            self.proc.kill()
            self.proc.wait()
            self.proc.stdout.close()
        self.proc = None

    def _close_pulse(self):
        if self.pulse:
            try:
                self.pulse.close()
            except Exception:
                pass
        self.pulse = None

    def stop(self):
        self._kill()
        self._close_pulse()
        self.source = None


def use_respeaker_left(source):
    """Only the two-channel Flex provides the processed voice output we measured on FL."""
    product = source.proplist.get('device.product.name') or source.description
    return ('reSpeaker Flex XVF3800' in product and '2Ch' in product
            and source.channel_list == ['front-left', 'front-right'])


class InputQuality:
    """Summarize the input before padding and before Chrome's own gain control."""

    def __init__(self, left=False):
        self.left = left
        self.volume = None
        self.muted = False
        self.peak = 0
        self.frames = self.audible = self.strong = 0
        self.hot = deque(maxlen=24)
        self.overloaded = False

    def settings(self, device):
        levels = device.volume.values
        self.volume = round(100 * (levels[0] if self.left else max(levels)))
        self.muted = bool(device.mute)

    def observe(self, level):
        # Approximately 40 ms per observation. A single click is not sustained sound.
        self.peak = max(self.peak, level)
        self.frames += 1
        self.audible += level >= .001
        self.strong += level >= SOFT_LEVEL
        self.hot.append(level >= .999)
        self.overloaded |= sum(self.hot) >= 3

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
        return ''

    def summary(self):
        return {'channel': 'left' if self.left else 'default', 'volumePct': self.volume,
                'peakDbfs': round(20 * math.log10(self.peak), 1) if self.peak else None,
                'issue': self.issue()}


class BufferedMic:
    """A key-down capture and a per-recording PipeWire source for the web page.

    The daemon reads PCM immediately. Only after the page confirms this source does the
    select loop feed it, in order, at PipeWire's pace. No raw audio goes through IPC logs.
    """

    RATE = 48000
    BYTES_PER_SECOND = RATE * 2
    FORMAT = ['--rate', str(RATE), '--channels', '1', '--format', 's16', '--latency', '10ms']

    def __init__(self, source, name, key_at, *, left=False):
        self.name = name
        self.source = source
        self.quality = InputQuality(left)
        self.key_at = key_at
        self.stop_at = None
        self.stop_reason = None
        self.ready = False
        self.sent_stop = False
        self.data = bytearray()
        self.samples = 0
        self.peak = 0
        self.first_ms = None
        self.started = self.last_read = self.last_write = time.monotonic()
        self.capture = self.output = None
        channel = ['--channel-map', 'FL', '-P', '{ stream.dont-remix=true }'] if left else []
        self.capture = subprocess.Popen(
            ['stdbuf', '-o0', 'pw-record', '--target', source, *self.FORMAT, *channel, '-'],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        try:
            # A source, never a speaker. No default-device changes or moving other Chrome streams.
            props = ('{ media.class=Audio/Source node.virtual=true priority.session=1 '
                     f'node.name={name} node.description={name} }}')
            self.output = subprocess.Popen(
                ['pw-cat', '--playback', '--target', '0', '-P', props, *self.FORMAT, '-'],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, bufsize=0,
                pipesize=4096)
            os.set_blocking(self.output.stdin.fileno(), False)
        except OSError:
            self.close()
            raise

    @classmethod
    def open(cls, key_at, *, prefer_left=True):
        if pulsectl is None:
            raise OSError('音频服务不可用')
        try:
            with pulsectl.Pulse('dictate-input') as pulse:
                device = pulse.source_default_get()
                source = device.name
        except pulsectl.PulseError as exc:
            raise OSError('无法读取默认麦克风') from exc
        if not source or source.endswith('.monitor') or source.startswith('Dictate-'):
            raise OSError('请先选择系统默认麦克风')
        left = prefer_left and use_respeaker_left(device)
        mic = cls(source, 'Dictate-' + os.urandom(8).hex(), key_at, left=left)
        mic.quality.settings(device)
        return mic

    def refresh_volume(self):
        # Check the same physical source even if the default changed during this recording.
        try:
            with pulsectl.Pulse('dictate-input-check') as pulse:
                self.quality.settings(pulse.get_source_by_name(self.source))
        except pulsectl.PulseError:
            pass

    def fileno(self):
        return self.capture.stdout.fileno() if self.capture else None

    def writer(self):
        if self.ready and self.data:
            return self.output.stdin.fileno()

    def read(self):
        chunk = os.read(self.fileno(), 65536)
        if not chunk:
            raise OSError('麦克风已断开')
        self.last_read = time.monotonic()
        if self.first_ms is None:
            self.first_ms = round((time.time() - self.key_at) * 1000)
        self.data.extend(chunk)
        self.samples += len(chunk)
        self.peak = max(self.peak, max(map(abs, array.array('h', chunk))))
        if self.samples >= self.BYTES_PER_SECOND // 25:
            level = self.peak / 32768
            self.quality.observe(level)
            self.peak = self.samples = 0
            return level

    def play(self):
        self.ready = True
        self.last_write = time.monotonic()
        # Allow the browser's recorder to attach before the first speech sample arrives.
        self.data[:0] = bytes(self.BYTES_PER_SECOND // 12)

    def write(self):
        count = os.write(self.writer(), self.data[:4096])
        del self.data[:count]
        self.last_write = time.monotonic()

    def finish(self, key_at, reason=None):
        if self.stop_at is not None:
            return
        self.stop_at = key_at
        self.stop_reason = reason
        self.capture.kill()
        self.data.extend(self.capture.communicate()[0])
        self.capture = None
        # Push the last spoken samples past the pipe and device buffers before clicking Finish.
        self.data.extend(bytes(self.BYTES_PER_SECOND // 5))

    def check(self):
        now = time.monotonic()
        if self.capture and now - self.last_read > 3:
            raise OSError('未收到本机麦克风数据')
        if self.output.poll() is not None or (self.writer() is not None and now - self.last_write > 3):
            raise OSError('网页未接收虚拟麦克风的声音')
        if (not self.ready and now - self.started > 95) or len(self.data) > 96 * self.BYTES_PER_SECOND:
            raise OSError('等待网页接入超时')

    def close(self):
        self.data.clear()
        for proc in (self.capture, self.output):
            if proc:
                proc.kill()
                proc.wait()
                (proc.stdout or proc.stdin).close()
        self.capture = self.output = None
