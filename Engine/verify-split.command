#!/bin/bash
# Test per-function basic block partitioning and the explicit compatibility flags.
set -euo pipefail
export TOOLCHAINS=com.apple.dt.toolchain.XcodeDefault
cd "$(dirname "$0")"
tmp=$(mktemp -d "${TMPDIR:-/tmp}/AuroraSplit.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
export AURORA_PLUGIN="$tmp/Aurora.bundle"
unset AURORA_CALLER AURORA_ONLY AURORA_QUERY AURORA_PASSES AURORA_SEED AURORA_SYMBOLS AURORA_RULES_FILE AURORA_ANNOTATIONS AURORA_CLANG_ANNOTATIONS AURORA_FW_PROB AURORA_FW_TIMES AURORA_SPLIT_NUM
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
    "$llvm/bin/clang" "${flags[@]}" -std=c17 -I . -S -emit-llvm "$PWD/Tests/Partition.c" -o "$d/plain.ll"
    ./clang-module "$sdk" "$d/plain" Tests/Partition.c --plain
    ./clang-module "$sdk" "$d/single" Tests/Partition.c --only level -mllvm -enable-splitobf -mllvm -split_num=2 --ir
    ./clang-module "$sdk" "$d/profile" Tests/Partition.c --only level --from-markers --ir
    grep -q '^Aurora level sub=0 split=3 .*splitNum=3 profile=markers source=only' "$d/profile/Aurora.log"
    ./clang-module "$sdk" "$d/auto" Tests/Partition.c -split_num=4 --ir
    ./clang-module "$sdk" "$d/rules" Tests/Partition.c --rules Tests/Partition.rules --ir
    cmp "$d/auto/Module.ll" "$d/rules/Module.ll"
    grep -q '^Aurora level sub=0 split=2 cases=0 blocks=1->3 wrap=0 .*splitNum=2 source=only' "$d/single/Aurora.log"
    grep -q '^Aurora level .*splitNum=3 source=annotation' "$d/auto/Aurora.log"
    grep -q '^Aurora scaled .*splitNum=1 source=rules' "$d/rules/Aurora.log"
    python3 - "$d/plain.ll" "$d/single/Module.ll" "$d/rules/Module.ll" "$d/profile/Module.ll" <<'PY'
from pathlib import Path
import re, sys
def bodies(path):
    return {m[1]:m[2] for m in re.finditer(
        r'^define [^\n]*?@([^(]+)\([^\n]*\{\n(.*?)^\}', Path(path).read_text(), re.S|re.M)}
before, single, mixed, profile = map(bodies, sys.argv[1:])
assert set(before) == set(single) == set(profile) == set(mixed) == {'level', 'scaled', 'fixed', 'other'}
assert profile['level'] == mixed['level']
for actual, cuts in [(single, {'level':2}), (profile, {'level':3}), (mixed, {'level':3, 'scaled':1})]:
    assert {f for f in before if actual[f] != before[f]} == set(cuts)
    for f, count in cuts.items():
        assert actual[f].count('br label') == count
        parts = actual[f].split('br label')
        lengths = [len(re.findall(r'^  %.*? = ', part, re.M)) for part in parts]
        assert min(lengths) and max(lengths) - min(lengths) <= 1
        assert sum(lengths) == before[f].count(' = ')
PY
    for mode in plain single profile auto rules; do
        exe="$d/test-$mode"
        xcrun --sdk "$sdk" clang "${flags[@]}" Tests/PartitionClient.c "$d/$mode/Module.o" -o "$exe"
        echo "$sdk $mode linked"
        case "$sdk" in
            macosx) "$exe" >"$exe.log";;
            iphonesimulator)
                if [[ -z $udid ]]; then echo '模拟器运行已跳过'; continue; fi
                xcrun simctl spawn "$udid" "$exe" >"$exe.log";;
            iphoneos) continue;;
        esac
        grep 'partition inputs=131072 mismatch=0 veto=ok neighbor=ok' "$exe.log"
        cmp "$d/test-plain.log" "$exe.log"
    done
done

