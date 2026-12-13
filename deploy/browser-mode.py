#!/usr/bin/env python3
"""Persist the Compose overlay selection across normal deployment commands."""
import argparse
import ipaddress
from pathlib import Path
import re

INTERACTIVE = 'compose.yaml:deploy/compose.interactive.yaml'
API = 'compose.yaml:deploy/compose.api.yaml'
IPV6 = re.compile(r'^[ \t]*(?:export[ \t]+)?SCANNER_IPV6_SITE[ \t]*=[^\r\n]*$', re.MULTILINE)
ASSIGNMENT = re.compile(r'^[ \t]*(?:export[ \t]+)?COMPOSE_FILE[ \t]*=[^\r\n]*$', re.MULTILINE)


def configure(root, interactive, *, api=False, ipv6=None):
    path = Path(root) / '.env'
    text = path.read_text() if path.exists() else ''
    value = API if api else INTERACTIVE if interactive else 'compose.yaml'
    text = ASSIGNMENT.sub('', IPV6.sub('', text)).rstrip('\n')
    if api and ipv6:
        address = ipaddress.IPv6Address(ipv6)
        if not address.is_global or '%' in ipv6:
            raise ValueError('Use the public IPv6 address of this server')
        host = str(address).replace(':', '-') + '.sslip.io'
        text = (text + '\n' if text else '') + 'SCANNER_IPV6_SITE=' + host
    path.write_text((text + '\n' if text else '') + 'COMPOSE_FILE=' + value + '\n')
    path.chmod(0o600)


def mode(root):
    path = Path(root) / '.env'
    text = path.read_text() if path.exists() else ''
    matches = list(ASSIGNMENT.finditer(text))
    value = matches[-1].group().split('=', 1)[1].strip().strip('"\'') if matches else ''
    return {INTERACTIVE: 'interactive', API: 'api'}.get(value, 'headless')


def is_interactive(root):
    return mode(root) == 'interactive'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('interactive', 'headless', 'api', 'status'))
    parser.add_argument('--ipv6')
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    if args.mode != 'status':
        configure(root, args.mode == 'interactive', api=args.mode == 'api', ipv6=args.ipv6)
    print(mode(root))
