#!/bin/bash
# Check direct numeric call sites, per-caller selection, ABI and runtime results.
set -euo pipefail
export TOOLCHAINS=com.apple.dt.toolchain.XcodeDefault
cd "$(dirname "$0")"
tmp=$(mktemp -d "${TMPDIR:-/tmp}/AuroraFW.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
export AURORA_PLUGIN="$tmp/Aurora.bundle"
unset AURORA_ONLY AURORA_QUERY AURORA_PASSES AURORA_SEED AURORA_SYMBOLS AURORA_RULES_FILE AURORA_ANNOTATIONS AURORA_CLANG_ANNOTATIONS AURORA_FW_PROB AURORA_FW_TIMES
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
    python3 - "$d/before.ll" "$d/auto.ll" "$d/rules/Module.ll" <<'PY'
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
for depth, file in enumerate(sys.argv[2:], 1):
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
PY
    for mode in plain auto rules; do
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
echo 'PASS fw: selection, ABI, direct calls, sampling, negative tests'
