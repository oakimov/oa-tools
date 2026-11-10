use std::fs;
use std::path::Path;
use crate::extractor::{format_unix_mode, ArchiveExtractor, ArchiveMember, ArchiveMemberStruct};
use unrar::Archive;

pub struct RarExtractor {}

impl RarExtractor {
    pub fn new() -> Self {
        Self {}
    }
}

/// Convert MS-DOS packed date/time (as used by unrar) to Unix seconds.
fn dos_time_to_unix(dos: u32) -> Option<i64> {
    use chrono::NaiveDate;
    let time = (dos & 0xffff) as u16;
    let date = ((dos >> 16) & 0xffff) as u16;
    let second = ((time & 0x1f) * 2) as u32;
    let minute = ((time >> 5) & 0x3f) as u32;
    let hour = ((time >> 11) & 0x1f) as u32;
    let day = (date & 0x1f) as u32;
    let month = ((date >> 5) & 0x0f) as u32;
    let year = (((date >> 9) & 0x7f) + 1980) as i32;
    let d = NaiveDate::from_ymd_opt(year, month, day)?;
    let dt = d.and_hms_opt(hour, minute, second)?;
    Some(dt.and_utc().timestamp())
}

fn rar_method_name(method: u32) -> String {
    match method {
        0x30 => "Store".into(),
        0x31 => "Fastest".into(),
        0x32 => "Fast".into(),
        0x33 => "Normal".into(),
        0x34 => "Good".into(),
        0x35 => "Best".into(),
        other => format!("0x{:X}", other),
    }
}

impl ArchiveExtractor for RarExtractor {
    fn is_encrypted(&self) -> bool {
        false
    }

    fn get_members(&self, archive_path: &Path) -> Result<Vec<Box<dyn ArchiveMember>>, anyhow::Error> {
        let archive = Archive::new(archive_path).open_for_listing()?;

        let mut members = Vec::new();
        for entry in archive {
            let entry = entry?;
            let is_dir = entry.is_directory();
            let name = entry.filename.to_string_lossy().into_owned();
            let size = if is_dir { 0 } else { entry.unpacked_size };
            let attrs = if entry.file_attr != 0 {
                Some(format_unix_mode(entry.file_attr, is_dir))
            } else {
                None
            };
            members.push(Box::new(ArchiveMemberStruct {
                name,
                size,
                is_dir,
                packed_size: None,
                modified: dos_time_to_unix(entry.file_time),
                created: None,
                accessed: None,
                crc: if entry.file_crc != 0 { Some(entry.file_crc) } else { None },
                encrypted: entry.is_encrypted(),
                method: Some(rar_method_name(entry.method)),
                attributes: attrs,
                comment: None,
                host_os: None,
            }) as Box<dyn ArchiveMember>);
        }

        Ok(members)
    }

    fn extract_member(&self, member: &dyn ArchiveMember, archive_path: &Path, output_dir: &Path, password: Option<&str>) -> Result<(), anyhow::Error> {
        let mut archive = match password {
            Some(pwd) => Archive::with_password(archive_path, pwd.as_bytes()).open_for_processing()?,
            None => Archive::new(archive_path).open_for_processing()?,
        };

        while let Some(header) = archive.read_header()? {
            if header.entry().filename.to_string_lossy() != member.name() {
                archive = header.skip()?;
                continue;
            }
            if header.entry().is_directory() {
                fs::create_dir_all(output_dir.join(member.name()))?;
                return Ok(());
            }
            let target_path = output_dir.join(member.name());
            if let Some(parent) = target_path.parent() {
                fs::create_dir_all(parent)?;
            }
            let (data, _rest) = header.read()?;
            fs::write(&target_path, &data)?;
            return Ok(());
        }

        anyhow::bail!("Member not found: {}", member.name());
    }
}
