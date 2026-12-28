"""Status snapshots and bounded event logs."""
import json
import time

from ..config import DEBUG


def debug(cache, *parts):
    if DEBUG:
        with (cache / 'daemon-debug.log').open('a', encoding='utf-8') as f:
            f.write(f'{time.time():.3f} ' + ' '.join(str(p) for p in parts) + '\n')


def write_json(path, data, mode=0o600):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    tmp.chmod(mode)
    tmp.replace(path)


def append_log(path, entry):
    try:
        with path.open('a', encoding='utf-8') as f:
            f.write(json.dumps(entry, ensure_ascii=False) + '\n')
        if path.stat().st_size > 1024 * 1024:
            lines = path.read_text(encoding='utf-8').splitlines()
            path.write_text('\n'.join(lines[-500:]) + '\n', encoding='utf-8')
    except OSError:
        pass
