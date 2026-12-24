// Who is signed in, what is being sent, and what is deleted. Main thread only. It knows the phone only as Phone, so sendtest runs all of
// it on the Mac: nothing here may delete or send a capture in a way that sendtest does not see.
import Combine
import Foundation

/// What the sender needs of the phone around it. The app has the real one, iPhone.swift; sendtest has one that it steers.
@MainActor protocol Phone: AnyObject, Sendable {
    var sessions: URL { get }                       // a folder for each capture
    var support: URL { get }                        // what is known of them; on the same disk
    var exports: URL { get }                        // copies made to share
    var defaults: UserDefaults { get }
    var store: CredentialStore { get }
    var left: Notification.Name { get }             // the app was left
    var back: Notification.Name { get }             // and opened again
    var slowReader: Bool { get }                    // finding a button takes longer, with VoiceOver or Switch Control
    /// Says at once, and at every change, whether there is a connection, and whether it is one that costs nothing.
    func watchNetwork(_ changed: @escaping @MainActor (_ up: Bool, _ wifi: Bool) -> Void)
    func open(_ page: URL, closed: @escaping () -> Void)
    func closePage()
    func stayAwake(_ on: Bool)
    func title(_ dir: URL, house: [String: [String]]) async throws -> Title
    /// Some time to go on with after the app was left. `over`: it ends now. What this gives has to be called at the end, or iOS ends the app. nil: iOS refuses.
    func time(_ name: String, over: @escaping @MainActor () -> Void) -> (@MainActor () -> Void)?
    func mayAskToNotify() async -> Bool
    func askToNotify() async
    func notify(_ text: String, then: @escaping @MainActor () -> Void)
    func unnotify()
}

@MainActor
final class Sender: ObservableObject {
    enum Account: Equatable {
        case signedOut
        case ended(email: String)                           // revoked or unused for a month
        case notAllowed(email: String, pattern: String, page: URL? = nil)       // signed in, but not let in to the catalog; `page`: where the person can change that
        case signedIn(email: String)

        var email: String? {
            switch self { case .signedOut: nil; case .ended(let e), .signedIn(let e), .notAllowed(let e, _, _): e }
        }
        var ready: Bool { if case .signedIn = self { true } else { false } }
    }

    /// Why what was asked for is not going right now.
    enum Hold: Equatable {
        case catalog(String)                                // down or out of reach: it tries again by itself
        case wifi                                           // the person wants Wi-Fi for it: it goes on by itself
        case walk                                           // a walk is being recorded or saved
        case access                                         // signed out, ended or not let in: the account says which
        case house                                          // the person has to say which one
        case restart                                        // asked for before the app was closed: a tap goes on
    }

    @Published private(set) var account = Account.signedOut
    @Published private(set) var expires: Date?
    @Published private(set) var signingIn = false
    @Published var problem: String?                         // of the account, in plain words

    @Published private(set) var sites: [Site] = [] { didSet { keep(sites, "sites") } }                 // as of the last time the catalog was asked; empty: not known
    @Published private(set) var house: Site? { didSet { keepHouse() } }                // the default. What the person said, never what was the only one; it stays when it is no longer shared
    @Published private(set) var pick: Site?                 // instead of the default, until the list is closed
    /// The house of each capture that Upload was tapped for, from that tap until it is sent, deleted or stopped. Nothing but the person changes it.
    @Published private(set) var bound: [String: Site] = [:] { didSet { keep(bound, "queue.houses") } }
    private static let ask = Site(id: "", name: "")         // in `bound`: there were several, and the person has not said which

    @Published private(set) var ids: [String] = []          // every session on this phone
    @Published private(set) var log: SendLog
    @Published private(set) var names: Names
    @Published private(set) var queue: [URL] = [] { didSet { phone.defaults.set(queue.map(\.lastPathComponent), forKey: "queue") } }    // the first one is next
    @Published private(set) var hold: Hold?
    @Published private(set) var step = SendStep.packing(0)
    @Published private(set) var done = 0                    // of what was asked for
    @Published private(set) var stopped = false             // it ended early, and nobody has looked yet
    var looking = false { didSet { if looking { stopped = false } else { pick = nil } } }                  // the list is open

    @Published private(set) var bar: Bar?                   // what was deleted, and a way back
    private var deletion: Deletion?                         // the one that can be undone
    private var clock: Task<Void, Never>?                   // until it is gone for good
    private let trash: Trash

