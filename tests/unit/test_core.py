import collections
import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from dictate.protocol import Lines
from dictate.panel import Panel
from dictate.hotkeys import same_target
from dictate.daemon import Daemon
from dictate.audio import BufferedMic, Meter
from Xlib import X
from dictate import install, doctor, theming


class ProtocolTests(unittest.TestCase):
    def test_fragmented_utf8_and_multiple_messages(self):
        parser = Lines()
        payload = json.dumps({'text': '中文'}, ensure_ascii=False).encode() + b'\n{"phase":"done"}\n'
        split = payload.index('中'.encode()) + 1
        self.assertEqual(parser.feed(payload[:split]), [])
        self.assertEqual(parser.feed(payload[split:]), [{'text': '中文'}, {'phase': 'done'}])

    def test_bad_json_does_not_lose_next_message(self):
        self.assertEqual(Lines().feed(b'not-json\n{"ok":true}\n'), [{'ok': True}])


class PanelTests(unittest.TestCase):
    def test_stalled_pipe_keeps_current_status_and_latest_level_only(self):
        panel = Panel()
        panel.proc = Mock()
        panel.proc.poll.return_value = None
        with patch('dictate.panel.os.write', side_effect=BlockingIOError):
            panel.send({'phase':'starting'})
            panel.send({'phase':'recording'})
            for value in range(500):
                panel.send({'type':'level', 'value':value})
        self.assertEqual(len(panel.pending), 2)
        chunks = []
        def partial(fd, data):
            chunks.append(data[:7])
            return len(chunks[-1])
        with patch('dictate.panel.os.write', side_effect=partial):
            while panel.writer() is not None:
                panel.flush()
        self.assertEqual(Lines().feed(b''.join(chunks)),
                         [{'phase':'recording'}, {'type':'level', 'value':499}])


class ThemeTests(unittest.TestCase):
    def test_built_in_themes_are_complete(self):
        themes = theming.discover_themes()
        self.assertLessEqual({'classic', 'glow', 'pet'}, set(themes))
        for theme in themes.values():
            folder = Path(theme['base'][len('file://'):])
            for name in theme.get('scripts', []) + theme.get('styles', []):
                self.assertTrue((folder / name).is_file(), (theme['id'], name))
            for option in theme.get('options', []):
                self.assertIn(option['default'], [key for key, _ in option['choices']])

    def test_user_theme_replaces_built_in_and_bad_manifest_is_skipped(self):
        with tempfile.TemporaryDirectory() as directory:
            user = Path(directory)
            (user / 'glow').mkdir()
            (user / 'glow/theme.json').write_text(json.dumps({'name': '我的浮光', 'scripts': ['a.js']}))
            (user / 'broken').mkdir()
            (user / 'broken/theme.json').write_text('{not json')
            themes = theming.discover_themes([theming.THEME_DIRS[0], user])
        self.assertEqual(themes['glow']['name'], '我的浮光')
        self.assertTrue(themes['glow']['base'].endswith('/glow/'))
        self.assertNotIn('broken', themes)
        self.assertIn('classic', themes)

    def test_options_fall_back_to_defaults(self):
        spec = theming.discover_themes()['glow']
        self.assertEqual(theming.theme_options(spec, {}), {'tone': 'violet'})
        self.assertEqual(theming.theme_options(spec, {'tone': 'mint'}), {'tone': 'mint'})
        self.assertEqual(theming.theme_options(spec, {'tone': 'neon'}), {'tone': 'violet'})

    def test_daemon_keeps_valid_theme_settings_only(self):
        daemon = Daemon.__new__(Daemon)
        daemon.settings = {'theme': 'classic', 'themeOptions': {}}
        daemon.save_settings = Mock()
        daemon.push_menu = Mock()
        daemon.update_setting('theme', 'pet')
        daemon.update_setting('themeOptions', {'pet': {'pet': 'frog'}})
        daemon.update_setting('theme', 3)
        daemon.update_setting('themeOptions', {'pet': 'frog'})
        self.assertEqual(daemon.settings, {'theme': 'pet', 'themeOptions': {'pet': {'pet': 'frog'}}})
        self.assertEqual(daemon.save_settings.call_count, 2)


class FocusTests(unittest.TestCase):
    def test_different_window_and_different_child_are_rejected(self):
        self.assertFalse(same_target({'window': 2, 'focus': 4}, {'window': 1, 'focus': 4}))
        self.assertFalse(same_target({'window': 1, 'focus': 3}, {'window': 1, 'focus': 4}))

    def test_toolkit_top_level_focus_proxy_is_accepted(self):
        self.assertTrue(same_target({'window': 1, 'focus': 1}, {'window': 1, 'focus': 4}))
        self.assertTrue(same_target({'window': 1, 'focus': 4}, {'window': 1, 'focus': 1}))


