#!/usr/bin/env python3
"""Movable dictation status capsule; it never accepts keyboard focus.

Input (JSON lines on stdin, from daemon.py):
  {"phase", "status", "detail"?, "fix"?, "limitMs"?}   status update
  {"type": "level", "value": 0..1}                       microphone peak while recording
  {"type": "detail", "text"}                             replace the live detail line
  {"type": "menu", "history": [...], "settings": {...}}  right-click menu state
Output (JSON lines on stdout): {"action": "sleep" | "copy" | "open-backend" | "setting", ...}
Its visible state is mirrored to hud-status.json for the acceptance tests.
"""
import json
import os
import sys
import time
from .config import CACHE

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gdk, GLib, Gtk

CACHE.mkdir(parents=True, exist_ok=True)
HUD_STATE = CACHE / 'hud-status.json'
POSITION_FILE = CACHE / 'floating-position.json'

# phase -> (title, key hints, seconds before returning to idle)
PHASES = {
    'closing': ('正在关闭', [], 0),
    'idle': ('听写已就绪', [('F9', '开始')], 0),
    'starting': ('正在启动', [('F8', '取消')], 0),
    'recording': ('正在录音', [('F9', '结束'), ('F8', '取消')], 0),
    'transcribing': ('正在转写', [('F8', '取消')], 0),
    'cancelling': ('正在取消', [], 0),
    'done': ('已执行粘贴', [], 2.5),
    'copied': ('已复制', [], 2),
    'cancelled': ('已取消', [], 2.5),
    'error': ('听写未完成', [], 12),
}
BUSY = {'starting', 'transcribing', 'cancelling', 'closing'}
ICONS = {'done': 'object-select-symbolic', 'copied': 'edit-copy-symbolic', 'error': 'dialog-warning-symbolic',
         'cancelled': 'window-close-symbolic'}
FIX_HINTS = {'open-backend': '点击处理', 'copy': '点击复制'}
HISTORY_TAGS = {'cancelled': '［已取消］', 'residue': '［后台残留］',
                'pending': '［待插入］', 'resolved': '［已处理］', 'candidate': '［未确认］'}
# Status texts that only repeat the title are not shown as a detail line.
REDUNDANT = {'听写已取消。', '文字已填入原输入框。'}
HINT_SECONDS = 4          # key hints first, then the remaining time
WARNING_SECONDS = 60
BAR_COUNT = 5
SHADOW = 8
SNAP = 18                 # GTK logical pixels from the work area
SLIDE = {'left': Gtk.StackTransitionType.SLIDE_LEFT, 'right': Gtk.StackTransitionType.SLIDE_RIGHT,
         'top': Gtk.StackTransitionType.SLIDE_UP, 'bottom': Gtk.StackTransitionType.SLIDE_DOWN}
OPPOSITE = {'left': 'right', 'right': 'left', 'top': 'bottom', 'bottom': 'top'}

CSS = '''
window {background-color:transparent;}
window.solid {background-color:#1d1f25;}
#grip {background-color:#22272e;}
#grip.left {border-radius:0 8px 8px 0;}
#grip.right {border-radius:8px 0 0 8px;}
#grip.top {border-radius:0 0 8px 8px;}
#grip.bottom {border-radius:8px 8px 0 0;}
#grip-line {background-color:#71b89d;border-radius:2px;}
#grip.hover #grip-line {background-color:#a0f4ce;}
#grip.pending #grip-line {background-color:#ffc469;}
#grip.full #grip-line {background-color:#ff827c;}
#panel {min-width:236px;background-color:#1d1f25;color:#eef0f4;border:1px solid rgba(255,255,255,.08);border-radius:20px;
  padding:9px 15px 9px 13px;box-shadow:0 3px 8px rgba(0,0,0,.40);font-family:"Noto Sans CJK SC","Ubuntu Sans",sans-serif;}
menu.dictate-menu menuitem {padding:6px 12px;}
menu.dictate-menu menuitem label {
  font-family:"Noto Sans CJK SC","Source Han Sans SC","WenQuanYi Micro Hei",sans-serif;
  font-size:15px;font-weight:500;font-stretch:normal;font-style:normal;
}
window.solid #panel {border-radius:0;box-shadow:none;}
#panel.has-detail {border-radius:14px;}
#panel.warning {border-color:rgba(242,184,75,.75);}
#title {font-size:13px;font-weight:600;}
#panel.idle:not(.hover) #title {color:rgba(238,240,244,.62);}
#panel.idle:not(.hover) #dot {opacity:.7;}
#timer {font-family:monospace;font-size:12px;color:#ff8f8f;}
#hint {font-size:11px;color:rgba(238,240,244,.55);}
#panel.warning #hint, #panel.warning #timer {color:#f2b84b;}
#panel.error #hint {color:#9ec3ff;}
#detail {font-size:11px;color:rgba(238,240,244,.72);}
#panel.warning #detail, #panel.input-warning #detail {color:#f2b84b;}
#dot {min-width:8px;min-height:8px;margin:4px;border-radius:50%;background-color:#5fb38f;}
#panel.recording #dot {background-color:#ff5c5c;animation:pulse 1.4s ease-out infinite;}
@keyframes pulse {from {box-shadow:0 0 0 0 rgba(255,92,92,.55);} to {box-shadow:0 0 0 6px rgba(255,92,92,0);}}
.bar {min-width:3px;border-radius:2px;background-color:rgba(255,143,143,.85);}
spinner {color:#f2b84b;}
#icon {color:#7c8696;}
#panel.done #icon, #panel.copied #icon {color:#5fd08e;}
#panel.error #icon {color:#ff7070;}
'''


