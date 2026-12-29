#[cfg(debug_assertions)]
mod csp_check;

fn main() {
    let builder = tauri::Builder::default();
    #[cfg(debug_assertions)]
    let builder = csp_check::install(builder);
    builder
        .run(tauri::generate_context!())
        .expect("the app failed to start");
}
