"""Make an existing OVH installation reachable by hostname with its current login."""
import argparse
import ipaddress
import os
from pathlib import Path
import re
import shlex
import socket
import subprocess
import sys
import tempfile
import time

PROXY = ['docker', 'compose', '--profile', 'public']
ENV = Path('deploy/.env')
CADDY = Path('deploy/Caddyfile')


def field(text, key):
    return re.findall(r'^[ \t]*(?:export[ \t]+)?' + key + r'[ \t]*=[ \t]*([^\r\n]*)', text, re.M)


def updated_env(text, old_host, hostname):
    """Only migrate the installer's IP hostname, never an unrelated custom domain."""
    def one(key):
        values = field(text, key)
        if len(values) != 1:
            raise ValueError('Expected one ' + key + ' in deploy/.env')
        return values[0].strip().strip('"\'')

    if one('SCANNER_DOMAIN') not in (old_host, hostname):
        raise ValueError('Existing domain differs from this VPS. No change made.')
    if not re.fullmatch(r'[A-Za-z0-9_.-]+', one('SCANNER_USERNAME')):
        raise ValueError('Missing or unsupported username')
    if not re.fullmatch(r'\$2[aby]\$[0-9]{2}\$[./A-Za-z0-9]{53}', one('SCANNER_PASSWORD_HASH')):
        raise ValueError('Expected the existing bcrypt website password. No change made.')
    result = re.sub(r'^[ \t]*(?:export[ \t]+)?SCANNER_ALLOWED_IPS[ \t]*=.*(?:\n|$)', '', text, flags=re.M)
    return re.sub(r'^[ \t]*(?:export[ \t]+)?SCANNER_DOMAIN[ \t]*=.*$',
                  'SCANNER_DOMAIN=' + hostname, result, flags=re.M)


def write_env(text):
    with tempfile.NamedTemporaryFile(mode='w', dir=ENV.parent, delete=False) as f:
        f.write(text)
    os.replace(f.name, ENV)


def protected(host, local=False):
    """Require a valid certificate and a Basic challenge for the UI and API."""
    for endpoint in ('/', '/api/snapshot'):
        args = ['curl', '-s', '--max-time', '6', '--noproxy', '*', '-D', '-', '-o', '/dev/null']
        if local:
            args.extend(['--resolve', host + ':443:127.0.0.1'])
        response = subprocess.run(args + ['https://' + host + endpoint], capture_output=True, text=True)
        headers = response.stdout
        if response.returncode:
            return False
        if re.match(r'HTTP/\S+ 2\d\d\b', headers):
            raise RuntimeError('Unexpected public response without a login')
        if not (re.match(r'HTTP/\S+ 401\b', headers) and
                re.search(r'^www-authenticate:\s*Basic\b', headers, re.I | re.M)):
            return False
    return True


def activate(host, old_host, fallback, template):
    if CADDY.read_text() != template:
        raise ValueError('Proxy rules differ from the expected password-protected configuration.')
    original = ENV.read_text()
    updated = updated_env(original, old_host, host)
    # No scanner restart, no changes to the private ports or SSH.
    restart = PROXY + ['up', '-d', '--no-deps', '--force-recreate', 'proxy']
    if updated != original:
        root = Path.cwd().parent / 'chainideas-backups'
        root.mkdir(mode=0o700, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w', dir=root, prefix='proxy-env-', delete=False) as backup:
            backup.write(original)
        print('Saved private proxy backup at', backup.name, flush=True)
        try:
            write_env(updated)
            subprocess.run(PROXY + ['config', '--quiet'], check=True)
            subprocess.run(restart, check=True)
            for _ in range(15):
                if protected(fallback, local=True) or protected(host, local=True):
                    break
                time.sleep(2)
            else:
                raise RuntimeError('Could not confirm HTTPS login protection')
        except BaseException:
            print('Restoring previous proxy settings.', flush=True)
            write_env(original)
            subprocess.run(restart, check=True)
            raise
    print('Proxy settings saved. Checking the public website from your Mac.', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('hostname')
    args = parser.parse_args()
    host = args.hostname.lower()
    if not re.fullmatch(r'vps-[a-z0-9-]+\.vps\.ovh\.(?:us|net)', host):
        parser.error('Use the OVH VPS hostname from the control panel')
    addresses = {ipaddress.ip_address(info[4][0]) for info in socket.getaddrinfo(host, 443)}
    if len(addresses) != 2 or {a.version for a in addresses} != {4, 6} or not all(a.is_global for a in addresses):
        parser.error('Expected a public IPv4 and IPv6 address for this VPS')
    v4, v6 = sorted(addresses, key=lambda a: a.version)
    fallback = str(v6).replace(':', '-') + '.sslip.io'
    template = Path(__file__).with_name('Caddyfile').read_text()
    # Run this same helper on the existing server without downloading a release.
    code = Path(__file__).read_text().split('def main():', 1)[0]
    code += '\nactivate(*' + repr((host, str(v4) + '.sslip.io', fallback, template)) + ')'
    compile(code, '<proxy update>', 'exec')
    command = 'cd ~/chainideas && sudo python3 -c ' + shlex.quote(code)
    subprocess.run(['ssh', '-t', '-o', 'StrictHostKeyChecking=yes', '-o', 'HostKeyAlias=' + str(v4),
                    '-o', 'ConnectTimeout=12', 'ubuntu@' + str(v6), command], check=True)
    deadline = time.monotonic() + 100
    while True:
        if protected(host):
            print('HTTPS login verified. Open https://' + host + '/')
            print('The scanner runs independently. You can close Terminal.')
            return
        if time.monotonic() >= deadline:
            break
        time.sleep(4)
    print('Main hostname still pending. Check certificate issuance and network access.')
    if protected(fallback):
        print('Verified IPv6 login at https://' + fallback + '/')
    sys.exit(1)


if __name__ == '__main__':
    try:
        main()
    except subprocess.CalledProcessError as exc:
        sys.exit(f'Proxy update could not be verified (exit {exc.returncode}). See the SSH output above.')
