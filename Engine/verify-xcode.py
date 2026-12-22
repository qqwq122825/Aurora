#!/usr/bin/env python3
"""Exercise the native Xcode target, including non-clean changes and a linked client."""
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
HOST = platform.machine()
os.environ['TOOLCHAINS'] = 'com.apple.dt.toolchain.XcodeDefault'
for key in list(os.environ):
    if key.startswith('AURORA_'):
        del os.environ[key]


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def command(*args, reject=False):
    args = [str(s) for s in args]
    print('$', shlex.join(args), flush=True)
    result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    out = result.stdout
    if bool(result.returncode) != reject:
        raise RuntimeError('exit %d:\n%s' % (result.returncode, out[-4000:]))
    return out


def simulator():
    data = json.loads(command('xcrun', 'simctl', 'list', 'devices', 'booted', '-j'))
    return next((d['udid'] for k, devices in data['devices'].items()
                 if '.iOS-' in k for d in devices if d['state'] == 'Booted'), None)


def caller_consumer(src, tmp):
    project = src / 'Xcode/AuroraSample.xcodeproj'
    pbx = project / 'project.pbxproj'
    original = pbx.read_text()
    pbx.write_text(original.replace('Curve.c', 'Forward.c'))
    args = ['xcodebuild', '-project', project, '-target', 'AuroraSample',
            '-sdk', 'macosx', '-configuration', 'Release', 'ARCHS=' + HOST,
            'SYMROOT=' + str(tmp / 'Caller Products'),
            'OBJROOT=' + str(tmp / 'Caller Objects'),
            'CODE_SIGNING_ALLOWED=NO', 'AURORA_MODE=caller',
            'AURORA_FUNCTION=project', 'AURORA_FW_TIMES=2']
    if os.environ.get('LLVM_ROOT'):
        args.append('LLVM_ROOT=' + os.environ['LLVM_ROOT'])
    try:
        log = command(*args, 'build')
        events = [s for s in log.splitlines() if s.startswith('Aurora ') and ' source=' in s]
        require(len(events) == 1 and events[0].startswith('Aurora project ') and
                events[0].endswith('fwSites=3/3 fwTimes=2 fwProb=100 source=caller'), str(events))
        lib = tmp / 'Caller Products/Release/libAuroraSample.a'
        exe = tmp / 'test-forward'
        command('xcrun', '--sdk', 'macosx', 'clang', '-target', HOST + '-apple-macosx13.0',
                src / 'Engine/Tests/ForwardClient.c', lib, '-o', exe)
        result = command(exe)
        require('fw inputs=65536 mismatch=0 checksum=73b20000' in result, result)
        print('xcode: caller ' + result.strip())
    finally:
        pbx.write_text(original)


def single_marked_consumer(src, tmp):
    # Redirect the sample rule only in the disposable project. A second active
    # overload must stop an incremental rebuild, not silently broaden selection.
    project = src / 'Xcode/AuroraSample.xcodeproj'
    pbx = project / 'project.pbxproj'
    original = pbx.read_text()
    fixture = src / 'Engine/Tests/SingleMarked.cpp'
    code = fixture.read_text()
    products = tmp / 'Single Products'
    args = ['xcodebuild', '-project', project, '-target', 'AuroraSample',
            '-sdk', 'macosx', '-configuration', 'Release', 'ARCHS=' + HOST,
            'SYMROOT=' + str(products), 'OBJROOT=' + str(tmp / 'Single Objects'),
            'CODE_SIGNING_ALLOWED=NO', 'AURORA_MODE=single-marked', 'AURORA_FUNCTION=']
    if os.environ.get('LLVM_ROOT'):
        args.append('LLVM_ROOT=' + os.environ['LLVM_ROOT'])
    try:
        pbx.write_text(original.replace('*/Curve.c', '*/SingleMarked.cpp')
                       .replace('Pair.cpp', 'SingleMarked.cpp'))
        log = command(*args, 'build')
        events = [s for s in log.splitlines() if s.startswith('Aurora ') and ' source=' in s]
        require(len(events) == 1 and events[0].startswith('Aurora _ZN5Meter8weightedEjj ') and
                events[0].endswith('selection=single-marked profile=markers source=only'), str(events))
        lib = products / 'Release/libAuroraSample.a'
        exe = tmp / 'guard-client'
        command('xcrun', '--sdk', 'macosx', 'clang', '-O2', '-target', HOST + '-apple-macosx13.0',
                src / 'Engine/Tests/BoundaryClient.c', lib, '-lc++', '-lobjc', '-o', exe)
        require(command(exe).strip() == 'boundary inputs=65536 mismatch=0 neighbor=ok',
                'wrong guarded client output')
        before = lib.read_bytes()
        fixture.write_text(code.replace('__annotate__("nosub"), ', ''))
        log = command(*args, 'build', reject=True)
        require('multiple active definitions' in log and
                (not lib.exists() or lib.read_bytes() == before), 'ambiguous build published')
        print('xcode: single-marked overload=ok ambiguous=rejected')
    finally:
        fixture.write_text(code)
        pbx.write_text(original)


