#!/usr/bin/env python3
"""Check selective inlining constraints using compiled fixtures, not just log tags."""
import json
import os
from pathlib import Path
import platform
import re
import shlex
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
TESTS = HERE/'Tests'
C = TESTS/'Boundary.c'
CPP = TESTS/'Boundary.cpp'
MARKED = TESTS/'BoundaryMarked.c'
CLIENT = TESTS/'BoundaryClient.c'
SIGNATURE = 'Meter::weighted(unsigned int, unsigned int)'
MANGLED = '_ZN5MeterL8weightedEjj'
RESULT = 'boundary inputs=65536 mismatch=0 neighbor=ok'


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def verify(root):
    env = {k: v for k, v in os.environ.items() if not k.startswith('AURORA_')}

    def run(*args, reject=None, error=''):
        cmd = list(map(str, args))
        print('$', shlex.join(cmd), flush=True)
        p = subprocess.run(cmd, env=env, cwd=HERE, text=True, capture_output=True)
        print('exit:', p.returncode, 'stdout:', p.stdout, 'stderr:', p.stderr, flush=True)
        if reject:
            require(p.returncode in (1, 2) and error in p.stderr, 'wrong rejection')
            require(not os.path.lexists(reject), 'partial output on failure')
        else:
            require(p.returncode == 0, 'command failed')
        return p.stdout

    plugin = root/'plugin.bundle'
    run('./aurora', '--build', plugin)
    env['AURORA_PLUGIN'] = str(plugin)
    # The user must opt in through a flag, not by accidental inheritance.
    env['AURORA_KEEP_BOUNDARY'] = '1'
    devices = json.loads(run('xcrun', 'simctl', 'list', 'devices', 'booted', '-j'))
    sim = next((d['udid'] for k, ds in devices['devices'].items() if '.iOS-' in k
                for d in ds if d['state'] == 'Booted'), None)
    arch = platform.machine()
    live = 0
    for sdk, triple in [('macosx', arch+'-apple-macosx13.0'),
                        ('iphonesimulator', arch+'-apple-ios16.0-simulator'),
                        ('iphoneos', 'arm64-apple-ios16.0')]:
        folder = root/sdk
        folder.mkdir()
        tool = ['./clang-module', sdk]
        raw = run(*tool, folder/'Early', CPP, '--before-inline')
        require(raw.count('signature=Meter::weighted(') == 2 and
                MANGLED + '\tdirectCalls=1' in raw, 'missing early overload')
        require(not (folder/'Early/Module.o').exists(), 'unexpected object')
        late = run(*tool, folder/'Late', CPP, '--explain')
        require('weighted' not in late, 'expected both helpers to inline without opt-in')
        for case, source, opts, target in [
            ('only', C, ['--only', 'weighted', '-enable-subobf'], 'weighted'),
            ('annotation', MARKED, [], 'weighted'),
            ('single-marked', MARKED, ['--single-marked'], 'weighted'),
            ('signature', CPP, ['--signature', SIGNATURE, '-enable-subobf'], MANGLED)
        ]:
            out = folder/case
            log = run(*tool, out, source, '--keep-boundary', '--ir', *opts)
            require('Aurora boundary ' + target + ' directCalls=1' in log and
                    log.count(' source=') == 1, 'missing or extra target')
            if case == 'single-marked':
                require('selection=single-marked profile=markers source=only' in log, log)
            text = (out/'Module.ll').read_text()
            names = set(re.findall(r'^define .*?@([^(]+)\(', text, re.M))
            require(names == {'display', 'neighbor', target}, 'unrelated helper retained')
            require('aurora.pending-boundary' not in text, 'temporary attribute leaked')
            require(len(re.findall(r'\bcall .*?@' + target + r'\(', text)) == 1, 'no unique call')
            exe = folder/(case + '-client')
            run('xcrun', '--sdk', sdk, 'clang', '-target', triple, '-isysroot',
                run('xcrun', '--sdk', sdk, '--show-sdk-path').strip(),
                '-O2', CLIENT, out/'Module.o', '-o', exe)
            if sdk == 'macosx' or (sdk == 'iphonesimulator' and sim):
                runner = [] if sdk == 'macosx' else ['xcrun', 'simctl', 'spawn', sim]
                require(run(*runner, exe).strip() == RESULT, 'client mismatch')
                live += 1
            else:
                print(sdk, case, 'linked only')
    # A direct caller is required both before and after optimization.
    bad = root/'rejected'
    base = C.read_text()
    marked = MARKED.read_text()
    count = 0

    def reject(text, error, *args):
        nonlocal count
        src = root/'bad.c'
        src.write_text(text)
        run('./clang-module', 'macosx', bad, src, '--keep-boundary', *args, reject=bad, error=error)
        count += 1

    # Guarded selection must not pick a winner after an active marker disappears.
    drift = root/'drift.c'
    drift.write_text('''__attribute__((noinline)) unsigned current(unsigned x) {
  (void)__builtin_annotation(0, "aurora:sub");
  if ((x & 7u) > 9u) (void)__builtin_annotation(0, "aurora:split");
  return x+3;
}
''')
    disabled = root/'disabled.c'
    disabled.write_text(marked.replace('"sub"', '"nosub"'))
    for source, opts, error in [
        (C, [], 'no recognized function markers'),
        (disabled, [], 'no active definition'),
        (TESTS/'Partition.c', [], 'multiple active definitions'),
        (TESTS/'Partition.c', ['--keep-boundary'], 'multiple active definitions'),
        (TESTS/'Curve.c', [], 'without fw or wrap'),
        (drift, [], 'definition or profile changed'),
        (MARKED, ['--only', 'weighted'], 'usage:'),
        (MARKED, ['--from-markers'], 'no other selector'),
        (MARKED, ['-enable-subobf'], 'no other selector'),
        (MARKED, ['--single-marked'], 'usage:'),
    ]:
        run('./clang-module', 'macosx', bad, source, '--single-marked', *opts, reject=bad, error=error)
    # Pre-existing IR has no pre-optimization snapshot. Apply the same count
    # and compare with the exact-symbol selector on one identical input.
    for source, name in [('SingleMarked.cpp', 'one'), ('Partition.c', 'many')]:
        run('./clang-module', 'macosx', root/name, TESTS/source, '--explain')
    ir = root/'one/Module.ll'
    single_log = run('./aurora', ir, root/'one.ll', '--single-marked')
    require('selection=single-marked profile=markers source=only' in single_log, single_log)
    run('./aurora', ir, root/'exact.ll', '--from-markers', '--only', '_ZN5Meter8weightedEjj')
    require((root/'one.ll').read_bytes() == (root/'exact.ll').read_bytes(), 'different exact IR')
    bad_ir = root/'bad.ll'
    run('./aurora', root/'many/Module.ll', bad_ir, '--single-marked',
        reject=bad_ir, error='multiple active definitions')
    print('single-marked: PASS guarded=3 exactIR=ok rejected=11')
    single = ['--only', 'weighted', '-enable-subobf']
    reject(base, 'one exact defined IR symbol', '--only', 'absent')
    reject(base, 'no direct caller before optimization', '--only', 'display')
    reject(base.replace('inline unsigned weighted', 'inline __attribute__((always_inline)) unsigned weighted'),
           'cannot override always_inline', *single)
    reject(marked.replace('"sub"', '"nosub"'), 'negative annotation', *single)
    reject(marked.replace('"sub"', '"nosub"'), 'no active annotation')
    reject(marked.replace('inline unsigned bias', 'inline __attribute__((annotate("sub"))) unsigned bias'),
           'multiple active annotations')
    reject(marked.replace('return weighted(value, gain) + bias(value);',
                          'weighted(value, gain); return bias(value);'), 'no direct caller after optimization')
    for options in [['--plain'], ['--explain'], ['--before-inline'], ['--caller', 'display'],
                    ['--rules', TESTS/'Curve.rules'], ['--keep-boundary', *single]]:
        reject(base, 'usage:', *options)
    run('../Aurora.command', '--audit', bad, '--source', TESTS/'Metrics.swift', '--module', 'Palette',
        '--only', 'fitWidth', '--keep-boundary', reject=bad, error='requires a C-family source')
    count += 1
    if arch == 'arm64':
        audit = root/'Audit'
        run('../Aurora.command', '--audit', audit, '--source', CPP, '--signature', SIGNATURE,
            '--keep-boundary', '--passes', 'sub', '--run-client', CLIENT)
        data = json.loads((audit/'summary.json').read_text())
        require(data['keep_boundary'] and data['direct_calls'] == 1 and data['changed'] == [MANGLED]
                and data['defined'] == 3 and data['runtime'] == 'matched', 'wrong selected definition')
        for info in data['builds'].values():
            require(info['stdout'] == RESULT and len(info['executable']['incoming']['bl']) == 1,
                    'linked call or client result missing')
    print(f'PASS boundary: sdk=3 cases=12 runs={live} rejected={count} noPartialOutput=ok')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='Aurora boundary ') as temp:
        verify(Path(temp))
