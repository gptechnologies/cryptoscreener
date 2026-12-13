#!/usr/bin/env python3
"""Build a Terminal-free macOS launcher pointing at this checkout."""
import json
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def build():
    if sys.platform != 'darwin':
        raise RuntimeError('This launcher is for macOS.')
    output = ROOT / 'output'
    output.mkdir(exist_ok=True)
    artwork = ROOT / 'ChainIdeas App Shortcut Icon.png'
    if not artwork.is_file():
        raise RuntimeError(f'Missing shortcut artwork: {artwork}')
    app = output / 'ChainIdeas.app'
    source = '''property scannerRoot: ROOT_VALUE
property scannerStarted: false

on controlScanner(scannerAction)
    with timeout of 600 seconds
        do shell script "cd " & quoted form of scannerRoot & " && /usr/bin/python3 scripts/scanner.py " & quoted form of scannerAction & " 2>&1"
    end timeout
end controlScanner

on openScanner()
    try
        my controlScanner("start")
        set scannerStarted to true
    on error errorMessage
        display dialog "Could not start ChainIdeas:" & return & return & errorMessage with title "ChainIdeas" buttons {"OK"} default button "OK" with icon stop
        if not scannerStarted then quit
    end try
end openScanner

on run
    my openScanner()
end run

on reopen
    my openScanner()
end reopen

on idle
    return 60
end idle

on quit
    if scannerStarted then
        try
            my controlScanner("stop")
        on error errorMessage
            display dialog "Could not stop ChainIdeas:" & return & return & errorMessage with title "ChainIdeas" buttons {"OK"} default button "OK" with icon stop
            return
        end try
    end if
    continue quit
end quit
'''.replace('ROOT_VALUE', json.dumps(str(ROOT), ensure_ascii=False))
    with tempfile.TemporaryDirectory(prefix='chainideas-app-') as staging:
        staging = Path(staging)
        script = staging / 'launcher.applescript'
        script.write_text(source)
        subprocess.run(['/usr/bin/osacompile', '-s', '-o', str(app), str(script)], check=True)
        iconset = staging / 'Scanner.iconset'
        iconset.mkdir()
        subprocess.run(['/usr/bin/swift', '-module-cache-path', str(output / 'swift-cache'),
                        str(ROOT / 'scripts/macos-icon.swift'), str(iconset), str(artwork)], check=True)
        resources = app / 'Contents/Resources'
        subprocess.run(['/usr/bin/iconutil', '-c', 'icns', str(iconset), '-o',
                        str(resources / 'Scanner.icns')], check=True)
        # Applets may also load this resource directly for their Dock icon.
        shutil.copy2(resources / 'Scanner.icns', resources / 'applet.icns')
        info_file = app / 'Contents/Info.plist'
        info = plistlib.loads(info_file.read_bytes())
        # osacompile's asset-catalog icon name takes precedence over IconFile.
        info.pop('CFBundleIconName', None)
        info.update(CFBundleIdentifier='com.chainideas.desktop',
                    CFBundleName='ChainIdeas', CFBundleDisplayName='ChainIdeas',
                    CFBundleIconFile='Scanner.icns', CFBundleShortVersionString='1.1',
                    CFBundleVersion='4',
                    NSAppleEventsUsageDescription='Open the scanner in your browser.')
        info_file.write_bytes(plistlib.dumps(info))
        subprocess.run(['/usr/bin/codesign', '--force', '--sign', '-', str(app)], check=True)
    print(app)


if __name__ == '__main__':
    build()
