import unittest
from unittest.mock import Mock, patch

from dictate.audio import BufferedMic, InputQuality, flex_channel, read_flex_routes
from dictate.daemon import Daemon


def device(product='reSpeaker Flex XVF3800 C16K2Ch', volumes=(.8, .8), muted=False):
    d = Mock(proplist={'device.product.name': product}, description=product, mute=muted,
             channel_list=['front-left', 'front-right'])
    d.name = 'alsa_input.usb-test'
    d.volume.values = volumes
    return d


class InputQualityTests(unittest.TestCase):
    @patch('dictate.audio.shutil.which', return_value='/opt/bin/xvf_host')
    @patch('dictate.audio.subprocess.check_output')
    def test_route_follows_dsp_not_physical_side(self, command, which):
        command.return_value = 'AUDIO_MGR_OP_ALL: [8, 0, 1, 0, 1, 2, 7, 3, 1, 1, 1, 3]\nDone!'
        command.return_value += '\nAEC_ASROUTONOFF: [1]'
        routes = read_flex_routes()
        self.assertEqual(flex_channel(device(), routes, 'auto'), 'FL')
        self.assertEqual(flex_channel(device(), routes, 'asr'), 'FR')
        swapped = {'FL': [7, 3], 'FR': [6, 3]}
        self.assertEqual(flex_channel(device(), swapped, 'auto'), 'FR')
        self.assertEqual(flex_channel(device(), swapped, 'asr'), 'FL')
        self.assertIsNone(flex_channel(device(), swapped, 'mix'))
        self.assertIsNone(flex_channel(device(), {}, 'auto'))
        command.return_value = command.return_value.replace('AEC_ASROUTONOFF: [1]', 'AEC_ASROUTONOFF: [0]')
        self.assertEqual(read_flex_routes(), {'FL': [8, 0]})
        command.side_effect = OSError('no control')
        self.assertEqual(read_flex_routes(), {})

    def test_other_devices_keep_default(self):
        routes = {'FL': [8, 0], 'FR': [7, 3]}
        for name in ('reSpeaker Flex XVF3800 C16K6Ch', 'USB stereo microphone'):
            self.assertIsNone(flex_channel(device(name), routes, 'auto'))
        d = device()
        d.channel_list = ['mono']
        self.assertIsNone(flex_channel(d, routes, 'auto'))

    @patch('dictate.audio.subprocess.Popen')
    @patch('dictate.audio.pulsectl')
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

    def test_read_delays_are_not_confused_with_silence(self):
        q = InputQuality()
        for _ in range(8):
            q.observe(.12)
        q.interval(.32)
        q.interval(.01)
        for _ in range(102):
            q.observe(0)
        self.assertIn('连续', q.warning(6))
        self.assertEqual(q.summary()['readGaps'], 1)
        self.assertEqual(q.summary()['maxReadGapMs'], 320)
        self.assertEqual(q.summary()['quietRunMs'], 4080)
        q.observe(.16)
        self.assertEqual(q.warning(7),'')
        self.assertEqual(q.issue(),'ok')

    def test_fixed_gain_meter_does_not_change_raw_peak(self):
        q = InputQuality('FR')
        q.asr = True
        q.settings(device(volumes=(.8, .9)))
        for _ in range(24):
            q.observe(.006)
        self.assertEqual(q.volume, 90)
        self.assertEqual(q.issue(), 'ok')
        self.assertEqual(q.summary()['peakDbfs'], -44.4)
        self.assertEqual(q.meter_level(.006), .06)

    def test_low_volume_and_mute_take_priority_then_recover(self):
        q = InputQuality('FL')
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
        d.current.live.quality.settings(device(volumes=(.08,.08)))
        for _ in range(8):
            d.current.live.quality.observe(.06)
        d.start_recording(480000)
        d.recording_tick()
        d.recording_tick()
        self.assertEqual(d.panel.send.call_count, 1)
        self.assertIn('8%', d.panel.send.call_args.args[0]['text'])
        d.current.live.refresh_volume.side_effect = lambda: d.current.live.quality.settings(device())
        d.recording['nextRefresh'] = 0
        d.recording_tick()
        self.assertEqual(d.panel.send.call_args.args[0]['text'], '')
        d.current.live.finish.assert_not_called()


if __name__ == '__main__':
    unittest.main()
