#!/usr/bin/env python3
"""Compare two builds of Aurora's own sample from the same Swift IR, on arm64."""
import hashlib, json, os, re, shlex, shutil, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SYMBOL = '$s11AuroraScene12PreviewCurveV5levelys5UInt8Vs6UInt16VF'
MACH = '_' + SYMBOL
TOOLS = Path(os.environ.get('LLVM_ROOT', '/opt/homebrew/opt/llvm@21')) / 'bin'

def require(test, why):
    if not test:
        raise RuntimeError(why)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def definitions(path):
    text = path.read_text()
    return {m.group(1).strip('"'):m.group(0) for m in re.finditer(
        r'^define [^\n]*?@("[^"]+"|[^ (]+)\([^\n]*\n.*?^\}',text,re.M|re.S)}

def machine(file, prefix, run):
    symbols = run('xcrun','nm','-n',file)
    (prefix.parent / (prefix.name+'.symbols.txt')).write_text(symbols)
    addresses = {n:int(a,16) for a,n in re.findall(r'(?m)^([a-f0-9]+) [Tt] (\S+)$',symbols)}
    assembly = run(TOOLS/'llvm-objdump','-d',file)
    words = {int(a,16):(word,op,tail) for a,word,op,tail in re.findall(
        r'(?m)^[ \t]*([a-f0-9]+):[ \t]+([a-f0-9]{8})[ \t]+([\w.]+)([^\n]*)',assembly)}
    require(MACH in addresses and words,'missing symbol or disassembly')
    ends = sorted(set(addresses.values())|{max(words)+4})
    def get(name):
        start=addresses[name]
        end=next(x for x in ends if x>start)
        return [i for i in range(start,end,4) if i in words]
    def raw(indices):
        return b''.join(bytes.fromhex(words[i][0])[::-1] for i in indices)
    indices=get(MACH)
    require(indices and indices[0]==addresses[MACH],'missing first instruction')
    require(indices[-1]-indices[0]+4==4*len(indices),'incomplete instruction range')
    lines=[]; branches=0; backward=0; conditions=0; indirect=0
    for i in indices:
        bits,op,tail=words[i]
        lines.append('%016x: %s  %s%s'%(i,bits,op,tail))
        cond=op.startswith('b.') or op in ('cbnz','cbz','tbnz','tbz')
        if cond or op=='b':
            branches+=1
            conditions+=int(cond)
            destinations=re.findall(r'0x([0-9a-f]+)',tail.split('<')[0])
            if destinations and int(destinations[-1],16)<i: backward+=1
        if op=='br': indirect+=1
    (prefix.parent/(prefix.name+'.target.asm')).write_text('\n'.join(lines)+'\n')
    leafs={n:sha(raw(get(n))) for n in addresses if n.startswith('_$s11AuroraScene12PreviewCurve') and get(n)}
    return {'instructions':len(indices),'bytes':4*len(indices),'branches':branches,
            'conditional':conditions,'backward':backward,'indirect':indirect,
            'sha256':sha(raw(indices)),'nearby':leafs}

