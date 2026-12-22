#!/bin/bash
# Test old marker declarations directly, without preprocessor substitutions.
set -euo pipefail
cd "$(dirname "$0")"
export TOOLCHAINS=com.apple.dt.toolchain.XcodeDefault
tmp=$(mktemp -d "${TMPDIR:-/tmp}/AuroraMethods.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
unset AURORA_SEED AURORA_PASSES AURORA_ONLY AURORA_RULES_FILE AURORA_ANNOTATIONS
export AURORA_PLUGIN="$tmp/Aurora.bundle"
./aurora --build "$AURORA_PLUGIN"
arch=$(uname -m)
udid=$(xcrun simctl list devices booted | awk '/^-- / { ios=($2=="iOS") } ios && /[(]Booted[)]/ && !seen {gsub(/[()]/,"",$(NF-1)); print $(NF-1);seen=1}')
reserve=sub,split,fla,fw,nosub,nosplit
for sdk in macosx iphonesimulator iphoneos; do
    case "$sdk" in
        macosx) target="$arch-apple-macosx13.0";;
        iphonesimulator) target="$arch-apple-ios16.0-simulator";;
        iphoneos) target=arm64-apple-ios16.0;;
    esac
    for ext in m mm; do
        dir="$tmp/$sdk $ext"
        mkdir "$dir"
        src="$dir/Legacy Methods.$ext"
        cp Tests/LegacyMethods.m "$src"
        echo "methods: $sdk .$ext"
        ./clang-module "$sdk" "$dir/early" "$src" --hikari-methods "$reserve" \
            --before-inline > "$dir/list" 2>"$dir/scan.log"
        cmp "$dir/list" "$dir/early/Functions.txt"
        grep -qx 'hikari-methods: calls=9 flags=6 mode=before-inline' "$dir/scan.log"
        grep -F '+[LegacySensor original:]' "$dir/list" | grep -q 'sourceSteps=none[[:space:]]excluded=nosub$'
        grep -F '+[LegacySensor offset:]' "$dir/list" | grep -q 'sourceSteps=sub,fw[[:space:]]excluded=nosplit$'
        grep -F '+[LegacySensor business:]' "$dir/list" | grep -q 'alwaysInline=no$'
        grep -q 'call .*@hikari_nofw(' "$dir/early/Module.ll"
        grep -q 'call .*@hikari_other(' "$dir/early/Module.ll"
        [[ ! -e "$dir/early/Module.o" ]]
        xcrun --sdk "$sdk" clang -target "$target" -O2 -c "$src" -o "$dir/stock.o"
        for mode in stock plain direct saved only rules; do
            extra=(-target "$target")
            args=(--hikari-methods "$reserve")
            case "$mode" in
                stock) extra+=(-DREFERENCE);;
                plain) args+=(--plain);;
                saved) args+=(--ir);;
                only) args+=(--ir --only '+[LegacySensor level:]');;
                rules) args+=(--ir --rules Tests/LegacyMethods.rules);;
            esac
            if [[ $mode != stock ]]; then
                ./clang-module "$sdk" "$dir/$mode" "$src" "${args[@]}" > "$dir/$mode.log"
                grep -q '^hikari-methods: calls=9 flags=6 ' "$dir/$mode.log"
                cp "$dir/$mode/Module.o" "$dir/$mode.o"
                cmp "$src" Tests/LegacyMethods.m
            fi
            xcrun nm -u "$dir/$mode.o" > "$dir/$mode.symbols"
            grep -qx '_hikari_nofw' "$dir/$mode.symbols"
            grep -qx '_hikari_other' "$dir/$mode.symbols"
            if [[ $mode != stock ]]; then
                [[ $(grep -c '^_hikari_' "$dir/$mode.symbols") == 2 ]]
            else
                [[ $(grep -c '^_hikari_' "$dir/$mode.symbols") == 8 ]]
            fi
            exe="$dir/$mode-client"
            xcrun --sdk "$sdk" clang "${extra[@]}" -O2 Tests/LegacyClient.c "$dir/$mode.o" -lobjc -lc++ -o "$exe"
            case "$sdk" in
                macosx) "$exe" | tee "$exe.log";;
                iphonesimulator)
                    if [[ -z $udid ]]; then echo 'simulator: link only'; continue; fi
                    xcrun simctl spawn "$udid" "$exe" | tee "$exe.log";;
                iphoneos)
                    xcrun vtool -show-build "$exe" | grep -q 'platform IOS$'
                    echo "legacy: $mode linked (IOS)"; continue;;
            esac
            grep -qx 'legacy inputs=65536 mismatch=0 ordinaryCalls=65536' "$exe.log"
            cmp "$dir/stock-client.log" "$exe.log"
        done
        cmp "$dir/direct/Aurora.log" "$dir/saved/Aurora.log"
        [[ $(grep -c '^Aurora ' "$dir/direct.log") == 2 ]]
        grep -q 'level:.*sub=[1-9].*split=[1-9].*cases=[1-9].*source=annotation' "$dir/direct.log"
        grep -q 'offset:.*sub=[1-9].*split=0.*wrap=1' "$dir/direct.log"
        [[ $(grep -c '^Aurora ' "$dir/only.log") == 1 ]]
        grep -q 'level:.*wrap=0 .*source=only' "$dir/only.log"
        [[ $(grep -c '^Aurora ' "$dir/rules.log") == 1 ]]
        grep -q 'offset:.*sub=[1-9].*split=0.*wrap=0 .*source=rules' "$dir/rules.log"
        grep -Fq "source_filename = \"$src\"" "$dir/saved/Module.ll"
        if grep -q '\.aurora"' "$dir/only/Module.ll"; then exit 1; fi
        echo "legacy: markers=9 source=unchanged ordinary=2 methods=2 single=1"
    done
