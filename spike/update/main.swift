// Stands in for the desktop app across an update: two versions with one bundle id, each run from the same place.
import AppKit
import Security
import UserNotifications

let service = "dev.devbox.kit.update"
let appVersion = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "?"
let query: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service, kSecAttrAccount as String: "kit"]

func store() -> OSStatus {
    SecItemDelete(query as CFDictionary)
    return SecItemAdd(query.merging([kSecValueData as String: Data("not a secret".utf8)]) { $1 } as CFDictionary, nil)
}

func read() -> OSStatus {
    var found: CFTypeRef?
    return SecItemCopyMatching(query.merging([kSecReturnData as String: true]) { $1 } as CFDictionary, &found)
}

func remove() -> OSStatus { SecItemDelete(query as CFDictionary) }

/// Runs one keychain call with prompts off: where the user would be asked, it returns an error instead.
func keychain(_ call: () -> OSStatus) -> Never {
    SecKeychainSetUserInteractionAllowed(false)
    let status = call()
    print("\(status) \(SecCopyErrorMessageString(status, nil) as String? ?? "")")
    exit(status == errSecSuccess ? 0 : 1)
}

final class Notifier: NSObject, UNUserNotificationCenterDelegate {
    func userNotificationCenter(_: UNUserNotificationCenter, willPresent _: UNNotification, withCompletionHandler done: @escaping (UNNotificationPresentationOptions) -> Void) {
        done([.banner, .list])
    }

    func post() {
        let center = UNUserNotificationCenter.current()
        center.delegate = self
        center.requestAuthorization(options: [.alert, .sound]) { granted, error in
            guard granted else { return self.finish("not allowed \(error?.localizedDescription ?? "")") }
            let content = UNMutableNotificationContent()
            content.title = "Kit, version \(appVersion)"
            content.body = "Notifications work."
            center.add(UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil)) { error in
                self.finish(error?.localizedDescription ?? "sent")
            }
        }
    }

    /// Writes the outcome where the caller asked for it, since `open` doesn't pass output on.
    func finish(_ outcome: String) {
        if let path = CommandLine.arguments.dropFirst(2).first { try? outcome.write(toFile: path, atomically: true, encoding: .utf8) }
        DispatchQueue.main.asyncAfter(deadline: .now() + 4) { exit(0) }
    }
}

switch CommandLine.arguments.dropFirst().first {
case "store": keychain(store)
case "read": keychain(read)
case "remove": keychain(remove)
default:
    let notifier = Notifier()
    NSApplication.shared.setActivationPolicy(.regular)
    NSApplication.shared.activate(ignoringOtherApps: true)
    notifier.post()
    DispatchQueue.main.asyncAfter(deadline: .now() + 120) { notifier.finish("no answer in two minutes") }
    NSApplication.shared.run()
}
