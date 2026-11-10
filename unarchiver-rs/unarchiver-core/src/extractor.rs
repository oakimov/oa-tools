use std::path::{Path, PathBuf};
use std::fs;
use crate::registry::Registry;
use crate::security::{validate_path_safety, validate_size_limits};
use indicatif::{ProgressBar, ProgressStyle};
use anyhow::Error;
use thiserror::Error;

#[derive(Debug, Error)]
pub enum ArchiveError {
    #[error("Archive error: {0}")]
    General(String),
}

pub trait ArchiveMember: Send + Sync {
    fn name(&self) -> &str;
    fn size(&self) -> u64;
    fn is_dir(&self) -> bool;
    fn packed_size(&self) -> Option<u64> {
        None
    }
    /// Unix timestamp (seconds).
    fn modified(&self) -> Option<i64> {
        None
    }
    fn created(&self) -> Option<i64> {
        None
    }
    fn accessed(&self) -> Option<i64> {
        None
    }
    fn crc(&self) -> Option<u32> {
        None
    }
    fn encrypted(&self) -> bool {
        false
    }
    fn method(&self) -> Option<&str> {
        None
    }
    fn attributes(&self) -> Option<&str> {
        None
    }
    fn comment(&self) -> Option<&str> {
        None
    }
    fn host_os(&self) -> Option<&str> {
        None
    }
}

pub trait ArchiveExtractor: Send + Sync {
    fn is_encrypted(&self) -> bool;
    fn get_members(&self, archive_path: &Path) -> Result<Vec<Box<dyn ArchiveMember>>, Error>;
    fn extract_member(&self, member: &dyn ArchiveMember, archive_path: &Path, output_dir: &Path, password: Option<&str>) -> Result<(), Error>;

    /// Extract several members in one archive session.
    ///
    /// Formats whose container is expensive to open can override this to avoid
    /// reopening it for every selected file.
    fn extract_members(
        &self,
        members: &[&dyn ArchiveMember],
        archive_path: &Path,
        output_dir: &Path,
        password: Option<&str>,
    ) -> Result<(), Error> {
        for member in members {
            if member.is_dir() {
                fs::create_dir_all(output_dir.join(member.name()))?;
            } else {
                self.extract_member(*member, archive_path, output_dir, password)?;
            }
        }
        Ok(())
    }
}

#[derive(Debug, Clone, Default)]
pub struct ArchiveMemberStruct {
    pub name: String,
    pub size: u64,
    pub is_dir: bool,
    pub packed_size: Option<u64>,
    pub modified: Option<i64>,
    pub created: Option<i64>,
    pub accessed: Option<i64>,
    pub crc: Option<u32>,
    pub encrypted: bool,
    pub method: Option<String>,
    pub attributes: Option<String>,
    pub comment: Option<String>,
    pub host_os: Option<String>,
}

impl ArchiveMember for ArchiveMemberStruct {
    fn name(&self) -> &str {
        &self.name
    }
    fn size(&self) -> u64 {
        self.size
    }
    fn is_dir(&self) -> bool {
        self.is_dir
    }
    fn packed_size(&self) -> Option<u64> {
        self.packed_size
    }
    fn modified(&self) -> Option<i64> {
        self.modified
    }
    fn created(&self) -> Option<i64> {
        self.created
    }
    fn accessed(&self) -> Option<i64> {
        self.accessed
    }
    fn crc(&self) -> Option<u32> {
        self.crc
    }
    fn encrypted(&self) -> bool {
        self.encrypted
    }
    fn method(&self) -> Option<&str> {
        self.method.as_deref()
    }
    fn attributes(&self) -> Option<&str> {
        self.attributes.as_deref()
    }
    fn comment(&self) -> Option<&str> {
        self.comment.as_deref()
    }
    fn host_os(&self) -> Option<&str> {
        self.host_os.as_deref()
    }
}

