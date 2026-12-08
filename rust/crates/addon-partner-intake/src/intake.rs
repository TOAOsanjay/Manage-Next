//! Pure typed intake core: event validation, deterministic journal fold,
//! change planning against the current clock and workspace rendering. No
//! I/O, no clock reads — callers pass `now` — so every rule is unit-testable
//! with fixed timestamps. The fold enforces the same invariants the plan
//! does, so an impossible history makes the journal unreadable and the
//! workspace fails closed rather than mixing scopes or exceeding budgets.

use sha2::{Digest, Sha256};

use mn_core::format::format_with;
use mn_core::time::is_canonical_utc;

use crate::config::Organization;
use crate::messages::message;

pub const MODE: &str = "synthetic-test-only";

pub const PAIRED: &str = "partner.device.paired";
pub const DEVICE_REVOKED: &str = "partner.device.revoked";
pub const ISSUED: &str = "partner.link.issued";
pub const LINK_REVOKED: &str = "partner.link.revoked";
pub const SUBMITTED: &str = "partner.intake.submitted";
pub const PREPARED: &str = "partner.item.prepared";
pub const PROCESSED: &str = "partner.item.processed";
pub const RENTED: &str = "partner.item.rented";
pub const RETURNED: &str = "partner.item.returned";
pub const REJECTED: &str = "partner.item.rejected";
pub const DISPOSED: &str = "partner.item.disposed";

pub const COMMON: [&str; 6] = ["scope", "time", "actor", "action", "outcome", "reason"];

/// The synthetic intake limit for one content file: 1 MiB.
pub const CONTENT_LIMIT: u64 = 1_048_576;
/// A submission link allows at most 100 submissions.
pub const USES_LIMIT: u32 = 100;

/// Python `str.isprintable()` parity: False for Cc/Cf/Zl/Zp/Zs (except the
/// ASCII space) and the other nonprinting categories. Unassigned code points
/// are treated as printable; acceptance never observes that difference.
fn printable(c: char) -> bool {
    if c == ' ' {
        return true;
    }
    !c.is_control()
        && !matches!(c as u32,
            0x00A0 | 0x1680 | 0x2000..=0x200F | 0x2028..=0x202F
            | 0x205F..=0x2064 | 0x2066..=0x206F | 0x3000 | 0xFEFF | 0xFFF9..=0xFFFB)
}

/// `_text`: nonempty printable text of at most `limit` characters, equal to
/// its own Python `strip()` (Unicode whitespace plus U+001C..U+001F).
pub fn is_text(value: &str, limit: usize) -> bool {
    let chars = value.chars().count();
    chars > 0
        && chars <= limit
        && value == mn_core::solution::py_strip(value)
        && value.chars().all(printable)
}

/// `_identifier`: `[a-z][a-z0-9-]{0,63}`, full match.
pub fn is_identifier(value: &str) -> bool {
    let mut chars = value.chars();
    match chars.next() {
        Some(first) if first.is_ascii_lowercase() => {}
        _ => return false,
    }
    let rest: Vec<char> = chars.collect();
    rest.len() <= 63
        && rest
            .iter()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || *c == '-')
}