done

# A real SDK import and a class with an instance method. The original
# filename must be visible to __FILE__ despite the temporary overlay.
for mode in plain automatic; do
    args=(--hikari-methods sub,fla,nofla,fw,nofw)
    if [[ $mode == plain ]]; then args+=(--plain); else args+=(--ir); fi
    dir="$tmp/Foundation-$mode"
    ./clang-module macosx "$dir" Tests/LegacyFoundation.m "${args[@]}" > "$tmp/$mode.log"
    if [[ $mode == automatic ]]; then
        grep -q 'DeviceReading read:.*sub=1 split=0 cases=0 .*wrap=0' "$dir/Aurora.log"
    fi
    xcrun --sdk macosx clang -target "$arch-apple-macosx13.0" "$dir/Module.o" -framework Foundation -o "$dir/client"
    "$dir/client" | tee "$dir/result"
    grep -qx 'legacy foundation inputs=65536 mismatch=0 filename=ok instance=ok' "$dir/result"
done
cmp "$tmp/Foundation-plain/result" "$tmp/Foundation-automatic/result"

count=0
reject() {
    local reason=$1; shift
    if ./clang-module macosx "$tmp/no" "$@" > "$tmp/out" 2> "$tmp/err"; then
        echo 'unexpected success' >&2; exit 1
    fi
    grep -Fq "$reason" "$tmp/err" || { cat "$tmp/err" >&2; exit 1; }
    test ! -e "$tmp/no"
    count=$((count+1))
}
src=Tests/LegacyMethods.m
reject 'no recognized function markers' "$src"
reject 'negative annotation' "$src" --hikari-methods "$reserve" --only '+[LegacySensor original:]'
reject 'use distinct' "$src" --hikari-methods sub,sub
reject 'use distinct' "$src" --hikari-methods fake
reject 'no matching method call' "$src" --hikari-methods nofla
reject 'requires a .m or .mm' Tests/Curve.c --hikari-methods sub
reject 'usage:' "$src" --hikari-methods sub --hikari-methods split
# Legal Objective-C, but not unambiguous standalone method markers.
bad() {
    local reason=$1 text=$2
    printf '%s\n' "$text" > "$tmp/bad.m"
    reject "$reason" "$tmp/bad.m" --hikari-methods sub
}
bad 'global extern void' 'void hikari_sub(void) {}'
bad 'global extern void' 'extern unsigned hikari_sub(unsigned);'
bad 'standalone direct call' 'extern void hikari_sub(void); void ordinary(void) { hikari_sub(); }'
bad 'standalone direct call' 'extern void hikari_sub(void); void (*p)(void) = hikari_sub;'
sed 's/    hikari_sub();/    if (value) hikari_sub();/' "$src" > "$tmp/condition.m"
reject 'standalone direct call' "$tmp/condition.m" --hikari-methods sub
{ echo '#define CALL_MARKER() hikari_sub()'; sed 's/    hikari_sub();/    CALL_MARKER();/' "$src"; } > "$tmp/macro.m"
reject 'spelled directly' "$tmp/macro.m" --hikari-methods sub
[[ $count == 13 ]]
echo "legacy: rejected=$count noPartialOutput=ok"

