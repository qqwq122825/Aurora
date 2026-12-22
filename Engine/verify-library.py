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


def review_library(out):
    data = json.loads((out/'summary.json').read_text())
    if not data['triple'].startswith('arm64-'):
        run(CLI, '--review', out, code=2, error='unsupported library target')
        return
    result = json.loads(run(CLI, '--review', out, '--scope'))
    assert result['symbol'] == data['target'] and result['selected'] == data['selected']
    assert result['ir'] == 'full-digest' and result['runtime'] == 'not-run'
    assert result['target_equal'] is False and result['sdk'] == data['sdk']
    assert result['scope'] == dict(definitions=data['selected_unit_definitions'],
                                   unchanged_members=len(data['members'])-1,
                                   unchanged_neighbors=data['selected_unit_definitions']-1,
                                   other_changes=[])


def review_checks(tmp):
    out = tmp/'macosx'
    summary = out/'summary.json'
    saved = summary.read_bytes()
    data = json.loads(saved)
    if not data['triple'].startswith('arm64-'):
        return

    def snapshot():
        return {p: p.read_bytes() for p in out.rglob('*') if p.is_file()}

    original = snapshot()
    review_library(out)
    assert original == snapshot()
    for key, value, reason in [
        ('library_schema', 2, 'unsupported library format'),
        ('selected', 'unit0000.o', 'wrong changed member'),
        ('members', data['members'][::-1], 'invalid member order'),
        ('selected_unit_definitions', 99, 'invalid selected IR'),
    ]:
        summary.write_text(json.dumps({**data, key: value}))
        run(CLI, '--review', out, code=2, error=reason)
    legacy = json.loads(saved)
    del legacy['library_schema'], legacy['selected_ir_sha256']
    summary.write_text(json.dumps(legacy))
    assert json.loads(run(CLI, '--review', out))['ir'] == 'definitions-only'
    summary.write_bytes(saved)
    for path, why in [('Plain/libAurora.a', 'archive digest'), ('Only/Selected.ll', 'IR digest')]:
        f = out/path
        f.write_bytes(original[f] + b'\n')
        run(CLI, '--review', out, code=2, error=why)
        f.write_bytes(original[f])
    # The archive digest alone must not stand in for independently checking
    # the members, even if an unrelated rebuild replaced a whole archive.
    archive = out/'Only/libAurora.a'
    changed = tmp/'Changed.cpp'
    changed.write_text((TESTS/'SingleMarked.cpp').read_text().replace('x + 19u', 'x + 18u'))
    other = tmp/'rebuild'
    run(CLI, '--library', 'macosx', other, '--single-marked',
        TESTS/'LibraryPeer.c', changed, tmp/'LibraryPeer.c')
    updated = json.loads((other/'summary.json').read_text())
    archive.write_bytes((other/'Only/libAurora.a').read_bytes())
    data['archive_sha256']['Only'] = updated['archive_sha256']['Only']
    summary.write_text(json.dumps(data))
    run(CLI, '--review', out, code=2, error='member digest mismatch')
    data['members'][1]['only_sha256'] = updated['members'][1]['only_sha256']
    summary.write_text(json.dumps(data))
    diff = json.loads(run(CLI, '--review', out))
    assert '_ZN5Meter8weightedEj' in diff['scope']['other_changes']
    run(CLI, '--review', out, '--scope', code=2, error='neighbor bytes changed')
    archive.write_bytes(original[archive])
    summary.write_bytes(saved)
    review_library(out)
    assert original == snapshot()
    print('library review: PASS legacy=ok readOnly=ok rejected=8 neighbor=detected')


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
        review_library(out)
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
        (['--only', 'display', target], 2, 'not allowed with argument'),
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
        review_library(out)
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


