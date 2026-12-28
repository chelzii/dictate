"""Stable user commands, usable from the source tree or installed launcher."""
import argparse
import json
import sys
import subprocess

from .platforms import load


def main(argv=None):
    parser = argparse.ArgumentParser(prog='dictate')
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ['doctor', 'status']:
        commands.add_parser(name).add_argument('--json', action='store_true')
    commands.add_parser('paths', help='显示当前安装路径和预期的 Chrome 扩展 ID')
    commands.add_parser('install', help='安装服务和独立的 Chrome 扩展目录')
    commands.add_parser('update').add_argument('--source', required=True, help='克隆仓库或解压发布包的根目录')
    commands.add_parser('uninstall')
    args = parser.parse_args(argv)
    try:
        if args.command in ['doctor', 'status']:
            doctor = load('doctor')
            data = doctor.report() if args.command == 'doctor' else doctor.installed_status()
            if args.json:
                print(json.dumps(data, ensure_ascii=False))
            else:
                if args.command == 'doctor':
                    for c in data['checks']:
                        label = 'OK' if c['ok'] else ('FAIL' if c['required'] else 'OPTIONAL')
                        print(f'[{label}] {c["name"]}' + ('' if c['ok'] else ': ' + c['detail']))
                    print(data['next'])
                print(json.dumps(data.get('service', data), ensure_ascii=False))
            return 0 if args.command == 'status' or data['ok'] else 1
        install = load('install')
        if args.command == 'paths':
            print(json.dumps(install.paths(), indent=2, ensure_ascii=False))
        elif args.command == 'install':
            install.install()
        elif args.command == 'update':
            from pathlib import Path
            install.update(Path(args.source).expanduser().resolve())
        else:
            install.uninstall()
        return 0
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
