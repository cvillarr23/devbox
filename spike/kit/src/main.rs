//! Runs every candidate against a real gateway and writes results.json.
mod gateway;
mod probe;
mod sample;
#[cfg_attr(not(target_os = "macos"), allow(dead_code))]
mod update;

use gateway::{Gateway, Scratch};
use sample::Sampler;
use serde_json::{json, Map, Value};
use std::io::{BufRead, BufReader, IsTerminal, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc;
use std::time::{Duration, Instant};

const SESSIONS: usize = 8;
const BACKGROUND: usize = 20;
const HOST_LIMIT: Duration = Duration::from_secs(600);
static STOP: AtomicBool = AtomicBool::new(false);
static LEFT_BEHIND: AtomicBool = AtomicBool::new(false);

struct Candidate {
    name: &'static str,
    program: PathBuf,
    args: &'static [&'static str],
    renderer: &'static str,
    mode: &'static str,
}

fn main() {
    stop_on_signal();
    if let Err(message) = run() {
        eprintln!("\nStopped: {message}");
        std::process::exit(1);
    }
}

fn run() -> Result<(), String> {
    let home = std::env::current_exe().ok().and_then(|p| p.parent().map(Path::to_path_buf)).ok_or("can't find the kit's folder")?;
    // Names of candidates to run (none means all), and --no-checks to leave out the checks by hand.
    let (flags, only): (Vec<String>, Vec<String>) = std::env::args().skip(1).partition(|a| a.starts_with("--"));
    let by_hand = !flags.iter().any(|f| f == "--no-checks") && std::io::stdin().is_terminal();
    let (url, token) = ask()?;
    let gateway = Gateway::new(&url, &token);
    let mut results = json!({"machine": machine(), "gateway": gateway.check()?, "candidates": {}, "background": {}, "checklist": {}});
    println!("\nThe gateway answers. This takes about 25 minutes. Leave the test windows uncovered and don't type.");
    println!("The kit starts up to {} scratch sessions named kit-... at a time and kills them afterwards.\n", BACKGROUND + 1);
    let wanted = |c: &Candidate| (only.is_empty() || only.iter().any(|o| o == c.name)) && !STOP.load(Ordering::Relaxed);
    let candidates = candidates(&home);
    for candidate in candidates.iter().filter(|c| wanted(c)) {
        println!("{}", candidate.name);
        // Measured again next to each candidate, so a gateway that got busier isn't taken for a slower candidate.
        let network = measured(probe_step(&gateway));
        results["candidates"][candidate.name] = measured(run_candidate(&gateway, candidate, SESSIONS, None));
        results["candidates"][candidate.name]["network_only"] = network;
        save(&home, &results, &gateway)?;
    }
    for candidate in candidates.iter().filter(|c| wanted(c) && BACKGROUND_CANDIDATES.contains(&c.name)) {
        println!("{} with background sessions", candidate.name);
        results["background"][candidate.name] = measured(run_candidate(&gateway, candidate, background_sessions() + 1, Some(vec!["background".into()])));
        save(&home, &results, &gateway)?;
    }
    let mac = cfg!(target_os = "macos") && only.is_empty() && !STOP.load(Ordering::Relaxed);
    if mac {
        println!("keychain after an update");
        results["update"] = json!({"keychain": update::keychain(&home)});
        println!("  {}", results["update"]);
    }
    if by_hand && !STOP.load(Ordering::Relaxed) {
        results["checklist"] = checklist(&gateway, &candidates)?;
        if mac {
            results["update"]["notifications"] = measured(update::notifications(&home, answer));
        }
    }
    results["sessions_left_behind"] = LEFT_BEHIND.load(Ordering::Relaxed).into();
    let path = save(&home, &results, &gateway)?;
    println!("\nDone. Results: {}", path.display());
    Ok(())
}

/// Address and token, from hidden prompts, or two lines on stdin when it isn't a terminal.
fn ask() -> Result<(String, String), String> {
    let mut url = String::new();
    print!("Gateway address (https://...): ");
    let _ = std::io::stdout().flush();
    std::io::stdin().lock().read_line(&mut url).map_err(|e| e.to_string())?;
    let token = if std::io::stdin().is_terminal() {
        rpassword::prompt_password("Access token (hidden, kept in memory only): ").map_err(|e| e.to_string())?
    } else {
        let mut line = String::new();
        std::io::stdin().lock().read_line(&mut line).map_err(|e| e.to_string())?;
        line
    };
    let (url, token) = (url.trim().trim_end_matches('/').to_string(), token.trim().to_string());
    if !url.starts_with("http") || token.is_empty() {
        return Err("an address starting with http and a token are needed".into());
    }
    Ok((url, token))
}

