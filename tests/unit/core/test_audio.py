import unittest

from dictate.core.audio import InputQuality


class InputQualityTests(unittest.TestCase):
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
        q.settings(.9, False)
        for _ in range(24):
            q.observe(.006)
        self.assertEqual(q.volume, 90)
        self.assertEqual(q.issue(), 'ok')
        self.assertEqual(q.summary()['peakDbfs'], -44.4)
        self.assertEqual(q.meter_level(.006), .06)

    def test_low_volume_and_mute_take_priority_then_recover(self):
        q = InputQuality('FL')
        q.settings(.0784, False)
        self.assertIn('8%', q.warning(0))
        self.assertEqual(q.issue(), 'lowVolume')
        q.settings(.8, True)
        self.assertEqual(q.issue(), 'muted')
        q.settings(.8, False)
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