src=Tests/Integer.ll
check() {
    local output="$tmp/$1.ll"; shift
    ./aurora "$src" "$output" "$@"
    xcrun clang -O2 -Wno-override-module -Xclang -disable-llvm-passes -c -x ir "$output" -o "$tmp/code.o"
    xcrun clang Tests/Check.c "$tmp/code.o" -o "$tmp/test"
    "$tmp/test"
}
check original -enable-splitobf --only series
check once -enable-splitobf -split_num=1 --only series
cmp "$tmp/original.ll" "$tmp/once.ll"
check twice -mllvm -enable-splitobf -mllvm -split_num=2 --only series
check cap -enable-splitobf -split_num=10 --only series
cmp "$tmp/twice.ll" "$tmp/cap.ll"
check combined -enable-subobf -enable-splitobf -enable-cffobf -split_num=3 --only series
check switch -enable-cffobf --only curve
grep -q 'add nuw nsw i32' "$tmp/twice.ll"
[[ $(grep -c 'phi i32 .*%aurora.part1' "$tmp/twice.ll") == 2 ]]
./clang-module macosx "$tmp/fw" Tests/Forward.c --caller project -mllvm -enable-funcwra -mllvm -fw_times=2
grep -q 'fwSites=3/3 fwTimes=2 .*source=caller' "$tmp/fw/Aurora.log"

reject() {
    if ./aurora "$src" "$tmp/bad.ll" "$@" >"$tmp/stdout" 2>"$tmp/error"; then exit 1; fi
    [[ -s "$tmp/error" && ! -e "$tmp/bad.ll" ]]
}
for arg in -split_num=0 -split_num=11 -split_num=-1 -split_num=01 -split_num=; do
    reject "$arg" -enable-splitobf --only series
done
reject -enable-splitobf -enable-splitobf --only series
reject -mllvm -unrecognized --only series
reject -enable-funcwra --only series
reject -enable-splitobf --annotations
reject -enable-splitobf series
reject -split_num=2 -enable-subobf --only series
reject -split_num=2 -split_num=3 --only series
AURORA_PASSES=split reject -enable-splitobf --only series
for bad in 'sub,split_num=2' 'split,split_num=11' 'split,split_num=1,split_num=2'; do
    printf 'split,split_num=2 series\n%s curve\n' "$bad" >"$tmp/invalid.rules"
    reject --rules "$tmp/invalid.rules"
done
if ./clang-module macosx "$tmp/bad" Tests/Partition.c --only fixed -enable-splitobf 2>"$tmp/veto"; then exit 1; fi
grep -q 'negative annotation' "$tmp/veto"
[[ ! -e "$tmp/bad" ]]
# Selection is never widened and an override must never replace a profile.
src="$tmp/macosx/plain.ll"
./aurora "$src" "$tmp/selected.ll" --from-markers --only level
./aurora "$src" "$tmp/trailing.ll" --only level --from-markers
cmp "$tmp/selected.ll" "$tmp/trailing.ll"
reject --from-markers --annotations
reject --from-markers --only fixed
reject --from-markers --only other
reject --from-markers --only level --from-markers
reject --from-markers -enable-splitobf --only level
reject --from-markers -split_num=3 --only level
reject -mllvm --from-markers --only level
AURORA_PASSES=sub reject --from-markers --only level
# Aggregate cap checked on the original blocks, before applying any cuts.
src="$tmp/limits.ll"
python3 - "$src" <<'PY'
from pathlib import Path
import sys
def make(name, tail):
    lines = ['define i32 @'+name+'(i32 %x) {']
    prev = '%x'
    for block in range(26):
        lines.append('bb%d:' % block)
        for n in range(11 if block < 25 else tail):
            value = f'%v{block}_{n}'
            lines.append(f'  {value} = add i32 {prev}, 1')
            prev = value
        lines.append(f'  br label %bb{block+1}' if block < 25 else '  ret i32 '+prev)
    return '\n'.join(lines + ['}', ''])
Path(sys.argv[1]).write_text(make('bounded', 7) + make('excess', 8))
PY
./aurora "$src" "$tmp/limit.ll" -enable-splitobf -split_num=10 --only bounded
reject -enable-splitobf -split_num=10 --only excess
grep -q 'exceed 256 new blocks' "$tmp/error"
echo 'PASS split: only=1 profiles=2 unchangedNeighbors=2 phi=ok cap=256 veto=ok noPartialOutput=ok'
