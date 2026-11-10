import SwiftUI

/// Centre column, modelled on an Agents Window turn.
///
/// The shape being matched: the human turn sits in a bordered card, the
/// assistant's prose runs flat on the canvas with inline code as a tinted chip
/// and bold-led bullets, and everything the agent *did* collapses to a single
/// muted status line ("Worked for 6s", "Finished 2 background tasks") that
/// expands only if you ask. No per-message timestamps — the transcript reads as
/// prose, and the age of the whole conversation lives in the sidebar row.
struct ConversationView: View {
    @EnvironmentObject var store: Store
    @State private var expandedGroups: Set<Int> = []

    /// A run of consecutive messages that render as one unit.
    private enum Turn: Identifiable {
        case prose(id: Int, role: String, text: String)
        case activity(id: Int, steps: [String])

        var id: Int {
            switch self {
            case .prose(let id, _, _): id
            case .activity(let id, _): id
            }
        }
    }

    /// Collapse the transcript into turns: tool traffic is the majority of most
    /// sessions and reads as texture, so consecutive tool messages fold into one
    /// activity group rather than a wall of blocks.
    private var turns: [Turn] {
        var out: [Turn] = []
        var pending: [String] = []

        func flush() {
            guard !pending.isEmpty else { return }
            out.append(.activity(id: out.count, steps: pending))
            pending = []
        }

        for message in store.messages {
            let text = message.text.trimmingCharacters(in: .whitespacesAndNewlines)
            if text.isEmpty { continue }
            if text.hasPrefix("[tool call]") || text.hasPrefix("[tool result]") {
                pending.append(text)
                continue
            }
            flush()
            out.append(.prose(id: out.count, role: message.role.lowercased(), text: text))
        }
        flush()
        return out
    }

