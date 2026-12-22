#!/usr/bin/env python3
"""Build two static libraries with one selection across all listed Clang units."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
BIN = Path(os.environ.get('LLVM_ROOT', '/opt/homebrew/opt/llvm@21')) / 'bin'
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
from instruction_review import check, definitions, library_identity, sha

CXX = {'.cc', '.cpp', '.cxx', '.mm'}
OBJC = {'.m', '.mm'}
ARCH = platform.machine()
TARGETS = {'macosx': ARCH + '-apple-macosx13.0',
           'iphonesimulator': ARCH + '-apple-ios16.0-simulator',
           'iphoneos': 'arm64-apple-ios16.0'}


def run(*cmd, settings=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith('AURORA_')}
    env.update(settings or {})
    p = subprocess.run(cmd, capture_output=True, env=env)
    diagnostics = p.stderr.decode(errors='replace')
    if p.returncode:
        raise ValueError(diagnostics.strip() or 'failed: ' + str(cmd[0]))
    for line in diagnostics.splitlines():
        if not line.startswith(('Aurora inventory ', 'Aurora labels ')):
            print(line, file=sys.stderr)
    return p.stdout, diagnostics


def signature_lists(diag):
    """Require two complete, ordered records even for a peer with no labels."""
    lines = iter(line for line in diag.splitlines() if line.startswith('Aurora labels '))
    stages = {}
    for stage in ('early', 'optimized'):
        rows = []
        for line in lines:
            if line == f'Aurora labels {stage} count={len(rows)}':
                break
            match = re.fullmatch(r'Aurora labels ' + stage + r' ([\dA-Fa-f]+) ([\dA-Fa-f]+)', line)
            check(match, 'invalid library signature record')
            rows.append([bytes.fromhex(x).decode() for x in match.groups()])
        else:
            raise ValueError('missing library signature records; rebuild the plugin')
        stages[stage] = rows
    check(next(lines, None) is None, 'extra library signature records')
    return stages


def scan(src, ir, flags, plugin, args):
    legacy = args.hikari_methods
    cxx = src.suffix in CXX
    driver = BIN / ('clang++' if cxx else 'clang')
    options = ['-std=c++17' if cxx else '-std=c17', '-I', HERE]
    if args.objc_arc and src.suffix in OBJC:
        options.append('-fobjc-arc')
    counts = {}
    if legacy and src.suffix in OBJC:
        # Use the same language, target and ARC settings in both frontends.
        overlay = ir.with_suffix('.vfs')
        overlay.mkdir()
        raw, _ = run(sys.executable, '-I', HERE/'hikari-methods.py', src, overlay,
                     legacy, 'library', driver, *flags, *options)
        counts = json.loads(raw)
        check(isinstance(counts, dict) and set(counts) <= set(legacy.split(',')) and
              all(type(n) is int and n > 0 for n in counts.values()),
              'invalid method inventory: ' + str(src))
        options.extend(['-ivfsoverlay', overlay/'methods.json'])
    settings = {'AURORA_CLANG_ANNOTATIONS': '1', 'AURORA_SINGLE_MARKED': 'inventory'}
    if args.from_markers:
        settings['AURORA_FROM_MARKERS'] = '1'
        settings['AURORA_ONLY' if args.only else 'AURORA_SIGNATURE'] = args.selector
    if args.signature:
        settings['AURORA_LIBRARY_EVIDENCE'] = '1'
    _, diag = run(driver, *flags, *options, '-fpass-plugin=' + str(plugin),
                  '-S', '-emit-llvm', src, '-o', ir, settings=settings)
    # The plugin checks identity before and after optimization. Empty and
    # failed inventories are different; a stale plugin is not an empty unit.
    records = re.findall(r'^Aurora inventory (.*)$', diag, re.M)
    check(len(records) == 1, 'missing or ambiguous inventory: ' + str(src))
    labels = signature_lists(diag) if args.signature else None
    if records[0] == 'peer':
        return None, counts, labels
    match = re.fullmatch(r'target-hex=([A-Fa-f0-9]+)', records[0])
    check(match, 'invalid inventory: ' + str(src))
    name = bytes.fromhex(match[1]).decode('ascii')
    if name.startswith(('\x01+[', '\x01-[')):
        name = name[1:]
    check(name and name.isprintable(), 'unsupported symbol spelling')
    if args.only:
        check(name == args.selector, 'inventory returned a different symbol')
    return name, counts, labels


def build(args, tmp, dest):
    if os.environ.get('AURORA_PLUGIN'):
        plugin = Path(os.environ['AURORA_PLUGIN']).resolve()
    else:
        plugin = tmp / 'Aurora.bundle'
        run(HERE/'aurora', '--build', plugin)
    sdk = run('xcrun', '--sdk', args.sdk, '--show-sdk-path')[0].decode().strip()
    flags = ['-target', TARGETS[args.sdk], '-isysroot', sdk, '-O2']
    inputs = []
    targets = []
    per_file = []
    inventories = []
    totals = Counter()
    for i, src in enumerate(args.sources):
        ir = tmp / f'unit{i:04}.ll'
        name, counts, labels = scan(src, ir, flags, plugin, args)
        inventories.append(labels)
        per_file.append(counts)
        totals.update(counts)
        inputs.append(ir)
        if name:
            targets.append((i, name))
    if args.hikari_methods:
        missing = sorted(set(args.hikari_methods.split(',')) - set(totals))
        check(not missing, 'no matching method call across sources for ' + ', '.join(missing))
    criterion = 'matching' if args.from_markers else 'active'
    check(len(targets) == 1,
          f'expected one {criterion} definition across all sources, got {len(targets)}')
    chosen, name = targets[0]

    # Do not reopen a source, header or generated include after the inventory.
    # Both versions share the very same optimized frontend snapshot.
    plain, only = dest/'Plain', dest/'Only'
    plain.mkdir(parents=True)
    only.mkdir()
    original, result = plain/'Selected.ll', only/'Selected.ll'
    run(BIN/'opt', '-S', '-passes=verify', inputs[chosen], '-o', original)
    # Re-resolve the original selector in opt, not just the inventory's
    # candidate name. The IR diff below independently checks that name.
    selection = ['--single-marked']
    if args.from_markers:
        selection = ['--from-markers', '--only' if args.only else '--signature', args.selector]
    log = run(HERE/'aurora', inputs[chosen], result, *selection,
              settings={'AURORA_PLUGIN': str(plugin)})[0].decode()
    (dest/'Aurora.log').write_text(log)
    before, after = definitions(original), definitions(result)
    check(before.keys() == after.keys(), 'IR definition set changed')
    check([k for k in before if before[k] != after[k]] == [name],
          'unexpected IR change outside the selected definition')

    members, symbols = [], set()
    reserved = {spelling.encode() for step in totals
                for spelling in ('_hikari_' + step, 'hikari_' + step + '()')}
    backend = [BIN/'clang', *flags, '-Xclang', '-disable-llvm-passes', '-x', 'ir', '-c']
    for i, ir in enumerate(inputs):
        member = ir.with_suffix('.o').name
        a, b = plain/member, only/member
        run(*backend, original if i == chosen else ir, '-o', a)
        if i == chosen:
            run(*backend, result, '-o', b)
        else:
            shutil.copyfile(a, b)
        if reserved:
            # An external definition or reference in another unit could be
            # a real business function. Reject C and global C++ ABI conflicts.
            for obj in ([a, b] if i == chosen else [a]):
                externals = run(BIN/'llvm-nm', '-gjC', obj)[0].splitlines()
                conflict = sorted(reserved.intersection(externals))
                if conflict:
                    raise ValueError('reserved external symbol ' + conflict[0].decode() +
                                     ' in ' + str(args.sources[i]))
        exported = run(BIN/'llvm-nm', '-gjU', a)[0].splitlines()
        check(not symbols.intersection(exported), 'duplicate external definition in ' + str(args.sources[i]))
        symbols.update(exported)
        if i == chosen:
            check(sorted(exported) == sorted(run(BIN/'llvm-nm', '-gjU', b)[0].splitlines()),
                  'external symbol set changed')
        left, right = sha(a.read_bytes()), sha(b.read_bytes())
        if i == chosen:
            check(left != right, 'selected IR changed but the object is byte-identical: ' + member)
        else:
            check(left == right, 'unexpected peer change: ' + member)
        members.append(dict(source=str(args.sources[i]), member=member, changed=left != right,
                            plain_sha256=left, only_sha256=right))
        if args.hikari_methods:
            members[-1]['hikari_methods'] = per_file[i]

    archives = {}
    for folder in (plain, only):
        archive = folder/'libAurora.a'
        objects = [folder/m['member'] for m in members]
        ar = BIN/'llvm-ar'
        run(ar, '--format=darwin', 'rcsD', archive, *objects)
        check(run(ar, 't', archive)[0].decode().splitlines() == [obj.name for obj in objects],
              'unexpected archive member list')
        for obj in objects:
            check(run(ar, 'p', archive, obj.name)[0] == obj.read_bytes(),
                  'archive member mismatch: ' + obj.name)
            obj.unlink()
        archives[folder.name] = sha(archive.read_bytes())
    report = dict(library_schema=1,
                  selected_ir_sha256={'Plain': sha(original.read_bytes()), 'Only': sha(result.read_bytes())},
                  sdk=args.sdk, triple=TARGETS[args.sdk], objc_arc=args.objc_arc,
                  target=name, selected=members[chosen]['member'], members=members,
                  selected_unit_definitions=len(before), archive_sha256=archives)
    if args.from_markers:
        report['selection'] = dict(mode='only' if args.only else 'signature',
                                   value=args.selector, from_markers=True)
    if args.hikari_methods:
        report['hikari_methods'] = dict(sorted(totals.items()))
    if args.signature:
        records = [dict(member=m['member'], plain_sha256=m['plain_sha256'], **labels)
                   for m, labels in zip(members, inventories)]
        data = (json.dumps(records, ensure_ascii=False, indent=2) + '\n').encode()
        report['library_schema'] = 2
        report['signature_inventory_sha256'] = sha(data)
        library_identity(report, data)
        (dest/'Signatures.json').write_bytes(data)
    (dest/'summary.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    return name


def main():
    p = argparse.ArgumentParser(prog='Aurora.command --library', allow_abbrev=False)
    p.add_argument('sdk', choices=TARGETS)
    p.add_argument('output', type=Path)
    selection = p.add_mutually_exclusive_group(required=True)
    selection.add_argument('--single-marked', action='count')
    selection.add_argument('--only', action='append', metavar='SYMBOL')
    selection.add_argument('--signature', action='append', metavar='TEXT')
    p.add_argument('--from-markers', action='count',
                   help='read only the exact target’s active source profile')
    p.add_argument('--objc-arc', action='store_true')
    p.add_argument('--hikari-methods', action='append', metavar='STEPS',
                   help='one shared list of explicitly reserved Objective-C markers')
    p.add_argument('sources', nargs='+', type=Path)
    args = p.parse_args()
    if args.single_marked:
        if args.single_marked != 1 or args.from_markers:
            p.error('--single-marked is exclusive and already reads source markers')
    else:
        values = args.only or args.signature
        if args.from_markers != 1 or len(values) != 1 or not values[0] or not values[0].isprintable():
            p.error('use one exact --only or --signature with --from-markers')
        args.selector = values[0]
    if any(not src.is_file() or src.suffix not in CXX | OBJC | {'.c'} for src in args.sources):
        p.error('expected C, C++, Objective-C or Objective-C++ source files')
    if args.objc_arc and not any(src.suffix in OBJC for src in args.sources):
        p.error('--objc-arc requires an Objective-C or Objective-C++ source')
    if args.hikari_methods is not None:
        if len(args.hikari_methods) != 1 or not args.hikari_methods[0]:
            p.error('--hikari-methods requires one nonempty list')
        if not any(src.suffix in OBJC for src in args.sources):
            p.error('--hikari-methods requires an Objective-C or Objective-C++ source')
        args.hikari_methods = args.hikari_methods[0]
    args.sources = [src.absolute() for src in args.sources]
    if len({(s.stat().st_dev, s.stat().st_ino) for s in args.sources}) != len(args.sources):
        p.error('duplicate input file')
    out = args.output.absolute()
    if out.exists() or out.is_symlink():
        p.exit(3, 'output already exists: ' + str(out) + '\n')
    with tempfile.TemporaryDirectory(prefix='.aurora-library.', dir=out.parent) as temp:
        stage = Path(temp)/'build'
        name = build(args, Path(temp), stage)
        check(not os.path.lexists(out), 'output appeared during build')
        stage.rename(out)
    print(f'Aurora library: target={name} members={len(args.sources)} changed=1')
    print(out/'Only/libAurora.a')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError) as exc:
        sys.exit('Aurora library: ' + str(exc))
