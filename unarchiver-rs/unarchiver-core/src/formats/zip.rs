use std::fs::{self, File};
use std::path::Path;
use crate::extractor::{format_unix_mode, ArchiveExtractor, ArchiveMember, ArchiveMemberStruct};
use zip::{CompressionMethod, ZipArchive};

pub struct ZipExtractor {}

impl ZipExtractor {
    pub fn new() -> Self {
        Self {}
    }
}

fn method_name(m: CompressionMethod) -> String {
    match m {
        CompressionMethod::Stored => "Store".into(),
        CompressionMethod::Deflated => "Deflate".into(),
        CompressionMethod::Bzip2 => "BZip2".into(),
        CompressionMethod::Zstd => "Zstd".into(),
        CompressionMethod::Aes => "AES".into(),
        other => format!("{:?}", other),
    }
}

fn zip_modified_unix(dt: zip::DateTime) -> Option<i64> {
    use chrono::NaiveDate;
    let date = NaiveDate::from_ymd_opt(dt.year() as i32, dt.month() as u32, dt.day() as u32)?;
    let datetime = date.and_hms_opt(dt.hour() as u32, dt.minute() as u32, dt.second() as u32)?;
    Some(datetime.and_utc().timestamp())
}

impl ArchiveExtractor for ZipExtractor {
    fn is_encrypted(&self) -> bool {
        false
    }

    fn get_members(&self, archive_path: &Path) -> Result<Vec<Box<dyn ArchiveMember>>, anyhow::Error> {
        let file = File::open(archive_path)?;
        let mut archive = ZipArchive::new(file)?;
        let mut members = Vec::new();

        for i in 0..archive.len() {
            let file = archive.by_index(i)?;
            let name = file.name().to_string();
            let is_dir = file.is_dir();
            let size = file.size();
            let attrs = file.unix_mode().map(|m| format_unix_mode(m, is_dir));
            let comment = {
                let c = file.comment();
                if c.is_empty() { None } else { Some(c.to_string()) }
            };
            members.push(Box::new(ArchiveMemberStruct {
                name,
                size,
                is_dir,
                packed_size: Some(file.compressed_size()),
                modified: zip_modified_unix(file.last_modified()),
                created: None,
                accessed: None,
                crc: Some(file.crc32()),
                encrypted: matches!(file.compression(), CompressionMethod::Aes),
                method: Some(method_name(file.compression())),
                attributes: attrs,
                comment,
                host_os: None,
            }) as Box<dyn ArchiveMember>);
        }

        Ok(members)
    }

    fn extract_member(&self, member: &dyn ArchiveMember, archive_path: &Path, output_dir: &Path, password: Option<&str>) -> Result<(), anyhow::Error> {
        let file = File::open(archive_path)?;
        let mut archive = ZipArchive::new(file)?;

        let mut found_member = None;
        for i in 0..archive.len() {
            let m = archive.by_index(i)?;
            if m.name() == member.name() {
                found_member = Some(i);
                break;
            }
        }

        let index = found_member.ok_or_else(|| anyhow::anyhow!("Member not found: {}", member.name()))?;

        let mut file = match password {
            Some(pwd) => {
                let entry = archive.by_index_decrypt(index, pwd.as_bytes())?;
                entry.map_err(|_| anyhow::anyhow!("Invalid password for {}", member.name()))?
            }
            None => archive.by_index(index)?,
        };

        if member.is_dir() {
            fs::create_dir_all(output_dir.join(member.name()))?;
            return Ok(());
        }

        if let Some(parent) = Path::new(member.name()).parent() {
            fs::create_dir_all(output_dir.join(parent))?;
        }

        let target_path = output_dir.join(member.name());
        let mut out_file = File::create(&target_path)?;
        std::io::copy(&mut file, &mut out_file)?;
        Ok(())
    }
}
