import AppKit
import Combine
import Foundation
import UniformTypeIdentifiers
import SwiftUI

// ── Rust FFI ─────────────────────────────────────────────────────────────

struct RustBridge {
    static let shared = RustBridge()
    let open: (String) -> Data?
    let extractAll: (String, String?) -> Bool
    let extractMembers: ([String], String, String?) -> Bool
    let extractToTemp: (String, String?) -> String?

    init() {
        open = { path in
            let result = path.withCString { unarchiver_open($0) }
            guard let result = result else { return nil }
            defer { unarchiver_free_string(result) }
            return String(cString: result).data(using: .utf8)
        }
        extractAll = { dir, pwd in
            dir.withCString { out in
                if let p = pwd { p.withCString { unarchiver_extract_all(out, $0) } }
                else { unarchiver_extract_all(out, nil) }
            } == 0
        }
        extractMembers = { names, dir, pwd in
            guard let json = try? JSONSerialization.data(withJSONObject: names),
                  let s = String(data: json, encoding: .utf8) else { return false }
            return s.withCString { j in
                dir.withCString { out in
                    if let p = pwd { p.withCString { unarchiver_extract_members(j, out, $0) } }
                    else { unarchiver_extract_members(j, out, nil) }
                }
            } == 0
        }
        extractToTemp = { name, pwd in
            let result = name.withCString { n in
                if let p = pwd { p.withCString { unarchiver_extract_to_temp(n, $0) } }
                else { unarchiver_extract_to_temp(n, nil) }
            }
            guard let result = result else { return nil }
            defer { unarchiver_free_string(result) }
            return String(cString: result)
        }
    }
}

// ── Model ────────────────────────────────────────────────────────────────

struct ArchiveEntry: Identifiable, Hashable {
    var id: String { fullPath }
    let name: String
    let fullPath: String
    let size: Int64
    let isDir: Bool
    let packedSize: Int64?
    let modified: Date?
    let created: Date?
    let accessed: Date?
    let crc: UInt32?
    let encrypted: Bool
    let method: String?
    let attributes: String?
    let comment: String?
    let hostOS: String?
    var ext: String { isDir ? "" : (name as NSString).pathExtension.uppercased() }
    func matches(_ filter: String) -> Bool {
        filter.isEmpty || name.localizedCaseInsensitiveContains(filter)
    }
    func hash(into hasher: inout Hasher) { hasher.combine(fullPath) }
    static func ==(l: ArchiveEntry, r: ArchiveEntry) -> Bool { l.fullPath == r.fullPath }
}

func dateFromUnix(_ value: Any?) -> Date? {
    if let n = value as? Int64 { return Date(timeIntervalSince1970: TimeInterval(n)) }
    if let n = value as? Int { return Date(timeIntervalSince1970: TimeInterval(n)) }
    if let n = value as? Double { return Date(timeIntervalSince1970: n) }
    return nil
}

func int64Opt(_ value: Any?) -> Int64? {
    if let n = value as? Int64 { return n }
    if let n = value as? Int { return Int64(n) }
    if let n = value as? Double { return Int64(n) }
    return nil
}

func parseArchiveEntry(_ d: [String: Any]) -> ArchiveEntry? {
    guard let n = d["name"] as? String else { return nil }
    let leaf = n.split(separator: "/").last.map(String.init) ?? n
    let crc: UInt32? = {
        if let n = d["crc"] as? UInt32 { return n }
        if let n = d["crc"] as? Int { return UInt32(truncatingIfNeeded: n) }
        return nil
    }()
    return ArchiveEntry(
        name: leaf,
        fullPath: n,
        size: int64Opt(d["size"]) ?? 0,
        isDir: (d["is_dir"] as? Bool) ?? false,
        packedSize: int64Opt(d["packed_size"]),
        modified: dateFromUnix(d["modified"]),
        created: dateFromUnix(d["created"]),
        accessed: dateFromUnix(d["accessed"]),
        crc: crc,
        encrypted: (d["encrypted"] as? Bool) ?? false,
        method: d["method"] as? String,
        attributes: d["attributes"] as? String,
        comment: d["comment"] as? String,
        hostOS: d["host_os"] as? String
    )
}

struct ArchiveModel {
    let archiveName: String
    let archivePath: String
    private let all: [ArchiveEntry]
    var totalSize: Int64 { all.reduce(0) { $0 + ($1.isDir ? 0 : $1.size) } }
    var totalFiles: Int { all.filter { !$0.isDir }.count }
    var totalFolders: Int { all.filter(\.isDir).count }
    var flatEntries: [ArchiveEntry] { all }

    init(archiveName: String, archivePath: String, entries: [ArchiveEntry]) {
        self.archiveName = archiveName
        self.archivePath = archivePath
        self.all = entries
    }

    func entries(in prefix: String) -> [ArchiveEntry] {
        let ps = prefix.isEmpty ? "" : prefix + "/"
        var seen = Set<String>()
        return all.filter { e in
            guard e.fullPath.hasPrefix(ps) else { return false }
            let tail = String(e.fullPath.dropFirst(ps.count))
            guard !tail.isEmpty else { return false }
            let first = tail.split(separator: "/", maxSplits: 1, omittingEmptySubsequences: true).first.map(String.init) ?? tail
            guard !first.isEmpty else { return false }
            return seen.insert(first).inserted
        }.map { e in
            let tail = String(e.fullPath.dropFirst(ps.count))
            let firstComp = tail.split(separator: "/", maxSplits: 1, omittingEmptySubsequences: true).first.map(String.init) ?? tail
            let isFolder = e.isDir || e.fullPath.dropFirst(ps.count).contains("/")
            if isFolder {
                return ArchiveEntry(
                    name: firstComp, fullPath: ps + firstComp, size: 0, isDir: true,
                    packedSize: nil, modified: nil, created: nil, accessed: nil, crc: nil,
                    encrypted: false, method: nil, attributes: nil, comment: nil, hostOS: nil
                )
            }
            return ArchiveEntry(
                name: firstComp, fullPath: e.fullPath, size: e.size, isDir: false,
                packedSize: e.packedSize, modified: e.modified, created: e.created,
                accessed: e.accessed, crc: e.crc, encrypted: e.encrypted, method: e.method,
                attributes: e.attributes, comment: e.comment, hostOS: e.hostOS
            )
        }
    }
}

enum ArchiveLoadError: LocalizedError {
    case couldNotOpen
    case invalidData

    var errorDescription: String? {
        switch self {
        case .couldNotOpen: return "Could not open archive"
        case .invalidData: return "Invalid archive data"
        }
    }
}

func loadArchiveModel(from url: URL) throws -> ArchiveModel {
    guard let data = RustBridge.shared.open(url.path) else {
        throw ArchiveLoadError.couldNotOpen
    }
    guard let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
          let membersData = json["members"] as? [[String: Any]] else {
        throw ArchiveLoadError.invalidData
    }
    let name = json["name"] as? String ?? url.lastPathComponent
    return ArchiveModel(
        archiveName: name,
        archivePath: url.path,
        entries: membersData.compactMap(parseArchiveEntry)
    )
}

// ── Columns (7-Zip style) ────────────────────────────────────────────────