# Exclusions for unavailable passes never request work. Exercise the legacy
# ABI, the header aliases and a complete query without emitting any objects.
all=sub,nosub,split,nosplit,nofla,nofw,nobcf,nofco,noindibr,nostrenc
llvm=${LLVM_ROOT:-/opt/homebrew/opt/llvm@21}
fixture=Tests/Exclusions.m
for ext in m mm; do
    prefix="$tmp/scan-$ext"
    cp "$fixture" "$prefix.$ext"
    { echo '#define USE_AURORA_MACROS'; cat "$fixture"; } >"$prefix-macro.$ext"
    ./clang-module macosx "$prefix" "$prefix.$ext" --hikari-methods "$all" --explain >"$prefix.txt"
    ./clang-module macosx "$prefix-macro" "$prefix-macro.$ext" --explain >"$prefix-macro.txt"
    ./clang-module macosx "$prefix-early" "$prefix.$ext" --hikari-methods "$all" \
        --before-inline >"$prefix-early.txt"
    ./clang-module macosx "$prefix-early-macro" "$prefix-macro.$ext" \
        --before-inline >"$prefix-early-macro.txt"
    cmp "$prefix-early.txt" "$prefix-early-macro.txt"
    grep -F '+[Gauge read:]' "$prefix-early.txt" | grep -q 'inactiveExclusions=nobcf,nofco,noindibr,nostrenc$'
    early="$prefix-early/Module.ll"
    "$llvm/bin/opt" -S -passes=verify "$early" -o "$prefix-early.before"
    "$llvm/bin/opt" -S -load-pass-plugin="$AURORA_PLUGIN" \
        -passes=verify,aurora-before-inline,verify "$early" -o "$prefix-early.after" >"$prefix-early.query"
    cmp "$prefix-early.before" "$prefix-early.after"
    cmp "$prefix-early.query" "$prefix-early.txt"
    cmp "$prefix.txt" "$prefix/Functions.txt"
    cmp "$prefix.txt" "$prefix-macro.txt"
    [[ ! -e "$prefix/Module.o" ]]
    grep -F '+[Gauge read:]' "$prefix.txt" | grep -q 'sourceSteps=sub[[:space:]]excluded=nosplit,nofla,nofw[[:space:]]inactiveExclusions=nobcf,nofco,noindibr,nostrenc'
    grep -F '+[Gauge fixed:]' "$prefix.txt" | grep -q 'sourceSteps=none[[:space:]]excluded=nosub'
    grep -F '+[Gauge idle:]' "$prefix.txt" | grep -q 'sourceSteps=none[[:space:]]inactiveExclusions=nobcf'
    # Serialize the result of the query pass and compare to plain opt output.
    ir="$prefix/Module.ll"
    "$llvm/bin/opt" -S -passes=verify "$ir" -o "$prefix.before"
    AURORA_QUERY=explain "$llvm/bin/opt" -S -load-pass-plugin="$AURORA_PLUGIN" \
        -passes=verify,aurora,verify "$ir" -o "$prefix.after" >"$prefix.query"
    cmp "$prefix.before" "$prefix.after"
    cmp "$prefix.query" "$prefix.txt"
    grep -q 'call .*@llvm.annotation' "$prefix.after"
    xcrun clang -O2 -c "$prefix.$ext" -o "$prefix-stock.o"
    for mode in stock single macro auto; do
        flags=(-O2)
        obj="$prefix-stock.o"
        if [[ $mode == stock ]]; then
            flags=(-O2 -DREFERENCE)
        else
            args=(--hikari-methods "$all")
            src="$prefix.$ext"
            if [[ $mode == macro ]]; then args=(); src="$prefix-macro.$ext"; fi
            if [[ $mode != auto ]]; then args+=(--only '+[Gauge read:]' --from-markers); fi
            ./clang-module macosx "$prefix-$mode-build" "$src" "${args[@]}" --ir >"$prefix-$mode.log"
            [[ $(grep -c '^Aurora .* source=' "$prefix-$mode.log") == 1 ]]
            grep -q 'Gauge read:.*sub=2 split=0 cases=0 .*wrap=0' "$prefix-$mode.log"
            obj="$prefix-$mode-build/Module.o"
            xcrun nm -u "$obj" >"$prefix-$mode.undefined"
            if grep -q 'hikari_' "$prefix-$mode.undefined"; then exit 1; fi
        fi
        xcrun clang "${flags[@]}" Tests/ExclusionsClient.c "$obj" -lobjc -lc++ -o "$prefix-$mode-client"
        "$prefix-$mode-client" >"$prefix-$mode.result"
        grep -x 'exclusions inputs=65536 mismatch=0 fixed=ok idle=ok' "$prefix-$mode.result"
        cmp "$prefix-stock.result" "$prefix-$mode.result"
    done
    cmp "$prefix.$ext" "$fixture"
