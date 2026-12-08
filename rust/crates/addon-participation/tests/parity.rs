//! Cross-language parity: the Rust addon must reproduce the Python block's
//! capability digests, reminder idempotency keys, content digests, scrypt
//! verifiers and journal serialisation byte for byte. Fixtures come from
//! `tests/gen_fixtures.py` (regenerate and commit after any contract
//! change).

use addon_participation::{crypto, journal, text};
use serde_json::Value;

fn fixtures() -> Value {
    let raw = std::fs::read_to_string(concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/tests/fixtures/parity.json"
    ))
    .expect("run tests/gen_fixtures.py first");
    serde_json::from_str(&raw).expect("fixture json")
}

fn hex(value: &str) -> Vec<u8> {
    crypto::from_hex(value).expect("fixture hex")
}

#[test]
fn token_digest_matches_python() {
    let f = fixtures();
    let t = &f["token_digest"];
    assert_eq!(
        crypto::token_digest(t["token"].as_str().unwrap()),
        t["digest"].as_str().unwrap()
    );
}

#[test]
fn reminder_key_matches_python() {
    let f = fixtures();
    let r = &f["reminder_key"];
    assert_eq!(
        crypto::reminder_key(
            r["scope"].as_str().unwrap(),
            r["participant"].as_str().unwrap(),
            r["count"].as_u64().unwrap() as usize,
        ),
        r["key"].as_str().unwrap()
    );
}

#[test]
fn submission_digest_and_char_size_match_python() {
    let f = fixtures();
    let s = &f["submission_digest"];
    let submission = s["text"].as_str().unwrap();
    assert_eq!(
        crypto::to_hex(&crypto::sha256(submission.as_bytes())),
        s["digest"].as_str().unwrap()
    );
    // Python `len(text)` counts characters, not bytes.
    assert_eq!(submission.chars().count() as u64, s["size"].as_u64().unwrap());
    assert!(text::is_text(submission, journal::CONTENT_LIMIT as usize));
}

#[test]
fn scrypt_verifier_matches_python() {
    let f = fixtures();
    let s = &f["scrypt"];
    assert!(crypto::scrypt_ok(
        s["password"].as_str().unwrap(),
        &hex(s["salt"].as_str().unwrap()),
        &hex(s["verifier"].as_str().unwrap()),
    ));
    assert!(!crypto::scrypt_ok(
        "wrong-passphrase",
        &hex(s["salt"].as_str().unwrap()),
        &hex(s["verifier"].as_str().unwrap()),
    ));
}

#[test]
fn journal_serialisation_matches_python_indent_two() {
    let f = fixtures();
    let j = &f["journal_pretty"];
    let rendered = journal::dumps_pretty(&j["events"]).expect("serialisable");
    // The Python fixture text ends with the trailing newline the block writes.
    assert_eq!(rendered + "\n", j["text"].as_str().unwrap());
}
