//! Pure view-pipeline acceptance over fixed bytes: authorization order,
//! redaction to the five-field projection, source filter, estimate and
//! retention disclosure, stale-revision 409 and unavailable-source 503.

use std::collections::HashSet;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};

static COUNTER: AtomicU64 = AtomicU64::new(0);

use addon_audit_producers::{config, connect, messages, view};
use mn_core::catalog::Messages;

struct Fixture {
    dir: PathBuf,
    solution: config::ProducerSolution,
    producer_ids: Vec<String>,
    template: String,
    en: Messages,
    nl: Messages,
}

fn fixture() -> Fixture {
    let dir = std::env::temp_dir().join(format!(
        "mn-producers-view-test-{}-{}",
        std::process::id(),
        COUNTER.fetch_add(1, Ordering::SeqCst)
    ));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    // Producer 1: exact, with an unrelated internal field that must never
    // be exposed. Producer 2: sampled, with a retention boundary.
    std::fs::write(
        dir.join("orders.json"),
        r#"[{"time":"2026-03-02T12:00:00Z","actor":"<i>Planner</i>","action":"Close work order","outcome":"failed","internal":"not-for-display"}]"#,
    )
    .unwrap();
    std::fs::write(
        dir.join("risks.json"),
        r#"{"sample_every": 4, "events": [
            {"time":"2025-12-01T00:00:00Z","actor":"Old","action":"risks.registered","outcome":"success","scope":"secret-scope"},
            {"time":"2026-03-01T12:00:00Z","actor":"Recorder","action":"risks.registered","outcome":"success","scope":"secret-scope"}
        ]}"#,
    )
    .unwrap();
    std::fs::write(
        dir.join("producers.json"),
        r#"{"version": 1, "name": "Sample", "audit_owner": "Sanjay", "producers": [
            {"id": "orders", "source": "orders.json", "contract": "producer-contract-orders-v1", "decision": "synthetic-decision-1"},
            {"id": "risks", "source": "risks.json", "contract": "producer-contract-risks-v1", "decision": "synthetic-decision-2", "retained_from": "2026-01-01T00:00:00Z"}
        ], "readers": ["reader"]}"#,
    )
    .unwrap();
    let solution = config::load(&dir.join("producers.json")).unwrap();
    let producer_ids = solution
        .producers
        .iter()
        .map(|producer| producer.id.clone())
        .collect();
    let (root, en, nl) = messages::load_pair().unwrap();
    let template = std::fs::read_to_string(root.join("auditlog.html")).unwrap();
    Fixture {
        dir,
        solution,
        producer_ids,
        template,
        en,
        nl,
    }
}

impl Fixture {
    fn get(
        &self,
        route: &str,
        query: &str,
        user: Option<&str>,
        method: &str,
    ) -> mn_core::reply::Reply {
        let producers = self.solution.producers.clone();
        let context = view::Context {
            name: "Sample",
            readers: &self.solution.readers,
            producers: &self.producer_ids,
            template: &self.template,
            en: &self.en,
            nl: &self.nl,
        };
        view::respond(
            view::Request {
                route,
                query,
                method,
                remote_user: user,
            },
            context,
            move || connect::connect(&producers),
        )
    }
}

#[test]
fn authorization_and_validation_come_before_any_source_read() {
    let fixture = fixture();
    let reply = fixture.get("/missing", "", Some("reader"), "GET");
    assert_eq!(reply.status.code(), 404);
    let reply = fixture.get("/", "", Some("outsider"), "GET");
    assert_eq!(reply.status.code(), 403);
    assert_eq!(reply.body, fixture.en["forbidden"]);
    let reply = fixture.get("/", "", None, "GET");
    assert_eq!(reply.status.code(), 403);
    let reply = fixture.get("/", "", Some("reader"), "POST");
    assert_eq!(reply.status.code(), 405);
    assert!(reply
        .headers()
        .contains(&("Allow".to_string(), "GET".to_string())));
    // Even with a broken source, the authorization answer stays 403/405.
    std::fs::write(fixture.dir.join("orders.json"), "{").unwrap();
    assert_eq!(
        fixture.get("/", "", Some("outsider"), "GET").status.code(),
        403
    );
    std::fs::remove_dir_all(&fixture.dir).unwrap();
}