def signature_consumer(src, tmp):
    # Exercise the real build rule, with spaces and punctuation in the setting.
    project = src / 'Xcode/AuroraSample.xcodeproj'
    pbx = project / 'project.pbxproj'
    original = pbx.read_text()
    pbx.write_text(original.replace('*/Curve.c', '*/Overloads.cpp').replace('Pair.cpp', 'Overloads.cpp'))
    fixture = src / 'Engine/Tests/Overloads.cpp'
    code = fixture.read_bytes()
    products = tmp / 'Signature Products'
    args = ['xcodebuild', '-project', project, '-target', 'AuroraSample',
            '-sdk', 'macosx', '-configuration', 'Release', 'ARCHS=' + HOST,
            'SYMROOT=' + str(products), 'OBJROOT=' + str(tmp / 'Signature Objects'),
            'CODE_SIGNING_ALLOWED=NO', 'AURORA_MODE=signature', 'AURORA_PASSES=sub',
            'AURORA_FUNCTION=Meter::scale(unsigned int, unsigned int)']
    if os.environ.get('LLVM_ROOT'):
        args.append('LLVM_ROOT=' + os.environ['LLVM_ROOT'])
    try:
        log = command(*args, 'build')
        events = [s for s in log.splitlines() if s.startswith('Aurora ') and ' source=' in s]
        require(len(events) == 1 and events[0].startswith('Aurora _ZN5Meter5scaleEjj ') and
                events[0].endswith('source=only'), str(events))
        exe = tmp / 'cpp-overloads'
        command('xcrun', '--sdk', 'macosx', 'clang++', '-std=c++17', '-target', HOST + '-apple-macosx13.0',
                src / 'Engine/Tests/OverloadClient.cpp', products / 'Release/libAuroraSample.a', '-o', exe)
        result = command(exe).strip()
        require(result == 'C++ overloads inputs=65536 mismatch=0', result)
        require(' signatureChecked=1 ' in events[0], 'missing signature check')
        print('xcode: signature ' + result)
        lib = products / 'Release/libAuroraSample.a'
        before = lib.read_bytes()
        fixture.write_bytes((src / 'Engine/Tests/Ambiguous.cpp').read_bytes())
        log = command(*args, 'build', reject=True)
        require('ambiguous signature' in log and (not lib.exists() or lib.read_bytes() == before),
                'incremental build published an ambiguous signature')
        print('xcode: signature collision rejected')
    finally:
        fixture.write_bytes(code)
        pbx.write_text(original)


