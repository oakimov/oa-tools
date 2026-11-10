use std::path::PathBuf;
use unarchiver_core::extractor::ArchiveExtractor;
use unarchiver_core::formats::dmg::DmgExtractor;

fn sample_dmg() -> PathBuf {
    // Created earlier via hdiutil; fall back to env override.
    let candidates = [
        std::env::var_os("UNARCHIVER_TEST_DMG").map(PathBuf::from),
        Some(PathBuf::from(
            "/var/folders/0x/dp0p84vd1g9dthl0v0hdf7xw0000gn/T/tmp.AnxGQ3vYit/test.dmg",
        )),
    ];
    for c in candidates.into_iter().flatten() {
        if c.is_file() {
            return c;
        }
    }
    panic!("Set UNARCHIVER_TEST_DMG to a .dmg path for this test");
}

#[test]
fn dpp_lists_and_extracts_files_from_default_volume() {
    let dmg = sample_dmg();
    let extractor = DmgExtractor::new();
    let members = extractor
        .get_members(&dmg)
        .expect("list filesystem members");
    assert!(
        !members.is_empty(),
        "expected files from the DMG's default filesystem volume"
    );
    for m in &members {
        eprintln!("filesystem member: {}", m.name());
        assert!(
            !m.name().ends_with(".img"),
            "DMG partitions must not be exposed as synthetic image files"
        );
        assert!(
            !m.name().contains("HFS+ Private"),
            "HFS+ implementation-only directories must be hidden"
        );
    }

    let hello = members
        .iter()
        .find(|member| member.name() == "hello.txt")
        .expect("hello.txt in DMG");
    assert_eq!(hello.size(), 15);
    assert!(!hello.is_dir());
    assert_eq!(hello.method(), Some("HFS+"));

    let out = tempfile::tempdir().unwrap();
    extractor
        .extract_member(hello.as_ref(), &dmg, out.path(), None)
        .expect("extract hello.txt");
    let extracted = out.path().join("hello.txt");
    assert_eq!(
        std::fs::read_to_string(&extracted).unwrap(),
        "hello from dmg\n"
    );
}
