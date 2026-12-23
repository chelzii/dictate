#!/usr/bin/env python3
"""Convenience entry for installing from a checkout or archive."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'native'))
from dictate.cli import main
args = sys.argv[1:]
if args == ['--uninstall']:
    sys.exit(main(['uninstall']))
if args:
    sys.exit('请直接运行 python3 scripts/install.py，安装器会自动确定扩展 ID。')
sys.exit(main(['install']))
