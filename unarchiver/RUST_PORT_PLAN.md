# Rust + SwiftUI Port Plan

Rewrite `unarchiver` as a Rust core with a native SwiftUI front end (direct Rust↔Swift FFI bridge — no Tauri, no webview, no HTML, no CLI). GUI takes inspiration from **7-Zip File Manager**'s single-pane breadcrumb layout (current directory path bar + flat file list + double-click navigation) — this is the target design, not a two-pane tree+list layout. The app should be a genuinely modern, attractive native macOS app — not a boxes-and-ASCII reskin. Use existing crates/libraries wherever they cover a need — don't hand-roll parsers already solved upstream.

Consult with Context7 MCP server, or do web searches using brave-search MCP server when you lack training data. Ensure you are using the latest and greatest versions of crates you are using. Examine current date and ensure that what you are developing is up to date. When such investigation is required, launch a subagent with a clear task. Do not proceed or invent responses until the question was fully clarified.

## Architecture

```
unarchiver-rs/
├── unarchiver-core/              Rust lib crate — all extraction logic (no I/O prompts, no printing)
│   ├── src/
│   │   ├── registry.rs           Format trait + static registry (replaces registry.py)
│   │   ├── extractor.rs          `ArchiveExtractor` trait + `detect_archive_type` + `extract_all` (replaces archive_helpers.py)
│   │   ├── security.rs           path-traversal, size/count limits
│   │   └── formats/
│   │       ├── zip.rs            `zip` crate
│   │       ├── sevenzip.rs       `sevenz-rust`
│   │       ├── tar.rs            `tar` + `flate2` / `bzip2` / `xz2`
│   │       ├── compressor.rs     gzip/bzip2/xz single-file, same crates as tar.rs
│   │       ├── rar.rs            `unrar` crate
│   │       ├── iso.rs            `hadris-iso`
│   │       └── dmg.rs            `dpp` (UDIF + HFS+/HFSX/APFS, no mounting)
│   └── tests/core_tests.rs       security + registry tests
└── unarchiver-macos/             Native macOS SwiftUI app (replaces archive_ui.py) — only UI, no CLI target
    ├── src/
    │   ├── main.rs               `#[no_mangle] extern "C"` FFI exports; `Box::leak` globals for Swift-safe lifetimes
    │   ├── bridge.rs             Swift-facing helpers
    │   ├── build.rs              compiles Swift via `swiftc`
    │   └── swift/
    │       ├── lib.swift         SwiftUI app + `RustBridge` + `QuickLookUI` + `NSTableView`-backed file list
    │       └── bridge.h          C FFI declarations consumed by Swift
    ├── Info.plist
    ├── unarchiver.entitlements
    └── scripts/bundle-macos.go
