#!/usr/bin/env python3
"""Persist a single allowed client address without changing website credentials."""
import argparse
import ipaddress
from pathlib import Path
import re


def host_network(value):
    network = ipaddress.ip_network(value, strict=True)
    if network.prefixlen != network.max_prefixlen:
        raise ValueError('Use a single public client IP, optionally followed by /32 or /128')
    return str(network)


def configure(path, value):
    network = host_network(value)
    path = Path(path)
    text = path.read_text()
    text = re.sub(r'^\s*(?:export\s+)?SCANNER_ALLOWED_IPS=.*(?:\n|$)', '', text, flags=re.MULTILINE)
    path.write_text(text.rstrip('\n') + '\nSCANNER_ALLOWED_IPS=' + network + '\n')
    path.chmod(0o600)
    return network


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('address')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    try:
        network = host_network(args.address)
        if not args.check:
            configure(Path(__file__).resolve().parent / '.env', args.address)
        print(network)
    except (ValueError, OSError) as exc:
        parser.exit(1, str(exc) + '\n')