def boundary_consumer(src, tmp):
    project = src / 'Xcode/AuroraSample.xcodeproj'
    pbx = project / 'project.pbxproj'
    original = pbx.read_text()
    pbx.write_text(original.replace('Curve.c', 'Boundary.c'))
    products = tmp / 'Boundary Products'
    args = ['xcodebuild', '-project', project, '-target', 'AuroraSample',
            '-sdk', 'macosx', '-configuration', 'Release', 'ARCHS=' + HOST,
            'SYMROOT=' + str(products), 'OBJROOT=' + str(tmp / 'Boundary Objects'),
            'CODE_SIGNING_ALLOWED=NO', 'AURORA_MODE=only', 'AURORA_PASSES=sub',
            'AURORA_FUNCTION=weighted', 'AURORA_KEEP_BOUNDARY=YES']
    if os.environ.get('LLVM_ROOT'):
        args.append('LLVM_ROOT=' + os.environ['LLVM_ROOT'])
    try:
        log = command(*args, 'build')
        events = [s for s in log.splitlines() if s.startswith('Aurora ') and ' source=' in s]
        require('Aurora boundary weighted directCalls=1' in log, log[-1500:])
        require(len(events) == 1 and events[0].startswith('Aurora weighted ') and
                events[0].endswith('source=only'), str(events))
        exe = tmp / 'boundary'
        command('xcrun', '--sdk', 'macosx', 'clang', '-target', HOST + '-apple-macosx13.0',
                src / 'Engine/Tests/BoundaryClient.c', products / 'Release/libAuroraSample.a', '-o', exe)
        result = command(exe).strip()
        require(result == 'boundary inputs=65536 mismatch=0 neighbor=ok', result)
        print('xcode: ' + result)
    finally:
        pbx.write_text(original)


def legacy_consumer(src, tmp):
    # Redirect the rule only in the isolated copy, not in the sample on disk.
    project = src / 'Xcode/AuroraSample.xcodeproj'
    pbx = project / 'project.pbxproj'
    text = pbx.read_text().replace('*/Curve.c', '*/LegacyMethods.m')
    pbx.write_text(text.replace('Sensor.m', 'LegacyMethods.m'))
    template = src / 'Engine/Tests/LegacyMethods.m'
    before = template.read_bytes()
    for config in ('Debug', 'Release'):
        args = ['xcodebuild', '-project', project, '-target', 'AuroraSample',
                '-sdk', 'macosx', '-configuration', config, 'ARCHS=' + HOST,
                'SYMROOT=' + str(tmp / 'Legacy Products'),
                'OBJROOT=' + str(tmp / 'Legacy Objects'),
                'CODE_SIGNING_ALLOWED=NO', 'AURORA_FUNCTION=+[LegacySensor level:]',
                'AURORA_HIKARI_METHODS=sub,split,fla,fw,nosub,nosplit']
        if os.environ.get('LLVM_ROOT'):
            args.append('LLVM_ROOT=' + os.environ['LLVM_ROOT'])
        log = command(*args, 'build')
        require('hikari-methods: calls=9 flags=6' in log, log[-2000:])
        events = [line for line in log.splitlines() if line.startswith('Aurora ') and ' source=' in line]
        if config == 'Debug':
            require(not events, 'Debug should not enable a pass')
        else:
            require(len(events) == 1 and '+[LegacySensor level:]' in events[0]
                    and events[0].endswith('source=only'), str(events))
        lib = tmp / 'Legacy Products' / config / 'libAuroraSample.a'
        exe = tmp / ('legacy-' + config)
        command('xcrun', '--sdk', 'macosx', 'clang', '-target', HOST + '-apple-macosx13.0',
                src / 'Engine/Tests/LegacyClient.c', lib, '-lobjc', '-lc++', '-o', exe)
        result = command(exe)
        require('legacy inputs=65536 mismatch=0 ordinaryCalls=65536' in result, result)
        require(template.read_bytes() == before, 'legacy source changed')
        print('xcode: legacy ' + config + ' ' + result.strip())


