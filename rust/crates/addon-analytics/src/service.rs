//! The analytics service: configuration, catalogs and the per-request source
//! reads shared by the parity launcher and the hosted adapter.
//!
//! This is the only place in the crate that touches the filesystem during a
//! request; the view stays pure.

use std::path::Path;

use chrono::{NaiveDate, Utc};
use mn_core::catalog::Messages;
use mn_core::reply::Reply;
use mn_core::time::report_date;

use crate::config;
use crate::export::{self, Source};
use crate::view::{self, Context, Request, SourceKind};

/// Test-only clock seam (sibling of the sanctioned `MN_VALIDATE_ONLY` and
/// `MN_FAULT_INJECT` patterns): the acceptance judge injects a fixed UTC
/// calendar date instead of the host clock, exactly like the Python block's
/// `create_app(config, clock=…)`.
pub const TODAY_VAR: &str = "MN_TODAY_UTC";

pub struct Service {
    config: config::Analytics,
    en: Messages,
    nl: Messages,
    today: Option<NaiveDate>,
}

impl Service {
    /// Validate the configuration and load both catalogs. `None` is the
    /// Python `OSError`/`ValueError` the launcher reports as exit 2.
    pub fn load(config_path: &Path, root: &Path, en: Messages, nl: Messages) -> Option<Self> {
        let today = match std::env::var(TODAY_VAR) {
            Ok(text) => Some(report_date(&text)?),
            Err(_) => None,
        };
        Some(Self {
            config: config::load_analytics(config_path, root)?,
            en,
            nl,
            today,
        })
    }

    pub fn today(&self) -> NaiveDate {
        self.today.unwrap_or_else(|| Utc::now().date_naive())
    }

    /// The merged catalog for one language (`en` or `nl`).
    pub fn messages(&self, lang: &str) -> &Messages {
        if lang == "nl" {
            &self.nl
        } else {
            &self.en
        }
    }

    pub fn respond(&self, request: Request<'_>) -> Reply {
        let context = Context {
            name: &self.config.solution.name,
            readers: &self.config.solution.readers,
            source_label: &self.config.source_label,
            anchor: self.config.anchor,
            period_days: self.config.period_days,
            minimum: self.config.minimum,
            policy: self.config.policy.as_ref(),
            template: &self.config.template,
            en: &self.en,
            nl: &self.nl,
        };
        view::respond(request, context, self.today(), &|kind| self.source(kind))
    }

    fn source(&self, kind: SourceKind) -> Source {
        let config = &self.config.config;
        match kind {
            SourceKind::Operations => export::read_source(config, &self.config.solution.source),
            SourceKind::Audience | SourceKind::Visits => match &self.config.policy {
                Some(policy) => {
                    let index = usize::from(kind == SourceKind::Visits);
                    export::read_source(config, &policy.sources[index])
                }
                // The view asks for aggregates only when a policy exists.
                None => Source::Failed,
            },
        }
    }
}
