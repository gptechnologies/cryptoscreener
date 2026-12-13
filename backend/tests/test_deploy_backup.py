import os
from pathlib import Path
import subprocess
import tarfile

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / 'deploy/backup-ubuntu.sh'


@pytest.mark.parametrize('running,fail_copy', [(True, False), (False, False), (True, True)])
def test_backup_preserves_state_and_restarts_after_copy_failure(tmp_path, running, fail_copy):
    # Mock only Docker and root identity; archive real fixture files in a temp directory.
    project = tmp_path / 'chainideas'
    project.mkdir()
    (project / 'compose.yaml').write_text('services: {}')
    (project / '.env').write_text('PRIVATE_FIXTURE=yes')
    binaries = tmp_path / 'bin'
    binaries.mkdir()
    (binaries / 'id').write_text('#!/bin/sh\necho 0\n')
    (binaries / 'docker').write_text('''#!/usr/bin/env python3
import os, sys
from pathlib import Path
args = sys.argv[1:]
with open(os.environ['CALLS'], 'a') as log:
    log.write(' '.join(args) + '\\n')
if args[:3] == ['compose','ps','-a']:
    print('fixture-container')
elif args[0] == 'inspect':
    print(os.environ['RUNNING'])
elif args[:2] == ['compose','cp']:
    if os.environ['FAIL_COPY'] == 'yes':
        sys.exit(2)
    dest = Path(args[-1]); dest.mkdir()
    (dest / 'scanner.db').write_text('database fixture')
''')
    for command in binaries.iterdir():
        command.chmod(0o755)
    calls = tmp_path / 'calls'
    env = {**os.environ, 'PATH': f'{binaries}:{os.environ["PATH"]}', 'CALLS': str(calls),
           'RUNNING': str(running).lower(), 'FAIL_COPY': 'yes' if fail_copy else 'no'}
    result = subprocess.run(['bash', str(SCRIPT), str(project), str(tmp_path / 'backups')],
                            env=env, text=True, capture_output=True)
    log = calls.read_text()
    if running:
        assert log.index('compose stop scanner') < log.index('compose cp scanner:/data')
        assert log.rstrip().endswith('compose start scanner')
    else:
        assert 'compose stop' not in log and 'compose start' not in log
    if fail_copy:
        assert result.returncode != 0
        assert 'Backup saved' not in result.stdout
    else:
        assert result.returncode == 0, result.stderr
        folder = next((tmp_path / 'backups').iterdir())
        assert folder.stat().st_mode & 0o777 == 0o700
        assert (folder / 'data/scanner.db').read_text() == 'database fixture'
        with tarfile.open(folder / 'source-and-config.tar.gz') as archive:
            assert archive.extractfile('./.env').read() == b'PRIVATE_FIXTURE=yes'
