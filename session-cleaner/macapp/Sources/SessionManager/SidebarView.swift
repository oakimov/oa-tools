import SwiftUI
import UniformTypeIdentifiers

/// Left pane, modelled on the Agents Window workspace list: a short actions
/// block, then a "Tools" section header, then folder rows whose conversations
/// nest underneath when opened.
///
/// The tree is flattened into a plain row list rather than built from nested
/// `DisclosureGroup`s: nested disclosure inside a `List` swallowed its own
/// labels and expanded itself on appearance, so the hierarchy is computed here
/// and drawn with explicit indentation instead.
struct SidebarView: View {
    @EnvironmentObject var store: Store
    @State private var query = ""

    private enum Row: Identifiable {
        case tool(ToolInfo)
        case project(tool: String, project: ProjectRow)
        case session(tool: String, session: SessionRow)

        var id: String {
            switch self {
            case .tool(let t): "tool:\(t.name)"
            case .project(let tool, let p): "proj:\(tool):\(p.handle)"
            case .session(let tool, let s): "sess:\(tool):\(s.handle)"
            }
        }
    }

    private var rows: [Row] {
        var out: [Row] = []
        for tool in store.tools where tool.available {
            out.append(.tool(tool))
            guard store.expandedTools.contains(tool.name) else { continue }
            for project in store.trees[tool.name] ?? [] {
                let sessions = project.sessions.filter(matches)
                if !query.isEmpty && sessions.isEmpty && !project.shortLabel.localizedCaseInsensitiveContains(query) {
                    continue
                }
                out.append(.project(tool: tool.name, project: project))
                guard store.expandedProjects.contains(project.handle) else { continue }
                for session in sessions {
                    out.append(.session(tool: tool.name, session: session))
                }
            }
        }
        return out
    }