def arc_consumer(src, tmp, udid):
    """The target uses ARC even for the plain build and marker discovery."""
    project = src / 'Xcode/AuroraSample.xcodeproj'
    products = tmp / 'ARC Products'
    tests = src / 'Engine/Tests'
    original = (tests / 'ArcMeter.m').read_bytes()
    expected = 'arc inputs=65536 mismatch=0 neighbor=ok weak=nil releases=16'
    for sdk, target in [('macosx', HOST + '-apple-macosx13.0'),
                        ('iphonesimulator', HOST + '-apple-ios16.0-simulator'),
                        ('iphoneos', 'arm64-apple-ios16.0')]:
        suffix = '' if sdk == 'macosx' else '-' + sdk
        base = ['xcodebuild', '-project', project, '-target', 'AuroraARC', '-sdk', sdk,
                'CODE_SIGNING_ALLOWED=NO', 'ARCHS=' + target.split('-')[0],
                'SYMROOT=' + str(products), 'OBJROOT=' + str(tmp / 'ARC Objects')]
        if os.environ.get('LLVM_ROOT'):
            base.append('LLVM_ROOT=' + os.environ['LLVM_ROOT'])
        builds = [('Debug', None), ('Release', 'read')]
        if sdk == 'macosx':
            builds.append(('Release', 'offset'))
        for config, name in builds:
            settings = ['AURORA_FUNCTION=-[ArcMeter offset:]'] if name == 'offset' else []
            log = command(*base, '-configuration', config, *settings, 'build')
            mode = 'only' if name else 'plain'
            require('hikari-methods: calls=3 flags=2 mode=' + mode in log, log[-1800:])
            events = [s for s in log.splitlines() if s.startswith('Aurora ') and ' source=' in s]
            if name:
                require(len(events) == 1 and '-[ArcMeter ' + name + ':]' in events[0] and
                        events[0].endswith('profile=markers source=only'), str(events))
                print(events[0])
            else:
                require(not events, 'unexpected ARC Debug transformation')
            lib = products / (config + suffix) / 'libAuroraARC.a'
            require('hikari_' not in command('xcrun', 'nm', '-u', lib), 'unresolved directive')
            exe = tmp / ('arc-' + sdk)
            command('xcrun', '--sdk', sdk, 'clang', '-O2', '-target', target, '-fobjc-arc',
                    tests / 'ArcClient.m', lib, '-framework', 'Foundation', '-o', exe)
            if sdk == 'macosx':
                result = command(exe)
            elif sdk == 'iphonesimulator' and udid:
                result = command('xcrun', 'simctl', 'spawn', udid, exe)
            else:
                print('xcode: ARC', sdk, config, 'link only')
                continue
            require(expected in result.splitlines(), result)
            print('xcode: ARC', sdk, config, result.strip())
        if sdk == 'macosx':
            # Changing memory management must invalidate the previous rule result.
            log = command(*base, '-configuration', 'Release', 'CLANG_ENABLE_OBJC_ARC=NO',
                          'AURORA_FUNCTION=-[ArcMeter offset:]', 'build', reject=True)
            require('ArcMeter requires Objective-C ARC' in log, log[-2000:])
    require((tests / 'ArcMeter.m').read_bytes() == original, 'ARC source changed')
    print('xcode: ARC selection=2 disabled=rejected source=unchanged')