class PendingInsertTests(unittest.TestCase):
    def daemon(self):
        daemon = Daemon.__new__(Daemon)
        daemon.init_jobs()
        daemon.clips = {}
        daemon.current.pending_insert = '保留的转写'
        daemon.current.phase = 'error'
        daemon.settings = {'sleeping': False}
        daemon.closing = False
        daemon.history = collections.deque([{'text': '保留的转写', 'at': '12:00'}])
        daemon.paste = Mock()
        daemon.record = Mock()
        daemon.show = Mock()
        daemon.send_bridge = Mock()
        return daemon

    def test_successful_retry_consumes_pending_marker_but_keeps_history(self):
        daemon = self.daemon()
        target = {'window': 1, 'focus': 2}

        self.assertTrue(daemon.retry_pending_insert(target))

        daemon.paste.assert_called_once_with('保留的转写', target)
        self.assertIsNone(daemon.current.pending_insert)
        self.assertEqual(daemon.history[0]['text'], '保留的转写')
        daemon.send_bridge.assert_called_once_with({
            'type': 'retry-insert-result', 'ok': True, 'status': '已请求粘贴，请核对输入框。'})

    def test_failed_retry_remains_pending(self):
        daemon = self.daemon()
        daemon.paste.side_effect = ValueError('输入焦点已改变')

        self.assertTrue(daemon.retry_pending_insert({'window': 1, 'focus': 2}))

        self.assertEqual(daemon.current.pending_insert, '保留的转写')
        daemon.show.assert_called_once_with(
            'error', '输入焦点已改变', retryInsert=True, fix='copy')

    def test_failed_automatic_insert_becomes_pending(self):
        daemon = self.daemon()
        daemon.current.pending_insert = None
        daemon.history.clear()
        daemon.push_menu = Mock()
        daemon.paste.side_effect = ValueError('输入焦点已改变')

        daemon.on_bridge({'type': 'insert', 'requestId': '7', 'text': '新的转写',
                          'target': {'window': 1, 'focus': 2}})

        self.assertEqual(daemon.current.pending_insert, '新的转写')
        self.assertEqual(daemon.history[0]['text'], '新的转写')
        daemon.send_bridge.assert_called_once_with({
            'type': 'insert-result', 'requestId': '7', 'ok': False, 'error': '未确认原输入框。请点进目标框后按 F8，或点击复制。'})

    @patch('dictate.daemon.set_clipboard')
    def test_recent_menu_and_pending_copy_survive_late_history(self, copy):
        daemon = self.daemon()
        daemon.push_menu = Mock()
        daemon.remember('目标')
        entry_id = daemon.history[0]['id']
        daemon.remember('迟到的结果', 'cancelled')
        daemon.on_panel({'action':'copy', 'id':entry_id})
        copy.assert_called_once_with('目标')
        daemon.on_panel({'action':'copy'})
        copy.assert_called_with('保留的转写')

    def test_lost_desktop_binding_never_pastes_into_current_focus(self):
        d = self.daemon()
        d.push_menu = Mock()
        d.on_bridge(dict(type='insert', target={'nativeEditor':True}, text='待恢复'))
        d.paste.assert_not_called()
        self.assertFalse(d.send_bridge.call_args.args[0]['ok'])
        self.assertEqual(d.current.pending_insert, '待恢复')

    def test_cancelled_desktop_binding_never_writes(self):
        d = self.daemon()
        d.push_menu = Mock()
        d.current.editor = editor = Mock()
        d.current.phase,d.current.pending = 'transcribing', None
        d.focus = Mock(return_value={'focus':1,'window':2})
        d.extension_ready = True
        d.command = Mock()
        d.on_key('cancel')
        d.on_bridge(dict(type='insert', target={'nativeEditor':True}, text='已取消'))
        editor.close.assert_called_once()
        editor.insert.assert_not_called()
        d.paste.assert_not_called()

    def test_web_delivery_never_pastes_on_desktop_and_keeps_recovery(self):
        d = self.daemon()
        d.push_menu = Mock()
        d.current.session_id = 'bound'
        d.on_bridge(dict(type='insert', sessionId='bound', web=True, target=None, text='后台'))
        d.paste.assert_not_called()
        self.assertTrue(d.send_bridge.call_args.args[0]['ok'])
        self.assertIsNone(d.current.pending_insert)
        self.assertEqual(d.history[0]['text'], '后台')
        d.on_bridge(dict(type='retain', sessionId='old', text='过期'))
        self.assertIsNone(d.current.pending_insert)
        d.on_bridge(dict(type='retain', sessionId='bound', text='后台'))
        self.assertEqual(d.current.pending_insert, '后台')
        d.paste.assert_not_called()

    @patch('dictate.daemon.set_clipboard')
    def test_copy_only_has_priority_over_a_bound_web_editor(self, copy):
        d = self.daemon()
        d.settings['copyOnly'] = True
        d.push_menu = Mock()
        d.on_bridge(dict(type='insert', web=True, target=None, text='仅复制'))
        d.paste.assert_not_called()
        copy.assert_called_once_with('仅复制')
        self.assertTrue(d.send_bridge.call_args.args[0]['copied'])

    def test_stale_session_cannot_insert_or_replace_current_state(self):
        d = self.daemon()
        d.current.session_id = 'current'
        d.push_menu = Mock()
        d.current.phase = 'recording'
        d.on_bridge({'type':'status', 'phase':'error', 'sessionId':'old'})
        d.on_bridge({'type':'insert', 'text':'old', 'sessionId':'old'})
        self.assertEqual(d.current.phase, 'recording')
        self.assertEqual(d.current.pending_insert, '保留的转写')
        d.paste.assert_not_called()
        self.assertTrue(d.send_bridge.call_args.args[0]['cancelled'])

    @patch('dictate.daemon.set_clipboard')
    def test_copy_only_never_sends_keys(self, copy):
        d = self.daemon()
        d.settings['copyOnly'] = True
        d.push_menu = Mock()
        d.on_bridge({'type':'insert', 'text':'copy me', 'target':None})
        copy.assert_called_once_with('copy me')
        d.paste.assert_not_called()
        self.assertTrue(d.send_bridge.call_args.args[0]['copied'])
        self.assertIsNone(d.restore)
        self.assertIsNone(d.current.pending_insert)

    def test_held_key_timeout_retains_text_for_manual_retry(self):
        d = self.daemon()
        d.panel = d.push_menu = Mock()
        d.f9_held = True
        d.on_bridge({'type':'insert', 'text':'late'})
        d.send_bridge.assert_not_called()
        with patch('dictate.daemon.time.monotonic', return_value=d.current.deferred[0]+1):
            d.flush_insert()
        d.paste.assert_not_called()
        self.assertEqual(d.current.pending_insert, 'late')
        self.assertFalse(d.send_bridge.call_args.args[0]['ok'])

    def test_f8_retries_pending_result_instead_of_sending_cancel(self):
        daemon = self.daemon()
        target = {'window': 1, 'focus': 2}
        daemon.settings = {'sleeping': False}
        daemon.closing = False
        daemon.current.pending = None
        daemon.extension_ready = True
        daemon.focus = Mock(return_value=target)
        daemon.retry_pending_insert = Mock(return_value=True)
        daemon.command = Mock()

        daemon.on_key('cancel', key_at=123)

        daemon.retry_pending_insert.assert_called_once_with(target)
        daemon.command.assert_not_called()

    def test_f8_still_cancels_during_an_active_task(self):
        daemon = self.daemon()
        daemon.current.phase = 'recording'
        daemon.settings = {'sleeping': False}
        daemon.closing = False
        daemon.current.pending = None
        daemon.extension_ready = True
        daemon.focus = Mock(return_value={'window': 1, 'focus': 2})
        daemon.retry_pending_insert = Mock(return_value=True)
        daemon.command = Mock()

        daemon.on_key('cancel', key_at=123)

        daemon.retry_pending_insert.assert_not_called()
        daemon.command.assert_called_once_with(
            'cancel', target={'window': 1, 'focus': 2}, keyAt=123000)

    def test_starting_a_new_dictation_discards_pending_retry(self):
        daemon = self.daemon()
        daemon.settings = {'sleeping': False}
        daemon.closing = False
        daemon.recording = None
        daemon.sound = Mock()
        daemon.start_recording = Mock()
        daemon.stop_recording = Mock()

        daemon.on_status({'phase': 'starting', 'status': '正在启动'})

        self.assertIsNone(daemon.current.pending_insert)


