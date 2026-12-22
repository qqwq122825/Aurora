// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "Aurora",
    platforms: [.macOS(.v13), .iOS(.v16)],
    products: [
        .library(name: "AuroraScene", targets: ["AuroraScene"]),
        .executable(name: "AuroraCheck", targets: ["AuroraCheck"])
    ],
    targets: [
        .target(name: "AuroraScene"),
        .executableTarget(name: "AuroraCheck", dependencies: ["AuroraScene"])
    ]
)
