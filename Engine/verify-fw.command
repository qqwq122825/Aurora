#!/bin/bash
# Check direct numeric call sites, per-caller selection, ABI and runtime results.
set -euo pipefail
export TOOLCHAINS=com.apple.dt.toolchain.XcodeDefault
cd "$(dirname "$0")"
tmp=$(mktemp -d "${TMPDIR:-/tmp}/AuroraFW.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
export AURORA_PLUGIN="$tmp/Aurora.bundle"
unset AURORA_CALLER AURORA_ONLY AURORA_QUERY AURORA_PASSES AURORA_SEED AURORA_SYMBOLS AURORA_RULES_FILE AURORA_ANNOTATIONS AURORA_CLANG_ANNOTATIONS AURORA_FW_PROB AURORA_FW_TIMES
./aurora --build "$AURORA_PLUGIN"
llvm=${LLVM_ROOT:-/opt/homebrew/opt/llvm@21}
arch=$(uname -m)
udid=$(xcrun simctl list devices booted | awk '/^-- / { ios=($2=="iOS") } ios && /\(Booted\)/ && !seen {sub(/^.*\(/,"",$(NF-1)); sub(/\)$/,"",$(NF-1)); print $(NF-1);seen=1}')
for sdk in macosx iphonesimulator iphoneos; do
    case "$sdk" in
        macosx) target="$arch-apple-macosx13.0";;
        iphonesimulator) target="$arch-apple-ios16.0-simulator";;
        iphoneos) target=arm64-apple-ios16.0;;
    esac
    d="$tmp/$sdk"; mkdir "$d"
    flags=(-target "$target" -isysroot "$(xcrun --sdk "$sdk" --show-sdk-path)" -O2)
    "$llvm/bin/clang" "${flags[@]}" -std=c17 -I . -S -emit-llvm "$PWD/Tests/Forward.c" -o "$d/before.ll"
    ./clang-module "$sdk" "$d/plain" Tests/Forward.c --plain
    ./clang-module "$sdk" "$d/auto" Tests/Forward.c
    ./clang-module "$sdk" "$d/rules" Tests/Forward.c --rules Tests/Forward.rules -fw_times=2 -fw_prob=100 --ir
    grep -q '^Aurora project .*fwSites=3/3 fwTimes=1 fwProb=100 source=annotation' "$d/auto/Aurora.log"
    grep -q '^Aurora project .*fwSites=3/3 fwTimes=2 fwProb=100 source=rules' "$d/rules/Aurora.log"
    ./aurora "$d/before.ll" "$d/auto.ll" --annotations
    ./clang-module "$sdk" "$d/caller" Tests/Forward.c --caller project -fw_times=2 --ir
    cmp "$d/caller/Module.ll" "$d/rules/Module.ll"
    ./clang-module "$sdk" "$d/profiles" Tests/ForwardProfiles.c -fw_times=3 --ir
    ./clang-module "$sdk" "$d/mixed" Tests/ForwardProfiles.c --ir -fw_times=3 --rules Tests/ForwardProfiles.rules
    cmp "$d/profiles/Module.ll" "$d/mixed/Module.ll"
    grep -q '^Aurora project .*fwTimes=2 fwProb=100 source=annotation' "$d/profiles/Aurora.log"
    grep -q '^Aurora neighbor .*fwTimes=1 fwProb=100 source=rules' "$d/mixed/Aurora.log"
    python3 - "$d/before.ll" "$d/auto.ll" "$d/rules/Module.ll" "$d/mixed/Module.ll" <<'PY'
from pathlib import Path
import re, sys
def bodies(path):
    return {m[1]:m[2] for m in re.finditer(
        r'^define [^\n]*?@([^(]+)\([^\n]*\{\n(.*?)^\}', Path(path).read_text(), re.S|re.M)}
def calls(body):
    return re.findall(r'\bcall [^\n@]*@([^(]+)\(', body)
before = bodies(sys.argv[1])
leaves = ['adjust', 'adjust', 'tone']
assert calls(before['project']) == leaves and len(before) == 5
for depth, file in enumerate(sys.argv[2:4], 1):
    after = bodies(file)
    assert len(after) == len(before) + depth * len(leaves)
    assert [n for n in before if before[n] != after[n]] == ['project']
    targets = []
    for i, leaf in enumerate(leaves):
        target = leaf
        for layer in range(depth):
            name = f'project.aurora.fw.{i}.{leaf}.{layer}'
            assert calls(after[name]) == [target] and after[name].count('ret i32') == 1
            target = name
        targets.append(target)
    assert calls(after['project']) == targets
mixed = bodies(sys.argv[4])
assert len(mixed) == len(after) + 1
assert [n for n in after if after[n] != mixed[n]] == ['neighbor']
extra = 'neighbor.aurora.fw.0.adjust.0'
assert calls(mixed['neighbor']) == [extra] and calls(mixed[extra]) == ['adjust']
PY
    for mode in plain auto rules caller profiles mixed; do
        exe="$d/test-$mode"
        xcrun --sdk "$sdk" clang "${flags[@]}" Tests/ForwardClient.c "$d/$mode/Module.o" -o "$exe"
        echo "$sdk $mode linked"
        case "$sdk" in
            macosx) "$exe" >"$exe.log";;
            iphonesimulator)
                if [[ -z $udid ]]; then echo '模拟器运行已跳过'; continue; fi
                xcrun simctl spawn "$udid" "$exe" >"$exe.log";;
            iphoneos) continue;;
        esac
        grep 'fw inputs=65536 mismatch=0' "$exe.log"
        cmp "$d/test-plain.log" "$exe.log"
    done
