use std::fs::File;
use std::io::Write;
use std::path::{Component, Path, PathBuf};

use crate::extractor::{ArchiveExtractor, ArchiveMember, ArchiveMemberStruct};
use crate::security::validate_path_safety;
use dpp::{DmgPipeline, FilesystemHandle, FsEntryKind, FsType};

pub struct DmgExtractor {}

impl DmgExtractor {
    pub fn new() -> Self {
        Self {}
    }
}

fn open_filesystem(archive_path: &Path) -> Result<FilesystemHandle, anyhow::Error> {
    let mut pipeline =
        DmgPipeline::open(archive_path).map_err(|e| anyhow::anyhow!("Could not read DMG: {e}"))?;
    pipeline
        .open_filesystem()
        .map_err(|e| anyhow::anyhow!("Could not open the DMG filesystem: {e}"))
}

fn member_name(filesystem_path: &str) -> String {
    filesystem_path.trim_start_matches('/').to_string()
}

fn filesystem_path(member_name: &str) -> String {
    format!("/{}", member_name.trim_start_matches('/'))
}

fn is_hfs_private_entry(path: &str) -> bool {
    let top_level = path
        .trim_start_matches('/')
        .split('/')
        .next()
        .unwrap_or_default();
    matches!(
        top_level,
        "\0\0\0\0HFS+ Private Data" | ".HFS+ Private Directory Data\r"
    )
}

fn method_name(fs_type: FsType) -> &'static str {
    match fs_type {
        FsType::HfsPlus => "HFS+",
        FsType::Apfs => "APFS",
    }
}

fn kind_attributes(kind: FsEntryKind) -> Option<String> {
    match kind {
        FsEntryKind::Directory => Some("directory".into()),
        FsEntryKind::Symlink => Some("symlink".into()),
        FsEntryKind::File => None,
    }
}

fn stat_kind(stat: &dpp::FsFileStat) -> FsEntryKind {
    const FILE_TYPE_MASK: u16 = 0o170000;
    const SYMLINK_TYPE: u16 = 0o120000;
    if stat.kind == FsEntryKind::Symlink || stat.mode & FILE_TYPE_MASK == SYMLINK_TYPE {
        FsEntryKind::Symlink
    } else {
        stat.kind
    }
}

fn symlink_stays_within_output(member_name: &str, link_target: &Path) -> bool {
    if link_target.is_absolute() {
        return false;
    }

    let mut resolved = PathBuf::new();
    if let Some(parent) = Path::new(member_name).parent() {
        for component in parent.components() {
            if let Component::Normal(part) = component {
                resolved.push(part);
            }
        }
    }

    for component in link_target.components() {
        match component {
            Component::Normal(part) => resolved.push(part),
            Component::CurDir => {}
            Component::ParentDir => {
                if !resolved.pop() {
                    return false;
                }
            }
            Component::RootDir | Component::Prefix(_) => return false,
        }
    }
    true
}

fn extract_symlink(
    filesystem: &mut FilesystemHandle,
    archive_member_path: &str,
    member_name: &str,
    target_path: &Path,
) -> Result<(), anyhow::Error> {
    let raw_target = filesystem
        .read_file(archive_member_path)
        .map_err(|e| anyhow::anyhow!("Could not read DMG symlink {member_name}: {e}"))?;
    let target = std::str::from_utf8(&raw_target)
        .map_err(|_| anyhow::anyhow!("DMG symlink {member_name} has a non-UTF-8 target"))?;
    let target = Path::new(target);
    if !symlink_stays_within_output(member_name, target) {
        return Err(anyhow::anyhow!(
            "DMG symlink {member_name} points outside the extraction directory"
        ));
    }
    if let Some(parent) = target_path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    if std::fs::symlink_metadata(target_path).is_ok() {
        return Err(anyhow::anyhow!(
            "Cannot create DMG symlink because the destination already exists: {}",
            target_path.display()
        ));
    }

    #[cfg(unix)]
    {
        std::os::unix::fs::symlink(target, target_path)?;
        Ok(())
    }
    #[cfg(not(unix))]
    {
        let _ = (target, target_path);
        Err(anyhow::anyhow!(
            "DMG symlink extraction is unsupported on this platform"
        ))
    }
}

