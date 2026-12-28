"""Linux desktop process, X11 event dispatch and Unix socket transport."""
from concurrent.futures import ThreadPoolExecutor
import fcntl
import hashlib
import json
import os
import select
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

from Xlib import X, XK, display
from Xlib.ext import xtest

from ...config import ACTIVE_PHASES, MAX_TEXT
from ...core.controller import Controller
from ...core.session import Job
from ...devices.respeaker import read_flex_routes
from ...ipc.protocol import Lines
from .paths import CACHE, CHROME_COMMAND, CHROME_PROFILE, CONFIG, SOCKET_PATH
from .clipboard import get_clipboard, set_clipboard
from .panel import Panel
from .desktop import DesktopEditor
from .audio import BufferedMic, Meter
from .hotkeys import KEYS, LOCK_MASKS, same_target

SOUNDS = {'start': 'message-new-instant', 'done': 'complete', 'warning': 'dialog-warning', 'error': 'dialog-error'}


def chrome_running():
    """True if a Chrome browser process (not a helper) for our profile exists."""
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit():
            continue
        try:
            if (proc / 'comm').read_text().strip() != 'chrome':
                continue
            args = (proc / 'cmdline').read_bytes().split(b'\0')
        except OSError:
            continue
        if any(a.startswith(b'--type=') for a in args):
            continue
        dirs = [a.split(b'=', 1)[1].decode(errors='replace') for a in args if a.startswith(b'--user-data-dir=')]
        if CHROME_PROFILE:
            if CHROME_PROFILE in dirs:
                return True
        elif not dirs:
            return True
    return False


