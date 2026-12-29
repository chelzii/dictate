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
                         jobs=0, solid=False)
        self.page_ready = False
        self.sized = False
        self.theme = None          # (id, options) currently requested from the page
        self.failed_themes = set()  # themes whose files failed to load stay on the default until restart
        self.render_id = 0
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
        # The web view draws the theme. It never takes focus or pointer input: the event box above
        # it owns dragging, clicks and the menu.
        content = WebKit2.UserContentManager()
        content.register_script_message_handler('dictate')
        content.connect('script-message-received::dictate', self.on_page_message)
        web = self.web = WebKit2.WebView.new_with_user_content_manager(content)
        web.set_can_focus(False)
        web.set_background_color(Gdk.RGBA(0, 0, 0, 0))
        web.get_settings().set_allow_file_access_from_file_urls(True)
        web.set_size_request(1, 1)
        self.view['solid'] = not composited
        # Let the stack clip the page instead of squeezing it down to grip width.
        wrap = Gtk.Box()
        wrap.pack_start(web, True, True, 0)
        self.stack.add_named(wrap, 'panel')
        self.grip = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.grip.set_name('grip')
        self.grip_line = Gtk.Box()
        self.grip_line.set_name('grip-line')
        self.grip_line.set_halign(Gtk.Align.CENTER)
        self.grip_line.set_valign(Gtk.Align.CENTER)
        self.grip.pack_start(self.grip_line, True, True, 0)
        self.stack.add_named(self.grip, 'grip')
        web.load_uri(HOST_PAGE.as_uri())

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
        self.menu.append(self.theme_menu())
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

    def theme_menu(self):
        """主题 ► every theme, then the current theme's own choices (e.g. colour, pet)."""
        themes = discover_themes(THEME_DIRS)
        spec = themes.get(self.settings.get('theme')) or themes[DEFAULT_THEME]
        current = spec['id']
        saved = self.settings.get('themeOptions') or {}
        chosen = theme_options(spec, saved.get(current) or {})
        entry = Gtk.MenuItem(label=f"主题 · {spec['name']}")
        menu = Gtk.Menu()
        menu.get_style_context().add_class('dictate-menu')
        entry.set_submenu(menu)

        def radio(group, label, active, message):
            item = Gtk.RadioMenuItem.new_with_label_from_widget(group, label)
            item.set_active(active)
            item.connect('toggled', lambda e: e.get_active() and send(message))
            menu.append(item)
            return group or item

        group = None
        for theme_id, theme in themes.items():
            group = radio(group, theme['name'], theme_id == current, {'action': 'setting', 'key': 'theme', 'value': theme_id})
        for option in spec.get('options', []):
            menu.append(Gtk.SeparatorMenuItem())
            title = Gtk.MenuItem(label=option['label'])
            title.set_sensitive(False)
            menu.append(title)
            group = None
            for key, label in option['choices']:
                value = {**saved, current: {**chosen, option['key']: key}}
                group = radio(group, label, chosen[option['key']] == key,
                              {'action': 'setting', 'key': 'themeOptions', 'value': value})
        return entry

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
                size = self.web.get_preferred_size().natural_size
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
        # Idle text recedes unless the pointer is on the capsule.
        hover = bool(self.hovered or self.drag)
        context = self.grip.get_style_context()
        (context.add_class if hover else context.remove_class)('hover')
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
                self.web.set_size_request(width, height)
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
                'shown': self.window.get_visible(), 'position': {'x': x, 'y': y}, 'draggable': True,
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
            self.event_box.set_tooltip_text(text or None)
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
        view.update(phase=phase, title=title, busy=phase in BUSY, jobs=max(1, len(self.tasks)) if phase == 'transcribing' else 0)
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
                if not self.window.get_visible():
                    # Restore the saved side before mapping, without flashing a full window.
                    self.stack.show_all()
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
            style = self.grip.get_style_context()
            for name, enabled in [('pending', self.pending_count or self.clips), ('full', self.full or self.near_limit)]:
                (style.add_class if enabled else style.remove_class)(name)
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