def audit(out):
    os.environ['TOOLCHAINS']='com.apple.dt.toolchain.XcodeDefault'
    for name in list(os.environ):
        if name.startswith('AURORA_'): del os.environ[name]
    log=out/'commands.txt'
    def run(*args, binary=False):
        p=subprocess.run(args,capture_output=True)
        with log.open('a') as f:
            print('$',shlex.join(map(str,args)),file=f)
            print('exit',p.returncode,'stdout_bytes',len(p.stdout),'sha256',sha(p.stdout),file=f)
            if not binary and len(p.stdout)<4000: print(p.stdout.decode(errors='replace'),file=f)
            print('stderr:',p.stderr.decode(errors='replace'),file=f)
        require(not p.returncode, p.stderr.decode(errors='replace') or str(args))
        return p.stdout if binary else p.stdout.decode()
    require(run('uname','-m').strip()=='arm64','Run this sample on an Apple Silicon Mac')
    apple=run('xcrun','swiftc','--version').strip()
    llvm=run(TOOLS/'llvm-config','--version').strip()
    sdk=run('xcrun','--sdk','macosx','--show-sdk-path').strip()
    target='arm64-apple-macosx13.0'
    build=out/'Build'
    stats=run(HERE/'swift-module','macosx','AuroraScene',build,ROOT/'Sources/AuroraScene','--only',SYMBOL)
    require(stats.count('source=only')==1 and 'wrap=0' in stats and 'ssa=1' in stats,'unexpected selectors')
    run(TOOLS/'opt','-S','-passes=verify',build/'Scene.ll','-o',build/'Normal.ll')
    before=definitions(build/'Normal.ll'); after=definitions(build/'Result.ll')
    require(before.keys()==after.keys() and len(before)>1,'function set changed')
    changed=[name for name in before if before[name]!=after[name]]
    require(changed==[SYMBOL],'unexpected function changes: '+repr(changed))
    require(not re.search(r'=\s*alloca\b',after[SYMBOL]),'SSA reconstruction left temporary slots')
    report={'symbol':SYMBOL,'defined':len(before),'changed':changed,'stats':stats,'builds':{}}
    for kind in ('Plain','Only'):
        folder=out/kind; folder.mkdir()
        obj=folder/'AuroraScene.o'; archive=folder/'libAuroraScene.a'; exe=folder/'Client'
        if kind=='Plain':
            run('xcrun','--sdk','macosx','clang','-target',target,'-isysroot',sdk,'-O2','-Xclang',
                '-disable-llvm-passes','-x','ir','-c',build/'Scene.ll','-o',obj)
        else:
            shutil.copy2(build/'Scene.o',obj)
        run('xcrun','libtool','-static','-o',archive,obj)
        extracted=run(TOOLS/'llvm-ar','p',archive,obj.name,binary=True)
        require(extracted==obj.read_bytes(),'archive mismatch')
        member=folder/'from-archive.o'; member.write_bytes(extracted)
        run('xcrun','--sdk','macosx','swiftc','-parse-as-library','-swift-version','6','-target',target,
            '-O','-I',build/'interface',ROOT/'Sources/AuroraCheck/Client.swift',archive,'-o',exe)
        result=run(exe)
        require('inputs=65536 mismatch=0 sum=10807296' in result,'bad output')
        report['builds'][kind]={'archive':machine(member,folder/'archive',run),
            'executable':machine(exe,folder/'linked',run),'stdout':result.strip(),
            'archive_bytes':archive.stat().st_size,'executable_bytes':exe.stat().st_size}
    a,b=report['builds'].values()
    require(a['stdout']==b['stdout'],'output mismatch')
    counts=[]
    for layer in ('archive','executable'):
        x=a[layer]; y=b[layer]
        siblings=(set(x['nearby'])&set(y['nearby']))-{MACH}
        same=sorted(n for n in siblings if x['nearby'][n]==y['nearby'][n])
        copies=sorted(n for n in siblings if x['sha256']==y['nearby'][n])
        report[layer+'_unchanged']=same
        report[layer+'_other_matches']=copies
        counts.append((layer,len(same),len(siblings),len(copies)))
    (out/'summary.json').write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n')
    md=['# Aurora 0.11.0 · 单函数静态对照','',
        '对照目标：PreviewCurve.level(_:)。两组都保留 @inline(never)，从同一份优化后的 Swift IR 出发。只有 Only 应用局部选择。','',
        '## 覆盖范围','',
        '规范化后共 %d 个已定义函数，只有 1 个函数体发生变化，没有增加包装函数。'%len(before),
        '静态库重新提取的目标文件与入库前逐字节相同。两组客户端均从静态库链接并实际运行。','',
        '~~~text',SYMBOL,stats.strip(),a['stdout'],'~~~','',
        '## 公开入口的 ARM64 指令','',
        '|文件|构建|指令|字节|直接跳转|其中条件跳转|向低地址跳转|间接跳转|',
        '|---|---|---:|---:|---:|---:|---:|---:|']
    for layer,title in [('archive','静态库成员'),('executable','链接后程序')]:
        for kind in ('Plain','Only'):
            m=report['builds'][kind][layer]
            md.append('|%s|%s|%d|%d|%d|%d|%d|%d|'%(title,kind,m['instructions'],m['bytes'],
                m['branches'],m['conditional'],m['backward'],m['indirect']))
    md+=['','原始路径直接执行位运算和条件选择；变换后的中间表示由状态分派连接基本块。']
    x=a['executable'];y=b['executable']
    if y['instructions']>x['instructions'] and y['backward']>x['backward']:
        md+=['在本次构建中，跟踪目标函数需要阅读更多指令并追踪回跳，手工静态阅读更费力。']
    else:
        md+=['本次构建没有同时增加指令数和向低地址跳转，不能据此认定静态阅读明显变难。']
    md+=['这些指标不衡量反编译器输出、破解难度或耗时。符号仍可见，不是安全保证。','',
        '## 对照与限制','']
    for layer,n,total,copies in counts:
        md+=['- %s：同类中可比的其他符号有 %d/%d 个指令字未变；与原目标完全一致的其他符号有 %d 个。'%(layer,n,total,copies)]
    md+=['- 静态库文件：%d → %d 字节；客户端文件：%d → %d 字节。'%(a['archive_bytes'],b['archive_bytes'],a['executable_bytes'],b['executable_bytes']),
         '- 指令范围为该符号到下一个不同地址的文本符号，不计重定位表，可能含填充。链接时地址变化可能影响其他函数的机器码。只对 IR 断言“仅一个函数变化”。',
         '- 其他符号只核对 PreviewCurve 下同名的公开或内部文本符号，不能排除其他形式的内联、克隆和等价实现。',
         '- 不用百分比估算“可读性下降”。逐条对照 Plain/linked.target.asm 和 Only/linked.target.asm。','',
         '## 工具','',apple,'','LLVM '+llvm+'；macOS arm64，最低版本 13.0，Swift -O。']
    (out/'REPORT.md').write_text('\n'.join(md)+'\n')
    print('\n'.join(md))

if __name__=='__main__':
    if len(sys.argv)!=2: raise SystemExit('usage: ./Aurora.command --audit NEW_DIRECTORY')
    dest=Path(sys.argv[1]).absolute()
    if os.path.lexists(dest): raise SystemExit('Output already exists')
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix='.audit.') as scratch:
        work=Path(scratch)/'Static'; work.mkdir()
        audit(work)
        dest.mkdir()
        for item in work.iterdir(): item.rename(dest/item.name)
