#!/usr/bin/env python3
"""Check integer builtin preservation, numerical behavior and scope."""
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
TESTS = HERE/'Tests'
BIN = Path(os.environ.get('LLVM_ROOT', '/opt/homebrew/opt/llvm@21'))/'bin'
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
from instruction_review import definitions

ENV = {k: v for k, v in os.environ.items() if not k.startswith('AURORA_')}


def run(*cmd, reject=None):
    p = subprocess.run(cmd, capture_output=True, env=ENV, text=True)
    if reject:
        if p.returncode == 0 or reject not in p.stderr:
            raise RuntimeError((cmd, p.returncode, p.stdout, p.stderr))
    elif p.returncode:
        raise RuntimeError((cmd, p.returncode, p.stdout, p.stderr))
    return p.stdout


def calls(body):
    return [(name, re.findall(r'i1 (true|false)', args))
            for name, args in re.findall(r'call .*?@(llvm\.[\w.]+)\((.*)\)', body)]


def compare(before, after, selected):
    run(BIN/'opt', '-passes=verify', '-disable-output', after)
    left, right = definitions(before), definitions(after)
    assert left.keys() == right.keys()
    assert {k for k in left if left[k] != right[k]} == set(selected)
    assert all(calls(left[k]) == calls(right[k]) for k in left)


def bounds(tmp):
    src = TESTS/'TileBounds.ll'
    run(BIN/'opt', '-passes=verify', '-disable-output', src)
    for name, count in [('narrow', 1), ('vector', 3)]:
        out = tmp/(name + '.ll')
        log = run(HERE/'aurora', src, out, '-enable-subobf', '--only', name)
        assert f'intBuiltins={count}' in log
        assert calls(definitions(src)[name]) == calls(definitions(out)[name])
    for name, reason in [('mask', 'unsupported-intrinsic'), ('odd', 'unsupported-intrinsic'),
                         ('wide', 'unsupported-vector'), ('mixed', 'local: intrinsic'),
                         ('floating', 'unsupported-intrinsic'), ('intrinsic_only', 'unchanged')]:
        out = tmp/'no.ll'
        run(HERE/'aurora', src, out, '-enable-subobf', '--only', name, reject=reason)
        assert not out.exists()
    print('integer builtins: zeroPolicy=true+false vector=ok rejected=6')


def check_platform(tmp, sdk, target, device):
    root = tmp/sdk
    root.mkdir()
    sysroot = run('xcrun', '--sdk', sdk, '--show-sdk-path').strip()
    cc = ['xcrun', '--sdk', sdk, 'clang', '-target', target, '-isysroot', sysroot, '-O2']
    swift = ['xcrun', '--sdk', sdk, 'swiftc', '-target', target, '-sdk', sysroot,
             '-swift-version', '6', '-O', '-parse-as-library']

    def client(name, *args):
        exe = root/(name + '-client')
        run(*args, '-o', exe)
        if sdk == 'iphoneos':
            assert re.search(r'platform IOS\b', run('xcrun', 'vtool', '-show-build', exe))
            return
        if sdk == 'iphonesimulator' and not device:
            return
        prefix = ['xcrun', 'simctl', 'spawn', device] if sdk == 'iphonesimulator' else []
        lang = name.split('-')[0]
        assert run(*prefix, exe).strip() == lang + ' tiles samples=65536 edges=49 mismatch=0'

    source = TESTS/'Tile.c'
    listing = run(HERE/'clang-module', sdk, root/'scan', source, '--explain')
    assert listing.count('intBuiltins=') == 5
    before = root/'scan/Module.ll'
    names = {n for body in definitions(before).values() for n, _ in calls(body)}
    expected = {'llvm.vector.reduce.' + op + '.v4i32'
                for op in ('add', 'mul', 'and', 'or', 'xor', 'smin', 'smax', 'umin', 'umax')}
    expected.update('llvm.' + op + '.i32' for op in ('ctpop', 'ctlz', 'cttz', 'bswap', 'bitreverse'))
    assert names == expected, names
    client('C-native', *cc, TESTS/'TileClient.c', source)
    for mode, opts, selected in [
        ('only', ['--single-marked'], ['tile_score']),
        ('rules', ['--rules', TESTS/'Tile.rules'], ['tile_score', 'totals', 'extrema', 'flags', 'record_tile'])
    ]:
        dest = root/('c-' + mode)
        log = run(HERE/'clang-module', sdk, dest, source, '--ir', *opts)
        assert log.count('intBuiltins=') == len(selected) and 'tile_score sub=2' in log
        if mode == 'rules':
            assert 'scope=local shape=ok' in log
        compare(before, dest/'Module.ll', selected)
        client('C-' + mode, *cc, TESTS/'TileClient.c', dest/'Module.o')

    source = TESTS/'Tile.swift'
    native = root/'native'
    native.mkdir()
    run(*swift, '-module-name', 'Tile', '-enable-library-evolution', '-whole-module-optimization',
        '-emit-module', '-emit-module-path', native/'Tile.swiftmodule', '-emit-object', source,
        '-o', native/'Scene.o')
    client('Swift-native', *swift, '-I', native, TESTS/'TileClient.swift', native/'Scene.o')
    for mode, sig, count in [
        ('score', 'Tile.tileScore(Swift.SIMD4<Swift.UInt32>, Swift.UInt32) -> Swift.UInt32', 2),
        ('padding', 'Tile.padding(Swift.UInt32) -> Swift.UInt32', 3)
    ]:
        dest = root/('swift-' + mode)
        log = run(HERE/'swift-module', sdk, 'Tile', dest, source, '-enable-subobf', '--signature', sig)
        assert f'intBuiltins={count}' in log
        match = re.search(r'^Aurora (\S+) sub=', log, re.M)
        assert match and ('tileScore' if mode == 'score' else 'padding') in match[1]
        normalized = dest/'normalized.ll'
        run(BIN/'opt', '-passes=verify', '-S', dest/'Scene.ll', '-o', normalized)
        compare(normalized, dest/'Result.ll', [match[1]])
        client('Swift-' + mode, *swift, '-I', dest, TESTS/'TileClient.swift', dest/'Scene.o')
    ran = sdk == 'macosx' or (sdk == 'iphonesimulator' and device)
    print(sdk, 'C=3 Swift=3', 'samples=65536 edges=49 mismatch=0' if ran else 'link-only')


def main():
    arch = platform.machine()
    devices = json.loads(run('xcrun', 'simctl', 'list', 'devices', 'booted', '-j'))['devices']
    device = next((d['udid'] for runtime, entries in devices.items() if '.iOS-' in runtime
                   for d in entries if d['state'] == 'Booted'), None)
    with tempfile.TemporaryDirectory(prefix='Aurora tiles ') as folder:
        tmp = Path(folder)
        plugin = tmp/'Tiles.bundle'
        run(HERE/'aurora', '--build', plugin)
        ENV['AURORA_PLUGIN'] = str(plugin)
        bounds(tmp)
        for sdk, target in [('macosx', arch + '-apple-macosx13.0'),
                            ('iphonesimulator', arch + '-apple-ios16.0-simulator'),
                            ('iphoneos', 'arm64-apple-ios16.0')]:
            check_platform(tmp, sdk, target, device)
    print('reductions: PASS ids=14 sdk=3 single=ok mixed=ok')


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('run tests without -O')
    main()
