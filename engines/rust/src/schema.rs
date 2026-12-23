//! Idempotent schema initialization (`anga-rust init-db`).
//!
//! Mirrors engines/python/src/anga_python/schema.py: `database/schema.order`
//! lists the load order, unlisted `*.sql` files follow in name order, all
//! files run in one transaction under an advisory lock, and the command prints
//! the same canonical JSON report as the Python engine.

use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use sqlx::postgres::PgPoolOptions;
use std::fs;
use std::path::{Path, PathBuf};

/// Serializes concurrent initializers on one database ("anga" in ASCII).
const ADVISORY_LOCK: i64 = 0x616E_6761;

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

pub fn schema_files(root: &Path) -> Result<Vec<PathBuf>, String> {
    let directory = root.join("database");
    let order = fs::read_to_string(directory.join("schema.order"))
        .map_err(|error| format!("cannot read schema.order: {error}"))?;
    let listed: Vec<String> = order
        .lines()
        .map(str::trim)
        .filter(|line| !line.is_empty() && !line.starts_with('#'))
        .map(str::to_string)
        .collect();
    let mut extra: Vec<String> = fs::read_dir(&directory)
        .map_err(|error| format!("cannot list database directory: {error}"))?
        .filter_map(|entry| entry.ok())
        .map(|entry| entry.file_name().to_string_lossy().into_owned())
        .filter(|name| name.ends_with(".sql") && !listed.contains(name))
        .collect();
    extra.sort();
    let files: Vec<PathBuf> = listed
        .iter()
        .chain(extra.iter())
        .map(|name| directory.join(name))
        .collect();
    let missing: Vec<String> = files
        .iter()
        .filter(|path| !path.is_file())
        .map(|path| {
            path.file_name()
                .unwrap_or_default()
                .to_string_lossy()
                .into()
        })
        .collect();
    if !missing.is_empty() {
        return Err(format!("schema files listed but missing: {missing:?}"));
    }
    Ok(files)
}

pub fn schema_report(files: &[PathBuf]) -> Result<Value, String> {
    let mut entries = Vec::new();
    let mut combined = String::new();
    for path in files {
        let bytes = fs::read(path).map_err(|error| format!("{}: {error}", path.display()))?;
        let name = path.file_name().unwrap_or_default().to_string_lossy();
        let digest = hex(&Sha256::digest(&bytes));
        combined.push_str(&format!("{name}\0{digest}\n"));
        entries.push(json!({"name": name, "sha256": digest}));
    }
    Ok(json!({
        "version": 1,
        "files": entries,
        "schema_sha256": hex(&Sha256::digest(combined.as_bytes())),
    }))
}

pub async fn apply_schema(db_url: &str, root: &Path) -> Result<Value, Box<dyn std::error::Error>> {
    let files = schema_files(root)?;
    let pool = PgPoolOptions::new()
        .max_connections(1)
        .connect(db_url)
        .await?;
    let mut tx = pool.begin().await?;
    sqlx::query("SELECT pg_advisory_xact_lock($1)")
        .bind(ADVISORY_LOCK)
        .execute(&mut *tx)
        .await?;
    for path in &files {
        // Fixed repository SQL, with no runtime interpolation.
        let text = fs::read_to_string(path)?;
        sqlx::raw_sql(sqlx::AssertSqlSafe(text))
            .execute(&mut *tx)
            .await?;
    }
    tx.commit().await?;
    pool.close().await;
    Ok(schema_report(&files)?)
}