    /// In seconds. sendtest has less patience.
    struct Times {
        var retries = CaptureSettings.Upload.retrySeconds           // for a connection that hiccups
        var pauses = CaptureSettings.Upload.downSeconds       // for a catalog that is down
        var undo = CaptureSettings.Upload.undoSeconds, kept = CaptureSettings.Upload.messageSeconds                 // how long the bar stays
        var answer = CaptureSettings.Upload.confirmSeconds                            // for the catalog to say whether it can read one that was just deleted
        var title = CaptureSettings.Upload.titleSeconds
        var naming = TaskPriority.background        // which a busy Mac may leave waiting for long
    }

    let config: IAPConfig
    private let phone: Phone
    private let times: Times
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
    private var dropped: (queue: [URL], bound: [String: Site]) = ([], [:])             // what a sign-in that was called off was for
    private var wifi = false
    private var watching: [NSObjectProtocol] = []

    init(phone: Phone, config: IAPConfig, times: Times = Times()) {
        (self.phone, self.config, self.times) = (phone, config, times)
        trash = Trash(sessions: phone.sessions, bin: phone.support.appendingPathComponent("deleted"))
        log = SendLog(file: phone.support.appendingPathComponent("sent.json"))
        names = Names(file: phone.support.appendingPathComponent("names.json"))
        iap = IAPClient(config: config, store: phone.store)
        nonisolated(unsafe) let d = phone.defaults          // may be read from any thread
        uploader = Uploader(iap: iap, config: config, waits: times.retries) { Setting.wifiOnly.isOn(in: d) }
        if let id = d.string(forKey: "house.id"), let name = d.string(forKey: "house.name") { house = Site(id: id, name: name) }
        sites = Self.kept(d, "sites") ?? []
        bound = Self.kept(d, "queue.houses") ?? [:]
        try? FileManager.default.removeItem(at: Uploader.zips)
        refresh()
        // Deleted before the app ended: no way back any more.
        let left = trash.waiting
        if !left.isEmpty { Task { await clear(left) } }
        watching.append(NotificationCenter.default.addObserver(forName: phone.left, object: nil, queue: .main) { [weak self] _ in MainActor.assumeIsolated { self?.finishDeletion(); self?.away = true; self?.stopNaming() } })
        watching.append(NotificationCenter.default.addObserver(forName: phone.back, object: nil, queue: .main) { [weak self] _ in MainActor.assumeIsolated { self?.away = false; self?.nameWalks(); self?.maybeAllowed() } })
        // Nothing is sent without a tap, so after a restart it only offers to go on.
        queue = (d.stringArray(forKey: "queue") ?? []).filter { ids.contains($0) && sent($0)?.lost != false }.map(phone.sessions.appendingPathComponent)
        if !queue.isEmpty { hold = .restart; stopped = true }
        phone.watchNetwork { [weak self] up, wifi in
            self?.wifi = wifi
            self?.networkChanged(up: up)
        }
        Task { await readAccount() }
    }

    /// The sessions on this phone, after one was made or deleted.
    func refresh() { ids = Finalizer.sessions(in: phone.sessions).map(\.lastPathComponent); nameWalks() }

