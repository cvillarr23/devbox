//! Lets WebKit draw as often as the display does. By default it draws at about 60 frames a second, and at half
//! of that when macOS saves power, which makes typing slow. There is no public API for this, so it asks for
//! every private call first: without one of them the app only draws more slowly.

use objc2::rc::Retained;
use objc2::runtime::{AnyClass, AnyObject};
use objc2::{msg_send, sel};
use objc2_foundation::{NSArray, NSString};
use tauri::WebviewWindow;

const FEATURE: &str = "PreferPageRenderingUpdatesNear60FPSEnabled";

/// Logs whether WebKit had the switch, to notice a macOS update that takes it away.
pub fn draw_at_full_rate(window: &WebviewWindow) -> tauri::Result<()> {
    window.with_webview(|webview| {
        // Safety: Tauri gives its live WKWebView, on the main thread.
        let switched = unsafe { uncap(webview.inner().cast()) };
        let outcome = if switched { "off" } else { "not found" };
        eprintln!("WebKit's limit of 60 frames a second: {outcome}");
    })
}

/// Whether WebKit had the switch.
///
/// # Safety
/// `webview` is a live WKWebView, and this is the main thread.
unsafe fn uncap(webview: *mut AnyObject) -> bool {
    let preferences: Retained<AnyObject> = unsafe {
        let configuration: Retained<AnyObject> = msg_send![webview, configuration];
        msg_send![&*configuration, preferences]
    };
    // Safety: these are the preferences of a WKWebView.
    let Some(feature) = (unsafe { find_feature(&preferences) }) else {
        return false;
    };
    // Safety: `find_feature` asked for this method, and gave one of its features.
    let () = unsafe { msg_send![&*preferences, _setEnabled: false, forFeature: &*feature] };
    true
}

/// Asks before each private call, because an unknown one ends the program.
///
/// # Safety
/// `preferences` is a WKPreferences, and this is the main thread.
unsafe fn find_feature(preferences: &AnyObject) -> Option<Retained<AnyObject>> {
    let class = AnyClass::get(c"WKPreferences")?;
    let (lists, sets): (bool, bool) = unsafe {
        (
            msg_send![class, respondsToSelector: sel!(_features)],
            msg_send![preferences, respondsToSelector: sel!(_setEnabled:forFeature:)],
        )
    };
    if !lists || !sets {
        return None;
    }
    let features: Retained<NSArray<AnyObject>> = unsafe { msg_send![class, _features] };
    features
        .iter()
        .find(|feature| unsafe { is_the_limit(feature) })
}

/// # Safety
/// `feature` is one that WebKit listed.
unsafe fn is_the_limit(feature: &AnyObject) -> bool {
    let has_key: bool = unsafe { msg_send![feature, respondsToSelector: sel!(key)] };
    if !has_key {
        return false;
    }
    let key: Retained<NSString> = unsafe { msg_send![feature, key] };
    key.to_string() == FEATURE
}