#[test]
fn unavailable_or_malformed_sources_are_503_never_partial() {
    let fixture = fixture();
    std::fs::remove_file(fixture.dir.join("risks.json")).unwrap();
    for route in ["/", "/api/events"] {
        let reply = fixture.get(route, "", Some("reader"), "GET");
        assert_eq!(reply.status.code(), 503);
        assert_eq!(reply.body, fixture.en["unavailable"]);
    }
    std::fs::write(
        fixture.dir.join("risks.json"),
        "{\"events\": [], \"sample_every\": 1}",
    )
    .unwrap();
    assert_eq!(
        fixture.get("/", "", Some("reader"), "GET").status.code(),
        503
    );
    std::fs::remove_dir_all(&fixture.dir).unwrap();
}

#[test]
fn api_projects_exactly_five_fields_with_server_assigned_source() {
    let fixture = fixture();
    let reply = fixture.get("/api/events", "", Some("reader"), "GET");
    assert_eq!(reply.status.code(), 200);
    assert_eq!(reply.mime, "application/json");
    let rows: Vec<serde_json::Value> = serde_json::from_str(&reply.body).unwrap();
    assert_eq!(rows.len(), 2); // the pre-boundary event is not connected
    for row in &rows {
        let object = row.as_object().unwrap();
        let keys: HashSet<String> = object.keys().cloned().collect();
        assert_eq!(
            keys,
            ["time", "actor", "action", "outcome", "source"]
                .iter()
                .map(|key| key.to_string())
                .collect::<HashSet<_>>()
        );
    }
    // Newest first, source provenance per row.
    assert_eq!(rows[0]["source"], "orders");
    assert_eq!(rows[1]["source"], "risks");
    // Redaction: unrelated producer fields never appear.
    assert!(!reply.body.contains("not-for-display"));
    assert!(!reply.body.contains("secret-scope"));
    // The outcome and source filters reach the API.
    let reply = fixture.get("/api/events", "source=risks", Some("reader"), "GET");
    let rows: Vec<serde_json::Value> = serde_json::from_str(&reply.body).unwrap();
    assert_eq!(rows.len(), 1);
    assert_eq!(rows[0]["action"], "risks.registered");
    let reply = fixture.get(
        "/api/events",
        "outcome=failed&source=risks",
        Some("reader"),
        "GET",
    );
    assert_eq!(reply.body, "[]");
    std::fs::remove_dir_all(&fixture.dir).unwrap();
}

#[test]
fn html_discloses_per_source_estimates_and_the_retention_boundary() {
    let fixture = fixture();
    let reply = fixture.get("/", "", Some("reader"), "GET");
    assert_eq!(reply.status.code(), 200);
    assert_eq!(reply.mime, "text/html");
    // Exact connected count over both sources.
    assert!(reply
        .body
        .contains("Exact connected count: 2 (failed: 1; succeeded: 1)."));
    // Estimate provenance stays per source; the exact source has none.
    assert!(reply.body.contains("Estimated source count for risks: 4."));
    assert!(!reply.body.contains("Estimated source count for orders"));
    // Retention boundary disclosure with count and boundary.
    assert!(reply
        .body
        .contains("Retention boundary for risks: 1 recorded events before 2026-01-01T00:00:00Z"));
    // Redaction and escaping in the table.
    assert!(reply.body.contains("&lt;i&gt;Planner&lt;/i&gt;"));
    assert!(!reply.body.contains("not-for-display"));
    assert!(!reply.body.contains("secret-scope"));
    // Source column headers.
    assert!(reply.body.contains("<th scope=\"col\">Source</th>"));
    std::fs::remove_dir_all(&fixture.dir).unwrap();
}