fn machine() -> Value {
    let mut system = sysinfo::System::new().expect("system information");
    system.refresh_cpu_all();
    system.refresh_memory();
    json!({
        "os": sysinfo::System::long_os_version().ok(),
        "arch": std::env::consts::ARCH,
        "cpu": system.cpus().first().map(|c| c.brand().trim().to_string()),
        "cores": system.cpus().len(),
        "memory_gb": system.total_memory() / 1_000_000_000,
        "display_server": std::env::var("XDG_SESSION_TYPE").ok(),
    })
}

fn candidates(home: &Path) -> Vec<Candidate> {
    let mac = cfg!(target_os = "macos");
    let electron = home.join(if mac { "electron/Electron.app/Contents/MacOS/Electron" } else { "electron/electron" });
    // Chromium's sandbox needs a root-owned helper on some Linux systems, which an unpacked kit can't have.
    let flags: &[&str] = if mac { &[] } else { &["--no-sandbox"] };
    let make = |name, program: &PathBuf, args, renderer, mode| Candidate { name, program: program.clone(), args, renderer, mode };
    let (tauri, native) = (home.join("tauri-xterm"), home.join("native"));
    let all = vec![
        make("dashboard-chromium", &electron, flags, "webgl", "dashboard"),
        make("tauri-webgl", &tauri, &[], "webgl", "page"),
        make("tauri-dom", &tauri, &[], "dom", "page"),
        make("native", &native, &[], "native", "page"),
        make("electron-webgl", &electron, flags, "webgl", "page"),
    ];
    all.into_iter().filter(|c| c.program.exists()).collect()
}

fn measured(result: Result<Value, String>) -> Value {
    result.unwrap_or_else(|error| {
        eprintln!("  not measured: {error}");
        json!({"error": error})
    })
}

fn probe_step(gateway: &Gateway) -> Result<Value, String> {
    let scratch = Scratch::start(gateway, 1)?;
    let result = probe::run(&scratch.config("none", "probe", None))?;
    println!("  network only: {result}");
    Ok(result)
}

const BACKGROUND_CANDIDATES: &[&str] = &["tauri-webgl", "electron-webgl"];

fn background_sessions() -> usize {
    if gateway::quick() { 6 } else { BACKGROUND }
}

fn run_candidate(gateway: &Gateway, candidate: &Candidate, sessions: usize, steps: Option<Vec<String>>) -> Result<Value, String> {
    // For trying single steps out, such as KIT_STEPS=echo,flood.
    let steps = steps.or_else(|| Some(std::env::var("KIT_STEPS").ok()?.split(',').map(String::from).collect()));
    let scratch = Scratch::start(gateway, sessions)?;
    let mut sampler = Sampler::new();
    let mut host = start_host(candidate, &scratch.config(candidate.renderer, candidate.mode, steps))?;
    let result = follow_host(&mut host, &mut sampler);
    let _ = host.kill();
    let _ = host.wait();
    // A session that can't be ended may be stuck and hold up others on that gateway, so nothing more is started.
    if let Err(error) = scratch.end() {
        eprintln!("  {error}. The kit stops here.");
        LEFT_BEHIND.store(true, Ordering::Relaxed);
        STOP.store(true, Ordering::Relaxed);
    }
    result
}

fn start_host(candidate: &Candidate, config: &link::Config) -> Result<Child, String> {
    let mut host = Command::new(&candidate.program)
        .args(candidate.args)
        .args(std::env::var("KIT_HOST_ARGS").iter().flat_map(|a| a.split_whitespace()))
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(if std::env::var_os("KIT_DEBUG").is_some() { Stdio::inherit() } else { Stdio::null() })
        .spawn()
        .map_err(|e| format!("can't start: {e}"))?;
    let line = serde_json::to_string(config).map_err(|e| e.to_string())? + "\n";
    host.stdin.take().unwrap().write_all(line.as_bytes()).map_err(|e| format!("can't configure: {e}"))?;
    Ok(host)
}

/// Collects a host's results until it says it's done, exits, or runs out of time.
fn follow_host(host: &mut Child, sampler: &mut Sampler) -> Result<Value, String> {
    let lines = stdout_lines(host);
    let mut results = Map::new();
    let start = Instant::now();
    loop {
        if STOP.load(Ordering::Relaxed) {
            return Err("interrupted".into());
        }
        if start.elapsed() > HOST_LIMIT {
            results.insert("error".into(), "ran out of time".into());
            return Ok(results.into());
        }
        let message = match lines.recv_timeout(Duration::from_millis(500)) {
            Ok(message) => message,
            Err(mpsc::RecvTimeoutError::Timeout) => continue,
            Err(_) if results.is_empty() => return Err("the window closed before it reported anything".into()),
            Err(_) => {
                results.insert("error".into(), "the window closed early".into());
                return Ok(results.into());
            }
        };
        if let Some(seconds) = message["seconds"].as_u64().filter(|_| message["mark"] == "idle") {
            let load = sample_idle(sampler, host.id(), seconds);
            let name = message["name"].as_str().unwrap_or("idle_load");
            println!("  {name}: {load}");
            results.insert(name.into(), load);
        }
        for (name, value) in message["result"].as_object().into_iter().flatten() {
            println!("  {name}: {value}");
            results.insert(name.clone(), value.clone());
        }
        if let Some(error) = message["error"].as_str() {
            results.insert("error".into(), error.into());
        }
        if message["done"] == true {
            return Ok(results.into());
        }
    }
}

