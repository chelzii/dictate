"""Run the installed launchers and a real unpacked extension in an isolated Xvfb session."""
import argparse
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
parser = argparse.ArgumentParser()
parser.add_argument('--dependency-venv', type=Path, required=True)
args = parser.parse_args()


def wait_until(predicate):
    for _ in range(150):
        if predicate():
            return
        time.sleep(.1)
    raise AssertionError(f'timed out waiting for {predicate}')


def check_chrome(env, paths, status, update):
    profile = Path(paths['nativeHosts'][0]).parents[1]
    (profile / 'Default').mkdir(exist_ok=True)
    (profile / 'Default/Preferences').write_text('{"extensions":{"ui":{"developer_mode":true}}}')
    port = profile / 'DevToolsActivePort'
    with subprocess.Popen(['google-chrome', '--headless=new', '--no-first-run', '--no-default-browser-check',
                           '--enable-unsafe-extension-debugging', '--remote-debugging-port=0',
                           '--user-data-dir=' + str(profile), 'about:blank'], env=env,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as chrome:
        try:
            wait_until(port.is_file)
            cdp = ['node', ROOT / 'tests/integration/browser/launch/cdp.mjs', port.read_text().splitlines()[0]]
            actual = subprocess.check_output([*cdp, 'load', paths['extension']], text=True, timeout=15).strip()
            assert actual == paths['extensionId'], (actual, paths)
            wait_until(lambda: status()['connected'])
            version = json.loads((Path(paths['extension']) / 'manifest.json').read_text())['version']
            wait_until(lambda: status()['extensionVersion'] == version)
            print('PASS real Chrome loads the installed directory and connects through its native host', flush=True)
            update('9.9.9')
            wait_until(lambda: status()['connected'] and status()['extensionVersion'] == '9.9.9')
            print('PASS an update reloads the running extension without chrome://extensions', flush=True)
        finally:
            chrome.terminate()


def check(home, display):
    # The installing shell, Chrome and the desktop launcher need not share the same overrides.
    clean = {k: v for k, v in os.environ.items() if not k.startswith(('XDG_', 'DICTATION_', 'CHROME_', 'PYTHON'))}
    clean.update(HOME=str(home), DISPLAY=display, XDG_SESSION_TYPE='x11', XDG_RUNTIME_DIR=str(home))
    subprocess.run([args.dependency_venv / 'bin/python', '-c', 'import Xlib, pulsectl'], cwd=home, env=clean, check=True)
    install = home / "程序 '100% $test'"
    install.mkdir()
    (install / 'venv').symlink_to(args.dependency_venv.resolve(), target_is_directory=True)
    env = dict(clean, XDG_CACHE_HOME=str(home / 'cache'), XDG_CONFIG_HOME=str(home / 'config'),
               DICTATION_BIN_DIR=str(home / '用户 命令'), DICTATION_INSTALL_ROOT=str(install),
               DICTATION_SOCKET=str(home / 'daemon.sock'))
    source = home / '解压 源码'
    for name in ('scripts', 'native/dictate', 'extension'):
        shutil.copytree(ROOT / name, source / name, ignore=shutil.ignore_patterns('__pycache__'))
    command = ['python3', source / 'scripts/dictate.py']

    def run(*args, ok=True):
        result = subprocess.run([*command, *args], cwd=home, env=env, text=True, capture_output=True, timeout=30)
        assert (result.returncode == 0) == ok, (result.stdout, result.stderr)
        return result.stdout

    def status():
        return json.loads(run('status'))

    try:
        xdg = dict(clean, XDG_DATA_HOME=str(home / '数据'), XDG_CONFIG_HOME=str(home / '配置'),
                   XDG_CACHE_HOME=str(home / '缓存'), CHROME_CONFIG_HOME=str(home / 'Chrome 配置'))
        defaults = json.loads(subprocess.check_output([*command, 'paths'], cwd=home, env=xdg))
        assert Path(defaults['install']).parent == home / '数据'
        assert Path(defaults['autostart']).parent == home / '配置/autostart'
        assert Path(defaults['nativeHosts'][0]).parents[2] == home / 'Chrome 配置'
        assert Path(defaults['cache']).parent == home / '缓存'
        assert not Path(defaults['install']).exists()
        paths = json.loads(run('paths'))
        run('install')
        pid = int((Path(paths['cache']) / 'daemon.pid').read_text())
        assert Path('/proc', str(pid), 'cwd').samefile(install)
        assert status()['running']
        assert Path(paths['extension']) == install / 'extension'
        assert Path(paths['autostart']).is_file()
        settings = Path(paths['config']) / 'settings.json'
        settings.write_text('{"copyOnly":true}')
        run('install')
        source = source.rename(home / '已移动')
        command, env = [paths['command']], clean
        assert paths == json.loads(run('paths'))
        assert status()['socket'] and status()['running']
        run('update', '--source', source.name)
        assert paths == json.loads(run('paths'))
        assert status()['running']
        print('PASS repeat install, moved checkout, clean launcher environment and relative update source', flush=True)
        old = os.readlink(install / 'current')
        old_manifest = (install / 'extension/manifest.json').read_bytes()
        (source / 'native/dictate/daemon.py').write_text('if __name__ == "__main__":\n    raise RuntimeError("failed startup")\n')
        (source / 'extension/manifest.json').write_bytes(old_manifest + b'\n')
        run('update', '--source', source, ok=False)
        assert os.readlink(install / 'current') == old
        assert (install / 'extension/manifest.json').read_bytes() == old_manifest
        wait_until(lambda: status()['running'])
        print('PASS failed startup rolls back both the service and extension', flush=True)
        shutil.rmtree(source)
        pid = int((Path(paths['cache']) / 'daemon.pid').read_text())
        os.kill(pid, 15)
        wait_until(lambda: not status()['running'])
        subprocess.run([paths['gtkPython'], '-c', """
import sys
from gi.repository import Gio
app = Gio.DesktopAppInfo.new_from_filename(sys.argv[1])
assert app and app.launch([], None)
""", paths['autostart']], env=clean, check=True, cwd=home)
        wait_until(lambda: status()['running'])
        pid = int((Path(paths['cache']) / 'daemon.pid').read_text())
        assert Path('/proc', str(pid), 'cwd').samefile(install)
        print('PASS desktop autostart with spaces, quotes, dollar, percent and non-ASCII characters', flush=True)

        def update(version):
            newer = home / f'更新 {version}'
            for name in ('scripts', 'native/dictate', 'extension'):
                shutil.copytree(ROOT / name, newer / name, ignore=shutil.ignore_patterns('__pycache__'))
            manifest = newer / 'extension/manifest.json'
            manifest.write_text(json.dumps(dict(json.loads(manifest.read_text()), version=version)))
            run('update', '--source', newer)

        check_chrome(clean, paths, status, update)
        before = settings.read_bytes()
        assert json.loads(before)['copyOnly'] is True
        run('uninstall')
        assert not install.exists() and not Path(paths['command']).exists()
        assert not any(Path(p).exists() for p in [*paths['nativeHosts'], paths['autostart']])
        assert settings.read_bytes() == before
        print('PASS uninstall removes only the installation and preserves settings', flush=True)
    finally:
        if (install / 'installation.json').exists():
            run('uninstall')


with tempfile.TemporaryDirectory(prefix='dictate-install-') as tmp, subprocess.Popen(
        ['Xvfb', '-displayfd', '1', '-screen', '0', '800x600x24', '-nolisten', 'tcp'],
        stdout=subprocess.PIPE, text=True) as server:
    try:
        number = server.stdout.readline().strip()
        assert number.isdigit()
        check(Path(tmp), ':' + number)
    finally:
        server.terminate()
