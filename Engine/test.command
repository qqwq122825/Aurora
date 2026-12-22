#!/bin/bash
set -euo pipefail
export TOOLCHAINS=com.apple.dt.toolchain.XcodeDefault
cd "$(dirname "$0")"
tmp=$(mktemp -d "${TMPDIR:-/tmp}/AuroraTests.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
export AURORA_PLUGIN="$tmp/Aurora.bundle"
unset AURORA_PASSES AURORA_SEED
./aurora --build "$AURORA_PLUGIN"
src=Tests/Integer.ll
compile_run() {
    xcrun clang -O2 -Wno-override-module -Xclang -disable-llvm-passes -c -x ir "$1" -o "$tmp/code.o"
    xcrun clang Tests/Check.c "$tmp/code.o" -o "$tmp/test"
    "$tmp/test"
}
compile_run "$src"
./aurora --list "$src"
for step in sub split fla wrap sub,split,fla,wrap sub,split,ssa; do
    echo "passes=$step"
    names=(curve series)
    if [[ $step == split ]]; then names=(series); fi
    AURORA_PASSES=$step ./aurora "$src" "$tmp/$step.ll" "${names[@]}"
    compile_run "$tmp/$step.ll"
done
./aurora "$src" "$tmp/repeat.ll" curve series
cmp "$tmp/sub,split,fla,wrap.ll" "$tmp/repeat.ll"
grep -q 'add nuw nsw i32' "$tmp/repeat.ll"
grep -q 'define i32 @untouched(' "$tmp/repeat.ll"
grep -q 'aurora.dispatch' "$tmp/repeat.ll"
AURORA_SEED=42 ./aurora "$src" "$tmp/other.ll" curve series
if cmp -s "$tmp/repeat.ll" "$tmp/other.ll"; then exit 1; fi
compile_run "$tmp/other.ll"
reject() {
    if "$@"; then echo 'unexpected success' >&2; exit 1; fi
    [[ ! -e "$tmp/reject.ll" ]]
}
reject ./aurora "$src" "$tmp/reject.ll" curve absent
reject ./aurora "$src" "$tmp/reject.ll" memory
reject ./aurora "$src" "$tmp/reject.ll" series series
reject env AURORA_SEED=4294967296 ./aurora "$src" "$tmp/reject.ll" curve
reject env AURORA_PASSES=unknown ./aurora "$src" "$tmp/reject.ll" curve
reject ./aurora "$src" "$tmp/repeat.ll" curve
cmp "$tmp/sub,split,fla,wrap.ll" "$tmp/repeat.ll"
echo 'seed=ok invalidInputs=6 rejected=6 overwrite=blocked'
