#!/bin/bash
# No AuroraScene sources are visible to this client, only the delivered binary target.
set -euo pipefail
export TOOLCHAINS=com.apple.dt.toolchain.XcodeDefault
root=$(cd "$(dirname "$0")/.." && pwd -P)
tmp=$(mktemp -d "${TMPDIR:-/tmp}/AuroraConsumer.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
if [[ $# == 0 ]]; then
    runner="$root/Aurora.command"
    if [[ ! -x "$runner" ]]; then runner="$root/../bin/aurora-swift-check"; fi
    "$runner" --export "$tmp/AuroraSceneKit"
elif [[ $# == 1 && -f "$1/Package.swift" && -d "$1/AuroraScene.xcframework" ]]; then
    mkdir "$tmp/AuroraSceneKit"
    cp -R "$1/Package.swift" "$1/AuroraScene.xcframework" "$tmp/AuroraSceneKit/"
else
    echo 'usage: Engine/verify-kit.command [AuroraSceneKit directory]' >&2; exit 2
fi
mkdir -p "$tmp/Consumer/Sources/AuroraCheck"
cp "$root/Sources/AuroraCheck/Client.swift" "$tmp/Consumer/Sources/AuroraCheck/"
cd "$tmp/Consumer"
cat > Package.swift <<'SWIFT'
// swift-tools-version: 6.0
import PackageDescription
let package = Package(
    name: "Consumer",
    platforms: [.macOS(.v13), .iOS(.v16)],
    dependencies: [.package(path: "../AuroraSceneKit")],
    targets: [.executableTarget(name: "AuroraCheck", dependencies: [
        .product(name: "AuroraScene", package: "AuroraSceneKit")
    ])]
)
SWIFT
xcrun swift run -c release AuroraCheck
arch=$(uname -m)
udid=$(xcrun simctl list devices booted | awk '/^-- / { ios=($2=="iOS") } ios && /\(Booted\)/ && !seen {sub(/^.*\(/,"",$(NF-1)); sub(/\)$/,"",$(NF-1)); print $(NF-1);seen=1}')
for sdk in iphonesimulator iphoneos; do
    case $sdk in
        iphonesimulator) destination='generic/platform=iOS Simulator'; cpu=$arch;;
        iphoneos) destination='generic/platform=iOS'; cpu=arm64;;
    esac
    xcrun xcodebuild -scheme Consumer -destination "$destination" -derivedDataPath "$tmp/$sdk" \
        -configuration Release CODE_SIGNING_ALLOWED=NO ARCHS="$cpu" ONLY_ACTIVE_ARCH=YES -quiet build
    bin="$tmp/$sdk/Build/Products/Release-$sdk/AuroraCheck"
    [[ -f "$bin" ]]
    xcrun lipo "$bin" -verify_arch "$cpu"
    platform=$(xcrun vtool -show-build "$bin" | awk '/platform / {print $2}')
    case "$sdk:$platform" in
        iphonesimulator:IOSSIMULATOR|iphoneos:IOS) ;;
        *) echo "unexpected build platform: $platform" >&2; exit 1;;
    esac
    echo "XCFramework client: $sdk $cpu linked"
    if [[ $sdk == iphonesimulator ]]; then
        if [[ -n "$udid" ]]; then xcrun simctl spawn "$udid" "$bin"
        else echo '未启动 iOS 模拟器，跳过运行。'; fi
    fi
done
