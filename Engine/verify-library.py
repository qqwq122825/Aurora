#!/usr/bin/env python3
"""Cross-unit selection, real archive members and independent client."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
CLI = HERE.parent/'Aurora.command'
TESTS = HERE/'Tests'
BIN = Path(os.environ.get('LLVM_ROOT', '/opt/homebrew/opt/llvm@21')) / 'bin'


def run(*cmd, code=0, error=''):
    p = subprocess.run(cmd, capture_output=True)
    if p.returncode != code or error.encode() not in p.stderr:
        raise RuntimeError((cmd, p.returncode, p.stdout, p.stderr))
    return p.stdout


def test(tmp):
    if not os.environ.get('AURORA_PLUGIN'):
        run(HERE/'aurora', '--build', tmp/'plugin.bundle')
        os.environ['AURORA_PLUGIN'] = str(tmp/'plugin.bundle')
    peer, target = TESTS/'LibraryPeer.c', TESTS/'SingleMarked.cpp'
    # Same basename as the first file, in another directory.
    other = tmp/peer.name
    other.write_text('unsigned extra(unsigned x) { return x ^ 13u; }\n')
    src = [peer, target, other]
    client = tmp/'client.c'
    client.write_text('''#include <stdio.h>
unsigned extra(unsigned), library_peer(unsigned), display(unsigned, unsigned), neighbor(unsigned, unsigned);
int main(void) {
    for (unsigned i = 0; i < 65536; ++i) {
        unsigned x = i * 65537u, y = i * 7919u;
        if (display(x,y) != ((x*y)^37u) + (x+19u) || neighbor(x,y) != (x^y)+19u) return 1;
        if (library_peer(x) != x * 3u || extra(x) != (x ^ 13u)) return 2;
    }
    puts("library inputs=65536 mismatch=0 peers=2");
    return 0;
}
''')
    for sdk in ('macosx', 'iphonesimulator', 'iphoneos'):
        out = tmp/sdk
        log = run(CLI, '--library', sdk, out, '--single-marked', *src)
        assert b'target=_ZN5Meter8weightedEjj members=3 changed=1' in log
        data = json.loads((out/'summary.json').read_text())
        assert data['selected_unit_definitions'] == 4 and data['sdk'] == sdk
        assert [m['changed'] for m in data['members']] == [False, True, False]
        assert [m['source'] for m in data['members']] == list(map(str, src))
        contents = []
        for kind in ('Plain', 'Only'):
            archive = out/kind/'libAurora.a'
            assert hashlib.sha256(archive.read_bytes()).hexdigest() == data['archive_sha256'][kind]
            members = run('xcrun', 'ar', 't', archive).decode().splitlines()
            # Apple ar can expose Darwin's archive index; llvm-ar hides it.
            if members and members[0] in ('__.SYMDEF', '__.SYMDEF SORTED'):
                members = members[1:]
            assert members == [m['member'] for m in data['members']]
            payloads = [run('xcrun', 'ar', 'p', archive, name) for name in members]
            for obj, info in zip(payloads, data['members']):
                assert obj and hashlib.sha256(obj).hexdigest() == info[kind.lower()+'_sha256']
            contents.append(payloads)
            if sdk == 'macosx':
                exe = tmp/kind
                run('xcrun', 'clang', '-target', data['triple'], client, archive, '-o', exe)
                assert run(exe) == b'library inputs=65536 mismatch=0 peers=2\n'
        assert [a != b for a, b in zip(*contents)] == [False, True, False]
        print(sdk, 'archive members=3 changed=1 peers=2')
    # No plugin, no opt: the ordinary, independently compiled C source matches.
    expected = tmp/'peer.o'
    sdkroot = run('xcrun', '--sdk', 'macosx', '--show-sdk-path').decode().strip()
    triple = json.loads((tmp/'macosx/summary.json').read_text())['triple']
    run(BIN/'clang', '-std=c17', '-isysroot', sdkroot, '-target', triple,
        '-O2', '-c', other, '-o', expected)
    assert run('xcrun', 'ar', 'p', tmp/'macosx/Only/libAurora.a', 'unit0002.o') == expected.read_bytes()
    bad, alias = tmp/'bad.c', tmp/'alias.c'
    os.link(peer, alias)
    bad.write_text('__attribute__((annotate("aurora:sub_ops=add"))) unsigned t(unsigned x){return x+1;}\n')
    duplicate = tmp/'duplicate.c'
    duplicate.write_text('unsigned extra(unsigned x){return x;}\n')
    failure = tmp/'must not exist'
    cases = [
        ([peer, other], 1, 'got 0'),
        ([target, TESTS/'Pair.cpp'], 1, 'got 2'),
        ([other, TESTS/'Partition.c'], 1, 'multiple active definitions'),
        ([target, bad], 1, 'sub_ops requires'),
        ([target, other, duplicate], 1, 'duplicate external definition'),
        ([peer, target, alias], 2, 'duplicate input'),
        (['--objc-arc', target], 2, 'requires an Objective-C'),
        (['--only', 'display', target], 2, 'unrecognized arguments'),
    ]
    for files, code, why in cases:
        run(CLI, '--library', 'macosx', failure, '--single-marked', *files, code=code, error=why)
        assert not failure.exists() and not list(tmp.glob('.aurora-library.*'))
    previous = (tmp/'macosx/summary.json').read_bytes()
    run(CLI, '--library', 'macosx', tmp/'macosx', '--single-marked', target,
        code=3, error='output already exists')
    assert (tmp/'macosx/summary.json').read_bytes() == previous
    print('library: PASS sdk=3 client=2 inputs=65536 independentPeer=ok rejected=9')


def shared_methods(tmp):
    # Use a fresh source copy with non-ASCII comments and CRLF, including an
    # unused declaration in the same header as the active method.
    src = tmp/'Shared methods'
    src.mkdir()
    for name in ('MeterFlags.h', 'MeterActive.m', 'MeterFixed.mm', 'MeterClient.c'):
        (src/name).write_bytes((TESTS/name).read_bytes().replace(b'\n', b'\r\n'))
    a, b, client = src/'MeterActive.m', src/'MeterFixed.mm', src/'MeterClient.c'
    idle = src/'Idle.m'
    idle.write_text('#include "MeterFlags.h"\nint idle(void) { return 7; }\n')
    named = ['--hikari-methods', 'sub,nosub']
    files = [b, TESTS/'LibraryPeer.c', a, idle]
    snapshot = {p: p.read_bytes() for p in src.iterdir()}
    expected = b'meter inputs=65536 mismatch=0 ordinary=65536 line=13 file=ok\n'
    for sdk in ('macosx', 'iphonesimulator', 'iphoneos'):
        out = tmp/('methods-' + sdk)
        run(CLI, '--library', sdk, out, '--single-marked', '--objc-arc', *named, *files)
        report = json.loads((out/'summary.json').read_text())
        assert report['target'] == '+[ActiveMeter value:]' and report['objc_arc']
        assert report['hikari_methods'] == {'sub': 2, 'nosub': 1}
        assert [m['changed'] for m in report['members']] == [False, False, True, False]
        assert [m['hikari_methods'] for m in report['members']] == [
            {'sub': 1, 'nosub': 1}, {}, {'sub': 1}, {}]
        if sdk == 'macosx':
            reference = tmp/'reference'
            run('xcrun', 'clang', '-target', report['triple'], '-fobjc-arc', '-O2',
                '-DREFERENCE', client, a, b, '-lobjc', '-lc++', '-o', reference)
            assert run(reference, a) == expected
        for kind in ('Plain', 'Only'):
            archive = out/kind/'libAurora.a'
            symbols = run('xcrun', 'nm', '-gu', archive).splitlines()
            assert [s for s in symbols if b'hikari_' in s] == [b'_hikari_other']
            exe = tmp/('meter-' + sdk + kind)
            run('xcrun', '--sdk', sdk, 'clang', '-target', report['triple'], client,
                archive, '-lobjc', '-lc++', '-o', exe)
            if sdk == 'macosx':
                assert run(exe, a) == expected
        assert all(p.read_bytes() == original for p, original in snapshot.items())
    out = tmp/'no library'
    conflict = src/'conflict.c'
    conflict.write_text('void hikari_sub(void) {}\n')
    ref = src/'ordinary.cpp'
    ref.write_text('extern void hikari_sub(); void ordinary() { hikari_sub(); }\n')
    cases = [
        ([*named, a], 1, 'no matching method call across sources'),
        ([*named, b], 1, 'got 0'),
        (['--hikari-methods', 'sub', a, b], 1, 'got 2'),
        ([*named, a, b, conflict], 1, 'reserved external symbol'),
        ([*named, a, b, ref], 1, 'reserved external symbol'),
        (['--hikari-methods', 'sub,sub', a], 1, 'use distinct'),
        ([*named, *named, a], 2, 'one nonempty list'),
        ([*named, TESTS/'LibraryPeer.c'], 2, 'requires an Objective-C'),
    ]
    for args, code, message in cases:
        run(CLI, '--library', 'macosx', out, '--single-marked', *args, code=code, error=message)
        assert not out.exists()
    # A single-file command must still require every listed marker locally.
    run(HERE/'clang-module', 'macosx', out, a, '--plain', *named, code=1,
        error='no matching method call for hikari_nosub')
    for call in ('hikari_sub(EMPTY);', 'hikari_sub(\n#if 0\n42\n#endif\n);',
                 'hikari_sub(\\\n);', 'MARKER();'):
        bad = src/'Bad.m'
        bad.write_text('#define EMPTY\n#define MARKER hikari_sub\n' +
                       b.read_text().replace('hikari_sub();', call))
        run(CLI, '--library', 'macosx', out, '--single-marked', *named, a, bad,
            code=1, error='spelled directly' if 'MARKER' in call else 'literal empty marker')
        assert not out.exists()
    print('shared methods: PASS sdk=3 reference=ok clients=2 CRLF=ok ordinary=65536 rejected=13')


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('run tests without -O')
    with tempfile.TemporaryDirectory(prefix='Aurora library ') as tmp:
        test(Path(tmp))
        shared_methods(Path(tmp))
