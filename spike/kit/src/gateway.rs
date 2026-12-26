//! The few gateway calls the kit makes, and scratch sessions that are always killed again.
use link::Config;
use serde_json::Value;
use std::time::{Duration, Instant};

pub struct Gateway {
    pub url: String,
    pub token: String,
    agent: ureq::Agent,
}

impl Gateway {
    pub fn new(url: &str, token: &str) -> Self {
        let agent = ureq::Agent::config_builder().timeout_global(Some(Duration::from_secs(90))).max_redirects(0).http_status_as_error(false).build();
        Self { url: url.trim_end_matches('/').to_string(), token: token.to_string(), agent: agent.into() }
    }

    /// Checks the address and token. Returns how the gateway is reached, without naming it.
    pub fn check(&self) -> Result<Value, String> {
        let mut times = vec![];
        let mut cloudflare = false;
        for _ in 0..20 {
            let start = Instant::now();
            let response = self.agent.get(format!("{}/api/sessions", self.url)).header("Authorization", self.bearer()).call().map_err(|e| format!("can't reach the gateway: {e}"))?;
            match response.status().as_u16() {
                200 => {}
                401 | 403 => return Err("the gateway refused the token".into()),
                code => return Err(format!("the gateway answered {code}, not 200. A sign-in page in front of it isn't supported by the kit")),
            }
            cloudflare |= response.headers().contains_key("cf-ray");
            response.into_body().read_to_vec().map_err(|_| "the gateway's answer was cut off")?;
            times.push(start.elapsed().as_secs_f64() * 1e3);
        }
        times.remove(0); // the first one opens the connection
        Ok(serde_json::json!({"https": self.url.starts_with("https"), "cloudflare": cloudflare, "request_ms": link::percentiles(times)}))
    }

    fn bearer(&self) -> String {
        format!("Bearer {}", self.token)
    }

    fn create(&self, name: &str) -> Result<u16, String> {
        let mut response = self
            .agent
            .post(format!("{}/api/sessions", self.url))
            .header("Authorization", self.bearer())
            .header("Origin", &self.url)
            .send_json(serde_json::json!({"name": name}))
            .map_err(|e| format!("can't start a scratch session: {e}"))?;
        let code = response.status().as_u16();
        let entry: Value = response.body_mut().read_json().unwrap_or_default();
        let port = entry["port"].as_u64().filter(|_| code == 200).ok_or(format!("the gateway didn't start a scratch session ({code})"))?;
        u16::try_from(port.saturating_sub(7690)).map_err(|_| "unexpected terminal port".into())
    }

    fn kill(&self, name: &str) -> bool {
        let sent = self.agent.delete(format!("{}/api/sessions/{name}", self.url)).header("Authorization", self.bearer()).header("Origin", &self.url).call();
        sent.is_ok_and(|r| matches!(r.status().as_u16(), 200 | 204 | 404))
    }
}

/// For trying the kit out; numbers from a quick run aren't results.
pub fn quick() -> bool {
    std::env::var_os("KIT_QUICK").is_some()
}

/// Sessions the kit started. Dropping this kills them.
pub struct Scratch<'a> {
    gateway: &'a Gateway,
    names: Vec<String>,
    pub slots: Vec<u16>,
}

impl<'a> Scratch<'a> {
    pub fn start(gateway: &'a Gateway, count: usize) -> Result<Self, String> {
        let mut scratch = Self { gateway, names: vec![], slots: vec![] };
        let stamp = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_millis() % 100_000_000;
        for i in 0..count {
            let slot = scratch.create(&format!("kit-{stamp}-{i}"))?;
            scratch.slots.push(slot);
        }
        Ok(scratch)
    }

    /// A busy gateway sometimes fails to start a session, so this tries three times, each under a name of its own.
    fn create(&mut self, name: &str) -> Result<u16, String> {
        let mut outcome = Err(String::new());
        for attempt in 0..3 {
            if attempt > 0 {
                std::thread::sleep(Duration::from_secs(5));
            }
            let name = if attempt == 0 { name.to_string() } else { format!("{name}-{attempt}") };
            // Recorded first: a create that fails halfway may still have made the session.
            self.names.push(name.clone());
            outcome = self.gateway.create(&name);
            if outcome.is_ok() {
                break;
            }
        }
        outcome
    }

    pub fn config(&self, renderer: &str, mode: &str, steps: Option<Vec<String>>) -> Config {
        let quick = quick();
        Config {
            url: self.gateway.url.clone(),
            token: self.gateway.token.clone(),
            slots: self.slots.clone(),
            renderer: renderer.into(),
            mode: mode.into(),
            steps,
            raw_mb: if quick { 10 } else { 200 },
            idle_seconds: if quick { 5 } else { 30 },
        }
    }
}

impl Scratch<'_> {
    /// Kills the sessions, trying again for a while. An error names those that are still there.
    pub fn end(mut self) -> Result<(), String> {
        self.kill_all();
        if self.names.is_empty() {
            return Ok(());
        }
        Err(format!("couldn't kill {}. Please kill them from the dashboard", std::mem::take(&mut self.names).join(", ")))
    }

    fn kill_all(&mut self) {
        for attempt in 0..3 {
            if attempt > 0 && !self.names.is_empty() {
                std::thread::sleep(Duration::from_secs(5));
            }
            self.names.retain(|name| !self.gateway.kill(name));
        }
    }
}

impl Drop for Scratch<'_> {
    fn drop(&mut self) {
        self.kill_all();
        for name in &self.names {
            eprintln!("  Couldn't kill the scratch session {name}. Please kill it from the dashboard.");
        }
    }
}
