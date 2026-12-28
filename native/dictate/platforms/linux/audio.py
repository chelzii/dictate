"""Local capture, a temporary PipeWire microphone and the browser-only level meter."""
import array
import os
import subprocess
import time

from ..interfaces import Microphone
from ...devices.respeaker import flex_channel, is_asr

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


class BufferedMic(Microphone):
    """A key-down capture and a per-recording PipeWire source for the web page.

    The daemon reads PCM immediately. Only after the page confirms this source does the
    select loop feed it, in order, at PipeWire's pace. No raw audio goes through IPC logs.
    """

    FORMAT = ['--rate', str(Microphone.RATE), '--channels', '1', '--format', 's16', '--latency', '10ms']

    def __init__(self, source, name, key_at, *, channel=None):
        super().__init__(key_at, channel)
        self.name = name
        self.source = source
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

    def renew_output(self):
        # Only the virtual source changes. Capture and its queued samples stay intact.
        self.detach()
        self.name = 'Dictate-' + os.urandom(8).hex()
        self.open_output()
        self.detached = False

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
        mic.quality.asr = is_asr(routes, channel)
        mic.update_volume(device)
        return mic

    def update_volume(self, device):
        levels = device.volume.values
        channel = self.quality.channel
        self.quality.settings(levels[int(channel == 'FR')] if channel else max(levels), device.mute)

    def refresh_volume(self):
        # Check the same physical source even if the default changed during this recording.
        try:
            with pulsectl.Pulse('dictate-input-check') as pulse:
                self.update_volume(pulse.get_source_by_name(self.source))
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
