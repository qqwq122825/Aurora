#!/usr/bin/env python3
"""End-to-end checks for --audit on trusted local source fixtures."""
import hashlib
import json
import re
from pathlib import Path
import shlex
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT/'Engine/Tests'


def require(condition, why):
    if not condition:
        raise RuntimeError(why)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def invoke(out, *args, error=None):
    cmd = [str(x) for x in (ROOT/'Aurora.command', '--audit', out, *args)]
    print('$', shlex.join(cmd), flush=True)
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    if error:
        require(proc.returncode != 0 and error in proc.stderr, proc.stderr or proc.stdout)
        require(not out.exists(), 'partial output published')
        return
    require(proc.returncode == 0, proc.stderr)
    return json.loads((out/'summary.json').read_text())


def check(out, source, symbol, defined, *args, expected=None):
    original = digest(source)
    report = invoke(out, '--source', source, '--only', symbol, *args)
    require(digest(source) == original, 'source changed')
    require(report['changed'] == [symbol] and report['defined'] == defined, str(report))
    require(report['ir_sha256']['Only'] != report['ir_sha256']['Plain'], 'unchanged IR')
    require(report['input_sha256'] == digest(out/'Build/Scene.ll'), 'wrong input')
    for mode in ['Plain', 'Only']:
        folder = out/mode
        info = report['builds'][mode]
        require(info['member_sha256'] == digest(folder/'from-archive.o'), 'member SHA mismatch')
        require((folder/'archive.target.asm').stat().st_size, 'no target assembly')
        if expected:
            require(report['runtime'] == 'matched', 'missing runtime check')
            require(expected in info['stdout'], info['stdout'])
            require(info['stdout_sha256'] == digest(folder/'stdout.bin'), 'stdout SHA mismatch')
            require((folder/'linked.target.asm').is_file(), 'no linked disassembly')
        else:
            require(report['runtime'] == 'not-run' and 'executable' not in info, 'unexpected execution')
            require(not (folder/'Client').exists(), 'unexpected executable')
    review_report(out, report['instruction_review'])
    print('checked:', symbol, 'defined:', defined, report['runtime'], report['comparison'])
    return report


def review_report(out, expected=None):
    cmd = [ROOT/'Aurora.command', '--review', out]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if expected is None:
        require(proc.returncode == 2 and 'invalid or incomplete audit' in proc.stderr and
                not proc.stdout, 'invalid review accepted: ' + proc.stdout + proc.stderr)
    else:
        require(proc.returncode == 0, proc.stderr)
        require(json.loads(proc.stdout) == expected, 'offline review differs')


def test_signature_review(out, report):
    """Keep the actual objects untouched; change only the claimed identity."""
    view = report['instruction_review']
    evidence = view['signature']
    names = ['Functions.txt'] + (['BeforeInline.txt'] if report['module'] else [])
    paths = [out/'Build'/name for name in names]
    require(evidence == {'text': report['signature'],
                         'files_sha256': {p.name: digest(p) for p in paths}},
            'incorrect signature evidence')
    review_report(out, view)
    summary = out/'summary.json'
    original = summary.read_bytes()
    wrong = next(row.split('\tsignature=')[-1] for row in paths[0].read_text().splitlines()
                 if '\tsignature=' in row and not row.endswith('\tsignature=' + report['signature']))
    for field, value in [('signature', wrong), ('signature', None), ('signature_schema', True)]:
        summary.write_text(json.dumps({**report, field: value}))
        review_report(out)
    summary.write_bytes(original)
    for path in paths:
        data = path.read_bytes()
        row = next(line for line in data.splitlines(keepends=True)
                   if line.startswith(report['symbol'].encode() + b'\t'))
        for invalid in (data + row, data.replace(row, b''), data + b'other\tblocks=1\n'):
            path.write_bytes(invalid)
            review_report(out)
        path.unlink()
        review_report(out)
        path.write_bytes(data)
    # Pre-digest reports still enforce identity and keep their output shape.
    legacy = json.loads(original)
    del legacy['signature_schema']
    del legacy['instruction_review']['signature']
    summary.write_text(json.dumps(legacy))
    review_report(out, legacy['instruction_review'])
    legacy['signature'] = wrong
    summary.write_text(json.dumps(legacy))
    review_report(out)
    summary.write_bytes(original)
    review_report(out, view)
    print('signature review: PASS inventories=%d rejected=%d legacy=ok' %
          (len(paths), 4 + 4 * len(paths)))


