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


def words(folder, layer, build, native, current):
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
    return result


def review(root, report):
    check(type(report['schema']) is int and report['schema'] == 1 and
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
    data = {key: [] for key in layers}
    outputs = []
    for name in ('Plain', 'Only'):
        folder = root/name
        check(folder.is_dir() and not folder.is_symlink(), 'invalid build directory')
        build = report['builds'][name]
        check(('executable' in build) == (runtime == 'matched'), 'inconsistent runtime')
        for key in layers:
            check(('file_offset' in build[key]) == current, 'inconsistent range metadata')
            data[key].append(words(folder, key, build, native, current))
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
    return dict(symbol=symbol, runtime=runtime, layers=results,
                verification='file-offset' if current else 'legacy-sequence')


def main():
    parser = argparse.ArgumentParser(prog='./Aurora.command --review')
    parser.add_argument('directory', type=Path)
    root = parser.parse_args().directory
    try:
        check(root.is_dir() and not root.is_symlink(), 'expected an audit directory')
        report = json.loads(read(root/'summary.json'))
        result = review(root, report)
        if result['verification'] == 'file-offset' or 'instruction_review' in report:
            check(result == report['instruction_review'], 'saved review differs')
    except (KeyError, TypeError, ValueError, OSError, RecursionError) as exc:
        parser.error('invalid or incomplete audit: ' + str(exc))
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
