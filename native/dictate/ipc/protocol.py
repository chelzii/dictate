"""Newline-delimited JSON used by the bridge and panel."""
import json
import struct

class Lines:
    """Newline-delimited JSON over a byte stream."""

    def __init__(self):
        self.buffer = b''

    def feed(self, chunk):
        self.buffer += chunk
        *lines, self.buffer = self.buffer.split(b'\n')
        out = []
        for line in lines:
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
        return out


MAX_MESSAGE = 1024 * 1024


def chrome_frame(message):
    data = json.dumps(message, ensure_ascii=False).encode()
    return struct.pack('=I', len(data)) + data


def chrome_messages(buffer):
    """Consume complete native messaging frames, leaving any partial frame in place."""
    while len(buffer) >= 4:
        size, = struct.unpack_from('=I', buffer)
        if size > MAX_MESSAGE:
            raise ValueError('Chrome message too large')
        if len(buffer) < 4 + size:
            return
        body = buffer[4:4 + size]
        del buffer[:4 + size]
        yield body.replace(b'\n', b' ') + b'\n'
