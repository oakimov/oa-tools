use std::collections::HashMap;
use std::path::Path;
use crate::extractor::ArchiveExtractor;
use thiserror::Error;

#[derive(Debug, Error)]
pub enum RegistryError {
    #[error("Plugin with name {0} already registered")]
    DuplicatePlugin(String),
    #[error("Extractor not found for name {0}")]
    ExtractorNotFound(String),
}

pub struct PluginInfo {
    pub name: String,
    pub extensions: Vec<String>,
    pub magic_bytes: Vec<Vec<u8>>,
}

pub struct Registry {
    plugins: HashMap<String, PluginInfo>,
    extractors: HashMap<String, Box<dyn ArchiveExtractor>>,
}

impl Registry {
    pub fn new() -> Self {
        Self {
            plugins: HashMap::new(),
            extractors: HashMap::new(),
        }
    }

    pub fn register(&mut self, info: PluginInfo, extractor: Box<dyn ArchiveExtractor>) -> Result<(), RegistryError> {
        if self.plugins.contains_key(&info.name) {
            return Err(RegistryError::DuplicatePlugin(info.name.clone()));
        }
        let name = info.name.clone();
        self.plugins.insert(name.clone(), info);
        self.extractors.insert(name, extractor);
        Ok(())
    }

    pub fn find_by_extension(&self, filepath: &Path) -> Option<String> {
        let filename = filepath.file_name()?.to_str()?;
        let mut best: Option<(&String, usize)> = None;
        for (name, info) in &self.plugins {
            for ext in &info.extensions {
                if filename.ends_with(ext) && ext.len() > best.map_or(0, |(_, l)| l) {
                    best = Some((name, ext.len()));
                }
            }
        }
        best.map(|(n, _)| n.clone())
    }

    pub fn find_by_magic(&self, header: &[u8]) -> Option<String> {
        self.plugins.iter()
            .find(|(_, info)| info.magic_bytes.iter().any(|magic| header.starts_with(magic)))
            .map(|(name, _)| name.clone())
    }

    pub fn get_extractor(&self, name: &str) -> Option<&dyn ArchiveExtractor> {
        self.extractors.get(name).map(|e| e.as_ref())
    }
}