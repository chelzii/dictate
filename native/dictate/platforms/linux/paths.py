"""Linux per-user paths and runtime defaults."""
import json
import os
from pathlib import Path
import shutil
import sys

from ...config import APP


def user_path(name, default):
    value = os.environ.get(name)
    if not value:
        return default
    path = Path(value).expanduser()
    if not path.is_absolute():
        if name.startswith('XDG_'):
            return default
        raise ValueError(f'{name} 需要绝对路径。')
    return path


HOME = Path.home()
DATA_HOME = user_path('XDG_DATA_HOME', HOME / '.local/share')
CONFIG_HOME = user_path('XDG_CONFIG_HOME', HOME / '.config')
CACHE = user_path('XDG_CACHE_HOME', HOME / '.cache') / APP
CONFIG = CONFIG_HOME / APP
INSTALL = user_path('DICTATION_INSTALL_ROOT', DATA_HOME / APP).resolve()
COMMAND = user_path('DICTATION_BIN_DIR', HOME / '.local/bin') / 'dictate'
AUTOSTART = CONFIG_HOME / 'autostart' / f'{APP}.desktop'
RUNTIME = user_path('XDG_RUNTIME_DIR', Path('/run/user') / str(os.getuid()))
# Audio tools need the login session's runtime directory, even when started by Chrome.
os.environ['XDG_RUNTIME_DIR'] = str(RUNTIME)
SOCKET_PATH = user_path('DICTATION_SOCKET', RUNTIME / f'{APP}.sock')
# The venv runs the daemon. GTK and AT-SPI usually live in the system Python.
GTK_PYTHON = os.environ.get('DICTATION_GTK_PYTHON') or shutil.which('python3', path=os.defpath) or sys.executable
# Chrome started for dictation opens no window. Without one Chrome would quit right away;
# --keep-alive-for-test keeps it running in the background (it then also stays after the
# last window is closed, which dictation needs). Tests point these at an isolated profile.
CHROME_COMMAND = json.loads(os.environ.get('DICTATION_CHROME_COMMAND',
                                           '["google-chrome", "--no-startup-window", "--keep-alive-for-test"]'))
CHROME_PROFILE = os.environ.get('DICTATION_CHROME_PROFILE')
