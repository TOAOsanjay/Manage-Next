//! Pure typed workspace core: event validation, deterministic journal
//! fold, change planning against the current clock and workspace
//! rendering. No I/O, no clock reads — callers pass `now` — so every rule
//! is unit-testable with fixed timestamps. Sibling of the
//! addon-verification register core; the Python acceptance suite is the
//! judge.
//!
//! Authority model: partner grants live in the journal and carry an
//! organization, an authority class (`operator`, `pairing` or `physical`),
//! an optional room scope and an optional expiry. Scoped actions need an
//! active grant whose class and scope cover the action; governance changes
//! (units, assignments, grants, handoff review) need the solution's
//! reviewer credential and never a grant. Physical controls are recorded
//! only — this block never activates anything.

use mn_core::format::format_with;
use mn_core::time::is_canonical_utc;

use crate::devices::{Device, Kind};
use crate::messages::message;

pub const MODE: &str = "synthetic-test-only";

pub const UNIT_REGISTERED: &str = "partner.unit.registered";
pub const GRANT_ISSUED: &str = "partner.grant.issued";
pub const GRANT_REVOKED: &str = "partner.grant.revoked";
pub const ASSIGNMENT_RECORDED: &str = "partner.assignment.recorded";
pub const ASSIGNMENT_RELEASED: &str = "partner.assignment.released";
pub const PAIRING_REQUESTED: &str = "partner.pairing.requested";
pub const PAIRING_COMPLETED: &str = "partner.pairing.completed";
pub const DISPLAY_COMMANDED: &str = "partner.display.commanded";
pub const PHYSICAL_COMMANDED: &str = "partner.physical.commanded";
pub const HANDOFF_SUBMITTED: &str = "partner.handoff.submitted";
pub const HANDOFF_REVIEWED: &str = "partner.handoff.reviewed";
pub const INCIDENT_OPENED: &str = "partner.incident.opened";
pub const INCIDENT_CLOSED: &str = "partner.incident.closed";

pub const COMMON: [&str; 6] = ["scope", "time", "actor", "action", "outcome", "reason"];

/// Python `str.isprintable()` parity: False for Cc/Cf/Zl/Zp/Zs (except the
/// ASCII space) and the other nonprinting categories.
fn printable(c: char) -> bool {
    if c == ' ' {
        return true;
    }
    !c.is_control()
        && !matches!(c as u32,
            0x00A0 | 0x1680 | 0x2000..=0x200F | 0x2028..=0x202F
            | 0x205F..=0x2064 | 0x2066..=0x206F | 0x3000 | 0xFEFF | 0xFFF9..=0xFFFB)
}

/// Nonempty printable text of at most `limit` characters, equal to its own
/// Python `strip()`.
pub fn is_text(value: &str, limit: usize) -> bool {
    let chars = value.chars().count();
    chars > 0
        && chars <= limit
        && value == mn_core::solution::py_strip(value)
        && value.chars().all(printable)
}

/// `[a-z][a-z0-9-]{0,63}`, full match.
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

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Action {
    UnitRegistered,
    GrantIssued,
    GrantRevoked,
    AssignmentRecorded,
    AssignmentReleased,
    PairingRequested,
    PairingCompleted,
    DisplayCommanded,
    PhysicalCommanded,
    HandoffSubmitted,
    HandoffReviewed,
    IncidentOpened,
    IncidentClosed,
}

impl Action {
    pub fn parse(value: &str) -> Option<Action> {
        match value {
            UNIT_REGISTERED => Some(Action::UnitRegistered),
            GRANT_ISSUED => Some(Action::GrantIssued),
            GRANT_REVOKED => Some(Action::GrantRevoked),
            ASSIGNMENT_RECORDED => Some(Action::AssignmentRecorded),
            ASSIGNMENT_RELEASED => Some(Action::AssignmentReleased),
            PAIRING_REQUESTED => Some(Action::PairingRequested),
            PAIRING_COMPLETED => Some(Action::PairingCompleted),
            DISPLAY_COMMANDED => Some(Action::DisplayCommanded),
            PHYSICAL_COMMANDED => Some(Action::PhysicalCommanded),
            HANDOFF_SUBMITTED => Some(Action::HandoffSubmitted),
            HANDOFF_REVIEWED => Some(Action::HandoffReviewed),
            INCIDENT_OPENED => Some(Action::IncidentOpened),
            INCIDENT_CLOSED => Some(Action::IncidentClosed),
            _ => None,
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Action::UnitRegistered => UNIT_REGISTERED,
            Action::GrantIssued => GRANT_ISSUED,
            Action::GrantRevoked => GRANT_REVOKED,
            Action::AssignmentRecorded => ASSIGNMENT_RECORDED,
            Action::AssignmentReleased => ASSIGNMENT_RELEASED,
            Action::PairingRequested => PAIRING_REQUESTED,
            Action::PairingCompleted => PAIRING_COMPLETED,
            Action::DisplayCommanded => DISPLAY_COMMANDED,
            Action::PhysicalCommanded => PHYSICAL_COMMANDED,
            Action::HandoffSubmitted => HANDOFF_SUBMITTED,
            Action::HandoffReviewed => HANDOFF_REVIEWED,
            Action::IncidentOpened => INCIDENT_OPENED,
            Action::IncidentClosed => INCIDENT_CLOSED,
        }
    }

