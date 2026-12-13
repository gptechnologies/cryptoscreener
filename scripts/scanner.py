#!/usr/bin/env python3
"""Local launcher and macOS login-service installer; standard library only."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import plistlib
import signal
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / 'backend'
PYTHON = BACKEND / '.venv/bin/python'
URL = 'http://127.0.0.1:8000'
LABEL = 'com.chainideas.scanner'
PLIST = Path.home() / 'Library/LaunchAgents' / (LABEL + '.plist')
DOMAIN = 'gui/' + str(os.getuid())
PIDFILE = BACKEND / '.scanner.pid'
RUNTIME = Path.home() / 'Library/Application Support/ChainIdeas'


def ready():
    try:
        with urllib.request.urlopen(URL + '/healthz', timeout=2) as response:
            return json.load(response).get('service') == 'chainideas'
    except (OSError, ValueError):
        return False


def prepare():
    # Finder does not load shell startup files (including nvm's PATH).
    extra_bins = ['/opt/homebrew/bin', '/usr/local/bin']
    nvm_versions = Path.home() / '.nvm/versions/node'
    if nvm_versions.exists():
        extra_bins += [str(p / 'bin') for p in sorted(nvm_versions.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)]
    os.environ['PATH'] = os.environ.get('PATH', '/usr/bin:/bin') + ':' + ':'.join(extra_bins)
    if not PYTHON.exists() or not (ROOT / 'frontend/node_modules').is_dir():
        subprocess.run(['bash', str(ROOT / 'scripts/setup.sh')], check=True, cwd=ROOT)
    requirements = (BACKEND / 'requirements.txt').read_bytes()
    stamp = BACKEND / '.venv/.chainideas-requirements'
    if not stamp.exists() or stamp.read_bytes() != requirements:
        print('Updating scanner dependencies (only needed when requirements change)...', flush=True)
        subprocess.run([str(PYTHON), '-m', 'pip', 'install', '-r', str(BACKEND / 'requirements.txt')], check=True)
        stamp.write_bytes(requirements)
    index = ROOT / 'frontend/dist/index.html'
    sources = [ROOT / 'frontend/index.html', ROOT / 'frontend/package-lock.json', ROOT / 'frontend/vite.config.js']
    sources += list((ROOT / 'frontend/src').rglob('*')) + list((ROOT / 'frontend/public').rglob('*'))
    if not index.exists() or any(p.is_file() and p.stat().st_mtime > index.stat().st_mtime for p in sources):
        print('Building the scanner page (only needed after frontend changes)...', flush=True)
        subprocess.run(['npm', 'run', 'build'], cwd=ROOT / 'frontend', check=True,
                       env={**os.environ, 'VITE_API_BASE_URL': ''})


def start(open_browser=True):
    # Reopening the shortcut must also build frontend edits made while running.
    prepare()
    if not ready():
        if PLIST.exists():
            state = subprocess.run(['launchctl', 'print', DOMAIN + '/' + LABEL], capture_output=True)
            if state.returncode:
                subprocess.run(['launchctl', 'bootstrap', DOMAIN, str(PLIST)], check=True)
            else:
                subprocess.run(['launchctl', 'kickstart', DOMAIN + '/' + LABEL], check=True)
        else:
            (BACKEND / 'logs').mkdir(exist_ok=True)
            # Run this checkout's code. A prior login installation must not
            # silently select a stale copy of the application.
            service_dir = BACKEND
            service_python = PYTHON
            environment = {**os.environ, 'PORT': '8000'}
            if not os.getenv('DATABASE_PATH') and (RUNTIME / 'scanner.db').exists():
                # Reuse the most recent installed data rather than an older
                # database left in the development checkout.
                environment['DATABASE_PATH'] = str(RUNTIME / 'scanner.db')
            with (BACKEND / 'logs/launcher.log').open('a') as log:
                process = subprocess.Popen([str(service_python), '-m', 'app.serve'], cwd=service_dir,
                                           stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                           start_new_session=True, env=environment)
            PIDFILE.write_text(str(process.pid))
        for _ in range(60):
            if ready():
                break
            time.sleep(0.5)
        else:
            raise RuntimeError('Scanner did not start. See backend/logs/launcher.log and scanner.log; check port 8000 is free.')
    if open_browser:
        webbrowser.open(page_url())
    print('Scanner is running: ' + URL)
    print('Complete any CAPTCHA in the dedicated scanner Chrome window, then minimize that window.')
    print('You can close this Terminal window. Keep the Mac awake and the discovery tab open.')


def page_url():
    # A different document URL prevents Chrome from reusing a restored old page.
    index = ROOT / 'frontend/dist/index.html'
    revision = hashlib.sha256(index.read_bytes()).hexdigest()[:16]
    return URL + '/?build=' + revision


def stop_local():
    if PIDFILE.exists():
        pid = int(PIDFILE.read_text())
        command = subprocess.run(['ps', '-p', str(pid), '-o', 'command='], capture_output=True, text=True).stdout
        cwd = subprocess.run(['lsof', '-a', '-p', str(pid), '-d', 'cwd', '-Fn'], capture_output=True, text=True).stdout
        if 'app.serve' in command and any('n' + str(path) + '\n' in cwd for path in (BACKEND, RUNTIME)):
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            for _ in range(40):
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    break
                time.sleep(0.5)
            else:
                raise RuntimeError('The scanner is still shutting down; retry shortly. No new instance was started.')
        PIDFILE.unlink(missing_ok=True)


def unload_service():
    subprocess.run(['launchctl', 'bootout', DOMAIN + '/' + LABEL], capture_output=True)
    # bootout is asynchronous, particularly while SSE connections are draining.
    # Replacing files/bootstrap before removal finishes causes EX_CONFIG/EIO races.
    for _ in range(80):
        if subprocess.run(['launchctl', 'print', DOMAIN + '/' + LABEL], capture_output=True).returncode:
            return
        time.sleep(0.5)
    raise RuntimeError('The previous scanner service is still shutting down; retry installation shortly.')


def runtime_env():
    return {
        'PORT': '8000', 'DATABASE_PATH': str(RUNTIME / 'scanner.db'),
        'FRONTEND_PATH': str(RUNTIME / 'frontend'),
        'BROWSER_PROFILE_PATH': str(RUNTIME / '.browser-profile'),
        'CHROME_PROFILE_PATH': str(BACKEND / '.scanner-chrome-profile'),
        'STREAMING_COMPARISON_LOG': str(RUNTIME / 'streaming_comparison.jsonl'),
    }


def install(open_browser=True):
    if sys.platform != 'darwin':
        raise RuntimeError('Login service installation is for macOS. Use Docker Compose on Linux.')
    prepare()
    stop_local()
    unload_service()
    RUNTIME.mkdir(parents=True, exist_ok=True)
    (RUNTIME / 'logs').mkdir(exist_ok=True)
    # Install outside Desktop/Documents so launchd does not need private-folder access.
    # The copied venv is used only via its Python executable, never its old pip shebang.
    requirements = (BACKEND / 'requirements.txt').read_bytes()
    installed_requirements = RUNTIME / 'requirements.txt'
    if not (RUNTIME / '.venv/bin/python').exists() or not installed_requirements.exists() or installed_requirements.read_bytes() != requirements:
        if (RUNTIME / '.venv').exists():
            shutil.rmtree(RUNTIME / '.venv')
        shutil.copytree(BACKEND / '.venv', RUNTIME / '.venv', symlinks=True)
        installed_requirements.write_bytes(requirements)
    shutil.copytree(BACKEND / 'app', RUNTIME / 'app', dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copytree(ROOT / 'frontend/dist', RUNTIME / 'frontend', dirs_exist_ok=True)
    if (BACKEND / '.env').exists():
        shutil.copy2(BACKEND / '.env', RUNTIME / '.env')
        (RUNTIME / '.env').chmod(0o600)
    if not (RUNTIME / 'scanner.db').exists() and (BACKEND / 'scanner.db').exists():
        with sqlite3.connect(BACKEND / 'scanner.db') as source:
            with sqlite3.connect(RUNTIME / 'scanner.db') as destination:
                source.backup(destination)
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        'Label': LABEL, 'ProgramArguments': [str(RUNTIME / '.venv/bin/python'), '-m', 'app.serve'],
        'WorkingDirectory': str(RUNTIME), 'RunAtLoad': True, 'KeepAlive': True,
        'ThrottleInterval': 10, 'ExitTimeOut': 30,
        'EnvironmentVariables': {'PATH': '/usr/bin:/bin:/usr/sbin:/sbin', **runtime_env()},
        'StandardOutPath': str(RUNTIME / 'logs/launcher.log'),
        'StandardErrorPath': str(RUNTIME / 'logs/launcher.log'),
    }
    PLIST.write_bytes(plistlib.dumps(payload))
    subprocess.run(['launchctl', 'bootstrap', DOMAIN, str(PLIST)], check=True)
    for _ in range(60):
        state = subprocess.run(['launchctl', 'print', DOMAIN + '/' + LABEL], capture_output=True, text=True).stdout
        if 'state = running' in state and ready():
            print('Installed login service. It restarts automatically and runs while you are logged in.')
            if open_browser:
                webbrowser.open(page_url())
            print('Scanner is running: ' + URL)
            return
        time.sleep(0.5)
    raise RuntimeError('Login service did not start. See ' + str(RUNTIME / 'logs/launcher.log'))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['start', 'stop', 'install', 'uninstall', 'status'], nargs='?', default='start')
    parser.add_argument('--no-open', action='store_true')
    args = parser.parse_args()
    if args.action == 'status':
        print('Running: ' + URL if ready() else 'Stopped')
        return
    with (BACKEND / '.launcher.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.action == 'start':
            start(not args.no_open)
        elif args.action == 'install':
            install(not args.no_open)
        elif args.action in ('stop', 'uninstall'):
            if PLIST.exists():
                unload_service()
                PLIST.unlink()
            stop_local()
            print('Scanner stopped and login service removed. Scanner data is preserved.')


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
