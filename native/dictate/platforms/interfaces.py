"""Operations the session controller needs from a desktop runtime."""
from abc import ABC, abstractmethod
import time
from typing import Protocol

from ..core.audio import AudioBuffer


class Editor(Protocol):
    order_key: str

    def hint(self) -> str: ...
    def insert(self, text: str) -> object: ...
    def apply_receipt(self, receipt: object, text: str) -> None: ...
    def close(self) -> None: ...


class Microphone(AudioBuffer, ABC):
    """Each recording owns its capture and a replaceable output to the browser."""
    name: str

    def replay(self, key_at):
        # Never reopen (or even enumerate) physical inputs for a retry.
        self.renew_output()
        self.offset = 0
        self.ready = self.sent_stop = self.detached = False
        self.key_at = self.stop_at = key_at
        self.started = time.monotonic()
        self.stop_reason = 'replay'

    @abstractmethod
    def renew_output(self): ...

    @abstractmethod
    def detach(self): ...

    @abstractmethod
    def read(self) -> float | None: ...

    @abstractmethod
    def write(self): ...

    @abstractmethod
    def check(self): ...

    @abstractmethod
    def refresh_volume(self): ...

    @abstractmethod
    def finish(self, key_at, reason=None): ...

    @abstractmethod
    def close(self): ...


class DesktopHooks(ABC):
    """Implement on the OS event loop. Only editor insertion runs on worker threads."""

    @abstractmethod
    def open_mic(self, key_at: float) -> Microphone: ...

    @abstractmethod
    def focus(self) -> object: ...

    @abstractmethod
    def capture_editor(self, target) -> Editor | None: ...

    @abstractmethod
    def paste(self, text, target): ...

    @abstractmethod
    def copy_text(self, text): ...

    @property
    @abstractmethod
    def keys_held(self) -> bool: ...

    @abstractmethod
    def set_cancel_key(self, enabled): ...

    @abstractmethod
    def sound(self, name): ...

    @abstractmethod
    def chrome_running(self) -> bool: ...

    @abstractmethod
    def launch_chrome(self): ...

    @abstractmethod
    def send_bridge(self, message): ...
