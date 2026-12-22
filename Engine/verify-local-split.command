#!/bin/bash
# Verify local partitions with both aliasing and independent buffer arguments.
set -euo pipefail
export TOOLCHAINS=com.apple.dt.toolchain.XcodeDefault
cd "$(dirname "$0")"
tmp=$(mktemp -d "${TMPDIR:-/tmp}/AuroraLocal.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
unset AURORA_PASSES AURORA_SEED AURORA_SPLIT_NUM AURORA_SUB_OPS AURORA_FW_TIMES AURORA_FW_PROB
export AURORA_PLUGIN="$tmp/Aurora.bundle"
./aurora --build "$AURORA_PLUGIN"
source ./compare-client.sh
arch=$(uname -m)
udid=$(xcrun simctl list devices booted | awk '/^-- / { ios=($2=="iOS") } ios && /\(Booted\)/ && !seen {sub(/^.*\(/,"",$(NF-1)); sub(/\)$/,"",$(NF-1)); print $(NF-1);seen=1}')
for sdk in macosx iphonesimulator iphoneos; do
    case "$sdk" in
        macosx) target="$arch-apple-macosx13.0";;
        iphonesimulator) target="$arch-apple-ios16.0-simulator";;
        iphoneos) target=arm64-apple-ios16.0;;
    esac
    d="$tmp/$sdk"
    mkdir "$d"
    root=Tests/LocalBuffers.c
    ./clang-module "$sdk" "$d/plain" "$root" --plain
    ./clang-module "$sdk" "$d/scan" "$root" --explain > "$d/list"
    ./clang-module "$sdk" "$d/single" "$root" --only shifted --ir
    ./clang-module "$sdk" "$d/both" "$root" --only mixPair --ir \
        -mllvm -enable-subobf -mllvm -enable-splitobf -mllvm -split_num=3
    ./clang-module "$sdk" "$d/auto" "$root" --ir
    ./clang-module "$sdk" "$d/rules" "$root" --rules Tests/LocalBuffers.rules --ir
    cmp "$d/auto/Module.ll" "$d/rules/Module.ll"
    grep -q '^shifted.*passes=split.*scope=local' "$d/list"
    grep -q '^fixed.*passes=sub[[:space:]]' "$d/list"
    grep -q '^Aurora shifted sub=0 split=1 .*partition=ok source=only' "$d/single/Aurora.log"
    grep -q '^Aurora mixPair sub=2 split=3 .*partition=ok source=only' "$d/both/Aurora.log"
    [[ $(grep -c 'partition=ok source=rules' "$d/rules/Aurora.log") == 3 ]]
    python3 - "$d" <<'PY'
from pathlib import Path
import re, sys
def functions(tag):
    ir = (Path(sys.argv[1])/tag/'Module.ll').read_text()
    return dict(re.findall(r'^define [^\n]+?@(\w+)\([^\n]*\{\n(.*?)^}', ir, re.M | re.S))
base = functions('scan')
if set(base) != {'shifted', 'average', 'mixPair', 'neighbor', 'fixed'}:
    sys.exit('unexpected input definitions')
for mode, expected in [('single', {'shifted'}), ('both', {'mixPair'}),
                       ('rules', {'mixPair', 'average', 'shifted'})]:
    new = functions(mode)
    if base.keys() != new.keys() or {k for k in base if base[k] != new[k]} != expected:
        sys.exit('unexpected function scope: ' + mode)
    if 'add nsw i32' not in new['shifted']:
        sys.exit('lost signed constraint')
    for k in expected:
        def effects(s):
            return re.findall(r'^  (?:%\w+ = )?(load|store|fadd|fmul|ret)\b', s, re.M)
        if effects(base[k]) != effects(new[k]):
            sys.exit('effect order changed: ' + k)