enum ColumnID: String, CaseIterable, Identifiable {
    case name, size, packedSize, modified, created, accessed
    case attributes, crc, encrypted, method, comment, hostOS, type
    var id: String { rawValue }
    var title: String {
        switch self {
        case .name: return "Name"
        case .size: return "Size"
        case .packedSize: return "Packed Size"
        case .modified: return "Modified"
        case .created: return "Created"
        case .accessed: return "Accessed"
        case .attributes: return "Attributes"
        case .crc: return "CRC"
        case .encrypted: return "Encrypted"
        case .method: return "Method"
        case .comment: return "Comment"
        case .hostOS: return "Host OS"
        case .type: return "Type"
        }
    }
    var defaultWidth: CGFloat {
        switch self {
        case .name: return 260
        case .size, .packedSize: return 90
        case .modified, .created, .accessed: return 140
        case .attributes: return 90
        case .crc: return 80
        case .encrypted: return 70
        case .method: return 80
        case .comment: return 120
        case .hostOS: return 70
        case .type: return 70
        }
    }
    var isNumeric: Bool {
        switch self {
        case .size, .packedSize, .crc: return true
        default: return false
        }
    }
    /// Default-visible columns matching a typical 7-Zip archive folder view.
    static let defaultVisible: [ColumnID] = [.name, .size, .packedSize, .modified, .attributes]
}

final class ColumnPreferences: ObservableObject {
    @Published var visible: [ColumnID] {
        didSet { UserDefaults.standard.set(visible.map(\.rawValue), forKey: Self.key) }
    }
    private static let key = "unarchiver.visibleColumns"

    init() {
        if let saved = UserDefaults.standard.array(forKey: Self.key) as? [String] {
            let cols = saved.compactMap(ColumnID.init(rawValue:))
            visible = cols.contains(.name) ? cols : ColumnID.defaultVisible
        } else {
            visible = ColumnID.defaultVisible
        }
    }

    func isVisible(_ id: ColumnID) -> Bool { visible.contains(id) }

    func toggle(_ id: ColumnID) {
        guard id != .name else { return }
        if let idx = visible.firstIndex(of: id) {
            visible.remove(at: idx)
        } else {
            visible.append(id)
        }
    }
}

// ── Sort key ─────────────────────────────────────────────────────────────

enum SortKey: String, CaseIterable {
    case name, size, packedSize, modified, created, accessed
    case attributes, crc, encrypted, method, comment, hostOS, type
    init?(column: ColumnID) {
        self.init(rawValue: column.rawValue)
    }
}

private let dateFormatter: DateFormatter = {
    let f = DateFormatter()
    f.dateStyle = .medium
    f.timeStyle = .short
    return f
}()

func formatDate(_ d: Date?) -> String {
    guard let d else { return "" }
    return dateFormatter.string(from: d)
}

func formatCRC(_ crc: UInt32?) -> String {
    guard let crc else { return "" }
    return String(format: "%08X", crc)
}

// ── Drop Delegate ────────────────────────────────────────────────────────

struct ArchiveDropDelegate: DropDelegate {
    let onDrop: (URL) -> Void
    func performDrop(info: DropInfo) -> Bool {
        guard let item = info.itemProviders(for: [.fileURL]).first else { return false }
        item.loadItem(forTypeIdentifier: UTType.fileURL.identifier, options: nil) { item, _ in
            let url: URL?
            if let item = item as? URL {
                url = item
            } else if let item = item as? Data {
                url = URL(dataRepresentation: item, relativeTo: nil)
            } else {
                url = nil
            }
            guard let url else { return }
            DispatchQueue.main.async { self.onDrop(url) }
        }
        return true
    }
}

// ── Drop Zone ────────────────────────────────────────────────────────────

struct DropZoneView: View {
    let errorMessage: String?

    var body: some View {
        VStack(spacing: 24) {
            Image(nsImage: NSApplication.shared.applicationIconImage)
                .resizable()
                .interpolation(.high)
                .frame(width: 112, height: 112)
                .accessibilityHidden(true)
            Text("Unarchiver").font(.largeTitle).fontWeight(.bold)
            if let err = errorMessage { Text(err).foregroundColor(.red) }
            Text("Drop an archive file to browse").foregroundColor(.secondary)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color.secondary.opacity(0.3), style: StrokeStyle(lineWidth: 1, dash: [8])).padding(20))
    }
}

// ── Preview Sheet ────────────────────────────────────────────────────────

enum PreviewPayload {
    case text(String)
    case hex(String)
    case message(String)
}

/// Holds everything the preview sheet needs so SwiftUI doesn't present with stale/empty state.
struct PreviewPresentation: Identifiable {
    let id = UUID()
    let path: String
    let payload: PreviewPayload
}

/// NSTextView handles long single-line HTML/minified files; SwiftUI `Text` often renders blank.
struct MonospacePreviewTextView: NSViewRepresentable {
    let string: String

    func makeNSView(context: Context) -> NSScrollView {
        let scroll = NSScrollView()
        scroll.hasVerticalScroller = true
        scroll.hasHorizontalScroller = true
        scroll.autohidesScrollers = true
        scroll.borderType = .noBorder

        let text = NSTextView()
        text.isEditable = false
        text.isSelectable = true
        text.isRichText = false
        text.usesFindBar = true
        text.font = NSFont.monospacedSystemFont(ofSize: NSFont.systemFontSize, weight: .regular)
        text.textColor = .labelColor
        text.backgroundColor = .textBackgroundColor
        text.minSize = NSSize(width: 0, height: 0)
        text.maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        text.isVerticallyResizable = true
        text.isHorizontallyResizable = true
        text.autoresizingMask = [.width]
        text.textContainer?.containerSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        text.textContainer?.widthTracksTextView = false
        text.textContainer?.heightTracksTextView = false
        text.string = string

        scroll.documentView = text
        return scroll
    }

    func updateNSView(_ scroll: NSScrollView, context: Context) {
        guard let text = scroll.documentView as? NSTextView else { return }
        if text.string != string {
            text.string = string
        }
    }
}

struct PreviewSheet: View {
    let path: String
    let payload: PreviewPayload
    @Environment(\.dismiss) var dismiss

    private var modeLabel: String {
        switch payload {
        case .text: return "Text"
        case .hex: return "Hex"
        case .message: return ""
        }
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Text((path as NSString).lastPathComponent).font(.headline)
                if !modeLabel.isEmpty {
                    Text(modeLabel)
                        .font(.caption)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(Color.secondary.opacity(0.15))
                        .cornerRadius(4)
                }
                Spacer()
                Button("Close") { dismiss() }.keyboardShortcut(.escape)
            }.padding()
            Divider()
            switch payload {
            case .text(let content), .hex(let content):
                MonospacePreviewTextView(string: content)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            case .message(let text):
                Text(text.isEmpty ? "Nothing to preview." : text)
                    .foregroundColor(.secondary)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }.frame(width: 700, height: 500)
    }
}

/// Cap preview payload so huge archives don't freeze the UI.
private let previewMaxBytes = 512 * 1024

/// Treat as text when UTF-8 (or ASCII) and mostly printable; otherwise binary → hex.
func isBinaryData(_ data: Data) -> Bool {
    if data.isEmpty { return false }
    let sample = data.prefix(8192)
    // NUL in the sample ⇒ binary
    if sample.contains(0) { return true }
    guard let text = String(data: sample, encoding: .utf8) else { return true }
    let scalars = text.unicodeScalars
    guard !scalars.isEmpty else { return true }
    var bad = 0
    for s in scalars {
        if s.value < 32 && s != "\n" && s != "\r" && s != "\t" { bad += 1 }
    }
    return Double(bad) / Double(scalars.count) >= 0.02
}

func decodeTextPreview(_ data: Data) -> String? {
    if let s = String(data: data, encoding: .utf8) { return s }
    if let s = String(data: data, encoding: .ascii) { return s }
    // Common legacy encodings for "text" that isn't UTF-8
    if let s = String(data: data, encoding: .isoLatin1) { return s }
    return nil
}

