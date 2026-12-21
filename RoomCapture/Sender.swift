// Who is signed in, and what is being sent. Main thread only; the work is in Core.
import AuthenticationServices
import Network
import SwiftUI
import UIKit
import UserNotifications

@MainActor
final class Sender: ObservableObject {
    enum Account: Equatable {
        case signedOut
        case ended(email: String)                           // revoked or unused for a month
        case notAllowed(email: String, pattern: String)     // signed in, but no grant for the catalog
        case signedIn(email: String)

        var email: String? {
            switch self { case .signedOut: nil; case .ended(let e), .signedIn(let e), .notAllowed(let e, _): e }
        }
        var ready: Bool { if case .signedIn = self { true } else { false } }
    }

    /// Why what was asked for is not going right now.
    enum Hold: Equatable {
        case catalog(String)                                // down or out of reach: it tries again by itself
        case walk                                           // a walk is being recorded or saved
        case access                                         // signed out, ended or not let in: the account says which
        case house                                          // the person has to say which one
        case restart                                        // asked for before the app was closed: a tap goes on
    }

    @Published private(set) var account = Account.signedOut
    @Published private(set) var expires: Date?
    @Published private(set) var signingIn = false
    @Published var problem: String?                         // of the account, in plain words

    @Published private(set) var sites: [Site] = []
    @Published private(set) var house: Site? { didSet { keepHouse() } }                // what the person said, never what was the only one
    @Published private(set) var several = UserDefaults.standard.bool(forKey: "several")     // more than one house, so it is always named
    private var among: Set<String> = []                     // the houses there were to choose from

    @Published private(set) var ids: [String] = []          // every session on this phone
    @Published private(set) var log = SendLog()
    @Published private(set) var names = Names()
    @Published private(set) var queue: [URL] = [] { didSet { UserDefaults.standard.set(queue.map(\.lastPathComponent), forKey: "queue") } }    // the first one is next
    @Published private(set) var hold: Hold?
    @Published private(set) var step = SendStep.packing(0)
    @Published private(set) var done = 0                    // of what was asked for
    @Published private(set) var stopped = false             // it ended early, and nobody has looked yet
    var looking = false { didSet { if looking { stopped = false } } }                  // the list is open

    @Published private(set) var bar: Bar?                   // what was deleted, and a way back
    private var deletion: Deletion?                         // the one that can be undone
    private var clock: Task<Void, Never>?                   // until it is gone for good
    private let trash = Trash(sessions: Engine.root, bin: URL.applicationSupportDirectory.appendingPathComponent("deleted"))

    let config: IAPConfig
    private let keychain = KeychainStore()
    private let iap: IAPClient
    private let uploader: Uploader
    private var run: Task<Void, Never>?
    private var nap: Task<Void, Never>?                     // the pause before the next try
    private var walking = false
    @Published private(set) var unnamed: Set<String> = []   // being named right now, or next in line
    private var naming: (id: String, work: Task<Title, Error>)?     // makes the names of saved walks, one at a time
    private var turn = 0                                    // so that an answer that comes too late counts for nothing
    private var tried: Set<String> = []                     // named since the app was started
    private var away = false                                // the app is in the background, where the language model does not answer
    private var again = false                               // go on as soon as the one that was told to end has ended
    private var dropped: [URL] = []                         // what a sign-in that was called off was for
    private let net = NWPathMonitor()
    private var page: ASWebAuthenticationSession?
    private let anchor = Anchor()

