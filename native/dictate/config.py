"""Shared settings and session limits. Importing this module never initializes a desktop."""
import os

HOST_NAME = 'com.chelizi.chatgpt_dictation'
APP = 'chatgpt-dictation'
DEFAULT_SETTINGS = {'autoHide': False, 'sounds': False, 'autoStopOnPause': False, 'sleeping': False,
                    'instantMic': True, 'copyOnly': False, 'respeakerMode': 'auto', 'theme': 'classic', 'themeOptions': {}}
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


def setting_value(key, value):
    if key == 'respeakerMode':
        return value if value in ('auto', 'asr', 'mix') else None
    if key == 'theme':
        # The panel resolves theme ids; an unknown one falls back to the default theme.
        return value if isinstance(value, str) else None
    if key == 'themeOptions':
        return value if isinstance(value, dict) and all(isinstance(v, dict) for v in value.values()) else None
    if key in DEFAULT_SETTINGS and key != 'sleeping':
        return bool(value)