def check_library_signature(out):
    summary, records = out/'summary.json', out/'Signatures.json'
    old, snapshot = summary.read_bytes(), records.read_bytes()
    data = json.loads(old)
    if not data['triple'].startswith('arm64-'):
        return
    view = json.loads(run(CLI, '--review', out, '--scope'))
    assert view['signature'] == dict(status='verified', text=data['selection']['value'],
                                     members=2, labels={'early': 3, 'optimized': 3})
    assert data['signature_inventory_sha256'] == hashlib.sha256(snapshot).hexdigest()
    wrong = json.loads(old)
    wrong['selection']['value'] = 'Meter::weighted(unsigned int)'
    summary.write_text(json.dumps(wrong))
    run(CLI, '--review', out, code=2, error='library signature mismatch')
    summary.write_bytes(old)
    records.write_bytes(snapshot + b'\n')
    run(CLI, '--review', out, code=2, error='inventory digest mismatch')
    for stage in ('early', 'optimized'):
        # A matching digest must not excuse a second match in a peer.
        rows = json.loads(snapshot)
        rows[0][stage].append([data['target'], data['selection']['value']])
        records.write_text(json.dumps(rows))
        changed = {**data, 'signature_inventory_sha256': hashlib.sha256(records.read_bytes()).hexdigest()}
        summary.write_text(json.dumps(changed))
        run(CLI, '--review', out, '--scope', code=2, error='library signature mismatch: ' + stage)
    records.unlink()
    summary.write_bytes(old)
    run(CLI, '--review', out, code=2, error='expected regular file')
    legacy = json.loads(old)
    legacy['library_schema'] = 1
    del legacy['signature_inventory_sha256']
    summary.write_text(json.dumps(legacy))
    assert json.loads(run(CLI, '--review', out))['signature']['status'] == 'unverified-legacy'
    run(CLI, '--review', out, '--scope', code=2, error='legacy library lacks signature evidence')
    records.write_bytes(snapshot)
    summary.write_bytes(old)
    review_library(out)
    print('library signature: PASS sdk=' + data['sdk'] + ' stages=2 rejected=6 legacy=explicit')