func formatHexDump(_ data: Data, limit: Int = previewMaxBytes) -> String {
    let bytes = data.prefix(limit)
    var lines: [String] = []
    lines.reserveCapacity((bytes.count / 16) + 2)
    var offset = 0
    let arr = [UInt8](bytes)
    while offset < arr.count {
        let end = min(offset + 16, arr.count)
        let chunk = arr[offset..<end]
        let hexParts = chunk.map { String(format: "%02X", $0) }
        var hex = ""
        for (i, h) in hexParts.enumerated() {
            if i == 8 { hex += " " }
            hex += h
            if i + 1 < hexParts.count { hex += " " }
        }
        // Pad hex column to fixed width (16 bytes → 47 chars with mid gap)
        while hex.count < 48 { hex += " " }
        let ascii = chunk.map { b -> Character in
            (b >= 32 && b < 127) ? Character(UnicodeScalar(b)) : "."
        }
        lines.append(String(format: "%08X  %@ |%@|", offset, hex, String(ascii)))
        offset = end
    }
    if data.count > limit {
        lines.append("")
        lines.append("… truncated after \(limit) of \(data.count) bytes")
    }
    return lines.joined(separator: "\n")
}

// ── Extract Dialog (combined destination + password) ─────────────────────

struct ExtractDialog: View {
    @Binding var isPresented: Bool
    let onExtract: (String, String?) -> Void
    let mode: ExtractMode
    @State private var destPath = ""
    @State private var password = ""

    enum ExtractMode { case all, selected(count: Int) }

    var body: some View {
        VStack(spacing: 16) {
            HStack {
                Image(systemName: "square.and.arrow.down").font(.title2)
                Text("Extract").font(.title2).fontWeight(.semibold)
                Spacer()
            }
            HStack {
                Text("Extract to:").foregroundColor(.secondary)
                Spacer()
                TextField("Destination", text: $destPath).textFieldStyle(.roundedBorder).frame(width: 280)
                Button("…") { pickFolder() }.buttonStyle(.plain).font(.title3)
            }
            HStack {
                Text("Password:").foregroundColor(.secondary)
                Spacer()
                SecureField("(none)", text: $password).textFieldStyle(.roundedBorder).frame(width: 280)
            }
            HStack {
                Spacer()
                Button("Cancel") { isPresented = false }.keyboardShortcut(.escape)
                Button("Extract") {
                    let pwd = password.isEmpty ? nil : password
                    onExtract(destPath, pwd)
                    isPresented = false
                }.keyboardShortcut(.defaultAction)
            }
        }
        .padding(20).frame(width: 480)
        .onAppear { destPath = defaultDest() }
    }

    func defaultDest() -> String {
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        return (home as NSString).appendingPathComponent("Desktop")
    }

    func pickFolder() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true; panel.canChooseFiles = false
        panel.message = "Select extraction destination"
        guard panel.runModal() == .OK, let url = panel.url else { return }
        destPath = url.path
    }
}

// ── NSTableView Wrapper for reliable double-click / context menu / drag ─

final class ArchiveTableView: NSTableView {
    /// Row under the last context-click.
    private(set) var contextRow: Int = -1
    var spaceAction: (() -> Void)?
    var returnAction: (() -> Void)?

    func noteContextRow(_ row: Int) {
        contextRow = row
    }

    override var acceptsFirstResponder: Bool { true }

    override func keyDown(with event: NSEvent) {
        // Space → preview (plan / prior TUI parity). Ignore if modifiers held.
        if event.charactersIgnoringModifiers == " ",
           event.modifierFlags.intersection([.command, .option, .control]).isEmpty {
            spaceAction?()
            return
        }
        // Return / Enter → same as double-click
        if event.keyCode == 36 || event.keyCode == 76 {
            returnAction?()
            return
        }
        super.keyDown(with: event)
    }

    override func mouseDown(with event: NSEvent) {
        window?.makeFirstResponder(self)
        super.mouseDown(with: event)
    }
}

struct FileListView: NSViewRepresentable {
    let entries: [ArchiveEntry]
    let allArchiveEntries: [ArchiveEntry]
    @Binding var selection: Set<String>
    @Binding var sortKey: SortKey
    @Binding var sortAsc: Bool
    @ObservedObject var columns: ColumnPreferences
    let onDoubleClick: (ArchiveEntry) -> Void
    let onExtract: () -> Void
    let onExtractHere: () -> Void
    let onSelectAll: () -> Void
    let onPreview: (ArchiveEntry) -> Void
    let extractToTempForDrag: ([ArchiveEntry]) -> [URL]?
    let iconForType: (String) -> String

    func makeCoordinator() -> Coordinator {
        Coordinator(self)
    }

    func makeNSView(context: Context) -> NSScrollView {
        let table = ArchiveTableView()
        table.delegate = context.coordinator
        table.dataSource = context.coordinator
        table.columnAutoresizingStyle = .lastColumnOnlyAutoresizingStyle
        table.allowsMultipleSelection = true
        table.allowsColumnReordering = true
        table.usesAlternatingRowBackgroundColors = true
        table.intercellSpacing = NSSize(width: 0, height: 1)
        table.rowHeight = 22
        table.selectionHighlightStyle = .regular
        table.target = context.coordinator
        table.doubleAction = #selector(Coordinator.doubleClick(_:))
        table.setDraggingSourceOperationMask(.copy, forLocal: false)
        // Keep NSTableView's default headerView (non-zero height). A custom
        // header with .zero frame was hiding all column titles.

        context.coordinator.table = table
        context.coordinator.rebuildColumns()
        context.coordinator.installContextMenuMonitor()
        context.coordinator.installKeyMonitor()
        table.spaceAction = { [weak coord = context.coordinator] in
            coord?.handleSpacePreview()
        }
        table.returnAction = { [weak coord = context.coordinator] in
            coord?.handleReturn()
        }

        let scroll = NSScrollView()
        scroll.documentView = table
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        scroll.borderType = .noBorder
        context.coordinator.scrollView = scroll
        return scroll
    }

    func updateNSView(_ nsView: NSScrollView, context: Context) {
        guard let table = nsView.documentView as? ArchiveTableView else { return }
        context.coordinator.parent = self
        context.coordinator.table = table
        context.coordinator.scrollView = nsView
        table.spaceAction = { [weak coord = context.coordinator] in
            coord?.handleSpacePreview()
        }
        table.returnAction = { [weak coord = context.coordinator] in
            coord?.handleReturn()
        }
        if context.coordinator.visibleColumnIDs != columns.visible {
            context.coordinator.rebuildColumns()
        }
        table.reloadData()

        let selectedRows = IndexSet(entries.enumerated().filter { selection.contains($0.element.id) }.map(\.offset))
        if table.selectedRowIndexes != selectedRows {
            table.selectRowIndexes(selectedRows, byExtendingSelection: false)
        }
    }

    static func dismantleNSView(_ nsView: NSScrollView, coordinator: Coordinator) {
        coordinator.removeContextMenuMonitor()
        coordinator.removeKeyMonitor()
    }

    class Coordinator: NSObject, NSTableViewDelegate, NSTableViewDataSource, NSFilePromiseProviderDelegate {
        var parent: FileListView
        weak var table: ArchiveTableView?
        weak var scrollView: NSScrollView?
        var visibleColumnIDs: [ColumnID] = []
        private var contextMonitor: Any?
        private var keyMonitor: Any?

        init(_ parent: FileListView) { self.parent = parent }

        deinit {
            removeContextMenuMonitor()
            removeKeyMonitor()
        }

        /// SwiftUI's NSHostingView often swallows right-clicks before AppKit
        /// views see them. Catch the event before dispatch and show our menu.
        func installContextMenuMonitor() {
            removeContextMenuMonitor()
            contextMonitor = NSEvent.addLocalMonitorForEvents(matching: [.rightMouseDown]) { [weak self] event in
                guard let self else { return event }
                return self.handleRightMouse(event)
            }
        }

        func removeContextMenuMonitor() {
            if let contextMonitor {
                NSEvent.removeMonitor(contextMonitor)
                self.contextMonitor = nil
            }
        }

