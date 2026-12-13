import importlib.util
from pathlib import Path

SPEC = importlib.util.spec_from_file_location('browser_mode', Path(__file__).resolve().parents[2] / 'deploy/browser-mode.py')
mode = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mode)


def test_interactive_mode_persists_and_preserves_other_compose_settings(tmp_path):
    path = tmp_path / '.env'
    original = 'SCANNER_SOURCE=browser\n# retained setting\n'
    path.write_text(original)
    assert not mode.is_interactive(tmp_path)
    mode.configure(tmp_path, True)
    assert mode.is_interactive(tmp_path)
    assert original in path.read_text()
    saved = path.read_text()
    mode.configure(tmp_path, True)
    assert path.read_text() == saved
    assert path.stat().st_mode & 0o777 == 0o600
    mode.configure(tmp_path, False)
    assert not mode.is_interactive(tmp_path)
    assert original in path.read_text()
    assert path.read_text().count('COMPOSE_FILE=') == 1


def test_mode_handles_new_and_quoted_compose_environment(tmp_path):
    assert not mode.is_interactive(tmp_path)
    mode.configure(tmp_path, True)
    assert mode.is_interactive(tmp_path)
    (tmp_path / '.env').write_text("export COMPOSE_FILE='" + mode.INTERACTIVE + "'\n")
    assert mode.is_interactive(tmp_path)
    mode.configure(tmp_path, False)
    assert not mode.is_interactive(tmp_path)


def test_jupiter_overlay_with_optional_ipv6_and_rollback(tmp_path):
    path = tmp_path / '.env'
    path.write_text('KEEP=yes\n')
    mode.configure(tmp_path, False, api=True, ipv6='2606:4700:4700::1111')
    saved = path.read_text()
    assert mode.mode(tmp_path) == 'api'
    assert 'SCANNER_IPV6_SITE=2606-4700-4700--1111.sslip.io' in saved
    mode.configure(tmp_path, False, api=True, ipv6='2606:4700:4700::1111')
    assert path.read_text() == saved
    mode.configure(tmp_path, True)
    assert path.read_text() == 'KEEP=yes\nCOMPOSE_FILE=' + mode.INTERACTIVE + '\n'
