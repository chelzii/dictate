#!/usr/bin/env python3
"""Movable dictation status capsule; it never accepts keyboard focus.

Input (JSON lines on stdin, from daemon.py):
  {"phase", "status", "detail"?, "fix"?, "limitMs"?}   status update
  {"type": "level", "value": 0..1}                       microphone peak while recording
  {"type": "detail", "text"}                             replace the live detail line
  {"type": "menu", "history": [...], "settings": {...}}  right-click menu state
Output (JSON lines on stdout): {"action": "sleep" | "copy" | "open-backend" | "setting", ...}
Its visible state is mirrored to hud-status.json for the acceptance tests.

The window, dragging, docking and the menu are GTK. What the capsule shows is computed here as a
small view model and drawn by the selected theme inside a transparent WebKit view (see dictate/web/host.js).
Themes are folders described in dictate/theming.py.
"""
import html
import json
import os
import re
import sys
import time
from .paths import CACHE, CONFIG
from ...theming import BUILTIN_THEMES, DEFAULT_THEME, HOST_PAGE, discover_themes, theme_options

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
gi.require_version('WebKit2', '4.1')
from gi.repository import Gdk, GLib, Gtk, WebKit2

CACHE.mkdir(parents=True, exist_ok=True)
HUD_STATE = CACHE / 'hud-status.json'
POSITION_FILE = CACHE / 'floating-position.json'
THEME_DIRS = [BUILTIN_THEMES, CONFIG / 'themes']   # a user folder replaces a built-in theme of the same id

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
FIX_HINTS = {'open-backend': '点击处理', 'copy': '点击复制'}
HISTORY_TAGS = {'cancelled': '［已取消］', 'residue': '［后台残留］',
                'pending': '［待插入］', 'resolved': '［已处理］', 'candidate': '［未确认］'}
# Status texts that only repeat the title are not shown as a detail line.
REDUNDANT = {'听写已取消。', '文字已填入原输入框。'}
HINT_SECONDS = 4          # key hints first, then the remaining time
WARNING_SECONDS = 60
BAR_COUNT = 14            # level history handed to themes; the classic meter shows the last five
SNAP = 18                 # GTK logical pixels from the work area
EDGES = ('left', 'right', 'top', 'bottom')

