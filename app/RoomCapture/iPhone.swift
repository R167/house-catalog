// The phone, as the sender in Core/ sees it: folders, the Keychain, the sign-in page, notifications, and time after the app was left.
import AuthenticationServices
import Network
import UIKit
import UserNotifications

@MainActor final class ThisPhone: Phone {
    let sessions = Engine.root, support = URL.applicationSupportDirectory, exports = SessionsView.exports
    let defaults = UserDefaults.standard
    let store: CredentialStore = KeychainStore()
    let left = UIApplication.didEnterBackgroundNotification, back = UIApplication.willEnterForegroundNotification
    var slowReader: Bool { UIAccessibility.isVoiceOverRunning || UIAccessibility.isSwitchControlRunning }
    private var page: ASWebAuthenticationSession?
    private let anchor = Anchor()

    private let net = NWPathMonitor()
    /// A personal hotspot is somebody's cellular data, and iOS calls it expensive.
    func watchNetwork(_ changed: @escaping @MainActor (Bool, Bool) -> Void) {
        net.pathUpdateHandler = { p in
            var wifi = p.status == .satisfied && !p.isExpensive && !p.usesInterfaceType(.cellular)
            #if DEBUG && targetEnvironment(simulator)
            if Staged.env["CELLULAR"] != nil { wifi = false }
            #endif
            let up = p.status == .satisfied
            MainActor.assumeIsolated { changed(up, wifi) }
        }
        net.start(queue: .main)
    }

    func open(_ url: URL, closed: @escaping () -> Void) {
        // The system's own sheet: it shares Safari's sign-in, and the app sees neither what is typed nor the page.
        let s = ASWebAuthenticationSession(url: url, callbackURLScheme: nil) { _, _ in closed() }
        s.presentationContextProvider = anchor
        page = s
        if !s.start() { closed() }
    }

    func closePage() { page?.cancel(); page = nil }

    private final class Anchor: NSObject, ASWebAuthenticationPresentationContextProviding {
        func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor {
            let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
            return scenes.compactMap(\.keyWindow).first ?? ASPresentationAnchor(windowScene: scenes[0])       // only a tap gets here, so there is a scene
        }
    }

    func stayAwake(_ on: Bool) { Awake.keep("send", on) }

    func title(_ dir: URL, house: [String: [String]]) async throws -> Title { try await Titles.title(dir, house: house) }

    func time(_ name: String, over: @escaping @MainActor () -> Void) -> (@MainActor () -> Void)? {
        var id = UIBackgroundTaskIdentifier.invalid
        let end: @MainActor () -> Void = { if id != .invalid { UIApplication.shared.endBackgroundTask(id); id = .invalid } }
        id = UIApplication.shared.beginBackgroundTask(withName: name) { MainActor.assumeIsolated { over() } }
        return id == .invalid ? nil : end
    }

    func mayAskToNotify() async -> Bool {
        #if DEBUG && targetEnvironment(simulator)
        if Staged.on { return false }
        #endif
        return await UNUserNotificationCenter.current().notificationSettings().authorizationStatus == .notDetermined
    }
    func askToNotify() async { _ = try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert]) }
    func notify(_ text: String, then: @escaping @MainActor () -> Void) {
        let c = UNMutableNotificationContent()
        c.body = text
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: "paused", content: c, trigger: nil)) { _ in Task { @MainActor in then() } }
    }
    func unnotify() { UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: ["paused"]) }
}
