//! When to try a lost connection again.

use std::hash::{BuildHasher, RandomState};
use std::time::Duration;

/// A connection that held this long was a good one: the next failure starts counting at 1 again.
const HELD: Duration = Duration::from_secs(30);
const LONGEST: Duration = Duration::from_secs(30);

/// Counts the failed attempts in a row. The streams of this crate use it, and so can a caller for its
/// terminals.
#[derive(Debug, Default)]
pub struct Backoff {
    attempt: u32,
}

impl Backoff {
    /// Counts one more failure, after a connection that held for `held`, and gives its number from 1.
    pub fn failed(&mut self, held: Duration) -> u32 {
        if held >= HELD {
            self.attempt = 0;
        }
        self.attempt += 1;
        self.attempt
    }

    /// 1, 2, 4 … 30 seconds, less up to a quarter, so that the clients of a gateway that restarts don't all
    /// come back at the same moment.
    pub fn delay(&self) -> Duration {
        let doublings = self.attempt.saturating_sub(1).min(5);
        let full = Duration::from_secs(1 << doublings).min(LONGEST);
        full - (full / 4).mul_f64(random_fraction())
    }
}

/// 64 random bits. The standard library seeds its hash maps at random, which is good enough to spread load
/// and to tell windows apart.
pub(crate) fn random_bits() -> u64 {
    RandomState::new().hash_one(0)
}

fn random_fraction() -> f64 {
    f64::from((random_bits() >> 32) as u32) / f64::from(u32::MAX)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn waits_double_up_to_thirty_seconds() {
        let mut backoff = Backoff::default();
        for full in [1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0] {
            backoff.failed(Duration::ZERO);
            let delay = backoff.delay().as_secs_f64();
            assert!((full * 0.75..=full).contains(&delay), "{delay} of {full}");
        }
    }

    #[test]
    fn a_connection_that_held_starts_the_count_again() {
        let mut backoff = Backoff::default();
        assert_eq!(backoff.failed(Duration::ZERO), 1);
        assert_eq!(backoff.failed(HELD - Duration::from_secs(1)), 2);
        assert_eq!(backoff.failed(HELD), 1);
    }
}
