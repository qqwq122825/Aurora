#!/usr/bin/env python3
"""End-to-end checks for --audit on trusted local source fixtures."""
import hashlib
import json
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
    print('checked:', symbol, 'defined:', defined, report['runtime'], report['comparison'])
    return report


def verify(tmp):
    source = tmp/'有空格 Partition.c'
    source.write_bytes((TESTS/'Partition.c').read_bytes())
    selected = ['--source', source, '--only', 'level']
    client = TESTS/'PartitionClient.c'
    single = check(tmp/'C 输出', source, 'level', 4, '--passes', 'split', '--split-num', '2',
                   '--run-client', client, expected='inputs=131072 mismatch=0')
    require('splitNum=2 source=only' in single['stats'], 'wrong profile')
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
    print('audit: PASS source=4 linked=2 static=2 rejected=6 exactStdout=ok noPartialOutput=ok')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='AuroraSourceAudit.') as folder:
        verify(Path(folder))
