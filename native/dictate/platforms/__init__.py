"""Resolve OS integrations only at the CLI and process entry points."""
from importlib import import_module
import sys


def load(component):
    if sys.platform == 'linux':
        return import_module(f'.linux.{component}', __name__)
    raise RuntimeError(f'当前系统 {sys.platform} 暂不支持桌面听写。目前仅支持 Linux X11。')
