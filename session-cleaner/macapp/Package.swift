// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "SessionManager",
    platforms: [.macOS(.v14)],
    targets: [
        // Swift 5 language mode: the RPC layer passes [String: Any] parameter
        // dictionaries across the actor boundary, which strict concurrency
        // rejects outright. Keeping those as warnings is the pragmatic choice
        // for a JSON bridge whose payloads are heterogeneous by nature.
        .executableTarget(
            name: "SessionManager",
            path: "Sources/SessionManager",
            swiftSettings: [.swiftLanguageMode(.v5)]
        )
    ]
)