done

src="$tmp/macosx/before.ll"
./aurora --explain "$src" | grep '^project.*passes=sub,fw.*fwSites=3'
./aurora "$src" "$tmp/one.ll" --only project
! grep -q '\.aurora\.fw\.' "$tmp/one.ll" || exit 1
for n in 1 2; do
    ./aurora "$src" "$tmp/sample$n.ll" -fw_prob=50 --annotations
done
cmp "$tmp/sample1.ll" "$tmp/sample2.ll"
count=$(grep -c '^define internal .*\.aurora\.fw\.' "$tmp/sample1.ll")
[[ $count -gt 0 && $count -lt 3 ]]
echo 'fw narrow' >"$tmp/abi.rules"
./aurora Tests/ForwardABI.ll "$tmp/narrow.ll" --rules "$tmp/abi.rules"
grep -q '^define internal signext i8 @narrow.aurora.fw.0.leaf.0(i8 zeroext ' "$tmp/narrow.ll"
grep -q 'call signext i8 @leaf(i8 zeroext ' "$tmp/narrow.ll"
reject() {
    local input=$1; shift
    if ./aurora "$input" "$tmp/rejected.ll" "$@" 2>"$tmp/error"; then exit 1; fi
    [[ -s "$tmp/error" && ! -e "$tmp/rejected.ll" ]]
}
for opt in -fw_prob=0 -fw_prob=101 -fw_prob=-1 -fw_times=0 -fw_times=5 -fw_times=; do
    reject "$src" "$opt" --annotations
done
reject "$src" -fw_times=2 -fw_times=3 --annotations
AURORA_PASSES=fw reject "$src" --only project
for line in 'fw direct' 'fw tone' 'fw,wrap project' 'fw,fw project'; do
    echo "$line" >"$tmp/bad.rules"
    reject "$src" --rules "$tmp/bad.rules"
done
for name in externalSite indirect recursive memory; do
    printf 'fw narrow\nfw %s\n' "$name" >"$tmp/bad.rules"
    reject Tests/ForwardABI.ll --rules "$tmp/bad.rules"
    grep -q "$name:" "$tmp/error"
done
./aurora --explain "$src" | grep '^direct.*passes=none.*fwSites=0.*veto=nofw'
./aurora "$src" "$tmp/selected.ll" -fw_times=2 --caller project
./aurora "$src" "$tmp/equivalent.ll" -fw_times=2 --rules Tests/Forward.rules
cmp "$tmp/selected.ll" "$tmp/equivalent.ll"
# A local probability of zero must not inherit the global probability.
printf 'sub,fw,fw_prob=0 project\nfw neighbor\n' >"$tmp/zero.rules"
./aurora "$src" "$tmp/zero.ll" -fw_times=3 --rules "$tmp/zero.rules" >"$tmp/zero.log"
grep -q '^Aurora project sub=[1-9].*fwSites=0/3 fwTimes=3 fwProb=0' "$tmp/zero.log"
grep -q '^Aurora neighbor .*fwSites=1/1 fwTimes=3 fwProb=100' "$tmp/zero.log"
[[ $(grep -c '^define internal ' "$tmp/zero.ll") == 3 ]]
for key in direct tone missing 'proj*'; do reject "$src" --caller "$key"; done
reject "$src" --caller project neighbor
reject "$src" --caller project --only project
AURORA_PASSES=sub reject "$src" --caller project
for bad in fw_times=0 fw_times=5 fw_times=2,fw_times=1 fw_prob=-1 fw_prob=101 fw_prob=00 fw_prob= fw_prob=3,fw_prob=4; do
    printf 'fw project\nfw,%s neighbor\n' "$bad" >"$tmp/bad.rules"
    reject "$src" --rules "$tmp/bad.rules"
    grep -q 'neighbor: invalid or duplicate fw option' "$tmp/error"
done
echo 'sub,fw_times=2 project' >"$tmp/orphan.rules"
reject "$src" --rules "$tmp/orphan.rules"
# Reversing rule order must not change the settings attached to each name.
printf 'fw,fw_times=1 neighbor\nfw,fw_times=2,fw_prob=100 project\n' >"$tmp/reverse.rules"
./aurora "$src" "$tmp/reverse.ll" --rules "$tmp/reverse.rules" >"$tmp/reverse.log"
grep -q '^Aurora project .*fwTimes=2 fwProb=100' "$tmp/reverse.log"
grep -q '^Aurora neighbor .*fwTimes=1 fwProb=100' "$tmp/reverse.log"
# Explicit selection must not inherit a positive setting from source.
./clang-module macosx "$tmp/explicit" Tests/ForwardProfiles.c --caller project --ir
grep -q '^Aurora project .*fwTimes=1 fwProb=100 source=caller' "$tmp/explicit/Aurora.log"
[[ $(grep -c '^define internal ' "$tmp/explicit/Module.ll") == 3 ]]
echo 'PASS caller: profiles, precedence, vetoes, zero probability, no partial output'
echo 'PASS fw: selection, ABI, direct calls, sampling, negative tests'