def send(message):
    print(json.dumps(message, ensure_ascii=False), flush=True)


def edge_at(area, x, y, width, height, pointer):
    """Snap the nearest side of the dropped window, breaking corner ties by the pointer."""
    right, bottom = area.x + area.width, area.y + area.height
    px, py = pointer
    gaps = {'left': (x - area.x, px - area.x), 'right': (right - x - width, right - px),
            'top': (y - area.y, py - area.y), 'bottom': (bottom - y - height, bottom - py)}
    side = min(gaps, key=gaps.get)
    return side if gaps[side][0] <= SNAP else None


def bounded(area, x, y, width, height, edge=None):
    # Dock positions use a stable centre along the edge, independent of the current size.
    if edge in ('left', 'right'):
        x = area.x if edge == 'left' else area.x + area.width - width
        y -= height // 2
    elif edge in ('top', 'bottom'):
        x -= width // 2
        y = area.y if edge == 'top' else area.y + area.height - height
    return (max(area.x, min(int(x), area.x + area.width - width)),
            max(area.y, min(int(y), area.y + area.height - height)))


class Capsule:
    def __init__(self):
        self.phase = 'idle'
        self.record_started = 0
        self.limit = 480
        self.fix = self.click_audio_id = None
        self.clips = []
        self.tasks = []
        self.background = 0
        self.full = self.blocked = self.can_start = self.near_limit = False
        self.limit_reason = ''
        self.pending_count = 0
        self.live_detail = ''      # from the daemon while a phase lasts (e.g. no sound)
        self.base_detail = ''      # came with the status, or the limit warning
        self.levels = [0.0] * BAR_COUNT
        self.history = []
        self.settings = {}
        self.drag = None
        self.hovered = False
        self.pos = (0, 0)
        self.folded = False
        self.edge = None
        self.anchor = None
        self.positioned = False
        self.last_snapshot = None
        self.tick_id = 0
        self.idle_id = 0
        try:
            saved = json.loads(POSITION_FILE.read_text())
            self.saved_position = int(saved['x']), int(saved['y'])
            if saved.get('edge') in SLIDE:
                self.edge = saved['edge']
                self.anchor = self.saved_position
        except (OSError, ValueError, KeyError, TypeError):
            self.saved_position = None
        self.build()

    # ---- widgets -----------------------------------------------------------------------------
    def build(self):
        w = self.window = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        w.set_title('后台听写状态')
        w.set_decorated(False)
        w.set_resizable(False)
        w.set_accept_focus(False)
        w.set_focus_on_map(False)
        w.set_keep_above(True)
        w.set_skip_taskbar_hint(True)
        w.set_skip_pager_hint(True)
        w.set_type_hint(Gdk.WindowTypeHint.NOTIFICATION)
        screen = w.get_screen()
        composited = screen.is_composited() and screen.get_rgba_visual() is not None
        if composited:
            w.set_visual(screen.get_rgba_visual())
        else:
            w.get_style_context().add_class('solid')
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS.encode())
        Gtk.StyleContext.add_provider_for_screen(screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        # The whole capsule is the drag handle; the transparent margin leaves room for the shadow.
        box = self.event_box = Gtk.EventBox()
        box.set_visible_window(False)
        box.set_above_child(True)  # The stack has its own GDK window during transitions.
        w.add(box)
        box.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                       | Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.ENTER_NOTIFY_MASK
                       | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        # Shrink the actual window so the hidden part cannot eat clicks or cover a second screen.
        self.stack = Gtk.Stack()
        self.stack.set_homogeneous(False)
        self.stack.set_interpolate_size(True)
        self.stack.set_transition_duration(150)
        box.add(self.stack)
        panel = self.panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        panel.set_name('panel')
        # Let the stack clip the row instead of squeezing its padding down to grip width.
        wrap = Gtk.Box()
        wrap.pack_start(panel, True, True, 0)
        self.stack.add_named(wrap, 'panel')
        self.grip = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.grip.set_name('grip')
        self.grip_line = Gtk.Box()
        self.grip_line.set_name('grip-line')
        self.grip_line.set_halign(Gtk.Align.CENTER)
        self.grip_line.set_valign(Gtk.Align.CENTER)
        self.grip.pack_start(self.grip_line, True, True, 0)
        self.stack.add_named(self.grip, 'grip')
        if composited:
            for side in ['top', 'bottom', 'start', 'end']:
                getattr(panel, 'set_margin_' + side)(SHADOW)
        row = Gtk.Box(spacing=8)
        panel.pack_start(row, False, False, 0)

        self.indicator = Gtk.Stack()
        self.indicator.set_size_request(16, 16)
        row.pack_start(self.indicator, False, False, 0)
        dot = Gtk.Box()
        dot.set_name('dot')
        dot.set_halign(Gtk.Align.CENTER)
        dot.set_valign(Gtk.Align.CENTER)
        self.indicator.add_named(dot, 'dot')
        self.spinner = Gtk.Spinner()
        self.indicator.add_named(self.spinner, 'spinner')
        self.icon = Gtk.Image()
        self.icon.set_name('icon')
        self.icon.set_pixel_size(14)
        self.indicator.add_named(self.icon, 'icon')

        self.title = Gtk.Label()
        self.title.set_name('title')
        self.title.set_xalign(0)
        row.pack_start(self.title, False, False, 0)
        self.timer = Gtk.Label()
        self.timer.set_name('timer')
        self.timer.set_width_chars(5)
        self.timer.set_no_show_all(True)
        row.pack_start(self.timer, False, False, 0)
        # Level meter: the last few microphone peaks, newest on the right.
        self.meter = Gtk.Box(spacing=2)
        self.meter.set_valign(Gtk.Align.CENTER)
        self.meter.set_no_show_all(True)
        self.bars = []
        for _ in range(BAR_COUNT):
            bar = Gtk.Box()
            bar.get_style_context().add_class('bar')
            bar.set_valign(Gtk.Align.CENTER)
            bar.set_size_request(3, 3)
            bar.show()
            self.meter.pack_start(bar, False, False, 0)
            self.bars.append(bar)
        row.pack_start(self.meter, False, False, 0)
        self.hint = Gtk.Label()
        self.hint.set_name('hint')
        self.hint.set_xalign(1)
        self.hint.set_margin_start(6)
        row.pack_end(self.hint, False, False, 0)

        self.detail = Gtk.Label()
        self.detail.set_name('detail')
        self.detail.set_xalign(0)
        self.detail.set_line_wrap(True)
        self.detail.set_max_width_chars(24)
        self.detail.set_margin_start(24)
        self.detail.set_no_show_all(True)
        panel.pack_start(self.detail, False, False, 0)

        box.connect('button-press-event', self.on_press)
        box.connect('motion-notify-event', self.on_motion)
        box.connect('button-release-event', self.on_release)
        box.connect('enter-notify-event', self.on_hover)
        box.connect('leave-notify-event', self.on_hover)
        w.connect('realize', lambda *_: self.set_cursor('grab'))
        w.connect('size-allocate', self.on_size)
        self.stack.connect('notify::transition-running', self.after_slide)
        screen.connect('monitors-changed', lambda *_: GLib.idle_add(self.keep_on_screen))
        self.menu = Gtk.Menu()
        self.menu.get_style_context().add_class('dictate-menu')

    def build_menu(self):
        for child in self.menu.get_children():
            self.menu.remove(child)

        def item(label, callback, sensitive=True):
            entry = Gtk.MenuItem(label=label)
            entry.set_sensitive(sensitive)
            entry.connect('activate', lambda *_: callback())
            self.menu.append(entry)

        def check(label, key, default=False):
            entry = Gtk.CheckMenuItem(label=label)
            entry.set_active(bool(self.settings.get(key, default)))
            entry.connect('toggled', lambda e: send({'action': 'setting', 'key': key, 'value': e.get_active()}))
            self.menu.append(entry)

        def submenu_for(parent, label):
            entry = Gtk.MenuItem(label=label)
            child = Gtk.Menu()
            child.get_style_context().add_class('dictate-menu')
            entry.set_submenu(child)
            parent.append(entry)
            return child

        if self.tasks:
            active = submenu_for(self.menu, f'正在处理（{len(self.tasks)}）')
            for task in self.tasks:
                action = '保留录音' if task.get('keep') else '取消这段'
                button = Gtk.MenuItem(label=f"{task['at']}  {task['stage']}    {action}")
                button.set_sensitive(task['cancellable'])
                button.connect('activate', lambda _, key=task['id']: send({'action': 'cancel-job', 'sessionId': key}))
                active.append(button)
        if self.clips:
            recordings = submenu_for(self.menu, f'待处理录音（{len(self.clips)}）')
            for clip in self.clips:
                minutes, seconds = divmod(clip['seconds'], 60)
                duration = '不足 1 秒 · 可能误触' if clip.get('short') else f'{minutes}:{seconds:02}'
                actions = submenu_for(recordings, f"{clip['at']}  {duration}  {clip['reason'][:14]}")
                for action, label in [('retry-audio', '重试到当前输入框'), ('discard-audio', '删除这段录音')]:
                    button = Gtk.MenuItem(label=label)
                    button.connect('activate', lambda _, key=clip['id'], cmd=action: send({'action':cmd, 'audioId':key}))
                    button.set_sensitive(not clip['busy'] and (action == 'discard-audio' or
                                         (self.phase not in BUSY and self.phase != 'recording')))
                    actions.append(button)
            self.menu.append(Gtk.SeparatorMenuItem())
        waiting = [h for h in self.history if h.get('tag') in ('pending', 'candidate')]
        if waiting:
            texts = submenu_for(self.menu, '待插入文字 · 点击复制')
            for entry in waiting:
                button = Gtk.MenuItem(label=f"{entry['at']}  {HISTORY_TAGS[entry['tag']]}{entry['text'][:22]}")
                button.connect('activate', lambda _, i=entry['id']: send({'action': 'copy', 'id': i}))
                texts.append(button)
        pending = [h for h in waiting if h.get('tag') == 'pending']
        if pending:
            resolved = submenu_for(self.menu, '标记文字已处理')
            for entry in pending:
                button = Gtk.MenuItem(label=f"{entry['at']}  {entry['text'][:22]}")
                button.connect('activate', lambda _, i=entry['id']: send({'action':'resolve-text', 'id':i}))
                resolved.append(button)
        # 复制上次结果 means the last pasted transcript; cancelled ones are only listed below.
        latest = next((h['id'] for h in self.history if not h.get('tag')), None)
        item('复制上次结果', lambda: send({'action': 'copy', 'id': latest}), latest is not None)
        recent = Gtk.MenuItem(label='最近转写')
        submenu = Gtk.Menu()
        submenu.get_style_context().add_class('dictate-menu')
        recent_entries = [entry for entry in self.history if entry.get('tag') != 'pending']
        for entry in recent_entries:
            text = ' '.join(entry['text'].split())
            short = text if len(text) <= 22 else text[:22] + '…'
            tag = HISTORY_TAGS.get(entry.get('tag'), '')
            sub = Gtk.MenuItem(label=f"{entry['at']}  {tag}{short}")
            sub.connect('activate', lambda _, i=entry['id']: send({'action': 'copy', 'id': i}))
            submenu.append(sub)
        recent.set_submenu(submenu)
        recent.set_sensitive(bool(recent_entries))
        self.menu.append(recent)
        item('打开专用 ChatGPT 页', lambda: send({'action': 'open-backend'}))
        self.menu.append(Gtk.SeparatorMenuItem())
        check('空闲时自动隐藏', 'autoHide')
        check('提示音', 'sounds')
        check('按下即录（系统默认麦克风）', 'instantMic', True)
        flex = Gtk.MenuItem(label='reSpeaker 拾音方式')
        modes = Gtk.Menu()
        modes.get_style_context().add_class('dictate-menu')
        first = None
        for key, title in [('auto', '自动跟踪 · 增强人声'), ('asr', '自动跟踪 · 语音识别'), ('mix', '系统默认混音')]:
            entry = Gtk.RadioMenuItem.new_with_label_from_widget(first, title)
            first = first or entry
            entry.set_active(self.settings.get('respeakerMode', 'auto') == key)
            entry.connect('toggled', lambda e, mode=key: e.get_active() and
                          send({'action': 'setting', 'key': 'respeakerMode', 'value': mode}))
            modes.append(entry)
        flex.set_submenu(modes)
        self.menu.append(flex)
        check('只复制，不自动粘贴', 'copyOnly')
        check('停顿 3 秒自动结束', 'autoStopOnPause')
        self.menu.append(Gtk.SeparatorMenuItem())
        item('关闭听写（清空暂存录音和文字）' if self.clips or pending else '关闭听写', self.close_dictation)
        self.menu.show_all()

    def close_dictation(self):
        send({'action': 'sleep'})
        self.update({'phase': 'closing'})

    # ---- geometry and pointer ---------------------------------------------------------------------
    def workarea(self, x, y):
        display = self.window.get_display()
        monitor = display.get_monitor_at_point(int(x), int(y)) or display.get_primary_monitor()
        return monitor.get_workarea()

    def move_to(self, pos):
        # Remember the requested position: get_position() lags until the WM applies the move.
        if not self.positioned or self.pos != pos:
            self.pos = pos
            self.window.move(*pos)

    def place(self, width, height):
        if self.edge:
            area = self.workarea(*self.anchor)
            self.move_to(bounded(area, *self.anchor, width, height, self.edge))
        elif self.positioned or self.saved_position:
            x, y = self.pos if self.positioned else self.saved_position
            self.move_to(bounded(self.workarea(x, y), x, y, width, height))
        else:
            area = self.window.get_display().get_primary_monitor().get_workarea()
            x, y = area.x + (area.width - width) // 2, area.y + area.height - height - 60
            self.move_to(bounded(area, x, y, width, height))
        self.positioned = True

    def on_size(self, window, allocation):
        if not self.drag:
            previous = self.pos
            self.place(allocation.width, allocation.height)
            if self.pos != previous and not self.stack.get_transition_running():
                self.snapshot()

    def after_slide(self, stack, _):
        if not stack.get_transition_running():
            GLib.idle_add(self.keep_on_screen)

    def keep_on_screen(self):
        if not self.drag:
            self.place(*self.window.get_size())
            self.snapshot()
        return False

    def fold(self, folded):
        if folded:
            vertical = self.edge in ('left', 'right')
            self.grip.set_size_request(12 if vertical else 52, 52 if vertical else 12)
            self.grip_line.set_size_request(3 if vertical else 24, 24 if vertical else 3)
            context = self.grip.get_style_context()
            for side in SLIDE:
                context.remove_class(side)
            context.add_class(self.edge)
        self.folded = folded
        direction = self.edge if folded else OPPOSITE.get(self.edge)
        self.stack.set_visible_child_full('grip' if folded else 'panel',
                                          SLIDE.get(direction, Gtk.StackTransitionType.NONE))
        GLib.idle_add(self.keep_on_screen)

    def drop(self, pointer):
        area = self.workarea(*pointer)
        width, height = self.window.get_size()
        x, y = self.pos
        self.edge = edge_at(area, x, y, width, height, pointer)
        if self.edge:
            # Store a point inside the chosen monitor, even along a shared screen boundary.
            self.anchor = bounded(area, x + width // 2, y + height // 2, 1, 1, self.edge)
            saved = dict(x=self.anchor[0], y=self.anchor[1], edge=self.edge)
        else:
            self.anchor = None
            if self.folded:
                size = self.panel.get_preferred_size().natural_size
                x += (width - size.width) // 2
                y += (height - size.height) // 2
                self.move_to(bounded(area, x, y, size.width, size.height))
            saved = dict(zip('xy', self.pos))
        POSITION_FILE.write_text(json.dumps(saved))
        if self.phase == 'idle':
            self.update({'phase': 'idle'})
        else:
            self.keep_on_screen()

    def set_cursor(self, name):
        if self.window.get_window():
            self.window.get_window().set_cursor(Gdk.Cursor.new_from_name(self.window.get_display(), name))

    def on_press(self, widget, event):
        if event.button == 3:
            self.build_menu()
            self.menu.popup_at_pointer(event)
            return True
        if event.button != 1:
            return False
        self.drag = (event.x_root, event.y_root, *self.pos)
        self.set_cursor('grabbing')
        return True

    def drag_to(self, event):
        px, py, x, y = self.drag
        area = self.workarea(event.x_root, event.y_root)
        self.move_to(bounded(area, x + event.x_root - px, y + event.y_root - py,
                             *self.window.get_size()))

    def on_motion(self, widget, event):
        if self.drag and event.state & Gdk.ModifierType.BUTTON1_MASK:
            self.drag_to(event)
            return True
        return False

    def on_release(self, widget, event):
        if event.button != 1 or not self.drag:
            return False
        px, py, *_ = self.drag
        self.set_cursor('grab')
        if abs(event.x_root - px) < 4 and abs(event.y_root - py) < 4:
            self.drag = None
            if self.folded:
                self.fold(False)
                self.idle_id = GLib.timeout_add(3000, self.back_to_idle)
            elif self.phase == 'error' and self.fix:
                if self.fix == 'retry-audio':
                    send({'action': self.fix, 'audioId': self.click_audio_id})
                else:
                    send({'action': self.fix})
            return True
        self.drag_to(event)
        self.drag = None
        self.drop((event.x_root, event.y_root))
        return True

    def on_hover(self, widget, event):
        # Ignore crossings into child widgets; only real enter/leave of the capsule counts.
        if event.detail == Gdk.NotifyType.INFERIOR:
            return False
        self.hovered = event.type == Gdk.EventType.ENTER_NOTIFY
        self.dim()
        return False

    def dim(self):
        # Idle text recedes; the opaque background keeps whatever is behind from bleeding through.
        for widget in (self.panel, self.grip):
            context = widget.get_style_context()
            if self.hovered or self.drag:
                context.add_class('hover')
            else:
                context.remove_class('hover')

    # ---- state ------------------------------------------------------------------------------------
    def snapshot(self):
        x, y = self.pos
        data = {'phase': self.phase, 'text': self.title.get_text(),
                'detail': self.detail.get_text() if self.detail.get_visible() else '',
                'hint': self.hint.get_text(), 'acceptFocus': self.window.get_accept_focus(),
                'shown': self.window.get_visible(), 'position': {'x': x, 'y': y}, 'draggable': True,
                'edge': self.edge, 'folded': self.folded, 'pendingTextCount': self.pending_count, 'pendingAudioCount': len(self.clips),
                'timer': self.timer.get_text(), 'warning': self.panel.get_style_context().has_class('warning'),
                'meter': [round(level, 2) for level in self.levels], 'history': len(self.history), 'background': self.background}
        if data != self.last_snapshot:
            tmp = HUD_STATE.with_suffix('.tmp')
            tmp.write_text(json.dumps(data, ensure_ascii=False))
            tmp.replace(HUD_STATE)
            self.last_snapshot = data

    def transcribing_hint(self):
        resume = '<b>F9</b> 继续说   ' if self.can_start and not self.full else ''
        keep = self.tasks and self.tasks[-1].get('keep')
        self.hint.set_markup(resume + ('<b>F8</b> 保留录音' if keep else '<b>F8</b> 取消'))

    def set_detail(self):
        text = self.live_detail or self.base_detail
        if self.phase == 'transcribing' and self.full:
            text = ('队列已满，本次未录音' if self.blocked else '队列已满') + ' · ' + (self.limit_reason or '稍后可继续录音')
        elif self.background and self.phase in ('recording', 'transcribing', 'starting'):
            text = f'后台 {self.background} 段' + (' · ' + text if text else '')
        elif self.phase in ('idle', 'done', 'copied', 'cancelled') and not text:
            notes = []
            if self.clips:
                notes.append(f'{len(self.clips)} 段录音待重试')
            if self.pending_count:
                notes.append(f'{self.pending_count} 段文字待插入')
            if self.full:
                notes.insert(0, self.limit_reason or '队列已满')
            elif self.near_limit:
                notes.insert(0, '暂存即将满')
            if notes:
                text = ' · '.join(notes + ['右键查看'])
        context = self.panel.get_style_context()
        if text != self.detail.get_text() or bool(text) != self.detail.get_visible():
            self.detail.set_text(text)
            self.detail.set_visible(bool(text))
            if text:
                context.add_class('has-detail')
            else:
                context.remove_class('has-detail')
            self.event_box.set_tooltip_text(text or None)
            self.window.resize(1, 1)
            GLib.idle_add(self.keep_on_screen)
        self.snapshot()

    def tick(self):
        if self.phase == 'transcribing':
            elapsed = int(time.monotonic() - self.wait_started)
            if elapsed >= 1:
                self.timer.set_text(f'{elapsed // 60:02d}:{elapsed % 60:02d}')
                self.timer.show()
            if elapsed >= 12 and self.base_detail == '正在等待网页返回文字…':
                self.base_detail = '网页还在处理，按 F8 可取消等待'
                self.set_detail()
            if elapsed >= 5 and not self.live_detail and not self.base_detail:
                self.base_detail = '正在等待网页返回文字…'
                self.set_detail()
            return True
        if self.phase != 'recording':
            self.tick_id = 0
            return False
        elapsed = time.monotonic() - self.record_started
        remaining = max(0, self.limit - elapsed)
        timer = f'{int(elapsed) // 60:02d}:{int(elapsed) % 60:02d}'
        new_second = timer != self.timer.get_text()
        if new_second:
            self.timer.set_text(timer)
        context = self.panel.get_style_context()
        warning = remaining <= WARNING_SECONDS
        if warning and not context.has_class('warning'):
            context.add_class('warning')
            self.base_detail = f'快到 {round(self.limit / 60)} 分钟上限，到时会自动结束并转写'
            self.set_detail()
        if elapsed >= HINT_SECONDS or warning:
            left = int(remaining + 0.999)
            self.hint.set_text(f'剩余 {left // 60}:{left % 60:02d}')
        # Let the meter fall back when no level arrives (e.g. meter unavailable).
        self.levels = self.levels[1:] + [self.levels[-1] * 0.6]
        self.draw_meter()
        if new_second:
            self.snapshot()
        return True

    def on_level(self, value):
        if self.phase == 'recording':
            self.levels = self.levels[1:] + [max(0.0, min(1.0, value))]
            self.draw_meter()

    def draw_meter(self):
        for bar, level in zip(self.bars, self.levels):
            bar.set_size_request(3, 3 + int(11 * min(1.0, (level / 0.5) ** 0.6)))

    def back_to_idle(self):
        self.idle_id = 0
        self.update({'phase': 'idle'})
        return False

    def update(self, message):
        phase = message.get('phase', 'idle')
        if phase not in PHASES:
            phase = 'error'
        status = (message.get('status') or '').strip()
        changed = phase != self.phase
        entering_recording = phase == 'recording' and changed
        context = self.panel.get_style_context()
        context.remove_class(self.phase)
        context.add_class(phase)
        if phase != 'recording':
            context.remove_class('warning')
        if message.get('limitMs'):
            self.limit = message['limitMs'] / 1000
        if changed:
            context.remove_class('input-warning')
            self.live_detail = ''
        self.phase = phase
        self.blocked = bool(message.get('blocked'))
        self.can_start = bool(message.get('canStart'))
        self.background = message.get('background', self.background)
        title, keys, linger = PHASES[phase]
        if phase == 'done' and status in ('已填入原网页。', '已填入原输入框。'):
            title = status.rstrip('。')
        if phase == 'done' and status.startswith('已请求粘贴'):
            title = '已请求粘贴，请核对'
        self.title.set_text(title)
        recording = phase == 'recording'
        if entering_recording:
            self.record_started = time.monotonic() - message.get('elapsedMs', 0) / 1000
            self.levels = [0.0] * BAR_COUNT
            self.draw_meter()
            self.timer.set_text('00:00')
        if phase == 'transcribing' and changed:
            self.wait_started = time.monotonic()
            self.timer.set_text('00:00')
        self.timer.set_visible(recording)
        self.meter.set_visible(recording)
        if (recording or phase == 'transcribing') and not self.tick_id:
            self.tick_id = GLib.timeout_add(250, self.tick)
        self.fix = message.get('fix') if phase == 'error' else None
        if phase == 'error' and message.get('retryInsert'):
            linger = 0
            self.hint.set_markup('<b>F8</b> 重新插入   点击复制')
        elif phase == 'error' and message.get('retryAudio'):
            linger = 0
            if self.fix == 'review-draft':
                self.fix = 'open-backend'
                self.hint.set_text('点击查看听写页')
                message['detail'] = '录音已保留。请核对并处理听写页内容，再切回目标框按 F8'
            elif self.fix == 'focus-target':
                self.fix = None
                self.hint.set_markup('切回目标框按 <b>F8</b>')
                message['detail'] = '录音已保留，请先离开专用听写页'
            else:
                self.fix = 'retry-audio'
                self.click_audio_id = message.get('audioId')
                self.hint.set_markup('选好输入框，点击或按 <b>F8</b> 重试')
                message['detail'] = status + ' 录音已保留。右键可查看待处理录音。'
        elif self.fix in FIX_HINTS:
            self.hint.set_text(FIX_HINTS[self.fix])
        elif phase == 'transcribing':
            self.transcribing_hint()
        elif changed or not recording:
            self.hint.set_markup('   '.join(f'<b>{k}</b> {GLib.markup_escape_text(t)}' for k, t in keys))
        if phase in BUSY:
            self.spinner.start()
            self.indicator.set_visible_child_name('spinner')
        else:
            self.spinner.stop()
            if phase in ICONS:
                self.icon.set_from_icon_name(ICONS[phase], Gtk.IconSize.MENU)
                self.indicator.set_visible_child_name('icon')
            else:
                self.indicator.set_visible_child_name('dot')
        # A repeated recording status keeps the limit warning; otherwise take the new detail.
        # An explicit detail shows in any phase; without one only failure reasons are shown.
        if not (recording and not changed and 'detail' not in message):
            self.base_detail = (message.get('detail') or '').strip() or (
                status if phase in ['error', 'cancelled'] and status not in REDUNDANT else '')
        if self.idle_id:
            GLib.source_remove(self.idle_id)
            self.idle_id = 0
        if self.edge and phase in ('done', 'copied', 'cancelled') and not self.base_detail:
            linger = 1
        if linger:
            self.idle_id = GLib.timeout_add(int(linger * 1000), self.back_to_idle)
        self.dim()
        if phase == 'idle' and self.settings.get('autoHide') and not self.drag:
            self.window.hide()
        else:
            if not self.drag or phase != 'idle':
                if not self.window.get_visible():
                    # Restore the saved side before mapping, without flashing a full window.
                    self.stack.show_all()
                self.fold(bool(self.edge) and phase == 'idle')
            self.window.show_all()
        self.set_detail()

    def on_message(self, message):
        kind = message.get('type')
        if kind == 'level':
            self.on_level(float(message.get('value') or 0))
        elif kind == 'detail':
            context = self.panel.get_style_context()
            if message.get('inputWarning'):
                context.add_class('input-warning')
            else:
                context.remove_class('input-warning')
            self.live_detail = (message.get('text') or '').strip()
            self.set_detail()
        elif kind == 'menu':
            settings = message.get('settings') or {}
            hide_changed = bool(settings.get('autoHide')) != bool(self.settings.get('autoHide'))
            self.clips = message.get('clips') or []
            self.tasks = message.get('tasks') or []
            self.background = message.get('background', 0)
            self.full = bool(message.get('full'))
            self.near_limit = bool(message.get('nearLimit'))
            self.limit_reason = message.get('limitReason', '')
            self.pending_count = message.get('pendingTextCount', 0)
            style = self.grip.get_style_context()
            for name, enabled in [('pending', self.pending_count or self.clips), ('full', self.full or self.near_limit)]:
                (style.add_class if enabled else style.remove_class)(name)
            if not self.full:
                self.blocked = False
            if self.phase == 'transcribing':
                self.transcribing_hint()
            self.history = message.get('history') or []
            self.settings = settings
            # Build a stable snapshot on right-click. Updates cannot move a row
            # under the pointer, and every action is rechecked by id in the daemon.
            self.set_detail()
            if hide_changed and self.phase == 'idle':
                self.update({'phase': 'idle'})
            self.snapshot()
        else:
            self.update(message)


def main():
    capsule = Capsule()
    buffer = b''

    def on_input(fd, condition):
        nonlocal buffer
        chunk = os.read(fd, 65536) if condition & GLib.IO_IN else b''
        if not chunk:
            capsule.window.hide()
            capsule.snapshot()
            Gtk.main_quit()
            return False
        buffer += chunk
        *lines, buffer = buffer.split(b'\n')
        for line in lines:
            try:
                capsule.on_message(json.loads(line))
            except ValueError:
                pass
        return True

    GLib.io_add_watch(sys.stdin.fileno(), GLib.PRIORITY_DEFAULT, GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, on_input)
    capsule.update({'phase': 'idle'})
    Gtk.main()


if __name__ == '__main__':
    main()
