#!/usr/bin/env python3
"""Exact Swift/C++ overload selection, raw-name equivalence and failure gates."""
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
SRC = HERE/'Tests'
SWIFT = 'Meter.scale(_: Swift.UInt64, by: Swift.UInt64) -> Swift.UInt64'
CPP = 'Meter::scale(unsigned int, unsigned int)'
CXX_SOURCE = SRC/'Overloads.cpp'
SWIFT_SOURCE = SRC/'Overloads.swift'


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def test(tmp):
    env = {k: v for k, v in os.environ.items() if not k.startswith('AURORA_')}
    plugin = tmp/'Aurora.bundle'

    def run(*args, reject=None, error=''):
        cmd = list(map(str, args))
        print('$', shlex.join(cmd), flush=True)
        proc = subprocess.run(cmd, cwd=HERE, env=env, capture_output=True, text=True)
        print('exit:', proc.returncode, 'stdout:', proc.stdout, 'stderr:', proc.stderr, flush=True)
        if reject:
            require(proc.returncode in (1, 2) and error in proc.stderr, 'unexpected failure mode')
            require(not os.path.lexists(reject), 'partial output')
        else:
            require(proc.returncode == 0, 'build or client failed')
        return proc.stdout

    run('./aurora', '--build', plugin)
    env['AURORA_PLUGIN'] = str(plugin)
    env['AURORA_SIGNATURE'] = 'ignore inherited selectors'
    for sdk in ('macosx', 'iphonesimulator', 'iphoneos'):
        for lang, sig, name, source, ir, obj in [
            ('Swift', SWIFT, '$s5Meter5scale_2bys6UInt64VAE_AEtF', SWIFT_SOURCE, 'Result.ll', 'Scene.o'),
            ('C++', CPP, '_ZN5Meter5scaleEjj', CXX_SOURCE, 'Module.ll', 'Module.o')
        ]:
            root = tmp/sdk/lang
            root.mkdir(parents=True)
            swift = lang == 'Swift'
            tool = ['./swift-module', sdk, 'Meter'] if swift else ['./clang-module', sdk]
            listing = run(*tool, root/'Scan', source, '--explain')
            require(listing.count('\tsignature=') == 3, 'expected three signatures')
            selected = [s.split('\t')[0] for s in listing.splitlines() if s.endswith('\tsignature=' + sig)]
            require(selected == [name], 'wrong overload in --explain')
            if not swift:
                require((root/'Scan/Functions.txt').read_text() == listing, 'query mismatch')
                require(not (root/'Scan'/obj).exists(), 'unexpected object')
            for selector, text, folder in [('--only', name, 'Raw'), ('--signature', sig, 'Readable')]:
                opts = [] if swift else ['--ir']
                log = run(*tool, root/folder, source, *opts, '-enable-subobf', '-sub_ops=mul', selector, text)
                require(log.count('source=only') == 1 and 'Aurora ' + name + ' sub=1 ' in log, log)
                if not swift and selector == '--signature':
                    require(' signatureChecked=1 ' in log, 'missing signature identity check')
                require((root/folder/obj).stat().st_size, 'missing object')
            # Swift frontend invocations may use different temporary paths.
            def bodies(folder):
                return re.findall(r'^define .*?^\}', (root/folder/ir).read_text(), re.M | re.S)
            require(len(bodies('Raw')) == 3 and bodies('Raw') == bodies('Readable'), 'raw IR mismatch')
            if sdk == 'macosx':
                exe = root/'client'
                if swift:
                    run('xcrun', 'swiftc', '-parse-as-library', '-O', '-I', root/'Readable',
                        SRC/'OverloadClient.swift', root/'Readable'/obj, '-o', exe)
                else:
                    run('xcrun', 'clang++', '-std=c++17', '-O2', SRC/'OverloadClient.cpp',
                        root/'Readable'/obj, '-o', exe)
                require(run(exe).strip() == lang + ' overloads inputs=65536 mismatch=0', 'client mismatch')

    # A readable signature is ambiguous before inlining, unique afterward.
    # It must be rejected even if the optimized listing shows one candidate.
    ambiguous_source = SRC/'Ambiguous.cpp'
    for sdk in ('macosx', 'iphonesimulator', 'iphoneos'):
        base = tmp/sdk
        tool = ['./clang-module', sdk]
        early = run(*tool, base/'Before', ambiguous_source, '--before-inline')
        late = run(*tool, base/'After', ambiguous_source, '--explain')
        require(early.count('\tsignature=' + CPP) == 2 and late.count('\tsignature=' + CPP) == 1,
                'expected a disappearing second ABI definition')
        bad = base/'ambiguous'
        run(*tool, bad, ambiguous_source, '--signature', CPP, '--ir',
            reject=bad, error='ambiguous signature')
        raw = run(*tool, base/'Exact', ambiguous_source, '--only', '_ZN5Meter5scaleEjj')
        require(raw.count(' source=only') == 1, 'exact raw selection must remain usable')
    bad = tmp/'ambiguous-audit'
    run('../Aurora.command', '--audit', bad, '--source', ambiguous_source, '--signature', CPP,
        reject=bad, error='ambiguous signature')
    print('PASS signature identity: sdk=3 early=2 late=1 rejected=4 exact=3')

    # The compatibility symbol and current Swift symbol display the same
    # signature. Losing either to inlining must not silently resolve the tie.
    twins = SRC/'Ambiguous.swift'
    label = 'Twins.left(Swift.UInt32) -> Swift.UInt32'
    for sdk in ('macosx', 'iphonesimulator', 'iphoneos'):
        base = tmp/sdk/'Swift'
        tool = ['./swift-module', sdk, 'Twins']
        early = run(*tool, base/'Before', twins, '--before-inline')
        late = run(*tool, base/'After', twins, '--explain')
        require(early.count('\tsignature=' + label) == 2 and late.count('\tsignature=' + label) == 1,
                'expected Swift ABI collision to disappear')
        require({p.name for p in (base/'Before').iterdir()} == {'Scene.ll', 'Functions.txt'},
                'early query published build products')
        collision = base/'Ambiguous'
        run(*tool, collision, twins, '--signature', label,
            reject=collision, error='ambiguous signature before optimization')
        raw = run(*tool, base/'Exact', twins, '--only', '$s5Twins4leftys6UInt32VADF')
        require(raw.count(' source=only') == 1, 'exact Swift ABI name rejected')
        entries = (base/'Readable/BeforeInline.txt').read_text().splitlines()
        require([s.split('\t', 1)[0] for s in entries if s.endswith('\tsignature=' + SWIFT)]
                == ['$s5Meter5scale_2bys6UInt64VAE_AEtF'], 'early Swift overload mismatch')
    bad = tmp/'ambiguous-swift-audit'
    run('../Aurora.command', '--audit', bad, '--source', twins, '--module', 'Twins',
        '--signature', label, reject=bad, error='ambiguous signature before optimization')
    print('PASS Swift signature identity: sdk=3 early=2 late=1 rejected=4 exact=3')

    # Two ABI variants display the same text. Neither may win by position.
    collision = tmp/'collision.ll'
    collision.write_text(''.join(
        'define i32 @_ZN5MeterC%dEj(i32 %%x) {\n  %%y = add i32 %%x, %d\n  ret i32 %%y\n}\n' % (n, n)
        for n in (1, 2)))
    ambiguous = 'Meter::Meter(unsigned int)'
    require(run('./aurora', '--explain', collision).count('signature=' + ambiguous) == 2, 'no collision')
    bad = tmp/'bad.ll'
    run('./aurora', collision, bad, '--signature', ambiguous, reject=bad, error='ambiguous signature')
    run('./aurora', collision, tmp/'exact.ll', '-enable-subobf', '--only', '_ZN5MeterC2Ej')
    ir = tmp/'macosx/Swift/Scan/Scene.ll'
    for name in ('Meter.scale', SWIFT.replace('by:', 'plus:'), SWIFT + '*', SWIFT + ' '):
        run('./aurora', ir, bad, '--signature', name, reject=bad, error='no exact signature')
    run('./aurora', ir, bad, '--only', SWIFT, reject=bad, error='one exact defined IR symbol')
    run('./aurora', ir, bad, '--signature', SWIFT, '--only', SWIFT, reject=bad, error='usage:')
    run('./aurora', ir, bad, '--signature', '', reject=bad, error='usage:')
    for args, message in [
        (['--signature', 'Meter::fixed(unsigned int, unsigned int)', '-enable-subobf'], 'negative annotation'),
        (['--signature', CPP, '--signature', CPP], 'usage:'),
        (['--signature', CPP, '--only', '_ZN5Meter5scaleEjj'], 'usage:'),
        (['--signature', 'Meter::scale'], 'no exact signature'),
        (['--explain', '--signature', CPP], 'usage:'),
    ]:
        run('./clang-module', 'macosx', bad, CXX_SOURCE, *args, reject=bad, error=message)
    run('../Aurora.command', '--audit', bad, '--source', CXX_SOURCE, '--only', '_ZN5Meter5scaleEjj',
        '--signature', CPP, reject=bad, error='not allowed with argument')
    print('PASS signatures: targets=3 languages=2 exactIR=6 clients=2 rejected=14 noPartialOutput=ok')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='Aurora Signatures ') as work:
        test(Path(work))
