import unittest
import json

from dictate.ipc.protocol import Lines


class ProtocolTests(unittest.TestCase):
    def test_fragmented_utf8_and_multiple_messages(self):
        parser = Lines()
        payload = json.dumps({'text': '中文'}, ensure_ascii=False).encode() + b'\n{"phase":"done"}\n'
        split = payload.index('中'.encode()) + 1
        self.assertEqual(parser.feed(payload[:split]), [])
        self.assertEqual(parser.feed(payload[split:]), [{'text': '中文'}, {'phase': 'done'}])

    def test_bad_json_does_not_lose_next_message(self):
        self.assertEqual(Lines().feed(b'not-json\n{"ok":true}\n'), [{'ok': True}])

    def test_native_messaging_retains_partial_header_and_utf8(self):
        from dictate.ipc.protocol import chrome_frame, chrome_messages
        frames = chrome_frame({'text': '中文'}) + chrome_frame({'done': True})
        pending = bytearray()
        messages = []
        for byte in frames:
            pending.append(byte)
            messages.extend(json.loads(line) for line in chrome_messages(pending))
        self.assertEqual(messages, [{'text': '中文'}, {'done': True}])
        self.assertFalse(pending)

    def test_reject_oversized_message_before_body(self):
        import struct
        from dictate.ipc.protocol import MAX_MESSAGE, chrome_messages
        with self.assertRaises(ValueError):
            list(chrome_messages(bytearray(struct.pack('=I', MAX_MESSAGE + 1))))