    init() {
        var c = IAPConfig()
        #if DEBUG && targetEnvironment(simulator)
        // The stand-ins in fakes/, for a simulator that trusts their certificate.
        if ProcessInfo.processInfo.environment["FAKES"] != nil {
            c.issuer = URL(string: "https://access.iap.localhost:18443")!
            c.catalog = URL(string: "https://catalog.iap.localhost:18443")!
        }
        #endif
        config = c
        iap = IAPClient(config: c, store: keychain)
        uploader = Uploader(iap: iap, config: c, waits: [1, 2, 4])      // for a connection that hiccups; work() has the longer pauses
        let d = UserDefaults.standard
        if let id = d.string(forKey: "house.id"), let name = d.string(forKey: "house.name") { house = Site(id: id, name: name); among = Set(d.stringArray(forKey: "house.among") ?? []) }
        try? FileManager.default.removeItem(at: Uploader.zips)
        refresh()
        // Deleted before the app ended: no way back any more.
        let left = trash.waiting
        if !left.isEmpty { Task { await clear(left) } }
        NotificationCenter.default.addObserver(forName: UIApplication.didEnterBackgroundNotification, object: nil, queue: .main) { [weak self] _ in MainActor.assumeIsolated { self?.finishDeletion(); self?.away = true; self?.stopNaming() } }
        NotificationCenter.default.addObserver(forName: UIApplication.willEnterForegroundNotification, object: nil, queue: .main) { [weak self] _ in MainActor.assumeIsolated { self?.away = false; self?.nameWalks() } }
        #if DEBUG && targetEnvironment(simulator)
        if ProcessInfo.processInfo.environment["FORGET"] != nil { ids.forEach { log.set($0, nil) } }     // as after the app was deleted
        #endif
        // Nothing is sent without a tap, so after a restart it only offers to go on.
        queue = (d.stringArray(forKey: "queue") ?? []).filter { ids.contains($0) && sent($0)?.lost != false }.map(Engine.root.appendingPathComponent)
        if !queue.isEmpty { hold = .restart; stopped = true }
        net.pathUpdateHandler = { [weak self] p in if p.status == .satisfied { Task { @MainActor in self?.tryNow() } } }
        net.start(queue: .main)
        Task { await readAccount() }
    }

    /// The sessions on this phone, after one was made or deleted.
    func refresh() { ids = Engine.sessions().map(\.lastPathComponent); nameWalks() }

    /// Names the saved walks that have none yet. Only between recordings and with the app open; nothing waits for it.
    private func nameWalks() {
        let may = !walking && !away && ![.serious, .critical].contains(ProcessInfo.processInfo.thermalState)
        let next = may ? names.waiting(ids, tried: tried).filter { !Finalizer.isPending(Engine.root.appendingPathComponent($0)) } : []
        let spin = Set(next.filter { names.made[$0] == nil })            // one that is only tried again has its name already
        if spin != unnamed { unnamed = spin }
        guard naming == nil, let id = next.first else { return }
        let dir = Engine.root.appendingPathComponent(id), house = rooms
        turn += 1
        let mine = turn
        let work = Task.detached(priority: .background) { try await Titles.title(dir, house: house) }
        naming = (id, work)
        Task {
            let title = try? await work.value
            if turn == mine { named(id, title) }
        }
        // The model may never answer. Then the walk goes without its topic, and the next one has its turn.
        Task {
            try? await Task.sleep(for: .seconds(30))
            guard turn == mine else { return }
            work.cancel()
            turn += 1
            let late = turn
            let plain = await Task.detached { var t = Titles.plain(dir, house: house); t.rough = true; return t }.value
            if turn == late { named(id, plain) }
        }
    }

    private func named(_ id: String, _ title: Title?) {
        turn += 1
        naming = nil
        tried.insert(id)
        if let title, ids.contains(id) { names.make(id, title) }
        nameWalks()
    }

    /// Called off. It has its turn again when there is time.
    private func stopNaming() {
        naming?.work.cancel()
        turn += 1
        naming = nil
        nameWalks()
    }

    /// The house's own names for its rooms, as of the last time the catalog was asked.
    private var rooms: [String: [String]] {
        get { UserDefaults.standard.dictionary(forKey: "rooms") as? [String: [String]] ?? [:] }
        set { UserDefaults.standard.set(newValue, forKey: "rooms") }
    }

    private func readAccount() async {
        do {
            guard let r = try await iap.registration() else { account = .signedOut; expires = nil; return }
            account = r.refresh.isEmpty ? .ended(email: r.email) : .signedIn(email: r.email)
            expires = r.expires.flatMap { try? Date($0, strategy: .iso8601) }
        } catch { problem = SendError.access(error as? IAPError ?? .refused("Couldn\u{2019}t read the sign-in from the Keychain.")).text }
    }

    // MARK: signing in

