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


def signature_consumer(src, tmp):
    # Exercise the real build rule, with spaces and punctuation in the setting.
    project = src / 'Xcode/AuroraSample.xcodeproj'
    pbx = project / 'project.pbxproj'
    original = pbx.read_text()
    pbx.write_text(original.replace('*/Curve.c', '*/Overloads.cpp').replace('Pair.cpp', 'Overloads.cpp'))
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
        print('xcode: signature ' + result)
    finally:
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


def check(tmp):
    src = tmp / 'Local Checkout'
    engine = src / 'Engine'
    project = src / 'Xcode/AuroraSample.xcodeproj'
    project.mkdir(parents=True)
    shutil.copytree(ROOT / 'Engine', engine)
    for rel in ('Xcode/Aurora.xcconfig', 'Xcode/AuroraSample.xcodeproj/project.pbxproj'):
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
        rules = build('rules', 'AURORA_MODE=rules', expect=('marked_curve', 'plain'))
        (engine / 'Tests/Curve.rules').write_text('sub plain\n')
        edited = build('rules', 'AURORA_MODE=rules', expect=('plain',))
        marked = build('annotations', 'AURORA_MODE=annotations', expect=('marked_curve',))
        plain = build('plain', 'AURORA_MODE=plain')
        for variant in (other, rules, edited, marked, plain):
            for obj in ('Pair.o', 'Sensor.o'):
                require(single[obj] == variant[obj], obj + ' changed in same-configuration build')
        require(single['Curve.o'] != other['Curve.o'] and rules['Curve.o'] != edited['Curve.o'],
                'selection changes did not reach the archive')
        restored = build('only', expect=('marked_curve',))
        require(restored == single, 'switching back failed to reproduce the original objects')
        print('xcode: ruleDependency=ok otherMembers=2/2 restored=3/3')
    boundary_consumer(src, tmp)
    signature_consumer(src, tmp)
    caller_consumer(src, tmp)
    legacy_consumer(src, tmp)
    print('xcode: PASS macosx=run simulator=' + ('run' if udid else 'link') + ' iphoneos=link')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='AuroraXcode.') as folder:
        check(Path(folder))