    var body: some View {
        VStack(spacing: 0) {
            header
            if store.messages.isEmpty {
                empty
            } else {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: CursorTheme.unit * 2) {
                        ForEach(turns) { turn in
                            switch turn {
                            case .prose(_, let role, let text):
                                if role.hasPrefix("user") {
                                    userTurn(text)
                                } else {
                                    MarkdownText(text)
                                }
                            case .activity(let id, let steps):
                                activityGroup(id: id, steps: steps)
                            }
                        }
                    }
                    .frame(maxWidth: 720, alignment: .leading)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, CursorTheme.unit * 3)
                    .padding(.vertical, CursorTheme.unit * 2)
                }
            }
        }
        .background(CursorTheme.canvas)
    }

    // MARK: - Pieces

    @ViewBuilder
    private var header: some View {
        if case .session(let tool, let handle) = store.selection,
           let session = store.session(SessionRef(tool: tool, handle: handle)) {
            HStack(spacing: 6) {
                Text(session.name)
                    .font(.system(size: CursorTheme.fontBase))
                    .foregroundStyle(CursorTheme.textPrimary)
                    .lineLimit(1)
                if !session.exportable {
                    Image(systemName: "icloud")
                        .font(.system(size: CursorTheme.fontTiny))
                        .foregroundStyle(CursorTheme.iconQuaternary)
                }
                Spacer()
                Text(tool)
                    .font(.system(size: CursorTheme.fontTiny))
                    .foregroundStyle(CursorTheme.textTertiary)
            }
            .padding(.horizontal, CursorTheme.unit * 3)
            .frame(height: 38)
            Divider().overlay(CursorTheme.strokeSecondary)
        }
    }

    private var empty: some View {
        VStack(spacing: 6) {
            Spacer()
            Image(systemName: "bubble.left.and.bubble.right")
                .font(.system(size: 26))
                .foregroundStyle(CursorTheme.iconQuaternary)
            Text("No conversation selected")
                .font(.system(size: CursorTheme.fontBase))
                .foregroundStyle(CursorTheme.textSecondary)
            Text("Pick one in the sidebar, or drag it onto another tool to copy it.")
                .font(.system(size: CursorTheme.fontSmall))
                .foregroundStyle(CursorTheme.textTertiary)
            Spacer()
        }
        .frame(maxWidth: .infinity)
    }

    private func userTurn(_ text: String) -> some View {
        MarkdownText(text)
            .padding(CursorTheme.unit + 4)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                RoundedRectangle(cornerRadius: 10)
                    .fill(CursorTheme.surface)
                    .overlay(
                        RoundedRectangle(cornerRadius: 10)
                            .stroke(CursorTheme.strokeSecondary, lineWidth: 1)
                    )
            )
    }

    /// "Worked for 6s" / "Finished 2 background tasks" — one muted line standing
    /// in for a run of tool calls, expandable to the individual steps.
    private func activityGroup(id: Int, steps: [String]) -> some View {
        let expanded = expandedGroups.contains(id)
        return VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 5) {
                Image(systemName: expanded ? "chevron.down" : "chevron.right")
                    .font(.system(size: 9, weight: .semibold))
                    .foregroundStyle(CursorTheme.iconQuaternary)
                Text(summary(for: steps))
                    .font(.system(size: CursorTheme.fontBase))
                    .foregroundStyle(CursorTheme.textTertiary)
            }
            .contentShape(Rectangle())
            .onTapGesture {
                if expanded { expandedGroups.remove(id) } else { expandedGroups.insert(id) }
            }

            if expanded {
                VStack(alignment: .leading, spacing: 3) {
                    ForEach(Array(steps.enumerated()), id: \.offset) { _, step in
                        Text(firstLine(of: step))
                            .font(.system(size: CursorTheme.fontTiny, design: .monospaced))
                            .foregroundStyle(CursorTheme.textTertiary)
                            .lineLimit(2)
                            .textSelection(.enabled)
                    }
                }
                .padding(.leading, 14)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    /// Name the tools actually used rather than counting opaque "steps".
    private func summary(for steps: [String]) -> String {
        var names: [String] = []
        for step in steps where step.hasPrefix("[tool call]") {
            let body = step.dropFirst("[tool call] ".count)
            let name = body.prefix(while: { $0 != ":" })
            let trimmed = name.trimmingCharacters(in: .whitespaces)
            if !trimmed.isEmpty && !names.contains(trimmed) { names.append(trimmed) }
        }
        let calls = steps.filter { $0.hasPrefix("[tool call]") }.count
        if names.isEmpty {
            return steps.count == 1 ? "Read 1 output" : "Read \(steps.count) outputs"
        }
        let listed = names.prefix(3).joined(separator: ", ")
        let extra = names.count > 3 ? " and \(names.count - 3) more" : ""
        return "Worked with \(listed)\(extra) · \(calls) call\(calls == 1 ? "" : "s")"
    }

    private func firstLine(of step: String) -> String {
        let line = step.split(separator: "\n", maxSplits: 1).first.map(String.init) ?? step
        return line
            .replacingOccurrences(of: "[tool call] ", with: "")
            .replacingOccurrences(of: "[tool result]", with: "output")
    }
}

/// Minimal renderer for the subset the transcripts actually contain: headings,
/// fenced code, `code` as a tinted chip, **bold**, and `-`/`*` bullets.
struct MarkdownText: View {
    private let blocks: [Block]

    private enum Block: Identifiable {
        case paragraph(id: Int, text: String)
        case bullet(id: Int, text: String)
        case heading(id: Int, level: Int, text: String)
        case code(id: Int, text: String)

        var id: Int {
            switch self {
            case .paragraph(let id, _), .bullet(let id, _),
                 .heading(let id, _, _), .code(let id, _): id
            }
        }
    }

