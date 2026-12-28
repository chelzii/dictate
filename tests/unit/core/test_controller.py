"""A complete session without a display, microphone, XDG, GI or Chrome."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from dictate import platforms
from dictate.core.audio import AudioBuffer
from dictate.core.controller import Controller
from dictate.core.session import Job


class TestDesktop(Controller):
    keys_held = False

    def open_mic(self, key_at):
        self.calls.append('mic')
        mic = AudioBuffer(key_at)
        mic.name = f'capture-{len(self.calls)}'
        mic.consume(b'\x01\x00' * 1920)
        mic.detach = lambda: setattr(mic, 'detached', True)
        mic.finish = lambda at, reason: setattr(mic, 'stop_at', at)
        mic.close = Mock()
        return mic

    def focus(self):
        return {'private': 'local-window'}

    def capture_editor(self, target):
        self.calls.append('editor')
        return Mock(order_key='opaque', **{'insert.return_value': None})

    def send_bridge(self, message):
        self.messages.append(message)

    def chrome_running(self):
        return False

    def launch_chrome(self):
        self.calls.append('chrome')

    def paste(self, text, target):
        raise AssertionError('unexpected paste')

    def copy_text(self, text):
        raise AssertionError('unexpected clipboard access')

    def set_cancel_key(self, enabled):
        pass

    def sound(self, name):
        pass


class ControllerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.d = TestDesktop(root / '配置', root / '缓存', Mock(), Mock())
        self.d.calls, self.d.messages = [], []

    def test_capture_before_launch_and_no_desktop_handles_in_protocol(self):
        d = self.d
        d.on_key('toggle', 1)
        self.assertEqual(d.calls, ['mic', 'editor', 'chrome'])
        d.on_bridge(dict(type='mode', bufferedMic=True, parallel=True))
        self.assertEqual(d.messages[-1]['target'], {'nativeEditor': True, 'editorKey': 'opaque'})
        self.assertNotIn('local-window', json.dumps(d.messages))

    def test_failure_during_speech_preserves_one_buffer_until_deleted(self):
        d = self.d
        d.on_key('toggle', 1)
        mic = d.current.live
        d.current.pending['deadline'] = -1
        d.tick()
        self.assertTrue(mic.detached)
        self.assertIs(d.current.live, mic)
        d.on_key('toggle', 2)
        self.assertIs(d.recovery.clips[mic.name][0], mic)
        self.assertEqual(list(d.recovery.new_buffers(d.jobs())), [])
        d.on_panel(dict(action='discard-audio', audioId=mic.name))
        self.assertFalse(d.recovery.clips)
        mic.close.assert_called_once()

    def test_out_of_order_delivery_and_duplicate_result(self):
        d = self.d
        d.on_bridge(dict(type='mode', bufferedMic=True, parallel=True))
        d.on_key('toggle', 1)
        first = d.current
        editor_a = first.editor
        d.on_key('toggle', 2)
        d.on_key('toggle', 3)
        second = d.current
        editor_b = second.editor
        d.on_key('toggle', 4)
        self.assertIsNot(first, second)
        for job, text in [(second, '乙'), (first, '甲'), (first, '重复')]:
            d.on_bridge(dict(type='insert', text=text, sessionId=job.session_id))
        editor_a.insert.assert_called_once_with('甲')
        editor_b.insert.assert_called_once_with('乙')

    def test_recovery_budget_counts_active_jobs_but_not_replays_twice(self):
        d = self.d
        mic = d.open_mic(1)
        mic.stop_at = 2
        d.current = Job(session_id='orig', saved_audio=mic)
        d.keep_clip(mic, '停录', d.current)
        self.assertEqual(list(d.recovery.new_buffers(d.jobs())), [])
        with patch('dictate.core.recovery.MAX_AUDIO_COUNT', 1):
            self.assertTrue(d.capacity_block())
            self.assertFalse(d.capacity_block(replay=True))


class PlatformBoundaryTests(unittest.TestCase):
    def test_core_imports_without_desktop_packages_or_user_path_initialization(self):
        code = """
import sys, os
import dictate.cli, dictate.daemon, dictate.install
import dictate.core.controller, dictate.ipc.protocol
assert 'XDG_RUNTIME_DIR' not in os.environ
assert not any(m.startswith(('dictate.platforms.linux', 'Xlib', 'gi.', 'pulsectl')) for m in sys.modules)
"""
        env = os.environ.copy()
        env.pop('XDG_RUNTIME_DIR', None)
        subprocess.run([sys.executable, '-S', '-c', code], env=env, check=True)

    def test_unknown_os_fails_only_at_desktop_entry(self):
        with patch.object(sys, 'platform', 'unsupported'):
            with self.assertRaisesRegex(RuntimeError, 'Linux X11'):
                platforms.load('runtime')