PY
    sys=$(xcrun --sdk "$sdk" --show-sdk-path)
    for mode in plain single both auto rules; do
        exe="$d/client-$mode"
        xcrun --sdk "$sdk" clang -target "$target" -isysroot "$sys" -O2 \
            Tests/LocalBufferClient.c "$d/$mode/Module.o" -o "$exe"
        case "$sdk" in
            macosx) "$exe" >"$exe.log";;
            iphonesimulator)
                if [[ -z $udid ]]; then echo 'simulator link only'; continue; fi
                xcrun simctl spawn "$udid" "$exe" >"$exe.log";;
            iphoneos)
                xcrun vtool -show-build "$exe" | grep -q 'platform IOS$'
                echo "$sdk $mode linked"; continue;;
        esac
        grep 'local buffers inputs=65536 edges=6 alias=ok separate=ok float=ok mismatch=0' "$exe.log"
        cmp "$d/client-plain.log" "$exe.log"
    done
    dir="$d/swift"
    flags=(-sdk "$sys" -target "$target" -swift-version 6 -O -warnings-as-errors -parse-as-library)
    ./swift-module "$sdk" FrameBuffer "$dir" Tests/BufferOps.swift --rules Tests/FrameSplit.rules | tee "$d/swift.log"
    [[ $(grep -c 'scope=local shape=ok partition=ok' "$d/swift.log") == 4 ]]
    for file in Scene Result; do
        grep -q 'call .*llvm.trap' "$dir/$file.ll"
        grep -E '^  .*call .*@|^  .*load |^  store |^  unreachable' "$dir/$file.ll" |
            sed -E 's/.*call .*@([^ (]+).*/call \1/;s/^  .*load .*/load/;s/^  store .*/store/' > "$d/$file.calls"
    done
    cmp "$d/Scene.calls" "$d/Result.calls"
    compare_client FrameBuffer Tests/BufferOps.swift Tests/BufferClient.swift
done
AURORA_PASSES=split ./aurora Tests/LocalLoop.ll "$tmp/loop.ll" -split_num=3 updateLoop classify
grep -q 'phi i32 .*%aurora.part.*%aurora.part' "$tmp/loop.ll"
grep -q 'switch i32' "$tmp/loop.ll"
grep -q 'add nuw nsw i32' "$tmp/loop.ll"
sed -n '/^entry:/,/^  br label/p' "$tmp/loop.ll" | grep -q 'alloca i32'
for src in Tests/LocalLoop.ll "$tmp/loop.ll"; do
    xcrun clang -O2 -Wno-override-module -Xclang -disable-llvm-passes -c -x ir "$src" -o "$tmp/loop.o"
    xcrun clang -O2 Tests/LocalLoopClient.c "$tmp/loop.o" -o "$tmp/loop"
    "$tmp/loop"
done
count=0
reject() {
    if "$@" > "$tmp/stdout" 2>"$tmp/stderr"; then echo "unexpected success: $*"; exit 1; fi
    [[ -s "$tmp/stderr" && ! -e "$tmp/bad.ll" && ! -e "$tmp/bad" ]]
    count=$((count+1))
}
for symbol in ordered special dynamic; do
    reject env AURORA_PASSES=split ./aurora Tests/Memory.ll "$tmp/bad.ll" bump "$symbol"
    [[ ! -s "$tmp/stdout" ]]
done
reject ./aurora Tests/Integer.ll "$tmp/bad.ll" -enable-splitobf --only memory
grep -q 'no-split-point' "$tmp/stderr"
reject ./aurora Tests/Memory.ll "$tmp/bad.ll" -enable-subobf -enable-splitobf --only checked
reject ./clang-module macosx "$tmp/bad" Tests/LocalBuffers.c -enable-splitobf --only fixed
grep -q 'negative annotation' "$tmp/stderr"
for steps in split,fla split,ssa split,wrap; do
    reject env AURORA_PASSES="$steps" ./aurora Tests/Memory.ll "$tmp/bad.ll" bump
done
echo "PASS local-split: targets=3 modes=5 swift=4 loop=ok rejected=$count noPartialOutput=ok"
