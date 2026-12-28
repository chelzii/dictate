"""Shared per-user paths and runtime defaults."""
import json
import os
from pathlib import Path
import shutil
import sys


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


HOST_NAME = 'com.chelizi.chatgpt_dictation'
APP = 'chatgpt-dictation'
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

DEFAULT_SETTINGS = {'autoHide': False, 'sounds': False, 'autoStopOnPause': False, 'sleeping': False,
                    'instantMic': True, 'copyOnly': False, 'respeakerMode': 'auto', 'theme': 'classic', 'themeOptions': {}}
SOUNDS = {'start': 'message-new-instant', 'done': 'complete', 'warning': 'dialog-warning', 'error': 'dialog-error'}
ACTIVE_PHASES = {'starting', 'recording', 'transcribing', 'cancelling'}
MAX_TEXT = 512 * 1024
VOICE_LEVEL = 0.05        # peak level (0..1) that starts the optional pause timer
SOFT_LEVEL = 0.02         # preserve softer words once speech has started
SILENCE_WARNING_S = 4     # no speech at all for this long -> "check the microphone"
PAUSE_STOP_S = 3          # optional auto-finish after this much silence following speech
LIMIT_WARNING_S = 60      # warn this long before the recording limit
CHROME_LAUNCH_TIMEOUT_S = 45
EXTENSION_CONNECT_TIMEOUT_S = 8
HISTORY_SIZE = 10
HISTORY_TAGS = {'cancelled', 'residue', 'candidate'}  # history entries supplied by the extension, never pasted
DEBUG = bool(os.environ.get('DICTATION_DEBUG'))
