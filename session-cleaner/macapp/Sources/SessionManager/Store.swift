import Foundation
import SwiftUI

/// A session identified across the whole tree. Handles are only unique within
/// one scan, so the owning tool is carried alongside.
struct SessionRef: Hashable {
    let tool: String
    let handle: String
}

@MainActor
final class Store: ObservableObject {
    @Published var tools: [ToolInfo] = []
    @Published var trees: [String: [ProjectRow]] = [:]
    @Published var expandedTools: Set<String> = []
    @Published var expandedProjects: Set<String> = []

    @Published var selection: Selection?
    @Published var checked: Set<SessionRef> = []

    @Published var messages: [ChatMessage] = []
    @Published var servers: [McpServer] = []
    @Published var artifacts: Artifacts = .none
    @Published var artifactPreview: ArtifactContent?
    /// Tool row currently under a drag, for the drop highlight.
    @Published var dropTarget: String?
    @Published var status: String = ""
    @Published var busy = false
    @Published var pendingDelete: [SessionRef] = []

    private let rpc: RPCClient

    init(serverPath: String) {
        rpc = RPCClient(serverPath: serverPath)
    }

    // MARK: - Loading

    func loadTools() async {
        do {
            tools = try await rpc.call("tools.detect", as: [ToolInfo].self)
            status = "\(tools.filter(\.available).count) tools detected"
        } catch {
            status = error.localizedDescription
        }
    }

    func scan(_ tool: String) async {
        busy = true
        defer { busy = false }
        do {
            // Only this tool's handles are invalidated server-side, so the
            // other tools' trees stay on screen and stay usable.
            let response = try await rpc.call("tools.scan", ["tool": tool], as: [String: [ProjectRow]].self)
            for (name, projects) in response { trees[name] = projects }
            checked = checked.filter { $0.tool != tool }
            selection = .tool(tool)
            status = "\(tool): \(response[tool]?.count ?? 0) projects"
        } catch {
            status = error.localizedDescription
        }
    }

    func project(_ tool: String, _ handle: String) -> ProjectRow? {
        trees[tool]?.first { $0.handle == handle }
    }

    func session(_ ref: SessionRef) -> SessionRow? {
        trees[ref.tool]?.lazy.flatMap(\.sessions).first { $0.handle == ref.handle }
    }

    func projectContaining(_ ref: SessionRef) -> ProjectRow? {
        trees[ref.tool]?.first { $0.sessions.contains { $0.handle == ref.handle } }
    }

    // MARK: - Detail panes

    func openSession(_ ref: SessionRef) async {
        selection = .session(tool: ref.tool, sessionHandle: ref.handle)
        messages = []
        artifacts = .none
        do {
            messages = try await rpc.call(
                "session.messages", ["tool": ref.tool, "handle": ref.handle], as: [ChatMessage].self)
        } catch {
            status = error.localizedDescription
        }
        await loadArtifacts(for: ref)
    }

    /// Plans and memories for the project the conversation belongs to, with the
    /// ones this conversation produced flagged.
    func loadArtifacts(for ref: SessionRef) async {
        guard let project = projectContaining(ref) else { return }
        do {
            artifacts = try await rpc.call(
                "project.artifacts",
                ["tool": ref.tool, "project": project.handle, "session": ref.handle],
                as: Artifacts.self)
        } catch {
            artifacts = .none
            status = error.localizedDescription
        }
    }

    func preview(path: String) async {
        do {
            artifactPreview = try await rpc.call("artifact.read", ["path": path], as: ArtifactContent.self)
        } catch {
            status = error.localizedDescription
        }
    }

    func loadServers(tool: String, project: String?) async {
        servers = []
        var params: [String: Any] = ["tool": tool]
        if let project { params["project"] = project }
        do {
            servers = try await rpc.call("mcp.read", params, as: [McpServer].self)
        } catch {
            servers = []
            status = error.localizedDescription
        }
    }

    func toggle(server: McpServer, tool: String, project: String?) async {
        var params: [String: Any] = ["tool": tool, "name": server.name, "enabled": !server.enabled]
        if let project { params["project"] = project }
        do {
            _ = try await rpc.raw("mcp.write", params)
            await loadServers(tool: tool, project: project)
            status = "\(server.name) \(server.enabled ? "disabled" : "enabled")"
        } catch {
            status = error.localizedDescription
        }
    }

    // MARK: - Mutations

    /// Drag-and-drop. Each session keeps its own cwd, so the drop target only
    /// has to name the tool.
    func copy(_ refs: [SessionRef], to target: String) async {
        guard let source = refs.first?.tool else { return }
        busy = true
        defer { busy = false }
        do {
            let results = try await rpc.call(
                "session.copy",
                ["handles": refs.map(\.handle), "source_tool": source, "target_tool": target],
                as: [CopyResult].self)
            let ok = results.filter { $0.error == nil }.count
            let failed = results.compactMap(\.error).first
            status = failed.map { "Copied \(ok)/\(results.count) — \($0)" }
                ?? "Copied \(ok) to \(target)"
            await scan(target)
        } catch {
            status = error.localizedDescription
        }
    }

    func confirmDelete(_ refs: [SessionRef]) {
        pendingDelete = refs
    }

    func performDelete() async {
        let refs = pendingDelete
        pendingDelete = []
        guard let tool = refs.first?.tool else { return }
        busy = true
        defer { busy = false }
        do {
            let result = try await rpc.call(
                "session.delete", ["tool": tool, "handles": refs.map(\.handle)], as: DeleteResult.self)
            status = "Deleted \(result.deleted) from \(tool)"
            await scan(tool)
        } catch {
            status = error.localizedDescription
        }
    }

    /// The refs a gesture should act on: the whole checked set when the row is
    /// part of it, otherwise just that row.
    func actionTargets(for ref: SessionRef) -> [SessionRef] {
        checked.contains(ref) ? Array(checked) : [ref]
    }

    func shutdown() async {
        await rpc.shutdown()
    }
}
