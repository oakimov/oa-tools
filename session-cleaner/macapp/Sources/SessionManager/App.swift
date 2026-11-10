import SwiftUI

@main
struct SessionManagerApp: App {
    @StateObject private var store = Store(serverPath: SessionManagerApp.resolveServerPath())

    var body: some Scene {
        WindowGroup("Session & config manager") {
            ContentView()
                .environmentObject(store)
                .frame(minWidth: 980, minHeight: 560)
                .task { await store.loadTools() }
        }
        .defaultSize(width: 1180, height: 720)
    }

    /// Bundled next to the app when packaged; falls back to the checkout so the
    /// package can be run straight from `swift run` during development.
    static func resolveServerPath() -> String {
        if let bundled = Bundle.main.path(forResource: "rpc_server", ofType: "py") {
            return bundled
        }
        if let override = ProcessInfo.processInfo.environment["SESSION_RPC_SERVER"] {
            return override
        }
        return URL(fileURLWithPath: #filePath)      // Sources/SessionManager/App.swift
            .deletingLastPathComponent()            // Sources/SessionManager
            .deletingLastPathComponent()            // Sources
            .deletingLastPathComponent()            // macapp
            .deletingLastPathComponent()            // session-cleaner
            .appendingPathComponent("rpc_server.py")
            .path
    }
}

struct ContentView: View {
    @EnvironmentObject var store: Store

    var body: some View {
        NavigationSplitView {
            SidebarView()
                .navigationSplitViewColumnWidth(min: 220, ideal: 250, max: 360)
        } detail: {
            HStack(spacing: 0) {
                ConversationView()
                    .frame(minWidth: 380, maxWidth: .infinity)
                Divider().overlay(CursorTheme.strokeSecondary)
                InspectorView()
                    .frame(width: 210)
            }
        }
        .toolbar {
            ToolbarItem(placement: .status) {
                HStack(spacing: 8) {
                    if store.busy { ProgressView().controlSize(.small) }
                    Text(store.status)
                        .font(.system(size: CursorTheme.fontTiny))
                        .foregroundStyle(CursorTheme.textTertiary)
                }
            }
        }
        .background(CursorTheme.canvas)
        .confirmationDialog(
            "Delete \(store.pendingDelete.count) conversation\(store.pendingDelete.count == 1 ? "" : "s")?",
            isPresented: Binding(
                get: { !store.pendingDelete.isEmpty },
                set: { if !$0 { store.pendingDelete = [] } }
            ),
            titleVisibility: .visible
        ) {
            Button("Delete", role: .destructive) { Task { await store.performDelete() } }
            Button("Cancel", role: .cancel) { store.pendingDelete = [] }
        } message: {
            Text("This removes the transcripts from disk. It cannot be undone.")
        }
        .sheet(item: $store.artifactPreview) { artifact in
            ArtifactSheet(artifact: artifact) { store.artifactPreview = nil }
        }
    }
}

/// Read-only view of a plan or memory file picked from the inspector.
struct ArtifactSheet: View {
    let artifact: ArtifactContent
    let dismiss: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Text(URL(fileURLWithPath: artifact.path).lastPathComponent)
                    .font(.headline)
                Spacer()
                Button("Done", action: dismiss).keyboardShortcut(.defaultAction)
            }
            .padding()
            Divider()
            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    if !artifact.frontmatter.isEmpty {
                        Text(artifact.frontmatter)
                            .font(.system(size: 11, design: .monospaced))
                            .foregroundStyle(.secondary)
                            .padding(8)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background(RoundedRectangle(cornerRadius: 6).fill(.quaternary.opacity(0.4)))
                    }
                    Text(artifact.body)
                        .font(.system(size: 12))
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                .padding()
            }
            Divider()
            Text(artifact.path)
                .font(.caption2).foregroundStyle(.tertiary)
                .lineLimit(1).truncationMode(.head)
                .padding(.horizontal).padding(.vertical, 6)
        }
        .frame(width: 640, height: 520)
    }
}
