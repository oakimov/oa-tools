# Unarchiver

Native macOS archive browser and extractor with a Rust core and SwiftUI/AppKit
interface.

## Build and test

```sh
cd unarchiver-core
cargo test

cd ../unarchiver-macos
cargo build --release

cd ..
go run scripts/bundle-macos.go --skip-build
open unarchiver-macos/target/release/Unarchiver.app
```

Run `go run scripts/bundle-macos.go` without `--skip-build` to build and package
in one step. Set `SIGN_IDENTITY` to use a distribution signing identity;
otherwise the script creates an ad-hoc signed local build.

The bundler embeds non-system dynamic libraries referenced by the executable
under `Contents/Frameworks` and rewrites their load paths so the `.app` does not
depend on the build machine's MacPorts installation.

## Application icon

The original icon artwork is stored in `assets/AppIcon.png`, with the packaged
multi-resolution icon at `assets/AppIcon.icns`. The bundle copies the ICNS file
into `Contents/Resources`, and `CFBundleIconFile` selects it at runtime. The
empty archive window reads the same application icon from AppKit.

`scripts/make-icns.go` can package a standard `.iconset` directory when the
system `iconutil` refuses to compile an otherwise valid iconset.

## Window and Dock behavior

- Drop an archive onto either the empty drop zone or an existing archive
  browser. A successful drop replaces the archive in that window and resets its
  browser state.
- Right-click the running app's Dock icon for the same Open Archive, Close
  Window, and Extract actions shown in the File menu.
- Closing the last window leaves the app running in the Dock. Clicking its Dock
  icon creates a new empty archive window.
- Dropping a supported archive onto the app's Dock icon, double-clicking it in
  Finder, or choosing Open With → Unarchiver sends the file to the running app.
  If only an empty drop window exists, that window becomes the archive browser.
- The `io.caeliq.unarchiver` bundle advertises itself to macOS as an alternate
  viewer for ZIP/JAR/WAR/EAR, RAR, 7z/001, TAR/TGZ/TBZ2/TXZ, gzip, bzip2, XZ,
  ISO, and DMG files. Installing or launching the packaged app makes it
  available through Finder's Open With menu without forcing it to become the
  default application.

## DMG support

DMGs are opened without mounting. The Rust core uses `dpp` to decode the UDIF
container, select its primary HFS+/HFSX or APFS filesystem partition, and show
the files and directories inside that volume. HFS+ implementation-only
directories are hidden. Extraction streams selected files through one
filesystem session and creates only relative symlinks that remain inside the
chosen output directory.

Encrypted DMGs and filesystem-compressed, cloned, or snapshot-backed APFS data
are not supported by the current pure-Rust reader.