def test_review(out, report):
    review_report(out, report['instruction_review'])
    original = {p: digest(p) for p in out.rglob('*') if p.is_file()}
    for name in ('Only/linked.target.asm', 'Plain/archive.target.asm', 'Plain/stdout.bin',
                 'Only/Client', 'Plain/from-archive.o', 'Only/archive.symbols.txt'):
        path = out/name
        saved = path.read_bytes()
        path.write_bytes(saved[4:])
        review_report(out)
        path.write_bytes(saved)
    summary = out/'summary.json'
    saved = summary.read_bytes()
    for section, key, value in [('instruction_review', 'layers', {}),
                                ('builds', 'Plain', {}), ('comparison', 'archive', {})]:
        changed = json.loads(saved)
        changed[section][key] = value
        summary.write_text(json.dumps(changed))
        review_report(out)
    summary.write_bytes(saved)
    asm = out/'Plain/archive.target.asm'
    real = asm.rename(out/'original.asm')
    asm.symlink_to(real)
    review_report(out)
    asm.unlink()
    real.rename(asm)
    review_report(out, report['instruction_review'])
    require(original == {p: digest(p) for p in out.rglob('*') if p.is_file()}, 'report changed')
    print('review: PASS rejected=10 readOnly=ok')


def test_scope(out, report):
    """Every negative case edits a disposable report, never the program source."""
    view = report['instruction_review']
    scope = view['scope']
    require(report['schema'] == 2 and scope['archives'] == 'full-digest'
            and scope['tracked'] == scope['definitions'] == 4, 'incomplete scope')
    require(scope['layers']['archive']['unchanged'] == 3, 'unexpected changed neighbor')
    original = {p: digest(p) for p in out.rglob('*') if p.is_file()}
    summary = out/'summary.json'
    saved = summary.read_bytes()
    count = 0
    for name in ('Only/libModule.a', 'Plain/libModule.a', 'Only/Module.o', 'Build/Normal.ll',
                 'Build/Result.ll', 'Build/Scene.ll', 'Build/Client.o'):
        path = out/name
        raw = path.read_bytes()
        path.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
        review_report(out)
        path.write_bytes(raw)
        count += 1
    for fields, value in [
        (('defined',), 5),
        (('module',), '../escape'),
        (('comparison', 'archive', 'comparable_neighbors'), 0),
        (('builds', 'Plain', 'archive', 'nearby', '_other'), '0'*64),
        (('builds', 'Only', 'executable', 'nearby'), {}),
        (('archive_unchanged',), []),
        (('executable_other_matches',), ['_unknown']),
        (('instruction_review', 'scope', 'layers', 'archive', 'unchanged'), 20),
    ]:
        changed = json.loads(saved)
        node = changed
        for field in fields[:-1]:
            node = node[field]
        node[fields[-1]] = value
        summary.write_text(json.dumps(changed))
        review_report(out)
        count += 1
    summary.write_bytes(saved)
    # A recomputed digest of an altered archive must not replace comparing
    # its actual member against the independently extracted object.
    archive = out/'Only/libModule.a'
    raw = archive.read_bytes()
    for data in (raw[:-1]+bytes([raw[-1]^1]), raw+raw[8:], raw[:-12], b'!<thin>\n'+raw[8:]):
        archive.write_bytes(data)
        changed = json.loads(saved)
        changed['builds']['Only'].update(archive_sha256=digest(archive), archive_bytes=len(data))
        summary.write_text(json.dumps(changed))
        review_report(out)
        count += 1
    archive.write_bytes(raw)
    summary.write_bytes(saved)
    path = out/'Build/Result.ll'
    raw = path.read_bytes()
    path.write_bytes(raw.replace(b'@other(', b'@different('))
    changed = json.loads(saved)
    changed['ir_files']['Result.ll'] = digest(path)
    summary.write_text(json.dumps(changed))
    review_report(out)
    count += 1
    path.write_bytes(raw)
    summary.write_bytes(saved)
    for path in (archive, out/'Build'):
        real = path.rename(out/'original')
        path.symlink_to(real)
        review_report(out)
        path.unlink()
        real.rename(path)
        count += 1
    review_report(out, view)
    require(original == {p: digest(p) for p in out.rglob('*') if p.is_file()}, 'scope review wrote files')
    print(f'scope: PASS rejected={count} archive=checked IR=checked readOnly=ok')


