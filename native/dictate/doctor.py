"""Read-only environment and installation diagnostics (never acquires daemon IPC)."""
import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path
from .config import CACHE, CHROME_COMMAND, GTK_PYTHON, INSTALL, SOCKET_PATH


def installed_status():
    try:
        data = json.loads((CACHE / 'desktop-status.json').read_text())
        pid = int(data['pid'])
        proc = Path('/proc') / str(pid)
        command = (proc / 'cmdline').read_bytes()
        alive = proc.stat().st_uid == os.getuid() and (b'dictate.daemon' in command or b'chatgpt-dictation/daemon.py' in command)
    except (OSError, ValueError, KeyError, TypeError):
        data, alive = {}, False
    return {'installed': (INSTALL / 'daemon').exists(), 'running': alive,
            'connected': bool(alive and data.get('connected')), 'phase': data.get('phase') if alive else 'stopped',
            'extensionVersion': data.get('extensionVersion') if alive and data.get('connected') else None,
            'backgroundCount': data.get('backgroundCount', 0) if alive else 0,
            'pendingAudioCount': data.get('pendingAudioCount', 0) if alive else 0,
            'pendingTextCount': data.get('pendingTextCount', 0) if alive else 0,
            'socket': SOCKET_PATH.exists()}


def environment_checks():
    checks = []
    def add(name, ok, required, detail):
        checks.append({'name': name, 'ok': bool(ok), 'required': required, 'detail': detail})
    session = os.environ.get('XDG_SESSION_TYPE', '')
    add('X11 desktop', bool(os.environ.get('DISPLAY')) and session != 'wayland', True,
        '需要 X11 桌面终端；Wayland 暂不支持。')
    for command in [CHROME_COMMAND[0], 'xclip']:
        add(command, shutil.which(command), True, f'请安装 {command}。')
    add('Python venv', importlib.util.find_spec('venv') is not None, True, '请安装 python3-venv。')
    try:
        gtk = subprocess.run([GTK_PYTHON, '-c', "import gi; gi.require_version('Gtk','3.0'); from gi.repository import Gtk"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        gtk = False
    add('GTK3 / PyGObject', gtk, True, f'请为 {GTK_PYTHON} 安装 python3-gi gir1.2-gtk-3.0，或设置 DICTATION_GTK_PYTHON。')
    webkit = gtk and subprocess.run([GTK_PYTHON, '-c',
        "import gi; gi.require_version('WebKit2','4.1'); from gi.repository import WebKit2"],
        capture_output=True, timeout=10).returncode == 0
    add('WebKitGTK', webkit, True, '浮窗主题需要 gir1.2-webkit2-4.1。')
    atspi = gtk and subprocess.run([GTK_PYTHON, '-c',
        "import gi; gi.require_version('Atspi','2.0'); from gi.repository import Atspi"],
        capture_output=True).returncode == 0
    add('AT-SPI', atspi, False, '桌面后台回填需要 at-spi2-core 和 gir1.2-atspi-2.0。')
    for command, detail in [('pw-record', '按下即录、音量条与停顿自动结束需要 PipeWire。'),
                            ('pw-cat', '按下即录需要 PipeWire 的虚拟麦克风。'),
                            ('stdbuf', '按下即录需要 coreutils 的 stdbuf。'),
                            ('canberra-gtk-play', '提示音可选；安装 libcanberra-gtk3-bin。')]:
        add(command, shutil.which(command), False, detail)
    return checks


def report():
    checks = environment_checks()
    return {'ok': all(c['ok'] for c in checks if c['required']), 'checks': checks,
            'service': installed_status(),
            'next': '首次使用请确认 ChatGPT 已登录并允许麦克风访问。按 F9 自动打开或复用听写页。'}
