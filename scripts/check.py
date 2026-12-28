#!/usr/bin/env python3
"""Portable automated checks; no account or active desktop needed."""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--core', action='store_true', help='Run portable tests only, with the Python standard library')
args = parser.parse_args()
portable = args.core or sys.platform != 'linux'
env = dict(os.environ, PYTHONPATH=str(root / 'native'), PYTHONUTF8='1')
python = [sys.executable, '-S'] if portable else [sys.executable]


def run(*args):
    subprocess.run([*python, *args], cwd=root, env=env, check=True)


run('scripts/check-version.py')
run('-m', 'compileall', '-q', 'native', 'scripts', 'tests')
if portable:
    run('-m', 'unittest', 'discover', '-s', 'tests/unit/core', '-v')
    sys.exit(0)

run('-m', 'unittest', 'discover', '-s', 'tests/unit', '-v')
subprocess.run(['node', 'tests/integration/browser/smoke.mjs'], cwd=root, env=env, check=True)

sys.path.insert(0, str(root / 'native'))
from dictate.platforms.linux.paths import GTK_PYTHON

# These tests create their own virtual displays and never use the user's keyboard.
if (shutil.which('Xvfb') and shutil.which('xclip') and shutil.which(GTK_PYTHON)
        and subprocess.run([GTK_PYTHON, '-c', "import gi; gi.require_version('Gtk','3.0')"],
                           capture_output=True).returncode == 0):
    if shutil.which('dbus-run-session') and (Path(sys.prefix) / 'bin/python').exists():
        subprocess.run(['dbus-run-session', '--', sys.executable, 'tests/integration/installation/install-lifecycle.py',
                        '--dependency-venv', sys.prefix], cwd=root, env=env, check=True)
    else:
        print('SKIP installation checks (require dbus-run-session and a dependency venv)')
    for script in ('desktop_keys.py', 'docking.py'):
        command = [sys.executable, 'tests/integration/desktop/' + script]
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