done
for step in bcf fco indibr strenc; do
    echo "__attribute__((annotate(\"$step\"))) unsigned marked(unsigned x) { return x + 1u; }" >"$tmp/unsupported.c"
    ./clang-module macosx "$tmp/check-$step" "$tmp/unsupported.c" --explain | grep -q "unsupported=$step"
    ./clang-module macosx "$tmp/early-$step" "$tmp/unsupported.c" --before-inline | grep -q "unsupported=$step"
    reject 'unsupported flag:' "$tmp/unsupported.c" --only marked
    reject 'unsupported method markers' "$fixture" --hikari-methods "$step"
done
reject 'no active markers' "$fixture" --hikari-methods "$all" --from-markers --only '+[Gauge idle:]'
reject 'negative annotation' "$fixture" --hikari-methods "$all" --only '+[Gauge fixed:]'
[[ $count == 23 ]]
echo 'exclusions: PASS query=unchanged legacy=ok macro=ok rejected=10'

# Reverse flags are local to one definition, including across redeclarations.
# An unsupported positive must remain an error unless explicitly vetoed.
for ext in c cpp m mm; do
    unit="$tmp/reverse.$ext"
    cp Tests/Reverse.c "$unit"
    for phase in before-inline explain; do
        ./clang-module macosx "$tmp/reverse-$ext-$phase" "$unit" "--$phase" >"$unit.$phase"
        grep '^opted_out[[:space:]]' "$unit.$phase" |
            grep -q 'sourceSteps=none[[:space:]]excluded=nosub.*cancelled=bcf,fco,indibr,strenc'
        if grep -q 'unsupported=' "$unit.$phase"; then exit 1; fi
    done
    ./clang-module macosx "$tmp/reverse-$ext" "$unit" --single-marked --ir >"$unit.log"
    [[ $(grep -c '^Aurora .* source=' "$unit.log") == 1 ]]
    grep -q '^Aurora selected .* selection=single-marked profile=markers source=only$' "$unit.log"
    reject 'negative annotation' "$unit" --only opted_out -enable-subobf
    reject 'no active markers' "$unit" --only opted_out --from-markers
    for step in bcf fco indibr strenc; do
        # Move the veto to a peer, rather than deleting it from the module.
        sed -e "s/\"no$step\"/\"neutral\"/" \
            -e "s/^unsigned selected/__attribute__((annotate(\"no$step\"))) unsigned selected/" \
            "$unit" > "$tmp/wrong.$ext"
        reject "unsupported flag: $step" "$tmp/wrong.$ext" --single-marked
    done