impl ArchiveExtractor for DmgExtractor {
    fn is_encrypted(&self) -> bool {
        false
    }

    fn get_members(
        &self,
        archive_path: &Path,
    ) -> Result<Vec<Box<dyn ArchiveMember>>, anyhow::Error> {
        let mut filesystem = open_filesystem(archive_path)?;
        let fs_type = filesystem.fs_type();
        let method = method_name(fs_type).to_string();
        let entries = filesystem
            .walk()
            .map_err(|e| anyhow::anyhow!("Could not list the DMG filesystem: {e}"))?;

        let mut members = Vec::with_capacity(entries.len());
        for item in entries {
            if is_hfs_private_entry(&item.path) {
                continue;
            }
            let name = member_name(&item.path);
            if name.is_empty() {
                continue;
            }
            members.push(Box::new(ArchiveMemberStruct {
                name,
                size: item.entry.size,
                is_dir: item.entry.kind == FsEntryKind::Directory,
                method: Some(method.clone()),
                attributes: kind_attributes(item.entry.kind),
                host_os: Some("macOS".into()),
                ..Default::default()
            }) as Box<dyn ArchiveMember>);
        }
        Ok(members)
    }

    fn extract_member(
        &self,
        member: &dyn ArchiveMember,
        archive_path: &Path,
        output_dir: &Path,
        password: Option<&str>,
    ) -> Result<(), anyhow::Error> {
        self.extract_members(&[member], archive_path, output_dir, password)
    }

    fn extract_members(
        &self,
        members: &[&dyn ArchiveMember],
        archive_path: &Path,
        output_dir: &Path,
        _password: Option<&str>,
    ) -> Result<(), anyhow::Error> {
        let mut filesystem = open_filesystem(archive_path)?;

        for member in members.iter().filter(|member| member.is_dir()) {
            validate_path_safety(output_dir, Path::new(member.name()))?;
            std::fs::create_dir_all(output_dir.join(member.name()))?;
        }

        for member in members.iter().filter(|member| !member.is_dir()) {
            validate_path_safety(output_dir, Path::new(member.name()))?;
            let archive_member_path = filesystem_path(member.name());
            let stat = filesystem
                .stat(&archive_member_path)
                .map_err(|e| anyhow::anyhow!("Could not stat DMG member {}: {e}", member.name()))?;
            if stat_kind(&stat) != FsEntryKind::File {
                continue;
            }

            let target = output_dir.join(member.name());
            if let Some(parent) = target.parent() {
                std::fs::create_dir_all(parent)?;
            }
            let mut output = File::create(&target)?;
            filesystem
                .read_file_to(&archive_member_path, &mut output)
                .map_err(|e| {
                    anyhow::anyhow!("Could not extract DMG member {}: {e}", member.name())
                })?;
            output.flush()?;
        }

        // Create links after regular files so links cannot redirect file writes.
        for member in members.iter().filter(|member| !member.is_dir()) {
            let archive_member_path = filesystem_path(member.name());
            let stat = filesystem
                .stat(&archive_member_path)
                .map_err(|e| anyhow::anyhow!("Could not stat DMG member {}: {e}", member.name()))?;
            if stat_kind(&stat) != FsEntryKind::Symlink {
                continue;
            }
            let target = output_dir.join(member.name());
            extract_symlink(
                &mut filesystem,
                &archive_member_path,
                member.name(),
                &target,
            )?;
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::symlink_stays_within_output;
    use std::path::Path;

    #[test]
    fn dmg_symlinks_must_stay_inside_the_extraction_root() {
        assert!(symlink_stays_within_output(
            "Example.app/Contents/Frameworks/Example",
            Path::new("Versions/Current/Example")
        ));
        assert!(symlink_stays_within_output(
            "Example.app/Contents/Frameworks/Example",
            Path::new("../Resources/Example")
        ));
        assert!(!symlink_stays_within_output(
            "Example.app/Example",
            Path::new("../../etc/passwd")
        ));
        assert!(!symlink_stays_within_output(
            "Example.app/Example",
            Path::new("/etc/passwd")
        ));
    }
}