/// A lowercase hex digest of exactly `length` characters.
pub fn is_hex(value: &str, length: usize) -> bool {
    value.len() == length
        && value
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

/// A nonempty decimal string that fits a `u64`.
fn decimal(value: &str) -> Option<u64> {
    if value.is_empty() || !value.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    value.parse::<u64>().ok()
}

pub fn sha256_hex(data: &[u8]) -> String {
    let mut hasher = Sha256::new();
    hasher.update(data);
    let digest = hasher.finalize();
    digest.iter().map(|byte| format!("{byte:02x}")).collect()
}

/// Intake items are content-addressed: the ID is derived from the digest, so
/// a duplicate submission can never claim a second identity.
pub fn item_id(digest: &str) -> String {
    format!("item-{}", &digest[..12])
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Action {
    Paired,
    DeviceRevoked,
    Issued,
    LinkRevoked,
    Submitted,
    Prepared,
    Processed,
    Rented,
    Returned,
    Rejected,
    Disposed,
}

impl Action {
    pub fn parse(value: &str) -> Option<Action> {
        match value {
            PAIRED => Some(Action::Paired),
            DEVICE_REVOKED => Some(Action::DeviceRevoked),
            ISSUED => Some(Action::Issued),
            LINK_REVOKED => Some(Action::LinkRevoked),
            SUBMITTED => Some(Action::Submitted),
            PREPARED => Some(Action::Prepared),
            PROCESSED => Some(Action::Processed),
            RENTED => Some(Action::Rented),
            RETURNED => Some(Action::Returned),
            REJECTED => Some(Action::Rejected),
            DISPOSED => Some(Action::Disposed),
            _ => None,
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Action::Paired => PAIRED,
            Action::DeviceRevoked => DEVICE_REVOKED,
            Action::Issued => ISSUED,
            Action::LinkRevoked => LINK_REVOKED,
            Action::Submitted => SUBMITTED,
            Action::Prepared => PREPARED,
            Action::Processed => PROCESSED,
            Action::Rented => RENTED,
            Action::Returned => RETURNED,
            Action::Rejected => REJECTED,
            Action::Disposed => DISPOSED,
        }
    }

    /// The subject fields beyond the common set, in journal field order.
    fn fields(self) -> &'static [&'static str] {
        match self {
            Action::Paired => &["subject", "organization"],
            Action::DeviceRevoked => &["subject"],
            Action::Issued => &[
                "subject",
                "organization",
                "source",
                "expires",
                "uses",
                "capability",
            ],
            Action::LinkRevoked => &["subject"],
            Action::Submitted => &[
                "subject",
                "link",
                "device",
                "organization",
                "source",
                "digest",
                "size",
            ],
            Action::Prepared
            | Action::Processed
            | Action::Rented
            | Action::Returned
            | Action::Rejected
            | Action::Disposed => &["subject"],
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Event {
    pub scope: String,
    pub time: String,
    pub actor: String,
    pub action: Action,
    pub outcome: String,
    pub reason: String,
    pub subject: String,
    pub organization: Option<String>,
    pub source: Option<String>,
    pub expires: Option<String>,
    pub uses: Option<String>,
    pub capability: Option<String>,
    pub link: Option<String>,
    pub device: Option<String>,
    pub digest: Option<String>,
    pub size: Option<String>,
}

impl Event {
    fn empty(action: Action, subject: &str) -> Event {
        Event {
            scope: String::new(),
            time: String::new(),
            actor: String::new(),
            action,
            outcome: String::new(),
            reason: String::new(),
            subject: subject.to_string(),
            organization: None,
            source: None,
            expires: None,
            uses: None,
            capability: None,
            link: None,
            device: None,
            digest: None,
            size: None,
        }
    }
}

/// `_validate(event, scope)`: exact field set per action, canonical UTC time,
/// matching scope, `success` outcome, printable actor/reason, identifier
/// subjects, and the per-action field shapes (hex digests, decimal budget
/// and size, canonical expiry, derived item IDs).
pub fn validate(
    raw: &serde_json::Map<String, serde_json::Value>,
    scope: &str,
) -> Result<Event, String> {
    let action = raw.get("action").and_then(serde_json::Value::as_str);
    let Some(action) = action.and_then(Action::parse) else {
        return Err("Invalid partner intake event action".into());
    };
    let mut expected: Vec<&str> = COMMON.to_vec();
    expected.extend_from_slice(action.fields());
    if raw.len() != expected.len() || !expected.iter().all(|key| raw.contains_key(*key)) {
        return Err("Invalid object fields".into());
    }
    let text = |key: &str| {
        raw.get(key)
            .and_then(serde_json::Value::as_str)
            .unwrap_or("")
    };
    if !is_canonical_utc(text("time")) {
        return Err("Expected a UTC timestamp".into());
    }
    if text("scope") != scope
        || text("outcome") != "success"
        || !is_text(text("actor"), 200)
        || !is_text(text("reason"), 200)
    {
        return Err("Invalid partner intake event".into());
    }
    if !is_identifier(text("subject")) {
        return Err("Invalid subject ID".into());
    }
    let optional = |key: &str| -> Option<String> {
        (action.fields().contains(&key)).then(|| text(key).to_string())
    };
    let event = Event {
        scope: text("scope").to_string(),
        time: text("time").to_string(),
        actor: text("actor").to_string(),
        action,
        outcome: text("outcome").to_string(),
        reason: text("reason").to_string(),
        subject: text("subject").to_string(),
        organization: optional("organization"),
        source: optional("source"),
        expires: optional("expires"),
        uses: optional("uses"),
        capability: optional("capability"),
        link: optional("link"),
        device: optional("device"),
        digest: optional("digest"),
        size: optional("size"),
    };
    let identifier =
        |value: &Option<String>| -> bool { value.as_deref().is_some_and(is_identifier) };
    match action {
        Action::Paired => {
            if !identifier(&event.organization) {
                return Err("Invalid organization ID".into());
            }
        }
        Action::Issued => {
            if !identifier(&event.organization) || !identifier(&event.source) {
                return Err("Invalid organization or source ID".into());
            }
            if !event.expires.as_deref().is_some_and(is_canonical_utc) {
                return Err("Expected a UTC timestamp".into());
            }
            let uses = event.uses.as_deref().and_then(decimal);
            if !matches!(uses, Some(uses) if (1..=USES_LIMIT as u64).contains(&uses)) {
                return Err("Invalid submission budget".into());
            }
            if !event
                .capability
                .as_deref()
                .is_some_and(|value| is_hex(value, 64))
            {
                return Err("Invalid capability digest".into());
            }
        }
        Action::Submitted => {
            if !identifier(&event.link)
                || !identifier(&event.device)
                || !identifier(&event.organization)
                || !identifier(&event.source)
            {
                return Err("Invalid submission reference".into());
            }
            if !event
                .digest
                .as_deref()
                .is_some_and(|value| is_hex(value, 64))
            {
                return Err("Invalid content digest".into());
            }
            let size = event.size.as_deref().and_then(decimal);
            if !matches!(size, Some(size) if size <= CONTENT_LIMIT) {
                return Err("Invalid content size".into());
            }
            if event.subject != item_id(event.digest.as_deref().expect("digest validated")) {
                return Err("Intake item ID does not match its digest".into());
            }
        }
        _ => {}
    }
    Ok(event)
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Revocation {
    pub time: String,
    pub actor: String,
    pub reason: String,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DeviceState {
    Paired,
    Revoked,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Device {
    pub org: String,
    pub state: DeviceState,
    pub paired: String,
    pub actor: String,
    pub revoked: Option<Revocation>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Link {
    pub org: String,
    pub source: String,
    pub expires: String,
    pub uses: u32,
    /// The sha256 digest of the capability token; the token itself is never
    /// stored anywhere.
    pub capability: String,
    pub issued: String,
    pub actor: String,
    pub revoked: Option<Revocation>,
    pub used: u32,
}

impl Link {
    pub fn active(&self, now: &str) -> bool {
        self.revoked.is_none() && self.expires.as_str() > now && self.used < self.uses
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ItemState {
    Intake,
    Prepared,
    Processed,
    Rented,
    Rejected,
    Disposed,
}

impl ItemState {
    pub fn catalog_key(self) -> &'static str {
        match self {
            ItemState::Intake => "state_intake",
            ItemState::Prepared => "state_prepared",
            ItemState::Processed => "state_processed",
            ItemState::Rented => "state_rented",
            ItemState::Rejected => "state_rejected",
            ItemState::Disposed => "state_disposed",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Item {
    pub org: String,
    pub source: String,
    pub link: String,
    pub device: String,
    pub digest: String,
    pub size: u64,
    pub state: ItemState,
    pub submitted: String,
    pub state_time: String,
    pub state_actor: String,
    pub state_reason: String,
}

#[derive(Debug, Default)]
pub struct Workspace {
    pub devices: Vec<(String, Device)>,
    pub links: Vec<(String, Link)>,
    pub items: Vec<(String, Item)>,
}

impl Workspace {
    pub fn device(&self, key: &str) -> Option<&Device> {
        self.devices
            .iter()
            .find(|(existing, _)| existing == key)
            .map(|(_, row)| row)
    }

    pub fn link(&self, key: &str) -> Option<&Link> {
        self.links
            .iter()
            .find(|(existing, _)| existing == key)
            .map(|(_, row)| row)
    }

    pub fn item(&self, key: &str) -> Option<&Item> {
        self.items
            .iter()
            .find(|(existing, _)| existing == key)
            .map(|(_, row)| row)
    }

    /// Items of one organization that currently occupy storage.
    pub fn stored(&self, org: &str) -> u64 {
        self.items
            .iter()
            .filter(|(_, item)| item.org == org && item.state != ItemState::Disposed)
            .count() as u64
    }
}

/// Insertion-ordered map semantics (Python dict): replace in place, push new.
fn upsert_device(rows: &mut Vec<(String, Device)>, key: &str, row: Device) {
    match rows.iter_mut().find(|(existing, _)| existing == key) {
        Some((_, slot)) => *slot = row,
        None => rows.push((key.to_string(), row)),
    }
}

/// `_fold`: replay the journal, rejecting impossible histories. Rules use
/// only journal data and the configured organizations, so replays stay
/// deterministic; expiry against the current clock is enforced at read and
/// plan time only.
pub fn fold(
    events: &[Event],
    organizations: &[(String, Organization)],
) -> Result<Workspace, String> {
    let mut workspace = Workspace::default();
    for event in events {
        let key = event.subject.as_str();
        match event.action {
            Action::Paired => {
                if workspace
                    .device(key)
                    .is_some_and(|device| device.state == DeviceState::Paired)
                {
                    return Err("Device paired twice without revocation".into());
                }
                let org = event
                    .organization
                    .clone()
                    .expect("paired events carry an organization");
                if organizations.iter().all(|(existing, _)| existing != &org) {
                    return Err("Paired device for unknown organization".into());
                }
                upsert_device(
                    &mut workspace.devices,
                    key,
                    Device {
                        org,
                        state: DeviceState::Paired,
                        paired: event.time.clone(),
                        actor: event.actor.clone(),
                        revoked: None,
                    },
                );
            }
            Action::DeviceRevoked => {
                let Some((_, device)) = workspace
                    .devices
                    .iter_mut()
                    .find(|(existing, _)| existing == key)
                else {
                    return Err("Revocation without paired device".into());
                };
                if device.state != DeviceState::Paired {
                    return Err("Revocation without paired device".into());
                }
                device.state = DeviceState::Revoked;
                device.revoked = Some(Revocation {
                    time: event.time.clone(),
                    actor: event.actor.clone(),
                    reason: event.reason.clone(),
                });
            }
            Action::Issued => {
                if workspace.link(key).is_some() {
                    return Err("Submission link issued twice".into());
                }
                let org = event
                    .organization
                    .clone()
                    .expect("issued events carry an organization");
                let source = event.source.clone().expect("issued events carry a source");
                let Some(organization) = organizations
                    .iter()
                    .find(|(existing, _)| *existing == org)
                    .map(|(_, row)| row)
                else {
                    return Err("Issued link for unknown organization".into());
                };
                if !organization.sources.contains(&source) {
                    return Err("Issued link outside the source allowlist".into());
                }
                workspace.links.push((
                    key.to_string(),
                    Link {
                        org,
                        source,
                        expires: event
                            .expires
                            .clone()
                            .expect("issued events carry an expiry"),
                        uses: event
                            .uses
                            .as_deref()
                            .and_then(decimal)
                            .expect("validated uses") as u32,
                        capability: event
                            .capability
                            .clone()
                            .expect("issued events carry a capability digest"),
                        issued: event.time.clone(),
                        actor: event.actor.clone(),
                        revoked: None,
                        used: 0,
                    },
                ));
            }
            Action::LinkRevoked => {
                let Some((_, link)) = workspace
                    .links
                    .iter_mut()
                    .find(|(existing, _)| existing == key)
                else {
                    return Err("Revocation without active link".into());
                };
                if link.revoked.is_some() || link.expires <= event.time {
                    return Err("Revocation without active link".into());
                }
                link.revoked = Some(Revocation {
                    time: event.time.clone(),
                    actor: event.actor.clone(),
                    reason: event.reason.clone(),
                });
            }
            Action::Submitted => {
                let link_id = event.link.clone().expect("submissions carry a link");
                let device_id = event.device.clone().expect("submissions carry a device");
                let digest = event.digest.clone().expect("submissions carry a digest");
                let size = event
                    .size
                    .as_deref()
                    .and_then(decimal)
                    .expect("validated size");
                let Some(link) = workspace.link(&link_id) else {
                    return Err("Submission through an unknown link".into());
                };
                if link.revoked.is_some() || link.expires < event.time || link.used >= link.uses {
                    return Err("Submission outside the link allowance".into());
                }
                let Some(device) = workspace.device(&device_id) else {
                    return Err("Submission through an unpaired device".into());
                };
                if device.state != DeviceState::Paired || device.org != link.org {
                    return Err("Submission through an unpaired device".into());
                }
                if event.organization.as_deref() != Some(link.org.as_str())
                    || event.source.as_deref() != Some(link.source.as_str())
                {
                    return Err("Submission outside the link assignment".into());
                }
                if workspace
                    .items
                    .iter()
                    .any(|(_, item)| item.digest == digest)
                {
                    return Err("Duplicate intake in journal".into());
                }
                let Some(organization) = organizations
                    .iter()
                    .find(|(existing, _)| existing.as_str() == link.org)
                    .map(|(_, row)| row)
                else {
                    return Err("Submission for unknown organization".into());
                };
                if workspace.stored(&link.org) >= organization.capacity {
                    return Err("Submission beyond the organization capacity".into());
                }
                let (org, source) = (link.org.clone(), link.source.clone());
                let (_, link) = workspace
                    .links
                    .iter_mut()
                    .find(|(existing, _)| *existing == link_id)
                    .expect("the link was checked above");
                link.used += 1;
                workspace.items.push((
                    key.to_string(),
                    Item {
                        org,
                        source,
                        link: link_id,
                        device: device_id,
                        digest,
                        size,
                        state: ItemState::Intake,
                        submitted: event.time.clone(),
                        state_time: event.time.clone(),
                        state_actor: event.actor.clone(),
                        state_reason: event.reason.clone(),
                    },
                ));
            }
            Action::Prepared
            | Action::Processed
            | Action::Rented
            | Action::Returned
            | Action::Rejected
            | Action::Disposed => {
                let Some((_, item)) = workspace
                    .items
                    .iter_mut()
                    .find(|(existing, _)| existing == key)
                else {
                    return Err("Transition without intake item".into());
                };
                let next = match (event.action, item.state) {
                    (Action::Prepared, ItemState::Intake) => ItemState::Prepared,
                    (Action::Processed, ItemState::Prepared) => ItemState::Processed,
                    (Action::Rented, ItemState::Processed) => ItemState::Rented,
                    (Action::Returned, ItemState::Rented) => ItemState::Processed,
                    (Action::Rejected, ItemState::Intake)
                    | (Action::Rejected, ItemState::Prepared)
                    | (Action::Rejected, ItemState::Processed) => ItemState::Rejected,
                    (Action::Disposed, ItemState::Intake)
                    | (Action::Disposed, ItemState::Prepared)
                    | (Action::Disposed, ItemState::Processed)
                    | (Action::Disposed, ItemState::Rejected) => ItemState::Disposed,
                    _ => return Err("Impossible item transition".into()),
                };
                item.state = next;
                item.state_time = event.time.clone();
                item.state_actor = event.actor.clone();
                item.state_reason = event.reason.clone();
            }
        }
    }
    Ok(workspace)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Operation {
    PairDevice,
    RevokeDevice,
    IssueLink,
    RevokeLink,
    Submit,
    Prepare,
    Process,
    Rent,
    Return,
    Reject,
    Dispose,
}

impl Operation {
    /// A submission authenticates with the link capability; every other
    /// change is a management operation behind the operator ceremony.
    pub fn is_submit(self) -> bool {
        self == Operation::Submit
    }
}

/// One validated change request. Identifier fields are already validated by
/// the CLI; `digest`/`size` are computed from the content file before
/// planning, and `capability_digest` is generated by the CLI for link issue.
pub struct Change<'a> {
    pub operation: Operation,
    pub subject: &'a str,
    pub organization: Option<&'a str>,
    pub source: Option<&'a str>,
    pub expires: Option<&'a str>,
    pub uses: Option<u32>,
    pub device: Option<&'a str>,
    pub capability: Option<&'a str>,
    pub capability_digest: Option<&'a str>,
    pub digest: Option<&'a str>,
    pub size: Option<u64>,
    pub reason: &'a str,
}

/// `_plan`: (journal additions, preview text) or a catalog error key for the
/// current state. `now` is a canonical UTC timestamp supplied by the caller.
pub fn plan(
    messages: &mn_core::catalog::Messages,
    change: &Change<'_>,
    workspace: &Workspace,
    organizations: &[(String, Organization)],
    now: &str,
) -> Result<(Vec<Event>, String), &'static str> {
    let preview = |key: &str, pairs: &[(&str, &str)]| {
        format_with(message(messages, key), pairs).unwrap_or_default()
    };
    match change.operation {
        Operation::PairDevice => {
            let org = change.organization.expect("pair carries an organization");
            if organizations
                .iter()
                .all(|(existing, _)| existing.as_str() != org)
            {
                return Err("unknown_organization");
            }
            if workspace
                .device(change.subject)
                .is_some_and(|device| device.state == DeviceState::Paired)
            {
                return Err("already_paired");
            }
            let mut event = Event::empty(Action::Paired, change.subject);
            event.organization = Some(org.to_string());
            Ok((
                vec![event],
                preview("pair_preview", &[("id", change.subject), ("org", org)]),
            ))
        }
        Operation::RevokeDevice => {
            let Some(device) = workspace.device(change.subject) else {
                return Err("unknown_device");
            };
            if device.state != DeviceState::Paired {
                return Err("device_not_paired");
            }
            Ok((
                vec![Event::empty(Action::DeviceRevoked, change.subject)],
                preview("revoke_device_preview", &[("id", change.subject)]),
            ))
        }
        Operation::IssueLink => {
            let org = change.organization.expect("issue carries an organization");
            let source = change.source.expect("issue carries a source");
            let expires = change.expires.expect("issue carries an expiry");
            let uses = change.uses.expect("issue carries a budget");
            let Some(organization) = organizations
                .iter()
                .find(|(existing, _)| existing == org)
                .map(|(_, row)| row)
            else {
                return Err("unknown_organization");
            };
            if !organization
                .sources
                .iter()
                .any(|allowed| allowed.as_str() == source)
            {
                return Err("source_not_allowed");
            }
            if workspace.link(change.subject).is_some() {
                return Err("link_exists");
            }
            if expires <= now {
                return Err("expiry_past");
            }
            let mut event = Event::empty(Action::Issued, change.subject);
            event.organization = Some(org.to_string());
            event.source = Some(source.to_string());
            event.expires = Some(expires.to_string());
            event.uses = Some(uses.to_string());
            event.capability = Some(
                change
                    .capability_digest
                    .expect("issue carries a capability digest")
                    .to_string(),
            );
            let uses_text = uses.to_string();
            Ok((
                vec![event],
                preview(
                    "issue_preview",
                    &[
                        ("id", change.subject),
                        ("org", org),
                        ("source", source),
                        ("uses", &uses_text),
                        ("expires", expires),
                    ],
                ),
            ))
        }
        Operation::RevokeLink => {
            let Some(link) = workspace.link(change.subject) else {
                return Err("unknown_link");
            };
            if link.revoked.is_some() {
                return Err("link_not_active");
            }
            if link.expires.as_str() <= now {
                return Err("link_expired");
            }
            Ok((
                vec![Event::empty(Action::LinkRevoked, change.subject)],
                preview("revoke_link_preview", &[("id", change.subject)]),
            ))
        }
        Operation::Submit => {
            let Some(link) = workspace.link(change.subject) else {
                return Err("unknown_link");
            };
            if link.revoked.is_some() {
                return Err("link_not_active");
            }
            if link.expires.as_str() <= now {
                return Err("link_expired");
            }
            if link.used >= link.uses {
                return Err("link_exhausted");
            }
            let token = change.capability.expect("submit carries a capability");
            if sha256_hex(token.as_bytes()) != link.capability {
                return Err("capability_invalid");
            }
            let device_id = change.device.expect("submit carries a device");
            let Some(device) = workspace.device(device_id) else {
                return Err("unknown_device");
            };
            if device.state != DeviceState::Paired {
                return Err("device_not_paired");
            }
            if device.org != link.org {
                return Err("ownership_denied");
            }
            let digest = change.digest.expect("submit carries a digest");
            if workspace
                .items
                .iter()
                .any(|(_, item)| item.digest == digest)
            {
                return Err("duplicate_intake");
            }
            let capacity = organizations
                .iter()
                .find(|(existing, _)| existing.as_str() == link.org)
                .map(|(_, row)| row.capacity)
                .expect("the link's organization is configured");
            if workspace.stored(&link.org) >= capacity {
                return Err("capacity_reached");
            }
            let size = change.size.expect("submit carries a size");
            let mut event = Event::empty(Action::Submitted, &item_id(digest));
            event.link = Some(change.subject.to_string());
            event.device = Some(device_id.to_string());
            event.organization = Some(link.org.clone());
            event.source = Some(link.source.clone());
            event.digest = Some(digest.to_string());
            event.size = Some(size.to_string());
            let size_text = size.to_string();
            Ok((
                vec![event],
                preview(
                    "submit_preview",
                    &[
                        ("org", &link.org),
                        ("source", &link.source),
                        ("link", change.subject),
                        ("device", device_id),
                        ("digest", digest),
                        ("size", &size_text),
                    ],
                ),
            ))
        }
        Operation::Prepare
        | Operation::Process
        | Operation::Rent
        | Operation::Return
        | Operation::Reject
        | Operation::Dispose => {
            let Some(item) = workspace.item(change.subject) else {
                return Err("unknown_item");
            };
            let (action, state, key) = match change.operation {
                Operation::Prepare => (Action::Prepared, ItemState::Intake, "prepare_state"),
                Operation::Process => (Action::Processed, ItemState::Prepared, "process_state"),
                Operation::Rent => (Action::Rented, ItemState::Processed, "rent_state"),
                Operation::Return => (Action::Returned, ItemState::Rented, "return_state"),
                Operation::Reject => (Action::Rejected, ItemState::Intake, "reject_state"),
                _ => (Action::Disposed, ItemState::Intake, "dispose_state"),
            };
            match change.operation {
                Operation::Reject => {
                    if !matches!(
                        item.state,
                        ItemState::Intake | ItemState::Prepared | ItemState::Processed
                    ) {
                        return Err(key);
                    }
                }
                Operation::Dispose => match item.state {
                    ItemState::Rented => return Err("dispose_state"),
                    ItemState::Disposed => return Err("already_disposed"),
                    _ => {}
                },
                _ => {
                    if item.state != state {
                        return Err(key);
                    }
                }
            }
            Ok((
                vec![Event::empty(action, change.subject)],
                preview(
                    match change.operation {
                        Operation::Prepare => "prepare_preview",
                        Operation::Process => "process_preview",
                        Operation::Rent => "rent_preview",
                        Operation::Return => "return_preview",
                        Operation::Reject => "reject_preview",
                        _ => "dispose_preview",
                    },
                    &[("id", change.subject)],
                ),
            ))
        }
    }
}

/// `_show`: the workspace body after title and boundary. Expiry and budget
/// exhaustion are enforced here against `now`: an expired or exhausted link
/// is shown as such, never as an allowance.
pub fn render_body(
    messages: &mn_core::catalog::Messages,
    workspace: &Workspace,
    organizations: &[(String, Organization)],
    now: &str,
) -> String {
    let line = |key: &str, pairs: &[(&str, &str)]| {
        let mut out = format_with(message(messages, key), pairs).unwrap_or_default();
        out.push('\n');
        out
    };
    let mut out = String::new();
    out.push_str(message(messages, "devices_heading"));
    out.push('\n');
    if workspace.devices.is_empty() {
        out.push_str(message(messages, "no_devices"));
        out.push('\n');
    }
    for (key, device) in &workspace.devices {
        let rendered = match device.state {
            DeviceState::Paired => line(
                "device_paired",
                &[
                    ("id", key),
                    ("time", &device.paired),
                    ("org", &device.org),
                    ("actor", &device.actor),
                ],
            ),
            DeviceState::Revoked => {
                let revoked = device
                    .revoked
                    .as_ref()
                    .expect("revoked devices carry a revocation");
                line(
                    "device_revoked",
                    &[
                        ("id", key),
                        ("time", &revoked.time),
                        ("actor", &revoked.actor),
                        ("reason", &revoked.reason),
                        ("org", &device.org),
                    ],
                )
            }
        };
        out.push_str(&rendered);
    }
    out.push_str(message(messages, "links_heading"));
    out.push('\n');
    if workspace.links.is_empty() {
        out.push_str(message(messages, "no_links"));
        out.push('\n');
    }
    for (key, link) in &workspace.links {
        let used = link.used.to_string();
        let uses = link.uses.to_string();
        let rendered = if let Some(revoked) = &link.revoked {
            line(
                "link_revoked_line",
                &[
                    ("id", key),
                    ("org", &link.org),
                    ("source", &link.source),
                    ("revoked", &revoked.time),
                    ("actor", &revoked.actor),
                    ("reason", &revoked.reason),
                    ("expires", &link.expires),
                ],
            )
        } else if link.expires.as_str() <= now {
            line(
                "link_expired_line",
                &[
                    ("id", key),
                    ("org", &link.org),
                    ("source", &link.source),
                    ("expires", &link.expires),
                    ("time", &link.issued),
                    ("actor", &link.actor),
                ],
            )
        } else if link.used >= link.uses {
            line(
                "link_exhausted_line",
                &[
                    ("id", key),
                    ("org", &link.org),
                    ("source", &link.source),
                    ("uses", &uses),
                    ("time", &link.issued),
                    ("actor", &link.actor),
                ],
            )
        } else {
            line(
                "link_active",
                &[
                    ("id", key),
                    ("org", &link.org),
                    ("source", &link.source),
                    ("expires", &link.expires),
                    ("used", &used),
                    ("uses", &uses),
                    ("time", &link.issued),
                    ("actor", &link.actor),
                ],
            )
        };
        out.push_str(&rendered);
    }
    out.push_str(message(messages, "items_heading"));
    out.push('\n');
    if workspace.items.is_empty() {
        out.push_str(message(messages, "no_items"));
        out.push('\n');
    }
    for (key, item) in &workspace.items {
        let size = item.size.to_string();
        let common: Vec<(&str, &str)> = vec![
            ("id", key.as_str()),
            ("org", &item.org),
            ("source", &item.source),
            ("link", &item.link),
            ("state", message(messages, item.state.catalog_key())),
            ("time", &item.state_time),
            ("digest", &item.digest),
            ("size", &size),
        ];
        let rendered = match item.state {
            ItemState::Rejected | ItemState::Disposed => {
                let mut pairs = common.clone();
                pairs.push(("actor", &item.state_actor));
                pairs.push(("reason", &item.state_reason));
                line("item_settled", &pairs)
            }
            _ => line("item_line", &common),
        };
        out.push_str(&rendered);
    }
    out.push_str(message(messages, "storage_heading"));
    out.push('\n');
    for (key, organization) in organizations {
        let stored = workspace.stored(key).to_string();
        let capacity = organization.capacity.to_string();
        out.push_str(&line(
            "storage_line",
            &[("org", key), ("stored", &stored), ("capacity", &capacity)],
        ));
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn organizations() -> Vec<(String, Organization)> {
        vec![(
            "org-a".to_string(),
            Organization {
                sources: vec!["studio".to_string(), "archief".to_string()],
                capacity: 2,
            },
        )]
    }

    fn event(action: Action, subject: &str, time: &str) -> Event {
        let mut event = Event::empty(action, subject);
        event.time = time.to_string();
        event.actor = "lead".to_string();
        event.reason = "Synthetic".to_string();
        match action {
            Action::Paired => event.organization = Some("org-a".into()),
            Action::Issued => {
                event.organization = Some("org-a".into());
                event.source = Some("studio".into());
                event.expires = Some("2027-01-01T00:00:00Z".into());
                event.uses = Some("1".into());
                event.capability = Some("0".repeat(64));
            }
            Action::Submitted => {
                event.link = Some("link-a".into());
                event.device = Some("cam-a".into());
                event.organization = Some("org-a".into());
                event.source = Some("studio".into());
                event.digest = Some("a".repeat(64));
                event.size = Some("12".into());
            }
            _ => {}
        }
        event
    }

    /// A submitted event whose digest derives to the given item subject.
    fn submitted(digest: &str, time: &str) -> Event {
        let mut event = event(Action::Submitted, &item_id(digest), time);
        event.digest = Some(digest.to_string());
        event
    }

    fn base_history() -> Vec<Event> {
        vec![
            event(Action::Paired, "cam-a", "2026-07-01T09:00:00Z"),
            event(Action::Issued, "link-a", "2026-07-02T09:00:00Z"),
            submitted(&"a".repeat(64), "2026-07-03T09:00:00Z"),
        ]
    }

    #[test]
    fn identifiers_text_and_hex_match_the_contract() {
        assert!(is_identifier("cam-a"));
        assert!(!is_identifier("Cam-A"));
        assert!(!is_identifier(&format!("a{}", "-".repeat(64))));
        assert!(is_text("Synthetic intake", 200));
        assert!(!is_text(" padded ", 200));
        assert!(is_hex(&"0".repeat(64), 64));
        assert!(!is_hex(&"F".repeat(64), 64));
        assert!(!is_hex("00", 64));
        assert_eq!(item_id(&"a".repeat(64)), "item-aaaaaaaaaaaa");
    }

    #[test]
    fn fold_enforces_device_link_and_item_machines() {
        let workspace = fold(&base_history(), &organizations()).unwrap();
        assert_eq!(
            workspace.device("cam-a").unwrap().state,
            DeviceState::Paired
        );
        assert_eq!(workspace.link("link-a").unwrap().used, 1);
        assert_eq!(workspace.stored("org-a"), 1);

        // A second pairing without revocation is impossible.
        let mut twice = base_history();
        twice.push(event(Action::Paired, "cam-a", "2026-07-04T09:00:00Z"));
        assert!(fold(&twice, &organizations()).is_err());
        // Revoke, then re-pair: the device comes back fresh.
        twice.pop();
        twice.push(event(
            Action::DeviceRevoked,
            "cam-a",
            "2026-07-04T09:00:00Z",
        ));
        twice.push(event(Action::Paired, "cam-a", "2026-07-05T09:00:00Z"));
        assert_eq!(
            fold(&twice, &organizations())
                .unwrap()
                .device("cam-a")
                .unwrap()
                .state,
            DeviceState::Paired
        );
        // Double revocation is impossible.
        twice.push(event(
            Action::DeviceRevoked,
            "cam-a",
            "2026-07-06T09:00:00Z",
        ));
        twice.push(event(
            Action::DeviceRevoked,
            "cam-a",
            "2026-07-07T09:00:00Z",
        ));
        assert!(fold(&twice, &organizations()).is_err());
    }

    #[test]
    fn fold_enforces_link_allowlist_budget_and_expiry() {
        // A link outside the allowlist never enters the journal.
        let mut outside = base_history();
        let mut issued = event(Action::Issued, "link-b", "2026-07-02T09:00:00Z");
        issued.source = Some("pers".into());
        outside.push(issued);
        assert!(fold(&outside, &organizations()).is_err());

        // A submission beyond the single-use budget is impossible.
        let mut budget = base_history();
        budget.push(submitted(&"b".repeat(64), "2026-07-04T09:00:00Z"));
        assert!(fold(&budget, &organizations()).is_err());

        // A submission after the link expiry is impossible.
        let mut late = base_history();
        late[2].time = "2027-06-01T09:00:00Z".to_string();
        assert!(fold(&late, &organizations()).is_err());

        // Revoking an expired link is impossible; an unexpired one revokes.
        let mut revoke = base_history();
        revoke.push(event(Action::LinkRevoked, "link-a", "2026-12-01T09:00:00Z"));
        assert!(fold(&revoke, &organizations())
            .unwrap()
            .link("link-a")
            .unwrap()
            .revoked
            .is_some());
        revoke[3].time = "2027-06-02T09:00:00Z".to_string();
        assert!(fold(&revoke, &organizations()).is_err());
    }

    #[test]
    fn fold_enforces_ownership_duplicates_and_capacity() {
        // A device of another organization cannot submit through the link.
        let mut foreign = base_history();
        foreign[0].organization = Some("org-b".into());
        let orgs = {
            let mut orgs = organizations();
            orgs.push((
                "org-b".to_string(),
                Organization {
                    sources: vec!["studio".into()],
                    capacity: 1,
                },
            ));
            orgs
        };
        assert!(fold(&foreign, &orgs).is_err());

        // The same content digest is refused a second identity.
        let mut duplicate = base_history();
        duplicate.push(submitted(&"a".repeat(64), "2026-07-04T09:00:00Z"));
        assert!(fold(&duplicate, &organizations()).is_err());

        // Capacity 2: a second distinct item fits, a third does not.
        let mut second = base_history();
        second[1].uses = Some("3".into());
        second.push(submitted(&"b".repeat(64), "2026-07-04T09:00:00Z"));
        assert_eq!(fold(&second, &organizations()).unwrap().stored("org-a"), 2);
        second.push(submitted(&"c".repeat(64), "2026-07-05T09:00:00Z"));
        assert!(fold(&second, &organizations()).is_err());
        // Disposal frees the capacity again.
        second.pop();
        second.push(event(
            Action::Disposed,
            &item_id(&"b".repeat(64)),
            "2026-07-05T09:00:00Z",
        ));
        second.push(submitted(&"c".repeat(64), "2026-07-06T09:00:00Z"));
        assert_eq!(fold(&second, &organizations()).unwrap().stored("org-a"), 2);
    }

    #[test]
    fn fold_enforces_the_item_transition_order() {
        let item = item_id(&"a".repeat(64));
        let transition = |action: Action, time: &str| {
            let mut history = base_history();
            history.push(event(action, &item, time));
            fold(&history, &organizations())
        };
        assert!(transition(Action::Processed, "2026-07-04T09:00:00Z").is_err());
        assert!(transition(Action::Prepared, "2026-07-04T09:00:00Z").is_ok());
        assert!(transition(Action::Rented, "2026-07-04T09:00:00Z").is_err());
        assert!(transition(Action::Returned, "2026-07-04T09:00:00Z").is_err());

        let mut history = base_history();
        history.push(event(Action::Prepared, &item, "2026-07-04T09:00:00Z"));
        history.push(event(Action::Processed, &item, "2026-07-05T09:00:00Z"));
        history.push(event(Action::Rented, &item, "2026-07-06T09:00:00Z"));
        // A rented item cannot be rejected or disposed before its return.
        let mut rejected = history.clone();
        rejected.push(event(Action::Rejected, &item, "2026-07-07T09:00:00Z"));
        assert!(fold(&rejected, &organizations()).is_err());
        let mut disposed = history.clone();
        disposed.push(event(Action::Disposed, &item, "2026-07-07T09:00:00Z"));
        assert!(fold(&disposed, &organizations()).is_err());
        // Returning makes it processed again; disposal then frees capacity.
        history.push(event(Action::Returned, &item, "2026-07-07T09:00:00Z"));
        assert_eq!(
            fold(&history, &organizations())
                .unwrap()
                .item(&item)
                .unwrap()
                .state,
            ItemState::Processed
        );
        history.push(event(Action::Disposed, &item, "2026-07-08T09:00:00Z"));
        let workspace = fold(&history, &organizations()).unwrap();
        assert_eq!(workspace.item(&item).unwrap().state, ItemState::Disposed);
        assert_eq!(workspace.stored("org-a"), 0);
        // Disposal is final.
        history.push(event(Action::Disposed, &item, "2026-07-09T09:00:00Z"));
        assert!(fold(&history, &organizations()).is_err());
    }

    fn messages() -> mn_core::catalog::Messages {
        let root = mn_core::catalog::project_root().expect("project root");
        crate::messages::load(&root, "en").expect("english catalog")
    }

    fn change<'a>(operation: Operation, subject: &'a str) -> Change<'a> {
        Change {
            operation,
            subject,
            organization: None,
            source: None,
            expires: None,
            uses: None,
            device: None,
            capability: None,
            capability_digest: None,
            digest: None,
            size: None,
            reason: "Synthetic",
        }
    }

    #[test]
    fn plan_checks_state_budget_and_allowlist_against_the_clock() {
        let messages = messages();
        let orgs = organizations();
        let now = "2026-12-08T00:00:00Z";
        let workspace = fold(&base_history(), &orgs).unwrap();

        // Pairing: unknown organizations and paired devices are refused.
        let mut pair = change(Operation::PairDevice, "cam-b");
        pair.organization = Some("org-x");
        assert_eq!(
            plan(&messages, &pair, &workspace, &orgs, now),
            Err("unknown_organization")
        );
        pair.organization = Some("org-a");
        assert!(plan(&messages, &pair, &workspace, &orgs, now).is_ok());
        pair.subject = "cam-a";
        assert_eq!(
            plan(&messages, &pair, &workspace, &orgs, now),
            Err("already_paired")
        );

        // Links: the allowlist, existing IDs and past expiries are refused.
        let mut issue = change(Operation::IssueLink, "link-b");
        issue.organization = Some("org-a");
        issue.source = Some("archief");
        issue.expires = Some("2027-06-01T00:00:00Z");
        issue.uses = Some(2);
        let zero_digest = "0".repeat(64);
        issue.capability_digest = Some(&zero_digest);
        assert!(plan(&messages, &issue, &workspace, &orgs, now).is_ok());
        issue.source = Some("pers");
        assert_eq!(
            plan(&messages, &issue, &workspace, &orgs, now),
            Err("source_not_allowed")
        );
        issue.source = Some("archief");
        issue.expires = Some("2026-12-08T00:00:00Z");
        assert_eq!(
            plan(&messages, &issue, &workspace, &orgs, now),
            Err("expiry_past")
        );
        issue.expires = Some("2027-06-01T00:00:00Z");
        issue.subject = "link-a";
        assert_eq!(
            plan(&messages, &issue, &workspace, &orgs, now),
            Err("link_exists")
        );

        // The seeded single-use link is exhausted for further submissions.
        let mut submit = change(Operation::Submit, "link-a");
        submit.device = Some("cam-a");
        submit.capability = Some("token");
        let fresh_digest = "b".repeat(64);
        submit.digest = Some(&fresh_digest);
        submit.size = Some(12);
        assert_eq!(
            plan(&messages, &submit, &workspace, &orgs, now),
            Err("link_exhausted")
        );
    }

    #[test]
    fn render_marks_expired_exhausted_and_settled_rows() {
        let messages = messages();
        let orgs = organizations();
        let item = item_id(&"a".repeat(64));
        let mut history = base_history();
        history.push(event(Action::Prepared, &item, "2026-07-04T09:00:00Z"));
        history.push(event(Action::Processed, &item, "2026-07-05T09:00:00Z"));
        history.push(event(Action::Rejected, &item, "2026-07-06T09:00:00Z"));
        let workspace = fold(&history, &orgs).unwrap();
        let body = render_body(&messages, &workspace, &orgs, "2026-12-08T00:00:00Z");
        assert!(body.contains("cam-a: paired 2026-07-01T09:00:00Z for org-a by lead"));
        // The seeded link expires 2027-01-01 and its one use is spent.
        assert!(body.contains(
            "link-a: org-a/studio exhausted its 1 uses (issued 2026-07-02T09:00:00Z by lead)"
        ));
        assert!(body.contains(&format!(
            "{item}: org-a/studio via link-a — rejected 2026-07-06T09:00:00Z by lead: Synthetic"
        )));
        assert!(body.contains("org-a: 1 of 2 items stored"));
        // Past the expiry the same link renders as expired.
        let body = render_body(&messages, &workspace, &orgs, "2027-06-01T00:00:00Z");
        assert!(body.contains("link-a: org-a/studio expired 2027-01-01T00:00:00Z (issued 2026-07-02T09:00:00Z by lead)"));
    }
}