def marker_consumer(src, tmp, udid):
    """Use the distributed target as-is, without rewriting project paths."""
    project = src / 'Xcode/AuroraSample.xcodeproj'
    products = tmp / 'Marked Products'
    tests = src / 'Engine/Tests'
    expected = 'products samples=65536 edges=49 lanes=4 store=ok veto=ok neighbor=ok mismatch=0'
    for sdk, target in [('macosx', HOST + '-apple-macosx13.0'),
                        ('iphonesimulator', HOST + '-apple-ios16.0-simulator'),
                        ('iphoneos', 'arm64-apple-ios16.0')]:
        suffix = '' if sdk == 'macosx' else '-' + sdk
        base = ['xcodebuild', '-project', project, '-target', 'AuroraMarked', '-sdk', sdk,
                'CODE_SIGNING_ALLOWED=NO', 'ARCHS=' + target.split('-')[0],
                'SYMROOT=' + str(products), 'OBJROOT=' + str(tmp / 'Marked Objects')]
        if os.environ.get('LLVM_ROOT'):
            base.append('LLVM_ROOT=' + os.environ['LLVM_ROOT'])

        def build(*settings, config='Release', event=None, error=None, cached=False):
            lib = products / (config + suffix) / 'libAuroraMarked.a'
            before = lib.read_bytes() if lib.exists() else None
            log = command(*base, '-configuration', config, *settings, 'build', reject=bool(error))
            if error:
                require(error in log, log[-2200:])
                if 'cannot limit selection' in error:
                    require('Aurora rule: Products.c mode=' not in log and ' source=annotation' not in log and
                            ' source=rules' not in log, 'batch work started before rejection')
                require(not lib.exists() or lib.read_bytes() == before, 'rejected archive changed')
                return
            if cached:
                require('RuleScriptExecution ' not in log and 'Aurora rule:' not in log and
                        before == lib.read_bytes(), 'same marker settings rebuilt')
                return
            events = [s for s in log.splitlines() if s.startswith('Aurora ') and ' source=' in s]
            require('Aurora rule: Products.c mode=' in log, log[-1600:])
            if event:
                require(len(events) == 1 and re.fullmatch(event, events[0]), str(events))
                print(events[0])
            else:
                require(not events, 'Debug must not apply source markers')
            members = [s for s in command('/usr/bin/ar', '-t', lib).splitlines() if s.endswith('.o')]
            require(sorted(members) == ['Pair.o', 'Products.o', 'Sensor.o'], str(members))
            hashes = {s: hashlib.sha256(subprocess.check_output(['/usr/bin/ar', '-p', lib, s])).hexdigest()
                      for s in members}
            exe = tmp / ('marked-' + sdk)
            command('xcrun', '--sdk', sdk, 'clang', '-O2', '-target', target,
                    tests / 'ProductClient.c', lib, '-o', exe)
            if sdk == 'macosx':
                result = command(exe)
            elif sdk == 'iphonesimulator' and udid:
                result = command('xcrun', 'simctl', 'spawn', udid, exe)
            else:
                print('xcode: marked', sdk, config, 'linked only')
                return hashes
            require(expected in result.splitlines(), result)
            print('xcode: marked', sdk, config, expected)
            return hashes

        weighted = r'Aurora weighted sub=2 split=0 cases=0 .*subOps=mul\+xor profile=markers source=only'
        build('LLVM_ROOT=/not-installed', config='Debug')
        first = build(event=weighted)
        if sdk != 'macosx':
            continue
        build(cached=True)
        build('AURORA_FROM_MARKERS=invalid', error='AURORA_FROM_MARKERS must be YES or NO')
        build('AURORA_MODE=annotations', error='AURORA_FROM_MARKERS=YES requires only or signature')
        # The Release config inherits weighted. No batch selector may ignore it.
        for mode in ('annotations', 'rules'):
            build('AURORA_MODE=' + mode, 'AURORA_FROM_MARKERS=NO',
                  error='AURORA_MODE=' + mode + ' cannot limit selection to AURORA_FUNCTION')
        print('xcode: batch conflicts rejected=2 before-compile=ok')
        build('AURORA_PASSES=sub', error='without step overrides')
        build('AURORA_FUNCTION=stable', error='no active markers')
        changed = build('AURORA_FUNCTION=update',
                        event=r'Aurora update sub=1 .*subOps=mul scope=local shape=ok profile=markers source=only')
        conventional = build('AURORA_FROM_MARKERS=NO', event=r'Aurora weighted .*ssa=1 .* source=only')
        require(first == build(event=weighted), 'marker selection did not reproduce the original objects')
        # Different profiles can produce identical machine code. Compare
        # against independent, uncached driver builds, not an assumed hash delta.
        plugin = tmp / 'Reference.bundle'
        command(src / 'Engine/aurora', '--build', plugin)
        for label, selected, opts, observed in [
            ('weighted', 'weighted', ['--from-markers'], first),
            ('update', 'update', ['--from-markers'], changed),
            ('default', 'weighted', [], conventional),
        ]:
            dest = tmp / ('Control-' + label)
            command('env', 'AURORA_PLUGIN=' + str(plugin), src / 'Engine/clang-module',
                    'macosx', dest, tests / 'Products.c', '--only', selected, *opts,
                    '--target', HOST, '13.0')
            digest = hashlib.sha256((dest / 'Module.o').read_bytes()).hexdigest()
            require(observed['Products.o'] == digest, 'wrong archive member for ' + label)
            require(all(first[n] == observed[n] for n in ('Pair.o', 'Sensor.o')), 'native member changed')
            print('xcode: control', label, digest)
        require(first['Products.o'] != changed['Products.o'], 'old function selection reused')
        print('xcode: marked cached=ok changed=ok rejected=6 native=2/2 restored=3/3')


