// Compiles the Swift UI layer into a static library and links it.
// The Swift source files live in src/swift/ and are compiled with swiftc.

use std::path::PathBuf;
use std::process::Command;

fn main() {
    let swift_dir: PathBuf = "src/swift".into();
    let out_dir = std::env::var("OUT_DIR").unwrap();
    let lib_path = format!("{}/libunarchiver_swift.a", out_dir);

    // Rebuild when Swift files change.
    println!("cargo:rerun-if-changed={}", swift_dir.join("lib.swift").display());
    println!("cargo:rerun-if-changed={}", swift_dir.join("bridge.h").display());

    let sdk_output = Command::new("xcrun")
        .args(["--show-sdk-path", "--sdk", "macosx"])
        .output()
        .expect("xcrun failed — is Xcode installed?");

    assert!(sdk_output.status.success(), "xcrun --show-sdk-path failed (exit {:?})", sdk_output.status.code());

    let sdk_path = String::from_utf8(sdk_output.stdout)
        .expect("invalid SDK path")
        .trim()
        .to_string();

    let status = Command::new("swiftc")
        .args([
            "-emit-library",
            "-static",
            "-o", &lib_path,
            "-module-name", "unarchiver_swift",
            "-sdk", &sdk_path,
            "-import-objc-header",
            &swift_dir.join("bridge.h").display().to_string(),
            // Match the Swift arch to the Rust target (arm64 vs x86_64)
        "-target", &format!("{}-apple-macosx14.0", match std::env::var("TARGET").as_deref() {
            Ok("aarch64-apple-darwin") => "arm64",
            _ => "x86_64",
        }),
            "-Xlinker", "-rpath",
            "-Xlinker", "/usr/lib/swift",
        ])
        .arg(swift_dir.join("lib.swift"))
        .status()
        .expect("swiftc failed — is Xcode installed?");

    assert!(status.success(), "swiftc exited with non-zero status");

    println!("cargo:rustc-link-search=native={}", out_dir);
    println!("cargo:rustc-link-lib=static=unarchiver_swift");
    println!("cargo:rustc-link-lib=framework=AppKit");
    println!("cargo:rustc-link-lib=framework=Foundation");
    println!("cargo:rustc-link-lib=framework=UniformTypeIdentifiers");

    if let Ok(toolchain) = std::env::var("TOOLCHAIN_DIR") {
        println!("cargo:rustc-link-search={}/usr/lib/swift/macosx", toolchain);
    } else {
        println!("cargo:rustc-link-search=/usr/lib/swift");
    }
}
