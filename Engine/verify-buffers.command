#!/bin/bash
# Verify the same client against native Swift and the transformed library.
set -euo pipefail
export TOOLCHAINS=com.apple.dt.toolchain.XcodeDefault
cd "$(dirname "$0")"
tmp=$(mktemp -d "${TMPDIR:-/tmp}/AuroraBuffers.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
export AURORA_PLUGIN="$tmp/Aurora.bundle"
unset AURORA_PASSES AURORA_SEED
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
    dir="$tmp/$sdk"
    flags=(-sdk "$(xcrun --sdk "$sdk" --show-sdk-path)" -target "$target" -swift-version 6 -O -warnings-as-errors -parse-as-library)
    ./swift-module "$sdk" FrameBuffer "$dir" Tests/BufferOps.swift --rules Tests/FrameBuffer.rules | tee "$tmp/$sdk.stats"
    [[ $(grep -c 'scope=local shape=ok' "$tmp/$sdk.stats") == 5 ]]
    [[ $(grep -c 'sub=1 split=0 cases=0 .*wrap=0 .*scope=local' "$tmp/$sdk.stats") == 5 ]]
    grep '4tone' "$tmp/$sdk.stats" | grep -q 'wrap=1'
    # Compare the sequence of non-arithmetic operations, call destinations,
    # branch types and trap sites in each of the five mixed functions.
    for file in Scene Result; do
        awk '
          /^define / { keep = ($0 ~ /FrameBuffer(6sample|6update|7combine|6adjust|6lookup)_/) }
          /^}/ { keep=0 }
          !keep { next }
          /^define / { print $0; next }
          / call / { sub(/^.*@/,""); sub(/\(.*/,""); print "call " $0; next }
          / = load / {print "load";next}
          /^  store / {print "store";next}
          /^  br / {print "branch " $2;next}
          /^  unreachable/ {print "unreachable";next}
          /^  ret / {print "return"}
        ' "$dir/$file.ll" > "$dir/$file.sequence"
    done
    [[ $(grep -c '^define ' "$dir/Scene.sequence") == 5 ]]
    [[ $(grep -c '^call .*FrameBuffer6update_' "$dir/Scene.sequence") == 2 ]]
    grep -q '^call llvm.trap' "$dir/Scene.sequence"
    grep -q '^store' "$dir/Scene.sequence"
    cmp "$dir/Scene.sequence" "$dir/Result.sequence"
    echo "effects: $sdk order=ok traps=present"
    compare_client FrameBuffer Tests/BufferOps.swift Tests/BufferClient.swift
done
./aurora --explain Tests/Memory.ll > "$tmp/report"
grep -q 'ordered.*local-rejected=atomic' "$tmp/report"
grep -q 'special.*local-rejected=volatile' "$tmp/report"
grep -q 'dynamic.*local-rejected=indirect-or-asm' "$tmp/report"
grep -q 'checked.*passes=split.*scope=local.*subOps=none' "$tmp/report"
grep -q 'bump.*scope=local' "$tmp/report"
AURORA_PASSES=sub ./aurora Tests/Memory.ll "$tmp/local.ll" bump
# An explicit mixed pipeline must stay bounded to local steps. Keep the
# full legacy symbol-list default strict rather than dropping steps.
AURORA_PASSES=sub,split ./aurora Tests/Memory.ll "$tmp/combined.ll" bump | grep 'partition=ok'
./aurora Tests/Memory.ll "$tmp/checked.ll" --only checked | grep 'sub=0 split=1'
grep -q 'add nsw i32' "$tmp/checked.ll"
reject() {
    if "$@"; then echo 'unexpected success' >&2; exit 1; fi
    [[ ! -e "$tmp/reject.ll" ]]
}
for f in ordered special dynamic checked; do
    if [[ $f != checked ]]; then grep -q "$f.*rejected=" "$tmp/report"; fi
    reject env AURORA_PASSES=sub ./aurora Tests/Memory.ll "$tmp/reject.ll" bump "$f"
done
reject ./aurora Tests/Memory.ll "$tmp/reject.ll" bump
for steps in sub,split,ssa sub,fla sub,wrap; do
    reject env AURORA_PASSES="$steps" ./aurora Tests/Memory.ll "$tmp/reject.ll" bump
done
echo 'buffers: rejected=8 noPartialOutput=ok'
