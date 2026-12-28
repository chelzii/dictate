"""Validate a source checkout or release before the OS installer changes anything."""
import json
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[2]


def source_trees(source):
    package = source / 'native/dictate'
    browser = source / 'extension'
    if not (package / 'daemon.py').is_file() or not (browser / 'manifest.json').is_file():
        raise ValueError('请使用完整的 dictate 源码或发布包根目录，需包含 native 和 extension。')
    manifest = json.loads((browser / 'manifest.json').read_text(encoding='utf-8'))
    worker = manifest.get('background', {}).get('service_worker')
    if not worker or not (browser / worker).is_file() or 'key' in manifest:
        raise ValueError('扩展缺少后台脚本或不支持按目录生成 ID。')
    return package, browser
