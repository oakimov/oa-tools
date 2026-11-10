use std::fs::{self, File};
use std::io::Read;
use std::path::Path;
use crate::extractor::{format_unix_mode, ArchiveExtractor, ArchiveMember, ArchiveMemberStruct};

enum TarReader {
    Plain(File),
    Gzip(flate2::read::GzDecoder<File>),
    Bzip2(bzip2::read::BzDecoder<File>),
    Xz(xz2::read::XzDecoder<File>),
}

impl Read for TarReader {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        match self {
            TarReader::Plain(f) => f.read(buf),
            TarReader::Gzip(d) => d.read(buf),
            TarReader::Bzip2(d) => d.read(buf),
            TarReader::Xz(d) => d.read(buf),
        }
    }
}

fn open_tar(archive_path: &Path) -> std::io::Result<TarReader> {
    let file = File::open(archive_path)?;
    let name = archive_path.file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("");

    if name.ends_with(".tar.gz") || name.ends_with(".tgz") || name.ends_with(".gz") {
        Ok(TarReader::Gzip(flate2::read::GzDecoder::new(file)))
    } else if name.ends_with(".tar.bz2") || name.ends_with(".tbz2") || name.ends_with(".bz2") {
        Ok(TarReader::Bzip2(bzip2::read::BzDecoder::new(file)))
    } else if name.ends_with(".tar.xz") || name.ends_with(".txz") || name.ends_with(".xz") {
        Ok(TarReader::Xz(xz2::read::XzDecoder::new(file)))
    } else {
        Ok(TarReader::Plain(file))
    }
}

pub struct TarExtractor {}

impl TarExtractor {
    pub fn new() -> Self {
        Self {}
    }
}

impl ArchiveExtractor for TarExtractor {
    fn is_encrypted(&self) -> bool {
        false
    }

    fn get_members(&self, archive_path: &Path) -> Result<Vec<Box<dyn ArchiveMember>>, anyhow::Error> {
        let reader = open_tar(archive_path)?;
        let mut archive = tar::Archive::new(reader);
        let mut members = Vec::new();

        for entry in archive.entries()? {
            let entry = entry?;
            let name = entry.path()?.to_string_lossy().into_owned();
            let size = entry.size();
            let is_dir = entry.header().entry_type().is_dir();
            let modified = entry.header().mtime().ok().map(|t| t as i64);
            let mode = entry.header().mode().ok();
            let attrs = mode.map(|m| format_unix_mode(m, is_dir));
            members.push(Box::new(ArchiveMemberStruct {
                name,
                size,
                is_dir,
                packed_size: None,
                modified,
                created: None,
                accessed: None,
                crc: None,
                encrypted: false,
                method: None,
                attributes: attrs,
                comment: None,
                host_os: Some("Unix".into()),
            }) as Box<dyn ArchiveMember>);
        }

        Ok(members)
    }

    fn extract_member(&self, member: &dyn ArchiveMember, archive_path: &Path, output_dir: &Path, _password: Option<&str>) -> Result<(), anyhow::Error> {
        let reader = open_tar(archive_path)?;
        let mut archive = tar::Archive::new(reader);
        let mut found = false;

        for entry in archive.entries()? {
            let mut entry = entry?;
            if entry.path()?.to_string_lossy() == member.name() {
                found = true;
                let target_path = output_dir.join(member.name());
                if let Some(parent) = target_path.parent() {
                    fs::create_dir_all(parent)?;
                }
                entry.unpack(&target_path)?;
                break;
            }
        }

        if !found {
            anyhow::bail!("Member not found: {}", member.name());
        }

        Ok(())
    }
}
