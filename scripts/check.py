#!/usr/bin/env python3
"""Portable automated checks; no account or active desktop needed."""
import os
import shutil
import subprocess
import sys
from pathlib import Path
root = Path(__file__).resolve().parents[1]
env = dict(os.environ, PYTHONPATH=str(root / 'native'))
for command in [[sys.executable, 'scripts/check-version.py'],
                [sys.executable, '-m', 'compileall', '-q', 'native', 'scripts', 'tests'],
                [sys.executable, '-m', 'unittest', 'discover', '-s', 'tests/unit', '-v'],
                ['node', 'tests/integration/smoke.mjs']]:
    subprocess.run(command, cwd=root, env=env, check=True)

# These tests create their own virtual displays and never use the user's keyboard.
if (shutil.which('Xvfb') and shutil.which('xclip') and Path('/usr/bin/python3').exists()
        and subprocess.run(['/usr/bin/python3', '-c', "import gi; gi.require_version('Gtk','3.0')"],
                           capture_output=True).returncode == 0):
    for script in ('desktop_keys.py', 'docking.py'):
        subprocess.run([sys.executable, 'tests/integration/' + script], cwd=root, env=env, check=True)
else:
    print('SKIP private X11 checks (require Xvfb, GTK 3 and xclip)')
