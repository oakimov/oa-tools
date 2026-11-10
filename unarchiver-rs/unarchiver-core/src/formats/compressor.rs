use std::fs::{self, File};
use std::io::Read;
use std::path::Path;
use crate::extractor::{ArchiveExtractor, ArchiveMember, ArchiveMemberStruct};

enum CompressionFormat {
    Gzip,
    Bzip2,
    Xz,
}

fn detect_format(archive_path: &Path) -> Result<CompressionFormat, anyhow::Error> {
    let mut header = [0u8; 6];
    let mut file = File::open(archive_path)?;
    file.read_exact(&mut header)?;

    if header.starts_with(&[0x1f, 0x8b]) {
        return Ok(CompressionFormat::Gzip);
    }
    if header.starts_with(&[0x42, 0x5a, 0x68]) {
        return Ok(CompressionFormat::Bzip2);
    }
    if header.starts_with(&[0xfd, 0x37, 0x7a, 0x58, 0x5a, 0x00]) {
        return Ok(CompressionFormat::Xz);
    }

    // Fall back to extension
    let ext = archive_path.extension().and_then(|e| e.to_str()).unwrap_or("");
    match ext {
        "gz" | "gzip" => Ok(CompressionFormat::Gzip),
        "bz2" | "bzip2" => Ok(CompressionFormat::Bzip2),
        "xz" => Ok(CompressionFormat::Xz),
        _ => Err(anyhow::anyhow!("Unknown compression format: {}", archive_path.display())),
    }
}

fn decompress<R: Read>(reader: R, fmt: CompressionFormat) -> Result<Vec<u8>, anyhow::Error> {
    match fmt {
        CompressionFormat::Gzip => {
            let mut d = flate2::read::GzDecoder::new(reader);
            let mut buf = Vec::new();
            d.read_to_end(&mut buf)?;
            Ok(buf)
        }
        CompressionFormat::Bzip2 => {
            let mut d = bzip2::read::BzDecoder::new(reader);
            let mut buf = Vec::new();
            d.read_to_end(&mut buf)?;
            Ok(buf)
        }
        CompressionFormat::Xz => {
            let mut d = xz2::read::XzDecoder::new(reader);
            let mut buf = Vec::new();
            d.read_to_end(&mut buf)?;
            Ok(buf)
        }
    }
}

fn strip_compression_ext(name: &str) -> String {
    let name = name.strip_suffix(".gz")
        .or_else(|| name.strip_suffix(".gzip"))
        .or_else(|| name.strip_suffix(".bz2"))
        .or_else(|| name.strip_suffix(".bzip2"))
        .or_else(|| name.strip_suffix(".xz"))
        .or_else(|| name.strip_suffix(".zst"))
        .or_else(|| name.strip_suffix(".zstd"))
        .unwrap_or(name);
    name.to_string()
}

pub struct CompressorExtractor {}

impl CompressorExtractor {
    pub fn new() -> Self {
        Self {}
    }
}

impl ArchiveExtractor for CompressorExtractor {
    fn is_encrypted(&self) -> bool {
        false
    }

    fn get_members(&self, archive_path: &Path) -> Result<Vec<Box<dyn ArchiveMember>>, anyhow::Error> {
        let fmt = detect_format(archive_path).map_err(|_| {
            anyhow::anyhow!("Unsupported compression format: {}", archive_path.display())
        })?;

        let file = File::open(archive_path)?;
        let data = decompress(file, fmt)?;

        // Use the archive filename without the compression extension
        let name = archive_path.file_name()
            .and_then(|n| n.to_str())
            .map(strip_compression_ext)
            .unwrap_or_else(|| "decompressed".to_string());

        let size = data.len() as u64;
        let member = ArchiveMemberStruct {
            name,
            size,
            is_dir: false,
            ..Default::default()
        };

        Ok(vec![Box::new(member) as Box<dyn ArchiveMember>])
    }

    fn extract_member(&self, member: &dyn ArchiveMember, archive_path: &Path, output_dir: &Path, _password: Option<&str>) -> Result<(), anyhow::Error> {
        if member.is_dir() {
            return Ok(());
        }

        let fmt = detect_format(archive_path)?;
        let file = File::open(archive_path)?;
        let data = decompress(file, fmt)?;

        let target_path = output_dir.join(member.name());
        if let Some(parent) = target_path.parent() {
            fs::create_dir_all(parent)?;
        }
        fs::write(&target_path, &data)?;

        Ok(())
    }
}
