pub const DIMENSION: usize = 32;
pub const EMBEDDING_MODEL: &str = "local-hash-v1";

/// Deterministic lexical feature-hash embedding for offline parity tests.
/// This is not a semantic model; provider adapters can replace it later.
pub fn embed(text: &str) -> Option<[i32; DIMENSION]> {
    let mut counts = [0i32; DIMENSION];
    let mut token = Vec::new();
    let mut found = false;

    fn flush(token: &mut Vec<u8>, counts: &mut [i32; DIMENSION], found: &mut bool) {
        if token.is_empty() {
            return;
        }
        *found = true;
        let mut digest: u32 = 2_166_136_261;
        for byte in token.iter() {
            digest ^= u32::from(*byte);
            digest = digest.wrapping_mul(16_777_619);
        }
        let bucket = (digest % DIMENSION as u32) as usize;
        if digest & 0x8000_0000 != 0 {
            counts[bucket] -= 1;
        } else {
            counts[bucket] += 1;
        }
        token.clear();
    }

    for character in text.chars() {
        if character.is_ascii_alphanumeric() {
            token.push(character.to_ascii_lowercase() as u8);
        } else {
            flush(&mut token, &mut counts, &mut found);
        }
    }
    flush(&mut token, &mut counts, &mut found);
    if !found {
        return None;
    }
    if counts.iter().all(|value| *value == 0) {
        counts[0] = 1;
    }
    Some(counts)
}

pub fn vector_literal(values: &[i32; DIMENSION]) -> String {
    let parts: Vec<String> = values.iter().map(|value| value.to_string()).collect();
    format!("[{}]", parts.join(","))
}
