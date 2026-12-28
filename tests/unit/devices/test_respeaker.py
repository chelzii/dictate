import unittest
from unittest.mock import Mock, patch

from dictate.devices.respeaker import flex_channel, read_flex_routes


def device(product='reSpeaker Flex XVF3800 C16K2Ch', volumes=(.8, .8), muted=False):
    d = Mock(proplist={'device.product.name': product}, description=product, mute=muted,
             channel_list=['front-left', 'front-right'])
    d.name = 'alsa_input.usb-test'
    d.volume.values = volumes
    return d


class RespeakerTests(unittest.TestCase):
    @patch('dictate.devices.respeaker.shutil.which', return_value='/opt/bin/xvf_host')
    @patch('dictate.devices.respeaker.subprocess.check_output')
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