def test_displacements():
    from instruction_review import displacement_sites
    # Use fixed instruction words with positive and negative displacements.
    # Identical destinations are resolved by unique name, not raw address.
    left = (0x100, bytes.fromhex('feffff97 02000014'))
    right = (0x120, bytes.fromhex('f7ffff97 03000014'))
    a = {0xf8: 'foo', 0x10c: 'bar'}
    b = {0xfc: 'foo', 0x130: 'bar'}
    sites = displacement_sites(left, right, a, b)
    require([(s['offset'], s['opcode'], s['destination'], s['plain_delta'], s['only_delta'])
             for s in sites] == [(0, 'bl', 'foo', -8, -36), (4, 'b', 'bar', 8, 12)], 'B/BL mismatch')
    for target, names in [(right, {**b, 0xfc: 'other'}), (right, {}),
                          ((0x120, bytes.fromhex('f7ffff17 03000014')), b),
                          ((0x120, bytes.fromhex('f7ffff97 1f2003d5')), b),
                          ((0x120, right[1][:4]), b)]:
        require(not displacement_sites(left, target, a, names), 'false displacement match')
    print('scope: PASS B/BL signed=ok differentTarget=ok unresolved=ok mixed=ok')

def test_words():
    import sys
    sys.dont_write_bytecode = True
    from instruction_review import compare

    # Assemble the fixtures independently of the masks used by the decoder.
    import os
    mc = Path(os.environ.get('LLVM_ROOT', '/opt/homebrew/opt/llvm@21'))/'bin/llvm-mc'
    pairs = [(op, reg) for op in ('add', 'mul', 'eor', 'and', 'orr', 'sub') for reg in 'wx']
    fixtures = [f'{op} {reg}0, {reg}{a}, {reg}{b}' for op, reg in pairs
                for a, b in ((8, 9), (9, 8))]
    fixtures.extend(['add w0, w9, w8, lsl #1', 'add w0, w8, w9, lsl #1',
                     'add w1, w9, w8', 'add w0, w9, #8', 'adds w0, w9, w8'])
    output = subprocess.check_output([mc, '-triple=arm64-apple-macosx', '-show-encoding'],
                                     input='\n'.join(fixtures)+'\n', text=True)
    words = [int.from_bytes(bytes(int(x, 16) for x in enc.split(',')), 'little')
             for enc in re.findall(r'encoding: \[([ x0-9a-f,]+)\]', output)]
    require(len(words) == len(fixtures), 'assembly fixture count')
    for i, (op, _) in enumerate(pairs):
        result = compare([words[2*i]], [words[2*i+1]])
        category = 'other' if op == 'sub' else 'source-swap'
        require(result == dict(classification=category, changed_offsets=[0]), op)
    for a, b in [(0, 3), (0, 5), (-5, -4), (0, -3), (0, -2), (0, -1), (0, -5)]:
        require(compare([words[a]], [words[b]])['classification'] == 'other', 'false swap')
    require(compare(words, words)['classification'] == 'identical', 'false change')
    require(compare(words, words[1:]) == dict(classification='resized', changed_offsets=None),
            'compared shifted offsets')
    require(compare(words[:3], [words[1], words[1], words[0]]) ==
            dict(classification='other', changed_offsets=[0, 8]), 'mixed changes')
    print('review: PASS ARM64 words=29 widths=2')


