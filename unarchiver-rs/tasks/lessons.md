# Lessons

- In a Rust-hosted AppKit executable, do not allow `NSApplication.run()` to
  return merely because the last window closed. Explicitly define
  last-window termination behavior, retain windows through
  `NSWindowController`, and test the real red close control against the
  packaged app.
- Advertising document types in `Info.plist` is only half of Finder/Dock file
  opening. The application delegate must also implement the document-open
  callback and route it through the same loader used by in-app opening.
- When a user supplies a visual reference and asks for close stylistic
  alignment, preserve its dimensionality, restraint, palette, and composition
  before introducing novel geometry. Originality should come from the specific
  silhouette and details, not an unrelated art direction.
- Follow native macOS menu conventions: About belongs in the application menu,
  not File or the Dock context menu.
- A DMG container decoder is not sufficient for archive browsing. Verify that
  the selected dependency also parses the contained HFS+/HFSX or APFS
  filesystem and can stream individual files before integrating it.
- Bundle identifiers and custom UTIs must use the organization's owned
  reverse-DNS namespace. Keep that namespace consistent across Launch Services
  declarations instead of embedding a developer's personal name.
