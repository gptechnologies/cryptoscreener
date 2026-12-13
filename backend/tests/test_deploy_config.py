"""Installer regressions: blank env values must never consume the next line."""
import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    'deploy_configure', Path(__file__).resolve().parents[2] / 'deploy/configure.py')
configure = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(configure)
KEY = 'test-private-key-1234567890'


@pytest.mark.parametrize('saved', ['', '   ', "''", 'bad-key', 'your-helius-api-key', ' # add a key'])
def test_blank_or_invalid_saved_key_prompts_and_preserves_next_lines(tmp_path, monkeypatch, capsys, saved):
    path = tmp_path / '.env'
    path.write_text('HELIUS_API_KEY=' + saved + '\n# Keep this comment\nHELIUS_REQUESTS_PER_SECOND=8\nONE_MIN_VOLUME_THRESHOLD=9999\n')
    prompts = []
    monkeypatch.setattr(configure.getpass, 'getpass', lambda prompt: prompts.append(prompt) or KEY)
    configure.configure(path, source='helius')
    text = path.read_text()
    assert len(prompts) == 1
    assert 'HELIUS_API_KEY=' + KEY + '\n# Keep this comment\nHELIUS_REQUESTS_PER_SECOND=8\n' in text
    assert 'ONE_MIN_VOLUME_THRESHOLD=9999\n' in text
    assert KEY not in capsys.readouterr().out


def test_invalid_input_reprompts_and_extracts_rpc_key(tmp_path, monkeypatch, capsys):
    path = tmp_path / '.env'
    path.write_text('HELIUS_API_KEY=\nSTREAMING_ENABLED=true\n')
    answers = iter(['bad', 'https://mainnet.helius-rpc.com/?api-key=' + KEY])
    monkeypatch.setattr(configure.getpass, 'getpass', lambda prompt: next(answers))
    configure.configure(path, source='helius')
    assert 'HELIUS_API_KEY=' + KEY + '\n' in path.read_text()
    assert 'STREAMING_ENABLED=false' in path.read_text()
    assert KEY not in capsys.readouterr().out


def test_saved_rpc_url_is_normalized_without_prompt(tmp_path, monkeypatch):
    path = tmp_path / '.env'
    path.write_text('export HELIUS_API_KEY="https://mainnet.helius-rpc.com/?api-key=' + KEY + '" # saved\n')
    def unexpected(prompt):
        raise AssertionError('A valid saved key must not prompt')
    monkeypatch.setattr(configure.getpass, 'getpass', unexpected)
    configure.configure(path, source='helius')
    assert 'HELIUS_API_KEY=' + KEY + '\n' in path.read_text()
    assert 'https://' not in path.read_text()


def test_cancellation_does_not_change_configuration(tmp_path, monkeypatch):
    path = tmp_path / '.env'
    original = 'HELIUS_API_KEY=\nSCANNER_SOURCE=browser\n'
    path.write_text(original)
    def cancel(prompt):
        raise EOFError
    monkeypatch.setattr(configure.getpass, 'getpass', cancel)
    with pytest.raises(SystemExit, match='no settings changed'):
        configure.configure(path, source='helius')
    assert path.read_text() == original


@pytest.mark.parametrize('value', [
    'https://example.com/?api-key=' + KEY,
    'https://helius-rpc.com.example.com/?api-key=' + KEY,
    'https://mainnet.helius-rpc.com/?api-key=' + KEY + '&api-key=another-key-12345',
    'https://mainnet.helius-rpc.com/',
    'http://mainnet.helius-rpc.com/?api-key=' + KEY,
])
def test_rejects_non_helius_and_ambiguous_urls(value):
    assert configure.normalize_key(value) is None


def test_browser_configuration_preserves_secrets_without_prompt(tmp_path, monkeypatch):
    path = tmp_path / '.env'
    path.write_text(f'HELIUS_API_KEY={KEY}\nGECKO_REQUESTS_PER_MINUTE=8\nSCANNER_SOURCE=helius\n')
    def unexpected(prompt):
        raise AssertionError('Browser discovery does not require a Helius key')
    monkeypatch.setattr(configure.getpass, 'getpass', unexpected)
    configure.configure(path)
    text = path.read_text()
    assert 'SCANNER_SOURCE=browser' in text
    assert 'GECKO_REQUESTS_PER_MINUTE=8' in text
    assert f'HELIUS_API_KEY={KEY}' in text
    assert 'BROWSER_CHANNEL=\n' in text and 'BROWSER_CDP_URL=\n' in text
    assert 'DISCOVERY_INTERVAL_SECONDS=5\n' in text


def test_browser_upgrade_replaces_old_two_views_with_one_combined_url(tmp_path):
    path = tmp_path / '.env'
    path.write_text('DEXSCREENER_5M_URL=https://dexscreener.com/solana?min5MVol=5000\nDEXSCREENER_1H_URL=https://dexscreener.com/solana?min1HVol=80000\n')
    configure.configure(path)
    text = path.read_text()
    assert 'DEXSCREENER_5M_URL=' not in text and 'DEXSCREENER_1H_URL=' not in text
    assert 'DEXSCREENER_URL=https://dexscreener.com/?rankBy=trendingScoreH6&order=desc&maxAge=1.5&min1HVol=100000&min5MVol=10000&profile=0' in text
    assert 'minLiq=5000' in text
