"""Local capture, a temporary PipeWire microphone and the browser-only level meter."""
import array
import math
import json
import re
import shutil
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


def read_flex_routes():
    """Read the output mux once at startup, off the F9 path. Never write to the DSP."""
    tool = shutil.which('xvf_host')
    if not tool:
        return {}
    try:
        result = subprocess.check_output([tool, 'AUDIO_MGR_OP_ALL', '--pid', '0x001c'],
                                         timeout=1, stderr=subprocess.DEVNULL, text=True)
        match = re.search(r'^AUDIO_MGR_OP_ALL:\s*(\[.*\])', result, re.M)
        values = json.loads(match[1]) if match else []
        if len(values) != 12:
            return {}
        # Three (category, source) pairs per output. PK0 is used by the 2-channel firmware.
        routes = {'FL': values[:2], 'FR': values[6:8]}
        if [7, 3] in routes.values():
            # If ASR is disabled category 7 carries a single microphone's AEC residual.
            flag = subprocess.check_output([tool, 'AEC_ASROUTONOFF', '--pid', '0x001c'],
                                           timeout=1, stderr=subprocess.DEVNULL, text=True)
            if not re.search(r'^AEC_ASROUTONOFF:\s*\[1\]', flag, re.M):
                routes = {key: output for key, output in routes.items() if output != [7, 3]}
        return routes
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def flex_channel(source, routes, mode):
    """Choose the DSP's moving beam by role, independent of which USB side carries it."""
    product = source.proplist.get('device.product.name') or source.description
    if ('reSpeaker Flex XVF3800' not in product or '2Ch' not in product
            or source.channel_list != ['front-left', 'front-right'] or mode == 'mix'):
        return None
    # [8,0] and [8,1] mirror [6,3] on the standard Flex firmware.
    enhanced = next((side for side, output in routes.items()
                     if output in ([6, 3], [8, 0], [8, 1])), None)
    asr = next((side for side, output in routes.items() if output == [7, 3]), None)
    return (asr or enhanced) if mode == 'asr' else (enhanced or asr)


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

    def settings(self, device):
        levels = device.volume.values
        self.volume = round(100 * (levels[int(self.channel == 'FR')] if self.channel else max(levels)))
        self.muted = bool(device.mute)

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


class BufferedMic:
    """A key-down capture and a per-recording PipeWire source for the web page.

    The daemon reads PCM immediately. Only after the page confirms this source does the
    select loop feed it, in order, at PipeWire's pace. No raw audio goes through IPC logs.
    """

    RATE = 48000
    BYTES_PER_SECOND = RATE * 2
    MAX_BYTES = 482 * BYTES_PER_SECOND
    FORMAT = ['--rate', str(RATE), '--channels', '1', '--format', 's16', '--latency', '10ms']

    def __init__(self, source, name, key_at, *, channel=None):
        self.name = name
        self.source = source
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
        self.capture = self.output = None
        mapping = ['--channel-map', channel, '-P', '{ stream.dont-remix=true }'] if channel else []
        self.capture = subprocess.Popen(
            ['stdbuf', '-o0', 'pw-record', '--target', source, *self.FORMAT, *mapping, '-'],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        try:
            self.open_output()
        except OSError:
            self.close()
            raise

    def open_output(self):
        # A source, never a speaker. No default-device changes or moving other Chrome streams.
        props = ('{ media.class=Audio/Source node.virtual=true priority.session=1 '
                 f'node.name={self.name} node.description={self.name} }}')
        self.output = subprocess.Popen(
            ['pw-cat', '--playback', '--target', '0', '-P', props, *self.FORMAT, '-'],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, bufsize=0,
            pipesize=4096)
        os.set_blocking(self.output.stdin.fileno(), False)

    @property
    def duration_ms(self):
        return round(self.captured_bytes * 1000 / self.BYTES_PER_SECOND)

    @property
    def data(self):
        return memoryview(self.pcm)[self.offset:]

    def renew_output(self):
        # Only the virtual source changes. Capture and its queued samples stay intact.
        self.detach()
        self.name = 'Dictate-' + os.urandom(8).hex()
        self.open_output()
        self.detached = False

    def replay(self, key_at):
        # Never reopen (or even enumerate) physical inputs for a retry.
        self.renew_output()
        self.offset = 0
        self.ready = self.sent_stop = self.detached = False
        self.key_at = self.stop_at = key_at
        self.started = time.monotonic()
        self.stop_reason = 'replay'

    def detach(self):
        if self.output:
            self.output.kill()
            self.output.wait()
            self.output.stdin.close()
            self.output = None
        self.ready = False
        self.detached = True

    @classmethod
    def open(cls, key_at, *, routes=None, mode='auto'):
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
        channel = flex_channel(device, routes or {}, mode)
        mic = cls(source, 'Dictate-' + os.urandom(8).hex(), key_at, channel=channel)
        mic.quality.asr = bool(channel and routes[channel] == [7, 3])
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
        return self.consume(chunk)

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

    def write(self):
        count = os.write(self.writer(), self.pcm[self.offset:self.offset + 4096])
        self.offset += count
        self.last_write = time.monotonic()

    def finish(self, key_at, reason=None):
        if self.stop_at is not None:
            return
        self.stop_at = key_at
        self.stop_reason = reason
        self.capture.kill()
        tail = self.capture.communicate()[0]
        if tail:
            self.consume(tail)
        self.capture = None
        # Push the last spoken samples past the pipe and device buffers before clicking Finish.
        self.pcm.extend(bytes(self.BYTES_PER_SECOND // 5))

    def check(self):
        now = time.monotonic()
        if self.capture and now - self.last_read > 3:
            raise OSError('未收到本机麦克风数据')
        if not self.sent_stop and self.output and (self.output.poll() is not None or
                            (self.writer() is not None and now - self.last_write > 3)):
            raise BrokenPipeError('网页未接收虚拟麦克风的声音')
        if len(self.pcm) > self.MAX_BYTES:
            raise OSError('录音超过 8 分钟上限')

    def close(self):
        self.pcm.clear()
        self.detach()
        if self.capture:
            self.capture.kill()
            self.capture.wait()
            self.capture.stdout.close()
            self.capture = None