    /// Names the saved walks that have none yet. Only between recordings and with the app open; nothing waits for it.
    private func nameWalks() {
        let may = !walking && !away && ![.serious, .critical].contains(ProcessInfo.processInfo.thermalState)
        let next = may ? names.waiting(ids, tried: tried).filter { !Finalizer.isPending(phone.sessions.appendingPathComponent($0)) } : []
        let spin = Set(next.filter { names.made[$0] == nil })            // one that is only tried again has its name already
        if spin != unnamed { unnamed = spin }
        guard naming == nil, let id = next.first else { return }
        let dir = phone.sessions.appendingPathComponent(id), house = rooms
        turn += 1
        let mine = turn
        let work = Task.detached(priority: times.naming) { [phone] in try await phone.title(dir, house: house) }
        naming = (id, work)
        Task {
            let title = try? await work.value
            if turn == mine { named(id, title) }
        }
        // The model may never answer. Then the walk goes without its topic, and the next one has its turn.
        Task {
            try? await Task.sleep(for: .seconds(times.title))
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
        get { phone.defaults.dictionary(forKey: "rooms") as? [String: [String]] ?? [:] }
        set { phone.defaults.set(newValue, forKey: "rooms") }
    }

    /// Who signed in last. It outlives signing out: whether the houses in `bound` were chosen by the one who signs in next.
    private var person: String? {
        get { phone.defaults.string(forKey: "person") }
        set { phone.defaults.set(newValue, forKey: "person") }
    }

    private func readAccount() async {
        do {
            guard let r = try await iap.registration() else { account = .signedOut; expires = nil; return }
            account = r.refresh.isEmpty ? .ended(email: r.email) : .signedIn(email: r.email)
            if person == nil { person = r.email }
            expires = r.expires.flatMap { try? Date($0, strategy: .iso8601) }
        } catch { problem = SendError.access(error as? IAPError ?? .refused("Couldn\u{2019}t read the sign-in from the Keychain.")).text }
    }

    // MARK: signing in

    /// Opens the login page in the system's browser sheet. The person signs in and approves there; the page then answers to this phone.
    /// What was asked for goes on afterwards.
    func signIn() {
        guard !signingIn else { return }
        signingIn = true
        (problem, dropped) = (nil, ([], [:]))
        Task {
            defer { signingIn = false }
            let loopback = Loopback()
            defer { loopback.close(); phone.closePage() }
            do {
                try phone.store.check()
                let attempt = iap.startLogin(port: try await loopback.open())
                let back = NotificationCenter.default.addObserver(forName: phone.back, object: nil, queue: .main) { _ in Task { await loopback.reopen() } }
                defer { NotificationCenter.default.removeObserver(back) }
                phone.open(attempt.url) { loopback.close() }
                guard case .code(let code) = try await loopback.reply(state: attempt.state) else { return callOff() }       // Cancel on the page
                phone.closePage()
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

    func openCodePage(_ a: LoginAttempt) { phone.open(a.url) {} }

    func finishCode(_ a: LoginAttempt, _ typed: String) async -> String? {
        do {
            try phone.store.check()
            try await iap.finishLogin(a, code: Secret(typed.trimmingCharacters(in: .whitespacesAndNewlines)))
        } catch { return Self.words(error) }
        if queue.isEmpty, !dropped.queue.isEmpty {
            bound.merge(dropped.bound) { now, _ in now }
            (queue, hold) = (dropped.queue, .access)
        }
        await signedIn()
        return nil
    }

    /// Someone who tapped Send and then did not want to sign in did not want to send.
    private func callOff() {
        guard account == .signedOut, hold == .access else { return }
        dropped = (queue, bound.filter { b in queue.contains { $0.lastPathComponent == b.key } })
        release(queue)
        (queue, hold) = ([], nil)
    }

    private func signedIn() async {
        let was = person ?? account.email, waited = account.email != nil
        (problem, dropped, stopped) = (nil, ([], [:]), false)
        await readAccount()
        if let was, !was.isEmpty, was != account.email {        // somebody else: the choices were not theirs
            (house, pick, sites) = (nil, nil, [])
            let ids = queue.map(\.lastPathComponent).filter { waited || bound[$0] != nil }
            bound = Dictionary(uniqueKeysWithValues: ids.map { ($0, Self.ask) })
        }
        person = account.email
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

    /// For a screen that names the houses. That the catalog is out of reach is said when something is to be sent.
    func readHouses() async {
        guard account.ready, !going else { return }
        do { try await readSites() } catch { if case .access? = error as? SendError { say(error) } }
    }

    /// Back in the app, maybe from the page where this phone can be let in.
    private func maybeAllowed() { if case .notAllowed(_, _, _?) = account { Task { await checkAccess() } } }

    private func readSites() async throws {
        sites = try await uploader.sites()
        // Upload was tapped before anything was known of the houses.
        if !sites.isEmpty { for u in queue where bound[u.lastPathComponent] == nil { bound[u.lastPathComponent] = sites.count == 1 ? sites[0] : Self.ask } }
        problem = nil
        await readAccount()
        if let h = house, let same = shared(h), same != h { house = same }          // it has another name now
        readRooms()
    }

    // MARK: which house

    /// It as the catalog has it now; nil when it is not shared with the person, or no more.
    private func shared(_ s: Site) -> Site? { sites.first { $0.id == s.id } }

    /// What the person chose for new uploads, or the only one there is. It may be one that is no longer shared: nothing takes its place.
    private var wanted: Site? { pick ?? house ?? (sites.count == 1 ? sites[0] : nil) }
    /// Where Upload sends what has no house yet; nil: it asks.
    var target: Site? { wanted.flatMap { sites.isEmpty ? $0 : shared($0) } }
    /// Chosen, and no longer shared with the person.
    var gone: Site? { target == nil ? wanted : nil }
    /// The default is no longer shared with the person.
    var defaultGone: Bool { house.map { !sites.isEmpty && shared($0) == nil } ?? false }

    /// The house that one goes to, since Upload was tapped; nil when there is none yet, or it has to be asked.
    func house(of id: String) -> Site? { bound[id].flatMap { $0 == Self.ask ? nil : shared($0) ?? $0 } }
    /// Those that wait for the person to say which house.
    var undecided: [URL] { queue.filter { u in bound[u.lastPathComponent].map { shared($0) == nil } ?? true } }

    /// For new uploads from now on. What Upload was tapped for before keeps its house.
    func setDefault(_ s: Site?) {
        house = s
        rooms = [:]
        readRooms()
    }

    /// On the upload screen: for what waits for an answer, else for what is sent while the list is open. The default stays.
    func choose(_ s: Site) {
        guard hold == .house else { pick = s; return }
        if target == nil { pick = s }
        for u in undecided { bound[u.lastPathComponent] = s }
        go()
    }

    /// Another house for one that did not get to its own.
    func choose(_ s: Site, for id: String) { if !isQueued(id) { bound[id] = s } }

    private func release(_ urls: [URL]) { urls.forEach { bound[$0.lastPathComponent] = nil } }

    private func readRooms() {
        guard let t = house ?? (sites.count == 1 ? sites[0] : nil), shared(t) != nil else { return }
        Task { if let r = try? await uploader.rooms(t.id), t.id == (house ?? sites.first)?.id { rooms = r } }
    }

    private func keepHouse() {
        let d = phone.defaults
        if house == nil { rooms = [:] }
        d.set(house?.id, forKey: "house.id"); d.set(house?.name, forKey: "house.name")
    }

    private func keep(_ v: some Encodable, _ key: String) { phone.defaults.set(try? JSONEncoder().encode(v), forKey: key) }
    private static func kept<T: Decodable>(_ d: UserDefaults, _ key: String) -> T? { (d.object(forKey: key) as? Data).flatMap { try? JSONDecoder().decode(T.self, from: $0) } }

    /// Forgets the sign-in on this phone, and which house is the default. Sessions, and what is known to be sent, stay,
    /// and the houses of what waited, for when the same person signs in again.
    func signOut() {
        let meant = bound
        stop()
        bound = meant
        (house, pick, sites) = (nil, nil, [])
        Task {
            do { try await iap.signOut(); problem = nil } catch { say(error) }
            await readAccount()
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
        case .notAllowed(let p, let page): account = .notAllowed(email: account.email ?? "", pattern: p.split(separator: ":").dropLast().joined(separator: ":") + ":*", page: page); problem = nil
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
        if bound[id] == nil, let site = s.site { bound[id] = Site(id: site, name: s.house ?? "") }         // where the first one is
        add([session])
    }

    private func add(_ new: [URL]) {
        let new = new.filter { ids.contains($0.lastPathComponent) }         // not one that was just deleted
        guard !new.isEmpty else { return }
        if hold == .restart { (queue, hold) = ([], nil) }
        if queue.isEmpty { done = 0 }
        for u in new where failed(u.lastPathComponent) != nil { log.set(u.lastPathComponent, nil) }
        for u in new where bound[u.lastPathComponent] == nil { bound[u.lastPathComponent] = wanted ?? (sites.isEmpty ? nil : Self.ask) }
        queue += new.filter { !queue.contains($0) }
        goOn()
    }

    func goOn() {
        stopped = false
        if let run, !run.isCancelled { return tryNow() }        // one that was stopped and has not ended yet sends nothing more: go() starts another after it
        if hold == .restart { hold = nil }
        switch account {
        case .signedOut, .ended: hold = .access; signIn()
        default: go()
        }
    }

    /// What was stopped has no house any more: the next tap on Upload is a new choice.
    func stop() {
        release(queue)
        if going, let u = queue.first { failed(u.lastPathComponent, "Stopped.") }
        (queue, hold, stopped, again) = ([], nil, false, false)
        run?.cancel()
    }

    func tryNow() { nap?.cancel() }

    private var mayUpload: Bool { wifi || !Setting.wifiOnly.isOn(in: phone.defaults) }

    /// The network, or what the person wants of it. Work waits and goes on; the queue stays as it is.
    func networkChanged(up: Bool = true) {
        if going, !mayUpload, let run {
            (hold, again) = (.wifi, true)                   // go() starts another, which waits
            run.cancel()
        } else if up || !mayUpload { tryNow() }
    }

    /// Until something changes: tryNow.
    private func rest(_ seconds: Double) async {
        let t = Task { _ = try? await Task.sleep(for: .seconds(seconds)) }
        nap = t
        await withTaskCancellationHandler { await t.value } onCancel: { t.cancel() }
        nap = nil
    }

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
        hold = mayUpload ? nil : .wifi
        run = Task {
            await work()
            run = nil
            if again { again = false; go() }
        }
    }

    private func work() async {
        phone.stayAwake(true)
        // Half a minute to go on with after leaving the app. Then iOS halts it, and it goes on when the app is opened again.
        let background = Background(phone) { [weak self] in self?.paused($0) } back: { [weak self] in self?.tryNow() }
        defer { phone.stayAwake(false); background.end() }
        var known = false, tries = 0, stubborn: String?, refused = false
        while let next = queue.first, !Task.isCancelled {
            let id = next.lastPathComponent
            // Which house is asked before that, as the catalog's answer is small.
            if !mayUpload, bound[id].flatMap(shared) != nil {
                hold = .wifi
                phone.stayAwake(false)
                await rest(3600)
                phone.stayAwake(!Task.isCancelled)
                (known, tries) = (false, 0)
                continue
            }
            do {
                if !known { try await readSites(); known = true }
                try Task.checkCancellation()
                if sent(id) != nil { try await find(id) }
                if sent(id)?.away == true { queue.removeAll { $0 == next }; release([next]); continue }
                guard let site = bound[id].flatMap(shared) else {
                    if sites.isEmpty { throw SendError.tryAgain("The catalog has no houses yet.") }
                    hold = .house
                    stopped = !looking
                    return
                }
                let old = sent(id)
                if let old, old.site == nil || old.site == site.id {            // again, and only if that is still needed; in another house it is
                    (hold, step) = (nil, .packing(0))
                    let read = try await uploader.reading(old.id, patient: true)
                    note(id, old, read)
                    guard sent(id)?.lost == true else { queue.removeAll { $0 == next }; release([next]); continue }
                }
                guard mayUpload else { continue }
                (hold, step) = (nil, .packing(0))
                var s = try await uploader.send(next, site: site.id, name: names.name(id), attempt: old.map { ($0.attempt ?? 1) + 1 } ?? 1) { p in Task { @MainActor in if self.isSending(id) { self.step = p; self.askOnce(p, next) } } }
                if let old, old.id == s.id, s.lost { throw SendError.refused("The catalog still has only the damaged file.") }        // it takes no second copy of one that was moved
                s.house = sites.first { $0.id == s.site }?.name
                log.set(id, .sent(s, at: Date()))
                queue.removeAll { $0 == next }
                release([next])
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
                let pause = times.pauses[min(tries, times.pauses.count - 1)]
                await rest(pause)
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
            guard await phone.mayAskToNotify() else { return }
            let long = await Task.detached { ((try? Finalizer.files(in: dir)) ?? []).reduce(0) { $0 + $1.bytes } > Int64(CaptureSettings.Upload.partBytes) }.value
            guard more || long, looking else { asked = false; return }
            await phone.askToNotify()
        }
    }

    /// iOS is about to halt the app. `then` has to be called, or iOS ends it.
    private func paused(_ then: @escaping @MainActor () -> Void) {
        guard !queue.isEmpty, hold != .walk else { return then() }
        phone.notify("\(hold == .wifi ? "Upload is waiting for Wi-Fi." : "Upload paused.") \(left). Open Room Capture to continue.", then: then)
    }

    @MainActor private final class Background {
        private let phone: Phone
        private var release: (@MainActor () -> Void)?
        private var seen: NSObjectProtocol?
        private let halted: (@escaping @MainActor () -> Void) -> Void
        init(_ phone: Phone, halted: @escaping (@escaping @MainActor () -> Void) -> Void, back: @escaping @MainActor () -> Void) {
            (self.phone, self.halted) = (phone, halted)
            begin()
            seen = NotificationCenter.default.addObserver(forName: phone.back, object: nil, queue: .main) { [weak self] _ in
                MainActor.assumeIsolated {
                    phone.unnotify()
                    self?.begin()
                    back()
                }
            }
        }
        private func begin() {
            guard release == nil else { return }
            release = phone.time("send") { [weak self] in self?.halted { self?.letGo() } }
        }
        private func letGo() { release?(); release = nil }
        func end() { if let seen { NotificationCenter.default.removeObserver(seen) }; seen = nil; letGo() }
    }

    // MARK: deleting what the catalog has

    private func note(_ id: String, _ asked: Sent, _ read: Reading) {
        guard var s = sent(id), s.id == asked.id, s.read != read else { return }
        s.read = read
        keep(id, s)
    }

    /// Where it is now: somebody may have moved it to another house since. If it is to be sent again, that is then where it goes.
    private func find(_ id: String, patient: Bool = true) async throws {
        guard let asked = sent(id) else { return }
        let now = try await uploader.held(asked.id, patient: patient)
        guard var s = sent(id), s.id == asked.id else { return }
        if let now {
            let name = sites.first { $0.id == now.site }?.name
            if let was = s.site, was != now.site {
                (s.moved, s.house) = (nil, nil)
                if bound[id]?.id == was { bound[id] = Site(id: now.site, name: name ?? "") }
            }
            (s.site, s.house, s.away) = (now.site, name ?? s.house, nil)
        } else if sites.contains(where: { $0.id == s.site }) { s.away = true }          // else its house itself is not shared any more, and it may still be there
        if s != sent(id) { keep(id, s) }
    }

    /// Asks the catalog where those are that it has, and whether it can read them where it has not said so yet. No answer changes nothing.
    func lookAtSent() async {
        guard account.ready else { return }
        for id in ids where !isSending(id) {
            try? await find(id, patient: false)
            guard let s = sent(id), s.away != true, s.read != .whole, !isSending(id) else { continue }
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
        let dir = phone.sessions.appendingPathComponent(id)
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

    /// Those that the catalog confirms once more, right now: what `chosen` was said to be may be long ago. Gives what to say of the others.
    func deleteUploaded(_ chosen: [String]) async -> String? {
        guard let now = await confirmed() else { return "Couldn\u{2019}t check with the catalog, so nothing was deleted." }
        let gone = chosen.filter(now.contains), stay = chosen.count - gone.count
        if !gone.isEmpty { remove(gone, check: false) }
        return stay == 0 ? nil : "\(gone.isEmpty ? "Nothing was deleted. " : "")\(stay == 1 ? "1 capture was" : "\(stay) captures were") kept, because the catalog didn\u{2019}t confirm a complete, readable copy."
    }

    private func remove(_ chosen: [String], check: Bool) {
        finishDeletion()                                // one way back at a time: the one before goes for good
        let ids = trash.take(chosen.filter { !isQueued($0) })
        guard !ids.isEmpty else { refresh(); return show(.failed, chosen) }
        let queued = queue.map(\.lastPathComponent).filter(ids.contains)
        queue.removeAll { ids.contains($0.lastPathComponent) }
        dropped.queue.removeAll { ids.contains($0.lastPathComponent) }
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
        if !d.queued.isEmpty, queue.isEmpty || hold == .restart { queue += d.queued.map(phone.sessions.appendingPathComponent); hold = .restart }
        refresh()
    }

    /// The time is up, the page was closed, the app was left, or another one is deleted.
    func finishDeletion() {
        clock?.cancel()
        bar = nil
        guard let d = deletion else { return }
        deletion = nil
        // Leaving the app gives a few seconds. What is not done by then is done at the next start.
        var over: @MainActor () -> Void = {}
        let end = phone.time("delete") { over() }
        over = { end?() }
        Task {
            let bad = trash.restore(await d.check?.value ?? [])
            let gone = d.ids.filter { !bad.contains($0) }
            if !bad.isEmpty { refresh() }
            await clear(gone)
            end?()
        }
    }

    private func clear(_ ids: [String]) async {
        ids.forEach { bound[$0] = nil; log.set($0, nil); if names.given[$0] != nil { names.set($0, nil) }; if names.made[$0] != nil { names.make($0, nil) } }
        let trash = trash, exports = phone.exports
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
        let shown = phone.slowReader ? 20 : kind == .deleted ? times.undo : times.kept
        clock = Task { if (try? await Task.sleep(for: .seconds(shown))) != nil, bar?.id == b.id { finishDeletion() } }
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
            g.addTask { [times] in try? await Task.sleep(for: .seconds(times.answer)); return nil }
            defer { g.cancelAll() }
            return await g.next().flatMap { $0 } ?? []
        }
    }
}
