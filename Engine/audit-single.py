#!/usr/bin/env python3
"""Compare one selected function before and after Aurora on Apple Silicon."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TOOLS = Path(os.environ.get('LLVM_ROOT', '/opt/homebrew/opt/llvm@21')) / 'bin'
sys.dont_write_bytecode = True
from instruction_review import TARGET, definitions, review, strict_archive_peers
DEMO = '$s11AuroraScene12PreviewCurveV5levelys5UInt8Vs6UInt16VF'
CXX = {'.cc', '.cpp', '.cxx', '.mm'}
CLANG = CXX | {'.c', '.m'}
OBJC = {'.m', '.mm'}


def require(test, why):
    if not test:
        raise RuntimeError(why)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def options():
    p = argparse.ArgumentParser(prog='./Aurora.command --audit', allow_abbrev=False,
                                description='Compare one numeric function, or run the bundled Swift demo.')
    p.add_argument('out', type=Path, metavar='NEW_DIRECTORY')
    p.add_argument('--source', type=Path, help='C-family file or Swift file/directory')
    target = p.add_mutually_exclusive_group()
    target.add_argument('--single-marked', action='store_true',
                        help='require one active marked definition before and after Clang optimization')
    target.add_argument('--signature', metavar='TEXT', help='exact Swift or C++ signature from --explain')
    target.add_argument('--only', metavar='SYMBOL', help='exact IR name or printable Objective-C method')
    p.add_argument('--from-markers', action='store_true',
                   help='apply only the selected Clang definition’s own active annotations')
    p.add_argument('--keep-boundary', action='store_true', help='preserve one directly called Clang definition before optimization')
    p.add_argument('--objc-arc', action='store_true',
                   help='enable ARC for an Objective-C source and any Objective-C client')
    p.add_argument('--foundation', action='store_true',
                   help='link Foundation for an Objective-C source with --run-client')
    p.add_argument('--hikari-methods', metavar='STEPS',
                   help='reserve legacy marker names in one Objective-C or Objective-C++ file')
    p.add_argument('--module', help='required module name for Swift')
    p.add_argument('--passes', help='comma-separated subset of sub,split,fla,ssa')
    p.add_argument('--sub-ops', help='plus-separated subset of add,sub,mul,and,or,xor')
    p.add_argument('--split-num', choices=[str(n) for n in range(1, 11)])
    p.add_argument('--strict-peers', action='store_true',
                   help='require complete, byte-identical non-target archive definitions before client compilation')
    p.add_argument('--run-client', type=Path, metavar='TRUSTED_SOURCE',
                   help='compile a trusted local test client once, then link and run it twice')
    args = p.parse_args()
    keys = [x.split('=', 1)[0] for x in sys.argv[1:] if x.startswith('--')]
    if len(keys) != len(set(keys)):
        p.error('provide each option only once')
    args.out = args.out.absolute()
    if os.path.lexists(args.out) or not args.out.parent.is_dir():
        p.error('output must be a new directory under an existing parent')
    args.demo = len(sys.argv) == 2 + int(args.strict_peers)
    if args.demo:
        args.source = ROOT/'Sources/AuroraScene'
        args.module = 'AuroraScene'
        args.only = DEMO
        args.run_client = ROOT/'Sources/AuroraCheck/Client.swift'
    if args.single_marked:
        if args.from_markers:
            p.error('--single-marked already reads source markers')
        args.from_markers = True
    selector = args.only or args.signature or ('--single-marked' if args.single_marked else None)
    if not args.source or not selector or not selector.isprintable():
        p.error('custom audits require --source and one exact --only or --signature, or --single-marked')
    args.source = args.source.resolve()
    args.swift = args.source.is_dir() or args.source.suffix == '.swift'
    if not args.source.is_dir() and not args.source.is_file():
        p.error('source not found')
    if args.from_markers and (args.swift or any(x is not None for x in
                                                 (args.passes, args.sub_ops, args.split_num))):
        p.error('--from-markers requires a C-family source without step overrides')
    if (args.objc_arc or args.foundation) and (args.swift or args.source.suffix not in OBJC):
        p.error('--objc-arc and --foundation require a .m or .mm source')
    if args.foundation and not args.run_client:
        p.error('--foundation requires --run-client')
    args.direct_calls = None
    args.legacy = None
    if args.hikari_methods is not None:
        if not args.hikari_methods or args.swift or args.source.suffix not in OBJC:
            p.error('--hikari-methods requires a nonempty list and a .m or .mm file')
        if not args.single_marked and (not args.only or not args.only.startswith(('+[', '-['))
                                       or not args.only.endswith(']')):
            p.error('--hikari-methods requires --only with one exact Objective-C method')
        if args.keep_boundary:
            p.error('--keep-boundary is for direct calls, not Objective-C method dispatch')
    if args.swift:
        if args.keep_boundary:
            p.error('--keep-boundary requires a C-family source')
        if not re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*', args.module or ''):
            p.error('use --module NAME with a Swift source')
    elif args.source.suffix not in CLANG or args.module is not None:
        p.error('use a C-family source file without --module')
    if args.run_client:
        args.run_client = args.run_client.resolve()
        if not args.run_client.is_file() or args.run_client.suffix not in (
                {'.swift'} if args.swift else CLANG):
            p.error('client must be a source file from the same language family')
        if args.source == args.run_client or args.source in args.run_client.parents:
            p.error('keep the client separate from the source module')
    args.client_arc = bool(args.objc_arc and args.run_client and args.run_client.suffix in OBJC)
    if args.sub_ops is not None:
        ops = args.sub_ops.split('+')
        if len(ops) != len(set(ops)) or not set(ops) <= {'add', 'sub', 'mul', 'and', 'or', 'xor'}:
            p.error('invalid operation filter')
    if args.passes is not None:
        steps = args.passes.split(',')
        if (not set(steps) <= {'sub', 'split', 'fla', 'ssa'} or
                len(steps) != len(set(steps)) or {'fla', 'ssa'} <= set(steps)):
            p.error('invalid single-function steps')
        if args.sub_ops and 'sub' not in steps:
            p.error('--sub-ops needs sub')
        if args.split_num and 'split' not in steps:
            p.error('--split-num needs split')
    return args


def machine(file, prefix, run, symbol, peers, linked=False):
    symbols = run('xcrun', 'nm', '-n', file)
    prefix.with_suffix('.symbols.txt').write_text(symbols)
    addresses = {}
    for address, name in re.findall(r'(?m)^([a-f0-9]+) [Tt] (.+)$', symbols):
        if name == symbol:
            require(name not in addresses, 'ambiguous text symbol: ' + name)
        addresses[name] = int(address, 16)
    # nm may not have a text symbol between the final function and
    # __stubs. Never infer the __text end from the last instruction of
    # the entire image. Require one known section and validated bounds.
    assembly = run(TOOLS/'llvm-objdump', '-h', '-d', '--section=__text', file)
    sections = re.findall(r'(?m)^\s*\d+\s+__text\s+([0-9a-f]+)\s+([0-9a-f]+)\s+TEXT\s*$', assembly)
    require(len(sections) == 1, 'expected one __text section')
    size, start = (int(n, 16) for n in sections[0])
    end = start + size
    addresses = {n: a for n, a in addresses.items() if start <= a < end}
    words = {int(a, 16): (word, op, tail) for a, word, op, tail in re.findall(
        r'(?m)^[ \t]*([a-f0-9]+):[ \t]+([a-f0-9]{8})[ \t]+([\w.]+)([^\n]*)', assembly)}
    require(symbol in addresses and words, 'missing text symbol or disassembly: ' + symbol)
    require(start <= min(words) and max(words) < end, 'disassembly outside __text')
    ends = sorted(set(addresses.values()) | {end})
    ranges = dict(zip(ends, ends[1:]))

    def indices(name):
        start = addresses[name]
        return [i for i in range(start, ranges.get(start, start), 4) if i in words]

    def digest(items):
        return sha(b''.join(bytes.fromhex(words[i][0])[::-1] for i in items))

    target = indices(symbol)
    require(target and target[0] == addresses[symbol], 'missing first instruction')
    require(ranges[target[0]] - target[0] == len(target) * 4, 'incomplete instruction range')
    lines = []
    branches = backward = conditions = indirect = 0
    for i in target:
        bits, op, tail = words[i]
        lines.append('%016x: %s  %s%s' % (i, bits, op, tail))
        cond = op.startswith('b.') or op in ('cbnz', 'cbz', 'tbnz', 'tbz')
        if cond or op == 'b':
            branches += 1
            conditions += int(cond)
            dest = re.findall(r'0x([0-9a-f]+)', tail.split('<')[0])
            if dest and int(dest[-1], 16) < i:
                backward += 1
        if op == 'br':
            indirect += 1
    listing = '\n'.join(lines) + '\n'
    prefix.with_suffix('.target.asm').write_text(listing)
    nearby = {}
    for name in sorted(peers & addresses.keys()):
        items = indices(name)
        if items:
            nearby[name] = digest(items)
    # Before linking, relocations need not contain the destination yet.
    # In a linked image count only explicit jumps from outside this range.
    # A B may be a tail call, so report it separately from BL.
    incoming = None
    if linked:
        incoming = {'bl': [], 'b': []}
        for address, (_, op, tail) in sorted(words.items()):
            if op not in incoming or target[0] <= address < ranges[target[0]]:
                continue
            dest = re.match(r'\s*0x([0-9a-f]+)\b', tail)
            if dest and int(dest[1], 16) == target[0]:
                incoming[op].append(hex(address))
    # Use a second tool to map virtual addresses to actual file bytes.
    header = run('xcrun', 'otool', '-l', file)
    text = re.findall(r'sectname __text\s+segname __TEXT\s+addr (0x\w+)\s+size (0x\w+)\s+offset (\d+)', header)
    require(len(text) == 1 and (int(text[0][0], 16), int(text[0][1], 16)) == (start, size),
            'otool and llvm-objdump disagree about __text')
    offset = int(text[0][2]) + target[0] - start
    return dict(file_offset=offset, image_sha256=sha(file.read_bytes()),
                symbols_sha256=sha(symbols.encode()), assembly_sha256=sha(listing.encode()),
                incoming=incoming, text_start=start, text_end=end, symbol_start=target[0], symbol_end=ranges[target[0]],
                instructions=len(target), bytes=4*len(target), branches=branches,
                conditional=conditions, backward=backward, indirect=indirect,
                sha256=digest(target), nearby=nearby)


def clang_source(path):
    return ('clang++', '-std=c++17') if path.suffix in CXX else ('clang', '-std=c17')


def compile_clang_ir(args, build, sdk, run, flags, front):
    compiler, dialect = clang_source(args.source)
    command = [TOOLS/compiler, dialect, '-target', TARGET, '-isysroot', sdk, '-O2', '-I', HERE]
    if args.objc_arc:
        command.append('-fobjc-arc')

    def emit(*overlay):
        run(*command, *flags, *overlay, '-emit-llvm', '-S', args.source,
            '-o', build/'Scene.ll', settings=front)

    if not args.hikari_methods:
        emit()
        return
    # Normalize exactly once. Both backends start with the same input IR;
    # no unmodified build links the marker calls as external functions.
    original = sha(args.source.read_bytes())
    names = args.hikari_methods.split(',')
    with tempfile.TemporaryDirectory(dir=build, prefix='.methods.') as folder:
        status = run(sys.executable, HERE/'hikari-methods.py', args.source, folder,
                     args.hikari_methods, 'only', *command)
        match = re.fullmatch(r'hikari-methods: calls=(\d+) flags=(\d+) mode=only\n', status)
        require(match and int(match[2]) == len(names) <= int(match[1]),
                'missing legacy marker confirmation')
        emit('-ivfsoverlay', Path(folder)/'methods.json')
    require(sha(args.source.read_bytes()) == original, 'source changed during method audit')
    args.legacy = dict(reserved=names, calls=int(match[1]), source_sha256=original)


def build_ir(args, build, sdk, run):
    env = {}
    if args.passes:
        env['AURORA_PASSES'] = args.passes
    if args.sub_ops:
        env['AURORA_SUB_OPS'] = args.sub_ops
    if args.split_num:
        env['AURORA_SPLIT_NUM'] = str(args.split_num)
    selection = ('--only', args.only)
    if args.signature:
        selection = ('--signature', args.signature)
    if args.single_marked:
        selection = ('--single-marked',)
    elif args.from_markers:
        selection = ('--from-markers', *selection)
    if not args.swift or args.signature:
        # Use one build of the pass for transformation and independent
        # --explain verification on the identical, unmodified input IR.
        plugin = build.parent/'Audit.bundle'
        run(HERE/'aurora', '--build', plugin)
        env['AURORA_PLUGIN'] = str(plugin)
    if args.swift:
        log = run(HERE/'swift-module', 'macosx', args.module, build, args.source,
                  *selection, settings=env)
    else:
        build.mkdir()
        front = {'AURORA_CLANG_ANNOTATIONS': '1'}
        flags = ['-fpass-plugin=' + str(plugin)]
        if args.single_marked:
            front['AURORA_SINGLE_MARKED'] = 'baseline'
        else:
            front['AURORA_SIGNATURE' if args.signature else 'AURORA_ONLY'] = selection[-1]
            front['AURORA_EXACT_BASELINE'] = '1'
            if args.from_markers:
                front['AURORA_FROM_MARKERS'] = '1'
        if args.keep_boundary:
            front['AURORA_KEEP_BOUNDARY'] = 'baseline'
        compile_clang_ir(args, build, sdk, run, flags, front)
        log = run(HERE/'aurora', build/'Scene.ll', build/'Result.ll',
                  *selection, settings=env)
    if args.signature:
        listing = run(HERE/'aurora', '--explain', build/'Scene.ll',
                      settings={'AURORA_PLUGIN': str(plugin)})
        (build/'Functions.txt').write_text(listing)
        matches = [line.split('\t', 1)[0] for line in listing.splitlines()
                   if line.endswith('\tsignature=' + args.signature)]
        require(len(matches) == 1, 'cannot confirm a unique signature')
        if args.swift:
            early = (build/'BeforeInline.txt').read_text().splitlines()
            candidates = [row.split('\t', 1)[0] for row in early
                          if row.endswith('\tsignature=' + args.signature)]
            require(candidates == matches, 'early Swift signature differs from optimized IR')
        else:
            require(args.only == matches[0], 'signature identity differs from optimized IR')
        args.only = matches[0]
    if args.single_marked:
        require(' selection=single-marked profile=markers source=only' in log,
                'missing single-marked confirmation')
    if not args.swift or args.signature:
        plugin.unlink()
    require(log.count('source=only') == 1 and 'wrap=0' in log, 'unexpected selectors')
    run(TOOLS/'opt', '-S', '-passes=verify', build/'Scene.ll', '-o', build/'Normal.ll')
    before = definitions(build/'Normal.ll')
    after = definitions(build/'Result.ll')
    require(before.keys() == after.keys(), 'function set changed')
    changed = [name for name in before if before[name] != after[name]]
    require(changed == [args.only], 'unexpected function changes: ' + repr(changed))
    if args.from_markers:
        require(' profile=markers source=only' in log, 'missing single marker profile')
    if args.demo:
        require('ssa=1' in log and len(before) > 1, 'unexpected sample pipeline')
    if 'ssa=1' in log:
        require(not re.search(r'=\s*alloca\b', after[args.only]), 'SSA left temporary slots')
    return before, after, log


def link_command(args, build, sdk, run):
    # A single client object is shared by both links. No implicit test execution
    # for user modules: --run-client must identify a trusted local client.
    path = args.run_client
    obj = build/'Client.o'
    if args.swift:
        flags = ['xcrun', '--sdk', 'macosx', 'swiftc', '-target', TARGET, '-O']
        mode = [] if path.name == 'main.swift' else ['-parse-as-library']
        run(*flags, '-swift-version', '6', *mode, '-I', build/'interface', '-c', path, '-o', obj)
        return [*flags, obj]
    compiler, dialect = clang_source(path)
    client_flags = ['-fobjc-arc'] if args.client_arc else []
    run('xcrun', compiler, dialect, '-target', TARGET, '-isysroot', sdk, '-O2', *client_flags,
        '-I', HERE, '-c', path, '-o', obj)
    suffixes = {path.suffix, args.source.suffix}
    driver = 'clang++' if suffixes & CXX else 'clang'
    libs = ['-lobjc'] if suffixes & OBJC else []
    if args.foundation:
        libs.extend(['-framework', 'Foundation'])
    return ['xcrun', driver, '-target', TARGET, '-isysroot', sdk, obj, *libs]


def audit(args, out):
    env = {k: v for k, v in os.environ.items() if not k.startswith('AURORA_')}
    env['TOOLCHAINS'] = 'com.apple.dt.toolchain.XcodeDefault'

    def run(*cmd, settings=None, binary=False, timeout=None):
        settings = settings or {}
        proc = subprocess.run(cmd, capture_output=True, env={**env, **settings}, timeout=timeout)
        with (out/'commands.txt').open('a') as log:
            print('$', shlex.join([f'{k}={v}' for k, v in settings.items()] + list(map(str, cmd))), file=log)
            print('exit', proc.returncode, 'stdout_bytes', len(proc.stdout), 'sha256', sha(proc.stdout), file=log)
            if not binary and len(proc.stdout) < 4000:
                print(proc.stdout.decode(errors='replace'), file=log)
            print('stderr:', proc.stderr.decode(errors='replace'), file=log)
        require(not proc.returncode, proc.stderr.decode(errors='replace') or 'failed: ' + str(cmd[0]))
        single = settings.get('AURORA_SINGLE_MARKED') == 'baseline'
        if single or settings.get('AURORA_EXACT_BASELINE'):
            label = b'single-marked' if single else (b'signature' if args.signature else b'exact')
            matches = re.findall(rb'^Aurora ' + label + rb' target-hex=([0-9A-Fa-f]+)$',
                                 proc.stderr, re.M)
            require(len(matches) == 1 and len(matches[0]) % 2 == 0, 'missing unique target')
            raw = bytes.fromhex(matches[0].decode('ascii'))
            if raw.startswith((b'\x01+[', b'\x01-[')):
                raw = raw[1:]
            require(raw and raw.decode().isprintable() and (not single or raw.isascii()),
                    'unsupported target spelling for archive comparison')
            name = raw.decode()
            require(args.only is None or args.only == name, 'wrong exact target')
            args.only = name
            if args.hikari_methods:
                require(args.only.startswith(('+[', '-[')) and args.only.endswith(']'),
                        'expected a single marked Objective-C method')
        if settings.get('AURORA_KEEP_BOUNDARY') == 'baseline':
            matches = re.findall(rb'^Aurora boundary .+ directCalls=([1-9][0-9]*)$', proc.stderr, re.M)
            require(len(matches) == 1, 'missing unique boundary confirmation')
            args.direct_calls = int(matches[0])
        return proc.stdout if binary else proc.stdout.decode()

    require(run('uname', '-m').strip() == 'arm64', 'requires an Apple Silicon Mac')
    sdk = run('xcrun', '--sdk', 'macosx', '--show-sdk-path').strip()
    llvm = run(TOOLS/'llvm-config', '--version').strip()
    require(llvm.startswith('21.'), 'LLVM 21 required')
    build = out/'Build'
    before, after, stats = build_ir(args, build, sdk, run)
    report = dict(schema=2, demo=args.demo, symbol=args.only, signature=args.signature, defined=len(before), changed=[args.only], stats=stats,
                  single_marked=args.single_marked, keep_boundary=args.keep_boundary, direct_calls=args.direct_calls,
                  objc_arc=args.objc_arc, client_arc=args.client_arc, foundation=args.foundation,
                  hikari_methods=args.legacy, from_markers=args.from_markers,
                  target=TARGET, module=args.module, passes=args.passes, sub_ops=args.sub_ops, split_num=args.split_num,
                  ir_files={n: sha((build/n).read_bytes()) for n in ('Normal.ll', 'Result.ll')},
                  ir_sha256={label: sha(defs[args.only].encode()) for label, defs in
                             [('Plain', before), ('Only', after)]},
                  source=str(args.source), input_sha256=sha((build/'Scene.ll').read_bytes()),
                  runtime='not-run', builds={}, comparison={}, llvm=llvm,
                  apple=run('xcrun', 'swiftc' if args.swift else 'clang', '--version').strip())
    # A \01 prefix on an Apple Objective-C method suppresses the usual "_".
    def native(name):
        return name if name.startswith(('+[', '-[')) else '_' + name

    symbol = native(args.only)
    peers = {native(n) for n in before}
    base = args.module or 'Module'
    for kind in ('Plain', 'Only'):
        folder = out/kind
        folder.mkdir()
        obj = folder/(base+'.o')
        archive = folder/('lib'+base+'.a')
        ir = build/('Scene.ll' if kind == 'Plain' else 'Result.ll')
        if args.swift and kind == 'Only':
            shutil.copy2(build/'Scene.o', obj)
        else:
            run('xcrun', '--sdk', 'macosx', 'clang', '-target', TARGET, '-isysroot', sdk,
                '-O2', '-Xclang', '-disable-llvm-passes', '-x', 'ir', '-c', ir, '-o', obj)
        run('xcrun', 'libtool', '-static', '-D', '-o', archive, obj)
        extracted = run(TOOLS/'llvm-ar', 'p', archive, obj.name, binary=True)
        require(extracted == obj.read_bytes(), 'archive member mismatch')
        member = folder/'from-archive.o'
        member.write_bytes(extracted)
        info = dict(archive=machine(member, folder/'archive', run, symbol, peers),
                    archive_sha256=sha(archive.read_bytes()),
                    archive_bytes=archive.stat().st_size, member_sha256=sha(extracted))
        report['builds'][kind] = info

    # Never compile or run a client before both archives pass the requested gate.
    if args.strict_peers:
        report['strict_peers'] = True
        strict_archive_peers(out, report)
    link = link_command(args, build, sdk, run) if args.run_client else None
    if link:
        results = []
        for kind, info in report['builds'].items():
            folder = out/kind
            archive = folder/('lib'+base+'.a')
            exe = folder/'Client'
            run(*link, archive, '-o', exe)
            info['executable'] = machine(exe, folder/'linked', run, symbol, peers, linked=True)
            info['executable_bytes'] = exe.stat().st_size
            result = run(exe, binary=True, timeout=60)
            results.append(result)
            info['stdout'] = result.decode(errors='replace').strip()
            info['stdout_sha256'] = sha(result)
            (folder/'stdout.bin').write_bytes(result)
            if args.demo:
                require(b'inputs=65536 mismatch=0 sum=10807296' in result, 'unexpected demo output')
        require(results[0] == results[1], 'client stdout differs between Plain and Only')
        report['runtime'] = 'matched'
        report['client_object_sha256'] = sha((build/'Client.o').read_bytes())
    plain, only = report['builds'].values()
    report['member_equal'] = plain['member_sha256'] == only['member_sha256']
    for layer in (['archive', 'executable'] if link else ['archive']):
        x, y = plain[layer], only[layer]
        siblings = (set(x['nearby']) & set(y['nearby'])) - {symbol}
        report[layer+'_unchanged'] = sorted(n for n in siblings if x['nearby'][n] == y['nearby'][n])
        report[layer+'_other_matches'] = sorted(n for n in siblings if x['sha256'] == y['nearby'][n])
        report['comparison'][layer] = dict(target_equal=x['sha256'] == y['sha256'],
            instruction_delta=y['instructions'] - x['instructions'],
            branch_delta=y['branches'] - x['branches'], comparable_neighbors=len(siblings))
    if args.signature:
        report['signature_schema'] = 1
    report['instruction_review'] = review(out, report)
    (out/'summary.json').write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    render(out, report)


def render(out, report):
    plain, only = report['builds'].values()
    comparison = report['comparison']
    heading = '相同' if comparison['archive']['target_equal'] else '不同'
    md = ['# Aurora 0.36.0 · 单函数静态对照', '',
          f'**静态库中目标符号的指令字节{heading}。** 统一使用同一份优化后的 IR 和同一后端。',
          f'共 {report["defined"]} 个原始函数定义，只有指定函数的 IR 发生变化，未增删函数。', '',
          '~~~text', *([report['signature']] if report['signature'] else []), report['symbol'], report['stats'].strip(), '~~~', '',
          '## ARM64 指令', '',
          '|文件|构建|指令|字节|直接跳转|其中条件跳转|向低地址跳转|间接跳转|',
          '|---|---|---:|---:|---:|---:|---:|---:|']
    for layer, title in [('archive', '静态库成员'), ('executable', '链接后程序')]:
        if layer not in comparison:
            continue
        for kind, info in report['builds'].items():
            m = info[layer]
            md.append('|%s|%s|%d|%d|%d|%d|%d|%d|' % (title, kind, m['instructions'], m['bytes'],
                      m['branches'], m['conditional'], m['backward'], m['indirect']))
    md += ['', '## 对照与限制', '', '- 以 __text 的末地址为上限，不计入相邻的链接器桩。']
    md.append('- 离线范围复核：两份静态库的完整摘要、实际成员、原始对象及两份 IR 定义对照均已核对。')
    if 'peer_check' in report['instruction_review']:
        count = report['instruction_review']['peer_check']['verified']
        md.append(f'- 严格单函数复核：静态库中全部 {count} 个非目标定义均已定位，指令区间逐字节一致。不要求链接后地址相同。')
    if report['objc_arc']:
        md.append('- 目标源码启用 Objective-C ARC；两组从同一份 IR 构建。')
    if report['client_arc']:
        md.append('- 客户端也启用 ARC，只编译一次。')
    if report['foundation']:
        md.append('- 两组客户端均显式链接 Foundation。')
    if report['single_marked']:
        md.append('- 严格单选：编译器在优化前后确认同一有效标记定义，处理输入 IR 时再次检查只有一个目标。')
    if report['from_markers']:
        md.append('- 仅采用所选定义的有效源码标记和局部参数，否定标记优先。没有套用默认步骤。')
    if report['hikari_methods']:
        legacy = report['hikari_methods']
        md += [f'- Hikari 旧式方法标记：两组统一解析 {legacy["calls"]} 处调用，清单为 ' +
               '、'.join(legacy['reserved']) + '。',
               '- 单函数比较从标记归一化后的同一份 IR 开始。清单声明哪些名称是标记，并非全局开启这些步骤。']
    if report['keep_boundary']:
        md.append(f'- 两个版本都在优化前仅为所选函数保留调用边界。优化后输入 IR 中仍有 {report["direct_calls"]} 处模块内直接调用。')
        md.append('- 对照只衡量保留边界之后的变换，不包含禁止内联本身的开销。')
        if report['runtime'] == 'matched':
            for kind, info in report['builds'].items():
                incoming = info['executable']['incoming']
                md.append(f'- {kind}：函数外指向入口的 BL 有 {len(incoming["bl"])} 处，B 有 {len(incoming["b"])} 处。')
            md.append('- BL 是直接调用，B 可能是尾调用。这里只统计静态位置，不能证明运行次数。')
    for layer, delta in comparison.items():
        n = len(report[layer+'_unchanged'])
        status = '相同' if delta['target_equal'] else '不同'
        label = '归档' if layer == 'archive' else '链接后'
        md.append(f'- {label}：目标指令字节{status}。其他可比较的符号中，{n}/{delta["comparable_neighbors"]} 个的指令字节未变。')
        scope = report['instruction_review']['scope']['layers'][layer]
        relative = scope['displacement_only']
        if relative:
            item = relative[0]
            site = item['sites'][0]
            md.append(f'  - {len(relative)} 个非目标符号的差异仅限直接跳转位移。'
                      f'首例 {item["symbol"]} +{site["offset"]:#x}：{site["opcode"].upper()} 位移从 '
                      f'{site["plain_delta"]} 到 {site["only_delta"]} 字节，仍指向 {site["destination"]}。')
        if scope['other_changes']:
            md.append(f'  - 另有 {len(scope["other_changes"])} 个非目标符号出现其他字节变化。'
                      '名称见 summary.json 的 other_changes；仅凭字节差异不能确定变化原因。')
        if scope['missing_plain'] or scope['missing_only']:
            md.append(f'  - 无法定位的候选符号：Plain {len(scope["missing_plain"])} 个，'
                      f'Only {len(scope["missing_only"])} 个。不计为相同。')
        detail = report['instruction_review']['layers'][layer]
        category = detail['classification']
        offsets = detail['changed_offsets']
        if category == 'source-swap':
            locations = '、'.join(hex(i) for i in offsets[:8])
            md.append(f'  - 仅交换可交换整数运算的源寄存器，共 {len(offsets)} 处。相对函数入口的字节偏移（最多列 8 处）：{locations}。')
        elif category == 'resized':
            md.append('  - 指令数不同，不逐位置计数，以免将插入后的整体错位算成多处修改。')
        elif category == 'other':
            md.append(f'  - 共 {len(offsets)} 个位置的指令字不同，不能仅用源寄存器交换解释。')
    md.append('- 以上比较已核对文件偏移和原始机器码；即使字节不同，也不能据此认定可读性大幅下降。')
    member = '一致' if report['member_equal'] else '不同'
    md += [f'- 两组归档重新提取的对象与各自入库前完全相同。两组对象之间的 SHA-256 {member}。',
           f'- 静态库大小：{plain["archive_bytes"]} → {only["archive_bytes"]} 字节。']
    if report['runtime'] == 'matched':
        md += ['- 同一客户端对象分别链接两份归档，均退出 0，标准输出逐字节一致。仅覆盖客户端实际检查的输入。',
               f'- 客户端大小：{plain["executable_bytes"]} → {only["executable_bytes"]} 字节。',
               '']
        if report['demo']:
            md += ['~~~text', plain['stdout'][:2000], '~~~', '']
        else:
            md += ['- 完整输出保存在 Plain/stdout.bin 和 Only/stdout.bin（原始字节）以及 summary.json。']
    else:
        md += ['- 未指定 --run-client，未链接或执行客户端，不推断运行结果。']
    md += ['- 指令区间取目标符号至下一个不同地址的文本符号，可能包含填充。未链接的指令字不包含重定位信息。地址布局变化也会影响比较。',
           '- 仅在 IR 层断言单函数变化。只比较能在两组定位的同名符号，不排除内联副本。指令、分支及体积变化不能量化可读性或安全性。',
           '', '## 工具', '', report['apple'], '', 'LLVM ' + report['llvm'] + '；' + TARGET + '，优化构建。']
    text = '\n'.join(md) + '\n'
    (out/'REPORT.md').write_text(text)
    print(text)


if __name__ == '__main__':
    args = options()
    try:
        with tempfile.TemporaryDirectory(dir=args.out.parent, prefix='.audit.') as tmp:
            work = Path(tmp)/'Static'
            work.mkdir()
            audit(args, work)
            require(not os.path.lexists(args.out), 'output already exists')
            work.rename(args.out)
    except (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired) as error:
        raise SystemExit('audit: ' + str(error))
