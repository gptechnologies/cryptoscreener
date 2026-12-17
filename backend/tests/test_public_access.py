import importlib.util
from pathlib import Path
import shlex
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('public_access', ROOT / 'deploy/public_access.py')
access = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(access)

OLD = '1.2.3.4.sslip.io'
HOST = 'vps-example.vps.ovh.us'
CREDENTIALS = "SCANNER_USERNAME=scanner\nSCANNER_PASSWORD_HASH='$2a$14$" + ('a' * 53) + "'\n"
ORIGINAL = f"SCANNER_DOMAIN={OLD}\n" + CREDENTIALS + "SCANNER_ALLOWED_IPS=192.0.2.1/32\n"


def test_migrate_keeps_login_and_rejects_custom_domains():
    fresh = access.updated_env(ORIGINAL, OLD, HOST)
    assert fresh == f'SCANNER_DOMAIN={HOST}\n' + CREDENTIALS
    assert access.updated_env(fresh, OLD, HOST) == fresh
    for value in (ORIGINAL.replace(OLD, 'custom.test'), ORIGINAL.replace(CREDENTIALS, ''), ORIGINAL.replace('$2a$', 'text')):
        with pytest.raises(ValueError):
            access.updated_env(value, OLD, HOST)


def test_ssh_payload_updates_only_proxy_and_preserves_backup(tmp_path, monkeypatch):
    project = tmp_path / 'chainideas'
    (project / 'deploy').mkdir(parents=True)
    monkeypatch.chdir(project)
    access.ENV.write_text(ORIGINAL)
    access.CADDY.write_text((ROOT / 'deploy/Caddyfile').read_text())
    monkeypatch.setattr(sys, 'argv', ['public_access.py', HOST])
    monkeypatch.setattr(access.socket, 'getaddrinfo', lambda *_: [(0, 0, 0, '', (ip, 443)) for ip in ['1.2.3.4', '2606:4700:4700::1111']])
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[0] == 'ssh':
            assert 'StrictHostKeyChecking=yes' in cmd and 'HostKeyAlias=1.2.3.4' in cmd
            remote = shlex.split(cmd[-1])
            assert remote[:-1] == ['cd', '~/chainideas', '&&', 'sudo', 'python3', '-c']
            exec(remote[-1], {})
        if cmd[0] == 'curl':
            assert not {'-k', '--insecure'}.intersection(cmd)
            return subprocess.CompletedProcess(cmd, 0, 'HTTP/2 401\nwww-authenticate: Basic realm="restricted"\n')
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(subprocess, 'run', fake_run)
    access.main()
    assert access.ENV.read_text() == 'SCANNER_DOMAIN=' + HOST + '\n' + CREDENTIALS
    backup, = (tmp_path / 'chainideas-backups').glob('proxy-env-*')
    assert backup.read_text() == ORIGINAL and backup.stat().st_mode & 0o777 == 0o600
    assert [cmd for cmd in calls if 'up' in cmd] == [access.PROXY + ['up', '-d', '--no-deps', '--force-recreate', 'proxy']]
    assert sum(1 for cmd in calls if cmd[0] == 'curl') == 4


def test_rolls_back_on_missing_auth(tmp_path, monkeypatch):
    project = tmp_path / 'chainideas'
    (project / 'deploy').mkdir(parents=True)
    monkeypatch.chdir(project)
    access.ENV.write_text(ORIGINAL)
    access.CADDY.write_text('test')
    monkeypatch.setattr(subprocess, 'run', lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, 'HTTP/2 200\n'))
    with pytest.raises(RuntimeError, match='without a login'):
        access.activate(HOST, OLD, 'ipv6.localhost', 'test')
    assert access.ENV.read_text() == ORIGINAL
