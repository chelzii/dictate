"""In-memory recovery limits and history, independent of the microphone driver."""
import collections
import os
import time

from ..config import HISTORY_SIZE
from .audio import AudioBuffer

MAX_ACTIVE = 5
MAX_AUDIO_COUNT = 10
MAX_AUDIO_BYTES = MAX_ACTIVE * AudioBuffer.MAX_BYTES
MAX_PENDING_TEXT = 20


class Recovery:
    def __init__(self):
        self.clips = {}
        self.history = collections.deque(maxlen=HISTORY_SIZE)
        self.pending_text = {}

    def clear_pending(self):
        self.history = collections.deque((entry for entry in self.history if entry.get('tag') != 'pending'),
                                         maxlen=HISTORY_SIZE)
        self.pending_text.clear()

    def new_buffers(self, jobs):
        # Replays borrow a saved clip. Only new recordings need capacity reserved.
        for job in jobs:
            mic = job.live or job.saved_audio
            if mic and self.clip_id(mic) is None:
                yield mic

    def capacity_block(self, jobs, reserve_audio):
        active = sum(job.active for job in jobs)
        if active >= MAX_ACTIVE:
            return '任务已满，稍后再试'
        if len(self.pending_text) + active >= MAX_PENDING_TEXT:
            return '请先在右键菜单处理待插入文字'
        if reserve_audio:
            buffers = list(self.new_buffers(jobs))
            used = sum(len(m.pcm) for m, _ in self.clips.values())
            used += sum(AudioBuffer.MAX_BYTES if m.stop_at is None else len(m.pcm) for m in buffers)
            if len(self.clips) + len(buffers) >= MAX_AUDIO_COUNT or used + AudioBuffer.MAX_BYTES > MAX_AUDIO_BYTES:
                return '请先在右键菜单重试或删除录音'
        return ''

    def clip_id(self, mic):
        return next((key for key, (saved, _) in self.clips.items() if mic is saved), None)

    def keep_clip(self, mic, reason, job):
        key = self.clip_id(mic)
        if key is None:
            key = job.session_id or os.urandom(8).hex()
            duration = round(len(mic.pcm) * 1000 / AudioBuffer.BYTES_PER_SECOND)
            self.clips[key] = mic, {'at': time.strftime('%m-%d %H:%M:%S', time.localtime(job.started or time.time())),
                                    'seconds': max(1, round(duration / 1000)),
                                    'short': duration < 850 and mic.quality.issue() in ('quiet','short','silent')}
        self.clips[key][1]['reason'] = (reason or '听写中断')[:28]
        return key

    def menu_history(self, jobs):
        for job in reversed(jobs):
            if job.preview and job.active and not job.delivered:
                yield dict(id='preview-' + job.session_id, tag='candidate', text=job.preview,
                           at=time.strftime('%H:%M:%S', time.localtime(job.started)))
        yield from reversed(self.pending_text.values())
        for item in self.history:
            if item.get('id') not in self.pending_text:
                yield item

    def remember(self, source, text, tag):
        # A late cancelled result can shift the menu while it is open.
        item = {'id': time.monotonic_ns(), 'text': text, 'session': source.session_id, 'tag': tag,
                'at': time.strftime('%m-%d %H:%M:%S', time.localtime(source.started or time.time()))}
        self.history.appendleft(item)
        if tag == 'pending':
            self.pending_text[item['id']] = item

    def mark_pending(self, jobs, session_id, text, pending):
        for entry in self.menu_history(jobs):
            if (entry.get('session') == session_id and entry['text'] == text
                    and entry.get('tag') in (None, 'pending')):
                if pending != (entry.get('tag') == 'pending'):
                    entry['tag'] = 'pending' if pending else None
                    if pending:
                        self.pending_text[entry['id']] = entry
                    else:
                        self.pending_text.pop(entry['id'], None)
                    return True
                break
        return False