done
[[ $count == 47 ]]
echo 'reverse: PASS languages=4 stages=2 single=4 rejected=24'

# Opt-in ARC must reach both the AST overlay and every source compiler.
for ext in m mm; do
    src="$tmp/Arc Meter.$ext"
    cp Tests/ArcMeter.m "$src"
    options=(--objc-arc --hikari-methods sub,nosplit)
    ./clang-module macosx "$tmp/arc-scan-$ext" "$src" "${options[@]}" --explain > "$tmp/arc.txt"
    ./clang-module macosx "$tmp/arc-early-$ext" "$src" "${options[@]}" --before-inline >"$tmp/arc-early.txt"
    grep -F -- '-[ArcMeter read:]' "$tmp/arc-early.txt" | grep -q 'sourceSteps=sub[[:space:]]excluded=nosplit$'
    cmp "$tmp/arc.txt" "$tmp/arc-scan-$ext/Functions.txt"
    grep -F 'sourceSteps=sub' "$tmp/arc.txt" | grep -Fq -- '-[ArcMeter read:]'
    for mode in stock plain only; do
        dir="$tmp/arc-$ext-$mode"
        if [[ $mode == stock ]]; then
            mkdir "$dir"
            xcrun clang -O2 -fobjc-arc -c "$src" -o "$dir/Module.o"
            args=(-O2 -DREFERENCE)
        else
            args=(--plain)
            if [[ $mode == only ]]; then
                args=(--only '-[ArcMeter read:]' --from-markers --ir)
            fi
            ./clang-module macosx "$dir" "$src" "${options[@]}" "${args[@]}" > "$tmp/arc.log"
            if [[ $mode == only ]]; then
                [[ $(grep -c '^Aurora ' "$dir/Aurora.log") == 1 ]]
                grep -q 'ArcMeter read:.*profile=markers source=only' "$dir/Aurora.log"
            fi
            args=(-O2)
        fi
        xcrun clang -fobjc-arc "${args[@]}" Tests/ArcClient.m "$dir/Module.o" -lc++ -framework Foundation -o "$dir/client"
        "$dir/client" | tee "$dir/result"
        grep -qx 'arc inputs=65536 mismatch=0 neighbor=ok weak=nil releases=16' "$dir/result"
        cmp "$tmp/arc-$ext-stock/result" "$dir/result"
    done
    cmp "$src" Tests/ArcMeter.m
done
reject 'usage:' Tests/Partition.c --objc-arc
reject 'usage:' Tests/ArcMeter.m --objc-arc --objc-arc
reject 'ArcMeter requires Objective-C ARC' Tests/ArcMeter.m --hikari-methods sub,nosplit --plain
echo 'arc: PASS languages=2 reference=ok plain=ok single=ok rejected=3'

# The intrinsic in the unreachable branch exists in the frontend IR but
# disappears under -O2. That must not turn an excluded method into a target.
echo 'sub +[Guarded count:]' > "$tmp/veto.rules"
for ext in m mm; do
    src="$tmp/Guarded.$ext"
    cp Tests/Veto.m "$src"
    ./clang-module macosx "$tmp/early-$ext" "$src" --before-inline >/dev/null
    ./clang-module macosx "$tmp/late-$ext" "$src" --explain >/dev/null
    grep -F '+[Guarded count:]' "$tmp/early-$ext/Functions.txt" | grep -q 'sourceSteps=none[[:space:]]excluded=nosub$'
    grep -F '+[Guarded count:]' "$tmp/late-$ext/Functions.txt" | grep -q 'sourceSteps=sub$'
    grep -q 'aurora:nosub' "$tmp/early-$ext/Module.ll"
    if grep -q 'aurora:nosub' "$tmp/late-$ext/Module.ll"; then exit 1; fi
    why='negative annotation changed during optimization'
    reject "$why" "$src" --only '+[Guarded count:]'
    reject "$why" "$src" --only '+[Guarded count:]' --from-markers
    reject "$why" "$src" --rules "$tmp/veto.rules"
    reject "$why" "$src"
    ./clang-module macosx "$tmp/other-$ext" "$src" --only '+[Guarded other:]' \
        --from-markers --ir > "$tmp/ok-$ext"
    grep -q 'Guarded other:.*vetoChecked=1 .*source=only' "$tmp/ok-$ext"
    cmp "$src" Tests/Veto.m
