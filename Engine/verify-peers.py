#!/usr/bin/env python3
"""Regression for strict archive coverage and unchanged function diagnostics."""
import json
from pathlib import Path
import subprocess
import tempfile
import sys

sys.dont_write_bytecode = True
from instruction_review import require_same_peers

ROOT = Path(__file__).resolve().parents[1]


def run(*args, error=None):
    cmd = ['./Aurora.command', *map(str, args)]
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    if error:
        if not p.returncode or error not in p.stderr or p.stdout:
            raise RuntimeError((cmd, p.returncode, p.stderr, p.stdout))
    elif p.returncode:
        raise RuntimeError((cmd, p.returncode, p.stderr))
    return p.stdout


def test_ranges():
    plain = {'target': b'a', 'peer': b'b'}
    assert require_same_peers('target', plain, dict(plain, target=b'c'))['verified'] == 1
    assert require_same_peers('target', {'target': b'a'}, {'target': b'b'})['verified'] == 0
    for other in (dict(plain, peer=b'c'), {'target': b'a'}, dict(plain, extra=b'd')):
        try:
            require_same_peers('target', plain, other)
        except ValueError:
            continue
        raise RuntimeError('different peer set or bytes accepted')


def test_cli(tmp):
    # This label is emitted literally, without the usual Darwin C prefix.
    # The ordinary audit reports missing peers; strict mode must fail closed.
    src = tmp/'Label.c'
    src.write_text('__attribute__((noinline, annotate("sub")))\n'
                   'unsigned selected(unsigned x) { return x ^ 37u; }\n'
                   'unsigned other(unsigned x) __asm__("other_label");\n'
                   'unsigned other(unsigned x) { return x + 4u; }\n')
    options = ['--source', src, '--single-marked']
    normal = tmp/'ordinary'
    run('--audit', normal, *options)
    view = json.loads(run('--review', normal))
    stats = view['scope']['layers']['archive']
    assert stats['missing_plain'] == stats['missing_only'] == ['_other_label']
    error = 'incomplete archive peer coverage'
    run('--review', normal, '--strict-peers', error=error)
    invalid = tmp/'ShouldNotCompile.c'
    invalid.write_text('#error "unexpected client compilation"\n')
    reject = tmp/'reject'
    run('--audit', reject, *options, '--strict-peers', '--run-client', invalid, error=error)
    assert not reject.exists() and not list(tmp.glob('.audit.*'))

    valid = tmp/'complete'
    run('--audit', valid, '--strict-peers', '--source', ROOT/'Engine/Tests/Tile.c',
        '--single-marked', '--run-client', ROOT/'Engine/Tests/TileClient.c')
    summary = valid/'summary.json'
    data = json.loads(summary.read_bytes())
    assert data['strict_peers'] is True and data['runtime'] == 'matched'
    result = json.loads(run('--review', valid))
    assert result == json.loads(run('--review', valid, '--strict-peers'))
    assert result['peer_check'] == {'layer': 'archive', 'verified': 5}
    data['instruction_review']['peer_check']['verified'] = 0
    summary.write_text(json.dumps(data))
    run('--review', valid, error='saved review differs')

    # A no-op is not a verifier failure. Use a single, constant-return block.
    src.write_text('unsigned fixed(void) { return 42u; }\n')
    run('--audit', reject, '--source', src, '--only', 'fixed', '--passes', 'sub',
        error='unchanged function: fixed')
    assert not reject.exists() and not list(tmp.glob('.audit.*'))


if __name__ == '__main__':
    if not __debug__:
        sys.exit('run without -O')
    test_ranges()
    with tempfile.TemporaryDirectory(prefix='AuroraPeers.') as folder:
        test_cli(Path(folder))
    print('strict peers: PASS complete=5 missing=rejected changed=rejected client=guarded noOp=rejected')
