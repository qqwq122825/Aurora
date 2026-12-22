#!/bin/bash
set -euo pipefail
version=0.36.0
if [[ ${1:-} == --version ]]; then echo "aurora-swift-check $version"; exit 0; fi
if [[ ${1:-} != --library && ${1:-} != --export && ${1:-} != --audit && ${1:-} != --review && $# -gt 1 ]]; then echo 'usage: Aurora.command [--version | --make-toolchain | --build-only | --plain | --numeric | --cmake | --reductions | --simd | --buffers | --local-split | --boundary | --signatures | --sub | --split | --fw | --clang | --hikari-methods | --xcode | --library SDK NEW_DIRECTORY {--single-marked | --only SYMBOL --from-markers | --signature TEXT --from-markers} [--hikari-methods STEPS] SOURCES... | --audit NEW_DIRECTORY [OPTIONS] | --review AUDIT_DIRECTORY [--strict-peers] [--scope] [--relocations] | --export NEW_DIRECTORY]' >&2; exit 2; fi
case ${1:-} in ''|--make-toolchain|--build-only|--plain|--numeric|--cmake|--reductions|--simd|--buffers|--local-split|--boundary|--signatures|--sub|--split|--fw|--clang|--hikari-methods|--xcode|--library|--audit|--review|--export) ;; *) echo 'Unknown option' >&2; exit 2;; esac
bin=$(cd "$(dirname "$0")" && pwd -P)
root=$bin
if [[ "$(basename "$0")" == aurora-swift-check ]]; then root="$bin/../aurora"; fi
export TOOLCHAINS=com.apple.dt.toolchain.XcodeDefault
apple() { /usr/bin/xcrun --toolchain "$TOOLCHAINS" "$@"; }
if [[ ${1:-} == --library ]]; then
    shift
    exec python3 -I "$root/Engine/clang-library.py" "$@"
fi
if [[ ${1:-} == --review ]]; then
    shift
    exec python3 -I "$root/Engine/instruction_review.py" "$@"
fi
if [[ ${1:-} == --audit ]]; then
    shift
    exec python3 "$root/Engine/audit-single.py" "$@"
fi
if [[ ${1:-} == --xcode ]]; then
    exec python3 "$root/Engine/verify-xcode.py"
fi
if [[ ${1:-} == --hikari-methods ]]; then
    exec "$root/Engine/verify-methods.command"
fi
if [[ ${1:-} == --local-split ]]; then
    exec "$root/Engine/verify-local-split.command"
fi
if [[ ${1:-} == --boundary ]]; then
    exec python3 "$root/Engine/verify-boundary.py"
fi
if [[ ${1:-} == --signatures ]]; then
    exec python3 "$root/Engine/verify-signatures.py"
fi
if [[ ${1:-} == --sub ]]; then
    exec "$root/Engine/verify-sub.command"
fi
if [[ ${1:-} == --split ]]; then
    exec "$root/Engine/verify-split.command"
fi
if [[ ${1:-} == --fw ]]; then
    exec "$root/Engine/verify-fw.command"
fi
if [[ ${1:-} == --clang ]]; then
    exec "$root/Engine/verify-clang.command"
fi
if [[ ${1:-} == --buffers ]]; then
    exec "$root/Engine/verify-buffers.command"
fi
if [[ ${1:-} == --cmake ]]; then
    exec python3 -I "$root/Engine/verify-cmake.py"
fi
if [[ ${1:-} == --reductions ]]; then
    exec python3 -I "$root/Engine/verify-reductions.py"
fi
if [[ ${1:-} == --simd ]]; then
    exec "$root/Engine/verify-simd.command"
fi
if [[ ${1:-} == --numeric ]]; then
    exec "$root/Engine/verify-numeric.command"
