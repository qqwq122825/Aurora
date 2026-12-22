#!/bin/bash
# Exercise the Clang pipeline, the IR path and an unaffected native build.
set -euo pipefail
export TOOLCHAINS=com.apple.dt.toolchain.XcodeDefault
cd "$(dirname "$0")"
tmp=$(mktemp -d "${TMPDIR:-/tmp}/AuroraClang.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
export AURORA_PLUGIN="$tmp/Aurora.bundle"
unset AURORA_ONLY AURORA_QUERY AURORA_PASSES AURORA_SEED AURORA_SYMBOLS AURORA_RULES_FILE AURORA_ANNOTATIONS AURORA_CLANG_ANNOTATIONS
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
        for mode in rules saved; do
            args=(--rules "Tests/$name.rules")
            if [[ $mode == saved ]]; then args+=(--ir); fi
            ./clang-module "$sdk" "$dir/$name-$mode" "Tests/$file" "${args[@]}"
            cp "$dir/$name-$mode/Module.o" "$dir/$name-$mode.o"
        done
        cmp "$dir/$name-rules/Aurora.log" "$dir/$name-saved/Aurora.log"
    done
    [[ $(grep -c 'source=annotation' "$dir/Curve-direct/Aurora.log") == 1 ]]
    grep -q '^Aurora marked_curve sub=[1-9].*split=[1-9].*cases=[1-9].*wrap=1' "$dir/Curve-direct/Aurora.log"
    grep -q '^define internal .*@marked_curve.aurora(' "$dir/Curve-ir/Module.ll"
    grep -q 'AuroraTest.*mix.*sub=[1-9].*split=0' "$dir/Pair-direct/Aurora.log"
    [[ $(grep -c 'Sensor .*sub=[1-9].*split=0' "$dir/Sensor-direct/Aurora.log") == 2 ]]
    if grep -E 'call .*@(hikari_|llvm.annotation)' "$dir/Sensor-ir/Module.ll"; then exit 1; fi
    [[ $(grep -c 'source=rules' "$dir/Curve-rules/Aurora.log") == 2 ]]
    grep -q '^Aurora marked_curve sub=[1-9].*split=0 cases=0 .*wrap=0' "$dir/Curve-rules/Aurora.log"
    grep -q '^Aurora plain sub=[1-9]' "$dir/Curve-rules/Aurora.log"
    grep -q 'mix.*sub=[1-9].*split=0.*source=rules' "$dir/Pair-rules/Aurora.log"
    [[ $(grep -c 'source=rules' "$dir/Sensor-rules/Aurora.log") == 1 ]]
    grep -Fq '+[Sensor level:]' "$dir/Sensor-rules/Aurora.log"
    # The non-selected method keeps its marker as well as its arithmetic.
    "$llvm/bin/clang" "${flags[@]}" -std=c17 -I . -S -emit-llvm "$PWD/Tests/Sensor.m" -o "$dir/before.ll"
    for version in before Sensor-saved/Module; do
        sed -n '/^define .*Sensor offset:/,/^}/p' "$dir/$version.ll" > "$dir/$version.body"
        grep -q 'call .*@llvm.annotation' "$dir/$version.body"
    done
    cmp "$dir/before.body" "$dir/Sensor-saved/Module.body"
    for mode in plain direct ir rules saved; do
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
        cmp "$dir/client-plain.log" "$dir/client-rules.log"
        cmp "$dir/client-plain.log" "$dir/client-saved.log"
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
# Verify the actual diagnostic, not merely any failure. A late veto must
# not publish the earlier valid rule or report it as applied.
vetoes=0
veto() {
    if "$@" > "$tmp/veto.out" 2> "$tmp/veto.err"; then exit 1; fi
    grep -q 'conflicts with a negative annotation' "$tmp/veto.err"
    if grep -q '^Aurora ' "$tmp/veto.out" "$tmp/veto.err"; then exit 1; fi
    [[ ! -e "$tmp/no" && ! -e "$tmp/no.ll" ]]
    vetoes=$((vetoes+1))
}
printf 'sub plain\nsub original_curve\n' > "$tmp/late veto.rules"
veto env AURORA_PASSES=sub ./aurora "$tmp/in.ll" "$tmp/no.ll" plain original_curve
veto ./aurora "$tmp/in.ll" "$tmp/no.ll" --rules "$tmp/late veto.rules"
veto ./clang-module macosx "$tmp/no" Tests/Curve.c --rules "$tmp/late veto.rules"
veto ./clang-module macosx "$tmp/no" Tests/Curve.c --ir --rules "$tmp/late veto.rules"
veto env AURORA_PASSES=split ./clang-module macosx "$tmp/no" Tests/Sensor.m --only '+[Sensor level:]'
printf 'split +[Sensor level:]\n' > "$tmp/sensor.rules"
veto ./clang-module macosx "$tmp/no" Tests/Sensor.m --rules "$tmp/sensor.rules"
printf 'split _ZN10AuroraTest3mixEjj\n' > "$tmp/pair.rules"
veto ./clang-module macosx "$tmp/no" Tests/Pair.cpp --rules "$tmp/pair.rules"
cat > "$tmp/flags.c" <<'C'
__attribute__((annotate("nofla"), annotate("nofw"), annotate("nostrenc")))
unsigned blocked(unsigned x) { return x + 3u; }
C
for op in fla ssa wrap; do
    echo "$op blocked" > "$tmp/flag.rules"
    veto ./clang-module macosx "$tmp/no" "$tmp/flags.c" --rules "$tmp/flag.rules"
done
echo 'sub blocked' > "$tmp/flag.rules"
./clang-module macosx "$tmp/allowed" "$tmp/flags.c" --rules "$tmp/flag.rules"
./clang-module macosx "$tmp/method" Tests/Sensor.m --only '+[Sensor offset:]' --ir
[[ $(grep -c 'source=only' "$tmp/method/Aurora.log") == 1 ]]
grep -Fq '+[Sensor offset:]' "$tmp/method/Aurora.log"
reject ./clang-module macosx "$tmp/no" Tests/Sensor.m --only 'offset:'
reject ./clang-module macosx "$tmp/no" Tests/Curve.c --rules Tests/Curve.rules --only plain
reject ./clang-module macosx "$tmp/no" Tests/Curve.c --only plain --rules Tests/Curve.rules
reject ./clang-module macosx "$tmp/no" Tests/Curve.c --rules Tests/Curve.rules --rules Tests/Curve.rules
reject env AURORA_PASSES=sub ./clang-module macosx "$tmp/no" Tests/Curve.c --rules Tests/Curve.rules
echo '__attribute__((annotate("sub"),annotate("strenc"))) unsigned f(unsigned x){return x+1u;}' > "$tmp/mixed.c"
reject ./clang-module macosx "$tmp/no" "$tmp/mixed.c"
# Two definitions with colliding printable names are never a unique match.
cat > "$tmp/collision.ll" <<'IR'
define i32 @"+[Sensor offset:]"(i32 %x) {
  %v = add i32 %x, 1
  ret i32 %v
}
define i32 @"\01+[Sensor offset:]"(i32 %x) {
  %v = add i32 %x, 2
  ret i32 %v
}
IR
"$llvm/bin/opt" -passes=verify -disable-output "$tmp/collision.ll"
reject ./aurora "$tmp/collision.ll" "$tmp/no.ll" --only '+[Sensor offset:]'
# In automatic mode, a fully vetoed method keeps its marker calls in IR.
sed '/AURORA_METHOD(sub);/a\
    AURORA_METHOD(nosub);
' Tests/Sensor.m > "$tmp/disabled.m"
./clang-module macosx "$tmp/disabled" "$tmp/disabled.m" --ir
[[ $(grep -c 'source=annotation' "$tmp/disabled/Aurora.log") == 1 ]]
grep -Fq '+[Sensor level:]' "$tmp/disabled/Aurora.log"
[[ $(sed -n '/^define .*Sensor offset:/,/^}/p' "$tmp/disabled/Module.ll" | grep -c 'call .*@llvm.annotation') == 2 ]]
[[ $vetoes == 10 ]]
echo "clang: inert=ok veto=ok ordinaryCall=ok only=ok rules=ok vetoes=$vetoes noPartialOutput=ok"
