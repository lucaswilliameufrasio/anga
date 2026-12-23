//! Deterministic pseudo-randomness shared with the Python engine.
//!
//! `draw` hashes `"<seed>:<tick>:<key>"` (UTF-8) with SHA-256, reads the first
//! eight digest bytes as a big-endian unsigned integer and reduces it modulo
//! `bound`. `packages/fixtures/subsystem-rng.json` pins the results.

use sha2::{Digest, Sha256};

use super::{SubsystemError, SubsystemResult};

pub const MAX_BOUND: i64 = 1_000_000_000;

/// Integer in `0..bound` derived from seed, tick and key.
pub fn draw(seed: i64, tick: i64, key: &str, bound: i64) -> SubsystemResult<i64> {
    if !(1..=MAX_BOUND).contains(&bound) {
        return Err(SubsystemError);
    }
    let digest = Sha256::digest(format!("{seed}:{tick}:{key}").as_bytes());
    let mut bytes = [0u8; 8];
    bytes.copy_from_slice(&digest[..8]);
    Ok((u64::from_be_bytes(bytes) % bound as u64) as i64)
}

/// True with probability `permille / 1000` (0 never, 1000 always).
pub fn chance(seed: i64, tick: i64, key: &str, permille: i64) -> SubsystemResult<bool> {
    Ok(draw(seed, tick, key, 1000)? < permille)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::Value;

    const FIXTURE: &str = include_str!("../../../../packages/fixtures/subsystem-rng.json");

    #[test]
    fn shared_rng_fixture() {
        let fixture: Value = serde_json::from_str(FIXTURE).expect("fixture");
        for case in fixture["cases"].as_array().expect("cases") {
            let value = draw(
                case["seed"].as_i64().expect("seed"),
                case["tick"].as_i64().expect("tick"),
                case["key"].as_str().expect("key"),
                case["bound"].as_i64().expect("bound"),
            )
            .expect("draw");
            assert_eq!(value, case["value"].as_i64().expect("value"), "{case}");
        }
        for bound in fixture["invalid_bounds"].as_array().expect("bounds") {
            assert!(draw(1, 1, "k", bound.as_i64().expect("bound")).is_err());
        }
    }
}
