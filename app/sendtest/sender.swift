// The whole of Sender, without a screen: signing in, sending, stopping, going on, and above all deleting. A capture on the phone may be
// the only one, so every scenario ends with a look at the folders: what was not deleted by a tap has to be there, file by file.
import CryptoKit
import Foundation
@testable import Core

/// Settings that no file of this Mac hears of.
final class MemoryDefaults: UserDefaults, @unchecked Sendable {
    private let lock = NSLock()
    private var all: [String: Any]
    init(_ all: [String: Any]) { self.all = all; super.init(suiteName: nil)! }
    var copy: MemoryDefaults { MemoryDefaults(lock.withLock { all }) }
    override func object(forKey k: String) -> Any? { lock.withLock { all[k] } }
    override func set(_ v: Any?, forKey k: String) { lock.withLock { all[k] = v } }
    override func set(_ v: Bool, forKey k: String) { set(v as Any?, forKey: k) }
    override func bool(forKey k: String) -> Bool { object(forKey: k) as? Bool ?? false }
    override func string(forKey k: String) -> String? { object(forKey: k) as? String }
    override func stringArray(forKey k: String) -> [String]? { object(forKey: k) as? [String] }
    override func dictionary(forKey k: String) -> [String: Any]? { object(forKey: k) as? [String: Any] }
}

/// A phone that does what it is told. It stands in for iPhone.swift.
@MainActor final class TestPhone: Phone {
    enum Person { case registers, cancels, closes, copies }
    var person = Person.registers
    let base: URL
    let store: CredentialStore, defaults: UserDefaults
    let left = Notification.Name("left-\(UUID().uuidString)"), back = Notification.Name("back-\(UUID().uuidString)")
    var sessions: URL { base.appendingPathComponent("sessions") }
    var support: URL { base.appendingPathComponent("support") }
    var exports: URL { base.appendingPathComponent("exports") }
    var slowReader = false, refuses = false, code = ""        // refuses: no time after leaving
    private(set) var pages = 0, asked = 0, awake = false, notes: [String] = [], running = 0, times = 0
    private var over: [String: @MainActor () -> Void] = [:]

    init(_ base: URL, _ store: CredentialStore, _ defaults: MemoryDefaults = MemoryDefaults([:])) { (self.base, self.store, self.defaults) = (base, store, defaults) }

    private var network: (@MainActor (Bool, Bool) -> Void)?
    var wifi = true { didSet { network?(true, wifi) } }              // else cellular
    func watchNetwork(_ changed: @escaping @MainActor (Bool, Bool) -> Void) { network = changed; changed(true, wifi) }
    func open(_ page: URL, closed: @escaping () -> Void) {
        pages += 1
        let person = person
        _ = Task {
            switch person {
            case .closes: closed()
            case .cancels:
                let q = URLComponents(url: page, resolvingAgainstBaseURL: false)!.queryItems!, of = { (n: String) in q.first { $0.name == n }!.value! }
                _ = try await URLSession.shared.data(from: URL(string: "http://127.0.0.1:\(of("port"))/callback?error=access_denied&state=\(of("state"))")!)
            case .copies: code = try await approve(page).0.firstMatch(of: #/id="login-code">([^<]+)</#).map { String($0.1) } ?? ""
            case .registers: _ = try await URLSession.shared.data(from: URL(string: try await approve(page).1.value(forHTTPHeaderField: "Location")!)!)
            }
        }
    }
    func closePage() {}
    func stayAwake(_ on: Bool) { awake = on }
    func title(_ dir: URL, house: [String: [String]]) async throws -> Title { Title(room: "Office") }
    func time(_ name: String, over: @escaping @MainActor () -> Void) -> (@MainActor () -> Void)? {
        times += 1
        if refuses { return nil }
        running += 1; self.over[name] = over
        var ended = false
        return { if !ended { ended = true; self.running -= 1 } }
    }
    func mayAskToNotify() async -> Bool { asked == 0 }
    func askToNotify() async { asked += 1 }
    func notify(_ text: String, then: @escaping @MainActor () -> Void) { notes.append(text); then() }
    func unnotify() { notes = [] }

    /// The app is left; `long`: until iOS halts it.
    func leave(long: Bool = false) { NotificationCenter.default.post(name: left, object: nil); if long { over["send"]?() } }
    func comeBack() { NotificationCenter.default.post(name: back, object: nil) }
    func forget() { try? FileManager.default.removeItem(at: base) }
}

/// The app after an installation, with three captures.
@MainActor final class App {
    static let photo1 = "2030-01-01_100000-photo", photo3 = "2030-01-03_091500-photo", walk = "2030-01-02_113000-walk"
    static var times = Sender.Times(retries: [0.05], pauses: [0.1], undo: 0.6, kept: 0.6, answer: 20, title: 20, naming: .high)
    private static var dirs = 0
    private(set) var phone: TestPhone, sender: Sender
    let before: [String: String]

    init(_ capture: URL, _ settings: String = "") async throws {
        try await control("reset=1"); if !settings.isEmpty { try await control(settings) }
        phone = TestPhone(Self.dir(), MemoryStore())
        try FileManager.default.createDirectory(at: phone.sessions, withIntermediateDirectories: true)
        for id in [Self.photo1, Self.photo3, Self.walk] {
            let to = phone.sessions.appendingPathComponent(id)
            try FileManager.default.copyItem(at: capture, to: to)
            try Data(id.utf8).write(to: to.appendingPathComponent("own.txt"))
        }
        before = Self.hashes(phone.sessions)
        sender = Sender(phone: phone, config: config, times: Self.times)
        sender.looking = true
    }
    private static func dir() -> URL { dirs += 1; return FileManager.default.temporaryDirectory.appendingPathComponent("sender-\(ProcessInfo.processInfo.processIdentifier)-\(dirs)") }