    /// Opens the login page in the system's browser sheet. The person signs in and approves there; the page then answers to this phone.
    /// What was asked for goes on afterwards.
    func signIn() {
        guard !signingIn else { return }
        signingIn = true
        (problem, dropped) = (nil, [])
        Task {
            defer { signingIn = false }
            let loopback = Loopback()
            defer { loopback.close(); closePage() }
            do {
                try keychain.check()
                let attempt = iap.startLogin(port: try await loopback.open())
                let back = NotificationCenter.default.addObserver(forName: UIApplication.willEnterForegroundNotification, object: nil, queue: .main) { _ in Task { await loopback.reopen() } }
                defer { NotificationCenter.default.removeObserver(back) }
                open(attempt.url) { loopback.close() }
                guard case .code(let code) = try await loopback.reply(state: attempt.state) else { return callOff() }       // Cancel on the page
                closePage()
                try await iap.finishLogin(attempt, code: code)
                await signedIn()
            } catch is CancellationError {
                callOff()
                problem = "Sign-in wasn\u{2019}t finished."
            } catch { say(error) }
        }
    }

    /// The other way, for when the page cannot answer by itself: it shows a code to copy.
    func startCode() -> LoginAttempt { iap.startLogin(port: nil) }

    func openCodePage(_ a: LoginAttempt) { open(a.url) {} }

    func finishCode(_ a: LoginAttempt, _ typed: String) async -> String? {
        do {
            try keychain.check()
            try await iap.finishLogin(a, code: Secret(typed.trimmingCharacters(in: .whitespacesAndNewlines)))
        } catch { return Self.words(error) }
        if queue.isEmpty, !dropped.isEmpty { (queue, hold) = (dropped, .access) }
        await signedIn()
        return nil
    }

    /// Someone who tapped Send and then did not want to sign in did not want to send.
    private func callOff() {
        guard account == .signedOut, hold == .access else { return }
        (dropped, queue, hold) = (queue, [], nil)
    }

    private func signedIn() async {
        let was = account.email
        (problem, dropped, stopped) = (nil, [], false)
        await readAccount()
        if let was, !was.isEmpty, was != account.email { house = nil }
        await checkAccess()
        if account.ready { go() }
    }

    /// Asks the catalog for its houses, which also says whether it lets this phone in.
    @discardableResult
    func checkAccess() async -> Bool {
        do { try await readSites() } catch { say(error); return false }
        if hold == .access { go() }
        return true
    }

    private func readSites() async throws {
        sites = try await uploader.sites()
        several = sites.count > 1
        UserDefaults.standard.set(several, forKey: "several")
        problem = nil
        await readAccount()
        // Gone, or there is one now that could not be chosen then: ask again.
        if let t = target { Task { if let r = try? await uploader.rooms(t.id) { rooms = r } } }
        guard let h = house else { return }
        if let same = sites.first(where: { $0.id == h.id }), among.isSuperset(of: sites.map(\.id)) { if same != h { house = same } } else { house = nil }
    }

    private var target: Site? { sites.count == 1 ? sites[0] : house }

    func choose(_ s: Site?) {
        among = Set(sites.map(\.id))
        house = s
        if s != nil, hold == .house { go() }
    }

    private func keepHouse() {
        let d = UserDefaults.standard
        if house == nil { rooms = [:] }
        d.set(house?.id, forKey: "house.id"); d.set(house?.name, forKey: "house.name"); d.set(Array(among), forKey: "house.among")
    }

    /// Forgets the sign-in on this phone, and which house it was for. Sessions, and what is known to be sent, stay.
    func signOut() {
        stop()
        house = nil
        sites = []
        Task {
            do { try await iap.signOut(); problem = nil } catch { say(error) }
            await readAccount()
        }
    }

    private func open(_ url: URL, closed: @escaping () -> Void) {
        // The system's own sheet: it shares Safari's sign-in, and the app sees neither what is typed nor the page.
        let s = ASWebAuthenticationSession(url: url, callbackURLScheme: nil) { _, _ in closed() }
        s.presentationContextProvider = anchor
        page = s
        if !s.start() { closed() }
    }

    private func closePage() { page?.cancel(); page = nil }

    private final class Anchor: NSObject, ASWebAuthenticationPresentationContextProviding {
        func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor {
            let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
            return scenes.compactMap(\.keyWindow).first ?? ASPresentationAnchor(windowScene: scenes[0])       // only a tap gets here, so there is a scene
        }
    }

