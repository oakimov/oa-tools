import SwiftUI

/// Right pane — the artifact view, laid out like the agent window's "On <repo>"
/// rail: a quiet header, then flat labelled rows, no boxes.
struct InspectorView: View {
    @EnvironmentObject var store: Store

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: CursorTheme.unit) {
                switch store.selection {
                case .tool(let tool):
                    railHeader("On \(tool)")
                    mcpBlock(tool: tool, project: nil)
                case .project(let tool, let handle):
                    if let project = store.project(tool, handle) {
                        railHeader("On \(project.shortLabel)")
                        pathLine(project.label)
                        mcpBlock(tool: tool, project: project.absolutePath)
                    }
                case .session(let tool, let handle):
                    sessionRail(tool: tool, handle: handle)
                case nil:
                    railHeader("Nothing selected")
                }
            }
            .padding(.horizontal, CursorTheme.unit * 2)
            .padding(.vertical, CursorTheme.unit * 1.5)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .background(CursorTheme.canvas)
        .task(id: selectionKey) { await loadServersForSelection() }
    }

    /// Re-reads MCP config whenever the rail points somewhere new. Session
    /// selections don't need it — their artifacts load with the transcript.
    private func loadServersForSelection() async {
        switch store.selection {
        case .tool(let tool):
            await store.loadServers(tool: tool, project: nil)
        case .project(let tool, let handle):
            await store.loadServers(tool: tool, project: store.project(tool, handle)?.absolutePath)
        case .session, nil:
            break
        }
    }

    private var selectionKey: String {
        switch store.selection {
        case .tool(let tool): "tool:\(tool)"
        case .project(let tool, let handle): "project:\(tool):\(handle)"
        case .session(let tool, let handle): "session:\(tool):\(handle)"
        case nil: "none"
        }
    }

    // MARK: - Building blocks

    private func railHeader(_ text: String) -> some View {
        Text(text)
            .font(.system(size: CursorTheme.fontTiny))
            .foregroundStyle(CursorTheme.textTertiary)
    }

    private func pathLine(_ path: String) -> some View {
        Text(path)
            .font(.system(size: CursorTheme.fontTiny))
            .foregroundStyle(CursorTheme.iconQuaternary)
            .lineLimit(1)
            .truncationMode(.head)
    }

    /// One flat rail row: icon, label, optional trailing detail.
    private func railRow(_ icon: String, _ label: String, detail: String? = nil,
                         accent: Color? = nil, marked: Bool = false) -> some View {
        HStack(spacing: 6) {
            Image(systemName: icon)
                .font(.system(size: CursorTheme.fontSmall))
                .foregroundStyle(accent ?? CursorTheme.iconSecondary)
                .frame(width: 14, alignment: .leading)
            Text(label)
                .font(.system(size: CursorTheme.fontSmall))
                .foregroundStyle(marked ? CursorTheme.textPrimary : CursorTheme.textSecondary)
                .lineLimit(1)
            Spacer(minLength: 4)
            if let detail {
                Text(detail)
                    .font(.system(size: CursorTheme.fontTiny))
                    .foregroundStyle(CursorTheme.textTertiary)
            }
        }
        .frame(height: 22)
    }

    // MARK: - Session rail

    @ViewBuilder
    private func sessionRail(tool: String, handle: String) -> some View {
        let ref = SessionRef(tool: tool, handle: handle)
        let project = store.projectContaining(ref)

        railHeader("On \(project?.shortLabel ?? tool)")
        if let project { pathLine(project.label) }

        if let session = store.session(ref) {
            VStack(alignment: .leading, spacing: 0) {
                ForEach(session.fields, id: \.first) { pair in
                    if pair.count == 2 {
                        railRow(icon(for: pair[0]), pair[0], detail: pair[1])
                    }
                }
            }
            .padding(.top, 2)
        }

        if store.artifacts.supported {
            if !store.artifacts.plans.isEmpty {
                railHeader("Plans").padding(.top, 6)
                ForEach(store.artifacts.plans) { plan in
                    railRow("doc.text", plan.slug, detail: plan.status,
                            accent: statusColor(plan.status), marked: plan.fromSession)
                        .contentShape(Rectangle())
                        .onTapGesture {
                            if let path = plan.paths.first { Task { await store.preview(path: path) } }
                        }
                        .help(plan.fromSession ? "Produced by this conversation" : plan.slug)
                }
            }
            if !store.artifacts.memories.isEmpty {
                railHeader("Memories").padding(.top, 6)
                ForEach(store.artifacts.memories) { memory in
                    railRow("brain", memory.name, detail: memory.type.isEmpty ? nil : memory.type,
                            accent: memory.fromSession ? Color.accentColor : nil,
                            marked: memory.fromSession)
                        .contentShape(Rectangle())
                        .onTapGesture { Task { await store.preview(path: memory.path) } }
                        .help(memory.description.isEmpty ? memory.name : memory.description)
                }
            }
            if store.artifacts.plans.isEmpty && store.artifacts.memories.isEmpty {
                railHeader("No plans or memories").padding(.top, 6)
            }
        }
    }

    private func icon(for field: String) -> String {
        switch field {
        case "Msgs": "text.bubble"
        case "Size": "internaldrive"
        case "Updated", "Created": "clock"
        case "ID": "number"
        case "Directory": "folder"
        default: "circle"
        }
    }

    private func statusColor(_ status: String) -> Color {
        switch status {
        case "pending": .orange
        case "approved": .green
        case "cancelled": CursorTheme.iconQuaternary
        default: CursorTheme.iconSecondary
        }
    }

    // MARK: - MCP

    @ViewBuilder
    private func mcpBlock(tool: String, project: String?) -> some View {
        HStack(spacing: 4) {
            railHeader("MCP servers")
            Text(project == nil ? "global" : "project")
                .font(.system(size: 9))
                .padding(.horizontal, 4).padding(.vertical, 1)
                .background(Capsule().fill(CursorTheme.hover))
                .foregroundStyle(CursorTheme.textTertiary)
        }
        .padding(.top, 6)

        if store.servers.isEmpty {
            Text(tool == "pi.dev"
                 ? "pi has no native MCP. Install pi-mcp-adapter to create ~/.pi/agent/mcp.json."
                 : "No MCP servers configured.")
                .font(.system(size: CursorTheme.fontTiny))
                .foregroundStyle(CursorTheme.textTertiary)
                .fixedSize(horizontal: false, vertical: true)
        } else {
            ForEach(store.servers) { server in
                HStack(spacing: 6) {
                    Image(systemName: server.enabled ? "checkmark.square.fill" : "square")
                        .font(.system(size: CursorTheme.fontSmall))
                        .foregroundStyle(server.enabled ? Color.accentColor : CursorTheme.iconQuaternary)
                    Text(server.name)
                        .font(.system(size: CursorTheme.fontSmall))
                        .foregroundStyle(server.enabled ? CursorTheme.textSecondary : CursorTheme.textTertiary)
                        .lineLimit(1)
                    Spacer(minLength: 4)
                    if server.inherited {
                        Text("inherit")
                            .font(.system(size: 9))
                            .foregroundStyle(CursorTheme.iconQuaternary)
                    }
                }
                .frame(height: 22)
                .contentShape(Rectangle())
                .onTapGesture {
                    Task { await store.toggle(server: server, tool: tool, project: project) }
                }
            }
            if let file = store.servers.first?.sourceFile {
                pathLine(file).padding(.top, 4)
            }
        }
    }
}