#[test]
fn source_filter_and_language_switch_keep_the_selection() {
    let fixture = fixture();
    let reply = fixture.get("/", "source=orders", Some("reader"), "GET");
    assert_eq!(reply.status.code(), 200);
    assert!(reply
        .body
        .contains("Exact connected count: 1 (failed: 1; succeeded: 0)."));
    assert!(reply.body.contains("Close work order"));
    assert!(!reply.body.contains("risks.registered"));
    // The Dutch view keeps the source filter.
    let reply = fixture.get("/", "source=orders&lang=nl", Some("reader"), "GET");
    assert!(reply.body.contains("<html lang=\"nl\">"));
    assert!(reply.body.contains("Exact verbonden aantal: 1"));
    // Unknown sources and outcomes are refused before any read.
    assert_eq!(
        fixture
            .get("/", "source=nope", Some("reader"), "GET")
            .status
            .code(),
        400
    );
    assert_eq!(
        fixture
            .get("/", "outcome=typo", Some("reader"), "GET")
            .status
            .code(),
        400
    );
    assert_eq!(
        fixture
            .get("/api/events", "source=nope", Some("reader"), "GET")
            .status
            .code(),
        400
    );
    std::fs::remove_dir_all(&fixture.dir).unwrap();
}

#[test]
fn stale_revisions_conflict_and_group_keys_are_revision_bound() {
    let fixture = fixture();
    let first = fixture.get("/", "", Some("reader"), "GET");
    let revision = {
        let producers = fixture.solution.producers.clone();
        connect::connect(&producers).unwrap().revision
    };
    let group = connect::action_key(&revision, "risks.registered");
    // A stale snapshot reference conflicts.
    let stale = "0".repeat(64);
    let reply = fixture.get("/", &format!("snapshot={stale}"), Some("reader"), "GET");
    assert_eq!(reply.status.code(), 409);
    assert_eq!(reply.body, fixture.en["snapshot_changed"]);
    // The current revision passes and the group opens.
    let reply = fixture.get("/", &format!("snapshot={revision}"), Some("reader"), "GET");
    assert_eq!(reply.status.code(), 200);
    let reply = fixture.get("/", &format!("group={group}"), Some("reader"), "GET");
    assert_eq!(reply.status.code(), 200);
    assert!(reply.body.contains("risks.registered · All events"));
    assert!(!reply.body.contains("Close work order"));
    // An unknown group is 404; a changing source moves the revision.
    let reply = fixture.get("/", &format!("group={stale}"), Some("reader"), "GET");
    assert_eq!(reply.status.code(), 404);
    assert_eq!(reply.body, fixture.en["group_not_found"]);
    std::fs::write(fixture.dir.join("orders.json"), "[]").unwrap();
    let reply = fixture.get("/", &format!("snapshot={revision}"), Some("reader"), "GET");
    assert_eq!(reply.status.code(), 409);
    let _ = first;
    std::fs::remove_dir_all(&fixture.dir).unwrap();
}

#[test]
fn pagination_bounds_follow_the_audit_grammar() {
    let fixture = fixture();
    // One connected event per source; page 2 does not exist.
    let reply = fixture.get("/", "page=2", Some("reader"), "GET");
    assert_eq!(reply.status.code(), 404);
    assert_eq!(reply.body, fixture.en["page_not_found"]);
    for query in [
        "page=0",
        "page=1&page=2",
        "page=1000000000",
        "group=bad",
        "snapshot=",
        "lang=xx",
    ] {
        assert_eq!(
            fixture.get("/", query, Some("reader"), "GET").status.code(),
            400,
            "accepted {query}"
        );
    }
    std::fs::remove_dir_all(&fixture.dir).unwrap();
}
