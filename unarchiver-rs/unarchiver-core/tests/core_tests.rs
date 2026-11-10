use unarchiver_core::security::{validate_path_safety, validate_size_limits};
use unarchiver_core::registry::{Registry, PluginInfo};
use unarchiver_core::formats::zip::ZipExtractor;
use std::path::Path;

#[test]
fn test_security_limits() {
    assert!(validate_size_limits(100, 100).is_ok());
    assert!(validate_size_limits(11 * 1024 * 1024 * 1024, 100).is_err());
    assert!(validate_size_limits(100, 100_001).is_err());
}

#[test]
fn test_path_safety() {
    let base = Path::new("/tmp/test_base");
    let _ = std::fs::create_dir_all(base);

    let safe_path = Path::new("subdir/file.txt");
    assert!(validate_path_safety(base, safe_path).is_ok());

    let unsafe_path = Path::new("../../etc/passwd");
    assert!(validate_path_safety(base, unsafe_path).is_err());

    let _ = std::fs::remove_dir_all(base);
}

#[test]
fn test_registry() {
    let mut registry = Registry::new();
    let info = PluginInfo {
        name: "test_plugin".to_string(),
        extensions: vec![".test".to_string()],
        magic_bytes: vec![vec![0x50, 0x4B, 0x03, 0x04]],
    };

    registry.register(info, Box::new(ZipExtractor::new())).unwrap();

    assert_eq!(registry.find_by_extension(Path::new("test.test")), Some("test_plugin".to_string()));
    assert_eq!(registry.find_by_magic(&[0x50, 0x4B, 0x03, 0x04]), Some("test_plugin".to_string()));
}