    init(_ raw: String) {
        var out: [Block] = []
        var paragraph: [String] = []
        var fence: [String] = []
        var inFence = false

        func flush() {
            let joined = paragraph.joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
            if !joined.isEmpty { out.append(.paragraph(id: out.count, text: joined)) }
            paragraph = []
        }

        for line in raw.components(separatedBy: "\n") {
            let trimmed = line.trimmingCharacters(in: .whitespaces)

            if trimmed.hasPrefix("```") {
                if inFence {
                    out.append(.code(id: out.count, text: fence.joined(separator: "\n")))
                    fence = []
                } else {
                    flush()
                }
                inFence.toggle()
                continue
            }
            if inFence {
                fence.append(line)
                continue
            }
            if trimmed.hasPrefix("#") {
                let hashes = trimmed.prefix(while: { $0 == "#" }).count
                if hashes <= 4, trimmed.dropFirst(hashes).hasPrefix(" ") {
                    flush()
                    out.append(.heading(id: out.count, level: hashes,
                                        text: String(trimmed.dropFirst(hashes + 1))))
                    continue
                }
            }
            if trimmed.hasPrefix("- ") || trimmed.hasPrefix("* ") || trimmed.hasPrefix("• ") {
                flush()
                out.append(.bullet(id: out.count, text: String(trimmed.dropFirst(2))))
            } else {
                paragraph.append(line)
            }
        }
        // An unterminated fence still has to render rather than vanish.
        if inFence && !fence.isEmpty {
            out.append(.code(id: out.count, text: fence.joined(separator: "\n")))
        }
        flush()
        blocks = out
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            ForEach(blocks) { block in
                switch block {
                case .paragraph(_, let text):
                    Text(Self.styled(text))
                        .font(.system(size: CursorTheme.fontBase))
                        .foregroundStyle(CursorTheme.textPrimary)
                        .lineSpacing(4)
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                case .bullet(_, let text):
                    HStack(alignment: .top, spacing: 8) {
                        Text("•")
                            .font(.system(size: CursorTheme.fontBase))
                            .foregroundStyle(CursorTheme.textTertiary)
                        Text(Self.styled(text))
                            .font(.system(size: CursorTheme.fontBase))
                            .foregroundStyle(CursorTheme.textPrimary)
                            .lineSpacing(4)
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .padding(.leading, 4)

                case .heading(_, let level, let text):
                    Text(Self.styled(text))
                        .font(.system(size: level <= 2 ? CursorTheme.fontBase + 1 : CursorTheme.fontBase,
                                      weight: .semibold))
                        .foregroundStyle(CursorTheme.textPrimary)
                        .padding(.top, 4)
                        .frame(maxWidth: .infinity, alignment: .leading)

                case .code(_, let text):
                    Text(text)
                        .font(.system(size: CursorTheme.fontSmall, design: .monospaced))
                        .foregroundStyle(CursorTheme.textSecondary)
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(CursorTheme.unit)
                        .background(
                            RoundedRectangle(cornerRadius: CursorTheme.radius)
                                .fill(CursorTheme.surface)
                                .overlay(
                                    RoundedRectangle(cornerRadius: CursorTheme.radius)
                                        .stroke(CursorTheme.strokeSecondary, lineWidth: 1)
                                )
                        )
                }
            }
        }
    }

    /// Markdown inline parsing, then restyle code spans as chips. Parsed with
    /// `inlineOnlyPreservingWhitespace` so hard-wrapped prose keeps its breaks.
    static func styled(_ raw: String) -> AttributedString {
        let options = AttributedString.MarkdownParsingOptions(
            allowsExtendedAttributes: true,
            interpretedSyntax: .inlineOnlyPreservingWhitespace,
            failurePolicy: .returnPartiallyParsedIfPossible
        )
        guard var attributed = try? AttributedString(markdown: raw, options: options) else {
            return AttributedString(raw)
        }
        for run in attributed.runs where run.inlinePresentationIntent?.contains(.code) == true {
            attributed[run.range].font = .system(size: CursorTheme.fontSmall, design: .monospaced)
            attributed[run.range].foregroundColor = CursorTheme.textPrimary
            attributed[run.range].backgroundColor = CursorTheme.hover
        }
        return attributed
    }
}
