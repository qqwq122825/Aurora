#!/usr/bin/env python3
"""Normalize explicitly reserved Objective-C directives in a temporary VFS overlay."""
from collections import Counter
import json
import mmap
import os
from pathlib import Path
import re
import subprocess
import sys

STEPS = {'sub', 'split', 'fla', 'fw'}
QUERY_ONLY = {'bcf', 'fco', 'indibr', 'strenc'}
ALL = STEPS | QUERY_ONLY
EXCLUSIONS = {'no' + step for step in ALL}


def require(condition, message):
    if not condition:
        raise SystemExit('error: Aurora legacy methods: ' + message)


def traverse(root):
    todo = [(root, ())]
    while todo:
        node, parents = todo.pop()
        yield node, parents
        for child in reversed(node.get('inner', [])):
            todo.append((child, parents + (node,)))


def syntax_nodes(file):
    # Clang's SDK headers may account for hundreds of MiB. Index the pretty
    # printed translation unit by top-level object, not by source text. Parse
    # every subtree containing a possible marker reference with json.loads.
    # Only Clang-generated JSON is accepted; fail on layout changes.
    require(file.tell() > 0, 'empty Clang syntax tree')
    with mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
        first = data.find(b'\n    {\n')
        require(0 < first < 65536, 'unexpected Clang syntax tree layout')
        header = json.loads(data[:first] + b']}')
        require(header.get('kind') == 'TranslationUnitDecl' and header.get('inner') == [],
                'expected a translation unit')
        start = first
        while True:
            end = data.find(b'\n    }', start)
            require(end >= 0, 'incomplete Clang declaration')
            end += len(b'\n    }')
            if data.find(b'hikari_', start, end) >= 0:
                require(end - start <= 128 * 1024**2, 'one marker declaration exceeds 128 MiB')
                header['inner'] = [json.loads(data[start:end])]
                yield from traverse(header)
                header['inner'] = []
            if data[end:end+1] != b',':
                require(len(data) - end < 32 and data[end:].strip() == b']\n}',
                        'unexpected Clang syntax tree trailer')
                break
            start = end + 1
            require(data[start:start+7] == b'\n    {\n', 'unexpected declaration delimiter')


# Clang locates the CallExpr. Inside those bounds accept only the two
# literal punctuation tokens and C whitespace/comments, never directives,
# line splicing, macro arguments or ignored preprocessor branches.
TRIVIA = re.compile(rb'[ \t\v\f\r\n]+|//[^\r\n]*|/\*.*?\*/', re.S)


def skip_trivia(raw, pos):
    while True:
        token = TRIVIA.match(raw, pos)
        if not token:
            return pos
        pos = token.end()


def span(call, source, text, name):
    rg = call['range']
    for p in [rg['begin'], rg['end']]:
        require('offset' in p and 'includedFrom' not in p and
                'spellingLoc' not in p and 'expansionLoc' not in p and
                ('file' not in p or os.path.samefile(p['file'], source)),
                name + ': calls must be spelled directly in the main source file')
    lo = rg['begin']['offset']
    hi = rg['end']['offset'] + rg['end']['tokLen']
    raw = text[lo:hi]
    start = len(name)
    opening = skip_trivia(raw, start)
    require(0 <= lo < hi <= len(text) and raw.startswith(name.encode()) and
            not re.search(rb'(?:\\|\?\?/)[ \t\v\f]*[\r\n]', raw) and
            raw[opening:opening+1] == b'(' and raw.endswith(b')') and
            skip_trivia(raw, opening + 1) == len(raw) - 1,
            name + ': expected a literal empty marker call')
    # Preserve comments and physical line endings (including CRLF). Keep
    # the two trivia runs separate so adjacent comments cannot merge.
    trivia = raw[start:opening] + b' ' + raw[opening+1:-1] + b' '
    return lo, hi, trivia


