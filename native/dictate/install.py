"""Per-user installation with staged code, rollback and explicit extension identity."""
import hashlib
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from .config import (AUTOSTART, CACHE, COMMAND, CONFIG, CONFIG_HOME, GTK_PYTHON,
                     HOST_NAME, INSTALL, SOCKET_PATH, user_path)
from .doctor import environment_checks

SOURCE = Path(__file__).resolve().parents[2]


def manifests():
    chrome_home = user_path('CHROME_CONFIG_HOME', CONFIG_HOME)
    profiles = [chrome_home / 'google-chrome', chrome_home / 'chromium']
    return [profile / 'NativeMessagingHosts' / f'{HOST_NAME}.json' for profile in profiles]


def extension_id(directory):
    """Chrome on Linux derives an unpacked extension's ID from its real directory."""
    digest = hashlib.sha256(os.fsencode(directory.resolve())).hexdigest()[:32]
    return digest.translate(str.maketrans('0123456789abcdef', 'abcdefghijklmnop'))


def paths():
    return {'install': str(INSTALL), 'command': str(COMMAND), 'extension': str(INSTALL / 'extension'),
            'extensionId': extension_id(INSTALL / 'extension'), 'config': str(CONFIG), 'cache': str(CACHE),
            'socket': str(SOCKET_PATH), 'autostart': str(AUTOSTART), 'gtkPython': GTK_PYTHON,
            'nativeHosts': [str(p) for p in manifests()]}


def daemon_pid():
    try:
        pid = int((CACHE / 'daemon.pid').read_text())
        proc = Path('/proc') / str(pid)
        command = (proc / 'cmdline').read_bytes()
        if proc.stat().st_uid == os.getuid() and (b'dictate.daemon' in command or b'chatgpt-dictation/daemon.py' in command):
            return pid
    except (OSError, ValueError):
        pass
    return None


def stop_daemon():
    pid = daemon_pid()
    if pid is None:
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    for _ in range(50):
        if daemon_pid() != pid:
            return
        time.sleep(0.1)
    raise RuntimeError('旧服务未退出；没有切换程序，请停止服务后重试。')


