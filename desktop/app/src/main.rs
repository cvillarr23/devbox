mod attention;
mod browser;
mod clipboard;
mod control;
#[cfg(debug_assertions)]
mod csp_check;
mod frame_time;
mod gateways;
mod keymap;
mod layout;
mod links;
mod menu_bar;
mod settings;
mod terminal;
#[cfg(target_os = "macos")]
mod webkit;
mod widgets_panel;

use std::path::PathBuf;
use std::process::ExitCode;

use gateways::{Gateways, commands};
use keymap::Keymap;
use layout::Layout;
use settings::Settings;
use tauri::webview::PageLoadEvent;
use tauri::{App, Manager};
use terminal::{Terminals, commands as terminals};

#[cfg(target_os = "macos")]
const SETTINGS_MENU_ID: &str = "settings";
#[cfg(target_os = "macos")]
const SETTINGS_EVENT: &str = "settings-open";

fn main() -> ExitCode {
    // Before anything of the window, so that a command also works without a display.
    if let Some(code) = devbox_desktop_cli::run(std::env::args_os()) {
        return code;
    }
    // Tauri keeps only the last `invoke_handler`, so every command of the app is in this one list.
    // The single-instance plugin has to be the first one.
    let builder = menu_bar::one_instance(tauri::Builder::default())
        .plugin(tauri_plugin_clipboard_manager::init())
        .invoke_handler(tauri::generate_handler![
            commands::gateways_watch,
            commands::sessions_watch,
            commands::session_ack,
            commands::session_reconnect,
            commands::session_end,
            commands::session_attention,
            commands::prompt_answer,
            commands::agent_input,
            commands::messages_read,
            commands::message_send,
            commands::session_needs,
            commands::session_list,
            commands::session_create,
            commands::session_spawn,
            commands::gateway_environments,
            commands::gateway_providers,
            commands::provider_models,
            commands::provider_spend,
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
            browser::commands::browser_open,
            browser::commands::browser_send,
            browser::commands::browser_close,
            browser::commands::browser_start,
            browser::commands::browser_stop,
            browser::commands::port_open,
            settings::terminal_settings,
            settings::terminal_settings_save,
            settings::startup_settings,
            settings::startup_settings_save,
            settings::prompt_settings,
            settings::prompt_settings_save,
            keymap::keymap_read,
            layout::layout,
            layout::layout_save,
            attention::attention_focus,
            attention::notification_settings,
            attention::notification_settings_save,
            attention::notification_permission,
            control::page::control_watch,
            control::page::control_reply,
            widgets_panel::panel_open,
            widgets_panel::panel_request,
            widgets_panel::panel_settings,
            widgets_panel::panel_settings_save,
            links::links_shown,
            links::link_open,
            links::link_settings,
            links::link_settings_save,
            clipboard::clipboard_read,
            clipboard::clipboard_write,
            frame_time::frame_time,
            menu_bar::app_quit,
            #[cfg(debug_assertions)]
            csp_check::csp_check_report,
        ])
        .manage(Terminals::default())
        .manage(browser::Screens::default())
        .manage(control::page::Page::default())
        .manage(widgets_panel::Panels::default())
        // `csp_check` has a hook of its own, which replaces this one: its page opens no terminal.
        .on_page_load(|webview, payload| {
            if payload.event() == PageLoadEvent::Started {
                webview.state::<Terminals>().close_all();
                webview.state::<browser::Screens>().close_all();
                webview.state::<widgets_panel::Panels>().close_all();
            }
        })
        .on_menu_event(on_menu_event)
        .on_window_event(menu_bar::on_window_event)
        .setup(|app| {
            let config = config_dir(app)?;
            app.manage(Settings::new(config.join("settings.toml")));
            app.manage(Keymap::new(config.join("keymap.toml")));
            app.manage(Layout::new(config.join("layout.json")));
            app.manage(open_gateways(config));
            start_attention(app);
            start_control(app);
            #[cfg(target_os = "macos")]
            install_menu(app)?;
            #[cfg(target_os = "macos")]
            if let Some(window) = app.get_webview_window("main") {
                webkit::draw_at_full_rate(&window)?;
            }
            Ok(())
        });
    #[cfg(debug_assertions)]
    let builder = csp_check::install(builder);
    builder
        .build(tauri::generate_context!())
        .expect("the app failed to start")
        .run(on_run_event);
    ExitCode::SUCCESS
}

/// A click on the Dock icon brings a closed window back.
fn on_run_event(app: &tauri::AppHandle, event: tauri::RunEvent) {
    #[cfg(target_os = "macos")]
    if let tauri::RunEvent::Reopen { .. } = event {
        menu_bar::show_window(app);
    }
    #[cfg(not(target_os = "macos"))]
    let _ = (app, event);
}

/// The macOS app menu's Settings… item tells the page to open the Settings page.
#[cfg(target_os = "macos")]
fn on_menu_event(app: &tauri::AppHandle, event: tauri::menu::MenuEvent) {
    use tauri::Emitter;

    if event.id() == SETTINGS_MENU_ID {
        let _ = app.emit(SETTINGS_EVENT, ());
    }
}

#[cfg(not(target_os = "macos"))]
fn on_menu_event(_: &tauri::AppHandle, _: tauri::menu::MenuEvent) {}

#[cfg(target_os = "macos")]
fn install_menu(app: &App) -> tauri::Result<()> {
    use tauri::menu::{Menu, MenuItem, MenuItemKind, PredefinedMenuItem};

    let menu = Menu::default(app.handle())?;
    let Some(MenuItemKind::Submenu(app_menu)) = menu.items()?.into_iter().next() else {
        return Ok(());
    };
    let settings = MenuItem::with_id(app, SETTINGS_MENU_ID, "Settings…", true, Some("Cmd+,"))?;
    let separator = PredefinedMenuItem::separator(app)?;
    // In the application menu, after About and its separator and before Services.
    app_menu.insert(&settings, 2)?;
    app_menu.insert(&separator, 3)?;
    let _ = app.set_menu(menu)?;
    Ok(())
}

/// Connects in the background, so the window doesn't wait for a gateway or the keychain.
fn open_gateways(config: PathBuf) -> Gateways {
    tauri::async_runtime::block_on(async { Gateways::open(config.join("gateways.toml")) })
}

/// The CSP check notifies nobody and opens no link: it must not ask the user for a permission.
fn start_attention(app: &App) {
    #[cfg(debug_assertions)]
    if csp_check::is_on() {
        return;
    }
    attention::start(app.handle());
    links::start(app.handle());
    menu_bar::start(app.handle());
}

/// The CSP check leaves the socket to the user's own app.
fn start_control(app: &App) {
    #[cfg(debug_assertions)]
    if csp_check::is_on() {
        return;
    }
    control::start(app.handle());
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
