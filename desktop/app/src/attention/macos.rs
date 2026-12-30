//! Notifications through `UNUserNotificationCenter`, which only a bundled `.app` may use: without a
//! bundle identifier the call for the centre throws, so it is never made.

use std::ptr::NonNull;
use std::sync::Mutex;
use std::sync::atomic::{AtomicU64, Ordering};

use block2::{DynBlock, RcBlock};
use objc2::rc::Retained;
use objc2::runtime::{Bool, NSObject, NSObjectProtocol, ProtocolObject};
use objc2::{AllocAnyThread, DefinedClass, define_class, msg_send};
use objc2_foundation::{NSBundle, NSError, NSString};
use objc2_user_notifications::{
    UNAuthorizationOptions, UNAuthorizationStatus, UNMutableNotificationContent, UNNotification,
    UNNotificationPresentationOptions, UNNotificationRequest, UNNotificationResponse,
    UNNotificationSettings, UNUserNotificationCenter, UNUserNotificationCenterDelegate,
};
use tokio::sync::oneshot;

use super::Permission;
use super::tracker::{Key, Note};

const NOT_BUNDLED: &str = "Only the app bundle can notify, not a bare binary.";

type Clicked = Box<dyn Fn(Option<Key>) + Send + Sync>;

define_class!(
    // SAFETY: NSObject has no rules for subclasses, and the delegate has no `Drop`.
    #[unsafe(super(NSObject))]
    #[ivars = Clicked]
    struct Delegate;

    unsafe impl NSObjectProtocol for Delegate {}

    unsafe impl UNUserNotificationCenterDelegate for Delegate {
        /// Also shown while the app is in front, because the session may not be the one on screen.
        #[unsafe(method(userNotificationCenter:willPresentNotification:withCompletionHandler:))]
        fn will_present(
            &self,
            _center: &UNUserNotificationCenter,
            _notification: &UNNotification,
            done: &DynBlock<dyn Fn(UNNotificationPresentationOptions)>,
        ) {
            done.call((
                UNNotificationPresentationOptions::Banner | UNNotificationPresentationOptions::List,
            ));
        }

        #[unsafe(method(userNotificationCenter:didReceiveNotificationResponse:withCompletionHandler:))]
        fn did_receive(
            &self,
            _center: &UNUserNotificationCenter,
            response: &UNNotificationResponse,
            done: &DynBlock<dyn Fn()>,
        ) {
            let id = response.notification().request().identifier();
            (self.ivars())(opened_by(&id.to_string()));
            done.call(());
        }
    }
);

impl Delegate {
    fn new(clicked: Clicked) -> Retained<Self> {
        let this = Self::alloc().set_ivars(clicked);
        // SAFETY: `init` of NSObject takes nothing and gives the object.
        unsafe { msg_send![super(this), init] }
    }
}

pub struct System {
    bundled: bool,
    /// Makes each identifier new, so that a later note alerts again.
    sent: AtomicU64,
}

impl System {
    /// Asks for the permission, which macOS shows the user once. Call it on the main thread.
    pub fn new(clicked: impl Fn(Option<Key>) + Send + Sync + 'static) -> Self {
        let bundled = NSBundle::mainBundle().bundleIdentifier().is_some();
        if bundled {
            listen(Box::new(clicked));
            ask();
        }
        Self {
            bundled,
            sent: AtomicU64::new(0),
        }
    }

    pub fn show(&self, note: &Note) {
        if !self.bundled {
            return;
        }
        let content = UNMutableNotificationContent::new();
        content.setTitle(&NSString::from_str(&note.title));
        content.setBody(&NSString::from_str(&note.body));
        let number = self.sent.fetch_add(1, Ordering::Relaxed);
        let id = NSString::from_str(&identifier(note.opens.as_ref(), number));
        let request =
            UNNotificationRequest::requestWithIdentifier_content_trigger(&id, &content, None);
        let done = RcBlock::new(|error: *mut NSError| log_error("A notification failed", error));
        UNUserNotificationCenter::currentNotificationCenter()
            .addNotificationRequest_withCompletionHandler(&request, Some(&done));
    }

    pub async fn permission(&self) -> Permission {
        if !self.bundled {
            let reason = NOT_BUNDLED.to_owned();
            return Permission::Unavailable { reason };
        }
        let answer = read_permission();
        answer.await.unwrap_or(Permission::Undecided)
    }
}

/// The centre keeps no strong reference to its delegate, so it is leaked: it lives as long as the app.
fn listen(clicked: Clicked) {
    let delegate = Delegate::new(clicked);
    let center = UNUserNotificationCenter::currentNotificationCenter();
    center.setDelegate(Some(ProtocolObject::from_ref(&*delegate)));
    std::mem::forget(delegate);
}

fn ask() {
    let done = RcBlock::new(|_granted: Bool, error: *mut NSError| {
        log_error("Notifications are not allowed", error);
    });
    UNUserNotificationCenter::currentNotificationCenter()
        .requestAuthorizationWithOptions_completionHandler(UNAuthorizationOptions::Alert, &done);
}

fn read_permission() -> oneshot::Receiver<Permission> {
    let (sender, answer) = oneshot::channel();
    let sender = Mutex::new(Some(sender));
    let done = RcBlock::new(move |settings: NonNull<UNNotificationSettings>| {
        // SAFETY: the system gives a settings object that lives for this call.
        let status = unsafe { settings.as_ref() }.authorizationStatus();
        if let Some(sender) = sender.lock().unwrap().take() {
            let _ = sender.send(permission_of(status));
        }
    });
    UNUserNotificationCenter::currentNotificationCenter()
        .getNotificationSettingsWithCompletionHandler(&done);
    answer
}

fn permission_of(status: UNAuthorizationStatus) -> Permission {
    match status {
        UNAuthorizationStatus::NotDetermined => Permission::Undecided,
        UNAuthorizationStatus::Denied => Permission::Denied,
        _ => Permission::Granted,
    }
}

fn log_error(what: &str, error: *mut NSError) {
    // SAFETY: the system gives null or an error that lives for this call.
    if let Some(error) = unsafe { error.as_ref() } {
        eprintln!("{what}: {}", error.localizedDescription());
    }
}

/// `gateway/uid/number` for a session, and the number alone for a summary. A gateway's id has no slash.
fn identifier(opens: Option<&Key>, number: u64) -> String {
    match opens {
        Some(key) => format!("{}/{}/{number}", key.gateway, key.uid),
        None => number.to_string(),
    }
}

fn opened_by(identifier: &str) -> Option<Key> {
    let (session, _) = identifier.rsplit_once('/')?;
    let (gateway, uid) = session.split_once('/')?;
    Some(Key {
        gateway: gateway.to_owned(),
        uid: uid.to_owned(),
    })
}
