#!/usr/bin/env python3
"""Configure filtered browser discovery, or explicitly select Helius rollback."""
import argparse
import getpass
import os
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit


def normalize_key(value):
    """Accept a bare key or a Helius RPC URL without printing either."""
    value = value.strip()
    if value.startswith(("'", '"')):
        quoted = re.fullmatch(r"(['\"])(.*?)\1(?:[ \t]+#.*)?", value)
        if not quoted:
            return None
        value = quoted.group(2)
    else:
        value = re.split(r'[ \t]+#', value, maxsplit=1)[0].strip()
    if '://' in value:
        try:
            url = urlsplit(value)
            host = url.hostname or ''
            if url.scheme not in ('https', 'wss') or not (
                host == 'helius-rpc.com' or host.endswith('.helius-rpc.com')
            ):
                return None
            keys = parse_qs(url.query).get('api-key', [])
            if len(keys) != 1:
                return None
            value = keys[0]
        except ValueError:
            return None
    if value.lower().startswith(('your_', 'your-', 'replace_', 'replace-')):
        return None
    return value if re.fullmatch(r'[A-Za-z0-9_-]{16,200}', value) else None


def assignment(name):
    # Horizontal whitespace only: \s would consume a blank value's newline
    # and incorrectly read the next setting/comment as the API key.
    return re.compile(r'^[ \t]*(?:export[ \t]+)?' + re.escape(name)
                      + r'[ \t]*=[ \t]*([^\r\n]*)\r?$', re.M)


def configure(path=Path('backend/.env'), source='browser'):
    text = path.read_text() if path.exists() else ''
    matches = list(assignment('HELIUS_API_KEY').finditer(text))
    key = normalize_key(matches[-1].group(1)) if matches else None
    while source == 'helius' and not key:
        try:
            value = getpass.getpass('Helius API key or HTTPS RPC URL (hidden): ')
        except (EOFError, KeyboardInterrupt):
            raise SystemExit('\nConfiguration cancelled; no settings changed. Run again using ssh -t.') from None
        key = normalize_key(value)
        if not key:
            print('That value is not a supported key or Helius RPC URL. Please try again.')
    if source not in ('browser', 'helius'):
        raise ValueError('Unknown discovery source')
    values = {'SCANNER_SOURCE': source, 'STREAMING_ENABLED': 'false'}
    if source == 'helius':
        values['HELIUS_API_KEY'] = key
    else:
        values.update(BROWSER_HEADLESS='true', BROWSER_CHANNEL='', BROWSER_CDP_URL='', DISCOVERY_INTERVAL_SECONDS='5', QUALIFIED_REFRESH_SECONDS='1', CANDIDATE_MARKET_REFRESH_SECONDS='60')
        saved = list(assignment('DEXSCREENER_URL').finditer(text))
        values['DEXSCREENER_URL'] = saved[-1].group(1).strip().strip('\"\'') if saved else 'https://dexscreener.com/?rankBy=trendingScoreH6&order=desc&maxAge=1.5&min1HVol=100000&min5MVol=10000&profile=0&minLiq=5000&chainIds=solana'
        for name in ('DEXSCREENER_5M_URL', 'DEXSCREENER_1H_URL'):
            text = assignment(name).sub('', text)
    # Keep existing user budgets and filter settings on upgrades.
    for name, value in values.items():
        pattern = assignment(name)
        if pattern.search(text):
            text = pattern.sub(lambda match: name + '=' + value, text)
        else:
            text += '\n' + name + '=' + value + '\n'
    tmp = path.with_suffix('.env.tmp')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as stream:
        stream.write(text)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    print(f'{source.capitalize()} discovery configured; existing candle and budget settings preserved.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', choices=('browser', 'helius'), default='browser')
    configure(source=parser.parse_args().source)
