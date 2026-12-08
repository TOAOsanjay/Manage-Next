//! Pure circuit breaker for one addon's transport health.
//!
//! Counts transport failures only (connect refused, timeout, reset). Any HTTP
//! response from a live addon — including its honest 503s — is a transport
//! success and passes through untouched. Closed → Open after the threshold;
//! Open → HalfOpen after the cooldown admits a single probe; the probe's
//! outcome closes or re-opens the breaker. The clock is injected (millisecond
//! values), so cargo tests run fixed sequences.

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct BreakerConfig {
    pub failure_threshold: u32,
    pub open_ms: u64,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum State {
    Closed,
    Open,
    HalfOpen,
}

impl State {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Closed => "closed",
            Self::Open => "open",
            Self::HalfOpen => "half-open",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Permit {
    Allow,
    Reject,
}

#[derive(Clone, Debug)]
pub struct Breaker {
    config: BreakerConfig,
    state: State,
    failures: u32,
    open_until: u64,
}

impl Breaker {
    pub fn new(config: BreakerConfig) -> Self {
        Self {
            config,
            state: State::Closed,
            failures: 0,
            open_until: 0,
        }
    }

    /// May a request dial the addon now? Half-open admits exactly one probe.
    pub fn permit(&mut self, now_ms: u64) -> Permit {
        match self.state {
            State::Closed => Permit::Allow,
            State::Open if now_ms >= self.open_until => {
                self.state = State::HalfOpen;
                Permit::Allow
            }
            State::Open | State::HalfOpen => Permit::Reject,
        }
    }

    /// A live HTTP response (any status) means the transport is healthy.
    pub fn record_success(&mut self) {
        self.state = State::Closed;
        self.failures = 0;
    }

    /// A transport failure: connect error, timeout or reset.
    pub fn record_failure(&mut self, now_ms: u64) {
        match self.state {
            State::Closed => {
                self.failures += 1;
                if self.failures >= self.config.failure_threshold {
                    self.state = State::Open;
                    self.open_until = now_ms + self.config.open_ms;
                }
            }
            State::HalfOpen => {
                self.state = State::Open;
                self.open_until = now_ms + self.config.open_ms;
            }
            State::Open => {}
        }
    }

    pub fn state(&self) -> State {
        self.state
    }
}

#[cfg(test)]
mod tests {
    use super::{Breaker, BreakerConfig, Permit, State};

    fn breaker() -> Breaker {
        Breaker::new(BreakerConfig {
            failure_threshold: 3,
            open_ms: 1000,
        })
    }

    #[test]
    fn opens_only_after_the_threshold_of_transport_failures() {
        let mut breaker = breaker();
        for now in [0, 10, 20] {
            assert_eq!(breaker.permit(now), Permit::Allow);
            breaker.record_failure(now);
        }
        assert_eq!(breaker.state(), State::Open);
        assert_eq!(breaker.permit(999), Permit::Reject);
    }

    #[test]
    fn honest_http_responses_reset_the_failure_run() {
        let mut breaker = breaker();
        breaker.record_failure(0);
        breaker.record_failure(10);
        breaker.record_success(); // a live 503 is still a live addon
        breaker.record_failure(20);
        breaker.record_failure(30);
        assert_eq!(breaker.state(), State::Closed);
        assert_eq!(breaker.permit(40), Permit::Allow);
    }

    #[test]
    fn half_open_admits_one_probe_then_closes_or_reopens() {
        let mut breaker = breaker();
        for now in [0, 1, 2] {
            breaker.permit(now);
            breaker.record_failure(now);
        }
        assert_eq!(breaker.permit(1002), Permit::Allow); // the probe
        assert_eq!(breaker.state(), State::HalfOpen);
        assert_eq!(breaker.permit(1003), Permit::Reject); // single flight
        breaker.record_failure(1004);
        assert_eq!(breaker.state(), State::Open);
        assert_eq!(breaker.permit(1500), Permit::Reject);
        assert_eq!(breaker.permit(2004), Permit::Allow);
        breaker.record_success();
        assert_eq!(breaker.state(), State::Closed);
        assert_eq!(breaker.permit(2005), Permit::Allow);
    }

    #[test]
    fn failed_probe_reopens_for_a_full_cooldown() {
        let mut breaker = breaker();
        for now in [0, 1, 2] {
            breaker.permit(now);
            breaker.record_failure(now);
        }
        breaker.permit(1002);
        breaker.record_failure(1002);
        assert_eq!(breaker.permit(2001), Permit::Reject);
        assert_eq!(breaker.permit(2002), Permit::Allow);
    }
}
