#!/usr/bin/env python3
"""Per-user dictation daemon for the X11 desktop session.

Owns the global F9/F8 keys, the floating status panel, the microphone level meter and
desktop paste. It runs independently of Chrome (started at login); the extension reaches
it through bridge.py, Chrome's native-messaging host, over a Unix socket. When F9 is
pressed and no extension is connected, the daemon starts Chrome in the background and
replays the key once the extension connects.
"""
import collections
from dataclasses import dataclass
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

from .config import (ACTIVE_PHASES, CACHE, CHROME_COMMAND, CHROME_PROFILE, CHROME_LAUNCH_TIMEOUT_S,
                     CONFIG, DEBUG, DEFAULT_SETTINGS, EXTENSION_CONNECT_TIMEOUT_S, HISTORY_SIZE,
                     HISTORY_TAGS,
                     LIMIT_WARNING_S, MAX_TEXT, PAUSE_STOP_S, SILENCE_WARNING_S, SOCKET_PATH,
                     SOFT_LEVEL, SOUNDS, VOICE_LEVEL)
from .clipboard import get_clipboard, set_clipboard
from .protocol import Lines
from .panel import Panel
from .desktop import DesktopEditor
from .audio import BufferedMic, Meter, read_flex_routes
from .hotkeys import KEYS, LOCK_MASKS, same_target

def debug(*parts):
    if DEBUG:
        with (CACHE / 'daemon-debug.log').open('a') as f:
            f.write(f'{time.time():.3f} ' + ' '.join(str(p) for p in parts) + '\n')


def write_json(path, data, mode=0o600):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False))
    tmp.chmod(mode)
    tmp.replace(path)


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


MAX_ACTIVE = 5
MAX_AUDIO_COUNT = 10
MAX_AUDIO_BYTES = MAX_ACTIVE * BufferedMic.MAX_BYTES
MAX_PENDING_TEXT = 20


@dataclass
class Job:
    session_id: str | None = None
    phase: str = 'idle'
    live: BufferedMic | None = None
    saved_audio: BufferedMic | None = None
    editor: DesktopEditor | None = None
    pending: dict | None = None
    pending_insert: str | None = None
    deferred: tuple | None = None
    retry_id: str | None = None
    detached_error: dict | None = None
    preview: str | None = None
    mic_failure: str | None = None
    cancelled: bool = False
    committing: bool = False
    delivered: bool = False
    queued: bool = False
    waiting: bool = False
    editor_hint: str | None = None
    copy_only: bool | None = None
    backlog_ms: int = 0
    reconnected: bool = False
    started: float = 0

    @property
    def active(self):
        return self.phase in ACTIVE_PHASES and not self.cancelled

    @property
    def stage(self):
        if self.committing:
            return '回填中'
        if self.waiting:
            return '等待网络'
        if self.queued:
            return '排队中'
        return '转写中' if self.phase == 'transcribing' else '传送中'

    @property
    def can_keep(self):
        return self.waiting and self.stopped and not self.committing and bool(self.saved_audio or self.live)

    @property
    def stopped(self):
        return self.phase == 'transcribing' or (self.live is not None and self.live.stop_at is not None)


