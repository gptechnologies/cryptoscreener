#!/usr/bin/env python3
"""Persist the Compose overlay selection across normal deployment commands."""
import argparse
from pathlib import Path
import re

INTERACTIVE = 'compose.yaml:deploy/compose.interactive.yaml'
ASSIGNMENT = re.compile(r'^[ \t]*(?:export[ \t]+)?COMPOSE_FILE[ \t]*=[^\r\n]*$', re.MULTILINE)


def configure(root, interactive):
    path = Path(root) / '.env'
    text = path.read_text() if path.exists() else ''
    value = INTERACTIVE if interactive else 'compose.yaml'
    text = ASSIGNMENT.sub('', text).rstrip('\n')
    path.write_text((text + '\n' if text else '') + 'COMPOSE_FILE=' + value + '\n')
    path.chmod(0o600)


def is_interactive(root):
    path = Path(root) / '.env'
    text = path.read_text() if path.exists() else ''
    matches = list(ASSIGNMENT.finditer(text))
    return bool(matches and matches[-1].group().split('=', 1)[1].strip().strip('\"\'') == INTERACTIVE)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('interactive', 'headless', 'status'))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    if args.mode != 'status':
        configure(root, args.mode == 'interactive')
    print('interactive' if is_interactive(root) else 'headless')