        /// Space can miss the table when SwiftUI owns first responder — catch it
        /// at the app event level when this browser window is key.
        func installKeyMonitor() {
            removeKeyMonitor()
            keyMonitor = NSEvent.addLocalMonitorForEvents(matching: [.keyDown]) { [weak self] event in
                guard let self else { return event }
                return self.handleKeyDown(event)
            }
        }

        func removeKeyMonitor() {
            if let keyMonitor {
                NSEvent.removeMonitor(keyMonitor)
                self.keyMonitor = nil
            }
        }

        private func handleKeyDown(_ event: NSEvent) -> NSEvent? {
            guard let table, event.window === table.window else { return event }
            // Don't steal keys from editable fields / sheets.
            if let fr = event.window?.firstResponder, fr is NSTextView || fr is NSTextField {
                // Our cell labels are non-editable NSTextFields that refuse first responder;
                // real input fields (filter, password) should keep Space.
                if let tf = fr as? NSTextField, tf.isEditable { return event }
                if fr is NSTextView { return event }
            }
            let mods = event.modifierFlags.intersection([.command, .option, .control])
            guard mods.isEmpty else { return event }

            if event.charactersIgnoringModifiers == " " {
                handleSpacePreview()
                return nil
            }
            if event.keyCode == 36 || event.keyCode == 76 {
                handleReturn()
                return nil
            }
            return event
        }

        func handleSpacePreview() {
            let row = table?.selectedRowIndexes.first ?? table?.contextRow ?? -1
            guard row >= 0, row < parent.entries.count else { return }
            let entry = parent.entries[row]
            if entry.isDir {
                parent.onDoubleClick(entry)
            } else {
                parent.onPreview(entry)
            }
        }

        func handleReturn() {
            let row = table?.selectedRowIndexes.first ?? -1
            guard row >= 0, row < parent.entries.count else { return }
            parent.onDoubleClick(parent.entries[row])
        }

        private func handleRightMouse(_ event: NSEvent) -> NSEvent? {
            guard let table, let scrollView else { return event }
            guard event.window === table.window else { return event }
            guard let content = event.window?.contentView else { return event }
            guard let hit = content.hitTest(event.locationInWindow) else { return event }

            // Column header → column chooser
            if let header = table.headerView, hit === header || hit.isDescendant(of: header) {
                let menu = makeColumnMenu()
                NSMenu.popUpContextMenu(menu, with: event, for: header)
                return nil
            }

            // Table body / cells → row actions
            let inTable = hit === table || hit.isDescendant(of: table)
                || hit === scrollView || hit.isDescendant(of: scrollView)
            guard inTable else { return event }

            let point = table.convert(event.locationInWindow, from: nil)
            let row = table.row(at: point)
            table.noteContextRow(row)
            if row >= 0, !table.selectedRowIndexes.contains(row) {
                table.selectRowIndexes(IndexSet(integer: row), byExtendingSelection: false)
                // Push selection into SwiftUI binding.
                let ids = table.selectedRowIndexes.compactMap { $0 < parent.entries.count ? parent.entries[$0].id : nil }
                parent.selection = Set(ids)
            }

            let rows = row >= 0 ? table.selectedRowIndexes : IndexSet()
            let menu = makeRowMenu(for: rows)
            NSMenu.popUpContextMenu(menu, with: event, for: table)
            return nil
        }

        func rebuildColumns() {
            guard let table else { return }
            while table.tableColumns.count > 0 {
                table.removeTableColumn(table.tableColumns[0])
            }
            visibleColumnIDs = parent.columns.visible
            for colID in visibleColumnIDs {
                let col = NSTableColumn(identifier: NSUserInterfaceItemIdentifier(colID.rawValue))
                col.title = colID.title
                col.width = colID.defaultWidth
                col.minWidth = 40
                col.resizingMask = .userResizingMask
                if colID.isNumeric {
                    col.headerCell.alignment = .right
                }
                col.sortDescriptorPrototype = NSSortDescriptor(key: colID.rawValue, ascending: true)
                table.addTableColumn(col)
            }
            table.sizeLastColumnToFit()
        }

        func numberOfRows(in table: NSTableView) -> Int { parent.entries.count }

        func tableView(_ table: NSTableView, viewFor tableColumn: NSTableColumn?, row: Int) -> NSView? {
            guard row < parent.entries.count else { return nil }
            let entry = parent.entries[row]
            let id = tableColumn?.identifier ?? NSUserInterfaceItemIdentifier(ColumnID.name.rawValue)
            let cell = (table.makeView(withIdentifier: id, owner: nil) as? NSTableCellView)
                ?? NSTableCellView(frame: NSRect(x: 0, y: 0, width: tableColumn?.width ?? 100, height: 0))
            cell.identifier = id

            let tf: NSTextField = {
                if let existing = cell.textField { return existing }
                let new = NSTextField(labelWithString: "")
                new.isEditable = false
                new.isSelectable = false
                new.isBordered = false
                new.backgroundColor = .clear
                new.font = .systemFont(ofSize: 12)
                new.refusesFirstResponder = true
                new.translatesAutoresizingMaskIntoConstraints = false
                cell.addSubview(new)
                cell.textField = new
                NSLayoutConstraint.activate([
                    new.leadingAnchor.constraint(equalTo: cell.leadingAnchor, constant: 8),
                    new.trailingAnchor.constraint(equalTo: cell.trailingAnchor, constant: -4),
                    new.centerYAnchor.constraint(equalTo: cell.centerYAnchor),
                ])
                return new
            }()

            let colID = ColumnID(rawValue: id.rawValue) ?? .name
            tf.alignment = colID.isNumeric ? .right : .left
            tf.attributedStringValue = NSAttributedString(string: "")
            tf.stringValue = ""

            switch colID {
            case .name:
                if let img = NSImage(systemSymbolName: entry.isDir ? "folder" : parent.iconForType(entry.ext), accessibilityDescription: nil) {
                    let att = NSMutableAttributedString()
                    let attach = NSTextAttachment()
                    attach.image = img
                    attach.bounds = CGRect(x: 0, y: -2, width: 14, height: 14)
                    att.append(NSAttributedString(attachment: attach))
                    att.append(NSAttributedString(string: "  " + entry.name))
                    tf.attributedStringValue = att
                } else { tf.stringValue = entry.name }
            case .size:
                tf.stringValue = entry.isDir ? "" : formatBytes(entry.size)
            case .packedSize:
                if let p = entry.packedSize, !entry.isDir { tf.stringValue = formatBytes(p) }
                else { tf.stringValue = "" }
            case .modified: tf.stringValue = formatDate(entry.modified)
            case .created: tf.stringValue = formatDate(entry.created)
            case .accessed: tf.stringValue = formatDate(entry.accessed)
            case .attributes: tf.stringValue = entry.attributes ?? ""
            case .crc: tf.stringValue = formatCRC(entry.crc)
            case .encrypted: tf.stringValue = entry.encrypted ? "+" : ""
            case .method: tf.stringValue = entry.method ?? ""
            case .comment: tf.stringValue = entry.comment ?? ""
            case .hostOS: tf.stringValue = entry.hostOS ?? ""
            case .type: tf.stringValue = entry.isDir ? "Folder" : entry.ext
            }
            return cell
        }

        func tableViewSelectionDidChange(_ notification: Notification) {
            guard let table = notification.object as? NSTableView else { return }
            let ids = table.selectedRowIndexes.compactMap { $0 < parent.entries.count ? parent.entries[$0].id : nil }
            parent.selection = Set(ids)
        }