    /// iOS ended the app, and it is opened again. The old one lives on in here, so the folders and the settings are taken away from it.
    func restart(_ meanwhile: (TestPhone) throws -> Void = { _ in }) throws {
        let old = (phone, sender), new = TestPhone(Self.dir(), old.0.store, (old.0.defaults as! MemoryDefaults).copy)
        try FileManager.default.moveItem(at: old.0.base, to: new.base)
        old.1.stop(); old.0.forget()
        try meanwhile(new)
        new.wifi = old.0.wifi
        (phone, sender) = (new, Sender(phone: new, config: config, times: Self.times))
        sender.looking = true
    }
    func dir(_ id: String) -> URL { phone.sessions.appendingPathComponent(id) }
    func send(_ ids: String...) { sender.send(ids.map(dir)) }
    func sendAll() { sender.send(sender.ids.map(dir)) }
    func signIn() async { sender.signIn(); await until("signed in") { self.sender.account.ready && !self.sender.signingIn } }
    var kept: [String] { sender.ids.sorted() }

    private static func hashes(_ d: URL) -> [String: String] {
        var out: [String: String] = [:]
        for id in (try? FileManager.default.contentsOfDirectory(atPath: d.path)) ?? [] {
            var h = SHA256()
            for f in (try? Finalizer.files(in: d.appendingPathComponent(id))) ?? [] where f.name != "preview.jpg" { h.update(data: Data(f.name.utf8)); h.update(data: (try? Data(contentsOf: d.appendingPathComponent(id).appendingPathComponent(f.name))) ?? Data()) }
            out[id] = h.finalize().description
        }
        return out
    }
    /// The end of a scenario: these are on the phone, whole, and nothing else.
    func end(_ left: [String], line: Int = #line) {
        let now = Self.hashes(phone.sessions)
        check("on the phone at the end: \(left.count), as they were", now == before.filter { left.contains($0.key) } && Set(sender.ids) == Set(left), "line \(line): \(now.keys.sorted()) \(sender.ids)")
        sender.stop(); phone.forget()
    }
}

/// Waits for it, no longer than needed.
@MainActor func until(_ what: String, _ seconds: Double = 30, line: Int = #line, _ yes: @MainActor () async -> Bool) async {
    let end = Date().addingTimeInterval(seconds)
    while await !yes() { if Date() > end { return check(what, false, "line \(line): not within \(seconds) s") }; try? await Task.sleep(for: .milliseconds(5)) }
    check(what, true)
}
/// Waits until the catalog is done with every request that reached it, also with one that the app broke off.
@MainActor func idle(line: Int = #line) async {
    await until("the catalog is done with what reached it", line: line) { (try? await control().busy) == 0 }
}
@MainActor func codes() async throws -> [String] { try await control().entities.map(\.code).filter { $0.hasPrefix("CP") } }

@MainActor func testSender(_ capture: URL) async throws {
    let (photo1, photo3, walk) = (App.photo1, App.photo3, App.walk), all = [photo1, walk, photo3]

    print("the app: signing in on the way to sending")
    do {
        let a = try await App(capture)
        a.phone.person = .cancels
        a.send(walk)
        await until("Cancel on the page: nothing is sent, and nothing waits") { !a.sender.signingIn && a.sender.account == .signedOut && a.sender.queue.isEmpty && a.sender.hold == nil && a.sender.problem == nil && a.phone.pages == 1 }
        a.phone.person = .closes
        a.send(walk)
        await until("the page closed: it says so") { !a.sender.signingIn && a.sender.problem == "Sign-in wasn\u{2019}t finished." && a.sender.queue.isEmpty }
        a.phone.person = .copies
        let code = a.sender.startCode()
        a.sender.openCodePage(code)
        await until("the page shows a code") { !a.phone.code.isEmpty }
        let wrong = await a.sender.finishCode(a.sender.startCode(), a.phone.code)
        check("a code of another sign-in is refused, in words", wrong == "The code was already used or has expired." && a.sender.account == .signedOut, wrong ?? "nil")
        a.phone.code = ""
        let second = a.sender.startCode(); a.sender.openCodePage(second)
        await until("another code") { !a.phone.code.isEmpty }
        let ok = await a.sender.finishCode(second, " \(a.phone.code)\n")
        check("a copied code signs in", ok == nil && a.sender.account == .signedIn(email: "you@example.com") && a.sender.expires != nil, ok ?? "")
        await until("and what was asked for before goes on") { a.sender.sent(walk)?.code == "CP-1" && a.sender.queue.isEmpty }
        check("only that one", a.sender.notSent == 2 && a.sender.left == "2 not uploaded" && a.sender.done == 1)
        try a.restart()
        await until("the sign-in and what was sent outlive a restart") { a.sender.account.ready && a.sender.sent(walk)?.code == "CP-1" && a.sender.notSent == 2 && a.sender.hold == nil }
        a.sender.signOut()
        await until("signing out forgets the account, not what was sent") { a.sender.account == .signedOut && a.sender.sent(walk)?.code == "CP-1" }
        let store = a.phone.store as! MemoryStore, pages = a.phone.pages
        store.broken = true
        a.sender.signIn()
        await until("a Keychain that takes nothing is found out before the page opens") { !a.sender.signingIn && a.sender.problem == "The iPhone was locked." && a.phone.pages == pages }
        a.end(all)
    }

    print("the app: a catalog that is down")
    do {
        let a = try await App(capture)
        a.sender.looking = false
        try await control("down=2")
        a.sendAll()                         // signs in on the way, and has to wait right after
        await until("it waits, and says why") { a.sender.hold == .catalog("The catalog isn\u{2019}t responding (503).") }
        check("all of them wait", all.allSatisfy(a.sender.isQueued) && !a.sender.going && a.sender.notSent == 3)
        try await control("down=0")
        await until("they go on by themselves") { a.sender.notSent == 0 && a.sender.queue.isEmpty }
        check("each once", try await codes() == ["CP-1", "CP-2", "CP-3"])
        check("the phone was kept awake for it, and is not any more", !a.phone.awake)
        await until("no time after leaving is left open") { a.phone.running == 0 }
        a.end(all)
    }

    print("the app: signed in, but without a grant")
    do {
        let a = try await App(capture, "allow=0")
        a.send(walk)
        await until("the row says what is missing, and it waits") { a.sender.account == .notAllowed(email: "you@example.com", pattern: "agent:user:you@example.com:iphone:room-capture:*") && a.sender.hold == .access && a.sender.isQueued(walk) }
        let no = await a.sender.checkAccess()
        check("asked again, still no", !no)
        try await control("allow=2")
        await a.sender.checkAccess()
        check("the person can allow it themselves: the page for that, and it still waits", a.sender.account == .notAllowed(email: "you@example.com", pattern: "agent:user:you@example.com:iphone:room-capture:*", page: config.issuer.appendingPathComponent("agents/7/sites")) && a.sender.isQueued(walk))
        try await control("allow=1")
        a.phone.comeBack()
        await until("back from the page it goes on by itself") { a.sender.sent(walk) != nil && a.sender.account.ready }
        a.end(all)
    }

    print("the app: the person may only view the house")
    do {
        let a = try await App(capture, "edit=0")
        a.send(walk)
        await until("the row says so, and the iPhone's access stays") { a.sender.failed(walk) == Uploader.viewOnly && a.sender.account.ready && a.sender.queue.isEmpty }
        try await control("edit=1")
        a.send(walk)
        await until("with edit access it can be tried again") { a.sender.sent(walk) != nil && a.sender.failed(walk) == nil }
        a.end(all)
    }

    print("the app: no house is shared with the person")
    do {
        let a = try await App(capture, "sites=0")
        a.send(walk)
        await until("it waits, says so, and the iPhone's access stays") { a.sender.hold == .catalog(Uploader.noHouse) && a.sender.account.ready && a.sender.isQueued(walk) }
        try await control("sites=1")
        await until("with a house it goes on by itself") { a.sender.sent(walk) != nil }
        a.end(all)
    }

    print("the app: closed in the middle, then the access ends")
    do {
        let a = try await App(capture)
        await a.signIn()
        try await control("speed=500000")
        a.sendAll()
        await until("on its way") { if case .sending(let p) = a.sender.step { p > 0.02 && a.sender.going } else { false } }
        check("it asks once whether it may tell", a.phone.asked == 1)
        try a.restart()
        check("after a restart they are offered, and none goes without a tap", a.sender.hold == .restart && a.sender.queue.count == 3 && a.sender.stopped == false && !a.sender.going && !a.sender.isQueued(walk))
        try await control("speed=0")
        await until("the new one has read the sign-in") { a.sender.account.ready }
        await idle()
        check("really none", try await codes().isEmpty && a.sender.notSent == 3 && !a.phone.awake && a.sender.hold == .restart)
        try await control("speed=500000")
        a.sender.goOn()
        await until("a tap goes on") { if case .sending(let p) = a.sender.step { p > 0.02 && a.sender.going } else { false } }
        try await control("revoke=1&speed=0")
        await until("the access ended: it says so, and all of them wait") { a.sender.account == .ended(email: "you@example.com") && a.sender.hold == .access && a.sender.queue.count >= 2 }
        let left = a.sender.queue.count
        check("the count is right", a.sender.notSent == left)
        a.sender.signIn()
        await until("signing in again goes on") { a.sender.notSent == 0 && a.sender.queue.isEmpty }
        check("no second copies", try await codes().count == 3)
        a.end(all)
    }

    print("the app: a walk comes first")
    do {
        let a = try await App(capture)
        await a.signIn()
        try await control("speed=500000")
        a.send(photo1, photo3)
        await until("on its way") { if case .sending(let p) = a.sender.step { p > 0.02 && a.sender.going } else { false } }
        a.sender.walk(true)
        check("it pauses at once", a.sender.hold == .walk && !a.sender.going && a.sender.queue.count == 2)
        try await control("speed=0")
        await until("what was on its way has ended") { !a.phone.awake }
        await idle()
        a.send(walk)
        check("nothing goes during the walk, not even what is asked for then", try await codes().isEmpty && a.sender.hold == .walk && a.sender.queue.count == 3 && !a.phone.awake)
        a.sender.walk(false)
        await until("after it they go on") { a.sender.notSent == 0 && a.sender.queue.isEmpty }
        a.end(all)
    }

    print("the app: left in the middle")
    do {
        let a = try await App(capture)
        await a.signIn()
        try await control("speed=500000")
        a.send(walk)
        await until("on its way") { if case .sending(let p) = a.sender.step { p > 0.02 && a.sender.going } else { false } }
        check("it has time to go on with", a.phone.running == 1)
        a.phone.leave(long: true)
        check("halted: it says what is left, then gives the time back", a.phone.notes == ["Upload paused. 3 not uploaded. Open Room Capture to continue."] && a.phone.running == 0)
        a.phone.comeBack()
        check("back: the note goes, and there is time again", a.phone.notes.isEmpty && a.phone.running == 1)
        try await control("speed=0")
        await until("and it is sent") { a.sender.sent(walk)?.code == "CP-1" }
        a.end(all)
    }

    print("the app: left, and iOS refuses the time")
    do {
        let a = try await App(capture)
        await a.signIn()
        try await control("speed=500000")
        a.phone.refuses = true
        let asked = a.phone.times
        a.send(walk)
        await until("on its way") { if case .sending(let p) = a.sender.step { p > 0.02 && a.sender.going } else { false } }
        check("it asked, and got none", a.phone.times == asked + 1 && a.phone.running == 0)
        a.phone.leave(); a.phone.refuses = false; a.phone.comeBack()
        check("back: it asks again, and has time for when it is left again", a.phone.times == asked + 2 && a.phone.running == 1)
        a.phone.leave(long: true)
        check("then it is told before iOS halts it", a.phone.notes.count == 1 && a.phone.running == 0)
        a.phone.comeBack()
        try await control("speed=0")
        await until("and it is sent") { a.sender.sent(walk)?.code == "CP-1" && a.phone.running == 0 }
        a.end(all)
    }

    print("the app: stopped by hand, and one that cannot be sent")
    do {
        let a = try await App(capture)
        await a.signIn()
        try await control("speed=500000")
        a.send(photo1, walk)
        await until("on its way") { if case .sending(let p) = a.sender.step { p > 0.02 && a.sender.going } else { false } }
        check("one that waits to be sent cannot be deleted", a.sender.delete(walk) == false && a.sender.bar?.kind == .failed && a.sender.ids.count == 3)
        a.sender.stop()
        check("Stop: none waits, and the row says it", a.sender.queue.isEmpty && a.sender.failed(photo1) == "Stopped." && a.sender.failed(walk) == nil)
        try await control("speed=0")
        var first = true
        Uploader.fault = { z in if first { first = false; let h = try! FileHandle(forUpdating: z); try! h.truncate(atOffset: 1000); try! h.close() } }
        a.send(photo1, walk)
        await until("one that is refused does not stop the others") { a.sender.queue.isEmpty && a.sender.sent(walk) != nil }
        Uploader.fault = nil
        check("and says why", a.sender.failed(photo1)?.contains("nothing was uploaded") == true && a.sender.notSent == 2, a.sender.failed(photo1) ?? "nil")
        a.send(photo1)
        await until("it can be tried again") { a.sender.sent(photo1) != nil }
        a.end(all)
    }

    print("the app: Upload right after Stop")
    do {
        let a = try await App(capture)
        await a.signIn()
        try await control("speed=500000")
        a.send(photo1)
        await until("on its way") { if case .sending(let p) = a.sender.step { p > 0.02 && a.sender.going } else { false } }
        a.sender.stop()
        a.send(photo1, photo3)          // nothing awaited in between, so what was stopped has not ended yet
        try await control("speed=0")
        await until("both go") { a.sender.queue.isEmpty && a.sender.sent(photo1) != nil && a.sender.sent(photo3) != nil }
        a.end(all)
    }

    print("the app: names, deleting, and the way back")
    do {
        let a = try await App(capture)
        await until("the walk gets its name") { a.sender.names.name(walk) == "Office" && a.sender.unnamed.isEmpty }
        a.sender.rename(walk, "Bed and lamp")
        check("it goes at once, without a question", a.sender.delete(walk) && a.kept == [photo1, photo3] && a.sender.bar?.text == "Walk deleted" && a.sender.notSent == 2)
        a.sender.undo()
        check("Undo brings it back, with its name", a.kept == all && a.sender.names.name(walk) == "Bed and lamp" && a.sender.bar == nil)
        check("one goes, then another: the first is gone for good", a.sender.delete(photo1) && a.sender.delete(walk) && a.sender.bar?.ids == [walk])
        a.sender.undo()
        check("Undo is for the last one only", a.kept == [walk, photo3])
        _ = a.sender.delete(photo3)
        await until("the bar goes by itself, and with it the way back") { a.sender.bar == nil }
        a.sender.undo()
        check("too late for Undo", a.kept == [walk])
        await until("nothing stays behind") { (try? FileManager.default.contentsOfDirectory(atPath: a.phone.support.appendingPathComponent("deleted").path)) == [] }
        a.end([walk])
        let b = try await App(capture)
        _ = b.sender.delete(photo3)
        try b.restart()
        check("deleted, and the app closed: it does not come back", b.kept == [photo1, walk] && b.sender.bar == nil)
        b.phone.person = .registers
        await b.signIn(); try await control("down=1"); b.sendAll()
        await until("two wait") { if case .catalog? = b.sender.hold { true } else { false } }
        try b.restart()
        check("one that waited since before a restart can be deleted", b.sender.delete(walk) && b.sender.queue.map(\.lastPathComponent) == [photo1])
        b.sender.undo()
        check("and waits again after Undo", b.sender.hold == .restart && Set(b.sender.queue.map(\.lastPathComponent)) == [photo1, walk])
        b.end([photo1, walk])
    }

    print("the app: deleting what the catalog has")
    do {
        let a = try await App(capture)
        await a.signIn(); a.send(photo1, walk)
        await until("two are there") { a.sender.notSent == 1 && a.sender.queue.isEmpty }
        let one = await a.sender.confirmed()
        check("the catalog has them whole; the third is not among them", one.map(Set.init) == [photo1, walk])
        try await control("delete=CP-1")
        let gone = await a.sender.confirmed()
        check("one deleted there is not offered", gone == [walk], "\(gone ?? [])")
        try await control("fail=CP-2")
        let nothing = await a.sender.confirmed()
        check("nor one it gives no clear answer about", nothing == [])
        try await control("down=1")
        let none = await a.sender.confirmed(), said = await a.sender.deleteUploaded([photo1, walk])
        check("nor anything while it cannot be asked", none == nil && said == "Couldn\u{2019}t check with the catalog, so nothing was deleted." && a.kept == all)
        try await control("down=0&good=CP-2")
        try Data("x".utf8).write(to: a.dir(walk).appendingPathComponent("new.txt"))
        let changed = await a.sender.confirmed()
        check("nor one that is no longer what was sent", changed == [])
        try FileManager.default.removeItem(at: a.dir(walk).appendingPathComponent("new.txt"))
        let part = await a.sender.deleteUploaded([photo1, walk])
        check("those it has go, the others stay", a.kept == [photo1, photo3] && part == "1 capture was kept, because the catalog didn\u{2019}t confirm a complete, readable copy." && a.sender.bar?.text == "Walk deleted", part ?? "nil")
        a.sender.undo()
        check("Undo brings back what was named, with what is known of it", a.kept == all && a.sender.sent(walk)?.code == "CP-2")
        a.sender.signOut()
        await until("signed out") { a.sender.account == .signedOut }
        let out = await a.sender.confirmed()
        check("signed out, nothing is confirmed", out == nil)
        a.end(all)
    }

    print("the app: what the catalog cannot read")
    do {
        let a = try await App(capture)
        await a.signIn(); a.send(photo1); await until("CP-1") { a.sender.sent(photo1) != nil }
        a.send(walk); await until("CP-2") { a.sender.sent(walk) != nil }
        a.send(photo3); await until("CP-3") { a.sender.sent(photo3)?.code == "CP-3" && a.sender.queue.isEmpty }
        try await control("unread=CP-1")
        let two = await a.sender.confirmed()
        check("it is found out, and to be sent again", two.map(Set.init) == [walk, photo3] && a.sender.lost == 1 && a.sender.left == "1 to upload again")
        try await control("unread=CP-3")
        let said = await a.sender.deleteUploaded([photo3])
        check("one that turned bad since the page was opened is not deleted", said == "Nothing was deleted. 1 capture was kept, because the catalog didn\u{2019}t confirm a complete, readable copy." && a.kept == all && a.sender.lost == 2, said ?? "nil")
        check("one known to be unreadable stays when it is swiped away", !a.sender.delete(photo3) && a.kept == all && a.sender.bar?.text == "Not deleted. The catalog can\u{2019}t read this photo.")
        await until("the bar goes by itself") { a.sender.bar == nil }
        check("and it is still there", a.kept == all)
        try await control("good=CP-3")
        a.sender.sendAgain(a.dir(photo3))
        await until("it can be read after all: nothing is sent") { a.sender.queue.isEmpty && a.sender.sent(photo3)?.lost == false }
        check("no new record", try await codes().count == 3)
        try await control("down=1")
        a.sender.sendAgain(a.dir(photo1))
        await until("it waits") { if case .catalog? = a.sender.hold { true } else { false } }
        try a.restart()
        check("still wanted after a restart", a.sender.hold == .restart && a.sender.queue.map(\.lastPathComponent) == [photo1])
        try await control("down=0")
        a.sender.goOn()
        await until("sent again, as a record of its own") { a.sender.sent(photo1)?.code == "CP-4" && a.sender.lost == 0 && a.sender.queue.isEmpty }
        check("beside the first one", try await codes() == ["CP-1", "CP-2", "CP-3", "CP-4"])

        // It turns bad there without the phone knowing: found out after the row has gone.
        try await control("unread=CP-2")
        check("the row goes at once", a.sender.delete(walk) && !a.kept.contains(walk))
        await until("and comes back") { a.kept == all && a.sender.bar?.kind == .kept && a.sender.bar?.text == "Not deleted. The catalog can\u{2019}t read this walk." && a.sender.lost == 1 }
        a.sender.deleteAnyway()
        check("Delete anyway deletes", !a.kept.contains(walk) && a.sender.bar?.text == "Walk deleted")
        a.sender.undo()
        check("and has its Undo", a.kept == all && a.sender.lost == 1)
        try await control("unread=CP-4")
        _ = a.sender.delete(photo1); a.sender.finishDeletion()
        await until("also when the page is closed at once") { a.kept == all && a.sender.lost == 2 }
        try await control("unread=CP-3")
        _ = a.sender.delete(photo3); a.phone.leave()
        await until("or the app is left") { a.kept == all && a.sender.lost == 3 }
        a.phone.comeBack()
        try await control("good=CP-3"); await a.sender.lookAtSent()
        check("asked again when the list opens", a.sender.lost == 2 && a.sender.sent(photo3)?.read == .whole)
        try await control("down=1")
        check("it cannot be asked: the deletion goes on", a.sender.delete(photo3))
        await until("for good") { a.sender.bar == nil && a.sender.sent(photo3) == nil }
        a.end([photo1, walk])
    }

    print("the app: what the catalog has only in part")
    do {
        let a = try await App(capture)
        await a.signIn(); a.send(walk); await until("CP-1") { a.sender.sent(walk) != nil }
        try await control("part=CP-1")
        await a.sender.lookAtSent()
        let ok = await a.sender.confirmed()
        check("it is not confirmed, and another zip would be the same", ok == [] && a.sender.sent(walk)?.read == .part && a.sender.lost == 0)
        a.sender.sendAgain(a.dir(walk))
        check("so it is not sent again", a.sender.queue.isEmpty)
        check("swiped away, it stays", !a.sender.delete(walk) && a.sender.bar?.text == "Not deleted. The catalog can\u{2019}t read all of this walk.")
        a.end(all)
    }

    print("the app: moved to another house in the catalog")
    do {
        let a = try await App(capture)
        await a.signIn(); a.send(photo1); await until("CP-1") { a.sender.sent(photo1) != nil }
        a.send(walk); await until("CP-2") { a.sender.sent(walk) != nil && a.sender.queue.isEmpty }
        try await control("move=CP-1"); await a.sender.lookAtSent()
        let hidden = a.sender.sent(photo1)
        check("to one that is not shared with the person: the row says so, and the other stays as it was", hidden?.away == true && hidden?.code == "CP-1" && a.sender.sent(walk)?.away == nil && a.sender.sent(walk)?.house == "Example House")
        let sure = await a.sender.confirmed()
        check("it is still sent, but not confirmed", a.sender.notSent == 1 && a.sender.lost == 0 && sure == [walk])
        try await control("sites=2"); await a.sender.readHouses(); await a.sender.lookAtSent()
        check("shared now: the row names the new house", a.sender.sent(photo1)?.site == "site_b" && a.sender.sent(photo1)?.house == "Example Cabin" && a.sender.sent(photo1)?.away == nil && a.sender.sent(photo1)?.moved == nil)

        // The phone still takes the walk to be in the old house when Upload again is tapped.
        try await control("unread=CP-2"); _ = await a.sender.confirmed()
        try await control("move=CP-2")
        check("the phone does not know of the move yet", a.sender.sent(walk)?.lost == true && a.sender.sent(walk)?.site == "site_a")
        a.sender.sendAgain(a.dir(walk))
        await until("the same file is not taken twice, and the row says why") { a.sender.queue.isEmpty && a.sender.sent(walk)?.why == "The catalog still has only the damaged file." }
        check("it stays to be sent again", try await codes() == ["CP-1", "CP-2"] && a.sender.lost == 1)
        let more = a.dir(walk).appendingPathComponent("new.txt")
        try Data("x".utf8).write(to: more)
        a.sender.sendAgain(a.dir(walk))
        await until("another file goes") { a.sender.queue.isEmpty && a.sender.sent(walk)?.code == "CP-3" }
        check("to the house that the walk is in now", a.sender.sent(walk)?.site == "site_b" && a.sender.sent(walk)?.house == "Example Cabin" && a.sender.sent(walk)?.lost == false)
        try FileManager.default.removeItem(at: more)

        // Out of the person's sight, and nobody told the phone.
        try await control("unread=CP-3"); _ = await a.sender.confirmed()
        a.sender.choose(a.sender.sites.first { $0.id == "site_a" }!)
        a.send(photo3); await until("CP-4") { a.sender.sent(photo3)?.site == "site_a" && a.sender.queue.isEmpty }
        try await control("unread=CP-4"); _ = await a.sender.confirmed()
        try await control("move=CP-4&sites=1")
        a.sender.sendAgain(a.dir(photo3))
        await until("one that is out of sight is not sent to the old house") { a.sender.queue.isEmpty && a.sender.sent(photo3)?.away == true && a.sender.house(of: photo3) == nil }
        check("nothing new", try await codes() == ["CP-1", "CP-2", "CP-3", "CP-4"])
        // As on a phone that never heard of having sent it.
        try a.restart { try FileManager.default.removeItem(at: $0.support.appendingPathComponent("sent.json")) }
        await until("signed in") { a.sender.account.ready }
        a.send(photo3)
        await until("it is not said to be deleted") { a.sender.queue.isEmpty && a.sender.failed(photo3) == Uploader.elsewhere }
        a.end(all)
    }

    // The rule of all of these: a capture goes to the house that was chosen for it, or waits.
    func pick(_ a: App, _ id: String) { a.sender.choose(a.sender.sites.first { $0.id == id }!) }
    func byDefault(_ a: App, _ id: String?) { a.sender.setDefault(id.flatMap { id in a.sender.sites.first { $0.id == id } }) }

    print("the app: two houses, and no default")
    do {
        let a = try await App(capture)
        await a.signIn()
        check("one house: nothing to choose, and it is named", a.sender.target?.name == "Example House" && a.sender.house == nil)
        a.send(photo3); await until("no question") { a.sender.sent(photo3)?.site == "site_a" && a.sender.queue.isEmpty }
        check("the row can name it", a.sender.sent(photo3)?.house == "Example House")
        try await control("sites=2"); await a.sender.readHouses()
        check("a second one: none is taken", a.sender.sites.count == 2 && a.sender.target == nil && a.sender.gone == nil)
        a.sendAll()
        await until("it asks which") { a.sender.hold == .house && a.sender.undecided.count == 2 }
        try await control("sites=1"); a.sender.goOn()
        await until("one of the two goes: the other is not taken without an answer") { a.sender.sites.count == 1 && a.sender.hold == .house }
        byDefault(a, "site_a"); a.sender.goOn()
        await idle()
        check("nor by setting a default now", try await codes() == ["CP-1"] && a.sender.undecided.count == 2)
        byDefault(a, nil)
        try await control("sites=2"); await a.sender.readHouses()
        await until("both again") { a.sender.hold == .house && a.sender.sites.count == 2 }
        pick(a, "site_b")
        await until("the answer goes on, to that one") { a.sender.notSent == 0 && a.sender.queue.isEmpty }
        check("and says where they are", a.sender.sent(walk)?.site == "site_b" && a.sender.sent(walk)?.house == "Example Cabin" && a.sender.sent(photo3)?.site == "site_a" && a.sender.bound.isEmpty)
        check("it is for these uploads, not the default", a.sender.house == nil && a.sender.target?.id == "site_b")
        a.sender.looking = false; a.sender.looking = true
        check("and forgotten with the list", a.sender.target == nil)
        // As on a phone that never heard of having sent them.
        try a.restart { try FileManager.default.removeItem(at: $0.support.appendingPathComponent("sent.json")) }
        await until("signed in") { a.sender.account.ready }
        pick(a, "site_a"); a.sendAll()
        await until("they are found where they are") { a.sender.notSent == 0 && a.sender.queue.isEmpty }
        check("in the other house, and it says so", a.sender.sent(walk)?.moved == true && a.sender.sent(walk)?.house == "Example Cabin" && a.sender.sent(photo3)?.moved == nil)
        check("no second copies", try await codes() == ["CP-1", "CP-2", "CP-3"])
        a.end(all)
    }

    print("the app: a default house")
    do {
        let a = try await App(capture)
        await a.signIn(); byDefault(a, "site_a")
        try await control("sites=2"); await a.sender.readHouses()
        check("a new house: the default stays", a.sender.sites.count == 2 && a.sender.house?.id == "site_a" && a.sender.target?.id == "site_a")
        byDefault(a, "site_b"); try a.restart()
        check("it outlives a restart, and is named before the catalog is asked", a.sender.target?.name == "Example Cabin")
        await until("signed in") { a.sender.account.ready }
        try await control("down=1"); a.send(photo1)
        await until("it waits") { if case .catalog? = a.sender.hold { true } else { false } }
        byDefault(a, "site_a"); pick(a, "site_a"); a.send(walk)
        check("each has the house of its tap", a.sender.house(of: photo1)?.id == "site_b" && a.sender.house(of: walk)?.id == "site_a")
        try a.restart()
        await until("signed in") { a.sender.account.ready }
        check("also after a restart", a.sender.house(of: photo1)?.id == "site_b" && a.sender.house(of: walk)?.id == "site_a")
        try await control("down=0"); a.send(photo1); await until("a new tap on it does not change it") { a.sender.sent(photo1)?.site == "site_b" && a.sender.queue.isEmpty }
        a.send(walk); await until("the other goes to its own") { a.sender.sent(walk)?.site == "site_a" && a.sender.queue.isEmpty }

        try await control("edit=0"); a.send(photo3)
        await until("refused") { a.sender.failed(photo3) == Uploader.viewOnly && a.sender.queue.isEmpty }
        byDefault(a, "site_b"); try await control("edit=1"); a.sendAll()
        await until("tried again, it goes where it was meant to") { a.sender.sent(photo3)?.site == "site_a" && a.sender.queue.isEmpty }
        a.sender.signOut()
        await until("signing out forgets the houses") { a.sender.house == nil && a.sender.sites.isEmpty && a.sender.account == .signedOut }
        a.end(all)
    }

    print("the app: a failed or stopped one can get another house")
    do {
        let a = try await App(capture, "sites=2")
        await a.signIn(); byDefault(a, "site_a")
        try await control("edit=0"); a.send(photo1)
        await until("refused") { a.sender.failed(photo1) != nil }
        a.sender.choose(a.sender.sites.first { $0.id == "site_b" }!, for: photo1)
        try await control("edit=1&down=1"); a.send(photo1, walk)
        await until("it waits") { if case .catalog? = a.sender.hold { true } else { false } }
        a.sender.choose(a.sender.sites.first { $0.id == "site_a" }!, for: photo1)
        check("not while it is on its way", a.sender.house(of: photo1)?.id == "site_b")
        a.sender.stop()
        check("Stop forgets the house", a.sender.house(of: photo1) == nil && a.sender.house(of: walk) == nil)
        pick(a, "site_b"); try await control("down=0"); a.send(walk)
        await until("the next tap is a new choice") { a.sender.sent(walk)?.site == "site_b" }
        check("the default stays", a.sender.house?.id == "site_a")
        a.end(all)
    }

    print("the app: another person signs in")
    do {
        let a = try await App(capture, "sites=2")
        await a.signIn(); byDefault(a, "site_a")
        try await control("down=1"); a.send(walk, photo1)
        await until("they wait") { if case .catalog? = a.sender.hold { true } else { false } }
        a.sender.signOut(); await until("signed out") { a.sender.account == .signedOut }
        try await control("down=0"); await a.signIn()
        check("the same person again: the house of each is as it was", a.sender.house(of: walk)?.id == "site_a" && a.sender.house(of: photo1)?.id == "site_a")
        a.sender.signOut(); await until("signed out") { a.sender.account == .signedOut }
        try await control("person=other@example.com&sites=1")
        a.send(walk)                    // signs in on the way
        await until("somebody else: it asks, although there is only one") { a.sender.account == .signedIn(email: "other@example.com") && a.sender.hold == .house && a.sender.house(of: walk) == nil }
        await idle()
        check("nothing went, and the other has no house any more", try await codes().isEmpty && a.sender.house(of: photo1) == nil && a.sender.house == nil)
        pick(a, "site_a"); await until("the answer sends it") { a.sender.sent(walk)?.site == "site_a" }
        try await control("person=you@example.com")
        a.end(all)
    }

    print("the app: a house that is no longer shared")
    do {
        let a = try await App(capture, "sites=2")
        await a.signIn(); byDefault(a, "site_a"); a.send(photo3)
        await until("one is there") { a.sender.sent(photo3)?.site == "site_a" && a.sender.queue.isEmpty }
        try await control("unread=CP-1"); _ = await a.sender.confirmed()
        check("and has to be sent again", a.sender.sent(photo3)?.lost == true)
        try await control("down=1"); a.send(walk)
        await until("another waits") { if case .catalog? = a.sender.hold { true } else { false } }
        try await control("sites=3&down=0")
        await until("its house is gone meanwhile: it asks") { a.sender.hold == .house && a.sender.house(of: walk)?.name == "Example House" }
        a.sender.stop()
        let before = ["CP-1"]
        check("the default is gone, and the only house left does not take its place", a.sender.target == nil && a.sender.gone?.name == "Example House" && a.sender.defaultGone && a.sender.sites.count == 1)
        a.send(photo1)
        await until("it asks") { a.sender.hold == .house && a.sender.undecided.map(\.lastPathComponent) == [photo1] }
        a.sender.stop(); a.sender.sendAgain(a.dir(photo3))
        await until("also for one to be sent again, whose house was that one") { a.sender.hold == .house && a.sender.house(of: photo3)?.id == "site_a" }
        await idle()
        check("nothing went anywhere", try await codes() == before)
        try a.restart(); await until("signed in") { a.sender.account.ready }
        a.sender.goOn(); await until("nor after a restart") { a.sender.hold == .house }
        pick(a, "site_b"); await until("with an answer it goes there") { a.sender.sent(photo3)?.site == "site_b" && a.sender.lost == 0 && a.sender.queue.isEmpty }
        a.sender.looking = false; a.sender.looking = true
        a.sender.stop(); a.send(photo1); await until("asked") { a.sender.hold == .house }
        pick(a, "site_b")
        await until("only the answer sends it") { a.sender.sent(photo1)?.site == "site_b" }
        check("the default is as it was", a.sender.house?.id == "site_a" && a.sender.defaultGone)
        try await control("sites=2"); await a.sender.readHouses()
        check("shared again, it is the default again", !a.sender.defaultGone)
        a.end(all)
    }

    print("the app: on Wi-Fi only")
    do {
        let a = try await App(capture)
        await a.signIn()
        a.phone.wifi = false; a.send(photo1)
        await until("off at first: cellular will do") { a.sender.sent(photo1) != nil && a.sender.queue.isEmpty }
        func only(_ on: Bool) { a.phone.defaults.set(on, forKey: Setting.wifiOnly.rawValue); a.sender.networkChanged() }
        try await control("speed=500000"); a.send(walk, photo3)
        await until("on its way") { if case .sending(let p) = a.sender.step { p > 0.02 && a.sender.going } else { false } }
        only(true)
        check("switched on meanwhile: it waits for Wi-Fi at once, with the queue as it was", a.sender.hold == .wifi && a.sender.queue.count == 2 && a.sender.isQueued(walk) && a.sender.failed(walk) == nil)
        await until("the phone need not stay awake, and there is time for after it is left") { !a.phone.awake && a.phone.running == 1 }
        await idle(); a.sender.goOn(); a.phone.comeBack(); await a.sender.checkAccess()
        check("nothing goes", try await codes() == ["CP-1"] && a.sender.hold == .wifi)
        a.phone.leave(long: true)
        check("left: it says why it waits", a.phone.notes == ["Upload is waiting for Wi-Fi. 2 not uploaded. Open Room Capture to continue."])
        a.phone.comeBack(); a.phone.wifi = true
        await until("Wi-Fi: it goes on by itself") { if case .sending(let p) = a.sender.step { p > 0.02 && a.sender.going } else { false } }
        a.phone.wifi = false
        check("lost again", a.sender.hold == .wifi && a.sender.queue.count == 2)
        a.sender.walk(true); check("a walk comes first", a.sender.hold == .walk)
        a.sender.walk(false); await until("then it waits again") { a.sender.hold == .wifi && a.phone.running == 1 }
        try a.restart(); await until("signed in") { a.sender.account.ready }
        try await control("speed=0"); a.sender.goOn()
        await until("after a restart too") { a.sender.hold == .wifi && a.sender.queue.count == 2 }
        await idle(); check("still nothing", try await codes() == ["CP-1"])
        only(false)
        await until("switched off: all go") { a.sender.notSent == 0 && a.sender.queue.isEmpty }
        check("each once", try await codes().count == 3)
        a.end(all)
    }
}
