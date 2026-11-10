use std::collections::{HashSet, VecDeque};
use std::fs::File;
use std::path::Path;
use crate::extractor::{ArchiveExtractor, ArchiveMember, ArchiveMemberStruct};
use hadris_iso::read::IsoReader;
use hadris_iso::{IsoImage, directory::DirectoryRef};

pub struct IsoExtractor {}

impl IsoExtractor {
    pub fn new() -> Self {
        Self {}
    }
}

impl ArchiveExtractor for IsoExtractor {
    fn is_encrypted(&self) -> bool {
        false
    }

    fn get_members(&self, archive_path: &Path) -> Result<Vec<Box<dyn ArchiveMember>>, anyhow::Error> {
        let file = File::open(archive_path)?;
        let image = IsoImage::open(file)?;
        let root = image.root_dirs().best_choice();
        let mut members = Vec::new();
        list_iso_entries(&image, root.dir_ref(), &mut members)?;
        Ok(members)
    }

    fn extract_member(&self, member: &dyn ArchiveMember, archive_path: &Path, output_dir: &Path, _password: Option<&str>) -> Result<(), anyhow::Error> {
        let file = File::open(archive_path)?;
        let mut reader = IsoReader::open(file)?;

        if member.is_dir() {
            std::fs::create_dir_all(output_dir.join(member.name()))?;
            return Ok(());
        }

        // hadris find_path matches version-stripped names (PAGE.HTM), but listings
        // often include the ISO 9660 ";1" suffix — strip before lookup.
        let lookup = strip_iso_versions(member.name());
        let entry = reader
            .find_path(&lookup)?
            .ok_or_else(|| anyhow::anyhow!("Member not found: {} (lookup: {})", member.name(), lookup))?;

        let target_path = output_dir.join(member.name());
        if let Some(parent) = target_path.parent() {
            std::fs::create_dir_all(parent)?;
        }

        // record().size() is the directory-record length, NOT file data length.
        // Use total_size() (see hadris DirEntry / IsoDirEntry docs).
        let total_size = entry.total_size() as usize;
        let mut buf = vec![0u8; total_size];
        let mut file_reader = reader.open_file(&entry)?;
        let mut offset = 0;
        while offset < total_size {
            let n = file_reader.read_chunk(&mut buf[offset..])?;
            if n == 0 {
                break;
            }
            offset += n;
        }
        buf.truncate(offset);
        std::fs::write(&target_path, &buf)?;
        Ok(())
    }
}

/// Strip ISO 9660 name version suffixes (`;1`) from each path component so
/// names match what `IsoReader::find_path` expects.
fn strip_iso_versions(path: &str) -> String {
    path.split('/')
        .map(|comp| match comp.rsplit_once(';') {
            Some((base, ver)) if !ver.is_empty() && ver.bytes().all(|b| b.is_ascii_digit()) => base,
            _ => comp,
        })
        .collect::<Vec<_>>()
        .join("/")
}

/// Skip ISO 9660 "." / ".." (raw 0x00 / 0x01) and RRIP CURRENT/PARENT names.
fn should_skip_entry(entry: &hadris_iso::read::DirEntry) -> bool {
    if entry.is_special() {
        return true;
    }
    let name = entry.display_name();
    let trimmed: String = name.chars().filter(|c| *c != '\0').collect();
    trimmed.is_empty() || trimmed == "." || trimmed == ".."
}

fn list_iso_entries(
    image: &IsoImage<File>,
    root: DirectoryRef,
    members: &mut Vec<Box<dyn ArchiveMember>>,
) -> Result<(), anyhow::Error> {
    let mut queue: VecDeque<(DirectoryRef, String)> = VecDeque::new();
    let mut visited: HashSet<usize> = HashSet::new();
    queue.push_back((root, String::new()));

    while let Some((dir_ref, prefix)) = queue.pop_front() {
        if !visited.insert(dir_ref.extent.0) {
            continue;
        }

        let dir = image.open_dir(dir_ref);
        for entry_result in dir.entries() {
            let entry = entry_result?;
            if should_skip_entry(&entry) {
                continue;
            }

            // Normalize so listed paths round-trip through find_path/extract.
            let name = strip_iso_versions(&entry.display_name());
            if name.is_empty() || name == "." || name == ".." {
                continue;
            }

            let full_path = if prefix.is_empty() {
                name
            } else {
                format!("{}/{}", prefix, name)
            };
            let is_dir = entry.is_directory();
            let size = if is_dir { 0 } else { entry.total_size() };

            members.push(Box::new(ArchiveMemberStruct {
                name: full_path.clone(),
                size,
                is_dir,
                ..Default::default()
            }) as Box<dyn ArchiveMember>);

            if is_dir {
                let child_ref = entry.as_dir_ref(image)?;
                queue.push_back((child_ref, full_path));
            }
        }
    }
    Ok(())
}