class DesktopRegressionTests(unittest.TestCase):
    def setUp(self):
        self.d = Daemon.__new__(Daemon)
        self.d.init_jobs()
        d = self.d
        d.clips = {}
        d.settings = {'sleeping': False, 'autoStopOnPause': True, 'sounds': False}
        d.history = collections.deque()
        d.record, d.show, d.save_settings, d.command = Mock(), Mock(), Mock(), Mock()
        d.root, d.d, d.panel, d.cancel_code = Mock(), Mock(), Mock(), 8
        d.extension_ready = d.closing = False
        d.meter = Mock()
        d.restore = None
        self.target = {'window': 1, 'focus': 2}
        d.focus = Mock(return_value=self.target)

    def test_f9_starts_on_press_ignores_repeats(self):
        d = self.d
        d.f9_held, d.f9_released = False, None
        d.codes, d.on_key = {9:'toggle'}, Mock()
        def events(*pairs):
            d.d.pending_events.side_effect = [True]*len(pairs) + [False]
            d.d.next_event.side_effect = [Mock(type=t, time=ts, detail=9) for t, ts in pairs]
            d.on_x_events()
        events((X.KeyPress, 7))
        d.on_key.assert_called_once_with('toggle')
        events((X.KeyRelease, 99), (X.KeyPress, 99), (X.KeyPress, 125), (X.KeyRelease, 130))
        d.on_key.assert_called_once_with('toggle')
        events((X.KeyPress, 200))
        self.assertEqual(d.on_key.call_count, 2)

    @patch.object(BufferedMic, 'open')
    def test_short_phrase_ends_before_page_is_ready(self, start):
        d = self.d
        d.extension_ready = d.supports_mic = True
        d.settings['instantMic'] = True
        d.current.phase, d.recording, d.current.pending = 'idle', None, None
        mic = start.return_value
        mic.name, mic.stop_at, mic.sent_stop, mic.detached = 'Dictate-test', None, False, False
        d.on_key('toggle', key_at=123)
        start.assert_called_once_with(123, routes=None, mode='auto')
        d.command.assert_called_once_with('toggle', target=self.target, keyAt=123000, mic=mic.name)
        d.on_key('toggle', key_at=123.25)
        mic.finish.assert_called_once_with(123.25, None)
        mic.stop_reason = None
        mic.stop_at, mic.data, mic.ready = 123.25, b'pcm', True
        d.pump_mic([], [])
        self.assertEqual(d.command.call_count, 1)
        mic.data = b''
        d.pump_mic([], [])
        d.pump_mic([], [])
        self.assertEqual(d.command.call_count, 2)
        d.command.assert_called_with('toggle', job=d.current, keyAt=123250, finishMic=mic.name, reason=None)
        d.close_mic()
        mic.close.assert_called_once()

    def start_pair(self, connected=True):
        d = self.d
        d.settings['instantMic'] = True
        d.extension_ready = d.parallel = d.supports_mic = connected
        d.recording, d.bridge, d.send_bridge, d.clip_event = None, None, Mock(), Mock()
        def open_mic(name):
            mic = Mock(stop_at=None, detached=False, sent_stop=False, ready=False, first_ms=10,
                       data=b'pcm', pcm=b'pcm', BYTES_PER_SECOND=96000)
            mic.name = name
            mic.finish.side_effect = lambda at, reason: setattr(mic, 'stop_at', at)
            mic.detach.side_effect = lambda: setattr(mic, 'detached', True)
            return mic
        with patch.object(BufferedMic, 'open', side_effect=[open_mic('a'), open_mic('b')]), \
                patch('dictate.daemon.chrome_running', return_value=True):
            d.on_key('toggle', 10)
            d.on_key('toggle', 11)  # Still waiting for the page to connect
            d.on_key('toggle', 12)
        self.assertEqual(d.current.session_id, 'b')
        self.assertEqual(list(d.background), ['a'])
        self.assertEqual(len(d.clips) + len(list(d.new_buffers())), 2)
        return d

    def test_menu_deduplicates_updates_and_preserves_changes_and_panel_restart(self):
        d = self.d
        d.push_menu()
        d.push_menu()
        d.panel.send.assert_called_once()
        d.settings['sounds'] = True
        d.push_menu()
        d.push_menu(force=True)
        self.assertEqual(d.panel.send.call_count, 3)
        self.assertFalse(d.panel.send.call_args_list[0].args[0]['settings']['sounds'])
        self.assertTrue(d.panel.send.call_args.args[0]['settings']['sounds'])

    @patch('dictate.daemon.set_clipboard')
    def test_preview_is_copy_only_and_superseded_by_confirmed_text(self, copy):
        d = self.start_pair()
        d.on_bridge(dict(type='status', sessionId='a', phase='transcribing'))
        d.on_bridge(dict(type='preview', sessionId='a', text='部分'))
        self.assertEqual(len(d.history), 0)
        self.assertEqual(len(d.background), 1)
        item = next(d.menu_history())
        self.assertEqual(item['tag'], 'candidate')
        d.on_panel(dict(action='copy', id=item['id']))
        copy.assert_called_once_with('部分')
        self.assertFalse(d.current.pending_insert)
        d.on_bridge(dict(type='insert', sessionId='a', text='部分及后文', web=True))
        d.on_bridge(dict(type='status', sessionId='a', phase='done'))
        d.on_bridge(dict(type='preview', sessionId='a', text='过期'))
        self.assertEqual([h['text'] for h in d.menu_history()], ['部分及后文'])
        self.assertEqual(d.current.session_id, 'b')

    def test_waiting_task_progress_and_focus_warning_belong_only_to_current_capture(self):
        d = self.start_pair()
        d.on_bridge(dict(type='scheduled', sessionId='b', queued=True, detail='未绑定输入框'))
        self.assertEqual(d.show.call_args.kwargs['detail'], '未绑定输入框')
        d.on_key('toggle', 13)
        self.assertIn('排队', d.show.call_args.kwargs['detail'])
        d.show.reset_mock()
        d.on_bridge(dict(type='scheduled', sessionId='a', queued=False))
        d.show.assert_not_called()
        d.on_bridge(dict(type='scheduled', sessionId='b', queued=False))
        self.assertIn('等待听写页', d.show.call_args.kwargs['detail'])

    def test_short_retained_clips_do_not_consume_active_slots(self):
        d = self.start_pair()
        for i in range(3):
            d.clips[str(i)] = (Mock(pcm=b'short'), {})
        d.on_key('toggle', 13)
        self.assertFalse(d.panel.send.call_args.args[0]['full'])
        with patch.object(BufferedMic, 'open', return_value=Mock(name='third',pcm=b'pcm',stop_at=None)) as capture:
            d.on_key('toggle', 14)
            capture.assert_called_once()
        self.assertEqual(len(d.clips) + len(list(d.new_buffers())), 6)
        self.assertEqual(len(d.clips), 3)

    def test_full_reservation_refuses_new_capture_but_allows_replay(self):
        d = self.d
        d.settings['instantMic'] = True
        with patch('dictate.daemon.MAX_AUDIO_BYTES', BufferedMic.MAX_BYTES + 4):
            d.clips['1'] = (Mock(pcm=b'1234'), {})
            self.assertFalse(d.capacity_block())
            d.clips['2'] = (Mock(pcm=b'5'), {})
            self.assertTrue(d.capacity_block())
            self.assertFalse(d.capacity_block(replay=True))

    def test_no_sixth_active_job(self):
        from dictate.daemon import Job
        d = self.start_pair()
        for n in range(3):
            d.background[str(n)] = Job(session_id=str(n), phase='transcribing')
        d.on_key('toggle', 13)
        with patch.object(BufferedMic,'open') as capture:
            d.on_key('toggle',14)
            capture.assert_not_called()
        self.assertTrue(d.show.call_args.kwargs['blocked'])

    def test_reconnect_rewinds_without_reopening_capture(self):
        d = self.start_pair()
        job = d.current
        mic = job.live
        job.phase = 'recording'
        mic.ready, mic.offset, mic.started = True, 5, 10
        mic.check.side_effect = BrokenPipeError
        def renew():
            mic.name, mic.ready = 'replacement', False
        mic.renew_output.side_effect = renew
        d.pump_mic([], [])
        d.command.assert_called_with('reconnect-mic', job=job, previousMic='b', mic='replacement')
        self.assertEqual((mic.offset, job.session_id, job.phase), (0,'b','starting'))
        self.assertFalse(d.reconnect_output(job))
        d.on_key('toggle', 14)
        self.assertEqual(mic.stop_at, 14)
        d.on_bridge(dict(type='status',phase='recording',sessionId='b',mic='replacement'))
        mic.play.assert_called_once()
        mic.sent_stop = True
        self.assertFalse(d.reconnect_output(job))

    def test_pending_text_survives_history_and_resolves_by_id(self):
        d = self.start_pair()
        d.history = collections.deque(maxlen=10)
        a = d.background['a']
        d.on_bridge(dict(type='status',sessionId='a',phase='transcribing'))
        d.on_bridge(dict(type='insert',sessionId='a',text='A',requestId=1,web=True))
        d.on_bridge(dict(type='retain',sessionId='a',text='A'))
        d.on_bridge(dict(type='status',sessionId='a',phase='error'))
        for n in range(15):
            d.remember(str(n))
        item = next(iter(d.menu_history()))
        self.assertEqual(item['text'], 'A')
        self.assertEqual(item['tag'], 'pending')
        with patch('dictate.daemon.set_clipboard') as copy:
            d.on_panel({'action':'copy', 'id':item['id']})
            copy.assert_called_once_with('A')
        self.assertEqual(len(d.pending_text), 1)
        d.on_panel({'action':'resolve-text', 'id':item['id']})
        self.assertFalse(d.pending_text)
        self.assertEqual(d.current.session_id,'b')
        self.assertEqual(len(d.history),10)

    def test_tiny_quiet_clip_is_marked_not_deleted(self):
        d = self.d
        d.current.session_id = 'tiny'
        mic = Mock(pcm=bytes(42000))
        mic.quality.issue.return_value = 'quiet'
        key = d.keep_clip(mic, 'empty', d.current)
        self.assertTrue(d.clips[key][1]['short'])
        self.assertIn('-', d.clips[key][1]['at'])
        self.assertIs(d.clips[key][0], mic)

    def test_pending_capacity_blocks_new_capture_without_evicting_text(self):
        from dictate.daemon import MAX_PENDING_TEXT
        d = self.d
        for i in range(MAX_PENDING_TEXT):
            d.current.session_id = str(i)
            d.remember(str(i), 'pending')
        with patch.object(BufferedMic,'open') as capture:
            d.on_key('toggle')
            capture.assert_not_called()
        self.assertEqual(len(d.pending_text), MAX_PENDING_TEXT)
        self.assertIn('待插入文字',d.show.call_args.args[1])
        d.on_panel(dict(action='resolve-text', id=next(iter(d.pending_text))))
        self.assertFalse(d.capacity_block())

    def test_recovery_log_has_real_samples_not_padding_or_content(self):
        d = self.d
        with tempfile.TemporaryDirectory() as tmp:
            d.timings = Path(tmp) / 'timings.jsonl'
            d.current.session_id, d.current.started = 'fixture', 100
            d.current.live = mic = Mock(duration_ms=980, first_ms=20, detached=True)
            mic.quality.summary.return_value = {'issue':'ok'}
            d.capture_stats(d.current,101)
            info = json.loads(d.timings.with_name('recovery.jsonl').read_text())
            self.assertEqual((info['durationMs'],info['wallMs'],info['firstAudioMs']),(980,1000,20))
            self.assertNotIn('text',info)
            self.assertTrue(info['detached'])

    def test_reap_sound_when_idle(self):
        d = self.d
        d.grab_retry = d.recording = None
        d.players = [Mock()]
        d.players[0].poll.side_effect = [None,0]
        self.assertLessEqual(d.timeout(), .5)
        self.assertIsNone(d.timeout())
        self.assertEqual(d.players, [])

    def test_older_audio_drains_while_new_capture_remains_in_foreground(self):
        d = self.start_pair()
        a, b = d.background['a'], d.current
        a.live.data, a.live.ready = b'', True
        d.pump_mic([], [], a)
        d.command.assert_called_with('toggle', job=a, keyAt=11000, finishMic='a', reason=a.live.stop_reason)
        d.on_bridge(dict(type='status', sessionId='a', phase='transcribing'))
        self.assertIsNotNone(a.saved_audio)
        d.on_bridge(dict(type='insert', sessionId='a', web=True, text='first'))
        d.on_bridge(dict(type='status', sessionId='a', phase='done'))
        d.on_bridge(dict(type='insert', sessionId='a', web=True, text='duplicate'))
        self.assertTrue(d.send_bridge.call_args.args[0]['cancelled'])
        self.assertEqual([h['text'] for h in d.history], ['first'])
        self.assertEqual(d.background, {})
        self.assertIs(d.current, b)
        self.assertIsNone(b.live.stop_at)
        self.assertEqual(len(d.clips) + len(list(d.new_buffers())), 1)

    def test_cancellation_is_scoped_to_one_task(self):
        d = self.start_pair()
        d.on_key('cancel')
        self.assertTrue(d.current.cancelled)
        self.assertFalse(d.background['a'].cancelled)
        d.on_panel(dict(action='cancel-job', sessionId='a'))
        self.assertEqual(d.background, {})
        self.assertEqual(len(d.clips) + len(list(d.new_buffers())), 0)

    def test_f8_during_network_wait_keeps_audio_and_ignores_late_result(self):
        d = self.start_pair()
        d.on_key('toggle', 14)
        mic = d.current.live
        d.on_bridge(dict(type='status', sessionId='b', phase='transcribing'))
        d.on_bridge(dict(type='progress', sessionId='b', waiting=True))
        self.assertTrue(d.current.can_keep)
        d.on_key('cancel')
        self.assertIs(d.clips['b'][0], mic)
        self.assertEqual(d.current.retry_id, 'b')
        d.command.assert_called_with('cancel', job=d.current)
        d.on_bridge(dict(type='status', sessionId='b', phase='cancelled'))
        d.on_bridge(dict(type='insert', sessionId='b', text='late', web=True))
        self.assertTrue(d.send_bridge.call_args.args[0]['cancelled'])
        self.assertEqual(d.current.retry_id, 'b')
        self.assertEqual(list(d.background), ['a'])

    def test_save_waiting_job_does_not_affect_foreground(self):
        d = self.start_pair()
        a = d.background['a']
        d.on_bridge(dict(type='status', sessionId='a', phase='starting', waiting=True))
        self.assertEqual(a.stage, '等待网络')
        mic = a.live
        d.on_panel(dict(action='cancel-job', sessionId='a'))
        d.command.assert_called_with('cancel', job=a)
        self.assertIs(d.clips['a'][0], mic)
        self.assertIsNone(d.current.live.stop_at)
        self.assertFalse(d.current.waiting)
        self.assertFalse(d.background)

    def test_recovered_connection_restores_normal_cancel_semantics(self):
        d = self.start_pair()
        d.on_key('toggle', 14)
        d.on_bridge(dict(type='status', sessionId='b', phase='transcribing'))
        for waiting in (True,False):
            d.on_bridge(dict(type='progress', sessionId='b', waiting=waiting))
            self.assertEqual(d.current.can_keep, waiting)
        d.on_key('cancel')
        self.assertFalse(d.clips)
        self.assertTrue(d.current.cancelled)

    def test_loss_of_both_pages_keeps_two_utterances_and_continues_capture(self):
        d = self.start_pair()
        d.drop_bridge()
        self.assertEqual(list(d.clips), ['a'])
        d.clip_event.assert_called_with('retained', 'a', 'a')
        self.assertTrue(d.current.live.detached)
        self.assertIsNone(d.current.live.stop_at)
        d.on_key('toggle', 14)
        self.assertEqual(list(d.clips), ['a', 'b'])
        self.assertEqual(len(d.clips) + len(list(d.new_buffers())), 2)
        self.assertNotEqual(d.clips['a'][0], d.clips['b'][0])

    def test_start_while_chrome_connects_preserves_order_without_binding_the_later_tab(self):
        d = self.start_pair(connected=False)
        d.on_bridge(dict(type='mode', parallel=True, bufferedMic=True))
        self.assertEqual([c.kwargs['mic'] for c in d.command.call_args_list], ['a', 'b'])
        self.assertTrue(all(c.kwargs['target']['lateBind'] for c in d.command.call_args_list))
        self.assertIsNone(d.background['a'].pending)
        self.assertIsNone(d.current.pending)

    def test_failed_predecessor_can_be_retried_after_newer_task_finishes(self):
        d = self.start_pair()
        d.on_key('toggle', 13)
        d.on_bridge(dict(type='status', sessionId='b', phase='done'))
        d.on_bridge(dict(type='status', sessionId='a', phase='error', status='network'))
        self.assertEqual(d.current.retry_id, 'a')
        self.assertEqual(list(d.clips), ['a'])
        self.assertEqual(d.show.call_args.kwargs['audioId'], 'a')

    def test_connection_probe_does_not_replace_bridge(self):
        d = self.d
        d.bridge = original = Mock()
        d.current.live = mic = Mock()
        server = Mock()
        conn = Mock()
        server.accept.return_value = (conn, None)
        conn.recv.return_value = b''
        d.accept_bridge(server)
        d.read_candidate()
        self.assertIs(d.bridge, original)
        original.close.assert_not_called()
        mic.close.assert_not_called()
        conn.close.assert_called_once()

    def test_cancel_discards_queued_audio_and_command(self):
        d = self.d
        d.current.live = mic = Mock(detached=False)
        d.current.pending = {'action':'toggle'}
        d.on_key('cancel')
        mic.close.assert_called_once()
        self.assertIsNone(d.current.pending)
        self.assertIsNone(d.current.live)
        d.command.assert_not_called()

    @patch('dictate.audio.subprocess.Popen')
    def test_audio_is_queued_once_in_order_then_padded_and_cleared(self, launch):
        capture, output = Mock(), Mock()
        launch.side_effect = [capture, output]
        with patch('os.set_blocking'):
            mic = BufferedMic('fixture', 'Dictate-test', 0)
        with patch('os.read', side_effect=[b'ab'*2500, b'cd'*300]):
            mic.read()
            self.assertIsNone(mic.writer())
            mic.play()
            mic.read()
        capture.communicate.return_value = (b'ef'*200, None)
        mic.finish(1)
        self.assertEqual(mic.duration_ms, round(6000 * 1000 / mic.BYTES_PER_SECOND))
        capture.kill.assert_called_once()
        self.assertIsNone(mic.fileno())
        actual = bytearray()
        def partial_write(_, buf):
            actual.extend(buf[:900])
            return min(len(buf), 900)
        with patch('os.write', side_effect=partial_write):
            while mic.writer() is not None:
                mic.write()
        self.assertEqual(actual.strip(b'\0'), b'ab'*2500+b'cd'*300+b'ef'*200)
        self.assertTrue(actual.endswith(bytes(4000)))
        mic.detach()
        output.kill.assert_called_once()
        launch.side_effect = [Mock()]
        with patch('os.set_blocking'):
            mic.replay(2)
        self.assertNotEqual(mic.name, 'Dictate-test')
        self.assertIsNone(mic.fileno())
        self.assertEqual(launch.call_args.args[0][0], 'pw-cat')
        self.assertEqual(launch.call_count, 3)
        mic.play()
        self.assertEqual(mic.data, actual)  # no extra leading/trailing silence
        mic.close()
        self.assertFalse(mic.data)

    def test_bridge_loss_during_speech_keeps_input_until_second_f9(self):
        d = self.d
        d.current.pending_insert, d.current.pending, d.current.phase = None, None, 'recording'
        d.current.live = mic = Mock(stop_at=None, first_ms=8, pcm=b"a", BYTES_PER_SECOND=96000)
        mic.detach.side_effect = lambda: setattr(mic, 'detached', True)
        mic.finish.side_effect = lambda *args: setattr(mic, 'stop_at', 12)
        d.bridge = Mock()
        d.drop_bridge()
        mic.close.assert_not_called()
        self.assertIs(d.current.live, mic)
        d.on_key('toggle', key_at=12)
        self.assertIsNone(d.current.live)
        self.assertIs(next(iter(d.clips.values()))[0], mic)
        self.assertTrue(d.show.call_args.kwargs['retryAudio'])
        d.on_bridge({'type':'mode','bufferedMic':True})
        self.assertEqual(d.current.phase, 'error')
        mic.data = b'pcm'
        mic.name = 'Dictate-retry'
        with patch.object(BufferedMic, 'open') as new_input:
            d.on_key('cancel', key_at=22)
            new_input.assert_not_called()
        mic.replay.assert_called_once_with(22)
        self.assertIsNone(d.current.retry_id)
        self.assertIs(d.current.live, mic)
        d.command.assert_called_with('toggle', target=self.target, keyAt=22000, mic=mic.name)

    def test_click_retries_only_current_failed_audio(self):
        d = self.d
        d.extension_ready = True
        d.current.pending_insert, d.current.pending, d.current.phase = None, None, 'transcribing'
        d.current.session_id = 'original'
        d.current.saved_audio = mic = Mock(data=b'pcm', pcm=b'pcm', BYTES_PER_SECOND=96000)
        mic.name = 'Dictate-replayed'
        d.on_status({'phase':'error','status':'网络中断'})
        d.on_panel({'action':'retry-audio','audioId':'old'})
        mic.replay.assert_not_called()
        with patch.object(BufferedMic,'open') as new_input:
            for _ in range(2):
                d.on_panel({'action':'retry-audio','audioId':'original'})
            new_input.assert_not_called()
        mic.replay.assert_called_once()
        self.assertIs(d.current.live, mic)
        self.assertIs(d.clips['original'][0], mic)
        d.command.assert_called_once()

    def test_new_dictation_does_not_erase_a_failed_clip(self):
        d = self.d
        d.extension_ready = True
        d.current.pending_insert, d.current.pending, d.current.phase = None, None, 'transcribing'
        d.current.session_id = 'old'
        d.current.saved_audio = mic = Mock(pcm=b"a", BYTES_PER_SECOND=96000)
        d.on_status({'phase':'error','status':'网络中断'})
        d.on_key('toggle')
        self.assertFalse(d.current_retry)
        d.on_status({'phase':'done'})
        self.assertIs(next(iter(d.clips.values()))[0], mic)
        mic.close.assert_not_called()
        d.on_panel({'action':'discard-audio','audioId':'old'})
        mic.close.assert_called_once()
        self.assertEqual(d.current.phase,'done')

    def queue_recording(self, key):
        d = self.d
        d.current.pending_insert, d.current.pending, d.current.phase = None, None, 'transcribing'
        d.extension_ready = True
        d.current.session_id = key
        d.current.saved_audio = mic = Mock(pcm=b'pcm', data=b'pcm', BYTES_PER_SECOND=96000)
        mic.name = key + '-retry'
        d.on_status({'phase':'error', 'status':'网络中断'})
        return mic

    def test_failed_audio_has_no_timer_or_silent_eviction(self):
        a, b = self.queue_recording('a'), self.queue_recording('b')
        d = self.d
        d.recording = d.grab_retry = None
        with patch('dictate.daemon.time.monotonic', return_value=1e12):
            self.assertIsNone(d.timeout())
            d.on_panel({'action':'retry-audio','audioId':'a'})
        self.assertIs(d.current.live, a)
        self.assertEqual(list(d.clips), ['a','b'])
        d.on_panel({'action':'discard-audio','audioId':'a'})
        d.on_key('cancel')
        d.on_status({'phase':'cancelled'})
        a.close.assert_not_called()
        self.assertIs(d.clips['a'][0],a)
        d.set_sleep(True)
        self.assertFalse(d.clips)
        a.close.assert_called_once()
        b.close.assert_called_once()

    def test_further_failure_preserves_id_and_success_releases_only_that_audio(self):
        d = self.d
        a, b = self.queue_recording('a'), self.queue_recording('b')
        a.stop_at = 3
        d.on_panel({'action':'retry-audio','audioId':'a'})
        d.on_status({'phase':'error','status':'中断'})
        self.assertEqual(d.current.retry_id, 'a')
        self.assertEqual(len(d.clips), 2)
        d.on_key('cancel')
        d.on_status({'phase':'transcribing'})
        d.send_bridge=Mock()
        d.complete_insert({'web':True, 'text':'好的'})
        self.assertEqual(list(d.clips), ['b'])
        a.close.assert_called_once()
        b.close.assert_not_called()

    def test_device_reconnect_never_reopens_live_input_or_changes_session(self):
        d = self.d
        d.current.live = mic = Mock(name='source', ready=False, detached=False)
        mic.name, d.current.session_id = 'old-device', 'same-session'
        mic.renew_output.side_effect = lambda: setattr(mic,'name','new-device')
        d.send_bridge = Mock()
        message = dict(type='renew-audio',sessionId=d.current.session_id,mic=mic.name)
        with patch.object(BufferedMic,'open') as capture:
            d.on_bridge(dict(message,sessionId='stale'))
            mic.renew_output.assert_not_called()
            d.on_bridge(message)
            self.assertEqual(d.send_bridge.call_args.args[0]['mic'],'new-device')
            self.assertEqual(d.current.session_id,'same-session')
            mic.ready = True
            d.on_bridge(dict(message,mic=mic.name))
            self.assertFalse(d.send_bridge.call_args.args[0]['ok'])
            capture.assert_not_called()
            mic.renew_output.assert_called_once()

    def test_full_list_blocks_capture_until_one_clip_resolved(self):
        d = self.d
        d.settings['instantMic'] = True
        for i in range(10):
            self.queue_recording(str(i))
        with patch.object(BufferedMic,'open') as capture:
            d.on_key('toggle')
            capture.assert_not_called()
        self.assertEqual(len(d.clips),10)
        self.assertIn('未录音', d.show.call_args.args[1])

    def test_never_auto_paste_replayed_or_unbound_text(self):
        d = self.d
        d.paste, d.send_bridge = Mock(), Mock()
        for reason in [None, 'replay']:
            d.current.saved_audio = Mock(stop_reason=reason)
            d.complete_insert({'target':self.target,'text':'文字'})
            self.assertFalse(d.send_bridge.call_args.args[0]['ok'])
            self.assertEqual(d.history[0]['tag'],'pending')
            self.assertEqual(d.current.pending_insert,'文字')
        d.paste.assert_not_called()

    def test_receiving_text_releases_audio_even_if_paste_failed(self):
        d = self.d
        d.current.live = mic = Mock(stop_at=9,first_ms=3)
        d.current.phase,d.current.pending_insert = 'recording',None
        d.on_status({'phase':'transcribing'})
        self.assertIsNone(d.current.live)
        self.assertIs(d.current.saved_audio, mic)
        self.assertIsNone(d.current.retry_id)
        d.paste = Mock(side_effect=ValueError('目标已更换'))
        d.remember, d.send_bridge = Mock(),Mock()
        d.complete_insert({'text':'返回结果'})
        d.on_status({'phase':'error'})
        self.assertEqual(d.current.pending_insert, '返回结果')
        self.assertIsNone(d.current.saved_audio)
        self.assertTrue(d.show.call_args.kwargs['retryInsert'])
        mic.close.assert_called_once()

    def test_sleep_cancels_pending_wake(self):
        d = self.d
        d.current.pending = dict(action='toggle', target=self.target, deadline=90, launchedAt=1)
        d.on_panel({'action': 'sleep'})
        d.on_bridge({'type': 'mode', 'sleeping': False})
        self.assertTrue(d.sleeping)
        self.assertIsNone(d.current.pending)
        d.command.assert_called_once_with('sleep')

    def test_reconnect_preserves_elapsed_time(self):
        d = self.d
        d.current.pending = d.current.pending_insert = None
        d.current.phase = 'error'
        d.grab = Mock()
        with patch('dictate.daemon.time.monotonic', return_value=100):
            d.on_bridge({'type':'mode', 'phase':'recording', 'elapsedMs':12000, 'limitMs':90000})
        self.assertEqual(d.recording['start'], 88)
        self.assertEqual(d.recording['limit'], 90)

    def test_meter_restarts_after_eof_on_same_source(self):
        m = Meter()
        m._chrome_source = Mock(return_value='same-mic')
        m._start = Mock()
        m.refresh()
        m.proc = Mock()
        with patch('dictate.audio.os.read', return_value=b''):
            m.read()
        m.refresh()
        self.assertEqual(m._start.call_count, 2)

    @patch('dictate.daemon.time.monotonic')
    def test_pause_needs_actual_samples_and_stops_once(self, now):
        d = self.d
        now.return_value = 1
        d.start_recording(480000)
        d.on_level(0.3)
        now.return_value = 5
        d.recording_tick()
        d.on_level(0)
        d.recording_tick()
        d.command.assert_not_called()
        d.on_level(0.3)
        for i in range(1, 9):
            now.return_value = 5 + i / 2
            d.on_level(0)
            d.recording_tick()
        d.command.assert_called_once()

    @patch('dictate.daemon.xtest.fake_input')
    @patch('dictate.daemon.set_clipboard')
    @patch('dictate.daemon.get_clipboard', side_effect=[b'original', b'first', b'copied'])
    def test_overlapping_pastes_and_manual_copy(self, get, put, send):
        d = self.d
        d.paste('first', self.target)
        d.paste('second', self.target)
        self.assertEqual(d.restore[2], b'original')
        with patch('dictate.daemon.time.monotonic', return_value=d.restore[0]+1), patch('subprocess.run') as run:
            d.restore_clipboard()
            run.assert_not_called()
        self.assertIsNone(d.restore)

    @patch('dictate.daemon.xtest.fake_input')
    @patch('dictate.daemon.set_clipboard')
    @patch('dictate.daemon.get_clipboard', return_value=b'original')
    def test_late_focus_change_still_schedules_restore(self, get, put, send):
        self.d.focus.side_effect = [self.target, self.target, {'window':2, 'focus':2}]
        with self.assertRaises(ValueError):
            self.d.paste('first', self.target)
        send.assert_not_called()
        self.assertEqual(self.d.restore[2], b'original')


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='dictate-install-unit-')
        self.home = Path(self.temp.name)
        self.root = self.home / 'installation'
        self.hosts = [self.home / 'chrome/host.json', self.home / 'chromium/host.json']
        self.stack = contextlib.ExitStack()
        replacements = {'INSTALL': self.root, 'AUTOSTART': self.home / 'autostart.desktop',
                        'COMMAND': self.home / 'bin/dictate'}
        for name, value in replacements.items():
            self.stack.enter_context(patch.object(install, name, value))
        self.stack.enter_context(patch.object(install, 'manifests', return_value=self.hosts))
        self.stack.enter_context(patch.object(install, 'environment_checks', return_value=[]))
        self.stack.enter_context(patch.object(install, 'prepare_python', return_value=Path(sys.executable)))
        self.stack.enter_context(patch.object(install, 'daemon_pid', return_value=None))
        self.stack.enter_context(patch.object(install, 'stop_daemon'))
        self.stack.enter_context(patch.object(install, 'start_daemon', return_value=None))
        self.stack.enter_context(patch.object(install, 'verify_started'))
        self.stack.enter_context(patch.object(install.subprocess, 'run'))
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))

    def tearDown(self):
        self.stack.close()
        self.temp.cleanup()

    def test_install_repeat_update_uninstall_preserves_user_settings(self):
        settings = self.home / 'settings.json'
        settings.write_text('{"sounds":true}')
        install.install()
        first = os.readlink(self.root / 'current')
        self.assertTrue((self.root / 'current/dictate/daemon.py').is_file())
        self.assertEqual(json.loads(self.hosts[0].read_text())['allowed_origins'], ['chrome-extension://' + install.extension_id(self.root / 'extension') + '/'])
        browser = self.root / 'extension'
        self.assertTrue((browser / 'background/index.js').is_file())
        self.assertFalse(browser.is_symlink())
        first_id = install.extension_id(browser)
        (browser / 'obsolete.js').touch()
        install.install()
        self.assertFalse((browser / 'obsolete.js').exists())
        self.assertEqual(first_id, install.extension_id(browser))
        self.assertNotEqual(first, os.readlink(self.root / 'current'))
        install.update(install.SOURCE)
        install.uninstall()
        self.assertFalse(self.root.exists())
        self.assertFalse(install.COMMAND.exists())
        self.assertTrue(all(not h.exists() for h in self.hosts))
        self.assertEqual(settings.read_text(), '{"sounds":true}')

    def test_failure_after_switch_restores_previous_program_and_configuration(self):
        install.install()
        target = os.readlink(self.root / 'current')
        manifest = self.hosts[0].read_bytes()
        command = install.COMMAND.read_bytes()
        old = self.root / 'extension/manifest.json'
        old.write_text('old manifest')
        with patch.object(install, 'verify_started', side_effect=RuntimeError('failed boot')):
            with self.assertRaisesRegex(RuntimeError, 'failed boot'):
                install.install()
        self.assertEqual(old.read_text(), 'old manifest')
        self.assertEqual(os.readlink(self.root / 'current'), target)
        self.assertEqual(self.hosts[0].read_bytes(), manifest)
        self.assertEqual(install.COMMAND.read_bytes(), command)
        self.assertEqual(len(list((self.root / 'releases').iterdir())), 1)

    def test_first_install_failure_removes_partial_installation(self):
        with patch.object(install, 'verify_started', side_effect=RuntimeError('failed boot')):
            with self.assertRaises(RuntimeError):
                install.install()
        self.assertFalse(self.root.exists())
        self.assertFalse(install.COMMAND.exists())
        self.assertTrue(all(not h.exists() for h in self.hosts))

    def test_custom_root_cannot_erase_unrelated_files(self):
        self.root.mkdir()
        keep = self.root / 'notes'
        keep.write_text('keep')
        with self.assertRaises(ValueError):
            install.install()
        with self.assertRaises(RuntimeError):
            install.uninstall()
        self.assertEqual(keep.read_text(), 'keep')

    def test_incomplete_source_and_failed_preflight_do_not_modify_installation(self):
        with self.assertRaises(ValueError):
            install.install(self.home)
        with patch.object(install, 'environment_checks', return_value=[{'required': True, 'ok': False, 'name': 'X11', 'detail': 'missing'}]):
            with self.assertRaises(RuntimeError):
                install.install()
        self.assertFalse(self.root.exists())


