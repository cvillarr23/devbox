mod clipboard;
#[cfg(debug_assertions)]
mod csp_check;
mod frame_time;
mod gateways;
mod layout;
mod settings;
mod terminal;
#[cfg(target_os = "macos")]
mod webkit;

use std::path::PathBuf;

use gateways::{Gateways, commands};
use layout::Layout;
use settings::Settings;
use tauri::webview::PageLoadEvent;
use tauri::{App, Manager};
use terminal::{Terminals, commands as terminals};

fn main() {
    // Tauri keeps only the last `invoke_handler`, so every command of the app is in this one list.
    let builder = tauri::Builder::default()
        .plugin(tauri_plugin_clipboard_manager::init())
        .invoke_handler(tauri::generate_handler![
            commands::gateways_watch,
            commands::sessions_watch,
            commands::session_ack,
            commands::session_reconnect,
            commands::session_end,
            commands::session_attention,
            commands::session_needs,
            commands::session_list,
            commands::gateway_probe,
            commands::gateway_add,
            commands::gateway_sign_in,
            commands::gateway_remove,
            terminals::terminal_open,
            terminals::terminal_input,
            terminals::terminal_resize,
            terminals::terminal_pause,
            terminals::terminal_show,
            terminals::terminal_reconnect,
            terminals::terminal_close,
            terminals::typing_take,
            terminals::typing_release,
            settings::terminal_settings,
            settings::terminal_settings_save,
            layout::layout,
            layout::layout_save,
            clipboard::clipboard_read,
            clipboard::clipboard_write,
            frame_time::frame_time,
            #[cfg(debug_assertions)]
            csp_check::csp_check_report,
        ])
        .manage(Terminals::default())
        // `csp_check` has a hook of its own, which replaces this one: its page opens no terminal.
        .on_page_load(|webview, payload| {
            if payload.event() == PageLoadEvent::Started {
                webview.state::<Terminals>().close_all();
            }
        })
        .setup(|app| {
            let config = config_dir(app)?;
            app.manage(Settings::new(config.join("settings.toml")));
            app.manage(Layout::new(config.join("layout.json")));
            app.manage(open_gateways(config));
            #[cfg(target_os = "macos")]
            if let Some(window) = app.get_webview_window("main") {
                webkit::draw_at_full_rate(&window)?;
            }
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