class Daemon:
    flex_routes = None
    supports_mic = False
    parallel = False
    f8_held = False
    retry_on_release = None
    f9_held = False
    candidate = None

    def __init__(self):
        CACHE.mkdir(mode=0o700, parents=True, exist_ok=True)
        CONFIG.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.settings_path = CONFIG / 'settings.json'
        try:
            self.settings = {**DEFAULT_SETTINGS, **json.loads(self.settings_path.read_text())}
        except (OSError, ValueError):
            self.settings = dict(DEFAULT_SETTINGS)
        self.flex_routes = read_flex_routes()
        self.status = {'pid': os.getpid(), 'flexRoutes': self.flex_routes, 'connected': False, 'phase': 'idle', 'keys': {'toggle': 'F9', 'cancel': 'F8'},
                       'sleeping': self.settings['sleeping']}
        self.init_jobs()
        self.closing = False
        self.bridge = None
        self.bridge_lines = Lines()
        self.extension_ready = False
        self.serial = 0
        self.restore = None          # (deadline, our_text, previous)
        self.clips = {}  # id -> original PCM owner and its menu metadata
        self.history = collections.deque(maxlen=HISTORY_SIZE)
        self.recording = None        # per-recording meter/limit bookkeeping
        self.meter = Meter()
        self.panel = Panel()
        self.panel.on_spawn = lambda: self.push_menu(force=True)
        self.d = display.Display()
        self.root = self.d.screen().root
        self.active_atom = self.d.intern_atom('_NET_ACTIVE_WINDOW')
        self.codes = {self.d.keysym_to_keycode(XK.string_to_keysym(name)): action for name, action in KEYS.items()}
        self.cancel_code = next(code for code, action in self.codes.items() if action == 'cancel')
        self.f9_held = False
        self.f9_released = None
        self.timings = CACHE / 'timings.jsonl'
        self.grab_retry = None       # monotonic time of the next attempt while F9/F8 are taken

    # ---- state -------------------------------------------------------------------------------
    @property
    def sleeping(self):
        return self.settings['sleeping']

    def save_settings(self):
        write_json(self.settings_path, self.settings)

    def init_jobs(self):
        self.current = Job()
        self.background = {}
        self.last_menu = None
        self.pending_text = {}
        self.players = []
        self.writes = {}
        self.writer_pool = None

    def jobs(self):
        return (*self.background.values(), self.current)

    def job_for(self, message):
        key = message.get('sessionId')
        if not key or key == self.current.session_id:
            return self.current
        return self.background.get(key)

    def new_buffers(self):
        # Replays borrow a saved clip. Only new recordings need capacity reserved.
        for job in self.jobs():
            mic = job.live or job.saved_audio
            if mic and self.clip_id(mic) is None:
                yield mic

    def capacity_block(self, replay=False):
        active = sum(job.active for job in self.jobs())
        if active >= MAX_ACTIVE:
            return '任务已满，稍后再试'
        if len(self.pending_text) + active >= MAX_PENDING_TEXT:
            return '请先在右键菜单处理待插入文字'
        if not replay and self.settings.get('instantMic'):
            buffers = list(self.new_buffers())
            used = sum(len(m.pcm) for m, _ in self.clips.values())
            used += sum(BufferedMic.MAX_BYTES if m.stop_at is None else len(m.pcm) for m in buffers)
            if len(self.clips) + len(buffers) >= MAX_AUDIO_COUNT or used + BufferedMic.MAX_BYTES > MAX_AUDIO_BYTES:
                return '请先在右键菜单重试或删除录音'
        return ''

    def reject_start(self, reason, replay):
        self.event('blocked', None, reason=reason, active=sum(j.active for j in self.jobs()), count=len(self.clips))
        notice = ('本次未重试，' if replay else '本次未录音，') + reason
        self.show('transcribing' if self.background or self.current.active else 'error',
                  notice, detail=notice, blocked=True)

    def busy_clip(self, mic):
        return any(j.live is mic or j.saved_audio is mic for j in self.jobs())

    def stop_background(self):
        for job in self.background.values():
            self.release_editor(job)
            self.close_mic(job)
            self.forget_audio(job)
        self.background.clear()

    def record(self, **values):
        self.status.update(values, backgroundCount=len(self.background), pendingAudio=bool(self.clips),
                           pendingAudioCount=len(self.clips), pendingTextCount=len(self.pending_text))
        write_json(CACHE / 'desktop-status.json', self.status)

    def show(self, phase, status='', **extra):
        if self.sleeping:
            return
        if self.background and phase in ('done','copied','idle','cancelled'):
            phase = 'transcribing'
            extra['detail'] = '可按 F9 开始下一段'
        self.panel.send({'phase': phase, 'status': status, 'background': len(self.background),
                         'canStart': self.parallel and self.settings.get('instantMic',False),
                         **{k: v for k, v in extra.items() if v is not None}})

    @property
    def current_retry(self):
        return self.current.retry_id is not None

    def menu_history(self):
        for job in reversed(self.jobs()):
            if job.preview and job.active and not job.delivered:
                yield dict(id='preview-' + job.session_id, tag='candidate', text=job.preview,
                           at=time.strftime('%H:%M:%S', time.localtime(job.started)))
        yield from reversed(self.pending_text.values())
        for item in self.history:
            if item.get('id') not in self.pending_text:
                yield item

    def push_menu(self, *, force=False):
        if self.panel.alive():
            # The menu only displays the first 22 characters. Copy still uses the full text by id.
            tasks = [dict(id=j.session_id, at=time.strftime('%H:%M:%S', time.localtime(j.started)),
                          stage=j.stage, cancellable=not j.committing, keep=j.can_keep)
                     for j in self.jobs() if j.active and j.stopped and j.session_id]
            items = [{**item, 'text': ' '.join(item['text'].split())[:23]} for item in self.menu_history()]
            clips = [dict(info, id=key, busy=self.busy_clip(mic))
                     for key, (mic, info) in reversed(self.clips.items())]
            limit = self.capacity_block()
            menu = dict(type='menu', history=items, tasks=tasks, background=len(self.background),
                        settings=self.settings.copy(), clips=clips, full=bool(limit), limitReason=limit,
                        pendingTextCount=len(self.pending_text), nearLimit=len(self.clips) >= MAX_AUDIO_COUNT - 2
                        or len(self.pending_text) >= MAX_PENDING_TEXT - 2)
            if force or menu != self.last_menu:
                self.last_menu = menu
                self.panel.send(menu)

    def remember(self, text, tag=None, *, job=None):
        # A late cancelled result can shift the menu while it is open.
        source = job or self.current
        item = {'id': time.monotonic_ns(), 'text': text, 'session': source.session_id, 'tag': tag,
                'at': time.strftime('%m-%d %H:%M:%S', time.localtime(source.started or time.time()))}
        self.history.appendleft(item)
        if tag == 'pending':
            self.pending_text[item['id']] = item
        self.push_menu()

    def mark_pending(self, text, pending, job=None):
        for entry in self.menu_history():
            if (entry.get('session') == (job or self.current).session_id and entry['text'] == text
                    and entry.get('tag') in (None, 'pending')):
                if pending != (entry.get('tag') == 'pending'):
                    entry['tag'] = 'pending' if pending else None
                    if pending:
                        self.pending_text[entry['id']] = entry
                    else:
                        self.pending_text.pop(entry['id'], None)
                    self.push_menu()
                break

    def update_setting(self, key, value):
        if key in DEFAULT_SETTINGS and key != 'sleeping':
            if key == 'respeakerMode':
                if value not in ('auto', 'asr', 'mix'):
                    return
                self.settings[key] = value
            elif key == 'theme':
                # The panel resolves theme ids; an unknown one falls back to the default theme.
                if not isinstance(value, str):
                    return
                self.settings[key] = value
            elif key == 'themeOptions':
                if not (isinstance(value, dict) and all(isinstance(v, dict) for v in value.values())):
                    return
                self.settings[key] = value
            else:
                self.settings[key] = bool(value)
            self.save_settings()
            self.push_menu()

    def sound(self, name):
        if self.settings['sounds']:
            try:
                self.players.append(subprocess.Popen(['canberra-gtk-play', '-i', SOUNDS[name]],
                                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
            except FileNotFoundError:
                pass

    def set_sleep(self, value):
        self.closing = False
        self.settings['sleeping'] = value
        self.save_settings()
        if value:
            self.release_editor()
            self.current.deferred = self.retry_on_release = None
            self.f8_held = False
            self.close_mic()
            self.stop_background()
            self.forget_audio(all_clips=True)
            self.history = collections.deque((entry for entry in self.history if entry.get('tag') != 'pending'),
                                             maxlen=HISTORY_SIZE)
            self.pending_text.clear()
            self.current.pending_insert = None
            self.current.pending = None
            self.current.phase = 'sleeping'
            self.root.ungrab_key(self.cancel_code, X.AnyModifier)
            self.d.sync()
            self.stop_recording()
            self.panel.close()
            self.record(phase='sleeping', sleeping=True, pending=None, pendingInsert=False, status='听写已关闭，按 F9 重新打开。')
        else:
            self.grab(self.cancel_code)
            self.record(sleeping=False)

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

    def release_editor(self, job=None):
        job = job or self.current
        if job.editor:
            job.editor.close()
            job.editor = None

    def on_key(self, action, key_at=None, clip_id=None):
        key_at = key_at or time.time()
        old = self.current
        if action in ('toggle', 'retry-audio') and not self.closing:
            if action == 'retry-audio' and (clip_id not in self.clips or self.busy_clip(self.clips[clip_id][0])):
                return
            if (old.active and old.stopped and (self.parallel or not self.extension_ready)
                    and self.settings.get('instantMic')):
                if reason := self.capacity_block(action == 'retry-audio'):
                    return self.reject_start(reason, action == 'retry-audio')
                self.stop_recording()
                self.background[old.session_id] = old
                self.current = Job()
                self.push_menu()
        if action == 'cancel' and old.committing:
            return
        if action == 'cancel' and old.can_keep:
            self.cancel_job(old)
            return
        if action == 'cancel' and not old.active and not old.pending_insert and not old.retry_id and self.background:
            self.cancel_job(next(reversed(self.background.values())))
            return
        replay = action == 'retry-audio' or (action == 'cancel' and self.current_retry and self.current.phase == 'error')
        if replay:
            clip_id = clip_id or self.current.retry_id
            if clip_id not in self.clips or self.current.live or self.closing or self.sleeping or self.current.phase in ACTIVE_PHASES:
                return
            if reason := self.capacity_block(replay=True):
                return self.reject_start(reason, True)
            if not self.replay_audio(key_at, clip_id):
                self.current.phase, self.current.retry_id = 'error', clip_id
                self.record(phase=self.current.phase, status='无法创建临时音频设备。')
                self.show('error', '无法创建临时音频设备。', retryAudio=True, audioId=clip_id)
                return
        start = replay or action == 'toggle' and not self.current.live and (self.current.phase not in ACTIVE_PHASES or self.current.cancelled)
        if start and not self.closing:
            if not replay and (reason := self.capacity_block()):
                return self.reject_start(reason, False)
            self.current.retry_id = None
            self.forget_audio()
        if (start and not replay and not self.closing and self.settings.get('instantMic')
                and (not self.extension_ready or self.supports_mic)):
            try:
                self.current.live = BufferedMic.open(key_at, routes=self.flex_routes, mode=self.settings.get('respeakerMode', 'auto'))
            except OSError:
                self.current.live = None
                if self.background:
                    self.show('error', '本机麦克风不可用，本次未录音。')
                    return
        target = self.focus()
        self.record(lastKey='F9' if action == 'toggle' else 'F8', lastKeyAt=key_at, lastKeyTarget=target)
        if self.closing:
            return
        if replay:
            action = 'toggle'
        if self.sleeping:
            if action == 'cancel':
                return
            self.set_sleep(False)
        if action == 'cancel':
            self.release_editor()
            if self.current.live or self.current.phase in ACTIVE_PHASES or self.current.deferred:
                self.current.cancelled = True
            detached = self.current.live and self.current.live.detached
            self.forget_audio()
            self.close_mic()
            self.flush_insert()
            if detached:
                self.on_status({'phase': 'cancelled', 'status': '听写已取消。'})
                return
        elif self.current.live and not start:
            self.finish_mic(key_at)
            return
        elif not start and self.current.phase != 'recording':
            return
        if action == 'cancel' and self.current.pending:
            self.current.pending = None
            self.current.phase = 'cancelled'
            self.record(pending=None, phase=self.current.phase, status='已取消启动。')
            self.show('cancelled', '已取消启动。')
            return
        if action == 'cancel' and self.current.pending_insert is not None and self.current.phase not in ACTIVE_PHASES:
            self.retry_pending_insert(target)
            return
        fields = {'target': target, 'keyAt': int(key_at * 1000)}
        if start:
            self.release_editor()
            mic = self.current.live
            self.current = Job(session_id=mic.name if mic else os.urandom(12).hex(),
                               phase='starting', started=key_at, live=mic,
                               backlog_ms=self.current.backlog_ms if replay else 0,
                               copy_only=self.settings.get('copyOnly', False))
            if not self.current.copy_only:
                self.current.editor = DesktopEditor.capture(self.d, target)
                if self.current.editor:
                    fields['target'] = dict(target, nativeEditor=True)
            if replay:
                self.clip_event('retry', clip_id, self.current.session_id)
            self.record(desktopBound=None, firstAudioMs=self.current.live.first_ms if replay else None, bufferedMic=bool(self.current.live),
                        pendingInsert=False, phase=self.current.phase,
                        inputAudio=self.current.live.quality.summary() if self.current.live else None,
                        status=('正在重试上一段录音…' if replay else
                                '正在打开本机麦克风…' if self.current.live else '请等网页录音提示再讲话。'))
            if self.current.live:
                fields['mic'] = self.current.live.name
                self.show('starting', detail='正在重试上一段录音…' if replay else '正在打开本机麦克风…')
        if not self.extension_ready:
            if action == 'toggle':
                self.connect_chrome({'action': 'toggle', **fields})
            return
        if start and not self.current.live:
            self.show('starting', detail='使用网页麦克风，请等录音提示再讲话。')
        elif action == 'toggle' and self.current.phase == 'recording':
            self.show('transcribing', 'F8 可以取消等待。')
        self.command(action, **fields)

    def cancel_job(self, job):
        if not job.active or job.committing:
            return
        if job.can_keep:
            # Stop the page's wait, but let the normal recovery path take the PCM.
            self.on_status({'phase': 'error', 'status': '已停止等待网络。'}, job)
            self.command('cancel', job=job)
            return
        if job is self.current:
            self.on_key('cancel')
            return
        job.cancelled = True
        if not job.pending and self.extension_ready:
            self.command('cancel', job=job)
        self.on_status({'phase':'cancelled'}, job)

    def command(self, action, *, job=None, **fields):
        job = job or self.current
        debug('command', action, fields.get('keyAt'))
        self.serial += 1
        if action == 'toggle' and job.copy_only:
            fields['copyOnly'] = True
        if fields.get('finishMic'):
            fields.update(firstAudioMs=job.live.first_ms, backlogMs=job.backlog_ms,
                          audioDurationMs=round(len(job.live.pcm) * 1000 / BufferedMic.BYTES_PER_SECOND),
                          inputAudio=job.live.quality.summary())
        if action in ('toggle', 'cancel', 'reconnect-mic') and job.session_id:
            fields['sessionId'] = job.session_id
        self.send_bridge({'type': 'desktop-command', 'action': action, 'requestId': str(self.serial), **fields})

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

    def retry_pending_insert(self, target):
        """Paste the retained transcript at the current focus; F8 consumes it on success."""
        text = self.current.pending_insert
        if text is None:
            return False
        try:
            copied = self.settings.get('copyOnly', False)
            if copied:
                set_clipboard(text)
                self.restore = None
            else:
                self.paste(text, target)
        except Exception as error:
            message = str(error)
            self.current.phase = 'error'
            self.event('insert-retry-failed', self.current.session_id)
            self.record(phase='error', status=message, pendingInsert=True)
            self.show('error', message, retryInsert=True, fix='copy')
            self.send_bridge({'type': 'retry-insert-result', 'ok': False, 'error': message})
            return True
        self.event('insert-copied' if copied else 'paste-requested', self.current.session_id)
        self.mark_pending(text, False)
        self.current.pending_insert = None
        self.current.phase = 'copied' if copied else 'done'
        status = '已复制到剪贴板。' if copied else '已请求粘贴，请核对输入框。'
        self.record(phase=self.current.phase, status=status, pendingInsert=False)
        self.show(self.current.phase, status)
        self.send_bridge({'type': 'retry-insert-result', 'ok': True, 'status': status,
                          **({'copied': True} if copied else {})})
        return True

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
    def connect_chrome(self, command):
        if chrome_running():
            detail, timeout = '正在连接 Chrome 扩展…', EXTENSION_CONNECT_TIMEOUT_S
        else:
            detail, timeout = '正在启动 Chrome…', CHROME_LAUNCH_TIMEOUT_S
            try:
                subprocess.Popen(CHROME_COMMAND, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
            except OSError as e:
                self.on_status({'phase': 'error', 'ok': False, 'status': f'无法启动 Chrome：{e}'})
                return
        # The active browser tab may change before the extension reconnects.
        # A delayed command may use a previously bound desktop editor only.
        if command.get('target') and not command['target'].get('nativeEditor'):
            command['target'] = dict(command['target'], lateBind=True)
        self.current.pending = {**command, 'deadline': time.monotonic() + timeout, 'launchedAt': time.time()}
        self.record(pending=command['action'])
        self.show('starting', detail, detail=detail)

    def flush_pending(self, job=None):
        job = job or self.current
        pending, job.pending = job.pending, None
        self.record(pending=None)
        if not pending:
            return
        action = pending.pop('action')
        pending.pop('deadline')
        pending.pop('launchedAt')
        if action == 'toggle' and job is self.current:
            self.show('starting', '正在准备后台 ChatGPT 听写页。')
        self.command(action, job=job, **pending)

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
        self.bridge, self.extension_ready = None, False
        self.record(connected=False)
        for job in self.jobs():
            job.deferred = None
            if job.active:
                self.on_status({'phase':'error','status':'Chrome 连接中断，请检查听写页。'}, job)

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

    def on_bridge(self, message):
        kind = message.get('type')
        debug('from-extension', kind, message.get('phase', ''), message.get('action', ''))
        job = self.job_for(message)
        if kind in ('status', 'progress', 'command-result', 'retain', 'scheduled'):
            if not job or (job.retry_id and message.get('sessionId') == job.session_id):
                return
        if kind == 'scheduled':
            if not job.active or not job.live:
                return
            job.queued = bool(message.get('queued'))
            job.editor_hint = message.get('detail')
            if job.stopped:
                self.push_menu()
                if job is self.current:
                    self.show('transcribing', detail=self.stopped_hint(job))
            elif job is self.current and job.live and job.live.first_ms is not None and job.editor_hint:
                self.show('recording', detail=job.editor_hint)
            return
        if kind == 'mode':
            self.extension_ready = True
            self.supports_mic = bool(message.get('bufferedMic'))
            self.parallel = bool(message.get('parallel'))
            for queued in tuple(self.background.values()):
                if queued.pending:
                    if self.parallel:
                        self.flush_pending(queued)
                    else:
                        self.on_status({'phase':'error','status':'请更新听写扩展。'},queued)
            if self.current.pending and self.current.live and not self.supports_mic:
                self.current.pending = None
                self.record(pending=None)
                self.on_status({'phase': 'error', 'status': '请更新听写扩展后重试。'})
                return
            self.record(extensionVersion=message.get('version'))
            # Test-only knob: a shorter recording limit from settings.json.
            if self.settings.get('recordLimitMs'):
                self.send_bridge({'type': 'config', 'recordLimitMs': self.settings['recordLimitMs']})
            if self.current.pending:
                # The user pressed F9 to start: that wakes dictation whatever the stored mode.
                if self.sleeping:
                    self.set_sleep(False)
                self.flush_pending()
            elif self.current_retry or (self.current.live and self.current.live.detached):
                # Reconnecting must not hide an unfinished local recording or silently re-send it.
                return
            elif self.sleeping and not message.get('sleeping'):
                # Closed from the panel while Chrome was away: close the extension side too.
                self.command('sleep')
            else:
                self.set_sleep(bool(message.get('sleeping')))
                if not self.sleeping and message.get('phase') in ('recording', 'transcribing'):
                    self.current.session_id = message.get('sessionId')
                    self.current.cancelled = False
                    self.on_status(message)
                elif not self.sleeping and self.current.pending_insert is not None:
                    self.show('error', '文字未粘贴，请点击目标输入框后按 F8。', retryInsert=True, fix='copy')
                elif not self.sleeping:
                    self.current.phase = 'idle'
                    self.record(phase='idle', status='听写已就绪。')
                    self.show('idle')
        elif kind == 'command-result' and message.get('action') == 'sleep' and not message.get('ok'):
            self.closing = False
            self.record(phase='error', status=message.get('error'))
            self.show('error', message.get('error', '关闭未完成，请重试。'))
        elif kind == 'command-result' and message.get('action') in ('toggle', 'reconnect-mic') and not message.get('ok'):
            if (job.live and not job.live.detached and message.get('mic') == job.live.name) or job.phase == 'starting':
                self.on_status({'phase': 'error', 'ok': False, 'status': message.get('error') or '网页未接入本次录音。'},job)
        elif kind == 'status':
            self.on_status(message, job)
        elif kind == 'progress' and job.phase == 'transcribing':
            if 'waiting' in message:
                job.waiting = message['waiting']
                self.push_menu()
            if job is self.current:
                self.panel.send({'type': 'detail', 'text': message.get('detail', '')})
        elif kind == 'renew-audio':
            mic = job.live if job else None
            ok = bool(mic and job.session_id == message.get('sessionId') and not job.cancelled
                      and not mic.ready and not mic.detached and mic.name == message.get('mic'))
            if ok:
                try:
                    mic.renew_output()
                except OSError:
                    ok = False
            self.send_bridge({'type': 'replay-result', 'ok': ok, 'requestId': message.get('requestId'),
                              'mic': mic.name if ok else None})
        elif kind == 'replay-audio':
            # Same target and session. Only the extension that stopped this audio can resume it.
            ok = (job is not None and message.get('sessionId') == job.session_id and job.phase == 'transcribing'
                  and not job.cancelled and job.saved_audio is not None and self.replay_audio(time.time(),job=job))
            self.send_bridge({'type': 'replay-result', 'ok': ok, 'requestId': message.get('requestId'),
                              'mic': job.live.name if ok else None})
        elif kind == 'insert':
            if not job or job.committing or job.delivered or job.deferred:
                self.send_bridge({'type': 'insert-result', 'requestId': message.get('requestId'),
                                  'ok': False, 'cancelled': True})
            elif job.cancelled or job.retry_id:
                self.complete_insert(message, cancelled=True, job=job)
            elif not message.get('web') and (self.f9_held or self.f8_held):
                job.deferred = (time.monotonic() + 2, message)
                if job is self.current:
                    self.panel.send({'type':'detail','text':'松开快捷键后粘贴…'})
            else:
                self.complete_insert(message,job=job)
        elif kind == 'preview':
            text = message.get('text')
            if (job and job.phase == 'transcribing' and job.active and not job.delivered
                    and isinstance(text, str) and text.strip() and len(text.encode()) <= MAX_TEXT):
                job.preview = text
                self.push_menu()
                if job is self.current:
                    detail = '等待网络' if job.waiting else '仍在转写'
                    self.panel.send({'type': 'detail', 'text': detail + '，右键可复制未确认文字'})
        elif kind == 'retain' and not job.cancelled:
            # A bound webpage changed before delivery. Keep F8 available without a second paste.
            text = message.get('text')
            if isinstance(text, str) and text and len(text.encode()) <= MAX_TEXT:
                job.pending_insert = text
                self.mark_pending(text, True, job)
        elif kind == 'history':
            # A cancelled transcript (or text cleared from the backend page): never pasted,
            # but kept in 最近转写 so it can still be copied.
            text, tag = message.get('text'), message.get('tag')
            if isinstance(text, str) and text.strip() and tag in HISTORY_TAGS:
                if job and tag == 'candidate':
                    job.preview = None
                self.remember(text, tag, job=job)
        elif kind == 'timing' and isinstance(message.get('entry'), dict):
            self.log_timing(message['entry'])

    def is_stale(self, message):
        return bool(message.get('sessionId') and message['sessionId'] != self.current.session_id)

    def flush_insert(self, job=None):
        job = job or self.current
        if not job.deferred:
            return
        deadline, message = job.deferred
        cancelled = job.cancelled or self.closing or self.sleeping
        held = self.f9_held or self.f8_held
        if held and not cancelled and time.monotonic() < deadline:
            return
        job.deferred = None
        self.complete_insert(message, cancelled=cancelled, held=held, job=job)

    def complete_insert(self, message, *, cancelled=False, held=False, job=None):
        job = job or self.current
        text = message.get('text')
        valid = isinstance(text, str) and text and len(text.encode()) <= MAX_TEXT
        if valid and not cancelled:
            self.forget_audio(job, resolved=True)  # The transcript now owns recovery.
            job.committing = job.delivered = True
        if cancelled:
            answer = {'ok': False, 'cancelled': True, 'error': '听写已取消。'}
        else:
            try:
                if not valid:
                    raise ValueError('转写文字为空或过长。')
                if self.closing or self.sleeping:
                    raise ValueError('听写已关闭，本次转写不会插入。')
                copied = job.copy_only if job.copy_only is not None else self.settings.get('copyOnly', False)
                if held and not copied:
                    raise ValueError('快捷键仍按住，松开后按 F8 重新插入。')
                bound = False
                if copied:
                    set_clipboard(text)
                    self.restore = None
                elif not message.get('web'):
                    if job.editor:
                        editor, job.editor = job.editor, None
                        if self.writer_pool:
                            # AT-SPI verification may take seconds. Never occupy the input loop.
                            future = self.writer_pool.submit(self.write_editor, editor, text)
                            self.writes[future] = (job, message)
                            return
                        self.editor_written(job, text, self.write_editor(editor, text))
                        bound = True
                    else:
                        # An X11 focus id identifies the window, not a particular editor.
                        # Only an explicit F8 may issue a blind Ctrl+V.
                        raise ValueError('未确认原输入框。请点进目标框后按 F8，或点击复制。')
                job.pending_insert = None
                answer = {'ok': True, 'copied': copied}
                if bound:
                    answer['desktopBound'] = True
            except Exception as e:
                if valid:
                    job.pending_insert = text
                answer = {'ok': False, 'error': str(e)}
        if not cancelled:
            self.release_editor(job)
        self.send_bridge({'type': 'insert-result', 'requestId': message.get('requestId'), **answer})
        if valid:
            tag = None if answer['ok'] else ('cancelled' if cancelled else 'pending')
            self.remember(text, tag, job=job)

    @staticmethod
    def write_editor(editor, text):
        try:
            return editor.insert(text)
        finally:
            editor.close()

    def editor_written(self, job, text, receipt):
        # Only later captures of the same original selection can accept this receipt.
        if receipt:
            for other in self.jobs():
                if other.editor and other.started > job.started and other.editor.pid == receipt[0]:
                    other.editor.updates.append((receipt[1], text))
        if job is self.current:
            self.record(lastInsertLength=len(text), lastInsertAt=time.time(), desktopBound=True)

    def finish_writes(self):
        for future, (job, message) in list(self.writes.items()):
            if not future.done():
                continue
            del self.writes[future]
            text = message['text']
            try:
                self.editor_written(job, text, future.result())
                answer = {'ok':True, 'desktopBound':True}
            except Exception as error:
                job.pending_insert = text
                answer = {'ok':False, 'error':str(error)}
            self.remember(text, None if answer['ok'] else 'pending', job=job)
            if not self.sleeping and not self.closing:
                self.send_bridge({'type':'insert-result', 'requestId':message['requestId'], **answer})

    def on_status(self, message, job=None):
        job = job or self.current
        phase = message.get('phase', 'idle')
        if phase == 'starting' and not message.get('sessionId') and not job.live:
            job.session_id = None
            job.cancelled = False
        if job.cancelled and phase in ('starting', 'recording', 'transcribing'):
            return
        if phase in ('cancelled', 'cancelling') and job.can_keep:
            phase = 'error'
            message = {'status': '已停止等待网络。'}
        job.waiting = bool(message.get('waiting'))
        if job.mic_failure and phase in ('cancelled', 'error'):
            phase = 'error'
            message = {'phase':phase, 'status':job.mic_failure, 'ok':False}
            job.mic_failure = None
        if phase in ('done', 'copied', 'error', 'cancelled', 'cancelling', 'sleeping'):
            self.release_editor(job)
        if phase == 'sleeping':
            self.set_sleep(True)
            return
        if self.closing or self.sleeping:
            return
        if phase == 'starting':
            job.retry_id = None
            job.pending_insert = None
            if not job.live:
                self.forget_audio(job)
        if phase in ('transcribing', 'error') and job.live and not job.cancelled:
            mic = job.live
            if phase == 'error' and mic.stop_at is None:
                # A page failure must not cut off a sentence. F9 still stops local capture.
                mic.detach()
                job.detached_error = dict(phase='error', status=message.get('status') or '听写页的连接中断。',
                                          fix=message.get('fix'))
                job.phase = 'recording'
                self.record(phase=job.phase, status='网页连接失败，本机仍在录音。')
                self.show('recording', detail='本机仍在录音，F9 结束后可重试')
                return
            if mic.stop_at is not None and mic.first_ms is not None:
                mic.detach()
                job.saved_audio, job.live = mic, None
                if job is self.current:
                    self.stop_recording()
        if phase not in ('starting', 'recording'):
            self.close_mic(job)
        if phase == 'error' and job.saved_audio and not job.pending_insert:
            job.retry_id = self.keep_clip(job.saved_audio, message.get('status'), job)
            job.saved_audio = None
            self.push_menu()
            message = dict(message, retryAudio=True, audioId=job.retry_id)
        elif phase in ('done', 'copied', 'cancelled', 'cancelling'):
            self.forget_audio(job, resolved=phase in ('done', 'copied'))
        if phase in ('cancelled', 'done', 'copied') and self.clips:
            self.push_menu()
        if job.live and job.live.detached and phase == 'recording':
            return
        if job.live and phase == 'recording' and not job.live.ready:
            if message.get('mic') != job.live.name:
                self.close_mic(job)
            else:
                job.live.play()
                message['elapsedMs'] = int((time.monotonic() - job.live.started)*1000)
        previous, job.phase = job.phase, phase
        if phase not in ACTIVE_PHASES:
            job.preview = None
            job.committing = False
        if job is not self.current:
            if phase in ACTIVE_PHASES:
                self.push_menu()
                return
            self.background.pop(job.session_id, None)
            self.record(lastBackgroundPhase=phase)
            if self.current.phase not in ('idle', 'done', 'copied', 'cancelled'):
                self.push_menu()
                return
            # The foreground is free. Offer the actual failed job's retry button.
            if phase == 'error':
                self.current = job
            else:
                self.push_menu()
                if not self.background:
                    self.show(phase, message.get('status', ''))
                return
        status = message.get('status')
        if job.live and job.live.stop_at is not None:
            status = message.get('detail') or self.stopped_hint(job)
        elif job.live and job.live.first_ms is not None and phase == 'starting':
            status = '正在本机录音，正在连接听写页…'
        self.record(phase=phase, status=status, lastCommandOk=message.get('ok'),
                    pendingInsert=job.pending_insert is not None)
        if phase == 'recording' and previous != 'recording' and not (job.live and job.live.stop_at is not None):
            if job.live and self.recording:
                self.recording['limit'] = (message.get('limitMs') or 480000) / 1000
            else:
                self.start_recording(message.get('limitMs') or 480000)
                if message.get('elapsedMs'):
                    self.recording['start'] -= message['elapsedMs'] / 1000
                elif not job.live:
                    self.sound('start')
        elif phase != 'recording' and previous == 'recording' and not job.live:
            self.stop_recording()
        if self.parallel or self.background:
            self.push_menu()
        if phase in ('done', 'copied'):
            self.sound('done')
        elif phase == 'error':
            self.sound('error')
        extra = {k: message[k] for k in ['detail', 'fix', 'limitMs', 'retryInsert', 'retryAudio', 'audioId', 'elapsedMs'] if message.get(k)}
        if job.editor and phase in ('recording', 'transcribing') and not (job.live and job.live.stop_at):
            extra['detail'] = job.editor.hint()
        if phase == 'error' and job.pending_insert is not None:
            extra['retryInsert'] = True
        elif extra.get('fix') == 'copy':
            # No desktop transcript to copy (e.g. failed web-only insertion).
            extra.pop('fix')
        if job.live and job.live.stop_at is not None:
            self.show('transcribing', detail=status)
        elif job.live and phase == 'starting' and job.live.first_ms is not None:
            self.show('recording', detail=message.get('detail') or job.editor_hint)
        else:
            if job.live and phase == 'recording':
                extra.setdefault('detail', '')
            elif phase == 'starting' and not job.live:
                extra['detail'] = '使用网页麦克风，请等录音提示再讲话。'
            self.show(phase, message.get('status', ''), **extra)

    def log_timing(self, entry):
        # Rotate by file size instead of re-reading the entire log after each sentence.
        if entry.get('bufferedMic') and not self.is_stale(entry):
            entry.setdefault('firstAudioMs', self.status.get('firstAudioMs'))
        self.append_log(self.timings, entry)

    def event(self, event, session_id, **fields):
        if hasattr(self, 'timings'):
            self.append_log(self.timings.with_name('recovery.jsonl'), {
                'at': time.strftime('%Y-%m-%dT%H:%M:%S%z'), 'event': event,
                'sessionId': session_id, **fields})

    def clip_event(self, event, key, session_id):
        self.event(event, session_id, clipId=key, count=len(self.clips))

    @staticmethod
    def append_log(path, entry):
        try:
            with path.open('a') as f:
                f.write(json.dumps(entry, ensure_ascii=False) + '\n')
            if path.stat().st_size > 1024 * 1024:
                lines = path.read_text().splitlines()
                path.write_text('\n'.join(lines[-500:]) + '\n')
        except OSError:
            pass

    # ---- recording: meter, silence and limit ---------------------------------------------------
    def clip_id(self, mic):
        return next((key for key, (saved, _) in self.clips.items() if mic is saved), None)

    def keep_clip(self, mic, reason, job):
        key = self.clip_id(mic)
        if key is None:
            key = job.session_id or os.urandom(8).hex()
            duration = round(len(mic.pcm) * 1000 / BufferedMic.BYTES_PER_SECOND)
            self.clips[key] = mic, {'at': time.strftime('%m-%d %H:%M:%S', time.localtime(job.started or time.time())),
                                    'seconds': max(1, round(duration / 1000)),
                                    'short': duration < 850 and mic.quality.issue() in ('quiet','short','silent')}
        self.clips[key][1]['reason'] = (reason or '听写中断')[:28]
        self.clip_event('retained', key, job.session_id)
        return key

    def replay_audio(self, key_at, clip_id=None, job=None):
        job = job or self.current
        # Replay borrows the original buffer. Cancellation and another failure keep it intact.
        mic = self.clips[clip_id][0] if clip_id else job.saved_audio
        try:
            mic.replay(key_at)
        except OSError:
            mic.detach()
            return False
        job.live, job.saved_audio = mic, None
        if clip_id:
            self.push_menu()
        job.backlog_ms = round(len(mic.data) * 1000 / BufferedMic.BYTES_PER_SECOND)
        return True

    def remove_clip(self, key, reason, session_id=None):
        mic, _ = self.clips.pop(key)
        mic.close()
        self.clip_event(reason, key, session_id or key)
        if self.current.retry_id == key:
            self.current.retry_id = None

    def release_mic(self, mic, resolved=False, session_id=None):
        key = self.clip_id(mic)
        if not key:
            mic.close()
        elif resolved:
            self.remove_clip(key, 'transcribed', session_id)
            self.push_menu()
        else:
            mic.detach()  # keep PCM, release only the temporary PipeWire device

    def forget_audio(self, job=None, *, all_clips=False, resolved=False):
        job = job or self.current
        if job.saved_audio:
            self.release_mic(job.saved_audio, resolved, job.session_id)
            job.saved_audio = None
        if all_clips:
            for key in list(self.clips):
                self.remove_clip(key, 'closed')

    def close_mic(self, job=None):
        job = job or self.current
        if job.live:
            self.release_mic(job.live)
            job.live = None
            if job is self.current:
                self.stop_recording()

    @staticmethod
    def stopped_hint(job):
        if job.waiting:
            return '录音已保留，等待网络恢复'
        if job.queued:
            return '已停录，正在排队，录音已保留'
        if job.live.stop_reason == 'replay':
            return '正在重试上一段录音…'
        return '已停录，正在送完已录声音…' if job.live.ready else '已停录，等待听写页连接…'

    def capture_stats(self, job, at):
        mic = job.live
        if hasattr(self, 'timings'):
            self.event('capture', job.session_id, durationMs=mic.duration_ms,
                       wallMs=round((at - job.started) * 1000), firstAudioMs=mic.first_ms,
                       inputAudio=mic.quality.summary(), detached=mic.detached)

    def finish_mic(self, key_at, reason=None):
        if self.current.live.stop_at is None:
            mic = self.current.live
            mic.finish(key_at, reason)
            self.capture_stats(self.current, key_at)
            self.push_menu()
            if mic.detached:
                self.on_status(self.current.detached_error or {'phase': 'error', 'status': '听写页的连接中断。'})
                return
            detail = self.stopped_hint(self.current)
            self.record(status=detail, inputAudio=self.current.live.quality.summary())
            self.current.backlog_ms = round(len(self.current.live.data) * 1000 / BufferedMic.BYTES_PER_SECOND)
            self.show('transcribing', detail=detail)

    def reconnect_output(self, job):
        # The old page has not been asked to submit. The extension must confirm
        # cancellation and an empty document before it can start the new relay.
        mic = job.live
        if not self.extension_ready or not mic.ready or mic.sent_stop or job.reconnected or job.cancelled:
            return False
        old = mic.name
        try:
            mic.renew_output()
        except OSError:
            return False
        mic.offset = 0
        job.reconnected = True
        job.phase = 'starting'
        job.backlog_ms = round(len(mic.pcm) * 1000 / BufferedMic.BYTES_PER_SECOND)
        self.event('reconnecting', job.session_id, bufferedMs=job.backlog_ms)
        self.command('reconnect-mic', job=job, previousMic=old, mic=mic.name)
        if job is self.current:
            self.show('transcribing' if job.stopped else 'recording', detail='音频连接中断，正在重新接入…')
        self.push_menu()
        return True

    def pump_mic(self, readable, writable, job=None):
        job = job or self.current
        mic = job.live
        if not mic:
            return
        try:
            if mic.fileno() in readable:
                first = mic.first_ms is None
                level = mic.read()
                if first:
                    self.record(firstAudioMs=mic.first_ms, status='正在录音，按 F9 结束，F8 取消。')
                    if not self.recording:
                        self.start_recording(480000)
                        self.recording['start'] = mic.started
                    if not mic.ready:
                        self.show('recording', detail=job.editor_hint)
                    self.sound('start')
                self.on_level(level)
            if mic.writer() in writable:
                mic.write()
            mic.check()
        except BrokenPipeError:
            if self.reconnect_output(job):
                return
            self.on_status({'phase': 'error', 'status': '听写页的音频连接中断。'},job)
            if self.extension_ready:
                self.command('cancel', job=job, failure='听写页的音频连接中断。')
            return
        except OSError as error:
            job.pending = None
            self.record(pending=None)
            if mic.first_ms is not None:
                # Preserve the captured prefix on input loss, even if Chrome is still starting.
                mic.finish(time.time())
                self.capture_stats(job, mic.stop_at)
                message = f'收音中断（{error}），仅保留中断前的声音。'
                self.on_status({'phase':'error', 'status':message, 'ok':False},job)
                if self.extension_ready:
                    self.command('cancel', job=job, failure=message)
                return
            self.close_mic(job)
            message = f'本机收音中断：{error}。可在右键菜单关闭“按下即录”。'
            if self.extension_ready:
                job.mic_failure = message
                self.command('cancel', job=job, failure=message)
            else:
                self.on_status({'phase':'error', 'status':message, 'ok':False},job)
            return
        if job is self.current and mic.ready and mic.stop_reason == 'replay' and mic.data:
            remaining = (len(mic.data) + mic.BYTES_PER_SECOND - 1) // mic.BYTES_PER_SECOND
            if remaining != getattr(mic, 'last_remaining', None):
                mic.last_remaining = remaining
                self.panel.send({'type': 'detail', 'text': f'重试中，录音传送还需约 {remaining} 秒，无需讲话'})
        if mic.ready and mic.stop_at is not None and not mic.data and not mic.sent_stop:
            mic.sent_stop = True
            self.command('toggle', job=job, keyAt=int(mic.stop_at * 1000),
                         finishMic=mic.name, reason=mic.stop_reason)

    def start_recording(self, limit_ms):
        now = time.monotonic()
        self.recording = {'start': now, 'limit': limit_ms / 1000, 'voice': False, 'lastVoice': None,
                          'lastSample': None,
                          'warning': '', 'limitWarned': False, 'pauseStopped': False,
                          'nextRefresh': now + 2 if self.current.live else now}
        self.meter.stop()

    def stop_recording(self):
        self.recording = None
        self.meter.stop()

    def on_level(self, level):
        rec = self.recording
        if rec is None or level is None:
            return
        now = time.monotonic()
        if rec['lastSample'] is not None and now - rec['lastSample'] > 1:
            rec['lastVoice'] = None
        rec['lastSample'] = now
        if now >= rec.get('nextLevel', 0):
            self.panel.send({'type': 'level', 'value': round(level, 3)})
            rec['nextLevel'] = now + .06
        # Once speech starts, a soft sentence ending must still reset the pause timer.
        threshold = SOFT_LEVEL if self.current.live and rec['voice'] else VOICE_LEVEL
        if level >= threshold:
            rec['voice'], rec['lastVoice'] = True, now

    def recording_tick(self):
        rec = self.recording
        if rec is None:
            return
        now = time.monotonic()
        if self.current.live and self.current.live.stop_at is not None:
            return
        if not self.current.live and now >= rec['nextRefresh']:
            # Chrome's capture stream can appear late or move to another device.
            rec['nextRefresh'] = now + 1.5
            self.meter.refresh()
        elapsed = now - rec['start']
        if self.current.live and not self.current.live.ready and not self.current.live.detached and elapsed > .6 and not rec.get('waiting'):
            rec['waiting'] = True
            detail = '正在本机录音，等待空闲听写页' if self.current.queued else '本机录音中，正在连接听写页…'
            self.show('recording', detail=self.current.editor_hint or detail)
        fresh = rec['lastSample'] is not None and now - rec['lastSample'] < 1
        warning = ''
        if self.current.live:
            if now >= rec['nextRefresh']:
                rec['nextRefresh'] = now + 2
                self.current.live.refresh_volume()
            warning = self.current.live.quality.warning(elapsed)
        elif fresh and not rec['voice'] and elapsed > SILENCE_WARNING_S:
            warning = '没有检测到声音，请检查麦克风'
        if warning != rec['warning']:
            rec['warning'] = warning
            self.panel.send({'type': 'detail', 'text': warning, 'inputWarning': bool(warning)})
        if (self.settings['autoStopOnPause'] and fresh and rec['lastVoice'] is not None
                and not rec['pauseStopped'] and rec['lastSample'] - rec['lastVoice'] >= PAUSE_STOP_S):
            rec['pauseStopped'] = True
            self.show('transcribing', '检测到停顿，自动结束。', detail='检测到停顿，自动结束并转写')
            if self.current.live:
                self.finish_mic(time.time(), 'pause')
            else:
                self.command('toggle', target=self.focus(), keyAt=int(time.time() * 1000))
        if self.current.live and elapsed >= rec['limit']:
            self.finish_mic(time.time(), 'limit')
        if rec['limit'] - elapsed <= LIMIT_WARNING_S and not rec['limitWarned']:
            rec['limitWarned'] = True
            self.sound('warning')

    # ---- panel actions -------------------------------------------------------------------------
    def on_panel(self, message):
        action = message.get('action')
        if action == 'cancel-job':
            job = self.job_for(message)
            if job and message.get('sessionId'):
                self.cancel_job(job)
        elif action == 'sleep':
            if self.closing or self.sleeping:
                return
            self.current.pending = None
            self.release_editor()
            self.close_mic()
            self.stop_background()
            self.forget_audio(all_clips=True)
            if self.extension_ready:
                self.closing = True
                self.record(phase='closing')
                self.show('closing', '正在停止录音并关闭专用页。')
                self.command('sleep')
            else:
                self.set_sleep(True)
        elif action in ('retry-audio', 'discard-audio'):
            key = message.get('audioId')
            if key not in self.clips:
                return
            mic, _ = self.clips[key]
            if self.busy_clip(mic):
                return
            if action == 'discard-audio':
                if self.current.retry_id == key and self.current.phase == 'error':
                    self.current.phase = 'idle'
                    self.show('idle')
                self.remove_clip(key, 'deleted')
                self.push_menu()
                self.record(phase=self.current.phase)
            else:
                self.on_key('retry-audio', clip_id=key)
        elif action == 'resolve-text':
            item = self.pending_text.pop(message.get('id'), None)
            if item:
                item['tag'] = 'resolved'
                if item['session'] == self.current.session_id:
                    self.current.pending_insert = None
                    if self.current.phase == 'error':
                        self.current.phase = 'idle'
                        self.show('idle')
                self.event('text-resolved', item['session'])
                self.record(phase=self.current.phase, pendingInsert=bool(self.current.pending_insert))
                self.push_menu()
        elif action == 'copy':
            entry_id = message.get('id')
            if entry_id is None:
                text = self.current.pending_insert
            else:
                text = next((h['text'] for h in self.menu_history() if h['id'] == entry_id), None)
            if text:
                try:
                    set_clipboard(text)
                    self.restore = None
                    if entry_id in self.pending_text:
                        self.event('text-copied', self.pending_text[entry_id]['session'])
                    elif not entry_id and self.current.pending_insert:
                        self.event('text-copied', self.current.session_id)
                    if self.current.phase not in ACTIVE_PHASES:
                        self.show('copied', '已复制到剪贴板。')
                except (subprocess.SubprocessError, FileNotFoundError):
                    self.show('error', '复制失败，请确认已安装 xclip。')
        elif action == 'open-backend':
            if self.extension_ready:
                self.command('open-backend')
            else:
                self.connect_chrome({'action': 'open-backend'})
        elif action == 'setting':
            self.update_setting(message.get('key'), message.get('value'))

    # ---- main loop -------------------------------------------------------------------------------
    def timeout(self):
        deadlines = [self.restore[0]] if self.restore else []
        for job in self.jobs():
            if job.deferred:
                deadlines.append(job.deferred[0])
            if job.pending:
                deadlines.append(job.pending['deadline'])
        if self.players:
            self.players = [p for p in self.players if p.poll() is None]
            if self.players:
                deadlines.append(time.monotonic() + .5)
        if self.writes:
            deadlines.append(time.monotonic() + .02)
        if self.recording or any(j.live for j in self.jobs()):
            deadlines.append(time.monotonic() + 0.5)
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
                self.pump_mic(ready, writable, job)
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
            self.finish_writes()
            self.restore_clipboard()
            self.recording_tick()
            if self.grab_retry is not None and time.monotonic() >= self.grab_retry:
                self.grab_keys()
            for job in self.jobs():
                if job.pending and time.monotonic() > job.pending['deadline']:
                    job.pending = None
                    self.record(pending=None)
                    self.on_status({'phase':'error','ok':False,'status':'Chrome 扩展未连接，请检查扩展。'},job)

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