CSS = '''
window {background-color:transparent;}
window.solid {background-color:#1d1f25;}
menu.dictate-menu menuitem {padding:6px 12px;}
menu.dictate-menu menuitem label {
  font-family:"Noto Sans CJK SC","Source Han Sans SC","WenQuanYi Micro Hei",sans-serif;
  font-size:15px;font-weight:500;font-stretch:normal;font-style:normal;
}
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


def plain(markup):
    return html.unescape(re.sub('<[^>]+>', '', markup))


class Frame(Gtk.EventBox):
    """Asks for exactly the size the theme page reported. A WebKit view on its own keeps
    requesting the largest size it ever had, so the window would never shrink back."""
    def __init__(self):
        super().__init__()
        self.set_visible_window(False)
        self.size = (1, 1)

    def set_size(self, width, height):
        if (width, height) != self.size:
            self.size = (width, height)
            self.queue_resize()

    def do_get_preferred_width(self):
        return self.size[0], self.size[0]

    def do_get_preferred_height(self):
        return self.size[1], self.size[1]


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
        # What the theme draws. Text is decided here so every theme shows the same guidance.
        self.view = dict(phase='idle', title='', hint='', detail='', timer='', timerShown=False, warning=False,
                         inputWarning=False, busy=False, hover=False, level=0.0, levels=self.levels, progress=0.0,
                         jobs=0, solid=False, hintImportant=False, edge=None, folded=False, pending=False, full=False)
        self.page_ready = False
        self.sized = False
        self.theme = None          # (id, options) currently requested from the page
        self.failed_themes = set()  # themes whose files failed to load stay on the default until restart
        self.render_id = 0
        self.history = []
        self.settings = {}
        self.drag = None
        self.hovered = False
        self.pos = (0, 0)          # window position
        self.box = (0, 0, 1, 1)    # capsule (or handle) rectangle inside the window, from the page
        self.spot = None           # undocked capsule position
        self.settled = None        # (position, size) already re-requested after a configure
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
            if saved.get('edge') in EDGES:
                self.edge = saved['edge']
                self.anchor = self.saved_position
        except (OSError, ValueError, KeyError, TypeError):
            self.saved_position = None
        # A docked panel starts as its handle, so it never flashes the full capsule first.
        self.folded = bool(self.edge)
        self.view.update(edge=self.edge, folded=self.folded)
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
        box.set_above_child(True)  # The web view has its own GDK window.
        w.add(box)
        box.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                       | Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.ENTER_NOTIFY_MASK
                       | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        # The window wraps what the theme shows, so hidden space cannot eat clicks or cover a second screen.
        self.frame = Frame()
        box.add(self.frame)
        # The web view draws the theme, including the folded handle and the slide between the two. It never takes focus or pointer input: the event box above
        # it owns dragging, clicks and the menu.
        content = WebKit2.UserContentManager()
        content.register_script_message_handler('dictate')
        content.connect('script-message-received::dictate', self.on_page_message)
        web = self.web = WebKit2.WebView.new_with_user_content_manager(content)
        web.set_can_focus(False)
        web.set_background_color(Gdk.RGBA(0, 0, 0, 0))
        web.get_settings().set_allow_file_access_from_file_urls(True)
        self.view['solid'] = not composited
        self.frame.add(web)
        web.load_uri(HOST_PAGE.as_uri())

        box.connect('button-press-event', self.on_press)
        box.connect('motion-notify-event', self.on_motion)
        box.connect('button-release-event', self.on_release)
        box.connect('enter-notify-event', self.on_hover)
        box.connect('leave-notify-event', self.on_hover)
        w.connect('realize', lambda *_: self.set_cursor('grab'))
        w.connect('size-allocate', self.on_size)
        w.connect('configure-event', self.on_configure)
        screen.connect('monitors-changed', lambda *_: GLib.idle_add(self.keep_on_screen))
        self.menu = Gtk.Menu()
        self.menu.get_style_context().add_class('dictate-menu')

    def build_menu(self):
        """A snapshot built on right-click: 待办 (only when something waits), copy, recent
        transcripts, 外观, 设置 and close. Every action is rechecked by id in the daemon."""
        for child in self.menu.get_children():
            self.menu.remove(child)

        def submenu(parent, label, markup=False):
            entry = Gtk.MenuItem(label=label)
            if markup:
                entry.get_child().set_markup(label)
            child = Gtk.Menu()
            child.get_style_context().add_class('dictate-menu')
            entry.set_submenu(child)
            parent.append(entry)
            return child

        def action(parent, label, run, sensitive=True):
            entry = Gtk.MenuItem(label=label)
            entry.set_sensitive(sensitive)
            entry.connect('activate', lambda *_: send(run) if isinstance(run, dict) else run())
            parent.append(entry)

        def heading(parent, label):
            entry = Gtk.MenuItem(label=label)
            entry.set_sensitive(False)
            parent.append(entry)

        def check(parent, label, key, default=False):
            entry = Gtk.CheckMenuItem(label=label)
            entry.set_active(bool(self.settings.get(key, default)))
            entry.connect('toggled', lambda e: send({'action': 'setting', 'key': key, 'value': e.get_active()}))
            parent.append(entry)

        waiting = [h for h in self.history if h.get('tag') in ('pending', 'candidate')]
        pending = [h for h in waiting if h.get('tag') == 'pending']
        count = len(self.tasks) + len(self.clips) + len(waiting)
        if count:
            todo = submenu(self.menu, f'<span foreground="#ffc469">●</span>  待办（{count}）', markup=True)
            groups = []
            if self.tasks:
                groups.append(('正在处理', [(f"{task['at']}  {task['stage']}", [
                    ('保留录音，停止等待' if task.get('keep') else '取消这段',
                     {'action': 'cancel-job', 'sessionId': task['id']}, task['cancellable'])]) for task in self.tasks]))
            if self.clips:
                idle = self.phase not in BUSY and self.phase != 'recording'
                rows = []
                for clip in self.clips:
                    minutes, seconds = divmod(clip['seconds'], 60)
                    duration = '不足 1 秒 · 可能误触' if clip.get('short') else f'{minutes}:{seconds:02}'
                    rows.append((f"{clip['at']}  {duration}  {clip['reason'][:14]}", [
                        ('重试到当前输入框', {'action': 'retry-audio', 'audioId': clip['id']}, not clip['busy'] and idle),
                        ('删除这段录音', {'action': 'discard-audio', 'audioId': clip['id']}, not clip['busy'])]))
                groups.append(('待重试录音', rows))
            if waiting:
                rows = []
                for entry in waiting:
                    actions = [('复制', {'action': 'copy', 'id': entry['id']}, True)]
                    if entry['tag'] == 'pending':
                        actions.append(('标记已处理', {'action': 'resolve-text', 'id': entry['id']}, True))
                    # Inside 待插入文字 only the unconfirmed ones need a tag.
                    tag = HISTORY_TAGS[entry['tag']] if entry['tag'] == 'candidate' else ''
                    rows.append((f"{entry['at']}  {tag}{entry['text'][:22]}", actions))
                groups.append(('待插入文字', rows))
            for index, (title, rows) in enumerate(groups):
                if index:
                    todo.append(Gtk.SeparatorMenuItem())
                heading(todo, title)
                for label, actions in rows:
                    row = submenu(todo, label)
                    for text, run, sensitive in actions:
                        action(row, text, run, sensitive)
            self.menu.append(Gtk.SeparatorMenuItem())
        # 复制上次结果 means the last pasted transcript; cancelled ones are only listed below.
        latest = next((h['id'] for h in self.history if not h.get('tag')), None)
        action(self.menu, '复制上次结果', {'action': 'copy', 'id': latest}, latest is not None)
        recent_entries = [entry for entry in self.history if entry.get('tag') != 'pending']
        recent = submenu(self.menu, '最近转写')
        for entry in recent_entries:
            text = ' '.join(entry['text'].split())
            short = text if len(text) <= 22 else text[:22] + '…'
            action(recent, f"{entry['at']}  {HISTORY_TAGS.get(entry.get('tag'), '')}{short}", {'action': 'copy', 'id': entry['id']})
        recent.get_attach_widget().set_sensitive(bool(recent_entries))
        self.menu.append(Gtk.SeparatorMenuItem())
        self.appearance_menu(submenu(self.menu, '外观'))
        settings = submenu(self.menu, '设置')
        check(settings, '按下 F9 立即录音', 'instantMic', True)
        check(settings, '只复制，不自动粘贴', 'copyOnly')
        check(settings, '停顿 3 秒自动结束', 'autoStopOnPause')
        check(settings, '提示音', 'sounds')
        settings.append(Gtk.SeparatorMenuItem())
        action(settings, '打开听写专用页（排查用）', {'action': 'open-backend'})
        self.menu.append(Gtk.SeparatorMenuItem())
        action(self.menu, '关闭听写（清空暂存录音和文字）' if self.clips or pending else '关闭听写', self.close_dictation)
        self.menu.show_all()

    def appearance_menu(self, menu):
        """外观: every theme, the current theme's own choices (e.g. colour, pet), auto-hide."""
        themes = discover_themes(THEME_DIRS)
        spec = themes.get(self.settings.get('theme')) or themes[DEFAULT_THEME]
        current = spec['id']
        saved = self.settings.get('themeOptions') or {}
        chosen = theme_options(spec, saved.get(current) or {})

        def radio(group, label, active, message):
            item = Gtk.RadioMenuItem.new_with_label_from_widget(group, label)
            item.set_active(active)
            item.connect('toggled', lambda e: e.get_active() and send(message))
            menu.append(item)
            return group or item

        def heading(label):
            item = Gtk.MenuItem(label=label)
            item.set_sensitive(False)
            menu.append(item)

        heading('主题')
        group = None
        for theme_id, theme in themes.items():
            group = radio(group, theme['name'], theme_id == current, {'action': 'setting', 'key': 'theme', 'value': theme_id})
        for option in spec.get('options', []):
            menu.append(Gtk.SeparatorMenuItem())
            heading(option['label'])
            group = None
            for key, label in option['choices']:
                value = {**saved, current: {**chosen, option['key']: key}}
                group = radio(group, label, chosen[option['key']] == key,
                              {'action': 'setting', 'key': 'themeOptions', 'value': value})
        menu.append(Gtk.SeparatorMenuItem())
        hide = Gtk.CheckMenuItem(label='空闲时自动隐藏')
        hide.set_active(bool(self.settings.get('autoHide')))
        hide.connect('toggled', lambda e: send({'action': 'setting', 'key': 'autoHide', 'value': e.get_active()}))
        menu.append(hide)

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

    def capsule(self):
        """Top-left of the capsule on screen: the window position plus where the page put it."""
        bx, by, _, _ = self.box
        return self.pos[0] + bx, self.pos[1] + by

    def place(self):
        # Docking and the saved spot refer to the capsule (or handle). The window around it may
        # also hold the note bubble, so it is moved to keep the capsule where it belongs.
        bx, by, bw, bh = self.box
        if self.edge:
            x, y = bounded(self.workarea(*self.anchor), *self.anchor, bw, bh, self.edge)
        else:
            if self.spot is None:
                area = self.window.get_display().get_primary_monitor().get_workarea()
                self.spot = self.saved_position or (area.x + (area.width - bw) // 2, area.y + area.height - bh - 60)
            x, y = bounded(self.workarea(*self.spot), *self.spot, bw, bh)
        self.move_to((x - bx, y - by))
        self.positioned = True

    def on_size(self, window, allocation):
        if not self.drag:
            previous = self.pos
            self.place()
            if self.pos != previous:
                self.snapshot()

    def on_configure(self, window, event):
        # The window manager keeps windows on screen: a move asked for while the window still had
        # its larger size (e.g. the docked capsule folding into its handle) can be pushed back and
        # then kept after the shrink. Once a configure arrives, check where it ended up.
        if self.positioned and not self.drag:
            GLib.idle_add(self.settle_position)
        return False

    def settle_position(self):
        gdk = self.window.get_window()
        if gdk and not self.drag:
            key = (self.pos, tuple(self.window.get_size()))
            if tuple(gdk.get_origin()[1:]) != self.pos and key != self.settled:
                self.settled = key      # one retry per position and size, never a tug of war
                self.window.move(*self.pos)
        return False

    def keep_on_screen(self):
        if not self.drag:
            self.place()
            self.snapshot()
        return False

    def fold(self, folded):
        # The page swaps capsule and handle and reports the new size; placement follows on_size.
        self.folded = folded
        if (self.view['folded'], self.view['edge']) != (folded, self.edge):
            self.view.update(folded=folded, edge=self.edge)
            self.render()
        GLib.idle_add(self.keep_on_screen)

    def drop(self, pointer):
        area = self.workarea(*pointer)
        x, y = self.capsule()
        _, _, width, height = self.box
        self.edge = edge_at(area, x, y, width, height, pointer)
        self.view['edge'] = self.edge
        self.render()
        if self.edge:
            # Store a point inside the chosen monitor, even along a shared screen boundary.
            self.anchor = bounded(area, x + width // 2, y + height // 2, 1, 1, self.edge)
            saved = dict(x=self.anchor[0], y=self.anchor[1], edge=self.edge)
        else:
            self.anchor = None
            self.spot = (x, y)
            saved = dict(x=x, y=y)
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
        self.drag = (event.x_root, event.y_root, *self.capsule())
        self.set_cursor('grabbing')
        return True

    def drag_to(self, event):
        px, py, x, y = self.drag
        bx, by, bw, bh = self.box
        area = self.workarea(event.x_root, event.y_root)
        x, y = bounded(area, x + event.x_root - px, y + event.y_root - py, bw, bh)
        self.move_to((x - bx, y - by))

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
        # Idle text recedes unless the pointer is on the capsule.
        hover = bool(self.hovered or self.drag)
        if self.view['hover'] != hover:
            self.view['hover'] = hover
            self.render()

    # ---- theme page -------------------------------------------------------------------------------
    def on_page_message(self, _manager, result):
        value = result.get_js_value() if hasattr(result, 'get_js_value') else result
        message = json.loads(value.to_json(0))
        kind = message.get('type')
        if kind == 'ready':
            self.page_ready = True
            self.theme = None
            self.apply_theme()
            self.render()
        elif kind == 'size':
            width, height = int(message['width']), int(message['height'])
            if width and height:
                self.box = tuple(int(v) for v in message['box'])
                self.frame.set_size(width, height)
                self.window.resize(1, 1)
                if not self.sized:
                    self.sized = True
                    self.show_state()
                GLib.idle_add(self.keep_on_screen)
        elif kind == 'theme-error':
            print(f"theme {message.get('id')} failed: {message.get('message')}", file=sys.stderr, flush=True)
            if message.get('id') != DEFAULT_THEME:
                self.failed_themes.add(message.get('id'))
                self.apply_theme()

    def apply_theme(self):
        if not self.page_ready:
            return
        themes = discover_themes(THEME_DIRS)
        wanted = self.settings.get('theme')
        spec = themes.get(wanted if wanted not in self.failed_themes else DEFAULT_THEME) or themes[DEFAULT_THEME]
        options = theme_options(spec, (self.settings.get('themeOptions') or {}).get(spec['id']) or {})
        if self.theme == (spec['id'], options):
            return
        self.theme = (spec['id'], options)
        self.call_page('setTheme', dict(id=spec['id'], base=spec['base'], scripts=spec.get('scripts', []),
                                        styles=spec.get('styles', []), options=options))

    def call_page(self, name, payload):
        script = f'dictate.{name}({json.dumps(payload, ensure_ascii=False)})'
        self.web.evaluate_javascript(script, -1, None, None, None, None, None)

    def render(self):
        """Coalesce view changes into one page update per main-loop turn."""
        if not self.render_id:
            self.render_id = GLib.idle_add(self.flush_render)

    def flush_render(self):
        self.render_id = 0
        if self.page_ready:
            self.call_page('render', self.view)
        return False

    # ---- state ------------------------------------------------------------------------------------
    def snapshot(self):
        x, y = self.pos
        view = self.view
        data = {'phase': self.phase, 'text': view['title'], 'detail': view['detail'],
                'hint': plain(view['hint']), 'acceptFocus': self.window.get_accept_focus(),
                'shown': self.window.get_visible(), 'position': {'x': x, 'y': y}, 'box': list(self.box), 'draggable': True,
                'edge': self.edge, 'folded': self.folded, 'pendingTextCount': self.pending_count, 'pendingAudioCount': len(self.clips),
                'timer': view['timer'], 'warning': view['warning'], 'theme': self.theme and self.theme[0],
                'meter': [round(level, 2) for level in self.levels[-5:]], 'history': len(self.history), 'background': self.background}
        if data != self.last_snapshot:
            tmp = HUD_STATE.with_suffix('.tmp')
            tmp.write_text(json.dumps(data, ensure_ascii=False))
            tmp.replace(HUD_STATE)
            self.last_snapshot = data

    def transcribing_hint(self):
        resume = '<b>F9</b> 继续说   ' if self.can_start and not self.full else ''
        keep = self.tasks and self.tasks[-1].get('keep')
        self.set_hint(resume + ('<b>F8</b> 保留录音' if keep else '<b>F8</b> 取消'))

    def set_hint(self, markup):
        """Key hints use a tiny subset of markup: escaped text and <b> around key names."""
        if self.view['hint'] != markup:
            self.view['hint'] = markup
            self.render()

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
        if text != self.view['detail']:
            self.view['detail'] = text
            self.render()
        self.snapshot()

    def tick(self):
        view = self.view
        if self.phase == 'transcribing':
            elapsed = int(time.monotonic() - self.wait_started)
            if elapsed >= 1:
                view.update(timer=f'{elapsed // 60:02d}:{elapsed % 60:02d}', timerShown=True)
                self.render()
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
        new_second = timer != view['timer']
        view.update(timer=timer, progress=min(1.0, elapsed / self.limit))
        warning = remaining <= WARNING_SECONDS
        if warning and not view['warning']:
            view['warning'] = True
            self.base_detail = f'快到 {round(self.limit / 60)} 分钟上限，到时会自动结束并转写'
            self.set_detail()
        if elapsed >= HINT_SECONDS or warning:
            left = int(remaining + 0.999)
            self.set_hint(f'剩余 {left // 60}:{left % 60:02d}')
        # Let the meter fall back when no level arrives (e.g. meter unavailable).
        self.push_level(self.levels[-1] * 0.6)
        if new_second:
            self.snapshot()
        return True

    def on_level(self, value):
        if self.phase == 'recording':
            self.push_level(max(0.0, min(1.0, value)))

    def push_level(self, value):
        self.levels = self.levels[1:] + [value]
        self.view.update(levels=self.levels, level=value)
        self.render()

    def back_to_idle(self):
        self.idle_id = 0
        self.update({'phase': 'idle'})
        return False

    def update(self, message):
        view = self.view
        phase = message.get('phase', 'idle')
        if phase not in PHASES:
            phase = 'error'
        status = (message.get('status') or '').strip()
        changed = phase != self.phase
        entering_recording = phase == 'recording' and changed
        if phase != 'recording':
            view['warning'] = False
        if message.get('limitMs'):
            self.limit = message['limitMs'] / 1000
        if changed:
            view['inputWarning'] = False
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
        recording = phase == 'recording'
        view.update(phase=phase, title=title, busy=phase in BUSY, hintImportant=phase == 'error', jobs=max(1, len(self.tasks)) if phase == 'transcribing' else 0)
        if entering_recording:
            self.record_started = time.monotonic() - message.get('elapsedMs', 0) / 1000
            self.levels = [0.0] * BAR_COUNT
            view.update(levels=self.levels, level=0.0, timer='00:00', progress=0.0)
        if phase == 'transcribing' and changed:
            self.wait_started = time.monotonic()
            view['timer'] = '00:00'
        view['timerShown'] = recording
        if (recording or phase == 'transcribing') and not self.tick_id:
            self.tick_id = GLib.timeout_add(250, self.tick)
        self.fix = message.get('fix') if phase == 'error' else None
        if phase == 'error' and message.get('retryInsert'):
            linger = 0
            self.set_hint('<b>F8</b> 重新插入   点击复制')
        elif phase == 'error' and message.get('retryAudio'):
            linger = 0
            if self.fix == 'review-draft':
                self.fix = 'open-backend'
                self.set_hint('点击查看听写页')
                message['detail'] = '录音已保留。请核对并处理听写页内容，再切回目标框按 F8'
            elif self.fix == 'focus-target':
                self.fix = None
                self.set_hint('切回目标框按 <b>F8</b>')
                message['detail'] = '录音已保留，请先离开专用听写页'
            else:
                self.fix = 'retry-audio'
                self.click_audio_id = message.get('audioId')
                self.set_hint('选好输入框，点击或按 <b>F8</b> 重试')
                message['detail'] = status + ' 录音已保留。右键可查看待处理录音。'
        elif self.fix in FIX_HINTS:
            self.set_hint(FIX_HINTS[self.fix])
        elif phase == 'transcribing':
            self.transcribing_hint()
        elif changed or not recording:
            self.set_hint('   '.join(f'<b>{k}</b> {html.escape(t)}' for k, t in keys))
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
        self.render()
        self.show_state()
        self.set_detail()

    def show_state(self):
        # The window maps once the theme has drawn, so it never flashes empty.
        if not self.sized:
            return
        if self.phase == 'idle' and self.settings.get('autoHide') and not self.drag:
            self.window.hide()
        else:
            if not self.drag or self.phase != 'idle':
                self.fold(bool(self.edge) and self.phase == 'idle')
            self.window.show_all()

    def on_message(self, message):
        kind = message.get('type')
        if kind == 'level':
            self.on_level(float(message.get('value') or 0))
        elif kind == 'detail':
            self.view['inputWarning'] = bool(message.get('inputWarning'))
            self.live_detail = (message.get('text') or '').strip()
            self.render()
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
            self.view.update(pending=bool(self.pending_count or self.clips), full=self.full or self.near_limit)
            self.render()
            if not self.full:
                self.blocked = False
            if self.phase == 'transcribing':
                self.view['jobs'] = max(1, len(self.tasks))
                self.transcribing_hint()
            self.history = message.get('history') or []
            self.settings = settings
            self.apply_theme()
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
