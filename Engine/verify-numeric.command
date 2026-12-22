#!/bin/bash
# Verify the same client against native Swift and the transformed library.
set -euo pipefail
export TOOLCHAINS=com.apple.dt.toolchain.XcodeDefault
cd "$(dirname "$0")"
tmp=$(mktemp -d "${TMPDIR:-/tmp}/AuroraNumeric.XXXXXXXX")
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
    ./swift-module "$sdk" Palette "$dir" Tests/Metrics.swift --rules Tests/Palette.rules | tee "$tmp/$sdk.stats"
    [[ $(grep -c '^Aurora ' "$tmp/$sdk.stats") == 8 ]]
    grep 'warmth' "$tmp/$sdk.stats" | grep -q 'cases=0 .*wrap=1'
    grep 'sumPixels' "$tmp/$sdk.stats" | grep -q 'wrap=0'
    grep 'channels' "$tmp/$sdk.stats" | grep -q 'split=0 cases=0 .*wrap=0'
    # The standard signed '+' operation must still contain a checked path.
    for file in Scene Result; do
        grep -q 'call void @llvm.trap(' "$dir/$file.ll"
        grep -q 'call .*@llvm.sadd.with.overflow' "$dir/$file.ll"
    done
    compare_client Palette Tests/Metrics.swift Tests/NumericClient.swift
done

ir="$tmp/macosx/Scene.ll"
./aurora --explain Tests/Integer.ll | grep -q 'memory.*rejected=load'
reject() {
    printf '%s\n' "$1" > "$tmp/bad.rules"
    if ./aurora "$ir" "$tmp/no.ll" --rules "$tmp/bad.rules"; then exit 1; fi
    [[ ! -e "$tmp/no.ll" ]]
}
first=$(sed -n '2p' Tests/Palette.rules)
reject '# empty'
reject 'wrap'
reject "$first
$first"
reject "$first
wrap missing"
reject "unknown ${first#* }"
reject "wrap,wrap ${first#* }"
reject "sub ${first#* }"
AURORA_PASSES=wrap reject "$first"
echo 'numeric: rulesRejected=8 unsupportedLoad=ok trapIR=present'
