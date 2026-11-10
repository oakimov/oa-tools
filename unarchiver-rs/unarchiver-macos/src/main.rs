//! unarchiver-macos — native macOS archive extractor.
//! Bootstraps a Cocoa application with a SwiftUI front end via Rust→Swift FFI.

mod bridge;

use std::ffi::{CStr, CString};
use std::path::Path;
use std::sync::Mutex;
use unarchiver_core::extractor::{detect_archive_type, extract_all, member_matches_selection};
use unarchiver_core::registry::Registry;

// Leaked (never-dropped) globals — prevents segfault on exit when Rust dtors
// race with the Swift runtime teardown.  Box::leak ensures the OS reclaims
// the memory on process exit without running any destructors.
static REGISTRY: std::sync::OnceLock<&'static Mutex<Registry>> = std::sync::OnceLock::new();
static CURRENT_ARCHIVE: std::sync::OnceLock<&'static Mutex<Option<String>>> = std::sync::OnceLock::new();
static CURRENT_EXTRACTOR_NAME: std::sync::OnceLock<&'static Mutex<Option<String>>> = std::sync::OnceLock::new();

fn main() {
    let _ = REGISTRY.set(Box::leak(Box::new(Mutex::new(create_registry()))));
    let _ = CURRENT_ARCHIVE.set(Box::leak(Box::new(Mutex::new(None))));
    let _ = CURRENT_EXTRACTOR_NAME.set(Box::leak(Box::new(Mutex::new(None))));
    unsafe { bridge::unarchiver_run() };
}

/// Open an archive and return member list as JSON.
#[no_mangle]
pub extern "C" fn unarchiver_open(path: *const std::ffi::c_char) -> *mut std::ffi::c_char {
    let path_str = match unsafe { CStr::from_ptr(path) }.to_str() {
        Ok(s) => s.to_owned(),
        Err(_) => return std::ptr::null_mut(),
    };
    let archive_path = Path::new(&path_str);
    let registry = REGISTRY.get().unwrap().lock().unwrap();
    let extractor_name = match registry.find_by_extension(archive_path) {
        Some(n) => n,
        None => return std::ptr::null_mut(),
    };
    let extractor = match registry.get_extractor(&extractor_name) {
        Some(e) => e,
        None => return std::ptr::null_mut(),
    };
    let members = match extractor.get_members(archive_path) {
        Ok(m) => m,
        Err(_) => return std::ptr::null_mut(),
    };
    let archive_type = detect_archive_type(&registry, archive_path)
        .ok().flatten().map(|(t, _)| t).unwrap_or_default();
    let member_list: Vec<serde_json::Value> = members.iter().map(|m| {
        serde_json::json!({
            "name": m.name(),
            "size": m.size(),
            "is_dir": m.is_dir(),
            "packed_size": m.packed_size(),
            "modified": m.modified(),
            "created": m.created(),
            "accessed": m.accessed(),
            "crc": m.crc(),
            "encrypted": m.encrypted(),
            "method": m.method(),
            "attributes": m.attributes(),
            "comment": m.comment(),
            "host_os": m.host_os(),
        })
    }).collect();
    let response = serde_json::json!({"type": archive_type, "name": archive_path.file_name().and_then(|n| n.to_str()).unwrap_or(""), "members": member_list});
    drop(registry);
    if let Ok(mut cur) = CURRENT_ARCHIVE.get().unwrap().lock() { *cur = Some(path_str); }
    if let Ok(mut cur) = CURRENT_EXTRACTOR_NAME.get().unwrap().lock() { *cur = Some(extractor_name); }
    CString::new(response.to_string()).unwrap_or_default().into_raw()
}

#[no_mangle]
pub extern "C" fn unarchiver_free_string(ptr: *mut std::ffi::c_char) {
    if !ptr.is_null() { unsafe { drop(CString::from_raw(ptr)); } }
}