class DiagnosticsTests(unittest.TestCase):
    def test_stale_status_is_not_reported_as_a_running_service_or_transcript(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            (cache / 'desktop-status.json').write_text(json.dumps({'pid': 99999999, 'connected': True, 'text': 'private'}))
            with patch.object(doctor, 'CACHE', cache):
                result = doctor.installed_status()
            self.assertFalse(result['running'])
            self.assertFalse(result['connected'])
            self.assertNotIn('private', json.dumps(result))


class OptionalAudioTests(unittest.TestCase):
    def test_missing_libpulse_keeps_the_optional_meter_disabled(self):
        import builtins
        original = builtins.__import__
        def without_libpulse(name, *args, **kwargs):
            if name == 'pulsectl':
                raise OSError('libpulse.so.0: cannot open shared object file')
            return original(name, *args, **kwargs)
        source = Path(__file__).resolve().parents[2] / 'native/dictate/audio.py'
        spec = importlib.util.spec_from_file_location('dictate._optional_audio_test', source)
        module = importlib.util.module_from_spec(spec)
        with patch('builtins.__import__', side_effect=without_libpulse):
            spec.loader.exec_module(module)
        self.assertIsNone(module.pulsectl)
        self.assertIsNone(module.Meter()._chrome_source())


if __name__ == '__main__':
    unittest.main()
