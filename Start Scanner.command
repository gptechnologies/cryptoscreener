#!/bin/bash
set -e
cd "$(dirname "$0")"
printf 'Starting ChainIdeas...\nThe scanner page and its discovery browser will open automatically.\n\n'
if /usr/bin/python3 scripts/scanner.py start; then
  exit 0
else
  scanner_exit_code=$?
  printf '\nStartup failed. The error is shown above.\nLogs: %s/backend/logs/launcher.log and scanner.log\n' "$PWD"
  read -r -p 'Press Return to close this launcher. ' || true
  exit "$scanner_exit_code"
fi
