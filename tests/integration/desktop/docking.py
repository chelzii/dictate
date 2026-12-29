"""GTK docking regression: private Xvfb display, cache, pointer and keyboard focus."""
import json
import os
import select
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from Xlib import X, display
from Xlib.ext import xtest

ROOT = Path(__file__).resolve().parents[3]


def check(screen, cache):
    sys.path.insert(0, str(ROOT / 'native'))
    from dictate.platforms.linux.paths import GTK_PYTHON
    env = dict(os.environ, DISPLAY=screen, GDK_BACKEND='x11', GDK_SCALE='1',
               XDG_CACHE_HOME=str(cache), PYTHONPATH=str(ROOT / 'native'))
    hud = cache / 'chatgpt-dictation/hud-status.json'
    d = display.Display(screen)
    root = d.screen().root
    target = root.create_window(200, 200, 40, 40, 0, X.CopyFromParent)
    target.map()
    target.set_input_focus(X.RevertToParent, X.CurrentTime)
    d.sync()

    def launch():
        hud.unlink(missing_ok=True)
        proc = subprocess.Popen([GTK_PYTHON, '-m', 'dictate.platforms.linux.overlay'], env=env,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise AssertionError(f'overlay exited during startup ({proc.returncode})')
            if hud.exists() and json.loads(hud.read_text())['shown']:
                time.sleep(.3)
                for win in root.query_tree().children:
                    title = win.get_full_property(d.intern_atom('_NET_WM_NAME'), X.AnyPropertyType)
                    if title and bytes(title.value).decode() == '后台听写状态':
                        return proc, win
            time.sleep(.03)
        proc.terminate()
        raise AssertionError('overlay did not appear')

    def update(phase, **fields):
        print(json.dumps(dict(phase=phase, **fields)), file=proc.stdin, flush=True)
        time.sleep(.3)

    def drag(to=None):
        # A note bubble fades out before the window shrinks back to the capsule; grab after that.
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            g = win.get_geometry()
            if json.loads(hud.read_text())['box'][2:] == [g.width, g.height]:
                break
            time.sleep(.03)
        g = win.get_geometry()
        x, y = g.x + g.width // 2, g.y + g.height // 2
        xtest.fake_input(d, X.MotionNotify, x=x, y=y)
        xtest.fake_input(d, X.ButtonPress, 1)
        d.sync()
        if to:
            for i in range(1, 6):
                xtest.fake_input(d, X.MotionNotify, x=x + (to[0]-x)*i//5, y=y + (to[1]-y)*i//5)
                d.sync()
                time.sleep(.02)
        xtest.fake_input(d, X.ButtonRelease, 1)
        d.sync()
        time.sleep(.35)

    def verify(side, folded):
        # The GTK state changes before X11 finishes resizing and positioning the window.
        # Check focus throughout the transition, then assert the final geometry.
        deadline = time.monotonic() + 2
        while True:
            assert d.get_input_focus().focus.id == target.id
            try:
                return verify_geometry(side, folded)
            except AssertionError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(.025)

    def verify_geometry(side, folded):
        state = json.loads(hud.read_text())
        g = win.get_geometry()
        assert state['edge'] == side and state['folded'] == folded, state
        assert state['position'] == dict(x=g.x, y=g.y), (state, g)
        assert g.x >= 0 and g.y >= 0 and g.x + g.width <= 1200 and g.y + g.height <= 800, g
        if side:
            assert dict(left=g.x, right=1200-g.x-g.width, top=g.y, bottom=800-g.y-g.height)[side] == 0, g
        if folded:
            assert (g.width, g.height) == ((12, 52) if side in ('left', 'right') else (52, 12)), g
        else:
            assert g.width >= 236, g
        return g.x, g.y

    # Activate the actual GTK menu entries by id without relying on theme pixel sizes.
    subprocess.run([GTK_PYTHON, '-c', """
from dictate.platforms.linux import overlay
actions = []
overlay.send = actions.append
panel = overlay.Capsule()
def find(menu, text):
    return next(row for row in menu.get_children() if text in (row.get_label() or ''))
def entries(menu):
    return [row for row in menu.get_children() if row.get_submenu()]
clips = [dict(id=k, at='10:00', seconds=32, reason='网络中断', busy=False) for k in ('second','first')]
panel.on_message(dict(type='menu', clips=clips, history=[dict(id=42, at='10:00', text='样例', tag='candidate')]))
assert not panel.menu.get_children()
assert '2 段录音待重试' in panel.view['detail']
panel.build_menu()
items = panel.menu.get_children()
panel.on_message(dict(type='menu', clips=[clips[0]], history=[]))
assert '1 段录音待重试' in panel.view['detail']
assert items == panel.menu.get_children()
panel.on_message(dict(type='menu', full=True))
panel.on_message(dict(phase='transcribing',canStart=True))
assert 'F9' not in overlay.plain(panel.view['hint']) and '队列已满' in panel.view['detail']
panel.on_message(dict(phase='transcribing',canStart=True,blocked=True))
assert '未录音' in panel.view['detail']
panel.on_message(dict(type='menu', full=False))
assert 'F9' in overlay.plain(panel.view['hint']) and '队列已满' not in panel.view['detail']
panel.on_message(dict(type='menu', tasks=[dict(id='b',stage='等待网络',keep=True)]))
assert '保留录音' in overlay.plain(panel.view['hint'])
panel.on_message(dict(type='menu', tasks=[]))
assert '取消' in overlay.plain(panel.view['hint'])
panel.on_message(dict(phase='error',retryAudio=True,fix='review-draft'))
assert panel.fix == 'open-backend' and '查看听写页' in overlay.plain(panel.view['hint'])
panel.on_message(dict(phase='error',retryAudio=True,fix='focus-target'))
assert panel.fix is None and '切回目标框' in overlay.plain(panel.view['hint'])
todo = entries(next(row for row in items if '待办（3）' in (row.get_label() or '')).get_submenu())
todo[1].get_submenu().get_children()[0].activate()
todo[0].get_submenu().get_children()[1].activate()
todo[2].get_submenu().get_children()[0].activate()
assert actions == [{'action':'retry-audio','audioId':'first'},
                   {'action':'discard-audio','audioId':'second'},
                   {'action':'copy','id':42}], actions
panel.on_message(dict(phase='idle'))
panel.on_message(dict(type='menu', clips=[dict(clips[0],short=True)], pendingTextCount=1,
                      history=[dict(id=53, at='12-28 10:00', text='待恢复', tag='pending')]))
assert panel.view['pending']
assert '1 段文字待插入' in panel.view['detail'] and '1 段录音待重试' in panel.view['detail']
panel.build_menu()
todo = entries(find(panel.menu, '待办（2）').get_submenu())
assert '可能误触' in todo[0].get_label()
text = todo[1].get_submenu().get_children()
assert [row.get_label() for row in text] == ['复制', '标记已处理']
text[1].activate()
assert actions[-1] == {'action':'resolve-text','id':53}
panel.on_message(dict(type='menu',nearLimit=True))
assert panel.view['full']
panel.on_message(dict(type='menu'))
assert not panel.view['pending']
assert not panel.view['full']
del actions[:]
panel.build_menu()
top = [row.get_label() for row in panel.menu.get_children() if row.get_label()]
assert top == ['复制上次结果', '最近转写', '外观', '设置', '关闭听写'], top
settings = [row.get_label() for row in find(panel.menu, '设置').get_submenu().get_children() if row.get_label()]
assert settings == ['按下 F9 立即录音', '只复制，不自动粘贴', '停顿 3 秒自动结束', '提示音', '打开听写专用页（排查用）'], settings
choices = {row.get_label(): row for row in find(panel.menu, '外观').get_submenu().get_children() if row.get_label()}
assert {'经典', '浮光', '宠物', '空闲时自动隐藏'} <= set(choices) and choices['经典'].get_active()
choices['浮光'].set_active(True)
assert actions[-1] == {'action': 'setting', 'key': 'theme', 'value': 'glow'}, actions
panel.on_message(dict(type='menu', settings={'theme': 'pet', 'themeOptions': {'glow': {'tone': 'mint'}}}))
panel.build_menu()
choices = {row.get_label(): row for row in find(panel.menu, '外观').get_submenu().get_children() if row.get_label()}
assert choices['宠物'].get_active() and choices['小兔'].get_active() and not choices['宠物形象'].get_sensitive()
choices['小蛙'].set_active(True)
assert actions[-1] == {'action': 'setting', 'key': 'themeOptions',
                       'value': {'glow': {'tone': 'mint'}, 'pet': {'pet': 'frog'}}}, actions
# A window manager may push back a move made before a shrink; the panel asks once more.
moves = []
class Clamped:
    def get_origin(self):
        return 1, 237, 300
panel.positioned, panel.pos = True, (500, 300)
panel.window.get_window = lambda: Clamped()
panel.window.move = lambda *pos: moves.append(pos)
panel.settle_position()
panel.settle_position()
assert moves == [(500, 300)], moves
"""], env=env, check=True, timeout=15)
    print('PASS GTK menu groups pending work, acts on entries by id and switches themes', flush=True)
    proc, win = launch()
    try:
        verify(None, False)
        for side, point in [('left', (1, 400)), ('top', (500, 1)),
                            ('right', (1199, 300)), ('bottom', (680, 799))]:
            drag(point)
            anchor = verify(side, True)
            update('starting')
            verify(side, False)
            update('recording')
            verify(side, False)
            update('transcribing', detail='等待网页完成…')
            verify(side, False)
            update('done')
            time.sleep(1.1)
            assert verify(side, True) == anchor
            print('PASS dock, expand, transcribe, retract and preserve focus:', side, flush=True)
        proc.stdin.close()
        proc.wait(timeout=3)
        proc, win = launch()
        assert verify('bottom', True) == anchor
        drag()
        verify('bottom', False)
        time.sleep(3)
        verify('bottom', True)
        update('recording')
        drag((1199, 350))
        verify('right', False)
        update('error', retryInsert=True, fix='copy', status='请点击输入框后按 F8 重试。')
        verify('right', False)
        update('done')
        update('starting')
        time.sleep(1)
        verify('right', False)
        update('cancelled')
        time.sleep(1.1)
        verify('right', True)
        drag((640, 370))
        verify(None, False)
        assert 'edge' not in json.loads((hud.parent / 'floating-position.json').read_text())
        print('PASS restart, click, redock during recording, retry, fast restart and undock')
        update('error', retryAudio=True, audioId='audio-test', fix='open-backend', status='听写页未响应。')
        drag()
        assert select.select([proc.stdout], [], [], 2)[0], 'click was ignored'
        assert json.loads(proc.stdout.readline()) == {'action':'retry-audio', 'audioId':'audio-test'}
        assert d.get_input_focus().focus.id == target.id
        update('idle')
        print('PASS failed-audio click requests the right recording and keeps keyboard focus')
        drag((128, 320))   # capsule edge ends within SNAP of the screen side
        verify('left', True)
        update('idle', type='menu', settings={'autoHide': True})
        assert not json.loads(hud.read_text())['shown']
        update('starting')
        verify('left', False)
        update('idle', type='menu', settings={'autoHide': False})
        update('idle')
        verify('left', True)
        print('PASS near-edge snap and optional hide')
    finally:
        proc.stdin.close()
        proc.wait(timeout=3)
        d.close()


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as directory, subprocess.Popen(
            ['Xvfb', '-displayfd', '1', '-screen', '0', '1200x800x24', '-nolisten', 'tcp'],
            stdout=subprocess.PIPE, text=True) as server:
        try:
            number = server.stdout.readline().strip()
            assert number.isdigit()
            check(':' + number, Path(directory))
        finally:
            server.terminate()
