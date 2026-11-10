import SwiftUI

/// Design tokens lifted from Cursor's Agents Window ("glass") build.
///
/// The decompiled bundle ships the glass services but not the React view
/// layer, so what's reproduced here is what it does define: the base canvas
/// (`#181818` dark / `#FCFCFC` light), the three-step text ramp and four-step
/// icon ramp named by its CSS custom properties
/// (`--cursor-text-{primary,secondary,tertiary}`,
/// `--cursor-icon-{primary…quaternary}`, `--cursor-stroke-secondary`), and the
/// display constants in `glass-display-constants.js` — font sizes 13/12/12/11,
/// a 20pt line box and an 8pt spacing unit.
enum CursorTheme {

    // MARK: Surfaces

    /// `cPc` in glass-theme-service.js — the window canvas.
    static let canvas = dynamic(dark: 0x181818, light: 0xFCFCFC)
    /// One step up: the conversation column and prompt cards.
    static let surface = dynamic(dark: 0x1F1F1F, light: 0xFFFFFF)
    /// Hover/selection wash, kept low-contrast the way the agent window does.
    static let hover = dynamic(dark: 0x2A2A2A, light: 0xF0F0EE)

    // MARK: Text ramp

    static let textPrimary = dynamic(dark: 0xE6E6E6, light: 0x1A1A1A)
    static let textSecondary = dynamic(dark: 0x9B9B9B, light: 0x5F5F5C)
    static let textTertiary = dynamic(dark: 0x6E6E6E, light: 0x8A8A86)

    // MARK: Icon ramp

    static let iconPrimary = textPrimary
    static let iconSecondary = textSecondary
    static let iconTertiary = textTertiary
    static let iconQuaternary = dynamic(dark: 0x4A4A4A, light: 0xB4B4B0)

    // MARK: Strokes

    static let strokeSecondary = dynamic(dark: 0x2E2E2E, light: 0xE4E4E1)
    static let strokeFocused = dynamic(dark: 0x4C7DF0, light: 0x3B6FE0)

    // MARK: Metrics — glass-display-constants.js

    /// `idn` — base UI size.
    static let fontBase: CGFloat = 13
    /// `Ntr` / `vIb` — secondary rows.
    static let fontSmall: CGFloat = 12
    /// `bIb` — metadata, timestamps, section headers.
    static let fontTiny: CGFloat = 11
    /// `yIb` — the standard line box.
    static let lineHeight: CGFloat = 20
    /// `wIb` — the spacing unit everything is a multiple of.
    static let unit: CGFloat = 8

    static let rowHeight: CGFloat = 24
    static let radius: CGFloat = 6

    private static func dynamic(dark: Int, light: Int) -> Color {
        Color(nsColor: NSColor(name: nil) { appearance in
            let isDark = appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
            return NSColor(rgb: isDark ? dark : light)
        })
    }
}

private extension NSColor {
    convenience init(rgb: Int) {
        self.init(
            srgbRed: Double((rgb >> 16) & 0xFF) / 255,
            green: Double((rgb >> 8) & 0xFF) / 255,
            blue: Double(rgb & 0xFF) / 255,
            alpha: 1
        )
    }
}