class Daemon(Controller):
    f8_held = False
    retry_on_release = None
    f9_held = False
    candidate = None
    flex_routes = None

    def __init__(self):
        super().__init__(CONFIG, CACHE, Panel(), Meter())
        self.flex_routes = read_flex_routes()
        self.status['flexRoutes'] = self.flex_routes
        self.players = []
        self.bridge = None
        self.bridge_lines = Lines()
        self.restore = None          # (deadline, our_text, previous)
        self.d = display.Display()
        self.root = self.d.screen().root
        self.active_atom = self.d.intern_atom('_NET_ACTIVE_WINDOW')
        self.codes = {self.d.keysym_to_keycode(XK.string_to_keysym(name)): action for name, action in KEYS.items()}
        self.cancel_code = next(code for code, action in self.codes.items() if action == 'cancel')
        self.f9_held = False
        self.f9_released = None
        self.grab_retry = None       # monotonic time of the next attempt while F9/F8 are taken

    def open_mic(self, key_at):
        return BufferedMic.open(key_at, routes=self.flex_routes, mode=self.settings.get('respeakerMode', 'auto'))

    def capture_editor(self, target):
        return DesktopEditor.capture(self.d, target)

    @property
    def keys_held(self):
        return self.f9_held or self.f8_held

    def set_cancel_key(self, enabled):
        if enabled:
            self.grab(self.cancel_code)
        else:
            self.f8_held = False
            self.retry_on_release = None
            self.root.ungrab_key(self.cancel_code, X.AnyModifier)
            self.d.sync()

    def copy_text(self, text):
        try:
            set_clipboard(text)
        except subprocess.SubprocessError as exc:
            raise OSError('复制失败，请检查系统剪贴板。') from exc
        self.restore = None

    def chrome_running(self):
        return chrome_running()

    def launch_chrome(self):
        subprocess.Popen(CHROME_COMMAND, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)

    def sound(self, name):
        if self.settings['sounds']:
            try:
                self.players.append(subprocess.Popen(['canberra-gtk-play', '-i', SOUNDS[name]],
                                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
            except FileNotFoundError:
                pass

    # ---- X11 keys and paste ------------------------------------------------------------------
    def grab(self, code):
        errors = []
        for mask in LOCK_MASKS:
            self.root.grab_key(code, mask, False, X.GrabModeAsync, X.GrabModeAsync,
                               onerror=lambda error, request: errors.append(str(error)))
        self.d.sync()
        return not errors

    def focus(self):
        prop = self.root.get_full_property(self.active_atom, X.AnyPropertyType)
        window = int(prop.value[0]) if prop is not None and len(prop.value) else 0
        child = self.d.get_input_focus().focus
        return {'window': window, 'focus': int(child.id) if hasattr(child, 'id') else int(child)}

    same_target = staticmethod(same_target)

    def key_down(self, code):
        keymap = self.d.query_keymap()
        return bool(keymap[code // 8] & (1 << (code % 8)))

    def on_x_events(self):
        while self.d.pending_events():
            event = self.d.next_event()
            if event.type not in (X.KeyPress, X.KeyRelease) or event.detail not in self.codes:
                continue
            if event.detail == self.cancel_code:
                # Decide the intent on press. Only a pre-existing retry waits for release.
                if event.type == X.KeyPress and not self.f8_held:
                    self.f8_held = True
                    if self.current.pending_insert and self.current.phase not in ACTIVE_PHASES and not self.current.live:
                        self.retry_on_release = (self.current.pending_insert, self.focus())
                    else:
                        self.on_key('cancel')
                elif event.type == X.KeyRelease and not self.key_down(event.detail):
                    self.f8_held = False
                    retry, self.retry_on_release = self.retry_on_release, None
                    if retry and self.current.pending_insert is retry[0] and self.current.phase not in ACTIVE_PHASES:
                        self.retry_pending_insert(retry[1])
                continue
            # X11 auto-repeat synthesizes a release and press with the same timestamp.
            if event.type == X.KeyRelease:
                self.f9_held = False
                self.f9_released = event.time
                continue
            if not self.f9_held and event.time != self.f9_released:
                self.on_key('toggle')
            self.f9_held = True
        for job in self.jobs():
            self.flush_insert(job)

    def paste(self, text, target):
        if self.sleeping or self.closing:
            raise ValueError('听写已关闭，本次转写不会插入。')
        if not isinstance(text, str) or not text or len(text.encode()) > MAX_TEXT:
            raise ValueError('转写文字为空或过长。')
        if not self.same_target(self.focus(), target):
            raise ValueError('输入窗口或焦点已改变，右键悬浮窗可复制这次的文字。')
        # Plain UTF-8 text only; rich clipboard formats cannot be losslessly restored.
        previous = get_clipboard()
        if not self.same_target(self.focus(), target):
            raise ValueError('输入焦点已改变，右键悬浮窗可复制这次的文字。')
        set_clipboard(text)
        # Consecutive pastes share one restore. Do this even if focus moves during xclip.
        if self.restore and previous == self.restore[1]:
            previous = self.restore[2]
        self.restore = (time.monotonic() + 1.5, text.encode(), previous)
        if not self.same_target(self.focus(), target):
            raise ValueError('输入焦点已改变，未粘贴。请选中目标输入框后按 F8。')
        # Never generate Return: chat text is inserted, never sent.
        keys = [self.d.keysym_to_keycode(XK.string_to_keysym(k)) for k in ['Control_L', 'v']]
        for k in keys:
            xtest.fake_input(self.d, X.KeyPress, k)
        for k in reversed(keys):
            xtest.fake_input(self.d, X.KeyRelease, k)
        self.d.sync()
        self.record(lastInsertLength=len(text), lastInsertSHA256=hashlib.sha256(text.encode()).hexdigest(),
                    lastInsertTarget=target, lastInsertAt=time.time())

    def restore_clipboard(self):
        if not self.restore or time.monotonic() < self.restore[0]:
            return
        _, ours, previous = self.restore
        self.restore = None
        if previous is not None and get_clipboard() == ours:
            try:
                subprocess.run(['xclip', '-selection', 'clipboard', '-in'], input=previous,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2, check=True)
            except (subprocess.SubprocessError, OSError):
                pass

    # ---- Chrome connection -------------------------------------------------------------------
    def accept_bridge(self, server):
        # A connection probe or an unfinished handshake must not evict the active host.
        if self.candidate:
            self.candidate.close()
        self.candidate, _ = server.accept()
        self.candidate.setblocking(False)
        self.candidate_lines = Lines()

    def read_candidate(self):
        try:
            chunk = self.candidate.recv(65536)
        except BlockingIOError:
            return
        except OSError:
            chunk = b''
        messages = self.candidate_lines.feed(chunk)
        if chunk and not messages and len(self.candidate_lines.buffer) < 65536:
            return
        conn, self.candidate = self.candidate, None
        if not messages or messages[0].get('type') != 'mode':
            conn.close()
            return
        if self.bridge:
            self.drop_bridge()
        self.bridge, self.bridge_lines = conn, self.candidate_lines
        self.record(connected=True)
        self.send_bridge({'type': 'hello'})
        for message in messages:
            if self.bridge is conn:
                self.on_bridge(message)

    def drop_bridge(self):
        if self.bridge:
            self.bridge.close()
        self.bridge = None
        self.on_disconnected()

    def send_bridge(self, message):
        if not self.bridge:
            return
        data = (json.dumps(message, ensure_ascii=False) + '\n').encode()
        try:
            self.bridge.settimeout(1)
            self.bridge.sendall(data)
            self.bridge.setblocking(False)
        except OSError:
            self.drop_bridge()

    # ---- main loop -------------------------------------------------------------------------------
    def timeout(self):
        deadlines = self.deadlines()
        if self.restore:
            deadlines.append(self.restore[0])
        if self.players:
            self.players = [p for p in self.players if p.poll() is None]
            if self.players:
                deadlines.append(time.monotonic() + .5)
        if self.grab_retry is not None:
            deadlines.append(self.grab_retry)
        return max(0, min(deadlines) - time.monotonic()) if deadlines else None

    def grab_keys(self):
        ok = all(self.grab(code) for code in self.codes if not (code == self.cancel_code and self.sleeping))
        if ok:
            if self.grab_retry is not None:
                self.record(error=None)
                self.show('idle')
            self.grab_retry = None
        else:
            # Another program (or a previous instance shutting down) holds the keys: retry.
            if self.grab_retry is None:
                self.record(error='F9/F8 已被其他全局快捷键占用。')
                self.show('error', 'F9/F8 已被其他程序占用，正在重试。')
            self.grab_retry = time.monotonic() + 5

    def run(self, server):
        self.writer_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='editor')
        self.grab_keys()
        self.record()
        if not self.sleeping and self.grab_retry is None:
            self.show('idle')
        x_fd = self.d.fileno()
        while True:
            self.on_x_events()  # Xlib may already hold events read during other requests.
            sources = {server.fileno(): 'server', x_fd: 'x'}
            for name, fd in [('bridge', self.bridge.fileno() if self.bridge else None),
                             ('panel', self.panel.fileno()), ('meter', self.meter.fileno())]:
                if fd is not None:
                    sources[fd] = name
            writers = []
            for job in self.jobs():
                if job.editor and job.editor.fileno() is not None:
                    sources[job.editor.fileno()] = job
                if job.live:
                    writer = job.live.writer()
                    if writer is not None:
                        writers.append(writer)
                    if job.live.fileno() is not None:
                        sources[job.live.fileno()] = 'capture'
            if self.candidate:
                sources[self.candidate.fileno()] = 'candidate'
            panel_writer = self.panel.writer()
            if panel_writer is not None:
                writers.append(panel_writer)
            ready, writable, _ = select.select(list(sources), writers, [], self.timeout())
            if x_fd in ready:
                self.on_x_events()
            for job in self.jobs():
                mic = job.live
                if mic:
                    self.pump_mic(mic.fileno() in ready, mic.writer() in writable, job)
            if panel_writer in writable:
                self.panel.flush()
            for fd in ready:
                kind = sources[fd]
                if kind == 'server':
                    self.accept_bridge(server)
                elif kind == 'candidate' and self.candidate and self.candidate.fileno() == fd:
                    self.read_candidate()
                elif kind == 'bridge' and self.bridge and self.bridge.fileno() == fd:
                    try:
                        chunk = self.bridge.recv(65536)
                    except BlockingIOError:
                        continue
                    except OSError:
                        chunk = b''
                    if not chunk:
                        self.drop_bridge()
                        continue
                    for message in self.bridge_lines.feed(chunk):
                        self.on_bridge(message)
                elif isinstance(kind, Job) and kind.editor and kind.editor.fileno() == fd:
                    kind.editor.read_ready()
                    if kind is self.current:
                        self.record(desktopBound=kind.editor.ready)
                        if kind.phase == 'recording' and not kind.stopped:
                            self.show('recording', detail=kind.editor.hint())
                elif kind == 'panel' and self.panel.fileno() == fd:
                    for message in self.panel.read():
                        self.on_panel(message)
                elif kind == 'meter' and self.meter.fileno() == fd:
                    self.on_level(self.meter.read())
            self.tick()
            self.restore_clipboard()
            if self.grab_retry is not None and time.monotonic() >= self.grab_retry:
                self.grab_keys()

    def shutdown(self):
        self.release_editor()
        self.close_mic()
        self.stop_background()
        self.forget_audio(all_clips=True)
        if self.writer_pool:
            self.writer_pool.shutdown(wait=True)
        for player in self.players:
            if player.poll() is None:
                player.kill()
            player.wait()
        if self.candidate:
            self.candidate.close()
        for code in self.codes:
            for mask in LOCK_MASKS:
                self.root.ungrab_key(code, mask)
        self.d.sync()
        self.d.close()
        self.meter.stop()
        self.panel.close()
        self.record(connected=False, running=False)


def listen():
    # main holds the instance lock while clearing a stale socket and serving clients.
    SOCKET_PATH.unlink(missing_ok=True)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old = os.umask(0o177)
    try:
        server.bind(str(SOCKET_PATH))
    finally:
        os.umask(old)
    server.listen(2)
    server.setblocking(False)
    return server


def main():
    with SOCKET_PATH.with_suffix('.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('chatgpt-dictation daemon already running', file=sys.stderr)
            return
        serve()


def serve():
    server = listen()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    daemon = Daemon()
    (CACHE / 'daemon.pid').write_text(str(os.getpid()))
    try:
        daemon.run(server)
    finally:
        daemon.shutdown()
        server.close()
        SOCKET_PATH.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
