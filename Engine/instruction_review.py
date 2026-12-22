#!/usr/bin/env python3
"""Read-only comparison of ARM64 instruction words in Aurora audit folders."""
import argparse
import hashlib
import json
from pathlib import Path
import re

TARGET = 'arm64-apple-macosx13.0'
LAYERS = {'archive': ('archive', 'from-archive.o'), 'executable': ('linked', 'Client')}
# 32-bit encodings with Rd/Rn/Rm zero; bit 31 selects the 64-bit form.
# Keep the shift, extension, flags and (for MUL) accumulator bits fixed.
COMMUTATIVE = {0x0b000000, 0x1b007c00, 0x4a000000, 0x0a000000, 0x2a000000}


def source_swap(a, b):
    dst, lhs, rhs = a & 31, (a >> 5) & 31, (a >> 16) & 31
    if 31 in (dst, lhs, rhs) or lhs == rhs:
        return False
    fixed = a & ~0x001f03ff
    return ((fixed & 0x7fffffff) in COMMUTATIVE and
            b == (fixed | dst | (rhs << 5) | (lhs << 16)))


def compare(before, after):
    if len(before) != len(after):
        # An insertion shifts following offsets. Do not count false mismatches.
        return dict(classification='resized', changed_offsets=None)
    offsets = [4*i for i, (a, b) in enumerate(zip(before, after)) if a != b]
    category = 'identical'
    if offsets:
        category = ('source-swap' if all(source_swap(before[i//4], after[i//4])
                                         for i in offsets) else 'other')
    return dict(classification=category, changed_offsets=offsets)


def check(ok, message):
    if not ok:
        raise ValueError(message)


def read(path):
    check(not path.is_symlink() and path.is_file(), 'expected regular file: ' + str(path))
    return path.read_bytes()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def definitions(path):
    return parse_definitions(read(path))


def parse_definitions(data):
    # LLVM prints both quoted Swift names and \01-prefixed Apple method labels.
    text = data.decode()
    result = {}
    for m in re.finditer(r'^define [^\n]*?@("[^"]+"|[^ (]+)\([^\n]*\n.*?^\}', text, re.M | re.S):
        name = m[1].strip('"')
        if name.startswith(r'\01'):
            name = name[3:]
        check(name not in result, 'ambiguous symbol: ' + name)
        result[name] = m[0]
    check(len(result) == len(re.findall(r'^define ', text, re.M)), 'incomplete IR symbol table')
    return result


def archive_object(data, expected):
    members = archive_members(data)
    check(list(members) == [expected], 'unexpected or duplicate archive member')
    return members[expected]


def archive_members(data):
    """Read the writer's BSD ar format in order. Never extract paths from it."""
    check(data.startswith(b'!<arch>\n'), 'invalid static archive')
    pos, members = 8, {}
    index = False
    while pos < len(data):
        header = data[pos:pos+60]
        check(len(header) == 60 and header[58:] == b'\x60\n' and header[48:58].strip().isdigit(),
              'malformed archive header')
        size = int(header[48:58])
        pos += 60
        end = pos + size
        check(end <= len(data), 'truncated archive')
        name = header[:16].rstrip()
        if name.startswith(b'#1/'):
            check(name[3:].isdigit(), 'invalid extended archive name')
            n = int(name[3:])
            check(0 < n <= size, 'bad archive name length')
            name = data[pos:pos+n].rstrip(b'\0')
            pos += n
        else:
            name = name.removesuffix(b'/')
        if name in (b'__.SYMDEF', b'__.SYMDEF SORTED', b'__.SYMDEF_64', b'__.SYMDEF_64 SORTED'):
            check(not index and not members, 'unexpected archive index')
            index = True
        else:
            check(name and name not in members and pos < end, 'unexpected or duplicate archive member')
            members[name] = data[pos:end]
        if size % 2:
            check(data[end:end+1] == b'\n', 'bad archive padding')
        pos = end + size % 2
    check(members, 'missing archive object')
    return members


def signature_evidence(root, report):
    """Verify a saved label against fixed local inventories, never source paths."""
    label = report.get('signature')
    build = root/'Build'
    late, early = build/'Functions.txt', build/'BeforeInline.txt'
    current = 'signature_schema' in report
    if label is None:
        check(not current and not any(p.exists() or p.is_symlink() for p in (late, early)),
              'missing signature for saved inventory')
        return None
    check(build.is_dir() and not build.is_symlink(), 'invalid signature directory')
    check(isinstance(label, str) and label and label.isprintable(), 'invalid signature')
    if current:
        check(report['schema'] == 2 and type(report['signature_schema']) is int and
              report['signature_schema'] == 1, 'unsupported signature format')
    files = [late]
    # Swift reports before 0.35.4 have no early inventory. Clang checks
    # its early identity during compilation but saves only the final list.
    if early.exists() or early.is_symlink() or (current and report['module'] is not None):
        check(report['module'] is not None, 'unexpected early signature inventory')
        files.append(early)
    digests = {}
    for path in files:
        data = read(path)
        matches, names = [], []
        for line in data.decode().splitlines():
            row = line.split('\t')
            tags = [item for item in row[1:] if item.startswith('signature=')]
            check(row[0] and len(row) >= 2 and (not tags or tags == [row[-1]]),
                  'invalid signature inventory: ' + path.name)
            names.append(row[0])
            if tags == ['signature=' + label]:
                matches.append(row[0])
        check(matches == [report['symbol']] and names.count(report['symbol']) == 1,
              'signature does not uniquely identify selected symbol: ' + path.name)
        digests[path.name] = sha(data)
    if current:
        return dict(text=label, files_sha256=digests)
    return None  # Preserve the exact saved review shape of legacy audits.


def verify_inputs(root, report):
    build = root/'Build'
    check(build.is_dir() and not build.is_symlink(), 'invalid IR directory')
    check(sha(read(build/'Scene.ll')) == report['input_sha256'], 'source IR digest mismatch')
    if report['runtime'] == 'matched':
        check(sha(read(build/'Client.o')) == report['client_object_sha256'], 'client object mismatch')
    target = report['symbol']
    before, after = (definitions(build/name) for name in ('Normal.ll', 'Result.ll'))
    check(before.keys() == after.keys() and len(before) == report['defined'] and
          [n for n in before if before[n] != after[n]] == [target], 'unexpected IR scope')
    check(report['ir_sha256'] == {'Plain': sha(before[target].encode()),
                                  'Only': sha(after[target].encode())}, 'target IR mismatch')
    if report['schema'] == 2:
        check(report['ir_files'] == {n: sha(read(build/n)) for n in ('Normal.ll', 'Result.ll')},
              'IR file digest mismatch')
    base = report['module']
    check(base is None or (isinstance(base, str) and re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*', base)),
          'invalid module name')
    base = base or 'Module'
    for kind in ('Plain', 'Only'):
        folder = root/kind
        info = report['builds'][kind]
        data = read(folder/('lib'+base+'.a'))
        check(len(data) == info['archive_bytes'], 'archive length mismatch')
        if report['schema'] == 2:
            check(sha(data) == info['archive_sha256'], 'archive digest mismatch')
        obj = read(folder/(base+'.o'))
        check(sha(obj) == info['member_sha256'] and
              obj == archive_object(data, (base+'.o').encode()), 'archived object mismatch')
    x, y = (report['builds'][k]['member_sha256'] for k in ('Plain', 'Only'))
    check(report['member_equal'] is (x == y), 'inconsistent member comparison')
    # v1 demo reports recorded only PreviewCurve peers, not the whole Swift module.
    limited = report['schema'] == 1 and report['demo']
    return {n if n.startswith(('+[', '-[')) else '_'+n for n in before
            if not limited or n.startswith('$s11AuroraScene12PreviewCurve')}


def peer_ranges(entries, image, info, peers):
    """Recompute all recorded peer hashes from the verified image, not from mnemonics."""
    lo, hi = info['text_start'], info['text_end']
    base = info['file_offset'] - (info['symbol_start'] - lo)
    check(0 <= base and base + hi-lo <= len(image), 'invalid text file range')
    starts, names = {}, {}
    for addr, name in entries:
        start = int(addr, 16)
        if not lo <= start < hi:
            continue
        # A branch to a shared address does not prove which alias was used.
        names[start] = name if start not in names else None
        if name in peers:
            check(name not in starts, 'ambiguous peer symbol')
            starts[name] = start
    bounds = sorted(names) + [hi]
    ends = dict(zip(bounds, bounds[1:]))
    records = {}
    for name, start in starts.items():
        end = ends[start]
        check(start % 4 == end % 4 == 0, 'unaligned peer range')
        records[name] = (start, image[base+start-lo:base+end-lo])
    check({n: sha(code) for n, (_, code) in records.items()} == info['nearby'],
          'neighbor set or bytes differ')
    return records, {addr: name for addr, name in names.items() if name in records}


def displacement_sites(left, right, old_names, new_names):
    """Only changed B/BL words with the same uniquely named text entry qualify."""
    start, a = left
    new_start, b = right
    if len(a) != len(b):
        return []
    sites = []
    for i in range(0, len(a), 4):
        x, y = (int.from_bytes(code[i:i+4], 'little') for code in (a, b))
        if x == y:
            continue
        op = x >> 26
        if op not in (0b000101, 0b100101) or y >> 26 != op:
            return []
        old_delta, new_delta = (4 * (((v & 0x3ffffff) ^ 0x2000000) - 0x2000000)
                                for v in (x, y))
        old_target, new_target = start+i+old_delta, new_start+i+new_delta
        name = old_names.get(old_target)
        if not name or new_names.get(new_target) != name:
            return []
        sites.append(dict(offset=i, opcode='bl' if op == 0b100101 else 'b', destination=name,
                          plain_pc=start+i, only_pc=new_start+i,
                          plain_delta=old_delta, only_delta=new_delta))
    return sites


def peer_review(layer, native, snapshots, peers, report):
    (a, old_names), (b, new_names) = snapshots
    other = sorted((a.keys() & b.keys()) - {native})
    unchanged, relative, different = [], [], []
    for name in other:
        if a[name][1] == b[name][1]:
            unchanged.append(name)
            continue
        sites = (displacement_sites(a[name], b[name], old_names, new_names)
                 if layer == 'executable' else [])
        if sites:
            relative.append(dict(symbol=name, sites=sites))
        else:
            different.append(name)
    matches = [name for name in other if a[native][1] == b[name][1]]
    check(report['comparison'][layer]['comparable_neighbors'] == len(other)
          and report[layer+'_unchanged'] == unchanged and report[layer+'_other_matches'] == matches,
          'inconsistent neighbor comparison')
    return dict(compared=len(other), unchanged=len(unchanged), displacement_only=relative,
                other_changes=different, missing_plain=sorted(peers-a.keys()),
                missing_only=sorted(peers-b.keys()))

def words(folder, layer, build, native, current, peers):
    prefix, filename = LAYERS[layer]
    info = build[layer]
    start, end = info['symbol_start'], info['symbol_end']
    check(all(type(info[k]) is int for k in ('text_start', 'text_end', 'symbol_start',
                                             'symbol_end', 'instructions', 'bytes')) and
          0 <= info['text_start'] <= start < end <= info['text_end'] and
          start % 4 == 0 and end-start == info['bytes'] == 4*info['instructions'],
          'invalid __text bounds')
    table = read(folder/(prefix+'.symbols.txt'))
    listing = read(folder/(prefix+'.target.asm'))
    if current:
        check(sha(table) == info['symbols_sha256'] and sha(listing) == info['assembly_sha256'],
              'symbol table or assembly digest mismatch')
    symbols = table.decode()
    entries = re.findall(r'(?m)^([a-f0-9]+) [Tt] (.+)$', symbols)
    check([int(addr, 16) for addr, name in entries if name == native] == [start],
          'wrong symbol address')
    stop = min((int(addr, 16) for addr, _ in entries if start < int(addr, 16) < info['text_end']),
               default=info['text_end'])
    check(stop == end, 'wrong symbol end')
    lines = listing.decode().splitlines()
    check(len(lines) == info['instructions'], 'wrong instruction count')
    result = []
    for i, line in enumerate(lines):
        # Ignore the printed mnemonic, which is not covered by the code digest.
        match = re.fullmatch(r'([0-9a-f]{16}): ([0-9a-f]{8})  \S.*', line)
        check(match and int(match[1], 16) == start + 4*i, 'invalid instruction address')
        result.append(int(match[2], 16))
    code = b''.join(n.to_bytes(4, 'little') for n in result)
    check(sha(code) == info['sha256'], 'instruction digest mismatch')
    image = read(folder/filename)
    if layer == 'archive':
        check(sha(image) == build['member_sha256'], 'member digest mismatch')
    else:
        check(len(image) == build['executable_bytes'], 'executable size mismatch')
    if current:
        offset = info['file_offset']
        check(type(offset) is int and offset >= 0 and
              image[offset:offset+len(code)] == code and sha(image) == info['image_sha256'],
              'image or target range mismatch')
    else:
        check(code in image, 'instruction sequence missing in legacy image')
    snapshot = peer_ranges(entries, image, info, peers) if peers is not None else None
    return result, snapshot


def relocation_review(root, report, native, snapshots):
    """Correlate offsets only. Neither resolve linked destinations nor change scope."""
    import sys
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        from mach_object import text_relocations
    finally:
        sys.path.pop(0)

    tables = []
    for label in ('Plain', 'Only'):
        build = report['builds'][label]
        obj = read(root/label/'from-archive.o')
        check(sha(obj) == build['member_sha256'], 'relocation object mismatch')
        tables.append(text_relocations(obj, build['archive']))
    return correlate_sites(native, snapshots, tables)


def same_fixup_field(kind, obj, plain, only):
    """Require all bits outside the relocation field to match the archived word."""
    if kind == 'BRANCH26' and obj & 0x7c000000 == 0x14000000:  # B or BL
        mask = 0x03ffffff
    elif kind in ('PAGE21', 'GOT_LOAD_PAGE21') and obj & 0x9f000000 == 0x90000000:
        mask = 0x60ffffe0  # ADRP: immlo and immhi
    elif kind in ('PAGEOFF12', 'GOT_LOAD_PAGEOFF12') and (
            obj & 0xffc00000 == 0x91000000 or obj & 0x3b000000 == 0x39000000):
        mask = 0x003ffc00  # ADD Xd, Xn, #imm12 or unsigned-offset load/store
    else:
        return False
    return not (((plain ^ obj) | (only ^ obj)) & ~mask)


def correlate_sites(native, snapshots, tables):
    (a, _), (b, _) = snapshots['archive']
    (x, _), (y, _) = snapshots['executable']
    covered, unresolved = [], []
    for name in sorted((x.keys() & y.keys()) - {native}):
        left, right = x[name][1], y[name][1]
        if left == right:
            continue
        if name not in a or name not in b or a[name][1] != b[name][1]:
            unresolved.append(dict(symbol=name, reason='missing or different object code'))
            continue
        if len(left) != len(right) or len(left) != len(a[name][1]):
            unresolved.append(dict(symbol=name, reason='different symbol lengths'))
            continue
        sites, unmatched = [], []
        for offset in range(0, len(left), 4):
            if left[offset:offset+4] == right[offset:offset+4]:
                continue
            old, new = a[name][0]+offset, b[name][0]+offset
            rec = tables[0].get(old)
            words = (int.from_bytes(code[offset:offset+4], 'little')
                     for code in (a[name][1], left, right))
            if not rec or rec != tables[1].get(new) or not same_fixup_field(rec[0], *words):
                unmatched.append(offset)
                continue
            sites.append(dict(offset=offset, kind=rec[0], reference=rec[1], addend=rec[2],
                              plain_object=old, only_object=new,
                              plain_pc=x[name][0]+offset, only_pc=y[name][0]+offset))
        if unmatched:
            unresolved.append(dict(symbol=name, reason='unmatched relocation or instruction field',
                                   offsets=unmatched, matched_sites=sites))
        else:
            covered.append(dict(symbol=name, sites=sites))
    return dict(changed_peers=len(covered)+len(unresolved), covered_peers=len(covered),
                covered=covered, unresolved=unresolved)


def load_text_ranges():
    import sys
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        from mach_object import text_ranges
    finally:
        sys.path.pop(0)
    return text_ranges


def require_same_peers(target, before, after):
    check(target in before and before.keys() == after.keys(), 'incomplete archive peer set')
    changed = sorted(n for n in before if n != target and before[n] != after[n])
    check(not changed, 'neighbor bytes changed: ' + ', '.join(changed))
    return dict(layer='archive', verified=len(before)-1)


def strict_archive_peers(root, report):
    """Independently read the Mach-O symbols, not just the saved nm listings."""
    text_ranges = load_text_ranges()
    check(report['schema'] == 2, 'strict peers require a version 2 audit')
    names = definitions(root/'Build'/'Normal.ll')
    base = report['module'] or 'Module'
    check(re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*', base), 'invalid module name')
    snapshots = []
    for kind in ('Plain', 'Only'):
        info = report['builds'][kind]
        raw = read(root/kind/('lib'+base+'.a'))
        check(sha(raw) == info['archive_sha256'], 'archive digest mismatch')
        obj = archive_object(raw, (base+'.o').encode())
        check(sha(obj) == info['member_sha256'], 'member digest mismatch')
        try:
            ranges = text_ranges(obj, 'macosx', names)
        except ValueError as exc:
            raise ValueError(f'incomplete archive peer coverage ({kind}): {exc}') from exc
        hashes = {(n if n.startswith(('+[', '-[')) else '_'+n): sha(code)
                  for n, code in ranges.items()}
        check(len(ranges) == len(hashes) == len(names) and hashes == info['archive']['nearby'],
              'incomplete archive peer coverage or symbol table mismatch: ' + kind)
        snapshots.append(ranges)
    return require_same_peers(report['symbol'], *snapshots)

def review(root, report, scope=False, relocations=False):
    check(type(report['schema']) is int and report['schema'] in (1, 2) and
          report['target'] == TARGET, 'unsupported audit format')
    symbol = report['symbol']
    check(isinstance(symbol, str) and symbol and symbol.isprintable() and
          report['changed'] == [symbol], 'expected one selected function')
    native = symbol if symbol.startswith(('+[', '-[')) else '_' + symbol
    runtime = report['runtime']
    check(runtime in ('matched', 'not-run'), 'unknown runtime result')
    layers = list(LAYERS) if runtime == 'matched' else ['archive']
    check(set(report['comparison']) == set(layers) and set(report['builds']) == {'Plain', 'Only'},
          'incomplete report')
    current = 'file_offset' in report['builds']['Plain']['archive']
    if relocations:
        check(report['schema'] == 2 and runtime == 'matched',
              'relocations require a linked version 2 audit')
    scope = scope or report['schema'] == 2
    check(not scope or current, 'scope requires a file-offset audit')
    for name in ('Plain', 'Only'):
        folder = root/name
        check(folder.is_dir() and not folder.is_symlink(), 'invalid build directory')
    peers = verify_inputs(root, report) if scope else None
    evidence = signature_evidence(root, report)
    snapshots = {key: [] for key in layers}
    data = {key: [] for key in layers}
    outputs = []
    for name in ('Plain', 'Only'):
        folder = root/name
        build = report['builds'][name]
        check(('executable' in build) == (runtime == 'matched'), 'inconsistent runtime')
        for key in layers:
            check(('file_offset' in build[key]) == current, 'inconsistent range metadata')
            target, snapshot = words(folder, key, build, native, current, peers)
            data[key].append(target)
            snapshots[key].append(snapshot)
        if runtime == 'matched':
            output = read(folder/'stdout.bin')
            check(sha(output) == build['stdout_sha256'], 'stdout digest mismatch')
            outputs.append(output)
    check(not outputs or outputs[0] == outputs[1], 'stdout mismatch')
    results = {}
    for key, (a, b) in data.items():
        summary = report['comparison'][key]
        check(summary['target_equal'] is (a == b) and
              summary['instruction_delta'] == len(b)-len(a), 'inconsistent comparison')
        results[key] = compare(a, b)
    result = dict(symbol=symbol, runtime=runtime, layers=results,
                  verification='file-offset' if current else 'legacy-sequence')
    if evidence is not None:
        result['signature'] = evidence
    if scope:
        check(native in peers, 'selected symbol outside audit scope')
        result['scope'] = dict(definitions=report['defined'], tracked=len(peers),
                               archives='full-digest' if report['schema'] == 2 else 'member-only',
                               layers={k: peer_review(k, native, snapshots[k], peers, report)
                                       for k in layers})
    if 'strict_peers' in report:
        check(report['strict_peers'] is True, 'invalid strict peer policy')
        result['peer_check'] = strict_archive_peers(root, report)
    if relocations:
        result['relocations'] = relocation_review(root, report, native, snapshots)
    return result


def library_identity(report, data):
    """Match the exact overload across every unit at both compiler stages."""
    check(sha(data) == report['signature_inventory_sha256'], 'signature inventory digest mismatch')
    inventory = json.loads(data)
    members = report['members']
    check(isinstance(inventory, list) and len(inventory) == len(members),
          'incomplete library signature inventory')
    label = report['selection']['value']
    expected = [(report['selected'], report['target'])]
    counts = {}
    for stage in ('early', 'optimized'):
        matches = []
        count = 0
        for unit, member in zip(inventory, members):
            check(isinstance(unit, dict) and unit['member'] == member['member']
                  and unit['plain_sha256'] == member['plain_sha256'],
                  'signature inventory member mismatch')
            rows = unit[stage]
            check(isinstance(rows, list), 'missing library signature list')
            names = set()
            for row in rows:
                check(isinstance(row, list) and len(row) == 2 and
                      all(isinstance(x, str) and x and x.isprintable() for x in row)
                      and row[0] not in names, 'invalid library signature row')
                names.add(row[0])
                if row[1] == label:
                    matches.append((unit['member'], row[0]))
            count += len(rows)
        check(matches == expected, 'library signature mismatch: ' + stage)
        counts[stage] = count
    return dict(status='verified', text=label, members=len(members), labels=counts)


def library_selection(root, report, strict):
    spec = report.get('selection', {})
    check(isinstance(spec, dict), 'invalid library selector')
    if 'selection' in report:
        check(spec['from_markers'] is True and spec['mode'] in ('only', 'signature')
              and isinstance(spec['value'], str) and spec['value'] and spec['value'].isprintable()
              and (spec['mode'] != 'only' or spec['value'] == report['target']),
              'inconsistent selector')
    path = root/'Signatures.json'
    if report.get('library_schema') == 2:
        check(spec.get('mode') == 'signature', 'unsupported library format')
        return library_identity(report, read(path))
    check('signature_inventory_sha256' not in report and not path.is_symlink() and not path.exists(),
          'unexpected signature inventory')
    if spec.get('mode') == 'signature':
        check(not strict, 'legacy library lacks signature evidence; rebuild to verify scope')
        return dict(status='unverified-legacy', text=spec['value'])
    return None


def review_library(root, report, strict):
    """Validate the archived bytes, not paths, commands or disassembly from the report."""
    text_ranges = load_text_ranges()

    current = 'library_schema' in report or 'selected_ir_sha256' in report
    if current:
        check(type(report['library_schema']) is int and report['library_schema'] in (1, 2),
              'unsupported library format')
    sdk = report['sdk']
    triples = {'macosx': TARGET, 'iphoneos': 'arm64-apple-ios16.0',
               'iphonesimulator': 'arm64-apple-ios16.0-simulator'}
    check(sdk in triples and report['triple'] == triples[sdk], 'unsupported library target')
    target, chosen, members = report['target'], report['selected'], report['members']
    check(isinstance(target, str) and target and target.isprintable(), 'invalid library symbol')
    check(isinstance(members, list) and members, 'empty library')
    names = [f'unit{i:04}.o' for i in range(len(members))]
    check([m['member'] for m in members] == names and chosen in names, 'invalid member order')
    check(all(m['changed'] is (m['member'] == chosen) for m in members), 'wrong changed member')
    evidence = library_selection(root, report, strict)
    ir, snapshots = [], []
    for kind in ('Plain', 'Only'):
        folder = root/kind
        check(folder.is_dir() and not folder.is_symlink(), 'invalid library directory')
        raw = read(folder/'libAurora.a')
        check(sha(raw) == report['archive_sha256'][kind], 'archive digest mismatch')
        objects = archive_members(raw)
        check(list(objects) == [n.encode() for n in names], 'wrong archive contents or order')
        for entry in members:
            name = entry['member']
            check(sha(objects[name.encode()]) == entry[kind.lower()+'_sha256'],
                  'member digest mismatch: '+name)
            check((entry['plain_sha256'] != entry['only_sha256']) is entry['changed'],
                  'member comparison mismatch: '+name)
        data = read(folder/'Selected.ll')
        if current:
            check(sha(data) == report['selected_ir_sha256'][kind], 'selected IR digest mismatch')
        defs = parse_definitions(data)
        check(target in defs and type(report['selected_unit_definitions']) is int
              and len(defs) == report['selected_unit_definitions'], 'invalid selected IR definitions')
        ir.append(defs)
        snapshots.append(text_ranges(objects[chosen.encode()], sdk, defs))
    before, after = ir
    check(before.keys() == after.keys() and [n for n in before if before[n] != after[n]] == [target],
          'unexpected library IR scope')
    a, b = snapshots
    changed = sorted(n for n in a if n != target and a[n] != b[n])
    check(not strict or not changed, 'neighbor bytes changed: '+', '.join(changed))
    left, right = a[target], b[target]
    result = dict(symbol=target, sdk=sdk, selected=chosen, runtime='not-run',
                verification='archive-members', ir='full-digest' if current else 'definitions-only',
                target_equal=left == right, target_bytes={'Plain': len(left), 'Only': len(right)},
                scope=dict(definitions=len(a), unchanged_members=len(names)-1,
                           unchanged_neighbors=len(a)-1-len(changed), other_changes=changed))
    if evidence is not None:
        result['signature'] = evidence
    return result


def main():
    parser = argparse.ArgumentParser(prog='./Aurora.command --review')
    parser.add_argument('directory', type=Path)
    parser.add_argument('--strict-peers', action='store_true',
                        help='require complete, byte-identical non-target archive definitions')
    parser.add_argument('--scope', action='store_true',
                        help='check legacy audit scope; libraries require unchanged neighbors and evidence for signature selectors')
    parser.add_argument('--relocations', action='store_true',
                        help='check linked peer differences against both arm64 object relocation tables')
    args = parser.parse_args()
    root = args.directory
    try:
        check(root.is_dir() and not root.is_symlink(), 'expected an audit directory')
        report = json.loads(read(root/'summary.json'))
        check(isinstance(report, dict), 'expected a report object')
        if 'schema' not in report and 'members' in report:
            check(not args.relocations, 'relocations require a linked single-function audit')
            result = review_library(root, report, args.scope or args.strict_peers)
            if args.strict_peers:
                result['peer_check'] = dict(layer='archive', verified=result['scope']['unchanged_neighbors'])
        else:
            result = review(root, report, args.scope, args.relocations)
            saved = dict(result)
            saved.pop('relocations', None)
            if report['schema'] == 1:
                saved.pop('scope', None)
            if result['verification'] == 'file-offset' or 'instruction_review' in report:
                check(saved == report['instruction_review'], 'saved review differs')
            if args.strict_peers and 'peer_check' not in result:
                result['peer_check'] = strict_archive_peers(root, report)
    except (KeyError, TypeError, ValueError, OSError, RecursionError) as exc:
        parser.error('invalid or incomplete audit: ' + str(exc))
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
