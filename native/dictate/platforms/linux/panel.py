"""Own the non-focusing GTK panel. A stalled display must never stall capture."""
import json
import os
import subprocess
from .paths import CACHE, GTK_PYTHON
from ...ipc.protocol import Lines


class Panel:
    def __init__(self):
        self.proc = None
        self.lines = Lines()
        self.pending = {}
        self.partial = b''

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def send(self, message):
        if not self.alive():
            self.close()
            with (CACHE / 'hud-errors.log').open('a') as log:
                self.proc = subprocess.Popen(
                    [GTK_PYTHON, '-m', 'dictate.platforms.linux.overlay'], stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=log, bufsize=0)
            os.set_blocking(self.proc.stdin.fileno(), False)
            self.lines = Lines()
            self.on_spawn()
        kind = message.get('type', 'status')
        if kind == 'status':
            self.pending.pop('level', None)
            self.pending.pop('detail', None)
        # Only the newest value of each kind matters. Finish a partial JSON line first.
        self.pending[kind] = message
        self.flush()

    def writer(self):
        if self.alive() and (self.partial or self.pending):
            return self.proc.stdin.fileno()

    def flush(self):
        if not self.alive():
            return
        for kind in (None, 'status', 'detail', 'menu', 'level'):
            if kind is None:
                data = self.partial
            elif kind in self.pending:
                data = (json.dumps(self.pending[kind], ensure_ascii=False) + '\n').encode()
            else:
                continue
            if not data:
                continue
            try:
                count = os.write(self.proc.stdin.fileno(), data)
            except BlockingIOError:
                return
            except OSError:
                self.close()
                return
            self.pending.pop(kind, None)
            self.partial = data[count:]
            if self.partial:
                return

    def on_spawn(self):
        """Replaced by the daemon to replay menu state into a fresh panel."""

    def fileno(self):
        return self.proc.stdout.fileno() if self.alive() else None

    def read(self):
        chunk = os.read(self.proc.stdout.fileno(), 65536)
        if not chunk:
            self.close()
            return []
        return self.lines.feed(chunk)

    def close(self):
        proc, self.proc = self.proc, None
        self.pending.clear()
        self.partial = b''
        if proc is not None:
            proc.stdin.close()
            proc.stdout.close()
            if proc.poll() is None:
                proc.terminate()
