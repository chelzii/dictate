import unittest
from unittest.mock import Mock, patch

from dictate.audio import BufferedMic, InputQuality, use_respeaker_left
from dictate.daemon import Daemon


def device(product='reSpeaker Flex XVF3800 C16K2Ch', volumes=(.8, .8), muted=False):
    d = Mock(proplist={'device.product.name': product}, description=product, mute=muted,
             channel_list=['front-left', 'front-right'])
    d.name = 'alsa_input.usb-test'
    d.volume.values = volumes
    return d


class InputQualityTests(unittest.TestCase):
    def test_left_is_specific_to_stereo_flex(self):
        d = device()
        self.assertTrue(use_respeaker_left(d))
        self.assertFalse(use_respeaker_left(device('reSpeaker Flex XVF3800 C16K6Ch')))
        self.assertFalse(use_respeaker_left(device('USB stereo microphone')))
        d.channel_list = ['mono']
        self.assertFalse(use_respeaker_left(d))

    @patch('dictate.audio.subprocess.Popen')
    @patch('dictate.audio.pulsectl')
    def test_flex_capture_can_switch_back_to_default_without_changing_relay(self, pulse, launch):
        pulse.Pulse.return_value.__enter__.return_value.source_default_get.return_value = device()
        with patch('os.set_blocking'):
            for prefer_left in [True, False]:
                mic = BufferedMic.open(0, prefer_left=prefer_left)
                capture = launch.call_args_list[-2].args[0]
                relay = launch.call_args_list[-1].args[0]
                self.assertEqual('FL' in capture, prefer_left)
                self.assertNotIn('FL', relay)
                self.assertEqual(relay[relay.index('--channels')+1], '1')
                self.assertEqual(mic.quality.volume, 80)
                mic.close()

    def test_low_volume_and_mute_take_priority_then_recover(self):
        q = InputQuality(left=True)
        q.settings(device(volumes=(.0784, .8)))
        self.assertIn('8%', q.warning(0))
        self.assertEqual(q.issue(), 'lowVolume')
        q.settings(device(muted=True))
        self.assertEqual(q.issue(), 'muted')
        q.settings(device())
        self.assertEqual(q.warning(0), '')
        self.assertEqual(q.issue(), 'short')

    def test_distinguish_silence_quiet_and_normal_with_a_single_transient(self):
        q = InputQuality()
        for _ in range(80):
            q.observe(1/32768)
        self.assertEqual(q.summary()['peakDbfs'], -90.3)
        self.assertEqual(q.issue(), 'silent')
        q.observe(.25)
        self.assertIn('几乎没有', q.warning(3))
        for _ in range(12):
            q.observe(.005)
        self.assertIn('偏小', q.warning(3))
        self.assertEqual(q.issue(), 'quiet')
        for _ in range(12):
            q.observe(.07)
        self.assertFalse(q.warning(4))
        self.assertEqual(q.issue(), 'ok')

    def test_repeated_peaks_warn_but_do_not_latch_the_display(self):
        q = InputQuality()
        q.observe(1)
        self.assertFalse(q.warning(.04))
        q.observe(.9991)
        q.observe(1)
        self.assertIn('满幅', q.warning(.13))
        for _ in range(30):
            q.observe(.1)
        self.assertFalse(q.warning(2))
        self.assertEqual(q.issue(), 'hot')

    @patch('dictate.daemon.time.monotonic')
    def test_quiet_words_keep_pause_timer_alive_after_normal_onset(self, clock):
        d = Daemon.__new__(Daemon)
        d.panel = d.meter = Mock()
        d.live = Mock()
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
        d.settings = {'autoStopOnPause': False}
        d.panel = Mock()
        d.meter = Mock()
        d.live = Mock(ready=True, stop_at=None, quality=InputQuality())
        d.live.quality.settings(device(volumes=(.08,.08)))
        for _ in range(8):
            d.live.quality.observe(.06)
        d.start_recording(480000)
        d.recording_tick()
        d.recording_tick()
        self.assertEqual(d.panel.send.call_count, 1)
        self.assertIn('8%', d.panel.send.call_args.args[0]['text'])
        d.live.refresh_volume.side_effect = lambda: d.live.quality.settings(device())
        d.recording['nextRefresh'] = 0
        d.recording_tick()
        self.assertEqual(d.panel.send.call_args.args[0]['text'], '')
        d.live.finish.assert_not_called()


if __name__ == '__main__':
    unittest.main()