/// Extract a single member to a temp directory. Returns path to extracted file,
/// or null on error (including wrong/missing password for an encrypted member).
/// `password` is null for "no password"; non-null for an attempted password.
#[no_mangle]
pub extern "C" fn unarchiver_extract_to_temp(
    member_name: *const std::ffi::c_char,
    password: *const std::ffi::c_char,
) -> *mut std::ffi::c_char {
    let name = match unsafe { CStr::from_ptr(member_name) }.to_str() {
        Ok(s) => s, Err(_) => return std::ptr::null_mut(),
    };
    let pwd = if password.is_null() { None } else { unsafe { CStr::from_ptr(password) }.to_str().ok().map(|s| s.to_owned()) };
    let (archive_path_str, extractor_name) = {
        let a = CURRENT_ARCHIVE.get().unwrap().lock().unwrap();
        let e = CURRENT_EXTRACTOR_NAME.get().unwrap().lock().unwrap();
        (a.clone(), e.clone())
    };
    let (archive_path, extractor_name) = match (archive_path_str, extractor_name) {
        (Some(a), Some(e)) => (a, e),
        _ => return std::ptr::null_mut(),
    };
    let registry = REGISTRY.get().unwrap().lock().unwrap();
    let extractor = match registry.get_extractor(&extractor_name) {
        Some(e) => e, None => return std::ptr::null_mut(),
    };
    let tmp_dir = std::env::temp_dir().join(format!("unarchiver_{}", std::process::id()));
    let _ = std::fs::create_dir_all(&tmp_dir);

    // Validate path safety before extraction
    if unarchiver_core::security::validate_path_safety(&tmp_dir, Path::new(name)).is_err() {
        return std::ptr::null_mut();
    }
    let output_path = tmp_dir.join(name);
    if let Some(parent) = output_path.parent() { let _ = std::fs::create_dir_all(parent); }
    // Create a dummy member struct for extraction
    struct TempMember { name: String, size: u64, is_dir: bool }
    impl unarchiver_core::extractor::ArchiveMember for TempMember {
        fn name(&self) -> &str { &self.name }
        fn size(&self) -> u64 { self.size }
        fn is_dir(&self) -> bool { self.is_dir }
    }
    let member = TempMember { name: name.to_string(), size: 0, is_dir: false };
    match extractor.extract_member(&member, Path::new(&archive_path), &tmp_dir, pwd.as_deref()) {
        Ok(_) => CString::new(output_path.to_string_lossy().as_ref()).unwrap_or_default().into_raw(),
        Err(_) => std::ptr::null_mut(),
    }
}

/// Extract specific members by JSON array of names.
#[no_mangle]
pub extern "C" fn unarchiver_extract_members(
    members_json: *const std::ffi::c_char,
    output_dir: *const std::ffi::c_char,
    password: *const std::ffi::c_char,
) -> i32 {
    let json_str = match unsafe { CStr::from_ptr(members_json) }.to_str() {
        Ok(s) => s, Err(_) => return -1,
    };
    let o_dir = match unsafe { CStr::from_ptr(output_dir) }.to_str() {
        Ok(s) => Path::new(s).to_owned(), Err(_) => return -1,
    };
    let pwd = if password.is_null() { None } else { unsafe { CStr::from_ptr(password) }.to_str().ok().map(|s| s.to_owned()) };
    let names: Vec<String> = match serde_json::from_str(json_str) {
        Ok(v) => v, Err(_) => return -1,
    };
    let (archive_path_str, extractor_name) = {
        let a = CURRENT_ARCHIVE.get().unwrap().lock().unwrap();
        let e = CURRENT_EXTRACTOR_NAME.get().unwrap().lock().unwrap();
        (a.clone(), e.clone())
    };
    let (archive_path, extractor_name) = match (archive_path_str, extractor_name) {
        (Some(a), Some(e)) => (a, e),
        _ => return -1,
    };
    let registry = REGISTRY.get().unwrap().lock().unwrap();
    let extractor = match registry.get_extractor(&extractor_name) {
        Some(e) => e, None => return -1,
    };
    // List all members to find the ones matching the requested names
    let all_members = match extractor.get_members(Path::new(&archive_path)) {
        Ok(m) => m, Err(_) => return -1,
    };
    let selected: Vec<&dyn unarchiver_core::extractor::ArchiveMember> = all_members
        .iter()
        .filter(|member| member_matches_selection(member.name(), &names))
        .map(|member| member.as_ref())
        .collect();
    for member in &selected {
        if unarchiver_core::security::validate_path_safety(&o_dir, Path::new(&member.name())).is_err() {
            return -1;
        }
    }
    if extractor
        .extract_members(&selected, Path::new(&archive_path), &o_dir, pwd.as_deref())
        .is_err()
    {
        return -1;
    }
    0
}

