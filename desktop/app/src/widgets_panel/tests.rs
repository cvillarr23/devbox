use super::*;

fn key(uid: &str) -> Key {
    Key {
        gateway: "g1".to_owned(),
        uid: uid.to_owned(),
    }
}

#[test]
fn only_the_latest_panels_stay_open() {
    let panels = Panels::default();
    let first = panels.add(key("u0"));
    for n in 1..=KEPT {
        panels.add(key(&format!("u{n}")));
    }
    assert!(panels.session(first).is_err());
    assert_eq!(panels.session(first + 1), Ok(key("u1")));
}

#[test]
fn a_page_that_loads_again_has_no_panel() {
    let panels = Panels::default();
    let panel = panels.add(key("u1"));
    panels.close_all();
    assert!(panels.session(panel).is_err());
    assert_ne!(panels.add(key("u1")), panel);
}
