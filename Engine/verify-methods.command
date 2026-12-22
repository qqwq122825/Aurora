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
