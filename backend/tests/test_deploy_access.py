import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location('deploy_access', Path(__file__).resolve().parents[2] / 'deploy/access.py')
access = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(access)


def test_access_update_preserves_credentials_and_rejects_ranges(tmp_path):
    path = tmp_path / '.env'
    original = "SCANNER_DOMAIN=example.com\nSCANNER_PASSWORD_HASH='$2b$fixture'\n"
    path.write_text(original)
    assert access.configure(path, '198.51.100.25') == '198.51.100.25/32'
    assert path.read_text() == original + 'SCANNER_ALLOWED_IPS=198.51.100.25/32\n'
    access.configure(path, '198.51.100.26/32')
    assert original in path.read_text()
    assert path.read_text().count('SCANNER_ALLOWED_IPS=') == 1
    assert '198.51.100.25' not in path.read_text()
    assert path.stat().st_mode & 0o777 == 0o600
    saved = path.read_text()
    for value in ('0.0.0.0/0', '198.51.100.0/24', 'not-an-ip', '198.51.100.25\nOTHER=value'):
        with pytest.raises(ValueError):
            access.configure(path, value)
        assert path.read_text() == saved
    assert access.host_network('2001:db8::1') == '2001:db8::1/128'