        func tableView(_ tableView: NSTableView, sortDescriptorsDidChange oldDescriptors: [NSSortDescriptor]) {
            guard let desc = tableView.sortDescriptors.first, let key = desc.key,
                  let col = ColumnID(rawValue: key), let sort = SortKey(column: col) else { return }
            parent.sortKey = sort
            parent.sortAsc = desc.ascending
        }

        @objc func doubleClick(_ sender: NSTableView) {
            let row = sender.clickedRow
            guard row >= 0, row < parent.entries.count else { return }
            parent.onDoubleClick(parent.entries[row])
        }

        func makeRowMenu(for rows: IndexSet) -> NSMenu {
            let row = rows.first ?? table?.contextRow ?? -1
            let menu = NSMenu(title: "Item")
            if row >= 0, row < parent.entries.count {
                let entry = parent.entries[row]
                menu.addItem(targetItem(entry.isDir ? "Open" : "Open", #selector(coordOpen)))
                if !entry.isDir {
                    menu.addItem(targetItem("Preview", #selector(coordPreview)))
                }
                menu.addItem(.separator())
            }
            menu.addItem(targetItem("Extract to…", #selector(coordExtract)))
            menu.addItem(targetItem("Extract Here", #selector(coordExtractHere)))
            menu.addItem(.separator())
            menu.addItem(targetItem("Select All", #selector(coordSelectAll)))
            return menu
        }

        func makeColumnMenu() -> NSMenu {
            let menu = NSMenu(title: "Columns")
            for col in ColumnID.allCases {
                let item = NSMenuItem(title: col.title, action: #selector(toggleColumn(_:)), keyEquivalent: "")
                item.target = self
                item.state = parent.columns.isVisible(col) ? .on : .off
                item.isEnabled = col != .name
                item.representedObject = col.rawValue
                menu.addItem(item)
            }
            return menu
        }

        private func targetItem(_ title: String, _ action: Selector) -> NSMenuItem {
            let item = NSMenuItem(title: title, action: action, keyEquivalent: "")
            item.target = self
            return item
        }

        @objc func toggleColumn(_ sender: NSMenuItem) {
            guard let raw = sender.representedObject as? String, let col = ColumnID(rawValue: raw) else { return }
            parent.columns.toggle(col)
        }

        @objc func coordOpen() {
            let row = table?.contextRow ?? table?.selectedRowIndexes.first ?? -1
            guard row >= 0, row < parent.entries.count else { return }
            parent.onDoubleClick(parent.entries[row])
        }
        @objc func coordExtract() { parent.onExtract() }
        @objc func coordExtractHere() { parent.onExtractHere() }
        @objc func coordSelectAll() { parent.onSelectAll() }
        @objc func coordPreview() {
            let row = table?.contextRow ?? table?.selectedRowIndexes.first ?? -1
            guard row >= 0, row < parent.entries.count else { return }
            let e = parent.entries[row]
            if !e.isDir { parent.onPreview(e) }
        }

        func tableView(_ tableView: NSTableView, pasteboardWriterForRow row: Int) -> (any NSPasteboardWriting)? {
            guard row >= 0, row < parent.entries.count else { return nil }
            let entry = parent.entries[row]
            let type: UTType = entry.isDir ? .directory : .data
            let provider = NSFilePromiseProvider(fileType: type.identifier, delegate: self)
            provider.userInfo = entry
            return provider
        }

        func filePromiseProvider(_ filePromiseProvider: NSFilePromiseProvider, fileNameForType fileType: String) -> String {
            (filePromiseProvider.userInfo as? ArchiveEntry)?.name ?? "file"
        }

        func filePromiseProvider(_ filePromiseProvider: NSFilePromiseProvider, writePromiseTo url: URL, completionHandler: @escaping (Error?) -> Void) {
            guard let entry = filePromiseProvider.userInfo as? ArchiveEntry else {
                completionHandler(NSError(domain: "Unarchiver", code: 1))
                return
            }
            DispatchQueue.global(qos: .userInitiated).async {
                do {
                    let urls = self.parent.extractToTempForDrag([entry])
                    guard let src = urls?.first else {
                        throw NSError(domain: "Unarchiver", code: 2, userInfo: [NSLocalizedDescriptionKey: "Extract failed"])
                    }
                    if FileManager.default.fileExists(atPath: url.path) {
                        try FileManager.default.removeItem(at: url)
                    }
                    try FileManager.default.copyItem(at: src, to: url)
                    completionHandler(nil)
                } catch {
                    completionHandler(error)
                }
            }
        }
    }
}

// ── 7-Zip Style Browser ─────────────────────────────────────────────────

struct ArchiveBrowserView: View {
    let model: ArchiveModel
    @StateObject private var columns = ColumnPreferences()
    @State private var path = ""
    @State private var filter = ""
    @State private var selection = Set<String>()
    @State private var extractDir: String? = nil
    @State private var extracting = false
    @State private var message: String?
    @State private var showPassword = false
    @State private var password = ""
    @State private var preview: PreviewPresentation? = nil
    @State private var showPreviewPassword = false
    @State private var previewPassword = ""
    @State private var previewPendingEntry: ArchiveEntry? = nil
    @State private var showExtractDialog = false
    @State private var extractMode: ExtractDialog.ExtractMode = .all
    @State private var sortKey: SortKey = .name
    @State private var sortAsc = true
    @State private var navHistory: [String] = []
    @State private var navFuture: [String] = []

    private var entries: [ArchiveEntry] {
        let items = model.entries(in: path)
        let filtered = filter.isEmpty ? items : items.filter { $0.matches(filter) }
        return filtered.sorted { a, b in
            if a.isDir != b.isDir { return a.isDir }
            let ascending = sortAsc
            func cmp<T: Comparable>(_ x: T, _ y: T) -> Bool { ascending ? x < y : x > y }
            switch sortKey {
            case .name: return ascending
                ? a.name.localizedStandardCompare(b.name) == .orderedAscending
                : a.name.localizedStandardCompare(b.name) == .orderedDescending
            case .size: return cmp(a.size, b.size)
            case .packedSize: return cmp(a.packedSize ?? -1, b.packedSize ?? -1)
            case .modified: return cmp(a.modified ?? .distantPast, b.modified ?? .distantPast)
            case .created: return cmp(a.created ?? .distantPast, b.created ?? .distantPast)
            case .accessed: return cmp(a.accessed ?? .distantPast, b.accessed ?? .distantPast)
            case .attributes: return cmp(a.attributes ?? "", b.attributes ?? "")
            case .crc: return cmp(a.crc ?? 0, b.crc ?? 0)
            case .encrypted: return ascending ? a.encrypted && !b.encrypted : !a.encrypted && b.encrypted
            case .method: return cmp(a.method ?? "", b.method ?? "")
            case .comment: return cmp(a.comment ?? "", b.comment ?? "")
            case .hostOS: return cmp(a.hostOS ?? "", b.hostOS ?? "")
            case .type: return cmp(a.ext, b.ext)
            }
        }
    }
    private var pathComps: [String] { path.isEmpty ? [] : path.components(separatedBy: "/") }
    private var selectedEntries: [ArchiveEntry] { entries.filter { selection.contains($0.id) } }

    var body: some View {
        VStack(spacing: 0) {
            // ── Toolbar ──
            HStack(spacing: 4) {
                Button(action: goBack) { Image(systemName: "chevron.left") }
                    .disabled(navHistory.isEmpty).help("Back")
                Button(action: goForward) { Image(systemName: "chevron.right") }
                    .disabled(navFuture.isEmpty).help("Forward")
                Button(action: goUp) { Image(systemName: "arrow.up") }
                    .disabled(path.isEmpty).help("Up (⌘↑)")
                Divider().frame(height: 20)
                Button(action: { path = "" }) { Text(model.archiveName).lineLimit(1).fontWeight(.semibold) }
                    .buttonStyle(.plain).foregroundColor(.primary).help("Root")
                ForEach(Array(pathComps.enumerated()), id: \.offset) { i, comp in
                    Image(systemName: "chevron.forward").font(.caption2).foregroundColor(.secondary)
                    Button(action: { navigate(to: pathComps[0...i].joined(separator: "/")) }) {
                        Text(comp).lineLimit(1)
                    }.buttonStyle(.plain).foregroundColor(.secondary)
                }
                Spacer()
                HStack(spacing: 2) {
                    Image(systemName: "magnifyingglass").foregroundColor(.secondary).font(.caption)
                    TextField("Filter", text: $filter).textFieldStyle(.plain).frame(width: 120)
                    if !filter.isEmpty { Button(action: { filter = "" }) { Image(systemName: "xmark.circle.fill").font(.caption) }.buttonStyle(.plain).foregroundColor(.secondary) }
                }.padding(6).background(Color(NSColor.controlBackgroundColor)).cornerRadius(6)
                Button(action: openExtractDialogAll) { Label("Extract", systemImage: "square.and.arrow.down") }
                    .disabled(extracting).help("Extract (⌘E)")
            }
            .padding(.horizontal, 12).padding(.vertical, 6).background(.regularMaterial)
            Divider()

            FileListView(
                entries: entries,
                allArchiveEntries: model.flatEntries,
                selection: $selection,
                sortKey: $sortKey,
                sortAsc: $sortAsc,
                columns: columns,
                onDoubleClick: { entry in
                    if entry.isDir { navigate(to: entry.fullPath) }
                    else { preview(entry) }
                },
                onExtract: { extractMode = selection.isEmpty ? .all : .selected(count: selection.count); showExtractDialog = true },
                onExtractHere: { extractHere() },
                onSelectAll: { selection = Set(entries.map(\.id)) },
                onPreview: { entry in preview(entry) },
                extractToTempForDrag: { selected in extractForDrag(selected) },
                iconForType: iconForType
            )

            HStack {
                if extracting {
                    ProgressView().scaleEffect(0.6).help("Extracting…")
                    Text("Extracting…").foregroundColor(.secondary)
                } else if let msg = message {
                    Text(msg).foregroundColor(.secondary)
                } else {
                    let total = model.entries(in: "").count
                    if selection.count > 0 {
                        Text("\(selection.count) of \(total) selected  •  \(formatBytes(selectedSize))")
                            .foregroundColor(.secondary)
                    } else {
                        Text("\(model.totalFiles) file\(model.totalFiles == 1 ? "" : "s")  \(model.totalFolders > 0 ? "\(model.totalFolders) folder\(model.totalFolders == 1 ? "" : "s")  " : "")•  \(formatBytes(model.totalSize))")
                            .foregroundColor(.secondary)
                    }
                }
                Spacer()
                if message != nil, extracting == false {
                    Button("Dismiss") { message = nil }.buttonStyle(.plain).foregroundColor(.accentColor)
                }
            }.font(.caption).padding(.horizontal, 8).padding(.vertical, 4).background(.regularMaterial)
        }
        .sheet(isPresented: $showPassword) {
            PasswordPromptView(password: $password, onExtract: retryWithPassword)
        }
        .sheet(isPresented: $showPreviewPassword) {
            PasswordPromptView(password: $previewPassword, buttonLabel: "Preview", onExtract: retryPreviewWithPassword)
        }
        .sheet(item: $preview) { item in
            PreviewSheet(path: item.path, payload: item.payload)
        }
        .sheet(isPresented: $showExtractDialog) {
            ExtractDialog(isPresented: $showExtractDialog, onExtract: { dest, pwd in doExtract(members: selection.isEmpty ? nil : selectedEntries.map(\.fullPath), dir: dest, pwd: pwd) }, mode: extractMode)
        }
        .onReceive(NotificationCenter.default.publisher(for: .extractArchive)) { _ in openExtractDialogAll() }
        .onReceive(NotificationCenter.default.publisher(for: .selectAll)) { _ in selection = Set(entries.map(\.id)) }
        .onReceive(NotificationCenter.default.publisher(for: .invertSelection)) { _ in
            let all = Set(entries.map(\.id))
            selection = all.subtracting(selection)
        }
        .onReceive(NotificationCenter.default.publisher(for: .clearSelection)) { _ in selection.removeAll() }
        .onReceive(NotificationCenter.default.publisher(for: .sortByName)) { _ in sortKey = .name; sortAsc = true }
        .onReceive(NotificationCenter.default.publisher(for: .sortBySize)) { _ in sortKey = .size; sortAsc = false }
    }

    private var selectedSize: Int64 { selectedEntries.reduce(0) { $0 + ($1.isDir ? 0 : $1.size) } }

    private func goUp() {
        if path.isEmpty { return }
        navHistory.append(path)
        navFuture.removeAll()
        let parts = path.split(separator: "/").dropLast()
        path = parts.isEmpty ? "" : parts.joined(separator: "/")
        filter = ""
    }
    private func navigate(to p: String) {
        if p == path { return }
        navHistory.append(path)
        navFuture.removeAll()
        path = p; filter = ""
    }
    private func goBack() {
        guard let prev = navHistory.popLast() else { return }
        navFuture.append(path)
        path = prev; filter = ""
    }
    private func goForward() {
        guard let next = navFuture.popLast() else { return }
        navHistory.append(path)
        path = next; filter = ""
    }

    private func openExtractDialogAll() {
        extractMode = selection.isEmpty ? .all : .selected(count: selection.count)
        showExtractDialog = true
    }

    private func extractHere() {
        let dest = (model.archivePath as NSString).deletingLastPathComponent
        let members = selection.isEmpty ? nil : selectedEntries.map(\.fullPath)
        doExtract(members: members, dir: dest, pwd: nil)
    }

    /// Extract selected items into a temp folder for Finder drag-and-drop.
    private func extractForDrag(_ selected: [ArchiveEntry]) -> [URL]? {
        let items = selected.isEmpty ? selectedEntries : selected
        guard !items.isEmpty else { return nil }
        let tmp = FileManager.default.temporaryDirectory
            .appendingPathComponent("unarchiver_drag_\(UUID().uuidString)", isDirectory: true)
        let staging = tmp.appendingPathComponent("_staging", isDirectory: true)
        do {
            try FileManager.default.createDirectory(at: staging, withIntermediateDirectories: true)
            let names = items.map(\.fullPath)
            guard RustBridge.shared.extractMembers(names, staging.path, nil) else { return nil }
            var out: [URL] = []
            for entry in items {
                let src = staging.appendingPathComponent(entry.fullPath)
                let dst = tmp.appendingPathComponent(entry.name)
                if FileManager.default.fileExists(atPath: dst.path) {
                    try FileManager.default.removeItem(at: dst)
                }
                if entry.isDir {
                    try FileManager.default.createDirectory(at: dst, withIntermediateDirectories: true)
                    // Move everything extracted under the folder prefix into dst.
                    let prefix = entry.fullPath.hasSuffix("/") ? entry.fullPath : entry.fullPath + "/"
                    let enumerator = FileManager.default.enumerator(at: staging, includingPropertiesForKeys: nil)
                    while let fileURL = enumerator?.nextObject() as? URL {
                        let rel = fileURL.path.dropFirst(staging.path.count)
                            .trimmingCharacters(in: CharacterSet(charactersIn: "/"))
                        guard rel == entry.fullPath || rel.hasPrefix(prefix) else { continue }
                        let leaf: String
                        if rel == entry.fullPath {
                            continue // directory placeholder
                        } else {
                            leaf = String(rel.dropFirst(prefix.count))
                        }
                        guard !leaf.isEmpty else { continue }
                        let target = dst.appendingPathComponent(leaf)
                        try FileManager.default.createDirectory(at: target.deletingLastPathComponent(), withIntermediateDirectories: true)
                        if !fileURL.hasDirectoryPath {
                            if FileManager.default.fileExists(atPath: target.path) {
                                try FileManager.default.removeItem(at: target)
                            }
                            try FileManager.default.moveItem(at: fileURL, to: target)
                        }
                    }
                } else if FileManager.default.fileExists(atPath: src.path) {
                    try FileManager.default.moveItem(at: src, to: dst)
                } else {
                    return nil
                }
                out.append(dst)
            }
            return out
        } catch {
            return nil
        }
    }

    private func doExtract(members: [String]?, dir: String, pwd: String?) {
        extracting = true; message = nil; extractDir = dir
        let usePwd: String? = { if let p = pwd, !p.isEmpty { return p } else { return nil } }()
        DispatchQueue.global(qos: .userInitiated).async {
            let ok: Bool
            if let m = members, !m.isEmpty { ok = RustBridge.shared.extractMembers(m, dir, usePwd) }
            else { ok = RustBridge.shared.extractAll(dir, usePwd) }
            DispatchQueue.main.async {
                extracting = false
                if ok { message = "✅ Extracted to \((dir as NSString).lastPathComponent)" }
                else if pwd == nil { showPassword = true }
                else { message = "❌ Wrong password"; showPassword = true }
            }
        }
    }

    private func retryWithPassword() {
        showPassword = false
        doExtract(members: selection.isEmpty ? nil : selectedEntries.map(\.fullPath), dir: extractDir ?? "", pwd: password)
    }

    private func preview(_ entry: ArchiveEntry) {
        attemptPreview(entry, password: nil)
    }

    private func presentPreview(path: String, payload: PreviewPayload) {
        preview = PreviewPresentation(path: path, payload: payload)
    }

    private func attemptPreview(_ entry: ArchiveEntry, password: String?) {
        guard let tmpPath = RustBridge.shared.extractToTemp(entry.fullPath, password) else {
            if password == nil {
                previewPendingEntry = entry
                previewPassword = ""
                showPreviewPassword = true
            } else {
                presentPreview(path: entry.name, payload: .message("Wrong password or could not read file."))
            }
            return
        }
        let url = URL(fileURLWithPath: tmpPath)
        guard let data = try? Data(contentsOf: url) else {
            presentPreview(path: entry.fullPath, payload: .message("Extracted file could not be read."))
            return
        }
        if data.isEmpty {
            presentPreview(path: entry.fullPath, payload: .message("File is empty (0 bytes)."))
        } else if isBinaryData(data) {
            presentPreview(path: entry.fullPath, payload: .hex(formatHexDump(data)))
        } else if let text = decodeTextPreview(data) {
            let clipped: String
            if data.count > previewMaxBytes, let partial = decodeTextPreview(Data(data.prefix(previewMaxBytes))) {
                clipped = partial + "\n\n… truncated after \(previewMaxBytes) of \(data.count) bytes"
            } else {
                clipped = text
            }
            presentPreview(path: entry.fullPath, payload: .text(clipped))
        } else {
            presentPreview(path: entry.fullPath, payload: .hex(formatHexDump(data)))
        }
    }

    private func retryPreviewWithPassword() {
        showPreviewPassword = false
        guard let entry = previewPendingEntry else { return }
        let pwd = previewPassword.isEmpty ? nil : previewPassword
        previewPendingEntry = nil
        attemptPreview(entry, password: pwd)
    }

    func iconForType(_ ext: String) -> String {
        switch ext {
        case "ZIP","RAR","7Z","TAR","GZ","BZ2","XZ","ISO","DMG": return "doc.zipper"
        case "TXT","MD","LOG","RS","PY","JS","TS","SWIFT","C","H","CPP","GO","TOML","JSON","YAML","XML","HTML","CSS","SH": return "doc.text"
        case "PNG","JPG","JPEG","GIF","WEBP","SVG","HEIC": return "photo"
        case "PDF": return "doc.viewfinder"
        case "MP3","WAV","FLAC","AAC","M4A","OGG": return "music.note"
        case "MP4","MOV","AVI","MKV","WEBM": return "film"
        default: return "doc"
        }
    }
}

// ── Password Prompt ──────────────────────────────────────────────────────

struct PasswordPromptView: View {
    @Binding var password: String
    let buttonLabel: String
    let onExtract: () -> Void

    init(password: Binding<String>, buttonLabel: String = "Extract", onExtract: @escaping () -> Void) {
        self._password = password
        self.buttonLabel = buttonLabel
        self.onExtract = onExtract
    }

    @Environment(\.dismiss) var dismiss
    var body: some View {
        VStack(spacing: 16) {
            Image(systemName: "lock.shield").font(.largeTitle)
            Text("Archive is encrypted").font(.headline)
            SecureField("Password", text: $password).textFieldStyle(.roundedBorder).onSubmit(submit)
            HStack { Button("Cancel") { dismiss() }; Button(buttonLabel, action: submit).keyboardShortcut(.defaultAction) }
        }.padding(24).frame(width: 320)
    }
    private func submit() { dismiss(); onExtract() }
}

// ── Notifications for menu actions ───────────────────────────────────────

extension Notification.Name {
    static let openArchive = Notification.Name("openArchive")
    static let extractArchive = Notification.Name("extractArchive")
    static let selectAll = Notification.Name("selectAll")
    static let invertSelection = Notification.Name("invertSelection")
    static let clearSelection = Notification.Name("clearSelection")
    static let sortByName = Notification.Name("sortByName")
    static let sortBySize = Notification.Name("sortBySize")
}

// ── Root View ────────────────────────────────────────────────────────────

struct WindowTitleUpdater: NSViewRepresentable {
    let title: String
    let representedURL: URL?

    func makeNSView(context: Context) -> NSView {
        NSView()
    }

    func updateNSView(_ nsView: NSView, context: Context) {
        DispatchQueue.main.async {
            nsView.window?.title = title
            nsView.window?.representedURL = representedURL
        }
    }
}

struct ContentView: View {
    @State private var model: ArchiveModel? = nil
    @State private var errorMessage: String? = nil

    init(model: ArchiveModel? = nil) {
        _model = State(initialValue: model)
    }

    var body: some View {
        Group {
            if let model {
                ArchiveBrowserView(model: model)
                    .id(model.archivePath)
            } else {
                DropZoneView(errorMessage: errorMessage)
            }
        }
        .onDrop(of: [.fileURL], delegate: ArchiveDropDelegate { url in
            openArchive(url)
        })
        .background(WindowTitleUpdater(title: windowTitle, representedURL: representedURL))
    }

    private var windowTitle: String {
        guard let model else { return "Unarchiver" }
        return (model.archiveName as NSString).deletingPathExtension
    }

    private var representedURL: URL? {
        model.map { URL(fileURLWithPath: $0.archivePath) }
    }

    private func openArchive(_ url: URL) {
        do {
            model = try loadArchiveModel(from: url)
            errorMessage = nil
        } catch {
            errorMessage = error.localizedDescription
        }
    }
}

// ── App Delegate ─────────────────────────────────────────────────────────

@available(macOS 14.0, *)
class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
    private var windowControllers: [NSWindowController] = []

    func applicationDidFinishLaunching(_ notification: Notification) {
        setupMenu()
        NSApp.setActivationPolicy(.regular)
        if windowControllers.isEmpty {
            newDropWindow()
        }
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        false
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag {
            newDropWindow()
        } else {
            windowControllers.first(where: { $0.window?.isVisible == true })?
                .window?.makeKeyAndOrderFront(nil)
        }
        sender.activate(ignoringOtherApps: true)
        return true
    }

    func application(_ application: NSApplication, open urls: [URL]) {
        guard let url = urls.first else { return }
        openArchiveWindow(url: url)
        application.activate(ignoringOtherApps: true)
    }

    func windowWillClose(_ notification: Notification) {
        guard let closingWindow = notification.object as? NSWindow else { return }
        windowControllers.removeAll { $0.window === closingWindow }
    }

    /// Create a new window showing the drop zone (no archive loaded).
    func newDropWindow() {
        let cv = ContentView()
        let win = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 600, height: 400),
                           styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                           backing: .buffered, defer: false)
        win.center()
        win.title = "Unarchiver"
        win.contentView = NSHostingView(rootView: cv)
        win.registerForDraggedTypes([.fileURL])
        retainAndShow(win)
    }

    /// Create a new window with the archive browser directly loaded.
    func newBrowserWindow(archivePath: String, archiveModel: ArchiveModel) {
        let content = ContentView(model: archiveModel)
        let win = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 820, height: 500),
                           styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                           backing: .buffered, defer: false)
        win.center()
        win.title = (archiveModel.archiveName as NSString).deletingPathExtension
        win.representedURL = URL(fileURLWithPath: archivePath)
        win.contentView = NSHostingView(rootView: content)
        win.registerForDraggedTypes([.fileURL])
        retainAndShow(win)
    }

    private func retainAndShow(_ window: NSWindow) {
        window.delegate = self
        window.isReleasedWhenClosed = false
        let controller = NSWindowController(window: window)
        windowControllers.append(controller)
        controller.showWindow(nil)
        window.makeKeyAndOrderFront(nil)
    }

    private func fileMenuItems() -> [NSMenuItem] {
        [
            withTarget(self, #selector(menuOpenArchive), { $0.title = "Open Archive…"; $0.keyEquivalent = "o" }),
            withTarget(self, #selector(menuCloseWindow), { $0.title = "Close Window"; $0.keyEquivalent = "w" }),
            NSMenuItem.separator(),
            withTarget(self, #selector(menuExtract), { $0.title = "Extract"; $0.keyEquivalent = "e" }),
        ]
    }

    func applicationDockMenu(_ sender: NSApplication) -> NSMenu? {
        let menu = NSMenu(title: "File")
        menu.items = fileMenuItems()
        return menu
    }

    func setupMenu() {
        let appMenu = NSMenuItem()
        appMenu.submenu = NSMenu(title: "Unarchiver")
        appMenu.submenu?.items = [
            withTarget(self, #selector(menuAbout), { $0.title = "About Unarchiver"; $0.keyEquivalent = "" }),
            NSMenuItem.separator(),
            NSMenuItem(title: "Quit Unarchiver", action: #selector(NSApp.terminate(_:)), keyEquivalent: "q")
        ]

        let fileMenu = NSMenuItem()
        fileMenu.submenu = NSMenu(title: "File")
        fileMenu.submenu?.items = fileMenuItems()

        let editMenu = NSMenuItem()
        editMenu.submenu = NSMenu(title: "Edit")
        editMenu.submenu?.items = [
            withTarget(self, #selector(menuSelectAll), { $0.title = "Select All"; $0.keyEquivalent = "a" }),
            withTarget(self, #selector(menuInvertSelection), { $0.title = "Invert Selection"; $0.keyEquivalent = "i" }),
        ]

        let viewMenu = NSMenuItem()
        viewMenu.submenu = NSMenu(title: "View")
        viewMenu.submenu?.items = [
            withTarget(self, #selector(menuSortByName), { $0.title = "Sort by Name"; $0.keyEquivalent = "" }),
            withTarget(self, #selector(menuSortBySize), { $0.title = "Sort by Size"; $0.keyEquivalent = "" }),
        ]

        let winMenu = NSMenuItem()
        winMenu.submenu = NSMenu(title: "Window")
        winMenu.submenu?.items = [
            withTarget(self, #selector(menuMinimize), { $0.title = "Minimize"; $0.keyEquivalent = "m" }),
            withTarget(self, #selector(menuZoom), { $0.title = "Zoom"; $0.keyEquivalent = "" }),
        ]

        let mainMenu = NSMenu(title: "")
        mainMenu.items = [appMenu, fileMenu, editMenu, viewMenu, winMenu]
        NSApp.mainMenu = mainMenu
        NSApp.windowsMenu = winMenu.submenu
    }

    // ── Menu action handlers ──
    @objc func menuOpenArchive() {
        NSApp.activate(ignoringOtherApps: true)
        let panel = NSOpenPanel()
        let importedTypes: [String: UTType] = [
            "ear": UTType(importedAs: "io.caeliq.unarchiver.ear-archive"),
            "bzip2": UTType(importedAs: "io.caeliq.unarchiver.bzip2-long-extension"),
        ]
        let extensions = [
            "zip", "jar", "war", "ear",
            "rar", "7z", "001",
            "tar", "tgz", "tbz2", "txz",
            "gz", "gzip", "bz2", "bzip2", "xz",
            "iso", "dmg",
        ]
        var seenTypes = Set<String>()
        panel.allowedContentTypes = extensions
            .compactMap { importedTypes[$0] ?? UTType(filenameExtension: $0) }
            .filter { seenTypes.insert($0.identifier).inserted }
        panel.allowsMultipleSelection = false
        guard panel.runModal() == .OK, let url = panel.url else { return }
        openArchiveWindow(url: url)
    }

    @objc func menuCloseWindow() { NSApp.keyWindow?.close() }
    @objc func menuMinimize() { NSApp.keyWindow?.miniaturize(nil) }
    @objc func menuZoom() { NSApp.keyWindow?.zoom(nil) }
    @objc func menuAbout() {
        NSApp.activate(ignoringOtherApps: true)
        NSApp.orderFrontStandardAboutPanel(nil)
    }

    /// Shared logic: open an archive file in a new browser window.
    func openArchiveWindow(url: URL) {
        guard let model = try? loadArchiveModel(from: url) else { return }
        if let blankController = windowControllers.first(where: { $0.window?.representedURL == nil }),
           let window = blankController.window {
            window.contentView = NSHostingView(rootView: ContentView(model: model))
            window.representedURL = url
            window.title = (model.archiveName as NSString).deletingPathExtension
            window.setContentSize(NSSize(width: 820, height: 500))
            window.makeKeyAndOrderFront(nil)
        } else {
            newBrowserWindow(archivePath: url.path, archiveModel: model)
        }
    }
    @objc func menuExtract() { NotificationCenter.default.post(name: .extractArchive, object: nil) }
    @objc func menuSelectAll() { NotificationCenter.default.post(name: .selectAll, object: nil) }
    @objc func menuInvertSelection() { NotificationCenter.default.post(name: .invertSelection, object: nil) }
    @objc func menuSortByName() { NotificationCenter.default.post(name: .sortByName, object: nil) }
    @objc func menuSortBySize() { NotificationCenter.default.post(name: .sortBySize, object: nil) }
}

private func withTarget(_ target: AnyObject, _ action: Selector, _ configure: (NSMenuItem) -> Void) -> NSMenuItem {
    let item = NSMenuItem(title: "", action: action, keyEquivalent: "")
    item.target = target
    configure(item)
    return item
}

private var appDelegate: AppDelegate? = nil

@_cdecl("unarchiver_run")
func unarchiver_run() {
    let app = NSApplication.shared
    let delegate = AppDelegate()
    app.delegate = delegate; appDelegate = delegate
    app.run()
}

// ── Helpers ──────────────────────────────────────────────────────────────

func formatBytes(_ b: Int64) -> String {
    let units = ["B","KB","MB","GB","TB"]
    var v = Double(b); var u = 0
    while v >= 1024 && u < units.count-1 { v /= 1024; u += 1 }
    return String(format: "%.1f %@", v, units[u])
}