/// True if `member_name` is exactly `selected` or lives under that folder path.
pub fn member_matches_selection(member_name: &str, selected: &[String]) -> bool {
    selected.iter().any(|sel| {
        if member_name == sel.as_str() {
            return true;
        }
        let prefix_slash = format!("{}/", sel);
        let prefix_bslash = format!("{}\\", sel);
        member_name.starts_with(&prefix_slash) || member_name.starts_with(&prefix_bslash)
    })
}

pub fn format_unix_mode(mode: u32, is_dir: bool) -> String {
    let mut s = String::with_capacity(10);
    s.push(if is_dir { 'd' } else { '-' });
    for shift in [6u32, 3, 0] {
        let bits = (mode >> shift) & 0o7;
        s.push(if bits & 4 != 0 { 'r' } else { '-' });
        s.push(if bits & 2 != 0 { 'w' } else { '-' });
        s.push(if bits & 1 != 0 { 'x' } else { '-' });
    }
    s
}

pub fn detect_archive_type(registry: &Registry, filepath: &Path) -> Result<Option<(String, &'static str)>, Error> {
    let extension_match = registry.find_by_extension(filepath);

    // 1. Magic bytes (highest confidence)
    if let Ok(metadata) = fs::metadata(filepath) {
        if metadata.is_file() {
            let mut file = fs::File::open(filepath)?;
            use std::io::Read;
            let mut header = vec![0u8; 512];
            let bytes_read = file.read(&mut header)?;
            header.truncate(bytes_read);

            if let Some(magic_name) = registry.find_by_magic(&header) {
                // When magic and extension both match but disagree (e.g. gzip magic
                // could match either "gzip" or "tar.gz" from HashMap iteration order),
                // prefer the extension-based name — it is more specific.
                if let Some(ref ext_name) = extension_match {
                    if &magic_name != ext_name {
                        return Ok(Some((ext_name.clone(), "high")));
                    }
                }
                return Ok(Some((magic_name, "high")));
            }
        }
    }

    // 2. Extension fallback
    if let Some(name) = extension_match {
        return Ok(Some((name, "medium")));
    }

    Ok(None)
}

pub fn get_output_dir(archive_path: &Path, extract_path: Option<&Path>) -> PathBuf {
    if let Some(path) = extract_path {
        return path.to_path_buf();
    }

    let mut base = archive_path.parent().unwrap_or(Path::new(".")).to_path_buf();
    let stem = archive_path.file_stem().unwrap_or_else(|| std::ffi::OsStr::new(""));

    if stem.to_str().map(|s| s.ends_with(".tar")).unwrap_or(false) {
        // Handle .tar.gz etc.
        if let Some(parent) = archive_path.parent() {
             base = parent.to_path_buf();
        }
    }

    base.push(stem);
    base
}

pub fn validate_members(output_dir: &Path, members: &[Box<dyn ArchiveMember>]) -> Result<(), Error> {
    let mut total_size = 0;
    let mut file_count = 0;

    for m in members {
        if m.is_dir() {
            continue;
        }
        validate_path_safety(output_dir, Path::new(&m.name()))?;
        total_size += m.size();
        file_count += 1;
    }
    validate_size_limits(total_size, file_count as u32)?;
    Ok(())
}

pub fn extract_all(
    extractor: &dyn ArchiveExtractor,
    archive_path: &Path,
    output_dir: &Path,
    password: Option<&str>,
) -> Result<(), Error> {
    let members = extractor.get_members(archive_path)?;
    validate_members(output_dir, &members)?;

    let pb = ProgressBar::new(members.len() as u64);
    pb.set_style(ProgressStyle::with_template("{spinner:.green} [{elapsed_precise}] [{bar:40.cyan/blue}] {pos}/{len} ({eta})")?
        .progress_chars("#>-"));

    let member_refs: Vec<&dyn ArchiveMember> = members.iter().map(|m| m.as_ref()).collect();
    extractor.extract_members(&member_refs, archive_path, output_dir, password)?;
    pb.set_position(members.len() as u64);
    pb.finish_with_message("Done");
    Ok(())
}
