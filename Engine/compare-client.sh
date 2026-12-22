# Shared by verify-numeric.command and verify-buffers.command.
# Caller supplies the current SDK, target flags, build directory and simulator.
compare_client() {
    local module=$1 source=$2 client=$3 mode inc obj platform
    mkdir "$dir/plain"
    xcrun --sdk "$sdk" swiftc "${flags[@]}" -whole-module-optimization -module-name "$module" -enable-library-evolution \
        -emit-module -emit-module-path "$dir/plain/$module.swiftmodule" -emit-object "$source" -o "$dir/plain/Scene.o"
    for mode in plain transformed; do
        if [[ $mode == plain ]]; then inc=$dir/plain; obj=$dir/plain/Scene.o
        else inc=$dir/interface; obj=$dir/Scene.o; fi
        xcrun --sdk "$sdk" swiftc "${flags[@]}" -I "$inc" "$client" "$obj" -o "$dir/$mode-client"
        platform=$(xcrun vtool -show-build "$dir/$mode-client" | awk '/platform / {print $2}')
        case "$sdk:$platform" in
            macosx:MACOS|iphonesimulator:IOSSIMULATOR|iphoneos:IOS) ;;
            *) echo "unexpected platform $platform" >&2; exit 1;;
        esac
        echo "$sdk $mode linked ($platform)"
        case "$sdk" in
            macosx) "$dir/$mode-client" | tee "$dir/$mode.log";;
            iphonesimulator) if [[ -n $udid ]]; then
                xcrun simctl spawn "$udid" "$dir/$mode-client" | tee "$dir/$mode.log"
            else echo '模拟器运行已跳过'; fi;;
        esac
    done
    if [[ $sdk == macosx || ( $sdk == iphonesimulator && -n $udid ) ]]; then
        grep -q 'samples=65536 .*mismatch=0' "$dir/plain.log"
        cmp "$dir/plain.log" "$dir/transformed.log"
    fi
}
