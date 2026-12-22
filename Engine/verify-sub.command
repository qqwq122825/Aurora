#!/bin/bash
# Check selected integer opcodes, modular products and preserved flags.
set -euo pipefail
export TOOLCHAINS=com.apple.dt.toolchain.XcodeDefault
cd "$(dirname "$0")"
tmp=$(mktemp -d "${TMPDIR:-/tmp}/AuroraSub.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
export AURORA_PLUGIN="$tmp/Aurora.bundle"
unset AURORA_CALLER AURORA_ONLY AURORA_QUERY AURORA_PASSES AURORA_SEED AURORA_SYMBOLS AURORA_RULES_FILE AURORA_ANNOTATIONS AURORA_CLANG_ANNOTATIONS AURORA_FW_PROB AURORA_FW_TIMES AURORA_SPLIT_NUM AURORA_SUB_OPS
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
    "$llvm/bin/clang" "${flags[@]}" -std=c17 -I . -S -emit-llvm "$PWD/Tests/Products.c" -o "$d/plain.ll"
    ./clang-module "$sdk" "$d/plain" Tests/Products.c --plain
    ./clang-module "$sdk" "$d/single" Tests/Products.c --only weighted -mllvm -enable-subobf -sub_ops=mul --ir
    ./clang-module "$sdk" "$d/auto" Tests/Products.c -sub_ops=and --ir
    ./clang-module "$sdk" "$d/rules" Tests/Products.c --rules Tests/Products.rules --ir
    cmp "$d/auto/Module.ll" "$d/rules/Module.ll"
    grep -q '^Aurora weighted sub=1 .*subOps=mul source=only' "$d/single/Aurora.log"
    grep -q '^Aurora weighted sub=2 .*subOps=mul+xor source=rules' "$d/rules/Aurora.log"
    grep -q '^Aurora lanes sub=1 .*subOps=mul vectorSub=1 source=annotation' "$d/auto/Aurora.log"
    grep -q '^Aurora update sub=1 .*scope=local shape=ok' "$d/auto/Aurora.log"
    python3 - "$d/plain.ll" "$d/single/Module.ll" "$d/rules/Module.ll" <<'PY'
from pathlib import Path
import re, sys
def bodies(path):
    return {m[1]:m[2] for m in re.finditer(
        r'^define [^\n]*?@([^(]+)\([^\n]*\{\n(.*?)^\}', Path(path).read_text(), re.S|re.M)}
before, single, many = map(bodies, sys.argv[1:])
assert set(before) == set(single) == set(many) and len(before) == 6
assert [f for f in before if before[f] != single[f]] == ['weighted']
assert {f for f in before if before[f] != many[f]} == {'weighted','product','update','lanes'}
body = single['weighted']
assert body.count(' = sub i32 0,') == 2 and body.count(' = mul i32') == 1
for op in ['xor', 'add']:
    assert body.count(' = '+op+' i32') == before['weighted'].count(' = '+op+' i32') == 1
assert many['weighted'].count(' = xor i32') == 3
assert many['update'].count('load i32') == many['update'].count('store i32') == 1
PY
    for mode in plain single auto rules; do
        exe="$d/test-$mode"
        xcrun --sdk "$sdk" clang "${flags[@]}" Tests/ProductClient.c "$d/$mode/Module.o" -o "$exe"
        echo "$sdk $mode linked"
        case "$sdk" in
            macosx) "$exe" >"$exe.log";;
            iphonesimulator)
                if [[ -z $udid ]]; then echo '模拟器运行已跳过'; continue; fi
                xcrun simctl spawn "$udid" "$exe" >"$exe.log";;
            iphoneos) continue;;
        esac
        grep 'products samples=65536 edges=49 lanes=4 store=ok veto=ok neighbor=ok mismatch=0' "$exe.log"
        cmp "$d/test-plain.log" "$exe.log"
    done
done

src=Tests/ProductFlags.ll
./aurora --explain "$src" >"$tmp/query"
grep -q '^mixed.*subOps=mul+xor' "$tmp/query"
grep -q '^checked.*subOps=none' "$tmp/query"
grep -q '^real.*subOps=none' "$tmp/query"
./aurora --explain "$tmp/macosx/plain.ll" | grep '^stable.*subOps=none'
AURORA_PASSES=sub ./aurora "$src" "$tmp/flags.ll" -sub_ops=mul mixed mixedVector wide narrow
for term in 'mul nsw i32' 'mul nuw i32' 'mul nsw <4 x i32>' 'mul nuw <4 x i32>' 'mul nuw nsw i32' 'fmul double' 'xor i32'; do
    grep -Fq "$term" "$tmp/flags.ll"
done
[[ $(grep -c 'sub i8 0,' "$tmp/flags.ll") == 2 && $(grep -c 'sub i128 0,' "$tmp/flags.ll") == 2 ]]
for file in "$src" "$tmp/flags.ll"; do
    xcrun clang -O2 -Wno-override-module -Xclang -disable-llvm-passes -c -x ir "$file" -o "$tmp/flags.o"
    xcrun clang -O2 Tests/ProductWidths.c "$tmp/flags.o" -o "$tmp/widths"
    "$tmp/widths"
done

# A product-only function is a legal --only target without any profile.
./aurora "$tmp/macosx/plain.ll" "$tmp/default.ll" --only product
cat >"$tmp/all.ll" <<'IR'
define i32 @six(i32 %a, i32 %b) {
  %x = add i32 %a, %b
  %y = sub i32 %x, %a
  %z = mul i32 %y, %a
  %u = and i32 %z, %b
  %v = or i32 %u, %a
  %w = xor i32 %v, %b
  ret i32 %w
}
IR
for op in add sub mul and or xor; do
    ./aurora "$tmp/all.ll" "$tmp/$op.ll" -enable-subobf "-sub_ops=$op" --only six >"$tmp/$op.log"
    grep -q "^Aurora six sub=1 .*subOps=$op source=only" "$tmp/$op.log"
done
./aurora "$tmp/all.ll" "$tmp/six.ll" -enable-subobf -sub_ops=xor+add+and+mul+or+sub --only six | grep '^Aurora six sub=6 .*subOps=add+sub+mul+and+or+xor source=only'

reject() {
    if ./aurora "$1" "$tmp/rejected.ll" "${@:2}" >"$tmp/out" 2>"$tmp/err"; then exit 1; fi
    [[ ! -e "$tmp/rejected.ll" && -s "$tmp/err" ]]
}
for op in '' bogus 'mul+' '+xor' 'mul++xor' 'or+or' 'ADD'; do
    reject "$src" "-sub_ops=$op" --only mixed
done
reject "$src" -sub_ops=mul -sub_ops=xor --only mixed
reject "$src" -enable-splitobf -sub_ops=mul --only mixed
reject "$src" -sub_ops=mul --only checked
reject "$src" -sub_ops=mul --only real
reject "$tmp/macosx/plain.ll" -sub_ops=mul --only stable
grep -q 'negative annotation' "$tmp/err"
for rule in 'sub,sub_ops=mul,sub_ops=xor mixed' 'sub,sub_ops=mul checked' 'split,sub_ops=mul mixed'; do
    printf 'sub,sub_ops=mul wide\n%s\n' "$rule" >"$tmp/bad.rules"
    reject "$src" --rules "$tmp/bad.rules"
    [[ ! -s "$tmp/out" ]]
done
echo 'PASS sub: ops=6 single=1 profile=4 flags=ok veto=ok rejects=15 noPartialOutput=ok'