    private static func words(_ e: Error) -> String {
        switch e {
        case let e as SendError: e.text
        case let e as IAPError: SendError.access(e).text
        default: e.localizedDescription
        }
    }

    private func say(_ e: Error) {
        let access = (e as? IAPError) ?? { if case .access(let a)? = e as? SendError { a } else { nil } }()
        switch access {
        case .ended: account = .ended(email: account.email ?? ""); problem = nil
        case .signedOut: account = .signedOut
        // The grant has to cover every session of this phone, so the last part is a star.
        case .notAllowed(let p): account = .notAllowed(email: account.email ?? "", pattern: p.split(separator: ":").dropLast().joined(separator: ":") + ":*"); problem = nil
        default: problem = Self.words(e)
        }
    }

    // MARK: sending

    func sent(_ id: String) -> Sent? { if case .sent(let s, _)? = log.states[id] { s } else { nil } }
    func failed(_ id: String) -> String? { if case .failed(let why)? = log.states[id] { why } else { nil } }
    private func failed(_ id: String, _ why: String) {
        guard var s = sent(id) else { return log.set(id, .failed(why)) }
        s.why = why
        keep(id, s)
    }
    /// What is known of one that was sent changes; when it was sent does not.
    private func keep(_ id: String, _ s: Sent) { if case .sent(_, let at)? = log.states[id] { log.set(id, .sent(s, at: at)) } }
    /// On this phone only: what was sent keeps the name it was sent with.
    func rename(_ id: String, _ name: String) {
        names.set(id, name)
        if naming?.id == id, names.given[id] != nil { stopNaming() } else { nameWalks() }
    }
    func isQueued(_ id: String) -> Bool { hold != .restart && queue.contains { $0.lastPathComponent == id } }
    func isSending(_ id: String) -> Bool { hold == nil && queue.first?.lastPathComponent == id }
    var notSent: Int { ids.count { sent($0) == nil } }
    /// Sent, and the catalog cannot read it.
    var lost: Int { ids.count { sent($0)?.lost == true } }
    /// "2 not uploaded, 1 to upload again"
    var left: String { [notSent > 0 || lost == 0 ? "\(notSent) not uploaded" : nil, lost > 0 ? "\(lost) to upload again" : nil].compactMap { $0 }.joined(separator: ", ") }
    /// Something is on its way this very moment.
    var going: Bool { !queue.isEmpty && hold == nil }

    /// Only ever called by a tap, as is goOn: nothing is sent that nobody asked for.
    func send(_ sessions: [URL]) {
        add(sessions.filter { sent($0.lastPathComponent) == nil })
    }

    /// Only for one that the catalog cannot read. It is asked again before anything goes: see work().
    func sendAgain(_ session: URL) {
        let id = session.lastPathComponent
        guard var s = sent(id), s.lost else { return }
        s.why = nil
        keep(id, s)
        add([session])
    }

    private func add(_ new: [URL]) {
        let new = new.filter { ids.contains($0.lastPathComponent) }         // not one that was just deleted
        guard !new.isEmpty else { return }
        if hold == .restart { (queue, hold) = ([], nil) }
        if queue.isEmpty { done = 0 }
        for u in new where failed(u.lastPathComponent) != nil { log.set(u.lastPathComponent, nil) }
        queue += new.filter { !queue.contains($0) }
        goOn()
    }

    func goOn() {
        stopped = false
        if run != nil { return tryNow() }
        if hold == .restart { hold = nil }
        switch account {
        case .signedOut, .ended: hold = .access; signIn()
        default: go()
        }
    }

    func stop() {
        if going, let u = queue.first { failed(u.lastPathComponent, "Stopped.") }
        (queue, hold, stopped, again) = ([], nil, false, false)
        run?.cancel()
    }

    func tryNow() { nap?.cancel() }

    /// While a walk is recorded nothing is packed or sent: see Engine.walking.
    func walk(_ on: Bool) {
        walking = on
        if on { stopNaming() } else { nameWalks() }
        if on {
            guard !queue.isEmpty, hold != .restart, hold != .access, hold != .house else { return }
            hold = .walk
            run?.cancel()
        } else if hold == .walk { go() }
    }

    private func go() {
        guard !queue.isEmpty else { hold = nil; return }
        guard !walking else { hold = .walk; return }
        guard run == nil else { again = true; return }
        hold = nil
        run = Task {
            await work()
            run = nil
            if again { again = false; go() }
        }
    }