def normalize(source, text, nodes, reserved, plain):
    decls = {}
    edits = []
    counts = Counter()
    for node, parents in nodes:
        kind = node.get('kind')
        name = node.get('name')
        if kind == 'FunctionDecl' and name in reserved:
            # Definitions, aliases, overloads, attributes, and namespaces are
            # not declarations of the reserved legacy ABI. Never remove them.
            # Old .m files can declare an unspecified parameter list. Accept
            # that spelling only for explicitly reserved names. Every use
            # must still be a literal zero-argument statement below.
            expected = {'void ()'} if source.suffix == '.mm' else {'void (void)', 'void ()'}
            require(node.get('storageClass') == 'extern' and
                    node['type']['qualType'] in expected and not node.get('inner') and
                    all(x['kind'] in ('TranslationUnitDecl', 'LinkageSpecDecl') for x in parents),
                    name + ': expected a global extern void declaration without attributes')
            decls[node['id']] = name
        if kind != 'DeclRefExpr':
            continue
        ref = node.get('referencedDecl', {})
        name = ref.get('name')
        if name not in reserved:
            continue
        require(ref.get('kind') == 'FunctionDecl' and decls.get(ref.get('id')) == name,
                name + ': ambiguous reference')
        # The call must itself be a statement in the method body. Do not
        # consume references in closures, conditionals, or ordinary functions.
        require([p['kind'] for p in parents[-4:]] ==
                ['ObjCMethodDecl', 'CompoundStmt', 'CallExpr', 'ImplicitCastExpr'] and
                parents[-1].get('castKind') == 'FunctionToPointerDecay' and
                len(parents[-2]['inner']) == 1,
                name + ': expected a standalone direct call in an Objective-C method')
        lo, hi, trivia = span(parents[-2], source, text, name)
        step = reserved[name]
        replacement = '((void)0)' if plain else '((void)__builtin_annotation(0, "aurora:' + step + '"))'
        edits.append((lo, hi, replacement.encode() + trivia))
        counts[step] += 1
    chunks = []
    cursor = 0
    for lo, hi, replacement in sorted(edits):
        require(lo >= cursor, 'ambiguous source ranges')
        chunks.extend((text[cursor:lo], replacement))
        cursor = hi
    chunks.append(text[cursor:])
    return b''.join(chunks), counts


def main():
    source, work = map(Path, sys.argv[1:3])
    steps, mode, *compiler = sys.argv[3:]
    names = steps.split(',')
    require(source.suffix in ('.m', '.mm'), 'requires a .m or .mm input')
    # Inventory is allowed to describe an unsupported request, not execute
    # or erase it. In particular, plain builds must never discard these calls.
    require(len(set(names)) == len(names) and set(names) <= (ALL | EXCLUSIONS),
            'use distinct known method markers without the hikari_ prefix')
    unsupported = sorted(set(names) & QUERY_ONLY)
    require(not unsupported or mode in ('before-inline', 'explain'),
            'unsupported method markers: ' + ', '.join(unsupported) +
            '; available for inventory only (--before-inline or --explain)')
    reserved = {'hikari_' + s: s for s in names}
    text = source.read_bytes()
    with (work / 'syntax.json').open('w+b') as f:
        result = subprocess.run(compiler + ['-fsyntax-only', '-Xclang', '-ast-dump=json',
                                            str(source)], stdout=f)
        require(result.returncode == 0, 'Clang could not parse the original source')
        try:
            rewritten, counts = normalize(source, text, syntax_nodes(f), reserved, mode == 'plain')
        except (json.JSONDecodeError, UnicodeError, RecursionError) as exc:
            raise SystemExit('error: Aurora legacy methods: invalid Clang syntax tree: ' + str(exc))
    (work / 'syntax.json').unlink()
    if mode != 'library':
        missing = sorted(name for name, step in reserved.items() if not counts[step])
        require(not missing, 'no matching method call for ' + ', '.join(missing))
    require(source.read_bytes() == text, 'source changed during analysis')
    staged = work / ('methods' + source.suffix)
    staged.write_bytes(rewritten)
    # Preserve the original main filename, relative includes and __FILE__.
    vfs = {'version': 0, 'use-external-names': False, 'roots': [
        {'type': 'file', 'name': str(source), 'external-contents': str(staged)}]}
    (work / 'methods.json').write_text(json.dumps(vfs))
    if mode == 'library':
        # A shared declaration need not be used in every translation unit.
        print(json.dumps(counts, sort_keys=True))
    else:
        print('hikari-methods: calls=%d flags=%d mode=%s' % (sum(counts.values()), len(reserved), mode))


if __name__ == '__main__':
    main()
