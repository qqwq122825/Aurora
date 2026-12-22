"""Extract symbol ranges from Aurora's ARM64 Mach-O objects, without loading them."""
from struct import unpack_from


def require(ok, message):
    if not ok:
        raise ValueError(message)


def _layout(obj, sdk):
    """Validate the layout of a thin MH_OBJECT with one __text section."""
    require(len(obj) >= 32, 'truncated Mach-O header')
    magic, cpu, _, kind, count, size = unpack_from('<6I', obj)
    require((magic, cpu, kind) == (0xfeedfacf, 0x0100000c, 1), 'expected arm64 MH_OBJECT')
    pos, end = 32, 32 + size
    require(end <= len(obj) and count <= size // 8, 'invalid load command area')
    text = table = platform = None
    ordinal = 0
    for _ in range(count):
        require(pos + 8 <= end, 'truncated load command')
        cmd, length = unpack_from('<II', obj, pos)
        require(length >= 8 and length % 8 == 0 and pos + length <= end, 'bad load command')
        if cmd == 0x19:  # LC_SEGMENT_64
            require(length >= 72, 'short segment')
            sections, = unpack_from('<I', obj, pos + 64)
            require(length == 72 + 80 * sections, 'invalid section count')
            for i in range(sections):
                ordinal += 1
                section, segment, start, n, offset = unpack_from('<16s16sQQI', obj, pos+72+i*80)
                if (section.rstrip(b'\0'), segment.rstrip(b'\0')) != (b'__text', b'__TEXT'):
                    continue
                require(text is None and n and (start | n | offset) & 3 == 0 and
                        end <= offset <= len(obj)-n, 'invalid or duplicate text section')
                text = ordinal, start, obj[offset:offset+n], offset+n
                records = unpack_from('<II', obj, pos+72+i*80+56)
        elif cmd == 2:  # LC_SYMTAB
            require(table is None and length == 24, 'invalid or duplicate symbol table')
            table = unpack_from('<4I', obj, pos+8)
        elif cmd == 0x32:  # LC_BUILD_VERSION
            require(platform is None and length >= 24, 'invalid or duplicate build version')
            platform, = unpack_from('<I', obj, pos+8)
        pos += length
    require(pos == end and text and table, 'incomplete Mach-O object')
    require(platform == {'macosx': 1, 'iphoneos': 2, 'iphonesimulator': 7}[sdk],
            'wrong build platform')
    section, start, code, limit = text
    symbols, nsyms, strings, nbytes = table
    require(limit <= symbols <= symbols + 16*nsyms <= strings <= len(obj)-nbytes,
            'invalid symbol or string table bounds')
    return text, table, records


def text_relocations(obj, info):
    """Read arm64 __text fixups, keyed by object address, never by linked PC."""
    (_, start, code, limit), table, records = _layout(obj, 'macosx')
    syms, count, strings, size = table
    pos, n = records
    require((start, start+len(code), limit-len(code)) ==
            (info['text_start'], info['text_end'],
             info['file_offset'] - info['symbol_start'] + info['text_start']),
            'object text layout mismatch')
    require(not n or (limit <= pos <= syms - 8*n and pos % 4 == 0),
            'invalid text relocation bounds')
    # Apple's mach-o/arm64/reloc.h. Do not infer any coverage for other types.
    kinds = {2: 'BRANCH26', 3: 'PAGE21', 4: 'PAGEOFF12',
             5: 'GOT_LOAD_PAGE21', 6: 'GOT_LOAD_PAGEOFF12'}
    seen, result, pending = set(), {}, None
    for i in range(n):
        offset, bits = unpack_from('<II', obj, pos+8*i)
        index, mode, kind = bits & 0xffffff, (bits >> 24) & 15, bits >> 28
        require(offset < len(code) and offset % 4 == 0 and offset not in seen,
                'invalid or duplicate relocation offset')
        if kind == 10:  # ARM64_RELOC_ADDEND precedes the relocation it modifies.
            require(pending is None and mode == 4, 'invalid relocation addend')
            pending = (offset, (index ^ 0x800000) - 0x800000)
            continue
        seen.add(offset)
        if pending is not None:
            require(pending[0] == offset and kind in (2, 3, 4), 'unpaired relocation addend')
        if kind in kinds and mode & 8:
            require(mode == (13 if kind in (2, 3, 5) else 12) and index < count,
                    'invalid arm64 text relocation')
            at, = unpack_from('<I', obj, syms + 16*index)
            require(0 < at < size, 'invalid relocation name offset')
            end = obj.find(b'\0', strings+at, strings+size)
            require(end > strings+at, 'invalid relocation symbol name')
            name = obj[strings+at:end].decode()
            result[start+offset] = (kinds[kind], name, pending[1] if pending else 0)
        pending = None
    require(pending is None, 'orphan relocation addend')
    return result


def text_ranges(obj, sdk, names):
    """Require unambiguous emitted definitions for library comparisons."""
    (section, start, code, _), (symbols, nsyms, strings, nbytes), _ = _layout(obj, sdk)
    # A symbol address is not a file offset. Keep only symbols from this section.
    starts = {}
    labels = {n if n.startswith(('+[', '-[')) else '_' + n: n for n in names}
    for i in range(nsyms):
        index, kind, number, _, address = unpack_from('<IBBHQ', obj, symbols+i*16)
        if kind & 0xe0 or kind & 0x0e != 0x0e or number != section:
            continue
        require(0 < index < nbytes, 'invalid text symbol name')
        stop = obj.find(b'\0', strings+index, strings+nbytes)
        require(stop > strings+index, 'unterminated text symbol')
        label = obj[strings+index:stop].decode()
        # LLVM emits a local temporary for the section itself, not a function.
        if label == 'ltmp0' and address == start and kind & 1 == 0:
            continue
        require(label in labels and label not in starts, 'untracked or duplicate text symbol: '+label)
        require(start <= address < start+len(code) and address % 4 == 0, 'invalid symbol address')
        starts[label] = address - start
    require(starts.keys() == labels.keys() and len(set(starts.values())) == len(labels)
            and 0 in starts.values(), 'missing or aliased text definitions')
    ordered = sorted(starts, key=starts.get)
    limits = [starts[k] for k in ordered[1:]] + [len(code)]
    return {labels[k]: code[starts[k]:stop] for k, stop in zip(ordered, limits)}