def verify_legacy(tmp):
    flags = 'sub,split,fla,fw,nosub,nosplit'
    client = TESTS/'LegacyClient.c'
    text = (TESTS/'LegacyMethods.m').read_text()
    # Compare both outputs to a separately compiled, unmodified translation
    # unit whose legacy declarations resolve to inert test-only definitions.
    for suffix, selector, steps in [('m', '+[LegacySensor level:]', []),
                                    ('mm', '+[LegacySensor offset:]', ['--passes', 'sub'])]:
        src = tmp/('旧版 方法.' + suffix)
        src.write_text(text.replace('(void);', '();') if suffix == 'm' else text)
        original = digest(src)
        obj = tmp/('reference.' + suffix + '.o')
        exe = tmp/('reference-' + suffix)
        subprocess.run(['xcrun', 'clang', '-O2', '-c', src, '-o', obj], check=True)
        subprocess.run(['xcrun', 'clang', '-O2', '-DREFERENCE', client, obj, '-lobjc',
                        '-lc++', '-o', exe], check=True)
        expected = subprocess.check_output([exe])
        require(expected == b'legacy inputs=65536 mismatch=0 ordinaryCalls=65536\n', 'bad reference')
        out = tmp/('legacy-' + suffix)
        report = invoke(out, '--source', src, '--hikari-methods', flags, '--only', selector,
                        *steps, '--run-client', client)
        require(report['hikari_methods'] == dict(reserved=flags.split(','), calls=9,
                                                  source_sha256=original), 'wrong marker set')
        require(report['changed'] == [selector] and report['defined'] == 8, 'method scope')
        require(report['runtime'] == 'matched' and digest(src) == original, 'input changed')
        require(not list((out/'Build').glob('.methods.*')), 'overlay leaked')
        review_report(out, report['instruction_review'])
        for mode in ('Plain', 'Only'):
            member = out/mode/'from-archive.o'
            imports = subprocess.check_output(['xcrun', 'nm', '-u', member], text=True)
            require(sorted(s for s in imports.splitlines() if s.startswith('_hikari_')) ==
                    ['_hikari_nofw', '_hikari_other'], 'unreserved call lost or marker remained')
            require((out/mode/'stdout.bin').read_bytes() == expected, 'reference mismatch')
    # A real Foundation import, instance selector and no client.
    src = TESTS/'LegacyFoundation.m'
    out = tmp/'legacy-instance'
    result = invoke(out, '--source', src, '--hikari-methods', 'sub,fla,nofla,fw,nofw',
                    '--only=-[DeviceReading read:]', '--passes', 'sub')
    require(result['changed'] == ['-[DeviceReading read:]'] and
            result['hikari_methods']['calls'] == 5 and result['runtime'] == 'not-run',
            'incorrect instance result')
    review_report(out, result['instruction_review'])

    bad = tmp/'bad.m'
    bad.write_text(text.replace('extern void hikari_sub(void);', 'extern void hikari_sub();')
                   .replace('hikari_sub();\n    hikari_split();', 'hikari_sub(value);\n    hikari_split();'))
    main = TESTS/'LegacyMethods.m'
    level = '+[LegacySensor level:]'
    for src, names, selector, extra, error in [
        (main, flags, '+[LegacySensor original:]', ['--passes', 'sub'], 'negative annotation'),
        (main, flags, '+[LegacySensor offset:]', ['--passes', 'split'], 'negative annotation'),
        (bad, flags, level, [], 'standalone direct call'),
        (main, 'sub,sub', level, [], 'use distinct'),
        (main, 'nofla', level, [], 'no matching method call'),
        (main, flags, 'legacy_level', [], 'exact Objective-C method'),
        (main, flags, level, ['--keep-boundary'], 'direct calls'),
        (client, flags, level, [], '.m or .mm'),
    ]:
        invoke(tmp/'invalid-method', '--source', src, '--only', selector,
               '--hikari-methods', names, *extra, error=error)
    print('legacy audit: PASS class=2 instance=1 reference=2 rejected=8')


