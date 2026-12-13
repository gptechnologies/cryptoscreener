"""Local startup must use current code and avoid overlapping shutdowns."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import signal

import pytest

SPEC = importlib.util.spec_from_file_location('local_launcher', Path(__file__).resolve().parents[2]/'scripts/scanner.py')
launcher = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(launcher)


def test_stop_waits_for_process_exit_even_when_http_is_already_down(tmp_path, monkeypatch):
    pidfile=tmp_path/'pid'; pidfile.write_text('1234')
    monkeypatch.setattr(launcher,'PIDFILE',pidfile)
    monkeypatch.setattr(launcher,'ready',lambda:False)
    def command(args, **kwargs):
        return SimpleNamespace(stdout='python -m app.serve' if args[0]=='ps' else 'n'+str(launcher.BACKEND)+'\n')
    monkeypatch.setattr(launcher.subprocess,'run',command)
    calls=[]
    def kill(pid, sig):
        calls.append(sig)
        if len(calls)==4: raise ProcessLookupError
    monkeypatch.setattr(launcher.os,'kill',kill)
    monkeypatch.setattr(launcher.time,'sleep',lambda seconds:None)
    launcher.stop_local()
    assert calls==[signal.SIGTERM,0,0,0]
    assert not pidfile.exists()


def test_start_uses_checkout_code_with_saved_installed_database(tmp_path, monkeypatch):
    backend=tmp_path/'backend'; backend.mkdir()
    runtime=tmp_path/'runtime'; runtime.mkdir(); (runtime/'scanner.db').touch()
    monkeypatch.setattr(launcher,'BACKEND',backend)
    monkeypatch.setattr(launcher,'RUNTIME',runtime)
    monkeypatch.setattr(launcher,'PYTHON',backend/'.venv/bin/python')
    monkeypatch.setattr(launcher,'PIDFILE',backend/'pid')
    monkeypatch.setattr(launcher,'PLIST',tmp_path/'absent.plist')
    monkeypatch.setattr(launcher,'prepare',lambda:None)
    monkeypatch.delenv('DATABASE_PATH',raising=False)
    ready=iter([False,True]); monkeypatch.setattr(launcher,'ready',lambda:next(ready))
    started=[]
    def popen(args, **kwargs): started.append((args,kwargs)); return SimpleNamespace(pid=4321)
    monkeypatch.setattr(launcher.subprocess,'Popen',popen)
    launcher.start(open_browser=False)
    args,options=started[0]
    assert args==[str(backend/'.venv/bin/python'),'-m','app.serve']
    assert options['cwd']==backend
    assert options['env']['DATABASE_PATH']==str(runtime/'scanner.db')


@pytest.fixture
def prepared_checkout(tmp_path, monkeypatch):
    backend = tmp_path / 'backend'
    python = backend / '.venv/bin/python'
    python.parent.mkdir(parents=True)
    python.touch()
    frontend = tmp_path / 'frontend'
    (frontend / 'node_modules').mkdir(parents=True)
    (frontend / 'dist').mkdir()
    (frontend / 'dist/index.html').touch()
    (backend / 'requirements.txt').write_text('example==1.0\n')
    monkeypatch.setattr(launcher, 'ROOT', tmp_path)
    monkeypatch.setattr(launcher, 'BACKEND', backend)
    monkeypatch.setattr(launcher, 'PYTHON', python)
    return backend


def test_dependency_update_is_reused_on_later_launches(prepared_checkout, monkeypatch):
    stamp = prepared_checkout / '.venv/.chainideas-requirements'
    stamp.write_text('example==0.9\n')
    commands = []
    monkeypatch.setattr(launcher.subprocess, 'run', lambda args, **kwargs: commands.append(args))
    launcher.prepare()
    launcher.prepare()
    assert len(commands) == 1
    assert commands[0][1:4] == ['-m', 'pip', 'install']
    assert stamp.read_bytes() == (prepared_checkout / 'requirements.txt').read_bytes()


def test_failed_dependency_update_is_retried(prepared_checkout, monkeypatch):
    stamp = prepared_checkout / '.venv/.chainideas-requirements'
    stamp.write_text('example==0.9\n')
    attempts = []
    def install(args, **kwargs):
        attempts.append(args)
        if len(attempts) == 1:
            raise launcher.subprocess.CalledProcessError(1, args)
    monkeypatch.setattr(launcher.subprocess, 'run', install)
    with pytest.raises(launcher.subprocess.CalledProcessError):
        launcher.prepare()
    assert stamp.read_text() == 'example==0.9\n'
    launcher.prepare()
    assert len(attempts) == 2
    assert stamp.read_bytes() == (prepared_checkout / 'requirements.txt').read_bytes()


def test_start_reopens_running_app_without_another_backend(monkeypatch, prepared_checkout):
    monkeypatch.setattr(launcher, 'ready', lambda: True)
    def unexpected(*args, **kwargs):
        pytest.fail('Already-running scanner must not be prepared or started again')
    prepared = []
    monkeypatch.setattr(launcher, 'prepare', lambda: prepared.append(True))
    monkeypatch.setattr(launcher.subprocess, 'Popen', unexpected)
    opened = []
    monkeypatch.setattr(launcher.webbrowser, 'open', opened.append)
    launcher.start()
    assert prepared == [True]
    assert opened == [launcher.page_url()]
    assert '/?build=' in opened[0]


def test_page_url_changes_with_frontend_build(tmp_path, monkeypatch):
    index = tmp_path / 'frontend/dist/index.html'
    index.parent.mkdir(parents=True)
    monkeypatch.setattr(launcher, 'ROOT', tmp_path)
    index.write_text('<script src="old.js"></script>')
    old = launcher.page_url()
    index.write_text('<script src="new.js"></script>')
    assert launcher.page_url() != old
    assert launcher.page_url() == launcher.page_url()


def test_frontend_html_is_not_cached(tmp_path):
    from dataclasses import replace
    from fastapi.testclient import TestClient
    from app.config import Settings
    from app.main import create_app
    (tmp_path / 'index.html').write_text('<html>current build</html>')
    app = create_app(replace(Settings(), frontend_path=tmp_path))
    client = TestClient(app)
    for path in ['/', '/?build=test', '/index.html']:
        response = client.get(path)
        assert response.status_code == 200
        assert response.headers['cache-control'] == 'no-store'