/// Extract all members.
#[no_mangle]
pub extern "C" fn unarchiver_extract_all(output_dir: *const std::ffi::c_char, password: *const std::ffi::c_char) -> i32 {
    let o_dir = match unsafe { CStr::from_ptr(output_dir) }.to_str() {
        Ok(s) => Path::new(s).to_owned(), Err(_) => return -1,
    };
    let pwd = if password.is_null() { None } else { unsafe { CStr::from_ptr(password) }.to_str().ok().map(|s| s.to_owned()) };
    let (archive_path, extractor_name) = {
        let a = CURRENT_ARCHIVE.get().unwrap().lock().unwrap();
        let e = CURRENT_EXTRACTOR_NAME.get().unwrap().lock().unwrap();
        (a.clone(), e.clone())
    };
    let (archive_path, extractor_name) = match (archive_path, extractor_name) {
        (Some(a), Some(e)) => (a, e),
        _ => return -1,
    };
    let registry = REGISTRY.get().unwrap().lock().unwrap();
    let extractor = match registry.get_extractor(&extractor_name) {
        Some(e) => e, None => return -1,
    };
    match extract_all(extractor, Path::new(&archive_path), &o_dir, pwd.as_deref()) {
        Ok(_) => 0, Err(_) => -1,
    }
}

fn create_registry() -> Registry {
    use unarchiver_core::registry::PluginInfo;
    use unarchiver_core::formats::{zip::ZipExtractor, tar::TarExtractor, sevenzip::SevenZipExtractor, rar::RarExtractor, iso::IsoExtractor, dmg::DmgExtractor, compressor::CompressorExtractor};
    let mut r = Registry::new();
    macro_rules! reg {
        ($name:expr, $exts:expr, $magic:expr, $cls:expr) => {
            let _ = r.register(PluginInfo { name: $name.into(), extensions: $exts.iter().map(|s| s.to_string()).collect(), magic_bytes: $magic.iter().map(|v| v.to_vec()).collect() }, Box::new($cls));
        };
    }
    reg!("zip",      &["zip","jar","war","ear"],            &[b"PK\x03\x04" as &[u8]], ZipExtractor::new());
    reg!("tar",      &["tar"],                               &[b"ustar\x00"], TarExtractor::new());
    reg!("tar.gz",   &["tar.gz","tgz"],                      &[b"\x1f\x8b"], TarExtractor::new());
    reg!("tar.bz2",  &["tar.bz2","tbz2"],                    &[b"BZh"], TarExtractor::new());
    reg!("tar.xz",   &["tar.xz","txz"],                      &[b"\xfd7zXZ\x00"], TarExtractor::new());
    reg!("7z",       &["7z","001"],                          &[b"7z\xbc\xaf\x27\x1c"], SevenZipExtractor::new());
    reg!("rar",      &["rar"],                               &[b"Rar!\x1a\x07\x00"], RarExtractor::new());
    reg!("iso",      &["iso"],                               &[b"CD001"], IsoExtractor::new());
    // UDIF trailer magic is "koly" near EOF; detection is by extension.
    reg!("dmg",      &["dmg"],                               &[] as &[&[u8]], DmgExtractor::new());
    reg!("gzip",     &["gz","gzip"],                         &[b"\x1f\x8b"], CompressorExtractor::new());
    reg!("bzip2",    &["bz2","bzip2"],                       &[b"BZh"], CompressorExtractor::new());
    reg!("xz",       &["xz"],                                &[b"\xfd7zXZ\x00"], CompressorExtractor::new());
    r
}
