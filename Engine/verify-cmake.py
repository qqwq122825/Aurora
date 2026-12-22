"""Run the native macOS CMake regression build outside the checkout."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET


def main():
    here = Path(__file__).resolve().parent
    llvm = Path(os.environ.get('LLVM_ROOT', '/opt/homebrew/opt/llvm@21')).resolve()
    with tempfile.TemporaryDirectory(prefix='Aurora CMake ') as root:
        build = Path(root)
        report = build/'results.xml'
        commands = [
            ['cmake', '-S', here, '-B', build, '-G', 'Ninja',
             '-DLLVM_DIR=' + str(llvm/'lib/cmake/llvm'), '-DCMAKE_BUILD_TYPE=Release'],
            ['cmake', '--build', build],
            ['ctest', '--test-dir', build, '-j', '2', '--output-on-failure',
             '--no-tests=error', '--output-junit', report],
        ]
        for cmd in commands:
            result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            if result.returncode:
                sys.stderr.buffer.write(result.stdout)
                sys.exit(result.returncode)
        cases = ET.parse(report).findall('testcase')
        names = {'Aurora.Opt', 'Aurora.C', 'Aurora.CXX', 'Aurora.Reject'}
        if len(cases) != len(names) or {c.get('name') for c in cases} != names or any(
                c.get('status') != 'run' or c.find('skipped') is not None for c in cases):
            sys.exit('Incomplete CTest run')
        for case in sorted(cases, key=lambda c: c.get('name')):
            print(case.findtext('system-out', '').strip())
        print('cmake: PASS tests=4 sdk=macosx')


if __name__ == '__main__':
    try:
        main()
    except OSError as exc:
        sys.exit(str(exc))