def check(tmp):
    src = tmp / 'Local Checkout'
    engine = src / 'Engine'
    project = src / 'Xcode/AuroraSample.xcodeproj'
    project.mkdir(parents=True)
    shutil.copytree(ROOT / 'Engine', engine)
    for rel in ('Xcode/Aurora.xcconfig', 'Xcode/AuroraMarked.xcconfig', 'Xcode/AuroraARC.xcconfig',
                'Xcode/AuroraSample.xcodeproj/project.pbxproj'):
        shutil.copy2(ROOT / rel, src / rel)
    products = tmp / 'Build Products'
    derived = tmp / 'Build Temp'
    udid = simulator()
    reference = None
    for sdk, system, minimum, osname in [
        ('macosx', 'MACOS', '13.0', 'macosx'),
        ('iphonesimulator', 'IOSSIMULATOR', '16.0', 'ios'),
        ('iphoneos', 'IOS', '16.0', 'ios'),
    ]:
        arch = 'arm64' if sdk == 'iphoneos' else HOST
        target = arch + '-apple-' + osname + minimum
        if sdk == 'iphonesimulator':
            target += '-simulator'
        suffix = '' if sdk == 'macosx' else '-' + sdk
        exe = tmp / ('client-' + sdk)
        common = ['xcodebuild', '-project', project, '-target', 'AuroraSample',
                  '-sdk', sdk, 'ARCHS=' + arch, 'CODE_SIGNING_ALLOWED=NO',
                  'SYMROOT=' + str(products), 'OBJROOT=' + str(derived)]
        if os.environ.get('LLVM_ROOT'):
            common.append('LLVM_ROOT=' + os.environ['LLVM_ROOT'])

        def build(mode, *settings, config='Release', expect=(), cached=False, veto=False):
            nonlocal reference
            lib = products / (config + suffix) / 'libAuroraSample.a'
            previous = lib.read_bytes() if veto and lib.exists() else None
            log = command(*common, '-configuration', config, *settings, 'build', reject=veto)
            if veto:
                require('conflicts with a negative annotation' in log, log[-2500:])
                require(not lib.exists() or lib.read_bytes() == previous, 'replaced archive after rejection')
                print('xcode: veto=ok')
                return
            messages = [s for s in log.splitlines() if s.startswith('Aurora ')]
            if cached:
                require(not messages and 'RuleScriptExecution ' not in log, 'unchanged inputs rebuilt')
                print('xcode: incremental=ok')
                return
            for line in messages:
                print(line)
            require(len(messages) == 1 + len(expect), 'missing or unexpected Aurora rule invocation')
            require(messages[0] == f'Aurora rule: Curve.c mode={mode} sdk={sdk} arch={arch} minimum={minimum}',
                    messages[0])
            for name, line in zip(expect, messages[1:]):
                source = 'annotation' if mode == 'annotations' else mode
                require(line.startswith('Aurora ' + name + ' ') and line.endswith('source=' + source), line)
            require(lib.is_file(), 'Xcode archive missing')
            members = command('/usr/bin/ar', '-t', lib).splitlines()
            require(sorted(x for x in members if x.endswith('.o')) == ['Curve.o', 'Pair.o', 'Sensor.o'],
                    'missing or duplicate library member')
            hashes = {}
            for obj in ('Curve.o', 'Pair.o', 'Sensor.o'):
                data = subprocess.check_output(['/usr/bin/ar', '-p', lib, obj])
                hashes[obj] = hashlib.sha256(data).hexdigest()
                (tmp / obj).write_bytes(data)
                command('xcrun', 'lipo', tmp / obj, '-verify_arch', arch)
                metadata = command('xcrun', 'vtool', '-show-build', tmp / obj)
                require(re.search(r'platform\s+' + system + r'\b', metadata), metadata)
                require(re.search(r'minos\s+' + re.escape(minimum) + r'\b', metadata), metadata)
            print('archive:', sdk, mode, hashes)
            command('xcrun', '--sdk', sdk, 'clang', '-target', target,
                    engine / 'Tests/NativeClient.c', lib, '-lobjc', '-lc++', '-o', exe)
            if sdk == 'macosx':
                result = command(exe)
            elif sdk == 'iphonesimulator' and udid:
                result = command('xcrun', 'simctl', 'spawn', udid, exe)
            else:
                print(f'xcode: {sdk} {mode} linked only')
                return hashes
            line = next((s for s in result.splitlines() if s.startswith('clang inputs=')), '')
            require('inputs=65536 mismatch=0 c=ok cpp=ok objc=ok negative=ok plain=ok' in line, result)
            if reference is None:
                reference = line
            require(line == reference, 'client results diverged')
            print(f'xcode: {sdk} {mode} {line}')
            return hashes

        # Debug must not require a working LLVM installation.
        build('plain', 'LLVM_ROOT=/not-installed', config='Debug')
        single = build('only', expect=('marked_curve',))
        if sdk != 'macosx':
            continue
        build('only', cached=True)
        build('only', 'AURORA_FUNCTION=original_curve', veto=True)
        other = build('only', 'AURORA_FUNCTION=plain', expect=('plain',))
        rules = build('rules', 'AURORA_MODE=rules', 'AURORA_FUNCTION=', expect=('marked_curve', 'plain'))
        (engine / 'Tests/Curve.rules').write_text('sub plain\n')
        edited = build('rules', 'AURORA_MODE=rules', 'AURORA_FUNCTION=', expect=('plain',))
        marked = build('annotations', 'AURORA_MODE=annotations', 'AURORA_FUNCTION=', expect=('marked_curve',))
        plain = build('plain', 'AURORA_MODE=plain')
        for variant in (other, rules, edited, marked, plain):
            for obj in ('Pair.o', 'Sensor.o'):
                require(single[obj] == variant[obj], obj + ' changed in same-configuration build')
        require(single['Curve.o'] != other['Curve.o'] and rules['Curve.o'] != edited['Curve.o'],
                'selection changes did not reach the archive')
        restored = build('only', expect=('marked_curve',))
        require(restored == single, 'switching back failed to reproduce the original objects')
        print('xcode: ruleDependency=ok otherMembers=2/2 restored=3/3')
    arc_consumer(src, tmp, udid)
    marker_consumer(src, tmp, udid)
    boundary_consumer(src, tmp)
    single_marked_consumer(src, tmp)
    signature_consumer(src, tmp)
    caller_consumer(src, tmp)
    legacy_consumer(src, tmp)
    print('xcode: PASS macosx=run simulator=' + ('run' if udid else 'link') + ' iphoneos=link')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='AuroraXcode.') as folder:
        check(Path(folder))