def exact_profiles(tmp):
    # Two translation units with active markers. The selector must be
    # independent of source order and of the other overload's local veto.
    meter, pair = TESTS/'SingleMarked.cpp', TESTS/'Pair.cpp'
    products = TESTS/'Products.c'
    raw = '_ZN5Meter8weightedEjj'
    sig = 'Meter::weighted(unsigned int, unsigned int)'
    flags = ['--hikari-methods', 'sub,split,fla,fw,nosub,nosplit']
    legacy = TESTS/'LegacyMethods.m'
    client = tmp/'exact.c'
    client.write_text('''unsigned display(unsigned, unsigned), neighbor(unsigned, unsigned), pair_sum(unsigned, unsigned);
int main(void) {
    for (unsigned i = 0; i < 65536u; ++i) {
        unsigned x = i * 65537u, y = i * 7919u;
        if (display(x,y) != ((x*y)^37u) + (x+19u) || neighbor(x,y) != (x^y)+19u) return 1;
        if (pair_sum(x,y) != (x^y)+19u) return 2;
    }
    return 0;
}
''')
    for sdk in ('macosx', 'iphonesimulator', 'iphoneos'):
        hashes = []
        for mode, value, sources in [('signature', sig, [pair, meter]), ('only', raw, [meter, pair])]:
            out = tmp/(sdk + '-' + mode)
            run(CLI, '--library', sdk, out, '--from-markers', '--' + mode, value, *sources)
            review_library(out)
            data = json.loads((out/'summary.json').read_text())
            assert data['target'] == raw and data['selected_unit_definitions'] == 4
            assert data['selection'] == dict(mode=mode, value=value, from_markers=True)
            if mode == 'signature':
                check_library_signature(out)
            else:
                assert data['library_schema'] == 1 and not (out/'Signatures.json').exists()
            assert [m['changed'] for m in data['members']] == [s == meter for s in sources]
            hashes.append({m['source']: (m['plain_sha256'], m['only_sha256']) for m in data['members']})
            assert 'profile=markers source=only' in (out/'Aurora.log').read_text()
            for kind in ('Plain', 'Only'):
                lib = out/kind/'libAurora.a'
                for member in data['members']:
                    obj = run('xcrun', 'ar', 'p', lib, member['member'])
                    assert hashlib.sha256(obj).hexdigest() == member[kind.lower()+'_sha256']
                if sdk == 'macosx':
                    exe = tmp/(mode + kind)
                    run('xcrun', 'clang', '-target', data['triple'], client, lib, '-o', exe)
                    run(exe)
        assert hashes[0] == hashes[1]
    # An ordinary declaration in a peer file does not count as a definition.
    use = tmp/'use.c'
    use.write_text('extern unsigned weighted(unsigned, unsigned);\n'
                   'unsigned read_value(unsigned x) { return weighted(x,x); }\n')
    for name, opts, sources, test_client, marker in [
        ('weighted', [], [use, products, pair], 'ProductClient.c', 'subOps=mul+xor'),
        ('+[LegacySensor level:]', flags, [pair, legacy], 'LegacyClient.c', 'wrap=0'),
    ]:
        out = tmp/test_client
        run(CLI, '--library', 'macosx', out, '--only', name, '--from-markers', *opts, *sources)
        review_library(out)
        data = json.loads((out/'summary.json').read_text())
        assert data['target'] == name and [m['changed'] for m in data['members']] == [
            i == 1 for i in range(len(sources))]
        assert marker in (out/'Aurora.log').read_text()
        for kind in ('Plain', 'Only'):
            exe = out/kind/'Client'
            run('xcrun', 'clang', '-target', data['triple'], TESTS/test_client,
                out/kind/'libAurora.a', '-lobjc', '-lc++', '-o', exe)
            assert b'mismatch=0' in run(exe)
    duplicate = tmp/'duplicate.cpp'
    duplicate.write_bytes(meter.read_bytes())
    unmarked = tmp/'unmarked.c'
    unmarked.write_text('unsigned weighted(unsigned x, unsigned y) { return x*y; }\n')
    failure = tmp/'rejected exact'
    checks = [
        (['--signature', 'Meter::weighted', pair, meter], 'got 0'),
        (['--signature', 'Meter::weighted(unsigned int)', meter], 'no active markers'),
        (['--only', sig, meter], 'got 0'),
        (['--only', 'display', meter], 'no active markers'),
        (['--only', 'stable', products], 'no active markers'),
        (['--only', 'weighted', products, unmarked], 'no active markers'),
        (['--only', raw, duplicate, meter], 'got 2'),
        (['--signature', sig, meter, duplicate], 'got 2'),
        (['--only', '+[LegacySensor offset:]', *flags, legacy], 'without fw or wrap'),
        (['--only', '+[LegacySensor original:]', *flags, legacy], 'no active markers'),
    ]
    for args, message in checks:
        run(CLI, '--library', 'macosx', failure, '--from-markers', *args, code=1, error=message)
        assert not failure.exists()
    for options in (['--only', raw], ['--signature', sig], ['--single-marked', '--from-markers'],
                    ['--only', raw, '--from-markers', '--only', raw],
                    ['--signature', sig, '--from-markers', '--only', raw],
                    ['--only', raw, '--from-markers', '--from-markers']):
        run(CLI, '--library', 'macosx', failure, *options, meter, code=2, error='usage:')
        assert not failure.exists()
    assert not list(tmp.glob('.aurora-library.*'))
    print('exact library: PASS sdk=3 raw=signature order=ok clients=8 C=ok ObjC=ok rejected=16')


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('run tests without -O')
    with tempfile.TemporaryDirectory(prefix='Aurora library ') as tmp:
        test(Path(tmp))
        review_checks(Path(tmp))
        shared_methods(Path(tmp))
        exact_profiles(Path(tmp))
