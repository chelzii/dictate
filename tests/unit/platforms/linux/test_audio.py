import unittest
from unittest.mock import Mock, patch

from dictate.core.audio import InputQuality
from dictate.platforms.linux.audio import BufferedMic
from dictate.platforms.linux.runtime import Daemon


def device(product='reSpeaker Flex XVF3800 C16K2Ch', volumes=(.8, .8), muted=False):
    d = Mock(proplist={'device.product.name': product}, description=product, mute=muted,
             channel_list=['front-left', 'front-right'])
    d.name = 'alsa_input.usb-test'
    d.volume.values = volumes
    return d


class InputQualityTests(unittest.TestCase):
    @patch('dictate.platforms.linux.audio.subprocess.Popen')
    @patch('dictate.platforms.linux.audio.pulsectl')
    def test_flex_capture_can_switch_back_to_default_without_changing_relay(self, pulse, launch):
        pulse.Pulse.return_value.__enter__.return_value.source_default_get.return_value = device()
        with patch('os.set_blocking'):
            for mode in ('auto', 'asr', 'mix'):
                mic = BufferedMic.open(0, routes={'FL': [8, 0], 'FR': [7, 3]}, mode=mode)
                capture = launch.call_args_list[-2].args[0]
                relay = launch.call_args_list[-1].args[0]
                self.assertEqual('FL' in capture, mode == 'auto')
                self.assertEqual('FR' in capture, mode == 'asr')
                self.assertNotIn('FL', relay)
                self.assertEqual(relay[relay.index('--channels')+1], '1')
                self.assertEqual(mic.quality.volume, 80)
                mic.close()

    @patch('dictate.platforms.linux.runtime.time.monotonic')
    def test_quiet_words_keep_pause_timer_alive_after_normal_onset(self, clock):
        d = Daemon.__new__(Daemon)
        d.init_jobs()
        d.panel = d.meter = Mock()
        d.current.live = Mock()
        clock.return_value = 10
        d.start_recording(480000)
        d.on_level(.03)
        self.assertIsNone(d.recording['lastVoice'])
        d.on_level(.08)
        clock.return_value = 10.5
        d.on_level(.03)
        self.assertEqual(d.recording['lastVoice'], 10.5)
        clock.return_value = 11
        d.on_level(.004)
        self.assertEqual(d.recording['lastVoice'], 10.5)

    def test_volume_warning_updates_only_when_changed_without_stopping_audio(self):
        d = Daemon.__new__(Daemon)
        d.init_jobs()
        d.settings = {'autoStopOnPause': False}
        d.panel = Mock()
        d.meter = Mock()
        d.current.live = Mock(ready=True, stop_at=None, quality=InputQuality())
        d.current.live.quality.settings(.08, False)
        for _ in range(8):
            d.current.live.quality.observe(.06)
        d.start_recording(480000)
        d.recording_tick()
        d.recording_tick()
        self.assertEqual(d.panel.send.call_count, 1)
        self.assertIn('8%', d.panel.send.call_args.args[0]['text'])
        d.current.live.refresh_volume.side_effect = lambda: d.current.live.quality.settings(.8, False)
        d.recording['nextRefresh'] = 0
        d.recording_tick()
        self.assertEqual(d.panel.send.call_args.args[0]['text'], '')
        d.current.live.finish.assert_not_called()


if __name__ == '__main__':
    unittest.main()
