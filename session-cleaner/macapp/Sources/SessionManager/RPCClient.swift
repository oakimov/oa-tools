import Foundation

/// Talks line-delimited JSON to `rpc_server.py` over a pipe.
///
/// One request object per line out, one response object per line back. Responses
/// carry the request's `id`; lines without an `id` are progress notifications
/// and are dropped. The reader runs on its own thread and resumes the
/// continuation registered for each id, so callers just `await`.
actor RPCClient {
    enum RPCError: LocalizedError {
        case serverExited(String)
        case remote(type: String, message: String)

        var errorDescription: String? {
            switch self {
            case .serverExited(let detail): "Backend exited: \(detail)"
            case .remote(let type, let message): "\(type): \(message)"
            }
        }
    }

    private let process = Process()
    private let stdinPipe = Pipe()
    private let stdoutPipe = Pipe()
    private let stderrPipe = Pipe()

    private var nextID = 0
    private var pending: [Int: CheckedContinuation<Data, Error>] = [:]
    private var buffer = Data()
    private var started = false

    private let serverPath: String

    init(serverPath: String) {
        self.serverPath = serverPath
    }

    private func start() throws {
        guard !started else { return }
        started = true

        process.executableURL = URL(fileURLWithPath: "/usr/bin/env")
        process.arguments = ["python3", serverPath]
        process.currentDirectoryURL = URL(fileURLWithPath: serverPath).deletingLastPathComponent()
        process.standardInput = stdinPipe
        process.standardOutput = stdoutPipe
        process.standardError = stderrPipe

        stdoutPipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let chunk = handle.availableData
            guard let self else { return }
            Task { await self.ingest(chunk) }
        }

        process.terminationHandler = { [weak self] proc in
            let detail = String(
                data: self?.stderrPipe.fileHandleForReading.availableData ?? Data(),
                encoding: .utf8
            ) ?? ""
            Task { await self?.failAll(.serverExited("status \(proc.terminationStatus). \(detail)")) }
        }

        try process.run()
    }

    private func ingest(_ chunk: Data) {
        guard !chunk.isEmpty else { return }
        buffer.append(chunk)
        while let newline = buffer.firstIndex(of: 0x0A) {
            let line = buffer[buffer.startIndex..<newline]
            buffer = buffer[buffer.index(after: newline)...]
            deliver(Data(line))
        }
    }

    private func deliver(_ line: Data) {
        guard
            let object = try? JSONSerialization.jsonObject(with: line) as? [String: Any],
            let id = object["id"] as? Int,               // no id -> progress notification
            let continuation = pending.removeValue(forKey: id)
        else { return }

        if let error = object["error"] as? [String: Any] {
            continuation.resume(throwing: RPCError.remote(
                type: error["type"] as? String ?? "Error",
                message: error["message"] as? String ?? "unknown"
            ))
        } else {
            let result = object["result"] ?? NSNull()
            continuation.resume(returning: (try? JSONSerialization.data(withJSONObject: result,
                                                                        options: [.fragmentsAllowed])) ?? Data())
        }
    }

    private func failAll(_ error: RPCError) {
        for (_, continuation) in pending { continuation.resume(throwing: error) }
        pending.removeAll()
    }

    /// Send a request and decode its result.
    func call<T: Decodable>(_ method: String, _ params: [String: Any] = [:], as type: T.Type) async throws -> T {
        let data = try await raw(method, params)
        return try JSONDecoder().decode(T.self, from: data)
    }

    @discardableResult
    func raw(_ method: String, _ params: [String: Any] = [:]) async throws -> Data {
        try start()
        nextID += 1
        let id = nextID
        let payload: [String: Any] = ["id": id, "method": method, "params": params]
        let line = try JSONSerialization.data(withJSONObject: payload) + Data([0x0A])

        return try await withCheckedThrowingContinuation { continuation in
            pending[id] = continuation
            do {
                try stdinPipe.fileHandleForWriting.write(contentsOf: line)
            } catch {
                pending.removeValue(forKey: id)
                continuation.resume(throwing: error)
            }
        }
    }

    func shutdown() {
        try? stdinPipe.fileHandleForWriting.close()
        process.terminate()
    }
}