    private func matches(_ session: SessionRow) -> Bool {
        query.isEmpty || session.name.localizedCaseInsensitiveContains(query)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            searchField
            sectionHeader
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 1) {
                    ForEach(rows) { row in
                        switch row {
                        case .tool(let tool): toolRow(tool)
                        case .project(let tool, let project): projectRow(tool, project)
                        case .session(let tool, let session): sessionRow(tool, session)
                        }
                    }
                }
                .padding(.horizontal, CursorTheme.unit)
                .padding(.bottom, CursorTheme.unit)
            }
            selectionBar
        }
        .background(CursorTheme.canvas)
    }

    // MARK: - Chrome

    private var searchField: some View {
        HStack(spacing: 6) {
            Image(systemName: "magnifyingglass")
                .font(.system(size: CursorTheme.fontSmall))
                .foregroundStyle(CursorTheme.iconTertiary)
            TextField("Search conversations", text: $query)
                .textFieldStyle(.plain)
                .font(.system(size: CursorTheme.fontSmall))
                .foregroundStyle(CursorTheme.textPrimary)
            if !query.isEmpty {
                Image(systemName: "xmark.circle.fill")
                    .font(.system(size: CursorTheme.fontSmall))
                    .foregroundStyle(CursorTheme.iconQuaternary)
                    .onTapGesture { query = "" }
            }
        }
        .padding(.horizontal, CursorTheme.unit)
        .frame(height: 30)
    }

    private var sectionHeader: some View {
        HStack {
            Text("Tools")
                .font(.system(size: CursorTheme.fontTiny))
                .foregroundStyle(CursorTheme.textTertiary)
            Spacer()
            Image(systemName: "arrow.clockwise")
                .font(.system(size: CursorTheme.fontTiny))
                .foregroundStyle(CursorTheme.iconTertiary)
                .onTapGesture {
                    for tool in store.expandedTools { Task { await store.scan(tool) } }
                }
                .help("Rescan open tools")
        }
        .padding(.horizontal, CursorTheme.unit * 2)
        .padding(.top, CursorTheme.unit)
        .padding(.bottom, 4)
    }

    @ViewBuilder
    private var selectionBar: some View {
        if !store.checked.isEmpty {
            Divider().overlay(CursorTheme.strokeSecondary)
            HStack(spacing: 6) {
                Text("\(store.checked.count) selected")
                    .font(.system(size: CursorTheme.fontTiny))
                    .foregroundStyle(CursorTheme.textSecondary)
                Spacer()
                Image(systemName: "trash")
                    .font(.system(size: CursorTheme.fontSmall))
                    .foregroundStyle(.red)
                    .onTapGesture { store.confirmDelete(Array(store.checked)) }
                Image(systemName: "xmark")
                    .font(.system(size: CursorTheme.fontSmall))
                    .foregroundStyle(CursorTheme.iconTertiary)
                    .onTapGesture { store.checked.removeAll() }
            }
            .padding(.horizontal, CursorTheme.unit * 2)
            .frame(height: 28)
        }
    }

    // MARK: - Rows

    private func toolRow(_ tool: ToolInfo) -> some View {
        let open = store.expandedTools.contains(tool.name)
        let isTarget = store.dropTarget == tool.name
        return HStack(spacing: 6) {
            chevron(open)
            Circle().fill(color(for: tool.name)).frame(width: 6, height: 6)
            Text(tool.name)
                .font(.system(size: CursorTheme.fontBase))
                .foregroundStyle(CursorTheme.textPrimary)
            Spacer(minLength: 4)
            if let projects = store.trees[tool.name] {
                Text(formatSize(projects.reduce(0) { $0 + $1.size }))
                    .font(.system(size: CursorTheme.fontTiny))
                    .foregroundStyle(CursorTheme.textTertiary)
            }
        }
        .padding(.horizontal, 6)
        .frame(height: CursorTheme.rowHeight)
        .background(rowBackground(selected: store.selection == .tool(tool.name), dropping: isTarget))
        .contentShape(Rectangle())
        .onTapGesture { toggleTool(tool.name) }
        .dropDestination(for: String.self) { items, _ in
            handleDrop(items, target: tool.name)
        } isTargeted: { store.dropTarget = $0 ? tool.name : nil }
    }

    private func projectRow(_ tool: String, _ project: ProjectRow) -> some View {
        let open = store.expandedProjects.contains(project.handle)
        let selected = store.selection == .project(tool: tool, projectHandle: project.handle)
        return HStack(spacing: 6) {
            chevron(open)
            Image(systemName: open ? "folder.fill" : "folder")
                .font(.system(size: CursorTheme.fontSmall))
                .foregroundStyle(CursorTheme.iconTertiary)
            // Folder name only — the full path lives in the artifact rail.
            Text(project.shortLabel)
                .font(.system(size: CursorTheme.fontSmall))
                .foregroundStyle(CursorTheme.textPrimary)
                .lineLimit(1)
            Spacer(minLength: 4)
            Text("\(project.count)")
                .font(.system(size: CursorTheme.fontTiny))
                .foregroundStyle(CursorTheme.textTertiary)
        }
        .padding(.leading, 14)
        .padding(.trailing, 6)
        .frame(height: CursorTheme.rowHeight)
        .background(rowBackground(selected: selected, dropping: store.dropTarget == tool))
        .contentShape(Rectangle())
        .onTapGesture {
            if open { store.expandedProjects.remove(project.handle) }
            else { store.expandedProjects.insert(project.handle) }
            store.selection = .project(tool: tool, projectHandle: project.handle)
        }
        .help(project.label)
        .dropDestination(for: String.self) { items, _ in
            handleDrop(items, target: tool)
        } isTargeted: { store.dropTarget = $0 ? tool : nil }
    }

    private func sessionRow(_ tool: String, _ session: SessionRow) -> some View {
        let ref = SessionRef(tool: tool, handle: session.handle)
        let isChecked = store.checked.contains(ref)
        let isOpen = store.selection == .session(tool: tool, sessionHandle: session.handle)
        return HStack(spacing: 6) {
            if isChecked {
                Image(systemName: "checkmark.square.fill")
                    .font(.system(size: CursorTheme.fontSmall))
                    .foregroundStyle(Color.accentColor)
                    .onTapGesture { toggleCheck(ref) }
            }
            Text(session.name)
                .font(.system(size: CursorTheme.fontSmall))
                .foregroundStyle(isOpen ? CursorTheme.textPrimary : CursorTheme.textSecondary)
                .lineLimit(1)
            Spacer(minLength: 4)
            if !session.exportable {
                Image(systemName: "icloud")
                    .font(.system(size: CursorTheme.fontTiny))
                    .foregroundStyle(CursorTheme.iconQuaternary)
                    .help("Cloud-only — no local transcript to copy")
            }
            Text(session.when)
                .font(.system(size: CursorTheme.fontTiny))
                .foregroundStyle(CursorTheme.textTertiary)
        }
        .padding(.leading, 34)
        .padding(.trailing, 6)
        .frame(height: CursorTheme.rowHeight)
        .background(rowBackground(selected: isOpen, dropping: false))
        .contentShape(Rectangle())
        .onTapGesture { Task { await store.openSession(ref) } }
        .draggable(payload(for: ref))
        .contextMenu { menu(for: ref, tool: tool) }
    }

    private func chevron(_ open: Bool) -> some View {
        Image(systemName: open ? "chevron.down" : "chevron.right")
            .font(.system(size: 9, weight: .semibold))
            .foregroundStyle(CursorTheme.iconQuaternary)
            .frame(width: 10)
    }

    private func rowBackground(selected: Bool, dropping: Bool) -> some View {
        RoundedRectangle(cornerRadius: CursorTheme.radius)
            .fill(dropping ? Color.accentColor.opacity(0.22)
                  : selected ? CursorTheme.hover : Color.clear)
    }

    // MARK: - Interaction

    /// Expanding a tool for the first time is what triggers its scan — scanning
    /// all ten up front would read every store on disk before showing anything.
    private func toggleTool(_ tool: String) {
        if store.expandedTools.contains(tool) {
            store.expandedTools.remove(tool)
        } else {
            store.expandedTools.insert(tool)
            if store.trees[tool] == nil {
                Task { await store.scan(tool) }
            }
        }
        store.selection = .tool(tool)
    }

    private func toggleCheck(_ ref: SessionRef) {
        if store.checked.contains(ref) { store.checked.remove(ref) } else { store.checked.insert(ref) }
    }

    /// Drag carries the whole checked set when the dragged row belongs to it.
    private func payload(for ref: SessionRef) -> String {
        store.actionTargets(for: ref).map { "\($0.tool)\u{1F}\($0.handle)" }.joined(separator: "\u{1E}")
    }

    private func handleDrop(_ items: [String], target: String) -> Bool {
        store.dropTarget = nil
        let refs = items.flatMap { $0.components(separatedBy: "\u{1E}") }
            .compactMap { item -> SessionRef? in
                let parts = item.components(separatedBy: "\u{1F}")
                guard parts.count == 2 else { return nil }
                return SessionRef(tool: parts[0], handle: parts[1])
            }
        guard let source = refs.first?.tool, source != target else { return false }
        Task { await store.copy(refs, to: target) }
        return true
    }

    @ViewBuilder
    private func menu(for ref: SessionRef, tool: String) -> some View {
        let targets = store.actionTargets(for: ref)
        Button("Open") { Task { await store.openSession(ref) } }
        Button(store.checked.contains(ref) ? "Remove from selection" : "Add to selection") {
            toggleCheck(ref)
        }
        Menu("Copy \(targets.count) to") {
            ForEach(store.tools.filter { $0.available && $0.name != tool }) { other in
                Button(other.name) { Task { await store.copy(targets, to: other.name) } }
            }
        }
        Divider()
        Button("Delete \(targets.count)", role: .destructive) { store.confirmDelete(targets) }
    }

    private func color(for tool: String) -> Color {
        switch tool {
        case "Claude Code", "Claude Desktop": .orange
        case "Cursor IDE", "Cursor CLI": .blue
        case "Codex CLI": .gray
        case "OpenCode": .green
        case "KiloCode": .pink
        case "MiMoCode": .purple
        default: .yellow
        }
    }
}
