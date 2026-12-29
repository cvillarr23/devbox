#[cfg(debug_assertions)]
mod csp_check;
mod gateways;

use std::path::PathBuf;

use gateways::{Gateways, commands};
use tauri::{App, Manager};

fn main() {
    // Tauri keeps only the last `invoke_handler`, so every command of the app is in this one list.
    let builder = tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![
            commands::gateways_watch,
            commands::gateway_probe,
            commands::gateway_add,
            commands::gateway_sign_in,
            commands::gateway_remove,
            #[cfg(debug_assertions)]
            csp_check::csp_check_report,
        ])
        .setup(|app| {
            app.manage(open_gateways(config_dir(app)?));
            Ok(())
        });
    #[cfg(debug_assertions)]
    let builder = csp_check::install(builder);
    builder
        .run(tauri::generate_context!())
        .expect("the app failed to start");
}

/// Connects in the background, so the window doesn't wait for a gateway or the keychain.
fn open_gateways(config: PathBuf) -> Gateways {
    tauri::async_runtime::block_on(async { Gateways::open(config.join("gateways.toml")) })
}

/// The CSP check gets a folder that doesn't exist, so it never opens the user's keychain.
fn config_dir(app: &App) -> tauri::Result<PathBuf> {
    #[cfg(debug_assertions)]
    if csp_check::is_on() {
        let name = format!("devbox-desktop-check-{}", std::process::id());
        return Ok(std::env::temp_dir().join(name));
    }
    app.path().app_config_dir()
}