```

There is **no Tauri plugin crate**. The macOS app calls `unarchiver-core` directly through C-ABI FFI.

## Component Mapping

| Python | Rust/Swift | Notes |
|---|---|---|
| `registry.py` | `unarchiver-core::registry` | trait-based static registration, no dynamic plugin loading (compiled in) |
| `archive_helpers.py` `ArchiveExtractor` | `unarchiver-core::extractor::ArchiveExtractor` trait | `Result<T, ArchiveError>` replaces exceptions |
| `plugins/*_plugin.py` | `unarchiver-core::formats::*` | one module per format, thin wrapper around the chosen crate |
| `archive_tool.py` (CLI) | — dropped — | no CLI target; SwiftUI app is the only entry point |
| `archive_ui.py` (prompt_toolkit TUI) | `unarchiver-macos/src/swift/lib.swift` | **7-Zip File Manager style**: single-pane breadcrumb navigation (current path bar + flat file list), double-click to descend, toolbar actions, `@Observable` view model — not a two-pane tree+list `NavigationSplitView` |
| magic-byte/extension detection | `unarchiver-core::registry::detect_archive_type` | same two-phase algorithm (magic bytes first, extension fallback) |
| security limits (10GB, 100k files, 3 password attempts) | `unarchiver-core::security` | unchanged constants/behavior |
| `get_password()` prompt | try-extract-then-prompt flow | app attempts extract with `nil` password first; on failure shows a password sheet and retries — `is_encrypted()` is **not** consulted (deferred to extract dialog) |
| `tqdm` progress | Rust background thread → progress callback through FFI → SwiftUI `ProgressView` | |

## Functional Parity Checklist (behavior, not visual layout)

- **Single-pane breadcrumb layout** (7-Zip File Manager style): current-directory path bar across the top, flat file list below; double-click a folder to descend, breadcrumb segments to ascend — *not* a two-pane tree+list `NavigationSplitView`
- File list backed by `NSTableView` (via `NSViewRepresentable`) for reliable double-click handling
- Primary actions (Extract / Preview / Select / Deselect / Up) as a toolbar with icon buttons + standard macOS keyboard shortcuts
- Status bar: selection count, sort key/direction, filter query — styled as a slim native bottom bar
- Preview: text/hex toggle, scrollable, opened via double-click or Space, dismissed via Esc — rendered as an inspector panel or sheet with monospace styling for content
- Select-all in current directory, individual toggle-select, deselect
- Filter-as-you-type (native search field, not a modal filter mode)
- Sort by name / size / type, toggle ascending/descending (column header clicks, standard macOS list sorting)
- Password-protected archive flow via `SecureField` sheet, triggered by extract-failure-then-prompt (not by an `is_encrypted()` probe)
- Drag-and-drop archive file onto the window as an additional way to open (native affordance; confirm scope with user since it's new vs. the TUI)

Visual direction: native macOS look (SF Symbols, system fonts/colors, light/dark mode support) rather than a literal recreation of the TUI's panel borders and ASCII markers.

## Rust ↔ Swift Bridge

- `unarchiver-core` is UI-agnostic and has no Swift/FFI dependency — unit-testable standalone against existing sample archives.
- `unarchiver-macos/src/main.rs` exports `#[no_mangle] extern "C"` functions; Swift consumes them via `bridge.h` (C header). **No Tauri, no webview, no JS, no HTML.**
- Globals (`REGISTRY`, `CURRENT_ARCHIVE`, `CURRENT_EXTRACTOR_NAME`) are `Box::leak`-ed to avoid Swift teardown segfaults — intentional, not a bug.
- Extraction runs on a Rust background thread; progress pushed to Swift through an FFI callback, consumed in the view model.

## Crate Choices (existing crates only, verify license/maintenance before locking in)

- `zip` 0.6, `tar` 0.4, `flate2` 1.0, `bzip2` 0.4, `xz2` 0.1 — pure Rust / bindings, actively maintained
- `sevenz-rust` 0.5 — 7z
- `unrar` 0.5 — RAR (bindings to unrar lib)
- `hadris-iso` 2.0.0-rc.4 — ISO 9660
- `dpp` 0.4.2 — pure-Rust DMG container and HFS+/HFSX/APFS filesystem
  browsing/extraction without mounting
- `indicatif` 0.17 — progress (core side)
- `tempfile` 3.8, `walkdir` 2.4, `chrono` 0.4 — supporting
- `serde`/`serde_json` for Codable-compatible payloads across the FFI boundary

## Phases

1. **Core crate** — port `archive_helpers.py` + `registry.py` semantics using the crates above; unit tests against existing sample archives (list + extract + validate).
2. **Format modules** — port each `plugins/*.py` one at a time (zip → tar family → compressor → 7z → rar → iso), each backed by an existing crate, each with a round-trip test.
3. **FFI bridge** — define `extern "C"` exports in `main.rs` and the matching `bridge.h`; wire Swift `RustBridge` to call them; wire progress callbacks.
4. **SwiftUI app** — build the 7-Zip-style breadcrumb browser (path bar + `NSTableView`-backed file list), preview sheet, selection + extract flow, password sheet, matching the target design with a modern native look.
5. **Parity pass** — check off the checklist above against the running app; close any gaps.

## Out of Scope

- CLI entry point (explicitly dropped)
- Tauri plugin layer (explored, then dropped in favor of direct FFI)
- Non-Apple platforms (SwiftUI is Apple-only)
- Feature additions beyond current Python tool's capabilities, unless requested

## Review

### Archive replacement and Dock menu

- Archive loading is shared by the drop zone, existing browser windows, and
  File/Dock menu actions.
- Dropping an archive onto a populated window replaces its model, resets the
  browser view state, and updates the window title.
- `applicationDockMenu(_:)` builds its items through the same factory as the
  File menu, keeping Open Archive, Close Window, and Extract in sync.
- The macOS bundler now embeds non-system dynamic libraries, rewrites their load
  paths, and signs them with the app. Ad-hoc local builds omit hardened runtime
  because ad-hoc signatures do not share a signing team; builds using
  `SIGN_IDENTITY` retain hardened runtime.
- Verification: `cargo test` passes all five core tests, the macOS release build
  succeeds, the packaged app passes strict deep signature validation, launches,
  and opens a ZIP fixture with the expected member list.

### Last-window lifecycle and external archive opening

- The app explicitly returns `false` from
  `applicationShouldTerminateAfterLastWindowClosed(_:)`, so the red close
  control closes only the window.
- `NSWindowController` instances retain open windows and are removed when their
  corresponding window closes.
- Dock reopen creates a new drop window when no windows are visible.
- `application(_:open:)` routes Finder, Open With, and Dock-icon archive drops
  through the shared archive-loading path.
- DMG is included in both the Open panel and the app's registered document
  types.
- Acceptance verification closed the last window twice using its red control;
  the app process remained running. macOS document-open events then opened two
  different ZIP fixtures with their expected member lists, including when no
  window was visible.

### Application icon

- Added original flat icon artwork using a warm ochre archive silhouette and
  burgundy zipper, with distinct fold and pull geometry.
- Generated a transparent PNG master and a validated multi-resolution ICNS.
- Added `CFBundleIconFile` and verified the packaged, signed app contains the
  icon under `Contents/Resources`.

### Filesystem-level DMG browsing

- Replaced partition-only `dmgwiz` handling with `dpp` 0.4.2.
- DMG member listing now walks the primary HFS+/HFSX or APFS volume and exposes
  real files and directories instead of synthetic partition `.img` files.
- HFS+ private implementation directories are filtered from the browser.
- Multi-file extraction opens the DMG filesystem once, streams regular files,
  and creates symlinks only after file writes and only when their targets remain
  inside the extraction root.
- Verification covers default-volume listing, real file-content extraction,
  rejection of synthetic partition members, private-directory filtering, and
  symlink containment. All six core tests pass.

### Launch Services archive advertisement

- Changed the application bundle identifier to the company-owned reverse-DNS
  identifier `io.caeliq.unarchiver`.
- Corrected the current macOS UTIs for 7-Zip and XZ and registered all aliases
  supported by the Rust registry: ZIP/JAR/WAR/EAR, RAR, 7z/001,
  TAR/TGZ/TBZ2/TXZ, gzip, bzip2, XZ, ISO, and DMG.
- Added imported UTIs under the `io.caeliq.unarchiver` namespace for EAR and
  the long BZIP2 extension. The dynamic `.001` type uses an extension binding,
  because macOS does not assign it a stable declared UTI.
- Declared Unarchiver as an alternate `Viewer`, reflecting that it browses and
  extracts archives without modifying them or taking over users' defaults.
- The Open panel uses the same extension set as the Launch Services
  declarations.
- Verification rebuilt and signed the app, registered it with Launch Services,
  resolved it by the `io.caeliq.unarchiver` bundle identifier, and confirmed
  `NSWorkspace` offers it for all 21 supported filename variants.
