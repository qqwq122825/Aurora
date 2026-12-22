#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export TOOLCHAINS=com.apple.dt.toolchain.XcodeDefault
tmp=$(mktemp -d "${TMPDIR:-/tmp}/AuroraLanes.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
export AURORA_PLUGIN="$tmp/Aurora.bundle"
unset AURORA_SEED AURORA_PASSES
./aurora --build "$AURORA_PLUGIN"
llvm=${LLVM_ROOT:-/opt/homebrew/opt/llvm@21}
source ./compare-client.sh
arch=$(uname -m)
udid=$(xcrun simctl list devices booted | awk '/^-- / { ios=($2=="iOS") } ios && /[(]Booted[)]/ && !seen {gsub(/[()]/,"",$(NF-1)); print $(NF-1); seen=1}')
symbol=$(awk '$2 ~ /shiftChannels/ {print $2}' Tests/Lanes.rules)
compare_ir() {
    "$llvm/bin/opt" -passes=verify -S "$1" -o "$tmp/before.ll"
    "$llvm/bin/opt" -passes=verify -S "$2" -o "$tmp/after.ll"
    python3 - "$tmp/before.ll" "$tmp/after.ll" "$3" "$4" <<'PY'
import re,sys
from pathlib import Path
def bodies(filename):
    text = Path(filename).read_text()
    matches = re.findall(r'^define [^\n]*?@("[^"]+"|[^ (]+)\([^\n]*\{\n(.*?)^}',text,re.S|re.M)
    if len(matches)!=len(re.findall('^define ',text,re.M)):
        raise SystemExit("unparsed function")
    return {k.strip('"'):body for k,body in matches}
a,b = map(bodies,sys.argv[1:3])
if len(a)!=int(sys.argv[4]) or a.keys()!=b.keys() or {k for k in a if a[k]!=b[k]}!={sys.argv[3]}:
    raise SystemExit("unexpected function coverage")
print("simd only: changed=1 definitions="+str(len(a)))
PY
}

for sdk in macosx iphonesimulator iphoneos; do
    case "$sdk" in
        macosx) target="$arch-apple-macosx13.0";;
        iphonesimulator) target="$arch-apple-ios16.0-simulator";;
        iphoneos) target=arm64-apple-ios16.0;;
    esac
    sys=$(xcrun --sdk "$sdk" --show-sdk-path)
    flags=(-sdk "$sys" -target "$target" -swift-version 6 -O -warnings-as-errors -parse-as-library)
    parent="$tmp/$sdk"
    mkdir "$parent"
    dir="$parent/one"
    ./swift-module "$sdk" Lanes "$dir" Tests/Lanes.swift --only "$symbol" | tee "$parent/one.log"
    grep -q 'shiftChannels.*wrap=0 .*vectorSub=5 .*source=only' "$parent/one.log"
    compare_ir "$dir/Scene.ll" "$dir/Result.ll" "$symbol" 6
    compare_client Lanes Tests/Lanes.swift Tests/LanesClient.swift
    dir="$parent/many"
    ./swift-module "$sdk" Lanes "$dir" Tests/Lanes.swift --rules Tests/Lanes.rules | tee "$parent/many.log"
    [[ $(grep -c '^Aurora ' "$parent/many.log") == 6 ]]
    grep -q 'shiftChannels.*wrap=1 .*vectorSub=5' "$parent/many.log"
    grep -q 'blend.* sub=0 .*ssa=1' "$parent/many.log"
    grep -q 'vectorSub=[1-9].*scope=local shape=ok' "$parent/many.log"
    grep -q 'fadd <4 x float>' "$dir/Result.ll"
    grep -q 'fmul <4 x float>' "$dir/Result.ll"
    compare_client Lanes Tests/Lanes.swift Tests/LanesClient.swift

    cc=(-target "$target" -isysroot "$sys" -std=c17 -O2 -Wall -Wextra -Werror)
    "$llvm/bin/clang" "${cc[@]}" -I . -S -emit-llvm "$PWD/Tests/Lanes.c" -o "$parent/C.ll"
    ./clang-module "$sdk" "$parent/plain" Tests/Lanes.c --plain
    ./clang-module "$sdk" "$parent/selected" Tests/Lanes.c --only pixel --ir
    compare_ir "$parent/C.ll" "$parent/selected/Module.ll" pixel 4
    ./clang-module "$sdk" "$parent/auto" Tests/Lanes.c
    ./clang-module "$sdk" "$parent/saved" Tests/Lanes.c --ir
    cmp "$parent/auto/Aurora.log" "$parent/saved/Aurora.log"
    [[ $(grep -c 'vectorSub=.*source=annotation' "$parent/saved/Aurora.log") == 3 ]]
    grep -q 'call .*@llvm.uadd.sat.v4i32' "$parent/saved/Module.ll"
    for mode in plain selected auto saved; do
        exe="$parent/$mode/client"
        xcrun --sdk "$sdk" clang "${cc[@]}" Tests/LanesClient.c "$parent/$mode/Module.o" -o "$exe"
        case "$sdk" in
            macosx) "$exe" | tee "$exe.log";;
            iphonesimulator)
                if [[ -z $udid ]]; then echo 'simulator: link only'; continue; fi
                xcrun simctl spawn "$udid" "$exe" | tee "$exe.log";;
            iphoneos)
                xcrun vtool -show-build "$exe" | grep -q 'platform IOS$'
                echo "c-simd: $mode linked (IOS)"; continue;;
        esac
        grep -q 'samples=65536 .*mismatch=0' "$exe.log"
        cmp "$parent/plain/client.log" "$exe.log"
    done
done

src=Tests/VectorBounds.ll
./aurora --explain "$src" > "$tmp/explain"
[[ $(grep -c 'rejected=unsupported-vector' "$tmp/explain") == 5 ]]
./aurora "$src" "$tmp/ok.ll" --only flags > "$tmp/flags.log"
grep -q 'sub=1 .*vectorSub=1' "$tmp/flags.log"
for term in 'add nsw' 'sub nuw' 'or disjoint'; do
    grep -q "$term <4 x i32>" "$tmp/ok.ll"
done
./aurora "$src" "$tmp/pair.ll" --only pair > "$tmp/pair.log"
grep -q 'vectorSub=1' "$tmp/pair.log"
for name in mask floats wide mixedWide scalable odd pointers volatileLoad; do
    if AURORA_PASSES=sub ./aurora "$src" "$tmp/no.ll" --only "$name" >"$tmp/reject.out" 2>"$tmp/reject.err"; then
        echo "unexpected success: $name" >&2; exit 1
    fi
    case "$name" in
        mask|floats) grep -q "unchanged or invalid function: $name" "$tmp/reject.err";;
        volatileLoad) grep -q 'local: volatile' "$tmp/reject.err";;
        *) grep -q 'unsupported-vector' "$tmp/reject.err";;
    esac
    test ! -e "$tmp/no.ll"
done
echo 'simd: flags=ok rejected=8 noPartialOutput=ok'
