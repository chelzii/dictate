#!/usr/bin/env python3
"""Portable automated checks; no account or active desktop needed."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'native'))
from dictate.config import GTK_PYTHON

env = dict(os.environ, PYTHONPATH=str(root / 'native'))
for command in [[sys.executable, 'scripts/check-version.py'],
                [sys.executable, '-m', 'compileall', '-q', 'native', 'scripts', 'tests'],
                [sys.executable, '-m', 'unittest', 'discover', '-s', 'tests/unit', '-v'],
                ['node', 'tests/integration/smoke.mjs']]:
    subprocess.run(command, cwd=root, env=env, check=True)

# These tests create their own virtual displays and never use the user's keyboard.
if (shutil.which('Xvfb') and shutil.which('xclip') and shutil.which(GTK_PYTHON)
        and subprocess.run([GTK_PYTHON, '-c', "import gi; gi.require_version('Gtk','3.0')"],
                           capture_output=True).returncode == 0):
    if shutil.which('dbus-run-session') and (Path(sys.prefix) / 'bin/python').exists():
        subprocess.run(['dbus-run-session', '--', sys.executable, 'tests/integration/install-lifecycle.py',
                        '--dependency-venv', sys.prefix], cwd=root, env=env, check=True)
    else:
        print('SKIP installation checks (require dbus-run-session and a dependency venv)')
    for script in ('desktop_keys.py', 'docking.py'):
        command = [sys.executable, 'tests/integration/' + script]
        if script == 'desktop_keys.py':
            if not shutil.which('dbus-run-session') or subprocess.run(
                    [GTK_PYTHON,'-c',"import gi; gi.require_version('Atspi','2.0')"],
                    capture_output=True).returncode:
                print('SKIP desktop focus checks (require dbus-run-session and gir1.2-atspi-2.0)')
                continue
            with tempfile.TemporaryDirectory() as runtime:
                subprocess.run(['dbus-run-session', '--', *command], cwd=root, check=True,
                               env=dict(env, XDG_RUNTIME_DIR=runtime, NO_AT_BRIDGE='0', GIO_USE_VFS='local'))
        else:
            subprocess.run(command, cwd=root, env=env, check=True)
else:
    print('SKIP private X11 checks (require Xvfb, GTK 3 and xclip)')
