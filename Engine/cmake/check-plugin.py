"""Exercise the built module with the repository's fixed numeric fixtures."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parents[1]
TESTS = HERE/'Tests'
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
from instruction_review import definitions


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def check_scope(original, result):
    before, after = definitions(original), definitions(result)
    expected = {'curve', 'series', 'untouched', 'memory'}
    require(before.keys() == after.keys() == expected, 'unexpected set of definitions')
    changed = {name for name in before if before[name] != after[name]}
    require(changed == {'series'}, f'unexpected changed definitions: {sorted(changed)}')


def check(plugin, tools, case, tmp):
    env = {k: v for k, v in os.environ.items() if not k.startswith('AURORA_')}
    env.update(LLVM_ROOT=str(tools.parent), AURORA_PLUGIN=str(plugin))

    def run(*args, **extra):
        return subprocess.check_output(args, env={**env, **extra}, text=True).strip()

    def client(obj, source, expected):
        archive = tmp/'library.a'
        exe = tmp/'client'
        archive.unlink(missing_ok=True)
        run(tools/'llvm-ar', 'rcs', archive, obj)
        run('xcrun', '--sdk', 'macosx', 'clang', '-O2', TESTS/source, archive, '-o', exe)
        require(run(exe) == expected, 'unexpected client output')

    if case == 'Opt':
        # Canonicalize both sides with the same opt: IR printing adds e.g. alignments.
        opt = tools/'opt'
        plain, only = tmp/'plain.ll', tmp/'only.ll'
        run(opt, '-passes=verify', '-S', TESTS/'Integer.ll', '-o', plain)
        log = run(opt, '-load-pass-plugin=' + str(plugin), '-passes=verify,aurora,verify',
                  '-verify-each', '-S', plain, '-o', only,
                  AURORA_ONLY='series', AURORA_PASSES='sub')
        require(log.count(' source=') == 1 and log.startswith('Aurora series ')
                and log.endswith(' source=only'), log)
        run(opt, '-passes=verify', '-disable-output', only)
        check_scope(plain, only)
        for path in (plain, only):
            obj = path.with_suffix('.o')
            run(tools/'clang', '-Wno-override-module', '-isysroot',
                run('xcrun', '--sdk', 'macosx', '--show-sdk-path'), '-c', path, '-o', obj)
            client(obj, 'IntegerClient.c', 'integer inputs=65536 edges=6 mismatch=0')
        print('Opt definitions=4 changed=series clients=2 inputs=65536 edges=6 mismatch=0')
    elif case == 'Reject':
        for source, reason in [('Boundary.c', 'no recognized function markers'),
                               ('Partition.c', 'multiple active definitions')]:
            dest = tmp/'unexpected'
            result = subprocess.run([HERE/'clang-module', 'macosx', dest, TESTS/source,
                                     '--single-marked'], env=env, capture_output=True, text=True)
            require(result.returncode in (1, 2) and reason in result.stderr, result)
            require(not os.path.lexists(dest), 'partial output on failed selection')
        print('Reject no-marker=ok multiple=ok partial=0')
    else:
        source, target, flags = {
            'C': ('BoundaryMarked.c', 'weighted', ['--keep-boundary']),
            'CXX': ('SingleMarked.cpp', '_ZN5Meter8weightedEjj', []),
        }[case]
        dest = tmp/'build'
        log = run(HERE/'clang-module', 'macosx', dest, TESTS/source,
                  '--ir', '--single-marked', *flags)
        require(log.count(' source=') == 1 and 'Aurora ' + target + ' ' in log and
                'selection=single-marked profile=markers source=only' in log, log)
        client(dest/'Module.o', 'BoundaryClient.c', 'boundary inputs=65536 mismatch=0 neighbor=ok')
        print(case, 'selected=' + target, 'inputs=65536 mismatch=0 neighbor=ok')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='Aurora CTest ') as tmp:
        check(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], Path(tmp))