fn stdout_lines(host: &mut Child) -> mpsc::Receiver<Value> {
    let (tx, rx) = mpsc::channel();
    let out = BufReader::new(host.stdout.take().unwrap());
    std::thread::spawn(move || {
        for message in out.lines().map_while(Result::ok).filter_map(|l| serde_json::from_str(&l).ok()) {
            if tx.send(message).is_err() {
                break;
            }
        }
    });
    rx
}

fn sample_idle(sampler: &mut Sampler, host: u32, seconds: u64) -> Value {
    let (start, before) = (Instant::now(), sampler.take(host));
    std::thread::sleep(Duration::from_secs(seconds));
    let after = sampler.take(host);
    let percent = after.cpu_ms.saturating_sub(before.cpu_ms) as f64 / start.elapsed().as_secs_f64() / 10.0;
    json!({"cpu_percent_of_one_core": (percent * 100.0).round() / 100.0, "memory_mb": after.bytes / 1_000_000, "processes": after.processes})
}

/// The checks only a person can make, in the Tauri window.
fn checklist(gateway: &Gateway, candidates: &[Candidate]) -> Result<Value, String> {
    let Some(tauri) = candidates.iter().find(|c| c.name == "tauri-webgl") else { return Ok(json!({})) };
    println!("\nLast part: checks by hand. A terminal window opens; try each item there, then answer here.");
    let scratch = Scratch::start(gateway, 1)?;
    let mut host = start_host(tauri, &scratch.config("webgl", "page", Some(vec!["manual".into()])))?;
    let mut answers = Map::new();
    for (key, question) in QUESTIONS {
        answers.insert((*key).into(), answer(question)?.into());
    }
    let _ = host.kill();
    let _ = host.wait();
    Ok(answers.into())
}

const QUESTIONS: &[(&str, &str)] = &[
    ("japanese_input", "Type Japanese with your input method. Does the text appear at the cursor while you compose, and once when you commit it?"),
    ("copy", "Hold Shift, drag over some text and copy it (Cmd+C, or Ctrl+Shift+C on Linux). Does it paste correctly in another app?"),
    ("paste", "Copy two lines in another app and paste them (Cmd+V, or Ctrl+Shift+V on Linux). Do both lines arrive unchanged?"),
    ("option_as_meta", "Type a few words, then press Option+B (Alt+B on Linux). Does the cursor jump back one word?"),
    ("glyphs", "Look at the sample lines at the top. Are the box corners joined, the emoji whole and the Japanese aligned?"),
    ("feel", "Type normally for a while. Does it feel as quick as your usual terminal?"),
];

fn answer(question: &str) -> Result<String, String> {
    print!("\n{question}\n  y, n, or a short note (Enter to skip): ");
    let _ = std::io::stdout().flush();
    let mut line = String::new();
    std::io::stdin().lock().read_line(&mut line).map_err(|e| e.to_string())?;
    Ok(match line.trim() {
        "" => "not measured".into(),
        text => text.into(),
    })
}

/// Writes results.json, after removing the gateway's address and token should they ever turn up in it.
fn save(home: &Path, results: &Value, gateway: &Gateway) -> Result<PathBuf, String> {
    let mut text = serde_json::to_string_pretty(results).map_err(|e| e.to_string())?;
    let host = gateway.url.split("://").nth(1).unwrap_or_default();
    let name = host.split(':').next().unwrap_or_default();
    for secret in [gateway.token.as_str(), gateway.url.as_str(), host, name] {
        if !secret.is_empty() {
            text = text.replace(secret, "[removed]");
        }
    }
    let path = home.join("results.json");
    std::fs::write(&path, text + "\n").map_err(|e| format!("can't write the results: {e}"))?;
    Ok(path)
}

/// Ctrl+C, a closed terminal or a terminate ends the current step and still kills the scratch sessions.
fn stop_on_signal() {
    extern "C" fn stop(_: i32) {
        STOP.store(true, Ordering::Relaxed);
    }
    for signal in [libc::SIGINT, libc::SIGHUP, libc::SIGTERM] {
        unsafe { libc::signal(signal, stop as extern "C" fn(i32) as libc::sighandler_t) };
    }
}
