//! Personal authentication factors (issue #107): an isolated Rust addon on
//! the merged core contract. Self-service management of passkeys, an
//! authenticator, the second factor, recovery codes, fresh-authentication
//! challenges, personal security events and the legacy scoped
//! authenticator — synthetic identities, local loopback only.
//!
//! The pure core (`config`, `state`, `totp`) takes data, `now` and the
//! random source as parameters; `store` is the G2 write primitive
//! (flock + atomic rename + fsync); `factors`/`hosted` are the two adapters
//! on the fixed addon contract; `view` is routing and rendering.

pub mod config;
pub mod factors;
pub mod hosted;
pub mod state;
pub mod store;
pub mod totp;
pub mod view;

use std::path::Path;

use mn_core::catalog::{self, CatalogError, Messages};

/// The block's catalog file stem: `locales/auth-factors.{en,nl}.json`.
pub const BLOCK_CATALOG: &str = "auth-factors";

/// Merged bilingual catalogs: the shared `locales/{lang}.json` plus the
/// block's own keys (block wins), exactly like the Python family blocks.
pub fn load_catalogs(root: &Path) -> Result<(Messages, Messages), CatalogError> {
    Ok((merge_catalog(root, "en")?, merge_catalog(root, "nl")?))
}

fn merge_catalog(root: &Path, lang: &str) -> Result<Messages, CatalogError> {
    let mut messages = catalog::load(root, lang)?;
    let path = root
        .join("locales")
        .join(format!("{BLOCK_CATALOG}.{lang}.json"));
    let raw = std::fs::read_to_string(&path)?;
    let value: serde_json::Value =
        serde_json::from_str(&raw).map_err(|error| CatalogError::Parse(error.to_string()))?;
    let Some(object) = value.as_object() else {
        return Err(CatalogError::Parse("block catalog is not an object".into()));
    };
    for (key, value) in object {
        let Some(text) = value.as_str() else {
            return Err(CatalogError::Parse(format!(
                "block catalog key {key} is not a string"
            )));
        };
        messages.insert(key.clone(), text.to_string());
    }
    Ok(messages)
}

/// Current unix time. Debug builds honor `MN_TIME_OFFSET` (seconds): the
/// test-only clock seam that lets the acceptance suite walk expiry paths
/// deterministically, sibling of the report's MN_FAULT_INJECT pattern.
/// Release builds ignore the variable, so no seam ships.
pub fn now() -> i64 {
    let system = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|elapsed| elapsed.as_secs() as i64)
        .unwrap_or(0);
    #[cfg(debug_assertions)]
    {
        if let Ok(offset) = std::env::var("MN_TIME_OFFSET") {
            if let Ok(value) = offset.parse::<i64>() {
                return system + value;
            }
        }
    }
    system
}

/// Cryptographic randomness for identifiers, secrets, nonces and codes.
pub fn random_bytes(buffer: &mut [u8]) {
    rustix::rand::getrandom(buffer, rustix::rand::GetRandomFlags::empty()).expect("system entropy");
}
