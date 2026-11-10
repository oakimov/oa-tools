//! FFI bridge — declares functions exported by the compiled Swift static library.

extern "C" {
    /// Run the NSApplication event loop (never returns).
    pub fn unarchiver_run();
}
