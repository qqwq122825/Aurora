#!/bin/bash
# Exercise the Clang pipeline, the IR path and an unaffected native build.
set -euo pipefail
export TOOLCHAINS=com.apple.dt.toolchain.XcodeDefault
cd "$(dirname "$0")"
tmp=$(mktemp -d "${TMPDIR:-/tmp}/AuroraClang.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
export AURORA_PLUGIN="$tmp/Aurora.bundle"
unset AURORA_QUERY AURORA_PASSES AURORA_SEED AURORA_SYMBOLS AURORA_RULES_FILE AURORA_ANNOTATIONS AURORA_CLANG_ANNOTATIONS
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
    echo "Clang 21: $sdk $target"
    dir="$tmp/$sdk"; mkdir "$dir"
    flags=(-target "$target" -isysroot "$(xcrun --sdk "$sdk" --show-sdk-path)" -O2)
    for file in Curve.c Pair.cpp Sensor.m; do
        name=${file%.*}
        compiler="$llvm/bin/clang"; std=-std=c17
        if [[ $file == *.cpp ]]; then compiler="$llvm/bin/clang++"; std=-std=c++17; fi
        "$compiler" "${flags[@]}" "$std" -I . -c "Tests/$file" -o "$dir/$name-plain.o"
        ./clang-module "$sdk" "$dir/$name-direct" "Tests/$file"
        ./clang-module "$sdk" "$dir/$name-ir" "Tests/$file" --ir > "$dir/$name-ir.log"
        cmp "$dir/$name-direct/Aurora.log" "$dir/$name-ir/Aurora.log"
        cp "$dir/$name-direct/Module.o" "$dir/$name-direct.o"
        cp "$dir/$name-ir/Module.o" "$dir/$name-ir.o"
    done
    [[ $(grep -c 'source=annotation' "$dir/Curve-direct/Aurora.log") == 1 ]]
    grep -q '^Aurora marked_curve sub=[1-9].*split=[1-9].*cases=[1-9].*wrap=1' "$dir/Curve-direct/Aurora.log"
    grep -q '^define internal .*@marked_curve.aurora(' "$dir/Curve-ir/Module.ll"
    grep -q 'AuroraTest.*mix.*sub=[1-9].*split=0' "$dir/Pair-direct/Aurora.log"
    [[ $(grep -c 'Sensor .*sub=[1-9].*split=0' "$dir/Sensor-direct/Aurora.log") == 2 ]]
    if grep -E 'call .*@(hikari_|llvm.annotation)' "$dir/Sensor-ir/Module.ll"; then exit 1; fi
    for mode in plain direct ir; do
        exe="$dir/client-$mode"
        xcrun --sdk "$sdk" clang "${flags[@]}" Tests/NativeClient.c "$dir/"*-"$mode.o" -lobjc -lc++ -o "$exe"
        platform=$(xcrun vtool -show-build "$exe" | awk '/platform / {print $2}')
        case "$sdk:$platform" in
            macosx:MACOS|iphonesimulator:IOSSIMULATOR|iphoneos:IOS) ;;
            *) echo "unexpected platform $platform" >&2; exit 1;;
        esac
        echo "$sdk $mode linked ($platform)"
        case "$sdk" in
            macosx) "$exe" | tee "$exe.log";;
            iphonesimulator) if [[ -n "$udid" ]]; then
                xcrun simctl spawn "$udid" "$exe" | tee "$exe.log"
            else echo '模拟器运行已跳过'; fi;;
        esac
    done
    if [[ $sdk == macosx || ( $sdk == iphonesimulator && -n $udid ) ]]; then
        grep -q 'inputs=65536 mismatch=0' "$dir/client-plain.log"
        cmp "$dir/client-plain.log" "$dir/client-direct.log"
        cmp "$dir/client-plain.log" "$dir/client-ir.log"
    fi
done
# Loading the plugin alone must not select anything. Activate explicit opt mode next.
flags=(-target "$arch-apple-macosx13.0" -isysroot "$(xcrun --sdk macosx --show-sdk-path)" -O2)
"$llvm/bin/clang" "${flags[@]}" -fpass-plugin="$AURORA_PLUGIN" -S -emit-llvm Tests/Curve.c -o "$tmp/in.ll"
if grep -q 'marked_curve.aurora' "$tmp/in.ll"; then exit 1; fi
./aurora "$tmp/in.ll" "$tmp/out.ll" --annotations
grep -q 'define internal .*@marked_curve.aurora(' "$tmp/out.ll"
for sym in original_curve plain; do
    for version in in out; do
        sed -n "/^define .*@${sym}(/,/^}/p" "$tmp/$version.ll" | sed '1d' > "$tmp/$version.body"
        test -s "$tmp/$version.body"
    done
    cmp "$tmp/in.body" "$tmp/out.body"
done
# No rewriting or deleting ordinary calls with marker-like names.
cat > "$tmp/ordinary.c" <<'C'
#include "AuroraMarkers.h"
extern unsigned hikari_sub(unsigned);
AURORA_FUNCTION(sub) unsigned use(unsigned v) { return hikari_sub(v) + 7u; }
C
./clang-module macosx "$tmp/ordinary" "$tmp/ordinary.c" --ir
grep -q 'call .*@hikari_sub(' "$tmp/ordinary/Module.ll"
reject() {
    if "$@"; then echo 'unexpected success' >&2; exit 1; fi
    [[ ! -e "$tmp/no" && ! -e "$tmp/no.ll" ]]
}
reject ./aurora "$tmp/in.ll" "$tmp/no.ll" --annotations marked_curve
reject env AURORA_PASSES=sub ./aurora "$tmp/in.ll" "$tmp/no.ll" --annotations
echo '__attribute__((annotate("aurora:unknown"))) unsigned test(unsigned x){return x+21;}' > "$tmp/bad.c"
reject ./clang-module macosx "$tmp/no" "$tmp/bad.c"
echo '__attribute__((annotate("sub"),annotate("nosub"))) unsigned test(unsigned x){return x+21;}' > "$tmp/off.c"
reject ./clang-module macosx "$tmp/no" "$tmp/off.c"
echo '__attribute__((annotate("third-party"))) unsigned test(unsigned x){return x+21;}' > "$tmp/foreign.c"
reject ./clang-module macosx "$tmp/no" "$tmp/foreign.c"
reject ./clang-module macosx "$tmp/ordinary" Tests/Curve.c
./clang-module macosx "$tmp/only" Tests/Curve.c --ir --only plain
grep -q '^Aurora plain .*wrap=0 .*ssa=1 .*source=only' "$tmp/only/Aurora.log"
[[ $(grep -c '^Aurora ' "$tmp/only/Aurora.log") == 1 ]]
if grep -q 'marked_curve.aurora' "$tmp/only/Module.ll"; then exit 1; fi
reject ./clang-module macosx "$tmp/no" Tests/Curve.c --only original_curve
reject ./clang-module macosx "$tmp/no" Tests/Curve.c --only not_a_symbol
reject ./clang-module macosx "$tmp/no" Tests/Curve.c --only plain --only marked_curve
reject ./aurora "$tmp/in.ll" "$tmp/no.ll" --only plain marked_curve
reject env AURORA_PASSES=wrap ./aurora "$tmp/in.ll" "$tmp/no.ll" --only plain
reject env AURORA_PASSES=ssa,fla ./aurora "$tmp/in.ll" "$tmp/no.ll" --only plain
echo 'clang: inert=ok veto=ok ordinaryCall=ok only=ok rejected=12 noPartialOutput=ok'

