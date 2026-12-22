#!/usr/bin/env python3
"""Rebuild the Swift demo in separate directories and compare shipped archives."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PLATFORMS = ('macos-arm64', 'ios-arm64-simulator', 'ios-arm64')


def build(dest):
    dest.mkdir()
    audit = dest/'audit'
    kit = dest/'kit'
    # Do not let the caller's archive environment hide a missing build flag.
    env = {k: v for k, v in os.environ.items()
           if k != 'ZERO_AR_DATE' and not k.startswith('AURORA_')}
    for option, output in [('--audit', audit), ('--export', kit)]:
        subprocess.run(['./Aurora.command', option, output], cwd=ROOT, env=env, check=True)
    report = json.loads((audit/'summary.json').read_text())
    if report['runtime'] != 'matched':
        raise RuntimeError('Swift client outputs do not match')
    archives = {}
    for mode in ('Plain', 'Only'):
        path = audit/mode/'libAuroraScene.a'
        if digest(path) != report['builds'][mode]['archive_sha256']:
            raise RuntimeError(f'incorrect archive digest: {path}')
        archives[mode] = path
    for sdk in PLATFORMS:
        archives[sdk] = kit/'AuroraScene.xcframework'/sdk/'AuroraScene.framework/AuroraScene'
    return archives


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(tmp):
    first = build(tmp/'first')
    second = build(tmp/'second build')
    failures = []
    for name, a in first.items():
        b = second[name]
        if not a.read_bytes().startswith(b'!<arch>\n') or a.read_bytes() != b.read_bytes():
            failures.append(name)
        print(name, digest(a), digest(b), flush=True)
    if failures:
        raise RuntimeError('archive mismatch: ' + ', '.join(failures))
    print('reproducible archives: PASS audit=2 xcframework=3')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='AuroraArchives.') as temp:
        verify(Path(temp))