done
if ../Aurora.command --audit "$tmp/no" --source Tests/Veto.m --only '+[Guarded count:]' \
    --from-markers >"$tmp/out" 2>"$tmp/err"; then exit 1; fi
grep -Fq "$why" "$tmp/err"
test ! -e "$tmp/no"
xcrun --sdk macosx clang -O2 Tests/VetoClient.c "$tmp/other-m/Module.o" -lobjc -o "$tmp/veto-client"
"$tmp/veto-client" | grep -x 'veto inputs=65536 mismatch=0'
echo 'veto: PASS languages=2 rejected=9 neighbor=ok noPartialOutput=ok'
reject 'use distinct' Tests/LegacyMethods.m --before-inline --hikari-methods sub,sub
reject 'standalone direct call' "$tmp/condition.m" --hikari-methods sub --before-inline
reject 'usage:' Tests/LegacyMethods.m --hikari-methods sub --before-inline --only '+[LegacySensor level:]'
echo 'early: PASS sdk=3 languages=2 ordinary=ok macro=ok arc=ok ir=unchanged rejected=3'

# Inventory of all documented spellings is distinct from build support.
inventory=sub,bcf,fla,fco,fw,indibr,split,strenc,nosub,nobcf,nofla,nofco,nofw,noindibr,nosplit,nostrenc
for ext in m mm; do
    src="$tmp/Inventory.$ext"
    cp Tests/Inventory.m "$src"
    for query in before-inline explain; do
        scan="$tmp/inventory-$query-$ext"
        ./clang-module macosx "$scan" "$src" --hikari-methods "$inventory" "--$query" >"$scan.list"
        cmp "$scan.list" "$scan/Functions.txt"
        [[ ! -e "$scan/Module.o" ]]
        grep -q 'call .*hikari_real' "$scan/Module.ll"
        python3 - "$scan.list" <<'PY'
from pathlib import Path
import sys
fields = {'sourceSteps', 'unsupported', 'excluded', 'inactiveExclusions'}
profiles = {}
for line in Path(sys.argv[1]).read_text().splitlines():
    name, *parts = line.split('\t')
    profiles[name] = {k: v for k, v in (p.split('=', 1) for p in parts) if k in fields}
assert profiles['+[Inventory ordinary]'] == {}
for step in ('sub', 'split', 'fla', 'fw', 'bcf', 'fco', 'indibr', 'strenc'):
    available = step in ('sub', 'split', 'fla', 'fw')
    expected = {'sourceSteps': step} if available else {'sourceSteps': 'none', 'unsupported': step}
    assert profiles['+[Inventory '+step+']'] == expected
    key = 'excluded' if available else 'inactiveExclusions'
    assert profiles['+[Inventory no'+step+']'] == {'sourceSteps': 'none', key: 'no'+step}
PY
    done
    reject 'unsupported method markers' "$src" --hikari-methods "$inventory" --plain
    reject 'unsupported method markers' "$src" --hikari-methods "$inventory" --only '+[Inventory sub]'
    reject 'use distinct' "$src" --hikari-methods fake --before-inline
    cmp "$src" Tests/Inventory.m
done
echo 'inventory: PASS languages=2 stages=2 flags=16 ordinary=ok rejected=6'