def verify_marker_profiles(tmp):
    # Keep a second marked overload in the same module. Its invalid local
    # parameter must not leak into the selected profile.
    cpp = tmp/'Two overloads.cpp'
    cpp.write_text((TESTS/'Overloads.cpp').read_text()
                   .replace('noinline)) unsigned scale', 'noinline, annotate("sub"), '
                            'annotate("split"), annotate("nosplit"))) unsigned scale')
                   .replace('noinline)) unsigned long long scale',
                            'noinline, annotate("aurora:split_num=0"))) unsigned long long scale'))
    sig = 'Meter::scale(unsigned int, unsigned int)'
    cases = [
        ('Partition.c', ['--only', 'level'], 'splitNum=3', 'PartitionClient.c'),
        ('Products.c', ['--only', 'weighted'], 'subOps=mul+xor', 'ProductClient.c'),
        (cpp, ['--signature', sig], 'sub=2 split=0 cases=0', 'OverloadClient.cpp'),
        ('Sensor.m', ['--only', '+[Sensor level:]'], 'sub=2 split=0 cases=0', None),
        ('BoundaryMarked.c', ['--only', 'weighted', '--keep-boundary'], 'split=0 cases=0',
         'BoundaryClient.c'),
    ]
    for i, (src, options, expected, client) in enumerate(cases):
        folder = tmp/('markers-' + str(i))
        link = ['--run-client', TESTS/client] if client else []
        report = invoke(folder, '--source', TESTS/src, '--from-markers', *options, *link)
        require(report['from_markers'] and report['changed'] == [report['symbol']] and
                report['defined'] > 1 and report['stats'].count('profile=markers source=only') == 1
                and expected in report['stats'], report['stats'])
        if client:
            require(report['runtime'] == 'matched' and
                    'mismatch=0' in report['builds']['Only']['stdout'], 'wrong profile output')
        if '--signature' in options:
            test_signature_review(folder, report)
        if src == 'BoundaryMarked.c':
            require(report['direct_calls'] == 1, 'lost original call')
        review_report(folder, report['instruction_review'])
    reserved = ['--hikari-methods', 'sub,split,fla,fw,nosub,nosplit']
    for src, options, error in [
        ('Partition.c', ['--only', 'fixed'], 'no active markers'),
        ('Partition.c', ['--only', 'other'], 'no active markers'),
        ('LegacyMethods.m', [*reserved, '--only', '+[LegacySensor offset:]'], 'without fw or wrap'),
        ('Partition.c', ['--only', 'level', '--split-num', '2'], 'without step overrides'),
        ('Products.c', ['--only', 'weighted', '--passes', 'sub'], 'without step overrides'),
        ('Metrics.swift', ['--module', 'Palette', '--only', 'missing'], 'C-family source'),
    ]:
        invoke(tmp/'invalid-marker', '--source', TESTS/src, '--from-markers', *options, error=error)
    print('marker profiles: PASS single=5 linked=4 rejected=6')