def atomic_write(path, content, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(content)
    temporary.chmod(mode)
    temporary.replace(path)


def launcher(python, module):
    # Chrome and login sessions do not inherit the installing terminal's overrides.
    # XDG_RUNTIME_DIR, DISPLAY and the session bus must come from the current session.
    env = {'PYTHONPATH': INSTALL / 'current', 'DICTATION_INSTALL_ROOT': INSTALL,
           'DICTATION_BIN_DIR': COMMAND.parent, 'DICTATION_GTK_PYTHON': GTK_PYTHON,
           'XDG_CONFIG_HOME': CONFIG_HOME, 'XDG_CACHE_HOME': CACHE.parent}
    for key in ('DICTATION_SOCKET', 'CHROME_CONFIG_HOME', 'DICTATION_CHROME_PROFILE', 'DICTATION_CHROME_COMMAND'):
        if os.environ.get(key):
            env[key] = os.environ[key]
    exports = ''.join(f'export {k}={shlex.quote(str(v))}\n' for k, v in env.items())
    # Background processes must not keep a checkout or an extracted ZIP as their cwd.
    # The CLI needs its caller's cwd to resolve relative --source arguments.
    if module != 'cli':
        exports += 'cd "$DICTATION_INSTALL_ROOT" || exit 1\n'
    command = shlex.join([str(python), '-m', 'dictate.' + module])
    return '#!/bin/sh\n' + exports + 'exec ' + command + ' "$@"\n'


def desktop_entry():
    # GIO checks the executable before expanding %% to %. Use env as the executable
    # so a literal percent sign in the installation path survives both steps.
    executable = str(INSTALL / 'daemon').replace('%', '%%')
    for char in ('\\', '"', '$', '`'):
        executable = executable.replace(char, '\\' + char)
    executable = executable.replace('\\', '\\\\')
    return '[Desktop Entry]\nType=Application\nName=dictate\nExec=env "' + executable + '"\nX-GNOME-Autostart-enabled=true\nNoDisplay=true\n'


def prepare_python():
    python = INSTALL / 'venv/bin/python'
    if not python.exists():
        subprocess.run([sys.executable, '-m', 'venv', str(INSTALL / 'venv')], check=True)
    packages = [('Xlib', 'python-xlib==0.33'), ('pulsectl', 'pulsectl==24.12.0')]
    for module, requirement in packages:
        if subprocess.run([str(python), '-c', f'import {module}'], capture_output=True).returncode:
            result = subprocess.run([str(python), '-m', 'pip', 'install', requirement])
            if result.returncode and module == 'Xlib':
                raise RuntimeError('python-xlib 安装失败。')
            if result.returncode:
                print('提示：音量依赖安装失败，音量条和停顿自动结束不可用。')
    return python


def start_daemon():
    if os.environ.get('DISPLAY'):
        return subprocess.Popen([str(INSTALL / 'daemon')], stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def verify_started(process):
    if process is None:
        raise RuntimeError('未启动服务：需要 X11 桌面终端。')
    for _ in range(80):
        if process.poll() is not None:
            raise RuntimeError('新服务启动失败，正在恢复旧安装。')
        try:
            data = json.loads((CACHE / 'desktop-status.json').read_text())
            if data.get('pid') == process.pid and data.get('running') is not False:
                return
        except (OSError, ValueError):
            pass
        time.sleep(0.1)
    raise RuntimeError('新服务没有报告就绪，正在恢复旧安装。')


def install(source=SOURCE):
    package = source / 'native/dictate'
    browser = source / 'extension'
    if not (package / 'daemon.py').is_file() or not (browser / 'manifest.json').is_file():
        raise ValueError('请使用完整的 dictate 源码或发布包根目录，需包含 native 和 extension。')
    manifest = json.loads((browser / 'manifest.json').read_text())
    worker = manifest.get('background', {}).get('service_worker')
    if not worker or not (browser / worker).is_file() or 'key' in manifest:
        raise ValueError('扩展缺少后台脚本或不支持按目录生成 ID。')
    existed = INSTALL.exists()
    record = INSTALL / 'installation.json'
    extension = INSTALL / 'extension'
    current = INSTALL / 'current'
    if existed and not record.is_file() and any(p.name != 'venv' for p in INSTALL.iterdir()):
        raise ValueError(f'请使用独立的空安装目录，不能覆盖 {INSTALL}。')
    if extension.is_symlink() or (extension.exists() and not extension.is_dir()):
        raise ValueError(f'扩展需要独立的真实目录，请检查 {extension}。')
    missing = [c for c in environment_checks() if c['required'] and not c['ok']]
    if missing:
        raise RuntimeError('环境检查未通过：\n' + '\n'.join(c['name'] + ': ' + c['detail'] for c in missing))
    identity = extension_id(extension)
    files = manifests() + [AUTOSTART, COMMAND, INSTALL / 'daemon', INSTALL / 'bridge', record]
    previous = {p: (p.read_bytes(), p.stat().st_mode & 0o777) if p.exists() else None for p in files}
    old_target = os.readlink(current) if current.is_symlink() else None
    release = None
    switched = False
    stopped = False
    process = None
    try:
        INSTALL.mkdir(parents=True, exist_ok=True)
        python = prepare_python()
        releases = INSTALL / 'releases'
        releases.mkdir(exist_ok=True)
        release = Path(tempfile.mkdtemp(prefix='release-', dir=releases))
        shutil.copytree(package, release / 'dictate', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        shutil.copytree(browser, release / 'extension', ignore=shutil.ignore_patterns('_metadata', '.git'))
        env = dict(os.environ, PYTHONPATH=str(release))
        subprocess.run([str(python), '-c', 'import dictate.daemon; import dictate.bridge'], cwd=release, env=env, check=True, capture_output=True)
        subprocess.run([GTK_PYTHON, '-c', 'import dictate.overlay'], cwd=release, env=env, check=True, capture_output=True)
        temporary = INSTALL / 'current.new'
        temporary.unlink(missing_ok=True)
        temporary.symlink_to(release.relative_to(INSTALL))
        was_running = daemon_pid() is not None
        stop_daemon()
        stopped = was_running
        temporary.replace(current)
        switched = True
        # A symlink to current/extension would give Chrome a different ID on every update.
        if extension.exists():
            extension.rename(release / 'old-extension')
        (release / 'extension').rename(extension)
        for path, module in [(INSTALL / 'daemon', 'daemon'), (INSTALL / 'bridge', 'bridge'), (COMMAND, 'cli')]:
            atomic_write(path, launcher(python, module), 0o755)
        host = {'name': HOST_NAME, 'description': 'dictate desktop bridge', 'path': str(INSTALL / 'bridge'),
                'type': 'stdio', 'allowed_origins': [f'chrome-extension://{identity}/']}
        for path in manifests():
            atomic_write(path, json.dumps(host, indent=2) + '\n')
        atomic_write(AUTOSTART, desktop_entry())
        atomic_write(record, json.dumps({'extensionId': identity, 'release': release.name}) + '\n', 0o600)
        process = start_daemon()
        verify_started(process)
    except Exception:
        if process is not None and process.poll() is None:
            process.terminate()
            process.wait(timeout=5)
        if switched:
            if not (release / 'extension').exists():
                extension.rename(release / 'extension')
            if (release / 'old-extension').exists():
                (release / 'old-extension').rename(extension)
            current.unlink(missing_ok=True)
            if old_target:
                current.symlink_to(old_target)
            for path, backup in previous.items():
                if backup is None:
                    path.unlink(missing_ok=True)
                else:
                    data, mode = backup
                    path.write_bytes(data)
                    path.chmod(mode)
        if release:
            shutil.rmtree(release, ignore_errors=True)
        if not existed:
            shutil.rmtree(INSTALL, ignore_errors=True)
        if stopped:
            start_daemon()
        raise
    shutil.rmtree(release / 'old-extension', ignore_errors=True)
    print('已安装 dictate', INSTALL)
    print('在 chrome://extensions 加载或重新加载此目录', extension)
    print('扩展 ID', identity)
    print(f'运行 {shlex.quote(str(COMMAND))} doctor 检查环境。')


def update(source):
    if not (INSTALL / 'installation.json').is_file():
        raise RuntimeError('没有安装记录，请先从源码或发布包运行 install。')
    # Future releases can change the installation layout or checks.
    installer = source / 'scripts/dictate.py'
    if not installer.is_file() or not (source / 'native/dictate/install.py').is_file():
        raise ValueError('请指定完整的 dictate 源码或发布包目录。')
    subprocess.run([sys.executable, str(installer), 'install'], cwd=source, check=True)


def uninstall():
    if not (INSTALL / 'installation.json').is_file():
        raise RuntimeError(f'没有找到安装记录，未删除 {INSTALL}。')
    stop_daemon()
    for path in manifests() + [AUTOSTART, COMMAND]:
        path.unlink(missing_ok=True)
    for name in ('extension', 'releases', 'venv'):
        path = INSTALL / name
        if path.is_symlink():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)
    for name in ('current', 'daemon', 'bridge', 'installation.json'):
        (INSTALL / name).unlink(missing_ok=True)
    if not any(INSTALL.iterdir()):
        INSTALL.rmdir()
    print('本机服务已卸载；请在 chrome://extensions 移除扩展。设置与缓存保留。')
