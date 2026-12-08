//! Cross-language parity: the Rust addon must reproduce the Python block's
//! crypto, canonical payloads, scrypt verifiers and journal serialisation
//! byte for byte. Fixtures come from `tests/gen_fixtures.py` (regenerate and
//! commit after any contract change).

use addon_disclosure::{crypto, journal};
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
fn hmac_matches_python() {
    let f = fixtures();
    let h = &f["hmac"];
    let digest = crypto::hmac_sha256(
        h["key"].as_str().unwrap().as_bytes(),
        h["message"].as_str().unwrap().as_bytes(),
    );
    assert_eq!(crypto::to_hex(&digest), h["digest"].as_str().unwrap());
}

#[test]
fn sealed_report_round_trips_against_python() {
    let f = fixtures();
    let s = &f["seal"];
    let secret = hex(s["secret"].as_str().unwrap());
    let nonce = hex(s["nonce"].as_str().unwrap());
    let ciphertext = hex(s["ciphertext"].as_str().unwrap());
    let tag = s["tag"].as_str().unwrap();
    let plaintext = s["plaintext"].as_str().unwrap();
    // The Python-produced seal opens to the exact plaintext.
    assert_eq!(
        crypto::open_sealed(&secret, &nonce, &ciphertext, tag).as_deref(),
        Some(plaintext)
    );
    // A tampered tag never decrypts.
    let mut bad = tag.to_string();
    bad.replace_range(0..1, if bad.starts_with('0') { "1" } else { "0" });
    assert_eq!(
        crypto::open_sealed(&secret, &nonce, &ciphertext, &bad),
        None
    );
}

#[test]
fn verification_response_matches_python() {
    let f = fixtures();
    let v = &f["verification_response"];
    let response = crypto::verification_response(
        &hex(v["secret"].as_str().unwrap()),
        v["scope"].as_str().unwrap(),
        v["recipient"].as_str().unwrap(),
        v["challenge"].as_str().unwrap(),
    );
    assert_eq!(response, v["response"].as_str().unwrap());
}

#[test]
fn artifact_payload_and_signature_match_python() {
    let f = fixtures();
    let a = &f["artifact"];
    let payload = crypto::artifact_payload(
        a["scope"].as_str().unwrap(),
        a["key_id"].as_str().unwrap(),
        a["policy"].as_str().unwrap(),
        a["published"].as_str().unwrap(),
        a["until"].as_str().unwrap(),
    );
    assert_eq!(payload, a["payload"].as_str().unwrap().as_bytes());
    let signature = crypto::artifact_signature(&hex(a["secret"].as_str().unwrap()), &payload);
    assert_eq!(signature, a["signature"].as_str().unwrap());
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