def verify_arc(tmp):
    src = tmp / 'ARC source.mm'
    client = tmp / 'ARC client.mm'
    src.write_bytes((TESTS / 'ArcMeter.m').read_bytes())
    client.write_bytes((TESTS / 'ArcClient.m').read_bytes())
    args = ['--objc-arc', '--hikari-methods', 'sub,nosplit', '--from-markers']
    report = check(tmp / 'ARC linked', src, '-[ArcMeter read:]', 6, *args,
                   '--run-client', client, '--foundation',
                   expected='arc inputs=65536 mismatch=0 neighbor=ok weak=nil releases=16')
    require(report['objc_arc'] and report['client_arc'] and report['foundation'] and
            report['hikari_methods']['calls'] == 3, 'ARC flags missing')
    for mode in ('Plain', 'Only'):
        deps = subprocess.check_output(['xcrun', 'otool', '-L', tmp / 'ARC linked' / mode / 'Client'])
        require(b'/Foundation.framework/' in deps, 'Foundation missing from linked client')
    static = check(tmp / 'ARC static', src, '-[ArcMeter offset:]', 6, *args)
    require(static['objc_arc'] and not static['client_arc'] and not static['foundation'],
            'static audit should not link')
    for source, opts, error in [
        (src, ['--foundation'], '--foundation requires --run-client'),
        (src, ['--objc-arc', '--objc-arc'], 'each option only once'),
        (TESTS / 'Partition.c', ['--objc-arc'], 'require a .m or .mm source'),
        (TESTS / 'Metrics.swift', ['--foundation'], 'require a .m or .mm source'),
        (src, ['--hikari-methods', 'sub,nosplit'], 'ArcMeter requires Objective-C ARC'),
    ]:
        invoke(tmp / 'bad-arc', '--source', source, '--only', '-[ArcMeter read:]', *opts, error=error)
    print('arc audit: PASS linked=1 static=1 rejected=5')


def verify_single_marked(tmp):
    legacy = 'sub,nosub,split,nosplit,nofla,nofw,nobcf,nofco,noindibr,nostrenc'
    for name, symbol, options, client in [
        ('SingleMarked.cpp', '_ZN5Meter8weightedEjj', [], 'BoundaryClient.c'),
        ('BoundaryMarked.c', 'weighted', ['--keep-boundary'], 'BoundaryClient.c'),
        ('Exclusions.m', '+[Gauge read:]', ['--hikari-methods', legacy], 'ExclusionsClient.c'),
    ]:
        folder = tmp / ('guard-' + name)
        original = digest(TESTS/name)
        report = invoke(folder, '--source', TESTS/name, '--single-marked', *options,
                        '--run-client', TESTS/client)
        require(report['single_marked'] and report['from_markers'] and report['symbol'] == symbol
                and report['changed'] == [symbol] and report['runtime'] == 'matched'
                and 'selection=single-marked profile=markers source=only' in report['stats']
                and 'mismatch=0' in report['builds']['Only']['stdout'], report['stats'])
        require(digest(TESTS/name) == original, 'changed source')
        if report['keep_boundary']:
            require(report['direct_calls'] == 1, 'lost caller')
        review_report(folder, report['instruction_review'])
    for src, opts, error in [
        ('Partition.c', [], 'multiple active definitions'),
        ('SingleMarked.cpp', ['--only', 'display'], 'not allowed with argument'),
        ('SingleMarked.cpp', ['--from-markers'], 'already reads source markers'),
        ('SingleMarked.cpp', ['--passes', 'sub'], 'without step overrides'),
        ('Metrics.swift', ['--module', 'Palette'], 'C-family source'),
    ]:
        invoke(tmp/'bad-single', '--source', TESTS/src, '--single-marked', *opts, error=error)
    print('single-marked audit: PASS linked=3 rejected=5')