    /// Required fields beyond the common set, in canonical journal order.
    fn required(self) -> &'static [&'static str] {
        match self {
            Action::UnitRegistered => &["unit", "kind", "name"],
            Action::GrantIssued => &["account", "org", "role"],
            Action::GrantRevoked => &["account", "org"],
            Action::AssignmentRecorded => &["item", "kind", "target", "name"],
            Action::AssignmentReleased => &["item"],
            Action::PairingRequested => &["account", "device", "room", "expires"],
            Action::PairingCompleted => &["account", "device", "room"],
            Action::DisplayCommanded | Action::PhysicalCommanded => {
                &["account", "device", "room", "command"]
            }
            Action::HandoffSubmitted => &["account", "shift", "room", "summary"],
            Action::HandoffReviewed => &["shift", "decision"],
            Action::IncidentOpened => &["account", "incident", "room", "summary"],
            Action::IncidentClosed => &["account", "incident"],
        }
    }

    /// Optional fields, in canonical journal order (grant issue only).
    fn optional(self) -> &'static [&'static str] {
        match self {
            Action::GrantIssued => &["room", "expires"],
            _ => &[],
        }
    }

    /// True when the outcome may be `unavailable` (device commands): an
    /// offline device is recorded honestly, never as a simulated success.
    fn allows_unavailable(self) -> bool {
        matches!(self, Action::DisplayCommanded | Action::PhysicalCommanded)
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
    /// Action-specific fields in canonical order.
    pub fields: Vec<(&'static str, String)>,
}

impl Event {
    pub fn field(&self, name: &str) -> Option<&str> {
        self.fields
            .iter()
            .find(|(key, _)| *key == name)
            .map(|(_, value)| value.as_str())
    }
}

fn identifier_field(
    raw: &serde_json::Map<String, serde_json::Value>,
    key: &'static str,
) -> Result<String, String> {
    let value = raw
        .get(key)
        .and_then(serde_json::Value::as_str)
        .unwrap_or("");
    if !is_identifier(value) {
        return Err(format!("Invalid {key} ID"));
    }
    Ok(value.to_string())
}

fn text_field(
    raw: &serde_json::Map<String, serde_json::Value>,
    key: &'static str,
) -> Result<String, String> {
    let value = raw
        .get(key)
        .and_then(serde_json::Value::as_str)
        .unwrap_or("");
    if !is_text(value, 200) {
        return Err(format!("Invalid {key} text"));
    }
    Ok(value.to_string())
}

fn choice(value: &str, choices: &[&str]) -> bool {
    choices.contains(&value)
}

/// Validate one raw journal object against the solution scope: exact field
/// set per action, canonical UTC times, printable text, identifier IDs and
/// the honest-outcome rule for device commands.
pub fn validate(
    raw: &serde_json::Map<String, serde_json::Value>,
    scope: &str,
) -> Result<Event, String> {
    let action = raw.get("action").and_then(serde_json::Value::as_str);
    let Some(action) = action.and_then(Action::parse) else {
        return Err("Invalid partner event action".into());
    };
    let text = |key: &str| {
        raw.get(key)
            .and_then(serde_json::Value::as_str)
            .unwrap_or("")
    };
    if !is_canonical_utc(text("time")) {
        return Err("Expected a UTC timestamp".into());
    }
    if text("scope") != scope || !is_text(text("actor"), 200) || !is_text(text("reason"), 200) {
        return Err("Invalid partner event".into());
    }
    let outcome = text("outcome");
    if outcome != "success" && !(outcome == "unavailable" && action.allows_unavailable()) {
        return Err("Invalid partner event outcome".into());
    }
    // Exact field set: common + required + the present optional fields.
    let mut expected: Vec<&str> = COMMON.to_vec();
    expected.extend_from_slice(action.required());
    expected.extend_from_slice(action.optional());
    if raw.len() > expected.len() || !expected.iter().all(|key| raw.contains_key(*key)) {
        // The loop above also demands the optional keys; recheck without them.
        let mandatory: Vec<&str> = {
            let mut keys: Vec<&str> = COMMON.to_vec();
            keys.extend_from_slice(action.required());
            keys
        };
        let optional_present = action
            .optional()
            .iter()
            .filter(|key| raw.contains_key(**key))
            .count();
        if raw.len() != mandatory.len() + optional_present
            || !mandatory.iter().all(|key| raw.contains_key(*key))
        {
            return Err("Invalid object fields".into());
        }
    }
    let mut fields: Vec<(&'static str, String)> = Vec::new();
    for key in action.required() {
        match *key {
            "unit" => fields.push(("unit", identifier_field(raw, "unit")?)),
            "item" => fields.push(("item", identifier_field(raw, "item")?)),
            "account" => fields.push(("account", identifier_field(raw, "account")?)),
            "org" => fields.push(("org", identifier_field(raw, "org")?)),
            "room" => fields.push(("room", identifier_field(raw, "room")?)),
            "target" => fields.push(("target", identifier_field(raw, "target")?)),
            "device" => fields.push(("device", identifier_field(raw, "device")?)),
            "shift" => fields.push(("shift", identifier_field(raw, "shift")?)),
            "incident" => fields.push(("incident", identifier_field(raw, "incident")?)),
            "name" => fields.push(("name", text_field(raw, "name")?)),
            "summary" => fields.push(("summary", text_field(raw, "summary")?)),
            "kind" => {
                let value = text("kind");
                let valid = match action {
                    Action::UnitRegistered => choice(value, &["room", "group"]),
                    Action::AssignmentRecorded => choice(value, &["resource", "display", "staff"]),
                    _ => false,
                };
                if !valid {
                    return Err("Invalid kind".into());
                }
                fields.push(("kind", value.to_string()));
            }
            "role" => {
                let value = text("role");
                if Role::parse(value).is_none() {
                    return Err("Invalid grant role".into());
                }
                fields.push(("role", value.to_string()));
            }
            "command" => {
                let value = text("command");
                let valid = match action {
                    Action::DisplayCommanded => choice(value, &["on", "off"]),
                    Action::PhysicalCommanded => choice(value, &["lock", "unlock"]),
                    _ => false,
                };
                if !valid {
                    return Err("Invalid device command".into());
                }
                fields.push(("command", value.to_string()));
            }
            "decision" => {
                let value = text("decision");
                if !choice(value, &["approved", "rejected"]) {
                    return Err("Invalid handoff decision".into());
                }
                fields.push(("decision", value.to_string()));
            }
            "expires" => {
                let value = text("expires");
                if !is_canonical_utc(value) {
                    return Err("Expected a UTC timestamp".into());
                }
                fields.push(("expires", value.to_string()));
            }
            _ => return Err("Invalid object fields".into()),
        }
    }
    for key in action.optional() {
        if !raw.contains_key(*key) {
            continue;
        }
        match *key {
            "room" => fields.push(("room", identifier_field(raw, "room")?)),
            "expires" => {
                let value = text("expires");
                if !is_canonical_utc(value) {
                    return Err("Expected a UTC timestamp".into());
                }
                fields.push(("expires", value.to_string()));
            }
            _ => return Err("Invalid object fields".into()),
        }
    }
    // Canonical field order for the writer, regardless of file order.
    let order: Vec<&str> = action
        .required()
        .iter()
        .chain(action.optional().iter())
        .copied()
        .collect();
    fields.sort_by_key(|(key, _)| order.iter().position(|name| *name == *key).unwrap_or(0));
    fields.dedup_by_key(|(key, _)| *key);
    Ok(Event {
        scope: text("scope").to_string(),
        time: text("time").to_string(),
        actor: text("actor").to_string(),
        action,
        outcome: outcome.to_string(),
        reason: text("reason").to_string(),
        fields,
    })
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Role {
    Operator,
    Pairing,
    Physical,
}

impl Role {
    pub fn parse(value: &str) -> Option<Role> {
        match value {
            "operator" => Some(Role::Operator),
            "pairing" => Some(Role::Pairing),
            "physical" => Some(Role::Physical),
            _ => None,
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Role::Operator => "operator",
            Role::Pairing => "pairing",
            Role::Physical => "physical",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum UnitKind {
    Room,
    Group,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Unit {
    pub kind: UnitKind,
    pub name: String,
    pub registered: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct GrantSlot {
    pub role: Role,
    pub room: Option<String>,
    pub expires: Option<String>,
    pub issued: String,
    pub issued_by: String,
    pub issue_reason: String,
    pub revoked: Option<(String, String, String)>,
}

impl GrantSlot {
    /// Active at `now`: unrevoked and unexpired. Expiry is enforced here,
    /// at read and plan time; there is no background purge.
    pub fn active_at(&self, now: &str) -> bool {
        self.revoked.is_none() && self.expires.as_deref().is_none_or(|expires| expires > now)
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Assignment {
    pub kind: String,
    pub target: String,
    pub name: String,
    pub recorded: String,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PairingStatus {
    Pending,
    Paired,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PairingSlot {
    pub room: String,
    pub expires: String,
    pub requested: String,
    pub account: String,
    pub status: PairingStatus,
    pub completed: Option<String>,
}

impl PairingSlot {
    /// A pending pairing whose window has passed allows nothing.
    pub fn awaiting_at(&self, now: &str) -> bool {
        self.status == PairingStatus::Pending && self.expires.as_str() > now
    }

    pub fn expired_at(&self, now: &str) -> bool {
        self.status == PairingStatus::Pending && self.expires.as_str() <= now
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HandoffStatus {
    Pending,
    Approved,
    Rejected,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HandoffSlot {
    pub room: String,
    pub summary: String,
    pub account: String,
    pub submitted: String,
    pub status: HandoffStatus,
    pub reviewed: Option<(String, String, String)>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum IncidentStatus {
    Open,
    Closed,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct IncidentSlot {
    pub room: String,
    pub summary: String,
    pub account: String,
    pub opened: String,
    pub status: IncidentStatus,
    pub closed: Option<(String, String, String)>,
}

#[derive(Debug, Default)]
pub struct Workspace {
    pub units: Vec<(String, Unit)>,
    pub grants: Vec<((String, String), GrantSlot)>,
    pub assignments: Vec<(String, Assignment)>,
    pub pairings: Vec<(String, PairingSlot)>,
    pub handoffs: Vec<(String, HandoffSlot)>,
    pub incidents: Vec<(String, IncidentSlot)>,
}

/// Insertion-ordered map semantics (Python dict): replace in place, push new.
fn upsert<K: PartialEq + Clone, V>(rows: &mut Vec<(K, V)>, key: K, row: V) {
    match rows.iter_mut().find(|(existing, _)| *existing == key) {
        Some((_, slot)) => *slot = row,
        None => rows.push((key, row)),
    }
}

impl Workspace {
    pub fn unit(&self, id: &str) -> Option<&Unit> {
        self.units
            .iter()
            .find(|(existing, _)| existing == id)
            .map(|(_, row)| row)
    }

    pub fn is_room(&self, id: &str) -> bool {
        self.unit(id)
            .is_some_and(|unit| unit.kind == UnitKind::Room)
    }

    pub fn grant(&self, account: &str, org: &str) -> Option<&GrantSlot> {
        self.grants
            .iter()
            .find(|((existing_account, existing_org), _)| {
                existing_account == account && existing_org == org
            })
            .map(|(_, slot)| slot)
    }

    pub fn assignment(&self, item: &str) -> Option<&Assignment> {
        self.assignments
            .iter()
            .find(|(existing, _)| existing == item)
            .map(|(_, row)| row)
    }

    pub fn pairing(&self, device: &str) -> Option<&PairingSlot> {
        self.pairings
            .iter()
            .find(|(existing, _)| existing == device)
            .map(|(_, slot)| slot)
    }

    pub fn handoff(&self, shift: &str) -> Option<&HandoffSlot> {
        self.handoffs
            .iter()
            .find(|(existing, _)| existing == shift)
            .map(|(_, slot)| slot)
    }

    pub fn incident(&self, incident: &str) -> Option<&IncidentSlot> {
        self.incidents
            .iter()
            .find(|(existing, _)| existing == incident)
            .map(|(_, slot)| slot)
    }
}

/// Replay the journal, rejecting impossible histories. Rules use only
/// journal data (event timestamps), so replays stay deterministic; expiry
/// against the current clock is enforced at read and plan time only.
pub fn fold(events: &[Event]) -> Result<Workspace, String> {
    let mut workspace = Workspace::default();
    for event in events {
        let field = |name: &str| {
            event
                .field(name)
                .expect("validated events carry their required fields")
        };
        match event.action {
            Action::UnitRegistered => {
                let id = field("unit");
                if workspace.unit(id).is_some() {
                    return Err("Unit registered twice".into());
                }
                let kind = match field("kind") {
                    "room" => UnitKind::Room,
                    _ => UnitKind::Group,
                };
                workspace.units.push((
                    id.to_string(),
                    Unit {
                        kind,
                        name: field("name").to_string(),
                        registered: event.time.clone(),
                    },
                ));
            }
            Action::GrantIssued => {
                let key = (field("account").to_string(), field("org").to_string());
                if let Some(slot) = workspace.grant(&key.0, &key.1) {
                    let active = slot.revoked.is_none()
                        && slot
                            .expires
                            .as_deref()
                            .is_none_or(|expires| *expires > *event.time);
                    if active {
                        return Err("Overlapping partner grant".into());
                    }
                }
                if let Some(room) = event.field("room") {
                    if !workspace.is_room(room) {
                        return Err("Grant for an unregistered room".into());
                    }
                }
                upsert(
                    &mut workspace.grants,
                    key,
                    GrantSlot {
                        role: Role::parse(field("role")).expect("validated role"),
                        room: event.field("room").map(str::to_string),
                        expires: event.field("expires").map(str::to_string),
                        issued: event.time.clone(),
                        issued_by: event.actor.clone(),
                        issue_reason: event.reason.clone(),
                        revoked: None,
                    },
                );
            }
            Action::GrantRevoked => {
                let key = (field("account").to_string(), field("org").to_string());
                let Some(slot) = workspace
                    .grants
                    .iter_mut()
                    .find(|((account, org), _)| *account == key.0 && *org == key.1)
                    .map(|(_, slot)| slot)
                else {
                    return Err("Revocation without an issued grant".into());
                };
                let active = slot.revoked.is_none()
                    && slot
                        .expires
                        .as_deref()
                        .is_none_or(|expires| *expires > *event.time);
                if !active {
                    return Err("Revocation without an active grant".into());
                }
                slot.revoked = Some((
                    event.time.clone(),
                    event.actor.clone(),
                    event.reason.clone(),
                ));
            }
            Action::AssignmentRecorded => {
                let item = field("item");
                if workspace.assignment(item).is_some() {
                    return Err("Conflicting assignment".into());
                }
                if workspace.unit(field("target")).is_none() {
                    return Err("Assignment to an unregistered target".into());
                }
                workspace.assignments.push((
                    item.to_string(),
                    Assignment {
                        kind: field("kind").to_string(),
                        target: field("target").to_string(),
                        name: field("name").to_string(),
                        recorded: event.time.clone(),
                    },
                ));
            }
            Action::AssignmentReleased => {
                let item = field("item");
                let Some(position) = workspace
                    .assignments
                    .iter()
                    .position(|(existing, _)| existing == item)
                else {
                    return Err("Release without an active assignment".into());
                };
                workspace.assignments.remove(position);
            }
            Action::PairingRequested => {
                let device = field("device");
                if !workspace.is_room(field("room")) {
                    return Err("Pairing for an unregistered room".into());
                }
                if let Some(slot) = workspace.pairing(device) {
                    if slot.status == PairingStatus::Paired || slot.expires > event.time {
                        return Err("Overlapping pairing request".into());
                    }
                }
                upsert(
                    &mut workspace.pairings,
                    device.to_string(),
                    PairingSlot {
                        room: field("room").to_string(),
                        expires: field("expires").to_string(),
                        requested: event.time.clone(),
                        account: field("account").to_string(),
                        status: PairingStatus::Pending,
                        completed: None,
                    },
                );
            }
            Action::PairingCompleted => {
                let device = field("device");
                let Some(slot) = workspace
                    .pairings
                    .iter_mut()
                    .find(|(existing, _)| existing == device)
                    .map(|(_, slot)| slot)
                else {
                    return Err("Completion without a pending pairing".into());
                };
                if slot.status != PairingStatus::Pending
                    || slot.expires <= event.time
                    || slot.room != field("room")
                {
                    return Err("Completion without a pending pairing".into());
                }
                slot.status = PairingStatus::Paired;
                slot.completed = Some(event.time.clone());
            }
            Action::DisplayCommanded | Action::PhysicalCommanded => {
                let device = field("device");
                let Some(slot) = workspace.pairing(device) else {
                    return Err("Command to an unpaired device".into());
                };
                if slot.status != PairingStatus::Paired || slot.room != field("room") {
                    return Err("Command to an unpaired device".into());
                }
            }
            Action::HandoffSubmitted => {
                let shift = field("shift");
                if !workspace.is_room(field("room")) {
                    return Err("Handoff for an unregistered room".into());
                }
                if let Some(slot) = workspace.handoff(shift) {
                    if slot.status != HandoffStatus::Rejected {
                        return Err("Handoff submitted twice".into());
                    }
                }
                upsert(
                    &mut workspace.handoffs,
                    shift.to_string(),
                    HandoffSlot {
                        room: field("room").to_string(),
                        summary: field("summary").to_string(),
                        account: field("account").to_string(),
                        submitted: event.time.clone(),
                        status: HandoffStatus::Pending,
                        reviewed: None,
                    },
                );
            }
            Action::HandoffReviewed => {
                let shift = field("shift");
                let Some(slot) = workspace
                    .handoffs
                    .iter_mut()
                    .find(|(existing, _)| existing == shift)
                    .map(|(_, slot)| slot)
                else {
                    return Err("Review without a pending handoff".into());
                };
                if slot.status != HandoffStatus::Pending {
                    return Err("Review without a pending handoff".into());
                }
                slot.status = match field("decision") {
                    "approved" => HandoffStatus::Approved,
                    _ => HandoffStatus::Rejected,
                };
                slot.reviewed = Some((
                    event.time.clone(),
                    event.actor.clone(),
                    event.reason.clone(),
                ));
            }
            Action::IncidentOpened => {
                let incident = field("incident");
                if !workspace.is_room(field("room")) {
                    return Err("Incident for an unregistered room".into());
                }
                if let Some(slot) = workspace.incident(incident) {
                    if slot.status == IncidentStatus::Open {
                        return Err("Incident opened twice".into());
                    }
                }
                upsert(
                    &mut workspace.incidents,
                    incident.to_string(),
                    IncidentSlot {
                        room: field("room").to_string(),
                        summary: field("summary").to_string(),
                        account: field("account").to_string(),
                        opened: event.time.clone(),
                        status: IncidentStatus::Open,
                        closed: None,
                    },
                );
            }
            Action::IncidentClosed => {
                let incident = field("incident");
                let Some(slot) = workspace
                    .incidents
                    .iter_mut()
                    .find(|(existing, _)| existing == incident)
                    .map(|(_, slot)| slot)
                else {
                    return Err("Closure without an open incident".into());
                };
                if slot.status != IncidentStatus::Open {
                    return Err("Closure without an open incident".into());
                }
                slot.status = IncidentStatus::Closed;
                slot.closed = Some((
                    event.time.clone(),
                    event.actor.clone(),
                    event.reason.clone(),
                ));
            }
        }
    }
    Ok(workspace)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Operation {
    RegisterRoom,
    RegisterGroup,
    Assign,
    Unassign,
    IssueGrant,
    RevokeGrant,
    PairDevice,
    CompletePairing,
    DisplayCommand,
    PhysicalCommand,
    SubmitHandoff,
    ReviewHandoff,
    OpenIncident,
    CloseIncident,
}

impl Operation {
    /// Scoped actions act in the name of a partner account and need an
    /// active grant; governance actions never take `--as`.
    pub fn is_scoped(self) -> bool {
        matches!(
            self,
            Operation::PairDevice
                | Operation::CompletePairing
                | Operation::DisplayCommand
                | Operation::PhysicalCommand
                | Operation::SubmitHandoff
                | Operation::OpenIncident
                | Operation::CloseIncident
        )
    }
}

/// One validated change request; every field is already shape-validated by
/// the CLI, so the plan only applies state and authority rules.
#[derive(Clone)]
pub struct Change<'a> {
    pub operation: Operation,
    pub reason: &'a str,
    pub id: Option<&'a str>,
    pub name: Option<&'a str>,
    pub kind: Option<&'a str>,
    pub target: Option<&'a str>,
    pub partner: Option<&'a str>,
    pub account: Option<&'a str>,
    pub org: Option<&'a str>,
    pub role: Option<&'a str>,
    pub room: Option<&'a str>,
    pub expires: Option<&'a str>,
    pub command: Option<&'a str>,
    pub decision: Option<&'a str>,
    pub summary: Option<&'a str>,
}

/// One planned journal event: the action, its honest outcome and its
/// action-specific fields in canonical order.
#[derive(Debug)]
pub struct Planned {
    pub action: Action,
    pub outcome: &'static str,
    pub fields: Vec<(&'static str, String)>,
}

#[derive(Debug)]
pub struct Plan {
    pub additions: Vec<Planned>,
    pub preview: String,
    /// Per-device results for command operations: (device, reached).
    pub results: Vec<(String, bool)>,
    /// The catalog key printed after a successful record.
    pub done: &'static str,
}

fn field_str(name: &'static str, value: &str) -> (&'static str, String) {
    (name, value.to_string())
}

/// The authority check every scoped action passes: an active grant for the
/// partner account and organization, with the authority class the action
/// needs and a room scope that covers the target room.
fn require_grant(
    workspace: &Workspace,
    partner: &str,
    org: &str,
    needed: Role,
    room: Option<&str>,
    authority_key: &'static str,
    now: &str,
) -> Result<(), &'static str> {
    // Grants may not exist for an unknown organization scope; the check is
    // purely journal-driven: no active grant, no action.
    let Some(slot) = workspace
        .grant(partner, org)
        .filter(|slot| slot.active_at(now))
    else {
        return Err("no_grant");
    };
    if slot.role != needed {
        return Err(authority_key);
    }
    if let (Some(grant_room), Some(target)) = (&slot.room, room) {
        if grant_room != target {
            return Err("cross_scope");
        }
    }
    Ok(())
}

/// Localized grant-scope fragment: `scope_room` with the room, or
/// `scope_org` for an organization-wide grant.
fn grant_scope(messages: &mn_core::catalog::Messages, room: Option<&str>) -> String {
    match room {
        Some(room) => {
            format_with(message(messages, "scope_room"), &[("room", room)]).unwrap_or_default()
        }
        None => message(messages, "scope_org").to_string(),
    }
}

/// Localized validity fragment; empty for grants without an expiry.
fn grant_until(messages: &mn_core::catalog::Messages, expires: Option<&str>) -> String {
    match expires {
        Some(expires) => format_with(message(messages, "until_fragment"), &[("expires", expires)])
            .unwrap_or_default(),
        None => String::new(),
    }
}

/// Plan one change against the folded workspace and the current clock.
/// `devices` is the local adapter; it is required exactly by the device
/// operations and the read view.
pub fn plan(
    messages: &mn_core::catalog::Messages,
    change: &Change<'_>,
    workspace: &Workspace,
    devices: Option<&[Device]>,
    now: &str,
) -> Result<Plan, &'static str> {
    let preview = |key: &str, pairs: &[(&str, &str)]| {
        format_with(message(messages, key), pairs).unwrap_or_default()
    };
    let planned = |action: Action, fields: Vec<(&'static str, String)>| Plan {
        additions: vec![Planned {
            action,
            outcome: "success",
            fields,
        }],
        preview: String::new(),
        results: Vec::new(),
        done: "recorded",
    };
    match change.operation {
        Operation::RegisterRoom | Operation::RegisterGroup => {
            let id = change.id.expect("validated");
            let name = change.name.expect("validated");
            if workspace.unit(id).is_some() {
                return Err("unit_exists");
            }
            let kind = if change.operation == Operation::RegisterRoom {
                "room"
            } else {
                "group"
            };
            let mut plan = planned(
                Action::UnitRegistered,
                vec![
                    field_str("unit", id),
                    field_str("kind", kind),
                    field_str("name", name),
                ],
            );
            plan.preview = preview(
                &format!("register_{kind}_preview"),
                &[("id", id), ("name", name)],
            );
            Ok(plan)
        }
        Operation::Assign => {
            let item = change.id.expect("validated");
            let kind = change.kind.expect("validated");
            let target = change.target.expect("validated");
            let name = change.name.expect("validated");
            if workspace.assignment(item).is_some() {
                return Err("assignment_exists");
            }
            if workspace.unit(target).is_none() {
                return Err("unknown_target");
            }
            let mut plan = planned(
                Action::AssignmentRecorded,
                vec![
                    field_str("item", item),
                    field_str("kind", kind),
                    field_str("target", target),
                    field_str("name", name),
                ],
            );
            plan.preview = preview(
                "assign_preview",
                &[
                    ("item", item),
                    ("kind", kind),
                    ("target", target),
                    ("name", name),
                ],
            );
            Ok(plan)
        }
        Operation::Unassign => {
            let item = change.id.expect("validated");
            let Some(assignment) = workspace.assignment(item) else {
                return Err("unknown_assignment");
            };
            let mut plan = planned(Action::AssignmentReleased, vec![field_str("item", item)]);
            plan.preview = preview(
                "unassign_preview",
                &[("item", item), ("target", &assignment.target)],
            );
            Ok(plan)
        }
        Operation::IssueGrant => {
            let account = change.account.expect("validated");
            let org = change.org.expect("validated");
            let role = change.role.expect("validated");
            if let Some(room) = change.room {
                if !workspace.is_room(room) {
                    return Err("unknown_room");
                }
            }
            if let Some(expires) = change.expires {
                if expires <= now {
                    return Err("expiry_past");
                }
            }
            if workspace
                .grant(account, org)
                .is_some_and(|slot| slot.active_at(now))
            {
                return Err("grant_exists");
            }
            let mut fields = vec![
                field_str("account", account),
                field_str("org", org),
                field_str("role", role),
            ];
            if let Some(room) = change.room {
                fields.push(field_str("room", room));
            }
            if let Some(expires) = change.expires {
                fields.push(field_str("expires", expires));
            }
            let mut plan = planned(Action::GrantIssued, fields);
            let scope = grant_scope(messages, change.room);
            let until = grant_until(messages, change.expires);
            plan.preview = preview(
                "issue_grant_preview",
                &[
                    ("account", account),
                    ("org", org),
                    ("role", role),
                    ("scope", &scope),
                    ("until", &until),
                ],
            );
            Ok(plan)
        }
        Operation::RevokeGrant => {
            let account = change.account.expect("validated");
            let org = change.org.expect("validated");
            let Some(slot) = workspace
                .grant(account, org)
                .filter(|slot| slot.active_at(now))
            else {
                return Err("unknown_grant");
            };
            let mut plan = planned(
                Action::GrantRevoked,
                vec![field_str("account", account), field_str("org", org)],
            );
            let scope = grant_scope(messages, slot.room.as_deref());
            plan.preview = preview(
                "revoke_grant_preview",
                &[
                    ("account", account),
                    ("org", org),
                    ("role", slot.role.as_str()),
                    ("scope", &scope),
                ],
            );
            Ok(plan)
        }
        Operation::PairDevice => {
            let device = change.id.expect("validated");
            let room = change.room.expect("validated");
            let expires = change.expires.expect("validated");
            let partner = change.partner.expect("validated");
            let org = change.org.expect("validated");
            require_grant(
                workspace,
                partner,
                org,
                Role::Pairing,
                Some(room),
                "authority_pairing",
                now,
            )?;
            if !workspace.is_room(room) {
                return Err("unknown_room");
            }
            if expires <= now {
                return Err("expiry_past");
            }
            let devices = devices.expect("device operations load the adapter");
            if !devices.iter().any(|entry| entry.id == device) {
                return Err("unknown_device");
            }
            if let Some(slot) = workspace.pairing(device) {
                if slot.status == PairingStatus::Paired {
                    return Err("pairing_final");
                }
                if slot.expires.as_str() > now {
                    return Err("pairing_exists");
                }
            }
            let mut plan = planned(
                Action::PairingRequested,
                vec![
                    field_str("account", partner),
                    field_str("device", device),
                    field_str("room", room),
                    field_str("expires", expires),
                ],
            );
            plan.preview = preview(
                "pair_preview",
                &[("device", device), ("room", room), ("expires", expires)],
            );
            Ok(plan)
        }
        Operation::CompletePairing => {
            let device = change.id.expect("validated");
            let partner = change.partner.expect("validated");
            let org = change.org.expect("validated");
            let Some(slot) = workspace.pairing(device) else {
                return Err("unknown_pairing");
            };
            if slot.status == PairingStatus::Paired {
                return Err("pairing_final");
            }
            if slot.expires.as_str() <= now {
                return Err("pairing_expired");
            }
            require_grant(
                workspace,
                partner,
                org,
                Role::Pairing,
                Some(&slot.room),
                "authority_pairing",
                now,
            )?;
            let mut plan = planned(
                Action::PairingCompleted,
                vec![
                    field_str("account", partner),
                    field_str("device", device),
                    field_str("room", &slot.room),
                ],
            );
            plan.preview = preview(
                "complete_pairing_preview",
                &[("device", device), ("room", &slot.room)],
            );
            Ok(plan)
        }
        Operation::DisplayCommand => {
            let command = change.command.expect("validated");
            let room = change.room.expect("validated");
            let partner = change.partner.expect("validated");
            let org = change.org.expect("validated");
            require_grant(
                workspace,
                partner,
                org,
                Role::Operator,
                Some(room),
                "authority_operator",
                now,
            )?;
            if !workspace.is_room(room) {
                return Err("unknown_room");
            }
            let devices = devices.expect("device operations load the adapter");
            // The room's displays are the paired display devices of the room;
            // the operator action plane never reaches unpaired devices.
            let targets: Vec<(&Device, &PairingSlot)> = devices
                .iter()
                .filter(|device| device.kind == Kind::Display)
                .filter_map(|device| workspace.pairing(&device.id).map(|slot| (device, slot)))
                .filter(|(_, slot)| slot.status == PairingStatus::Paired && slot.room == room)
                .collect();
            if targets.is_empty() {
                return Err("no_displays");
            }
            let mut additions = Vec::with_capacity(targets.len());
            let mut results = Vec::with_capacity(targets.len());
            let mut names = Vec::with_capacity(targets.len());
            for (device, _) in &targets {
                let reached = device.online;
                additions.push(Planned {
                    action: Action::DisplayCommanded,
                    outcome: if reached { "success" } else { "unavailable" },
                    fields: vec![
                        field_str("account", partner),
                        field_str("device", &device.id),
                        field_str("room", room),
                        field_str("command", command),
                    ],
                });
                results.push((device.id.clone(), reached));
                names.push(device.id.as_str());
            }
            let reached = results.iter().filter(|(_, ok)| *ok).count();
            let done = if reached == results.len() {
                "recorded"
            } else if reached > 0 {
                "partial"
            } else {
                "device_offline"
            };
            Ok(Plan {
                additions,
                preview: preview(
                    "display_preview",
                    &[
                        ("command", command),
                        ("room", room),
                        ("devices", &names.join(", ")),
                    ],
                ),
                results,
                done,
            })
        }
        Operation::PhysicalCommand => {
            let command = change.command.expect("validated");
            let device_id = change.id.expect("validated");
            let partner = change.partner.expect("validated");
            let org = change.org.expect("validated");
            let Some(slot) = workspace.pairing(device_id) else {
                return Err("unknown_pairing");
            };
            if slot.status != PairingStatus::Paired {
                return Err("unknown_pairing");
            }
            // Physical controls need the separately approved authority; an
            // operator grant is refused here by design, never by accident.
            require_grant(
                workspace,
                partner,
                org,
                Role::Physical,
                Some(&slot.room),
                "authority_physical",
                now,
            )?;
            let devices = devices.expect("device operations load the adapter");
            let Some(device) = devices.iter().find(|device| device.id == device_id) else {
                return Err("unknown_device");
            };
            if device.kind != Kind::Door {
                return Err("device_not_physical");
            }
            let outcome = if device.online {
                "success"
            } else {
                "unavailable"
            };
            let done = if device.online {
                "recorded"
            } else {
                "device_offline"
            };
            Ok(Plan {
                additions: vec![Planned {
                    action: Action::PhysicalCommanded,
                    outcome,
                    fields: vec![
                        field_str("account", partner),
                        field_str("device", device_id),
                        field_str("room", &slot.room),
                        field_str("command", command),
                    ],
                }],
                preview: preview(
                    "physical_preview",
                    &[
                        ("command", command),
                        ("device", device_id),
                        ("room", &slot.room),
                    ],
                ),
                results: vec![(device_id.to_string(), device.online)],
                done,
            })
        }
        Operation::SubmitHandoff => {
            let shift = change.id.expect("validated");
            let room = change.room.expect("validated");
            let summary = change.summary.expect("validated");
            let partner = change.partner.expect("validated");
            let org = change.org.expect("validated");
            require_grant(
                workspace,
                partner,
                org,
                Role::Operator,
                Some(room),
                "authority_operator",
                now,
            )?;
            if !workspace.is_room(room) {
                return Err("unknown_room");
            }
            match workspace.handoff(shift) {
                Some(slot) if slot.status == HandoffStatus::Pending => {
                    return Err("handoff_pending")
                }
                Some(slot) if slot.status == HandoffStatus::Approved => {
                    return Err("handoff_final")
                }
                _ => {}
            }
            let mut plan = planned(
                Action::HandoffSubmitted,
                vec![
                    field_str("account", partner),
                    field_str("shift", shift),
                    field_str("room", room),
                    field_str("summary", summary),
                ],
            );
            plan.preview = preview(
                "handoff_preview",
                &[("shift", shift), ("room", room), ("summary", summary)],
            );
            Ok(plan)
        }
        Operation::ReviewHandoff => {
            let shift = change.id.expect("validated");
            let decision = change.decision.expect("validated");
            let Some(slot) = workspace.handoff(shift) else {
                return Err("unknown_handoff");
            };
            if slot.status != HandoffStatus::Pending {
                return Err("handoff_decided");
            }
            let mut plan = planned(
                Action::HandoffReviewed,
                vec![field_str("shift", shift), field_str("decision", decision)],
            );
            plan.preview = preview(
                &format!("review_{decision}_preview"),
                &[("shift", shift), ("room", &slot.room)],
            );
            Ok(plan)
        }
        Operation::OpenIncident => {
            let incident = change.id.expect("validated");
            let room = change.room.expect("validated");
            let summary = change.summary.expect("validated");
            let partner = change.partner.expect("validated");
            let org = change.org.expect("validated");
            require_grant(
                workspace,
                partner,
                org,
                Role::Operator,
                Some(room),
                "authority_operator",
                now,
            )?;
            if !workspace.is_room(room) {
                return Err("unknown_room");
            }
            if workspace
                .incident(incident)
                .is_some_and(|slot| slot.status == IncidentStatus::Open)
            {
                return Err("incident_exists");
            }
            let mut plan = planned(
                Action::IncidentOpened,
                vec![
                    field_str("account", partner),
                    field_str("incident", incident),
                    field_str("room", room),
                    field_str("summary", summary),
                ],
            );
            plan.preview = preview(
                "incident_open_preview",
                &[("incident", incident), ("room", room), ("summary", summary)],
            );
            Ok(plan)
        }
        Operation::CloseIncident => {
            let incident = change.id.expect("validated");
            let partner = change.partner.expect("validated");
            let org = change.org.expect("validated");
            let Some(slot) = workspace.incident(incident) else {
                return Err("unknown_incident");
            };
            if slot.status != IncidentStatus::Open {
                return Err("incident_closed");
            }
            require_grant(
                workspace,
                partner,
                org,
                Role::Operator,
                Some(&slot.room),
                "authority_operator",
                now,
            )?;
            let mut plan = planned(
                Action::IncidentClosed,
                vec![
                    field_str("account", partner),
                    field_str("incident", incident),
                ],
            );
            plan.preview = preview(
                "incident_close_preview",
                &[("incident", incident), ("room", &slot.room)],
            );
            Ok(plan)
        }
    }
}

/// The workspace body after title and boundary: rooms, groups, grants,
/// assignments, devices with their pairing and adapter status, handoffs
/// and incidents. Expiry is enforced here against `now`.
pub fn render_body(
    messages: &mn_core::catalog::Messages,
    workspace: &Workspace,
    devices: &[Device],
    now: &str,
) -> String {
    let mut out = String::new();
    let line = |out: &mut String, key: &str, pairs: &[(&str, &str)]| {
        out.push_str(&format_with(message(messages, key), pairs).unwrap_or_default());
        out.push('\n');
    };

    out.push_str(message(messages, "rooms_heading"));
    out.push('\n');
    let rooms: Vec<_> = workspace
        .units
        .iter()
        .filter(|(_, unit)| unit.kind == UnitKind::Room)
        .collect();
    if rooms.is_empty() {
        line(&mut out, "no_rooms", &[]);
    }
    for (id, unit) in rooms {
        line(
            &mut out,
            "unit_row",
            &[
                ("id", id),
                ("name", &unit.name),
                ("registered", &unit.registered),
            ],
        );
    }

    out.push_str(message(messages, "groups_heading"));
    out.push('\n');
    let groups: Vec<_> = workspace
        .units
        .iter()
        .filter(|(_, unit)| unit.kind == UnitKind::Group)
        .collect();
    if groups.is_empty() {
        line(&mut out, "no_groups", &[]);
    }
    for (id, unit) in groups {
        line(
            &mut out,
            "unit_row",
            &[
                ("id", id),
                ("name", &unit.name),
                ("registered", &unit.registered),
            ],
        );
    }

    out.push_str(message(messages, "grants_heading"));
    out.push('\n');
    if workspace.grants.is_empty() {
        line(&mut out, "no_grants", &[]);
    }
    for ((account, org), slot) in &workspace.grants {
        let scope = grant_scope(messages, slot.room.as_deref());
        if let Some((revoked, actor, reason)) = &slot.revoked {
            line(
                &mut out,
                "grant_revoked",
                &[
                    ("account", account),
                    ("org", org),
                    ("role", slot.role.as_str()),
                    ("scope", &scope),
                    ("revoked", revoked),
                    ("actor", actor),
                    ("reason", reason),
                ],
            );
        } else if slot.active_at(now) {
            let until = grant_until(messages, slot.expires.as_deref());
            line(
                &mut out,
                "grant_active",
                &[
                    ("account", account),
                    ("org", org),
                    ("role", slot.role.as_str()),
                    ("scope", &scope),
                    ("until", &until),
                    ("issued", &slot.issued),
                    ("actor", &slot.issued_by),
                    ("reason", &slot.issue_reason),
                ],
            );
        } else {
            line(
                &mut out,
                "grant_expired",
                &[
                    ("account", account),
                    ("org", org),
                    ("role", slot.role.as_str()),
                    ("scope", &scope),
                    ("expires", slot.expires.as_deref().unwrap_or("")),
                    ("issued", &slot.issued),
                    ("actor", &slot.issued_by),
                    ("reason", &slot.issue_reason),
                ],
            );
        }
    }

    out.push_str(message(messages, "assignments_heading"));
    out.push('\n');
    if workspace.assignments.is_empty() {
        line(&mut out, "no_assignments", &[]);
    }
    for (item, row) in &workspace.assignments {
        line(
            &mut out,
            "assignment_row",
            &[
                ("item", item),
                ("kind", &row.kind),
                ("target", &row.target),
                ("name", &row.name),
                ("recorded", &row.recorded),
            ],
        );
    }

    out.push_str(message(messages, "devices_heading"));
    out.push('\n');
    if devices.is_empty() {
        line(&mut out, "no_devices", &[]);
    }
    for device in devices {
        let pairing = match workspace.pairing(&device.id) {
            Some(slot) if slot.status == PairingStatus::Paired => format_with(
                message(messages, "pairing_state_paired"),
                &[("room", &slot.room)],
            )
            .unwrap_or_default(),
            Some(slot) if slot.awaiting_at(now) => format_with(
                message(messages, "pairing_state_pending"),
                &[("expires", &slot.expires)],
            )
            .unwrap_or_default(),
            Some(slot) if slot.expired_at(now) => format_with(
                message(messages, "pairing_state_expired"),
                &[("expires", &slot.expires)],
            )
            .unwrap_or_default(),
            _ => message(messages, "pairing_state_none").to_string(),
        };
        let kind = message(
            messages,
            if device.kind == Kind::Display {
                "kind_display"
            } else {
                "kind_door"
            },
        )
        .to_string();
        let status = message(
            messages,
            if device.online {
                "status_online"
            } else {
                "status_offline"
            },
        );
        line(
            &mut out,
            "device_row",
            &[
                ("id", &device.id),
                ("kind", &kind),
                ("pairing", &pairing),
                ("status", status),
            ],
        );
    }

    out.push_str(message(messages, "handoffs_heading"));
    out.push('\n');
    if workspace.handoffs.is_empty() {
        line(&mut out, "no_handoffs", &[]);
    }
    for (shift, slot) in &workspace.handoffs {
        match slot.status {
            HandoffStatus::Pending => line(
                &mut out,
                "handoff_row_pending",
                &[
                    ("shift", shift),
                    ("room", &slot.room),
                    ("submitted", &slot.submitted),
                    ("account", &slot.account),
                    ("summary", &slot.summary),
                ],
            ),
            HandoffStatus::Approved | HandoffStatus::Rejected => {
                let (reviewed, actor, reason) = slot.reviewed.as_ref().expect("reviewed slots");
                let key = if slot.status == HandoffStatus::Approved {
                    "handoff_row_approved"
                } else {
                    "handoff_row_rejected"
                };
                line(
                    &mut out,
                    key,
                    &[
                        ("shift", shift),
                        ("room", &slot.room),
                        ("reviewed", reviewed),
                        ("actor", actor),
                        ("reason", reason),
                    ],
                );
            }
        }
    }

    out.push_str(message(messages, "incidents_heading"));
    out.push('\n');
    if workspace.incidents.is_empty() {
        line(&mut out, "no_incidents", &[]);
    }
    for (incident, slot) in &workspace.incidents {
        match slot.status {
            IncidentStatus::Open => line(
                &mut out,
                "incident_row_open",
                &[
                    ("incident", incident),
                    ("room", &slot.room),
                    ("opened", &slot.opened),
                    ("account", &slot.account),
                    ("summary", &slot.summary),
                ],
            ),
            IncidentStatus::Closed => {
                let (closed, actor, reason) = slot.closed.as_ref().expect("closed slots");
                line(
                    &mut out,
                    "incident_row_closed",
                    &[
                        ("incident", incident),
                        ("room", &slot.room),
                        ("closed", closed),
                        ("actor", actor),
                        ("reason", reason),
                    ],
                );
            }
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::devices::{Device, Kind as DeviceKind};

    const NOW: &str = "2026-12-08T00:00:00Z";

    fn event(action: Action, time: &str, fields: Vec<(&'static str, &str)>) -> Event {
        Event {
            scope: "synthetic-workshop".into(),
            time: time.into(),
            actor: "lead".into(),
            action,
            outcome: "success".into(),
            reason: "Synthetic".into(),
            fields: fields
                .into_iter()
                .map(|(key, value)| (key, value.to_string()))
                .collect(),
        }
    }

    fn room(id: &str, time: &str) -> Event {
        event(
            Action::UnitRegistered,
            time,
            vec![("unit", id), ("kind", "room"), ("name", "Room")],
        )
    }

    fn grant(
        account: &str,
        role: &str,
        time: &str,
        room: Option<&str>,
        expires: Option<&str>,
    ) -> Event {
        let mut fields = vec![("account", account), ("org", "north-org"), ("role", role)];
        if let Some(room) = room {
            fields.push(("room", room));
        }
        if let Some(expires) = expires {
            fields.push(("expires", expires));
        }
        event(Action::GrantIssued, time, fields)
    }

    fn seeded() -> Vec<Event> {
        vec![
            room("room-hall", "2026-07-01T09:00:00Z"),
            grant(
                "ada",
                "operator",
                "2026-07-01T10:00:00Z",
                Some("room-hall"),
                None,
            ),
            grant("eve", "pairing", "2026-07-02T10:00:00Z", None, None),
            grant("dave", "physical", "2026-07-03T10:00:00Z", None, None),
        ]
    }

    fn devices() -> Vec<Device> {
        vec![
            Device {
                id: "display-a".into(),
                kind: DeviceKind::Display,
                online: true,
            },
            Device {
                id: "display-b".into(),
                kind: DeviceKind::Display,
                online: false,
            },
            Device {
                id: "door-a".into(),
                kind: DeviceKind::Door,
                online: true,
            },
        ]
    }

    fn paired(device: &str, room: &str, by: &str) -> Vec<Event> {
        vec![
            event(
                Action::PairingRequested,
                "2026-07-04T09:00:00Z",
                vec![
                    ("account", by),
                    ("device", device),
                    ("room", room),
                    ("expires", "2026-07-05T00:00:00Z"),
                ],
            ),
            event(
                Action::PairingCompleted,
                "2026-07-04T10:00:00Z",
                vec![("account", by), ("device", device), ("room", room)],
            ),
        ]
    }

    fn messages() -> mn_core::catalog::Messages {
        let root = mn_core::catalog::project_root().expect("project root");
        crate::messages::load(&root, "en").expect("english catalog")
    }

    #[test]
    fn identifiers_and_text_match_the_family_contract() {
        assert!(is_identifier("ada"));
        assert!(is_identifier("room-hall-1"));
        assert!(!is_identifier("Ada"));
        assert!(!is_identifier("1ada"));
        assert!(!is_identifier(&format!("a{}", "-".repeat(64))));
        assert!(is_text("Ada Partner", 200));
        assert!(!is_text("", 200));
        assert!(!is_text(" padded ", 200));
        assert!(!is_text(&"x".repeat(201), 200));
        assert!(!is_text("control\u{7}char", 200));
        assert!(is_text("café · 日本語", 200));
    }

    #[test]
    fn fold_enforces_the_workspace_state_machine() {
        let workspace = fold(&seeded()).unwrap();
        assert!(workspace.is_room("room-hall"));
        assert!(workspace.grant("ada", "north-org").unwrap().active_at(NOW));

        // A unit cannot be registered twice.
        let mut twice = seeded();
        twice.push(room("room-hall", "2026-07-05T09:00:00Z"));
        assert!(fold(&twice).is_err());

        // An overlapping grant for the same account and organization fails.
        let mut overlap = seeded();
        overlap.push(grant("ada", "pairing", "2026-07-05T09:00:00Z", None, None));
        assert!(fold(&overlap).is_err());
        // A grant for an unregistered room fails.
        let mut nowhere = seeded();
        nowhere.push(grant(
            "gina",
            "operator",
            "2026-07-05T09:00:00Z",
            Some("room-nowhere"),
            None,
        ));
        assert!(fold(&nowhere).is_err());

        // Revocation needs an active grant; afterwards a fresh grant cycles.
        let mut revoked = seeded();
        revoked.push(event(
            Action::GrantRevoked,
            "2026-07-06T09:00:00Z",
            vec![("account", "ada"), ("org", "north-org")],
        ));
        let workspace = fold(&revoked).unwrap();
        assert!(!workspace.grant("ada", "north-org").unwrap().active_at(NOW));
        let mut twice_revoked = revoked.clone();
        twice_revoked.push(event(
            Action::GrantRevoked,
            "2026-07-07T09:00:00Z",
            vec![("account", "ada"), ("org", "north-org")],
        ));
        assert!(fold(&twice_revoked).is_err());
        revoked.push(grant(
            "ada",
            "operator",
            "2026-07-08T09:00:00Z",
            Some("room-hall"),
            None,
        ));
        assert!(fold(&revoked)
            .unwrap()
            .grant("ada", "north-org")
            .unwrap()
            .active_at(NOW));

        // Assignments: conflicting targets fail, release frees the item.
        let mut assigned = seeded();
        assigned.push(event(
            Action::AssignmentRecorded,
            "2026-07-05T09:00:00Z",
            vec![
                ("item", "cart-1"),
                ("kind", "resource"),
                ("target", "room-hall"),
                ("name", "Cart"),
            ],
        ));
        let mut conflict = assigned.clone();
        conflict.push(event(
            Action::AssignmentRecorded,
            "2026-07-05T10:00:00Z",
            vec![
                ("item", "cart-1"),
                ("kind", "staff"),
                ("target", "room-hall"),
                ("name", "Twice"),
            ],
        ));
        assert!(fold(&conflict).is_err());
        let mut stray_release = assigned.clone();
        stray_release.push(event(
            Action::AssignmentReleased,
            "2026-07-05T10:00:00Z",
            vec![("item", "cart-9")],
        ));
        assert!(fold(&stray_release).is_err());
        assigned.push(event(
            Action::AssignmentReleased,
            "2026-07-05T11:00:00Z",
            vec![("item", "cart-1")],
        ));
        assert!(fold(&assigned).unwrap().assignment("cart-1").is_none());

        // Pairings: completion without a request, or after the window, fails.
        let mut orphan = seeded();
        orphan.push(event(
            Action::PairingCompleted,
            "2026-07-04T10:00:00Z",
            vec![
                ("account", "eve"),
                ("device", "display-a"),
                ("room", "room-hall"),
            ],
        ));
        assert!(fold(&orphan).is_err());
        let mut paired_events = seeded();
        paired_events.extend(paired("display-a", "room-hall", "eve"));
        let workspace = fold(&paired_events).unwrap();
        assert_eq!(
            workspace.pairing("display-a").unwrap().status,
            PairingStatus::Paired
        );
        let mut late = paired_events.clone();
        late.push(event(
            Action::PairingRequested,
            "2026-07-06T09:00:00Z",
            vec![
                ("account", "eve"),
                ("device", "display-b"),
                ("room", "room-hall"),
                ("expires", "2026-07-07T00:00:00Z"),
            ],
        ));
        late.push(event(
            Action::PairingCompleted,
            "2026-07-08T10:00:00Z",
            vec![
                ("account", "eve"),
                ("device", "display-b"),
                ("room", "room-hall"),
            ],
        ));
        assert!(fold(&late).is_err());
        // A paired device never re-pairs.
        let mut re_pair = paired_events.clone();
        re_pair.push(event(
            Action::PairingRequested,
            "2026-07-06T09:00:00Z",
            vec![
                ("account", "eve"),
                ("device", "display-a"),
                ("room", "room-hall"),
                ("expires", "2026-07-07T00:00:00Z"),
            ],
        ));
        assert!(fold(&re_pair).is_err());
        // Commands to unpaired or wrongly-paired devices are impossible history.
        let mut stray_command = paired_events.clone();
        stray_command.push(event(
            Action::DisplayCommanded,
            "2026-07-06T09:00:00Z",
            vec![
                ("account", "ada"),
                ("device", "display-b"),
                ("room", "room-hall"),
                ("command", "on"),
            ],
        ));
        assert!(fold(&stray_command).is_err());

        // Handoffs: only a pending handoff is reviewed; rejected restarts.
        let mut handoffs = seeded();
        handoffs.push(event(
            Action::HandoffSubmitted,
            "2026-07-07T17:00:00Z",
            vec![
                ("account", "ada"),
                ("shift", "shift-1"),
                ("room", "room-hall"),
                ("summary", "Synthetic handoff"),
            ],
        ));
        let mut double_submit = handoffs.clone();
        double_submit.push(event(
            Action::HandoffSubmitted,
            "2026-07-07T17:30:00Z",
            vec![
                ("account", "ada"),
                ("shift", "shift-1"),
                ("room", "room-hall"),
                ("summary", "Twice"),
            ],
        ));
        assert!(fold(&double_submit).is_err());
        handoffs.push(event(
            Action::HandoffReviewed,
            "2026-07-07T18:00:00Z",
            vec![("shift", "shift-1"), ("decision", "rejected")],
        ));
        let mut double_review = handoffs.clone();
        double_review.push(event(
            Action::HandoffReviewed,
            "2026-07-07T19:00:00Z",
            vec![("shift", "shift-1"), ("decision", "approved")],
        ));
        assert!(fold(&double_review).is_err());
        handoffs.push(event(
            Action::HandoffSubmitted,
            "2026-07-08T07:00:00Z",
            vec![
                ("account", "ada"),
                ("shift", "shift-1"),
                ("room", "room-hall"),
                ("summary", "Corrected"),
            ],
        ));
        assert_eq!(
            fold(&handoffs).unwrap().handoff("shift-1").unwrap().status,
            HandoffStatus::Pending
        );

        // Incidents: open once, close once, reopen starts a fresh cycle.
        let mut incidents = seeded();
        incidents.push(event(
            Action::IncidentOpened,
            "2026-07-05T09:00:00Z",
            vec![
                ("account", "ada"),
                ("incident", "inc-1"),
                ("room", "room-hall"),
                ("summary", "Synthetic fault"),
            ],
        ));
        let mut twice_open = incidents.clone();
        twice_open.push(event(
            Action::IncidentOpened,
            "2026-07-05T10:00:00Z",
            vec![
                ("account", "ada"),
                ("incident", "inc-1"),
                ("room", "room-hall"),
                ("summary", "Twice"),
            ],
        ));
        assert!(fold(&twice_open).is_err());
        let mut stray_close = incidents.clone();
        stray_close.push(event(
            Action::IncidentClosed,
            "2026-07-05T10:00:00Z",
            vec![("account", "ada"), ("incident", "inc-9")],
        ));
        assert!(fold(&stray_close).is_err());
        incidents.push(event(
            Action::IncidentClosed,
            "2026-07-05T11:00:00Z",
            vec![("account", "ada"), ("incident", "inc-1")],
        ));
        incidents.push(event(
            Action::IncidentOpened,
            "2026-07-06T09:00:00Z",
            vec![
                ("account", "ada"),
                ("incident", "inc-1"),
                ("room", "room-hall"),
                ("summary", "Recurrence"),
            ],
        ));
        assert_eq!(
            fold(&incidents).unwrap().incident("inc-1").unwrap().status,
            IncidentStatus::Open
        );
    }

    fn change(operation: Operation) -> Change<'static> {
        Change {
            operation,
            reason: "Synthetic",
            id: None,
            name: None,
            kind: None,
            target: None,
            partner: None,
            account: None,
            org: None,
            role: None,
            room: None,
            expires: None,
            command: None,
            decision: None,
            summary: None,
        }
    }

    #[test]
    fn plan_enforces_authority_classes_scopes_and_expiry() {
        let messages = messages();
        let mut events = seeded();
        events.extend(paired("display-a", "room-hall", "eve"));
        events.extend(paired("display-b", "room-hall", "eve"));
        events.extend(paired("door-a", "room-hall", "eve"));
        let workspace = fold(&events).unwrap();
        let adapter = devices();

        // Operator grant, room-scoped: in-scope display command plans both
        // paired displays with honest per-device outcomes.
        let mut display = change(Operation::DisplayCommand);
        display.command = Some("on");
        display.room = Some("room-hall");
        display.partner = Some("ada");
        display.org = Some("north-org");
        let display_plan = plan(&messages, &display, &workspace, Some(&adapter), NOW).unwrap();
        assert_eq!(display_plan.additions.len(), 2);
        assert_eq!(display_plan.additions[0].outcome, "success");
        assert_eq!(display_plan.additions[1].outcome, "unavailable");
        assert_eq!(display_plan.done, "partial");

        // The pairing authority never commands displays; the operator
        // authority never pairs or actuates; a room-scoped grant never
        // reaches another room; an unknown organization has no grant.
        let mut pairing_as_operator = display.clone();
        pairing_as_operator.operation = Operation::DisplayCommand;
        pairing_as_operator.partner = Some("eve");
        assert_eq!(
            plan(
                &messages,
                &pairing_as_operator,
                &workspace,
                Some(&adapter),
                NOW
            )
            .unwrap_err(),
            "authority_operator"
        );
        let mut pair_as_operator = change(Operation::PairDevice);
        pair_as_operator.id = Some("display-a");
        pair_as_operator.room = Some("room-hall");
        pair_as_operator.expires = Some("2027-01-01T00:00:00Z");
        pair_as_operator.partner = Some("ada");
        pair_as_operator.org = Some("north-org");
        assert_eq!(
            plan(
                &messages,
                &pair_as_operator,
                &workspace,
                Some(&adapter),
                NOW
            )
            .unwrap_err(),
            "authority_pairing"
        );
        let mut physical_as_operator = change(Operation::PhysicalCommand);
        physical_as_operator.id = Some("door-a");
        physical_as_operator.command = Some("unlock");
        physical_as_operator.partner = Some("ada");
        physical_as_operator.org = Some("north-org");
        assert_eq!(
            plan(
                &messages,
                &physical_as_operator,
                &workspace,
                Some(&adapter),
                NOW
            )
            .unwrap_err(),
            "authority_physical"
        );
        let mut cross_room = display.clone();
        cross_room.room = Some("room-stage");
        // The room-scoped grant is checked first: another room is a
        // cross-scope refusal whether or not the room is registered.
        assert_eq!(
            plan(&messages, &cross_room, &workspace, Some(&adapter), NOW).unwrap_err(),
            "cross_scope"
        );
        let mut foreign = display.clone();
        foreign.org = Some("south-org");
        assert_eq!(
            plan(&messages, &foreign, &workspace, Some(&adapter), NOW).unwrap_err(),
            "no_grant"
        );

        // The approved physical authority plans the door command; a display
        // is not a physical control.
        let mut physical = physical_as_operator;
        physical.partner = Some("dave");
        let physical_plan = plan(&messages, &physical, &workspace, Some(&adapter), NOW).unwrap();
        assert_eq!(physical_plan.additions.len(), 1);
        assert_eq!(physical_plan.additions[0].outcome, "success");
        let mut display_as_physical = physical;
        display_as_physical.id = Some("display-a");
        assert_eq!(
            plan(
                &messages,
                &display_as_physical,
                &workspace,
                Some(&adapter),
                NOW
            )
            .unwrap_err(),
            "device_not_physical"
        );
    }

    #[test]
    fn plan_enforces_expiry_pairing_and_state_rules() {
        let messages = messages();
        let mut events = seeded();
        // An expired grant allows nothing.
        events.push(grant(
            "bob",
            "pairing",
            "2026-07-02T09:00:00Z",
            None,
            Some("2026-07-10T00:00:00Z"),
        ));
        // A pending pairing whose window has passed.
        events.push(event(
            Action::PairingRequested,
            "2026-07-05T13:00:00Z",
            vec![
                ("account", "eve"),
                ("device", "display-b"),
                ("room", "room-hall"),
                ("expires", "2026-07-10T00:00:00Z"),
            ],
        ));
        let workspace = fold(&events).unwrap();
        let adapter = devices();

        let mut pair = change(Operation::PairDevice);
        pair.id = Some("display-a");
        pair.room = Some("room-hall");
        pair.expires = Some("2027-01-01T00:00:00Z");
        pair.partner = Some("bob");
        pair.org = Some("north-org");
        assert_eq!(
            plan(&messages, &pair, &workspace, Some(&adapter), NOW).unwrap_err(),
            "no_grant"
        );
        pair.partner = Some("eve");
        // display-a has no pairing slot yet: the request plans cleanly.
        assert!(plan(&messages, &pair, &workspace, Some(&adapter), NOW).is_ok());
        // A backdated window is refused.
        pair.expires = Some("2026-07-01T00:00:00Z");
        assert_eq!(
            plan(&messages, &pair, &workspace, Some(&adapter), NOW).unwrap_err(),
            "expiry_past"
        );
        // The expired pending slot of display-b can be replaced; completing
        // it is refused.
        pair.id = Some("display-b");
        pair.expires = Some("2027-01-01T00:00:00Z");
        assert!(plan(&messages, &pair, &workspace, Some(&adapter), NOW).is_ok());
        let mut complete = change(Operation::CompletePairing);
        complete.id = Some("display-b");
        complete.partner = Some("eve");
        complete.org = Some("north-org");
        assert_eq!(
            plan(&messages, &complete, &workspace, Some(&adapter), NOW).unwrap_err(),
            "pairing_expired"
        );
        complete.id = Some("door-a");
        assert_eq!(
            plan(&messages, &complete, &workspace, Some(&adapter), NOW).unwrap_err(),
            "unknown_pairing"
        );
        // An unknown device never reaches the ceremony.
        pair.id = Some("ghost");
        assert_eq!(
            plan(&messages, &pair, &workspace, Some(&adapter), NOW).unwrap_err(),
            "unknown_device"
        );
        // Grants: an active grant conflicts, an unknown room is refused.
        let mut issue = change(Operation::IssueGrant);
        issue.account = Some("ada");
        issue.org = Some("north-org");
        issue.role = Some("operator");
        assert_eq!(
            plan(&messages, &issue, &workspace, None, NOW).unwrap_err(),
            "grant_exists"
        );
        issue.account = Some("gina");
        issue.room = Some("room-nowhere");
        assert_eq!(
            plan(&messages, &issue, &workspace, None, NOW).unwrap_err(),
            "unknown_room"
        );
        issue.room = None;
        issue.expires = Some("2026-07-01T00:00:00Z");
        assert_eq!(
            plan(&messages, &issue, &workspace, None, NOW).unwrap_err(),
            "expiry_past"
        );
        // Revoking without an active grant is refused.
        let mut revoke = change(Operation::RevokeGrant);
        revoke.account = Some("bob");
        revoke.org = Some("north-org");
        assert_eq!(
            plan(&messages, &revoke, &workspace, None, NOW).unwrap_err(),
            "unknown_grant"
        );
    }

    #[test]
    fn render_marks_states_against_the_current_clock() {
        let messages = messages();
        let mut events = seeded();
        events.push(grant(
            "bob",
            "pairing",
            "2026-07-02T09:00:00Z",
            None,
            Some("2026-07-10T00:00:00Z"),
        ));
        events.push(event(
            Action::GrantRevoked,
            "2026-07-06T09:00:00Z",
            vec![("account", "dave"), ("org", "north-org")],
        ));
        events.extend(paired("display-a", "room-hall", "eve"));
        events.push(event(
            Action::PairingRequested,
            "2026-07-05T13:00:00Z",
            vec![
                ("account", "eve"),
                ("device", "display-b"),
                ("room", "room-hall"),
                ("expires", "2026-07-10T00:00:00Z"),
            ],
        ));
        let workspace = fold(&events).unwrap();
        let body = render_body(&messages, &workspace, &devices(), NOW);
        assert!(body.contains("ada@north-org: operator, room room-hall (issued"));
        assert!(body
            .contains("bob@north-org: pairing, organization-wide, expired 2026-07-10T00:00:00Z"));
        assert!(body
            .contains("dave@north-org: physical, organization-wide, revoked 2026-07-06T09:00:00Z"));
        assert!(body.contains("display-a: display, paired for room-hall, online"));
        assert!(body.contains("display-b: display, pairing expired 2026-07-10T00:00:00Z, offline"));
        assert!(body.contains("door-a: door, unpaired, online"));
        // Before the expiry moment the same grant renders as active.
        let body = render_body(&messages, &workspace, &devices(), "2026-07-05T00:00:00Z");
        assert!(body.contains(
            "bob@north-org: pairing, organization-wide, valid until 2026-07-10T00:00:00Z"
        ));
        assert!(body.contains("display-b: display, pairing pending until 2026-07-10T00:00:00Z"));
    }
}
