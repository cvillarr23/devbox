//! CPU time and memory of a host and its helper processes.
use std::collections::HashSet;
use sysinfo::{Pid, ProcessRefreshKind, ProcessesToUpdate, System};

pub struct Sampler {
    system: System,
    before: HashSet<Pid>,
}

pub struct Sample {
    pub cpu_ms: u64,
    pub bytes: u64,
    pub processes: usize,
}

impl Sampler {
    /// Take this before the host starts: WebKit's helpers aren't its children on macOS, so they're found as new processes.
    pub fn new() -> Self {
        let mut sampler = Self { system: System::new().expect("system information"), before: HashSet::new() };
        sampler.refresh();
        sampler.before = sampler.system.processes().keys().copied().collect();
        sampler
    }

    pub fn take(&mut self, host: u32) -> Sample {
        self.refresh();
        let pids: Vec<Pid> = self.system.processes().keys().copied().filter(|pid| self.belongs(*pid, Pid::from_u32(host))).collect();
        Sample {
            cpu_ms: pids.iter().map(|pid| self.system.processes()[pid].accumulated_cpu_time()).sum(),
            bytes: pids.iter().map(|pid| memory(*pid).unwrap_or(self.system.processes()[pid].memory())).sum(),
            processes: pids.len(),
        }
    }

    fn refresh(&mut self) {
        let what = ProcessRefreshKind::nothing().with_cpu().with_memory().without_tasks();
        self.system.refresh_processes_specifics(ProcessesToUpdate::All, true, what);
    }

    fn belongs(&self, pid: Pid, host: Pid) -> bool {
        self.is_new_webkit_helper(pid) || self.descends_from(pid, host)
    }

    fn descends_from(&self, mut pid: Pid, host: Pid) -> bool {
        for _ in 0..32 {
            if pid == host {
                return true;
            }
            match self.system.process(pid).and_then(|p| p.parent()) {
                Some(parent) => pid = parent,
                None => return false,
            }
        }
        false
    }

    fn is_new_webkit_helper(&self, pid: Pid) -> bool {
        let name = self.system.processes()[&pid].name().to_string_lossy().into_owned();
        cfg!(target_os = "macos") && !self.before.contains(&pid) && name.starts_with("com.apple.WebKit")
    }
}

/// Memory with shared pages counted once over the processes that share them.
#[cfg(target_os = "linux")]
fn memory(pid: Pid) -> Option<u64> {
    let rollup = std::fs::read_to_string(format!("/proc/{pid}/smaps_rollup")).ok()?;
    let pss = rollup.lines().find(|l| l.starts_with("Pss:"))?;
    Some(pss.split_whitespace().nth(1)?.parse::<u64>().ok()? * 1024)
}

/// The figure Activity Monitor shows.
#[cfg(target_os = "macos")]
fn memory(pid: Pid) -> Option<u64> {
    let mut info: libc::rusage_info_v2 = unsafe { std::mem::zeroed() };
    let done = unsafe { libc::proc_pid_rusage(pid.as_u32() as i32, libc::RUSAGE_INFO_V2, (&mut info as *mut libc::rusage_info_v2).cast()) };
    (done == 0).then_some(info.ri_phys_footprint)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::process::Command;
    use std::time::Duration;

    #[test]
    fn a_busy_grandchild_counts_as_its_hosts_load() {
        let mut sampler = Sampler::new();
        let mut host = Command::new("sh").args(["-c", "sh -c 'while :; do :; done' & wait"]).spawn().unwrap();
        std::thread::sleep(Duration::from_millis(300));
        let before = sampler.take(host.id());
        std::thread::sleep(Duration::from_secs(1));
        let after = sampler.take(host.id());
        let _ = Command::new("pkill").args(["-P", &host.id().to_string()]).status();
        let _ = host.kill();
        let _ = host.wait();
        let busy = after.cpu_ms - before.cpu_ms;
        assert!((600..1400).contains(&busy), "{busy} ms of CPU in one second");
        assert!(after.bytes > 0 && after.processes == 2, "{} bytes, {} processes", after.bytes, after.processes);
    }
}