def verify(tmp):
    verify_single_marked(tmp)
    verify_arc(tmp)
    verify_marker_profiles(tmp)
    verify_legacy(tmp)
    test_words()
    test_displacements()
    source = tmp/'有空格 Partition.c'
    source.write_bytes((TESTS/'Partition.c').read_bytes())
    selected = ['--source', source, '--only', 'level']
    client = TESTS/'PartitionClient.c'
    single = check(tmp/'C 输出', source, 'level', 4, '--passes', 'split', '--split-num', '2',
                   '--run-client', client, expected='inputs=131072 mismatch=0')
    require('splitNum=2 source=only' in single['stats'], 'wrong profile')
    test_review(tmp/'C 输出', single)
    test_scope(tmp/'C 输出', single)
    # Check the report against the emitted bytes, not assumptions about codegen.
    for layer in ('archive', 'executable'):
        a, b = (single['builds'][k][layer] for k in ('Plain', 'Only'))
        require(single['comparison'][layer]['target_equal'] == (a['sha256'] == b['sha256']),
                'unsubstantiated byte comparison')
    check(tmp/'Swift', TESTS/'Metrics.swift', '$s7Palette8fitWidthys5Int32VAD_ADtF', 8,
          '--module', 'Palette', '--passes', 'split', '--split-num', '3',
          '--run-client', TESTS/'NumericClient.swift', expected='int64Edges=49 mismatch=0')
    check(tmp/'Cxx', TESTS/'Pair.cpp', '_ZN10AuroraTest3mixEjj', 2, '--passes', 'sub')
    check(tmp/'ObjC', TESTS/'Sensor.m', '+[Sensor level:]', 4, '--passes', 'sub')
    # This overload is the last function before the linker's __stubs.
    # Independently bound the measured range with Apple's load commands.
    dst = tmp/'Swift label'
    sig = 'Meter.scale(_: Swift.UInt32, plus: Swift.UInt32) -> Swift.UInt32'
    info = invoke(dst, '--source', TESTS/'Overloads.swift', '--module', 'Meter',
                  '--signature', sig, '--passes', 'sub', '--sub-ops', 'add',
                  '--run-client', TESTS/'OverloadClient.swift')
    sym = '$s5Meter5scale_4pluss6UInt32VAE_AEtF'
    require(info['signature'] == sig and info['changed'] == [sym] and info['defined'] == 3,
            'wrong overload for plus label')
    test_signature_review(dst, info)
    for mode in ('Plain', 'Only'):
        image = dst/mode/'Client'
        meta = subprocess.check_output(['xcrun', 'otool', '-l', image], text=True)
        section = re.search(r'sectname __text\s+segname __TEXT\s+addr (0x\w+)\s+size (0x\w+)', meta)
        require(section and 'sectname __stubs' in meta, 'missing section boundary fixture')
        end = int(section[1], 16) + int(section[2], 16)
        result = info['builds'][mode]['executable']
        require(result['symbol_end'] == end == result['text_end'], 'last symbol crosses __text')
        require(result['symbol_start'] + result['bytes'] == end, 'incorrect instruction count')
        require('inputs=65536 mismatch=0' in info['builds'][mode]['stdout'], 'wrong client result')
        lines = (dst/mode/'linked.target.asm').read_text().splitlines()
        require(int(lines[-1].split(':')[0], 16) + 4 == end, 'linker stub counted as source code')
    print('checked:', sym, 'signature + __text end verified with otool')
    rejected = tmp/'rejected'
    for args, error in [
        ([*selected, '--only', 'other'], 'only once'),
        ([*selected, '--passes', 'wrap'], 'invalid single-function steps'),
        ([*selected, '--split-num', '11'], 'invalid choice'),
        (['--source', source, '--only', 'fixed', '--passes', 'split'], 'negative annotation'),
        (['--source', source, '--only', 'lev*'], 'one exact defined IR symbol'),
    ]:
        invoke(rejected, *args, error=error)
    # Both binaries return success and print the same word, but the actual
    # bytes differ in trailing whitespace. Never compare stripped strings.
    mismatch = tmp/'unequal.c'
    mismatch.write_text('#include <stdio.h>\n#include <string.h>\n'
                        'extern unsigned level(unsigned);\n'
                        'int main(int argc, char **argv) { if (level(2) == 0) return 1;\n'
                        'puts(strstr(argv[0], "/Plain/") ? "ok" : "ok "); return 0; }\n')
    invoke(rejected, *selected, '--run-client', mismatch, error='client stdout differs')
    require(not list(tmp.glob('.audit.*')), 'temporary directory leaked')
    print('audit: PASS source=5 linked=3 static=2 rejected=6 exactStdout=ok noPartialOutput=ok')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='AuroraSourceAudit.') as folder:
        verify(Path(folder))
