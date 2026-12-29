//! How often the web view draws. It decides how soon a typed key shows.

/// The page measures it once, when it starts.
#[tauri::command]
pub fn frame_time(milliseconds: f64) {
    eprintln!("Time between frames: {milliseconds:.1} ms (median)");
}
