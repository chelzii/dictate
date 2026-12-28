"""State of one dictation. A retry borrows its original audio buffer."""
from dataclasses import dataclass

from ..config import ACTIVE_PHASES
from ..platforms.interfaces import Editor, Microphone



@dataclass
class Job:
    session_id: str | None = None
    phase: str = 'idle'
    live: Microphone | None = None
    saved_audio: Microphone | None = None
    editor: Editor | None = None
    pending: dict | None = None
    pending_insert: str | None = None
    deferred: tuple | None = None
    retry_id: str | None = None
    detached_error: dict | None = None
    preview: str | None = None
    mic_failure: str | None = None
    cancelled: bool = False
    committing: bool = False
    delivered: bool = False
    queued: bool = False
    waiting: bool = False
    editor_hint: str | None = None
    copy_only: bool | None = None
    backlog_ms: int = 0
    reconnected: bool = False
    started: float = 0

    @property
    def active(self):
        return self.phase in ACTIVE_PHASES and not self.cancelled

    @property
    def stage(self):
        if self.committing:
            return '回填中'
        if self.waiting:
            return '等待网络'
        if self.queued:
            return '排队中'
        return '转写中' if self.phase == 'transcribing' else '传送中'

    @property
    def can_keep(self):
        return self.waiting and self.stopped and not self.committing and bool(self.saved_audio or self.live)

    @property
    def stopped(self):
        return self.phase == 'transcribing' or (self.live is not None and self.live.stop_at is not None)
