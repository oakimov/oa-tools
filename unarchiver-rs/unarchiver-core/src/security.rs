use std::path::{Path, PathBuf};
use std::fs;

pub const MAX_PASSWORD_ATTEMPTS: u32 = 3;
pub const MAX_TOTAL_SIZE: u64 = 10 * 1024 * 1024 * 1024; // 10 GB
pub const MAX_FILE_COUNT: u32 = 100_000;

pub fn validate_path_safety(output_dir: &Path, member_path: &Path) -> Result<PathBuf, anyhow::Error> {
    let base_path = fs::canonicalize(output_dir)?;
    let target_path = base_path.join(member_path);
    let target_path_canonical = fs::canonicalize(&target_path).unwrap_or_else(|_| target_path.clone());

    if !target_path_canonical.starts_with(&base_path) {
        return Err(anyhow::anyhow!("Blocked unsafe path: {:?}", member_path));
    }
    Ok(target_path_canonical)
}

pub fn validate_size_limits(total_size: u64, file_count: u32) -> Result<(), anyhow::Error> {
    if total_size > MAX_TOTAL_SIZE {
        return Err(anyhow::anyhow!("Archive exceeds maximum uncompressed size limit ({} GB)", MAX_TOTAL_SIZE as f64 / (1024.0 * 1024.0 * 1024.0)));
    }
    if file_count > MAX_FILE_COUNT {
        return Err(anyhow::anyhow!("Archive contains too many files (>{})", MAX_FILE_COUNT));
    }
    Ok(())
}
