use std::fs::{self, File};
use std::path::Path;
use crate::extractor::{ArchiveExtractor, ArchiveMember, ArchiveMemberStruct};
use sevenz_rust::nt_time::FileTime;
use sevenz_rust::{Password, SevenZReader};

pub struct SevenZipExtractor {}

impl SevenZipExtractor {
    pub fn new() -> Self {
        Self {}
    }
}

fn filetime_unix(ft: FileTime, has: bool) -> Option<i64> {
    if !has || ft.to_raw() == 0 {
        return None;
    }
    Some(ft.to_unix_time())
}

fn win_attrs(attrs: u32, has: bool) -> Option<String> {
    if !has {
        return None;
    }
    let mut flags = String::new();
    if attrs & 0x01 != 0 { flags.push('R'); }
    if attrs & 0x02 != 0 { flags.push('H'); }
    if attrs & 0x04 != 0 { flags.push('S'); }
    if attrs & 0x10 != 0 { flags.push('D'); }
    if attrs & 0x20 != 0 { flags.push('A'); }
    if flags.is_empty() { Some(format!("{:X}", attrs)) } else { Some(flags) }
}

impl ArchiveExtractor for SevenZipExtractor {
    fn is_encrypted(&self) -> bool {
        // sevenz-rust 0.5 does not expose a per-entry encryption flag; the
        // optional password field in the extract dialog handles this at
        // extraction time. Returning false avoids spuriously forcing the
        // password UI for unencrypted archives.
        false
    }

    fn get_members(&self, archive_path: &Path) -> Result<Vec<Box<dyn ArchiveMember>>, anyhow::Error> {
        let reader = SevenZReader::open(archive_path, Password::empty())?;
        let members: Vec<_> = reader.archive().files.iter().filter(|e| e.has_stream || e.is_directory).map(|entry| {
            Box::new(ArchiveMemberStruct {
                name: entry.name.clone(),
                size: entry.size,
                is_dir: entry.is_directory,
                packed_size: if entry.compressed_size > 0 { Some(entry.compressed_size) } else { None },
                modified: filetime_unix(entry.last_modified_date(), entry.has_last_modified_date),
                created: filetime_unix(entry.creation_date(), entry.has_creation_date),
                accessed: filetime_unix(entry.access_date(), entry.has_access_date),
                crc: if entry.has_crc { Some(entry.crc as u32) } else { None },
                encrypted: false,
                method: None,
                attributes: win_attrs(entry.windows_attributes, entry.has_windows_attributes),
                comment: None,
                host_os: None,
            }) as Box<dyn ArchiveMember>
        }).collect();
        Ok(members)
    }

    fn extract_member(&self, member: &dyn ArchiveMember, archive_path: &Path, output_dir: &Path, _password: Option<&str>) -> Result<(), anyhow::Error> {
        let password = _password.map(Password::from).unwrap_or(Password::empty());
        let mut reader = SevenZReader::open(archive_path, password)?;

        reader.for_each_entries(|entry, reader| {
            if entry.name != member.name() {
                return Ok(true);
            }
            if entry.is_directory {
                fs::create_dir_all(output_dir.join(&entry.name))?;
                return Ok(false);
            }
            let target_path = output_dir.join(&entry.name);
            if let Some(parent) = target_path.parent() {
                fs::create_dir_all(parent)?;
            }
            let mut out_file = File::create(&target_path)?;
            std::io::copy(reader, &mut out_file)?;
            Ok(false)
        })?;

        Ok(())
    }
}