    private static let pauses: [Double] = [5, 10, 20, 40, 80, 160, 300]

    private func work() async {
        Awake.keep("send", true)
        // Half a minute to go on with after leaving the app. Then iOS halts it, and it goes on when the app is opened again.
        let background = Background { [weak self] in self?.paused($0) } back: { [weak self] in self?.tryNow() }
        defer { Awake.keep("send", false); background.end() }
        var known = false, tries = 0, stubborn: String?, refused = false
        while let next = queue.first, !Task.isCancelled {
            let id = next.lastPathComponent
            do {
                if !known { try await readSites(); known = true }
                try Task.checkCancellation()
                let old = sent(id)
                if let old {            // again, and only if that is still needed
                    (hold, step) = (nil, .packing(0))
                    let read = try await uploader.reading(old.id, patient: true)
                    note(id, old, read)
                    guard sent(id)?.lost == true else { queue.removeAll { $0 == next }; continue }
                }
                guard let site = old.flatMap({ o in sites.first { $0.id == o.site } }) ?? target else {
                    if sites.isEmpty { throw SendError.tryAgain("The catalog has no houses yet.") }
                    hold = .house
                    stopped = !looking
                    return
                }
                (hold, step) = (nil, .packing(0))
                var s = try await uploader.send(next, site: site.id, name: names.name(id), attempt: old.map { ($0.attempt ?? 1) + 1 } ?? 1) { p in Task { @MainActor in if self.isSending(id) { self.step = p; self.askOnce(p, next) } } }
                s.house = sites.first { $0.id == s.site }?.name
                log.set(id, .sent(s, at: Date()))
                queue.removeAll { $0 == next }
                (done, tries, stubborn) = (done + 1, 0, nil)
            } catch is CancellationError { return } catch {
                if Task.isCancelled { return }
                let why = Self.words(error)
                switch error as? SendError {
                case .refused where known:                  // about this one only
                    failed(id, why)
                    queue.removeAll { $0 == next }
                    refused = true
                    continue
                case .access(.signedOut), .access(.ended), .access(.notAllowed):
                    say(error)
                    hold = .access
                    stopped = !looking
                    return
                default: break
                }
                // The catalog or the way to it, so it is the same for all of them. Nobody has to do anything while the app is open.
                hold = .catalog(why)
                if known, stubborn == id, queue.count > 1 { queue.append(queue.removeFirst()) }     // unless it is this one after all: the others first
                (known, stubborn) = (false, id)
                let pause = Self.pauses[min(tries, Self.pauses.count - 1)], t = Task { _ = try? await Task.sleep(for: .seconds(pause)) }
                nap = t
                await withTaskCancellationHandler { await t.value } onCancel: { t.cancel() }
                nap = nil
                tries += 1
            }
        }
        if refused, !Task.isCancelled { stopped = !looking }
    }

    // MARK: leaving the app

    private var asked = false

    /// Asks to send a notification, the first time a send is long enough to be left, and only over the list: never over the camera.
    private func askOnce(_ p: SendStep, _ dir: URL) {
        guard !asked, looking, case .sending = p else { return }
        asked = true
        let more = queue.count > 1
        Task {
            let center = UNUserNotificationCenter.current()
            guard await center.notificationSettings().authorizationStatus == .notDetermined else { return }
            let long = await Task.detached { ((try? Finalizer.files(in: dir)) ?? []).reduce(0) { $0 + $1.bytes } > Int64(Uploader.part) }.value
            guard more || long, looking else { asked = false; return }
            _ = try? await center.requestAuthorization(options: [.alert])
        }
    }

