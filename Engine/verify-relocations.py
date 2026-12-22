#!/usr/bin/env python3
"""Offline regression for --review --relocations on a local linked --audit fixture."""
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from instruction_review import correlate_sites, same_fixup_field
from mach_object import _layout, text_relocations


def fields():
    for kind, word, field in (
            ('BRANCH26', 0x94000000, 0x03ffffff), ('PAGE21', 0x90000003, 0x60ffffe0),
            ('PAGEOFF12', 0x91000042, 0x003ffc00), ('GOT_LOAD_PAGE21', 0x90000003, 0x60ffffe0),
            ('GOT_LOAD_PAGEOFF12', 0xf9400042, 0x003ffc00)):
        for bit in range(32):
            assert same_fixup_field(kind, word, word, word ^ (1 << bit)) == bool(field & (1 << bit))
        assert not same_fixup_field(kind, 0, word, word)
    ref = ('BRANCH26', '_foo', 0)
    code = struct.pack('<I', 0x94000000)
    def record(addr, body):
        return {'peer': (addr, body)}, {}
    def test(rhs=ref, obj=code, linked=struct.pack('<I', 0x94000002)):
        snapshots = dict(archive=[record(0, code), record(4, obj)],
                         executable=[record(40, code), record(44, linked)])
        return correlate_sites('target', snapshots, [{0: ref}, {4: rhs}])
    assert test()['covered_peers'] == 1
    for r in [test(None), test(('BRANCH26', '_bar', 0)), test(('BRANCH26', '_foo', 1)),
              test(('PAGE21', '_foo', 0)), test(obj=bytes(4)), test(linked=bytes(8)),
              test(linked=struct.pack('<I', 0x14000002))]:
        assert r['covered_peers'] == 0 and len(r['unresolved']) == 1
    print('relocations: fields=160 mismatches=7 PASS')


def check_table(folder, info):
    obj = (folder/'from-archive.o').read_bytes()
    (_, _, code, _), _, (pos, n) = _layout(obj, 'macosx')
    records = text_relocations(obj, info)
    assert n > 1 and records
    offset, = struct.unpack_from('<I', obj, pos)
    for at, value in [(pos, len(code)), (pos, 1), (pos+4, 0x2dffffff),
                      (pos+4, 0xad000000), (pos+8, offset), (pos+8*n-4, 0xa4000000)]:
        damaged = bytearray(obj)
        struct.pack_into('<I', damaged, at, value)
        try:
            text_relocations(damaged, info)
        except ValueError:
            continue
        raise AssertionError('malformed relocation accepted')
    return records


def fixture(root):
    def hashes():
        return {p: hashlib.sha256(p.read_bytes()).digest() for p in root.rglob('*') if p.is_file()}
    original = hashes()
    report = json.loads((root/'summary.json').read_text())
    assert report['demo'] and report['schema'] == 2 and report['runtime'] == 'matched'
    cmd = [HERE.parent/'Aurora.command', '--review', root]
    normal = json.loads(subprocess.check_output(cmd))
    extra = json.loads(subprocess.check_output([*cmd, '--relocations', '--scope']))
    result = extra.pop('relocations')
    assert normal == extra == report['instruction_review']
    scope = normal['scope']['layers']['executable']
    changed = set(scope['other_changes']) | {x['symbol'] for x in scope['displacement_only']}
    assert result['changed_peers'] == len(changed) == scope['compared']-scope['unchanged']
    assert {x['symbol'] for x in result['covered']+result['unresolved']} == changed
    assert result['covered_peers'] == len(result['covered']) > 0
    for label in ('Plain', 'Only'):
        table = check_table(root/label, report['builds'][label]['archive'])
        for entry in result['covered']:
            assert entry['sites']
            for site in entry['sites']:
                assert table[site[label.lower()+'_object']] == (
                    site['kind'], site['reference'], site['addend'])
    assert hashes() == original
    print('relocations: malformed=12 readOnly=ok covered=%d/%d PASS' %
          (result['covered_peers'], len(changed)))


if __name__ == '__main__':
    if len(sys.argv) != 2 or not __debug__:
        sys.exit('usage: python3 Engine/verify-relocations.py DEFAULT_LINKED_AUDIT')
    fields()
    fixture(Path(sys.argv[1]).resolve())
