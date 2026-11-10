import Foundation

/// Wire types mirroring what `rpc_server.py` emits.
///
/// `_h` is the opaque handle the server hands out for a live backend object.
/// It is only valid until the next `tools.scan`, which is why the store drops
/// every cached tree when it rescans.

struct ToolInfo: Codable, Identifiable, Hashable {
    let name: String
    let available: Bool
    var id: String { name }
}

struct SessionRow: Codable, Identifiable, Hashable {
    let handle: String
    let sessionID: String
    let name: String
    /// Short relative age ("7h", "2d", "Jul 04") for the right of the row.
    let when: String
    let row: String
    let exportable: Bool
    let fields: [[String]]

    var id: String { handle }

    enum CodingKeys: String, CodingKey {
        case handle = "_h"
        case sessionID = "id"
        case name, when, row, exportable, fields
    }
}

struct ProjectRow: Codable, Identifiable, Hashable {
    let handle: String
    let label: String
    let size: Int
    let count: Int
    let sessions: [SessionRow]

    var id: String { handle }

    enum CodingKeys: String, CodingKey {
        case handle = "_h"
        case label, size, count, sessions
    }

    /// The tools record projects tilde-abbreviated; MCP lookups need the real path.
    var absolutePath: String {
        label.hasPrefix("~")
            ? NSString(string: label).expandingTildeInPath
            : label
    }

    /// Just the folder, the way Cursor's workspace list shows it: `oa-tools`,
    /// not `~/Projects/test-coding/oa-tools`. Falls back to the whole label for
    /// the synthetic rows some backends emit (`[orphan] empty-window`).
    var shortLabel: String {
        let trimmed = label.hasSuffix("/") ? String(label.dropLast()) : label
        let last = trimmed.split(separator: "/").last.map(String.init) ?? trimmed
        return last.isEmpty ? trimmed : last
    }
}

struct ChatMessage: Codable, Identifiable, Hashable {
    let role: String
    let text: String
    let timestamp: String
    var id: Int { hashValue }
}

struct McpServer: Codable, Identifiable, Hashable {
    let name: String
    let enabled: Bool
    let scope: String
    let sourceFile: String
    let inherited: Bool

    var id: String { name }

    enum CodingKeys: String, CodingKey {
        case name, enabled, scope, inherited
        case sourceFile = "source_file"
    }
}

struct PlanRow: Codable, Identifiable, Hashable {
    let slug: String
    let status: String
    let timestamp: String
    let paths: [String]
    let fromSession: Bool

    var id: String { slug }

    enum CodingKeys: String, CodingKey {
        case slug, status, timestamp, paths
        case fromSession = "from_session"
    }
}

struct MemoryRow: Codable, Identifiable, Hashable {
    let name: String
    let description: String
    let type: String
    let path: String
    let fromSession: Bool

    var id: String { path }

    enum CodingKeys: String, CodingKey {
        case name, description, type, path
        case fromSession = "from_session"
    }
}

/// Per-project plans and memories. `supported` distinguishes "this tool keeps
/// no artifact store" from "this project has none yet".
struct Artifacts: Codable {
    let supported: Bool
    let plans: [PlanRow]
    let memories: [MemoryRow]

    static let none = Artifacts(supported: false, plans: [], memories: [])
}

struct ArtifactContent: Codable, Identifiable {
    let path: String
    let frontmatter: String
    let body: String
    var id: String { path }
}

struct CopyResult: Codable {
    let handle: String
    let sessionID: String?
    let cwd: String?
    let error: String?

    enum CodingKeys: String, CodingKey {
        case handle
        case sessionID = "session_id"
        case cwd, error
    }
}

struct DeleteResult: Codable {
    let deleted: Int
}

/// What the sidebar is currently pointed at. Drives the inspector: a tool or
/// project shows MCP servers, a session shows the transcript.
enum Selection: Hashable {
    case tool(String)
    case project(tool: String, projectHandle: String)
    case session(tool: String, sessionHandle: String)
}

func formatSize(_ bytes: Int) -> String {
    let kb = 1024, mb = kb * 1024, gb = mb * 1024
    if bytes < kb { return "\(bytes)B" }
    if bytes < mb { return "\(bytes / kb)K" }
    if bytes < gb { return String(format: "%.1fM", Double(bytes) / Double(mb)) }
    return String(format: "%.1fG", Double(bytes) / Double(gb))
}
