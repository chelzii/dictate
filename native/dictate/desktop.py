"""Bind one desktop text control per dictation, without moving focus or the clipboard.

Use the system Python for GI, just like the GTK overlay. A slow accessibility
provider must not block the daemon from draining the microphone at key-down.
"""
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from .config import GTK_PYTHON


class DesktopEditor:
    def __init__(self, pid, wechat):
        self.ready = None
        self.pid = pid
        self.updates = []
        self.proc = subprocess.Popen(
            [GTK_PYTHON, '-m', 'dictate.desktop', str(pid), 'wechat' if wechat else 'desktop'],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)

    @classmethod
    def capture(cls, display, target):
        from Xlib import X, error
        xid = target.get('window') or target.get('focus')
        if not xid or xid <= 1:
            return None
        try:
            window = display.create_resource_object('window', xid)
            kind = (window.get_wm_class() or ('', ''))[-1].lower()
            prop = window.get_full_property(display.intern_atom('_NET_WM_PID'), X.AnyPropertyType)
            if not prop or not isinstance(kind, str):
                return None
            pid = int(prop.value[0])
            app = Path('/proc', str(pid), 'comm').read_text().strip().lower()
            # Browsers use the extension's document and site permission checks.
            if app in ('chrome', 'chromium', 'firefox', 'msedge', 'brave') or kind in ('google-chrome', 'chromium'):
                return None
            return cls(pid, app in ('wechat', 'weixin') or kind in ('wechat', 'weixin'))
        except (OSError, error.XError, IndexError, ValueError):
            return None

    def fileno(self):
        if self.ready is None:
            return self.proc.stdout.fileno()

    def read_ready(self):
        self.ready = self.proc.stdout.read(1) == b'1'

    def hint(self):
        if self.ready is None:
            return '正在定位桌面输入框…'
        return '已记住桌面输入位置，可以切换窗口' if self.ready else '未绑定桌面输入框，转写后请选中目标按 F8'

    def insert(self, text):
        if self.ready is False:
            raise ValueError('未能确认原输入框。请选中目标后按 F8。')
        try:
            result, _ = self.proc.communicate(json.dumps([text,self.updates],ensure_ascii=False).encode(), timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            result = b''
        if self.ready is None:
            result = result[1:]  # capture acknowledgement not consumed yet
        if not result.startswith(b'ok:'):
            raise ValueError('原输入框、内容或会话已变化，或无法确认写入。请核对后按 F8。')

        return self.pid, result[3:].decode()

    def close(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()
        self.proc.stdin.close()
        self.proc.stdout.close()


# The code below runs only in the per-recording helper.
def has(node, state):
    return node.get_state_set().contains(state)


def controls(root, deadline):
    """Search visible controls. Never walk message contents, web documents or table cells."""
    stack = [root]
    while stack:
        if time.monotonic() >= deadline:
            raise TimeoutError
        node = stack.pop()
        if not node or not has(node, State.SHOWING):
            continue
        yield node
        if node.get_role() in (Role.TEXT, Role.ENTRY, Role.PASSWORD_TEXT, Role.LABEL,
                               Role.DOCUMENT_WEB, Role.LIST, Role.TABLE, Role.TREE, Role.MENU_BAR):
            continue
        for i in range(min(128, node.get_child_count()) - 1, -1, -1):
            stack.append(node.get_child_at_index(i))


def conversation(frame, editor):
    # Linux WeChat reuses its composer. Check both its recipient label and the
    # selected chat row. Its list also contains volatile previews, never store them.
    title = editor.get_name()
    if not title or not has(editor, State.MULTI_LINE):
        return None
    for node in controls(frame, time.monotonic() + .55):
        if node.get_role() != Role.LIST or node.get_name() not in ('会话', 'Chats', '聊天'):
            continue
        for idx in range(min(200, node.get_child_count())):
            row = node.get_child_at_index(idx)
            if not row:
                continue
            row.clear_cache()
            if has(row, State.SELECTED) and (row.get_name() or '').startswith(title):
                return title, node.path, row.path
    return None


def units(text, qt):
    # Qt indexes QString in UTF-16 code units, GTK uses Unicode characters.
    return len(text.encode('utf-16-le')) // 2 if qt else len(text)


def editable(node):
    return (node.get_role() in (Role.TEXT, Role.ENTRY, Role.PARAGRAPH)
            and has(node, State.EDITABLE) and has(node, State.ENABLED)
            and has(node, State.SHOWING) and not has(node, State.READ_ONLY)
            and 'EditableText' in node.get_interfaces() and 'Text' in node.get_interfaces())


class Snapshot:
    def __init__(self, frame, node, qt, wechat):
        self.frame, self.node, self.qt, self.wechat = frame, node, qt, wechat
        self.context = self.identity()
        if self.context is None or not 0 <= node.get_character_count() <= 131072:
            raise ValueError
        self.original = Atspi.Text.get_text(node, 0, -1)
        self.start = self.end = node.get_caret_offset()
        if node.get_n_selections():
            selected = Atspi.Text.get_selection(node, 0)
            self.start, self.end = selected.start_offset, selected.end_offset
        if not 0 <= self.start <= self.end <= units(self.original, qt) == node.get_character_count():
            raise ValueError
        self.left = Atspi.Text.get_text(node, 0, self.start)
        self.right = Atspi.Text.get_text(node, self.end, -1)
        if (units(self.left, qt) != self.start or units(self.right, qt) != node.get_character_count()-self.end
                or not self.original.startswith(self.left) or not self.original.endswith(self.right)):
            raise ValueError

    def identity(self):
        self.frame.clear_cache()
        self.node.clear_cache()
        if not editable(self.node) or not has(self.frame, State.SHOWING):
            return None
        if self.wechat:
            return conversation(self.frame, self.node)
        return self.frame.get_name(), self.node.get_name()

    def selection_key(self):
        # Ephemeral equality key only. No original text or recipient goes to the browser.
        fields = [self.frame.path, self.node.path, self.context, self.original, self.start, self.end]
        return hashlib.sha256(json.dumps(fields,ensure_ascii=False).encode()).hexdigest()

    def advance(self, updates):
        for before, inserted in updates:
            if before == self.selection_key():
                self.left += inserted
                self.original = self.left + self.right
                self.start = self.end = units(self.left, self.qt)

    def insert(self, text):
        node = self.node
        if self.identity() != self.context or Atspi.Text.get_text(node, 0, -1) != self.original:
            return False
        if not text or '\0' in text:
            return False
        size = units(text, True) if self.qt else len(text.encode())
        # Insert first. A failed provider must never delete the user's selection.
        node.insert_text(self.end, text, size)
        expected = self.left + text + self.right
        actual = Atspi.Text.get_text(node, 0, -1)
        if self.start != self.end and actual != expected:
            prefix = self.original[:len(self.original)-len(self.right)]
            if actual != prefix + text + self.right or self.identity() != self.context:
                return False
            node.delete_text(self.start, self.end)
            actual = Atspi.Text.get_text(node, 0, -1)
        if actual != expected:
            return False
        time.sleep(.15)
        return self.identity() == self.context and Atspi.Text.get_text(node, 0, -1) == expected


def bind(pid, wechat):
    root = Atspi.get_desktop(0)
    deadline = time.monotonic() + .75
    for i in range(root.get_child_count()):
        app = root.get_child_at_index(i)
        if not app or app.get_process_id() != pid:
            continue
        qt = app.get_toolkit_name().lower() == 'qt'
        frames = [app.get_child_at_index(j) for j in range(app.get_child_count())]
        visible = [frame for frame in frames if frame and has(frame, State.SHOWING)]
        active = [frame for frame in visible if has(frame, State.ACTIVE)]
        # GTK temporarily drops ACTIVE during the X11 global key grab. Its focused
        # child is still accurate if this process has one visible window.
        candidates = active or visible
        if len(candidates) != 1:
            return None
        frame = candidates[0]
        for node in controls(frame, deadline):
            if has(node, State.FOCUSED) and editable(node):
                return Snapshot(frame, node, qt, wechat)
    return None


if __name__ == '__main__':
    import gi
    gi.require_version('Atspi', '2.0')
    from gi.repository import Atspi
    State, Role = Atspi.StateType, Atspi.Role
    Atspi.set_timeout(150, 300)
    snapshot = bind(int(sys.argv[1]), sys.argv[2] == 'wechat')
    if snapshot:
        os.write(1, b'1')
        payload = sys.stdin.buffer.read()
        if payload:
            value, updates = json.loads(payload)
            snapshot.advance(updates)
            key = snapshot.selection_key()
            if snapshot.insert(value):
                os.write(1, b'ok:' + key.encode())