    /// iOS is about to halt the app. `then` has to be called, or iOS ends it.
    private func paused(_ then: @escaping @MainActor () -> Void) {
        guard !queue.isEmpty, hold != .walk else { return then() }
        let c = UNMutableNotificationContent()
        c.body = "Upload paused. \(left). Open Room Capture to continue."
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: "paused", content: c, trigger: nil)) { _ in Task { @MainActor in then() } }
    }

    @MainActor private final class Background {
        private var id = UIBackgroundTaskIdentifier.invalid
        private var seen: NSObjectProtocol?
        private let halted: (@escaping @MainActor () -> Void) -> Void
        init(halted: @escaping (@escaping @MainActor () -> Void) -> Void, back: @escaping @MainActor () -> Void) {
            self.halted = halted
            begin()
            seen = NotificationCenter.default.addObserver(forName: UIApplication.willEnterForegroundNotification, object: nil, queue: .main) { [weak self] _ in
                MainActor.assumeIsolated {
                    UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: ["paused"])
                    self?.begin()
                    back()
                }
            }
        }
        private func begin() {
            guard id == .invalid else { return }
            id = UIApplication.shared.beginBackgroundTask(withName: "send") { [weak self] in MainActor.assumeIsolated { self?.halted { self?.release() } } }
        }
        private func release() { guard id != .invalid else { return }; UIApplication.shared.endBackgroundTask(id); id = .invalid }
        func end() { if let seen { NotificationCenter.default.removeObserver(seen) }; seen = nil; release() }
    }

    // MARK: deleting what the catalog has

    private func note(_ id: String, _ asked: Sent, _ read: Reading) {
        guard var s = sent(id), s.id == asked.id, s.read != read else { return }
        s.read = read
        keep(id, s)
    }

    /// Asks the catalog of those it has not yet said that it can read. No answer changes nothing.
    func lookAtSent() async {
        guard account.ready else { return }
        for id in ids {
            guard let s = sent(id), s.read != .whole, !isSending(id) else { continue }
            guard let read = try? await uploader.reading(s.id) else { continue }
            note(id, s, read)
        }
    }

    /// Whether this one can go from the phone, asked at this very moment: the catalog holds exactly what was sent, can read all of it, and the
    /// session is still what was sent. No clear answer is a no. It throws when the catalog cannot be asked at all.
    private func safe(_ id: String) async throws -> Bool {
        guard account.ready else { throw SendError.access(.signedOut) }
        guard let s = sent(id), let sha = s.sha, !sha.isEmpty else { return false }
        guard let now = try await uploader.held(s.id), !now.deleted, now.sha == sha else { return false }
        guard let read = try? await uploader.reading(s.id) else { return false }
        note(id, s, read)
        let dir = Engine.root.appendingPathComponent(id)
        let files = await Task.detached { (try? Finalizer.files(in: dir)) ?? [] }.value
        return read == .whole && sent(id)?.id == s.id && !queue.contains { $0.lastPathComponent == id } && files.count == s.files && files.reduce(0) { $0 + $1.bytes } == s.bytes
    }

    /// The sessions that can go from the phone. nil when the catalog cannot be asked.
    func confirmed() async -> [String]? {
        guard account.ready else { return nil }
        var out: [String] = []
        for id in ids { do { if try await safe(id) { out.append(id) } } catch { return nil } }
        return out
    }

    // MARK: deleting, with a way back

    /// What the bar at the bottom of the list says.
    struct Bar: Equatable {
        enum Kind { case deleted, kept, failed }        // kept: the catalog cannot read it, so it is still here
        let id = UUID()
        var kind: Kind
        var ids: [String]
        var text: String
    }
    private struct Deletion { let id = UUID(); var ids: [String]; var queued: [String]; var check: Task<[String], Never>? }

    /// One by hand, at once. Meanwhile the catalog is asked whether it can read it, and if not, it comes back: see watch.
    /// Gives whether it went. One that is known to be unreadable there does not.
    func delete(_ id: String) -> Bool {
        if let read = sent(id)?.read, read != .whole { finishDeletion(); show(.kept, [id]); return false }
        remove([id], check: sent(id) != nil && account.ready)
        return !ids.contains(id)
    }

    /// Although the catalog cannot read it.
    func deleteAnyway() { if let b = bar, b.kind == .kept { remove(b.ids, check: false) } }

    /// Those that the catalog confirmed just now.
    func deleteConfirmed(_ ids: [String]) { remove(ids, check: false) }

    private func remove(_ chosen: [String], check: Bool) {
        finishDeletion()                                // one way back at a time: the one before goes for good
        let ids = trash.take(chosen.filter { !isQueued($0) })
        guard !ids.isEmpty else { refresh(); return show(.failed, chosen) }
        let queued = queue.map(\.lastPathComponent).filter(ids.contains)
        queue.removeAll { ids.contains($0.lastPathComponent) }
        dropped.removeAll { ids.contains($0.lastPathComponent) }
        if queue.isEmpty, hold == .restart { (hold, stopped) = (nil, false) }
        refresh()
        let d = Deletion(ids: ids, queued: queued, check: check ? Task { await unreadable(ids) } : nil)
        deletion = d
        show(.deleted, ids)
        if d.check != nil { Task { await watch(d) } }
    }

    private func watch(_ d: Deletion) async {
        guard let bad = await d.check?.value, !bad.isEmpty, deletion?.id == d.id else { return }
        finishDeletion()                                // brings it back
        show(.kept, bad)
    }

    func undo() {
        guard let d = deletion else { return }
        clock?.cancel()
        guard trash.restore(d.ids).count == d.ids.count else { return }     // Undo stays, to try again
        d.check?.cancel()
        (deletion, bar) = (nil, nil)
        // It was waiting to be sent since before a restart, and waits again.
        if !d.queued.isEmpty, queue.isEmpty || hold == .restart { queue += d.queued.map(Engine.root.appendingPathComponent); hold = .restart }
        refresh()
    }

    /// The time is up, the page was closed, the app was left, or another one is deleted.
    func finishDeletion() {
        clock?.cancel()
        bar = nil
        guard let d = deletion else { return }
        deletion = nil
        // Leaving the app gives a few seconds. What is not done by then is done at the next start.
        var time = UIBackgroundTaskIdentifier.invalid
        let end = { if time != .invalid { UIApplication.shared.endBackgroundTask(time); time = .invalid } }
        time = UIApplication.shared.beginBackgroundTask(withName: "delete") { MainActor.assumeIsolated { end() } }
        Task {
            let bad = trash.restore(await d.check?.value ?? [])
            let gone = d.ids.filter { !bad.contains($0) }
            if !bad.isEmpty { refresh() }
            await clear(gone)
            end()
        }
    }

    private func clear(_ ids: [String]) async {
        ids.forEach { log.set($0, nil); if names.given[$0] != nil { names.set($0, nil) }; if names.made[$0] != nil { names.make($0, nil) } }
        let trash = trash, exports = SessionsView.exports
        await Task.detached(priority: .utility) {
            trash.remove(ids)
            for id in ids { for kind in ["zip", "jpg"] { try? FileManager.default.removeItem(at: exports.appendingPathComponent("\(id).\(kind)")) } }
        }.value
    }

    private func show(_ kind: Bar.Kind, _ ids: [String]) {
        let one = ids.first.map { $0.contains("-walk") ? "walk" : "photo" } ?? "", part = ids.first.flatMap { sent($0)?.read } == .part
        let text = switch kind {
        case .deleted: ids.count == 1 ? "\(one.capitalized) deleted" : "\(ids.count) captures deleted"
        case .kept: "Not deleted. The catalog can\u{2019}t read \(part ? "all of " : "")this \(one)."
        case .failed: "Couldn\u{2019}t delete \(ids.count == 1 ? "this \(one)" : "them"). Try again."
        }
        let b = Bar(kind: kind, ids: ids, text: text)
        bar = b
        clock?.cancel()
        // Finding the button takes longer with VoiceOver or Switch Control.
        let slow = UIAccessibility.isVoiceOverRunning || UIAccessibility.isSwitchControlRunning
        clock = Task { if (try? await Task.sleep(for: .seconds(slow ? 20 : kind == .deleted ? 6 : 10))) != nil, bar?.id == b.id { finishDeletion() } }
    }

    /// Those that the catalog says it cannot read, or not all of. It gets a few seconds; no answer is not a no.
    private func unreadable(_ ids: [String]) async -> [String] {
        await withTaskGroup(of: [String]?.self) { g in
            g.addTask { @MainActor in
                var bad: [String] = []
                for id in ids {
                    guard let s = self.sent(id), let read = try? await self.uploader.reading(s.id) else { continue }
                    self.note(id, s, read)
                    if read != .whole { bad.append(id) }
                }
                return bad
            }
            g.addTask { try? await Task.sleep(for: .seconds(5)); return nil }
            defer { g.cancelAll() }
            return await g.next().flatMap { $0 } ?? []
        }
    }
}
