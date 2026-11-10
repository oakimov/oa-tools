use std::io::Cursor;
use std::sync::Arc;
use std::fs;
use hadris_iso::read::PathSeparator;
use hadris_iso::write::{File as IsoFile, InputFiles, IsoImageWriter};
use hadris_iso::write::options::{IsoFormatOptions, CreationFeatures};
use unarchiver_core::formats::iso::IsoExtractor;
use unarchiver_core::extractor::{ArchiveExtractor, ArchiveMemberStruct};

fn write_iso(html: &[u8]) -> tempfile::TempDir {
    let files = InputFiles {
        path_separator: PathSeparator::ForwardSlash,
        files: vec![IsoFile::File {
            name: Arc::new("page.html".into()),
            contents: html.to_vec(),
        }],
    };
    let options = IsoFormatOptions {
        volume_name: "TEST".into(),
        system_id: None,
        volume_set_id: None,
        publisher_id: None,
        preparer_id: None,
        application_id: None,
        sector_size: 2048,
        path_separator: PathSeparator::ForwardSlash,
        features: CreationFeatures::default(),
        strict_charset: false,
    };
    let mut buffer = Cursor::new(vec![0u8; 2 * 1024 * 1024]);
    IsoImageWriter::create(&mut buffer, files, options).unwrap();
    let dir = tempfile::tempdir().unwrap();
    fs::write(dir.path().join("t.iso"), buffer.into_inner()).unwrap();
    dir
}

#[test]
fn extract_html_from_iso_full_content() {
    let html = b"<!DOCTYPE html><html><body><h1>Hello Preview</h1><p>content longer than a directory record</p></body></html>";
    let dir = write_iso(html);
    let iso = dir.path().join("t.iso");

    let extractor = IsoExtractor::new();
    let members = extractor.get_members(&iso).unwrap();
    let name = members
        .iter()
        .find(|m| !m.is_dir())
        .expect("html member")
        .name()
        .to_string();
    assert!(!name.contains(';'), "listed names must be find_path-compatible (no ;version): {name}");

    let out = dir.path().join("out");
    fs::create_dir_all(&out).unwrap();
    let member = ArchiveMemberStruct {
        name: name.clone(),
        size: html.len() as u64,
        is_dir: false,
        ..Default::default()
    };
    extractor.extract_member(&member, &iso, &out, None).unwrap();
    let got = fs::read(out.join(&name)).unwrap();
    assert_eq!(got, html);
}
