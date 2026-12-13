"""Exercise X11 F8/F9 semantics on a private virtual display only; no Chrome or microphone."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import time
from Xlib import X
from Xlib.ext import xtest
from unittest.mock import Mock
repo = Path(__file__).resolve().parents[2]

def probe(root, screen):
    os.environ.update(DISPLAY=screen, GDK_BACKEND='x11', XDG_CONFIG_HOME=str(root / 'conf'), XDG_CACHE_HOME=str(root / 'cache'), PYTHONPATH=str(repo / 'native'))
    sys.path.insert(0, os.environ['PYTHONPATH'])
    from dictate.daemon import Daemon
    d = Daemon()
    d.settings.update(instantMic=False, sounds=False)
    d.command = Mock()
    d.send_bridge = Mock()
    d.panel = Mock()
    d.extension_ready = True
    d.show = Mock()
    d.push_menu = Mock()
    d.grab_keys()
    ps = []

    def value(i):
        return json.loads((root / f'w{i}.json').read_text())['text']

    def focus(i):
        wins[i].set_input_focus(X.RevertToParent, X.CurrentTime)
        d.d.sync()
        time.sleep(0.08)
        return d.focus()

    def event(key, pressed):
        code = next((k for k, v in d.codes.items() if v == key))
        xtest.fake_input(d.d, X.KeyPress if pressed else X.KeyRelease, code)
        d.d.sync()
        time.sleep(0.04)
        d.on_x_events()

    def deliver(text, target):
        d.on_bridge(dict(type='insert', target=target, text=text, sessionId=d.session_id))
        time.sleep(0.15)
    try:
        wins = []
        for i in range(2):
            title = 'fixture-' + str(i)
            script = (repo / 'tests/manual/real/desktop-fixture.py').read_text().replace('后台听写桌面验收', title).replace('/tmp/dictation-desktop-fixture.json', str(root / f'w{i}.json'))
            ps.append(subprocess.Popen(['/usr/bin/python3', '-c', script]))
            for k in range(60):
                w = next((w for w in d.root.query_tree().children if w.get_wm_name() == title), None)
                if w and w.get_attributes().map_state == X.IsViewable:
                    break
                time.sleep(0.05)
            wins.append(w)
        a = focus(0)
        deliver('baseline', a)
        assert value(0) == 'baseline'
        d.on_key('toggle')
        d.on_status(dict(phase='transcribing'))
        event('cancel', True)
        assert d.command.call_args.args[0] == 'cancel'
        focus(1)
        deliver('cancelled-text', a)
        assert d.send_bridge.call_args.args[0]['cancelled']
        d.on_status(dict(phase='cancelled'))
        event('cancel', False)
        time.sleep(0.15)
        assert not value(1) and (not d.pending_insert)
        print('PASS F8 intent stays cancelled when focus and result change before release')
        a = focus(0)
        d.on_key('toggle')
        d.on_status(dict(phase='recording'))
        event('toggle', True)
        d.on_status(dict(phase='transcribing'))
        deliver('-held-F9', a)
        assert value(0) == 'baseline' and d.deferred
        event('toggle', False)
        time.sleep(0.2)
        assert value(0) == 'baseline-held-F9' and (not d.deferred)
        assert d.send_bridge.call_args.args[0]['ok']
        print('PASS F9 stops on press and GTK receives exactly one paste after release')
        focus(1)
        deliver('retry', a)
        d.on_status(dict(phase='error', fix='copy'))
        assert d.pending_insert == 'retry'
        event('cancel', True)
        focus(0)
        event('cancel', False)
        assert d.pending_insert == 'retry' and value(0) == 'baseline-held-F9'
        focus(1)
        event('cancel', True)
        event('cancel', False)
        time.sleep(0.2)
        assert not d.pending_insert and value(1) == 'retry'
        print('PASS F8 retry rechecks focus and consumes the pending result just once')
    finally:
        d.shutdown()
        for p in ps:
            p.terminate()
            p.wait()
if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp, subprocess.Popen(['Xvfb', '-displayfd', '1', '-screen', '0', '1024x768x24', '-nolisten', 'tcp'], stdout=subprocess.PIPE, text=True, stderr=subprocess.DEVNULL) as x:
        try:
            n = x.stdout.readline().strip()
            assert n.isdigit()
            probe(Path(tmp), ':' + n)
        finally:
            x.terminate()