fi
if [[ ${1:-} == --export ]]; then
    [[ $# == 2 ]] || { echo 'usage: Aurora.command --export NEW_DIRECTORY' >&2; exit 2; }
    exec "$root/Engine/xcframework" AuroraScene "$2" "$root/Sources/AuroraScene" \
        --only '$s11AuroraScene12PreviewCurveV5levelys5UInt8Vs6UInt16VF'
fi
echo "Aurora Swift • $version  |  LLVM 21 · 编译与回归测试"
if ! swift=$(apple --find swiftc) || ! apple --sdk iphoneos --show-sdk-path >/dev/null; then
    echo "需要装有 iOS SDK 的完整 Xcode。请先在 Xcode 中选择命令行工具。" >&2
    exit 1
fi
"$swift" --version
if [[ ${1:-} == --make-toolchain ]]; then
    [[ "$root" == "$bin" ]] || { echo '请从原始解压目录生成。' >&2; exit 2; }
    dest="$root/AuroraSwift16.xctoolchain"
    if [[ -e "$dest" || -L "$dest" ]]; then echo "目标已存在，未覆盖：$dest" >&2; exit 3; fi
    usr=$(cd "$(dirname "$swift")/.." && pwd -P)
    [[ -x "$usr/bin/clang" && -d "$usr/lib" ]] || { echo '找不到完整 Apple 工具链。' >&2; exit 4; }
    tmp=$(mktemp -d "$root/.aurora.XXXXXXXX")
    trap 'rm -rf "$tmp"' EXIT
    mkdir -p "$tmp/usr/bin" "$tmp/usr/aurora/Sources/AuroraScene" "$tmp/usr/aurora/Sources/AuroraCheck" "$tmp/usr/aurora/Support"
    cp -R "$root/Engine" "$tmp/usr/aurora/"
    mkdir -p "$tmp/usr/aurora/Xcode/AuroraSample.xcodeproj"
    cp "$root/Xcode/Aurora.xcconfig" "$root/Xcode/AuroraMarked.xcconfig" "$root/Xcode/AuroraARC.xcconfig" "$tmp/usr/aurora/Xcode/"
    cp "$root/Xcode/AuroraSample.xcodeproj/project.pbxproj" "$tmp/usr/aurora/Xcode/AuroraSample.xcodeproj/"
    for name in Info.plist ToolchainInfo.plist; do cp "$root/Support/Info.plist" "$tmp/$name"; done
    for item in "$usr/bin/"*; do ln -s "$item" "$tmp/usr/bin/"; done
    for dir in include lib libexec share; do
        if [[ -d "$usr/$dir" ]]; then ln -s "$usr/$dir" "$tmp/usr/"; fi
    done
    cp "$root"/Sources/AuroraScene/*.swift "$tmp/usr/aurora/Sources/AuroraScene/"
    for item in Sources/AuroraCheck/Client.swift Support/PreviewView.swift; do
        cp "$root/$item" "$tmp/usr/aurora/$item"
    done
    test ! -L "$tmp/usr/bin/aurora-swift-check"
    cp "$root/Aurora.command" "$tmp/usr/bin/aurora-swift-check"
    "$tmp/usr/bin/aurora-swift-check" --version
    mv "$tmp" "$dest"
    trap - EXIT
    echo "本机专用工具链已生成：$dest"
    echo '未安装、未切换 Xcode。请只分享原始 ZIP，不要转发生成的工具链。'
    exit 0
fi
tmp=$(mktemp -d "${TMPDIR:-/tmp}/AuroraCheck.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
trap 'echo "检查未通过，请查看上面的 Xcode 编译信息。" >&2' ERR
arch=$(uname -m)
udid=''
if [[ ${1:-} != --build-only ]]; then
    udid=$(apple simctl list devices booted | awk '/^-- / { ios=($2=="iOS") } ios && /\(Booted\)/ && !seen {sub(/^.*\(/,"",$(NF-1)); sub(/\)$/,"",$(NF-1)); print $(NF-1);seen=1}')
fi
if [[ ${1:-} != --plain ]]; then
    export AURORA_PLUGIN="$tmp/Aurora.bundle"
    "$root/Engine/aurora" --build "$AURORA_PLUGIN"
fi
for sdk in macosx iphonesimulator iphoneos; do
    case $sdk in
        macosx) target="$arch-apple-macosx13.0"; modes=(-O);;
        iphonesimulator) target="$arch-apple-ios16.0-simulator"; modes=(-Onone -O);;
        iphoneos) target=arm64-apple-ios16.0; modes=(-Onone -O);;
    esac
    sys=$(apple --sdk "$sdk" --show-sdk-path)
    for mode in "${modes[@]}"; do
        echo "• $sdk $mode  ($target)"
        dir="$tmp/$sdk$mode"
        flags=(-swift-version 6 -strict-concurrency=complete -warnings-as-errors -parse-as-library -sdk "$sys" -target "$target" "$mode")
        if [[ $mode == -O && ${1:-} != --plain ]]; then
            "$root/Engine/swift-module" "$sdk" AuroraScene "$dir" \
                "$root/Sources/AuroraScene" \
                --only '$s11AuroraScene12PreviewCurveV5levelys5UInt8Vs6UInt16VF'
        else
            mkdir -p "$dir/interface"
            "$swift" "${flags[@]}" -module-name AuroraScene -enable-library-evolution \
                -emit-module -emit-module-path "$dir/AuroraScene.swiftmodule" \
                -emit-module-interface-path "$dir/interface/AuroraScene.swiftinterface" \
                -verify-emitted-module-interface -whole-module-optimization -emit-object "$root"/Sources/AuroraScene/*.swift -o "$dir/Scene.o"
        fi
        "$swift" "${flags[@]}" -I "$dir/interface" -typecheck "$root/Support/PreviewView.swift"
        "$swift" "${flags[@]}" -I "$dir/interface" "$root/Sources/AuroraCheck/Client.swift" "$dir/Scene.o" -o "$dir/Client"
        echo "  ✓ SwiftUI 类型检查、模块接口、链接"
        if [[ $sdk == macosx ]]; then
            "$dir/Client"
        elif [[ $sdk == iphonesimulator && -n "$udid" ]]; then
            apple simctl spawn "$udid" "$dir/Client"
        fi
    done
done
if [[ -z "$udid" ]]; then echo '模拟器运行已跳过（仅编译），启动 iOS 模拟器后可再试。'; else echo '模拟器两种模式运行通过。'; fi
echo '检查完成。真机仅编译链接，未安装 App，未修改 Xcode 设置。'
