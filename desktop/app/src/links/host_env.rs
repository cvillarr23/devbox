//! The environment for a program of the system that the app starts from inside an AppImage. The AppImage's start
//! script points library paths, Python and GTK into the image, and a browser that inherits those can crash.

use std::env;
use std::ffi::{OsStr, OsString};
use std::path::{Path, PathBuf};

/// Names the folder of the image. The start script sets it.
pub const IMAGE: &str = "APPDIR";
/// Set for the app alone, with values that name no path.
const ONLY_FOR_THE_APP: [&str; 2] = [IMAGE, "GTK_THEME"];

/// A variable and its value outside of the image, or `None` when it goes.
pub type Change = (OsString, Option<OsString>);

/// What to change in VARS so that nothing points into IMAGE.
pub fn changes(vars: impl IntoIterator<Item = (OsString, OsString)>, image: &Path) -> Vec<Change> {
    let change = |(name, value): (OsString, OsString)| {
        if ONLY_FOR_THE_APP.iter().any(|own| name == *own) {
            return Some((name, None));
        }
        points_into(&value, image).then(|| (name, without(&value, image)))
    };
    vars.into_iter().filter_map(change).collect()
}

fn points_into(list: &OsStr, image: &Path) -> bool {
    env::split_paths(list).any(|path| path.starts_with(image))
}

/// The entries of LIST outside of IMAGE. An empty entry is what the start script leaves when a list was unset.
fn without(list: &OsStr, image: &Path) -> Option<OsString> {
    let stays = |path: &PathBuf| !path.as_os_str().is_empty() && !path.starts_with(image);
    let rest = env::join_paths(env::split_paths(list).filter(stays)).ok()?;
    (!rest.is_empty()).then_some(rest)
}

#[cfg(test)]
mod tests {
    use super::*;

    const APPDIR: &str = "/tmp/.mount_devbox1";

    fn changed(vars: &[(&str, &str)]) -> Vec<(String, Option<String>)> {
        let vars = vars.iter().map(|(name, value)| (name.into(), value.into()));
        let text = |value: OsString| value.into_string().unwrap();
        let changes = changes(vars, Path::new(APPDIR)).into_iter();
        changes
            .map(|(name, value)| (text(name), value.map(text)))
            .collect()
    }

    #[test]
    fn a_list_keeps_what_is_outside_of_the_image() {
        let vars = [
            (
                "PATH",
                "/tmp/.mount_devbox1/usr/bin:/usr/local/bin:/usr/bin",
            ),
            ("XDG_DATA_DIRS", "/tmp/.mount_devbox1/usr/share:/usr/share:"),
        ];
        let kept = |name: &str, value: &str| (name.to_owned(), Some(value.to_owned()));
        let expected = [
            kept("PATH", "/usr/local/bin:/usr/bin"),
            kept("XDG_DATA_DIRS", "/usr/share"),
        ];
        assert_eq!(changed(&vars), expected);
    }

    #[test]
    fn a_variable_with_nothing_else_goes_and_so_does_what_is_only_for_the_app() {
        let vars = [
            (
                "LD_LIBRARY_PATH",
                "/tmp/.mount_devbox1/usr/lib:/tmp/.mount_devbox1/lib:",
            ),
            ("PYTHONHOME", "/tmp/.mount_devbox1/usr/"),
            ("GTK_PATH", "/tmp/.mount_devbox1//usr/lib/gtk-3.0"),
            ("GTK_THEME", "Adwaita:light"),
            ("APPDIR", APPDIR),
        ];
        let expected = vars.map(|(name, _)| (name.to_owned(), None));
        assert_eq!(changed(&vars), expected);
    }

    #[test]
    fn everything_else_stays_as_it_is() {
        let vars = [
            ("HOME", "/home/ann"),
            ("LD_LIBRARY_PATH", "/opt/lib::/tmp/.mount_devbox12/lib"),
            ("DBUS_SESSION_BUS_ADDRESS", "unix:path=/run/user/1000/bus"),
            ("EMPTY", ""),
        ];
        assert_eq!(changed(&vars), []);
    }
}
