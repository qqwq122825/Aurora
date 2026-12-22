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


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('run tests without -O')
    with tempfile.TemporaryDirectory(prefix='Aurora library ') as tmp:
        test(Path(tmp))
