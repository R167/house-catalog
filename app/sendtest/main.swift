// Runs on the Mac against fakes/: the app's own sign-in and sending code, with this program in the browser's place.
//   sendtest CA_DER SESSION_ZIP_UNPACKED_DIR...
import CryptoKit
import Foundation
@testable import Core

setvbuf(stdout, nil, _IONBF, 0)
var failures = 0
func check(_ name: String, _ ok: Bool, _ detail: String = "") { if !ok { failures += 1 }; print("  \(ok ? "ok  " : "FAIL") \(name) \(ok ? "" : detail)") }

final class MemoryStore: CredentialStore, @unchecked Sendable {
    private let lock = NSLock()
    private var r: Registration?
    var broken = false, saves = 0
    func load() throws -> Registration? { lock.withLock { r } }
    func save(_ x: Registration) throws { try lock.withLock { if broken { throw IAPError.keychain(errSecInteractionNotAllowed) }; saves += 1; r = x } }
    func delete() throws { lock.withLock { r = nil } }
    func check() throws { try lock.withLock { if broken { throw IAPError.keychain(errSecInteractionNotAllowed) } } }
}
final class Steps: @unchecked Sendable {
    private let lock = NSLock()
    private var all: [SendStep] = []
    func add(_ s: SendStep) { lock.withLock { all.append(s) } }
    var list: [SendStep] { lock.withLock { all } }
}
final class Clock: @unchecked Sendable { var ahead = 0.0 }

let env = ProcessInfo.processInfo.environment, port = env["PORT"]!, controls = "http://127.0.0.1:\(env["CONTROL"]!)/"
let config = try {
    var c = IAPConfig()
    c.issuer = URL(string: "https://access.iap.localhost:\(port)")!
    c.catalog = URL(string: "https://catalog.iap.localhost:\(port)")!
    c.testAnchor = try Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1]))
    return c
}()
let walk = URL(fileURLWithPath: CommandLine.arguments[2])
let browser = HTTP.session(config, delegate: HTTP.Guard(config), timeout: 30)

struct Report: Decodable {
    struct E: Decodable { var id, code, type: String; var tags: [String]?; var attrs: Attrs; struct Attrs: Decodable { var filename, sha256: String; var attached_to: [String] } }
    var registrations, rotations, grants, parts_waiting, busy: Int; var entities: [E]; var log, faults, unused: [String]
}
@discardableResult func control(_ q: String = "") async throws -> Report {
    try JSONDecoder().decode(Report.self, from: try await URLSession.shared.data(from: URL(string: "\(controls)\(q.isEmpty ? "" : "set?" + q)")!).0)
}
/// Presses Register on the consent page, and follows the issuer to this machine's port as the browser would. Gives the page.
func approve(_ url: URL) async throws -> (String, HTTPURLResponse) {
    let (_, page) = try await browser.data(from: url)
    guard (page as? HTTPURLResponse)?.statusCode == 200 else { throw URLError(.badServerResponse) }
    var r = URLRequest(url: URL(string: "\(config.issuer)/agents/authorize")!)
    r.httpMethod = "POST"
    r.httpBody = Data((url.query(percentEncoded: true) ?? "").utf8)
    r.setValue("application/x-www-form-urlencoded", forHTTPHeaderField: "Content-Type")
    r.setValue(config.issuer.absoluteString, forHTTPHeaderField: "Origin")
    let (d, resp) = try await browser.data(for: r)
    return (String(decoding: d, as: UTF8.self), resp as! HTTPURLResponse)
}
func signIn(_ c: IAPClient) async throws {
    let l = Loopback(), port = try await l.open(), a = c.startLogin(port: port)
    async let reply = l.reply(state: a.state)
    let back = try await approve(a.url).1.value(forHTTPHeaderField: "Location")!
    _ = try await URLSession.shared.data(from: URL(string: back)!)
    guard case .code(let code) = try await reply else { throw URLError(.cancelled) }
    l.close()
    try await c.finishLogin(a, code: code)
}
func failure(_ f: () async throws -> Void) async -> Error? { do { try await f(); return nil } catch { return error } }

if CommandLine.arguments[3] == "real" {       // a real catalog behind the stand-in login: fakes -catalog URL
    let iap = IAPClient(config: config, store: MemoryStore()), up = Uploader(iap: iap, config: config, waits: [0.1, 0.1, 0.1])
    try await signIn(iap)
    let sites = try await up.sites(), site = sites.first { $0.name != "Other house" }!, other = sites.first { $0.name == "Other house" }!
    for (n, d) in [walk, walk.deletingLastPathComponent().appendingPathComponent("2030-01-03_101112-walk")].enumerated() {
        if n == 1 { try await control("lose=20000000") }
        let one = try await up.send(d, site: site.id) { _ in }, two = try await up.send(d, site: site.id) { _ in }
        check("\(d.lastPathComponent) is \(one.code), also the second time", one == two)
        let three = try await up.send(d, site: other.id) { _ in }, held = try await up.held(one.id)
        check("asked for another house, it names the one it is in", three.code == one.code && three.moved == true && three.site == site.id, "\(three)")
        check("and can read all of it", one.read == .whole, "\(String(describing: one.read))")
        check("it holds what was sent", held?.sha == one.sha && held?.deleted == false && held?.site == site.id && one.sha != nil, "\(String(describing: held))")
    }
    check("of a broken zip it says that it cannot be read", try await up.reading(CommandLine.arguments[4]) == .nothing)
    check("of one that lacks files, that it is not all there", try await up.reading(CommandLine.arguments[5]) == .part)
    check("of one that was deleted too", try await up.reading(CommandLine.arguments[6]) == .nothing)
    check("no answer for a photo", await failure { _ = try await up.reading(CommandLine.arguments[7]) } is SendError)
    let killed = URL(fileURLWithPath: CommandLine.arguments[8]), cut = try await up.send(killed, site: site.id) { _ in }
    print("  a session that was killed is \(String(describing: cut.read)), to send again: \(cut.lost)")
    exit(failures == 0 ? 0 : 1)
}

print("signing in")
try await control("reset=1")
check("the mix-up check is the real client's", IAPClient.requestCheck("E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM") == CommandLine.arguments[3], IAPClient.requestCheck("E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"))
let store = MemoryStore(), clock = Clock()
let iap = IAPClient(config: config, store: store, now: { Date().addingTimeInterval(clock.ahead) })
let up = Uploader(iap: iap, config: config, waits: [0.05, 0.05, 0.05])
check("signed out, nothing is asked", await failure { _ = try await up.sites() } as? SendError == .access(.signedOut))
do {        // the page comes back with another's state, then with a cancel
    let l = Loopback(), port = try await l.open(), a = iap.startLogin(port: port)
    async let reply = l.reply(state: a.state)
    // Until it waits for this state it refuses every answer. With the state and no code it says which of the two, and goes on waiting.
    let probe = URL(string: "http://127.0.0.1:\(port)/callback?state=\(a.state)")!
    await until("the sign-in waits for its answer") { String(decoding: (try? await URLSession.shared.data(from: probe).0) ?? Data(), as: UTF8.self).contains("No sign-in code received") }
    let wrong = try await URLSession.shared.data(from: URL(string: "http://127.0.0.1:\(port)/callback?code=\(String(repeating: "a", count: 43))&state=other")!).1
    check("another's state is refused", (wrong as? HTTPURLResponse)?.statusCode == 400)
    await l.reopen()
    _ = try await URLSession.shared.data(from: URL(string: "http://127.0.0.1:\(port)/callback?error=access_denied&state=\(a.state)")!)
    if case .cancelled = try await reply { check("the same port opens again after the background, and a cancel arrives", true) } else { check("a cancel arrives", false) }
    l.close()
    check("a cancel signs nobody in", try store.load() == nil)
}
try await signIn(iap)
check("signed in as who approved", try store.load()?.email == "you@example.com" && store.load()?.principal == "agent:user:you@example.com:iphone:room-capture:*")
check("a registration does not print its credential", !"\(try store.load()!)\(String(reflecting: try store.load()!))".contains("iapr_") && { var s = ""; dump(try! store.load()!, to: &s); return !s.contains("iapr_") }())
check("the catalog lets it in", try await up.sites() == [Site(id: "site_a", name: "Example House")])
do {        // the code to copy
    let a = iap.startLogin(port: nil), html = try await approve(a.url).0
    let code = html.firstMatch(of: #/id="login-code">([^<]+)</#).map { String($0.1) } ?? ""
    check("the page shows the same check", html.contains(a.check))
    check("another sign-in's code is refused", await failure { try await iap.finishLogin(iap.startLogin(port: nil), code: Secret(code)) } as? IAPError == .refused("The code was already used or has expired."))
    let b = iap.startLogin(port: nil), again = try await approve(b.url).0.firstMatch(of: #/id="login-code">([^<]+)</#).map { String($0.1) } ?? ""
    try await iap.finishLogin(b, code: Secret(again))
    check("a copied code signs in", try await up.sites().count == 1)
}

print("tokens")
let before = try await control()
for _ in 0..<3 { _ = try await up.sites() }
check("a token is used again", try await control().grants == before.grants)
clock.ahead = 3590
await withTaskGroup(of: Void.self) { g in for _ in 0..<8 { g.addTask { _ = try? await up.sites() } } }
let after = try await control()
check("eight at once ask for one token, and the credential that was replaced is never used again", after.grants == before.grants + 1 && !after.log.contains { $0.contains("REUSED") }, "\(after.grants - before.grants)")
store.broken = true
clock.ahead = 7200
check("a credential that cannot be saved stops the answer", await failure { _ = try await up.sites() } as? SendError == .access(.keychain(errSecInteractionNotAllowed)))
store.broken = false
check("and the old one still works", try await up.sites().count == 1)
for bad in ["http://catalog.iap.localhost:\(port)/", "https://access.iap.localhost:\(port)/", "https://catalog.iap.localhost/", "https://x@catalog.iap.localhost:\(port)/", "https://catalog.iap.localhost.example.com:\(port)/"] {
    check("no token for \(bad)", await failure { _ = try await iap.authorize(URLRequest(url: URL(string: bad)!)) } is IAPError)
}

print("sending")
var tiny = walk.deletingLastPathComponent().appendingPathComponent("2030-01-02_030405-photo")
try? FileManager.default.removeItem(at: tiny)
try FileManager.default.copyItem(at: walk, to: tiny)
func files(_ d: URL) -> Int { (try? Finalizer.files(in: d).count) ?? 0 }
let large = walk.deletingLastPathComponent().appendingPathComponent("2030-01-03_101112-walk")
try? FileManager.default.removeItem(at: large)
try FileManager.default.copyItem(at: walk, to: large)
var noise = Data(count: 1 << 20)
try Data().write(to: large.appendingPathComponent("large.bin"))
let h = try FileHandle(forWritingTo: large.appendingPathComponent("large.bin"))
for _ in 0..<40 { noise.withUnsafeMutableBytes { _ = SecRandomCopyBytes(kSecRandomDefault, $0.count, $0.baseAddress!) }; try h.write(contentsOf: noise) }
try h.close()

let steps = Steps(), was = files(tiny)
let one = try await up.send(tiny, site: "site_a") { steps.add($0) }
check("what it says of it comes from the catalog", one.site == "site_a" && one.moved == nil && one.sha?.count == 64 && one.files == was)
var r = try await control()
check("a small one goes in one request, with its picture", r.entities.map(\.type) == ["capture", "photo"] && r.entities[1].attrs.attached_to == [one.id] && r.entities[0].attrs.attached_to == ["site_a"] && r.entities[0].tags == ["new-capture"] && one.code == "CP-1", "\(r.entities)")
check("progress ends at the end", steps.list.last == .sending(1), "\(String(describing: steps.list.last))")
check("nothing leaves the session", files(tiny) == was && !FileManager.default.fileExists(atPath: Uploader.zips.appendingPathComponent(tiny.lastPathComponent).path))
check("the same again is the same record", try await up.send(tiny, site: "site_a") { _ in } == one)
var elsewhere = one; elsewhere.moved = true
check("for another house it says where it is already", try await up.send(tiny, site: "site_b") { _ in } == elsewhere)
try await control("move=CP-1&sites=2")
elsewhere.site = "site_b"
check("also after somebody moved it there", try await up.send(tiny, site: "site_a") { _ in } == elsewhere)
check("and then that house is no news", try await up.send(tiny, site: "site_b") { _ in }.moved == nil)
check("what it holds can be asked", try await up.held(one.id) == Held(id: one.id, code: "CP-1", site: "site_b", sha: one.sha!, deleted: false))
check("what it never had", try await up.held("capture_none") == nil)
try await control("delete=CP-1")
check("deleted there is not sent", await failure { _ = try await up.send(tiny, site: "site_b") { _ in } } as? SendError == .refused("CP-1 was deleted in the catalog. Restore it there, or use Share instead."))
r = try await control()
check("and no second copy", r.entities.count == 2)

print("what the catalog can read")
try await control("reset=1")
try await signIn(iap)
let whole = try await up.send(tiny, site: "site_a") { _ in }
check("one that arrived well", whole.read == .whole && whole.checked == true && !whole.lost)
for (how, want) in [("unread", Reading.nothing), ("part", .part), ("cut", .whole), ("olderpart", .part), ("older", .whole), ("good", .whole)] {
    try await control("\(how)=CP-1")
    check("\(how): \(want)", try await up.reading(whole.id) == want)
}
try await control("fail=CP-1")
check("an error is no answer", await failure { _ = try await up.reading(whole.id) } as? SendError == .tryAgain("The catalog isn’t responding (500)."))
check("and the send itself is still good", try await up.send(tiny, site: "site_a") { _ in }.read == nil)
try await control("odd=CP-1")
check("nor is one that makes no sense", await failure { _ = try await up.reading(whole.id) } is SendError)
check("nor is one of something else", await failure { _ = try await up.reading("capture_none") } is SendError)

// A phone that forgot what it sent gets the broken record back, and the next zip is a record of its own.
try await control("unread=CP-1")
try Data("more".utf8).write(to: tiny.appendingPathComponent("more.txt"))
let found = try await up.send(tiny, site: "site_a") { _ in }
check("the broken one is found again as that", found.code == "CP-1" && found.lost && found.sha == whole.sha, "\(found)")
let resent = try await up.send(tiny, site: "site_a", attempt: 2) { _ in }
check("sent again it is another record, which can be read", resent.code == "CP-2" && resent.read == .whole && !resent.lost && resent.attempt == 2 && resent.id != whole.id, "\(resent)")
check("the same again is no third", try await up.send(tiny, site: "site_a", attempt: 2) { _ in } == resent)
r = try await control()
check("the broken one is left alone", r.entities.map(\.code) == ["CP-1", "PH-1", "CP-2", "PH-2"] && r.entities[3].attrs.attached_to == [resent.id], "\(r.entities.map(\.code))")
try await control("delete=CP-1")
check("also when it was deleted there", try await up.send(tiny, site: "site_a") { _ in }.lost)

// A zip that does not come out as it should never leaves the phone.
let asked = try await control().log.count
Uploader.fault = { z in
    let h = try! FileHandle(forUpdating: z), middle = try! h.seekToEnd() / 2
    try! h.seek(toOffset: middle); let b = try! h.read(upToCount: 1)!
    try! h.seek(toOffset: middle); try! h.write(contentsOf: Data([b[0] ^ 1])); try! h.close()
}
let before2 = files(tiny)
check("one wrong bit: nothing is sent, and it says so", await failure { _ = try await up.send(tiny, site: "site_a", attempt: 3) { _ in } } as? SendError == .refused("The prepared file was damaged, so nothing was uploaded. The capture on this iPhone is fine. Try again."))
Uploader.fault = { z in let h = try! FileHandle(forUpdating: z); try! h.truncate(atOffset: try! h.seekToEnd() - 1000); try! h.close() }
check("nor when its end is missing", await failure { _ = try await up.send(tiny, site: "site_a", attempt: 3) { _ in } } is SendError)
Uploader.fault = nil
check("the session is as it was, and the catalog was asked nothing", try await control().log.count == asked && files(tiny) == before2)
try FileManager.default.removeItem(at: tiny.appendingPathComponent("more.txt"))
try await control("reset=1")
try await signIn(iap)
_ = try await up.send(tiny, site: "site_a") { _ in }

try await control("lose=20000000")      // breaks in the second part; goes on by itself
let two = try await up.send(large, site: "site_a") { steps.add($0) }
r = try await control()
check("a large one goes in parts, over a connection that breaks", two.code == "CP-2" && r.log.contains { $0.contains("cut") } && r.log.filter { $0.contains(" part 0,") }.count == 1 && r.parts_waiting == 0, r.log.suffix(8).joined(separator: " | "))
check("no token was lost on the way", !r.log.contains { $0.contains("REUSED") })

try await control("reset=1")
try await signIn(iap)
let quick = Uploader(iap: iap, config: config, waits: [])
try await control("lose=20000000")
check("with no tries left it says why", await failure { _ = try await quick.send(large, site: "site_a") { _ in } } as? SendError == .tryAgain("The connection was lost."))
check("what arrived is kept", try await control().parts_waiting == 1)
_ = try await quick.send(large, site: "site_a") { _ in }
r = try await control()
check("the next tap goes on from there", r.log.filter { $0.contains(" part 0,") }.count == 1 && r.entities.first?.type == "capture", r.log.joined(separator: " | "))
try await control("old=1")
let third = large.deletingLastPathComponent().appendingPathComponent("2030-01-04_101112-walk")
try? FileManager.default.removeItem(at: third); try FileManager.default.copyItem(at: large, to: third)
check("a catalog without parts is said to be so", await failure { _ = try await quick.send(third, site: "site_a") { _ in } } as? SendError == .refused("The catalog needs an update before it can accept a capture this large."))
try await control("old=0&down=1")
check("a catalog that is down", await failure { _ = try await quick.send(third, site: "site_a") { _ in } } as? SendError == .tryAgain("The catalog isn’t responding (503)."))
try await control("down=0&speed=3000000")
func parts() async -> Int { (try? await control().log.count { $0.contains("receiving part") }) ?? 0 }
let had = await parts()
let slow = Task { try await quick.send(third, site: "site_a") { _ in } }
await until("the catalog is receiving a part of it") { await parts() > had }
slow.cancel()
check("stopping stops", await failure { _ = try await slow.value } is CancellationError)
let packing = Task { try await quick.send(third, site: "site_a") { _ in } }
packing.cancel()
check("also while packing, and no zip is left to fill the phone", await failure { _ = try await packing.value } is CancellationError && !FileManager.default.fileExists(atPath: Uploader.zips.appendingPathComponent(third.lastPathComponent).path))

print("somebody who may only view the house")
let waiting = try await control("old=0&speed=0&edit=0").parts_waiting
check("a small one: it says so, not that the iPhone has no access", await failure { _ = try await up.send(tiny, site: "site_a", attempt: 9) { _ in } } as? SendError == .refused(Uploader.viewOnly))
check("nor does a large one go any further", await failure { _ = try await up.send(large, site: "site_a", attempt: 9) { _ in } } as? SendError == .refused(Uploader.viewOnly))
let kept = try await control().parts_waiting
check("and nothing of it is kept there", kept == waiting)
check("the houses can still be read", try await up.sites().count == 1)
try await control("edit=1")

print("somebody with whom no house is shared")
try await control("sites=0")
check("it says so, not that the iPhone has no access", await failure { _ = try await up.sites() } as? SendError == .refused(Uploader.noHouse))
try await control("sites=1")

print("what the catalog knows and takes")
check("the rooms of a house, by their use", try await up.rooms("site_a").mapValues { $0.sorted() } == ["bedroom": ["Guest Bedroom"], "bathroom": ["Lower Bathroom", "Upper Bathroom"]])
check("a house that is not shared is refused with the reason", await failure { _ = try await up.send(tiny, site: "site_b", attempt: 8) { _ in } } as? SendError == .refused("The catalog didn\u{2019}t accept the upload: nothing has the id or code \"site_b\""))
check("a long name in letters of several bytes goes", try await up.send(tiny, site: "site_a", name: String(repeating: "\u{5BB6}", count: 80), attempt: 7) { _ in }.read == .whole)

print("when the access ends")
try await control("speed=0&allow=0")
await iap.dropToken()
check("no grant: it names who needs one", await failure { _ = try await up.sites() } as? SendError == .access(.notAllowed(principal: "agent:user:you@example.com:iphone:room-capture:app")))
let page = "\(config.issuer)/agents/7/sites", none = SendError.access(.notAllowed(principal: "agent:user:you@example.com:iphone:room-capture:app"))
let mine = SendError.access(.notAllowed(principal: "agent:user:you@example.com:iphone:room-capture:app", page: URL(string: page)!))
try await control("allow=2")
check("only the person's own choice is missing: it says where to make it", await failure { _ = try await up.sites() } as? SendError == mine && mine != none)
check("that page is only taken on the login's own address over https", config.ownerPage("owner_choice", page) != nil && ["http://access.iap.localhost:\(port)/", "https://access.iap.localhost/", "https://access.example.com:\(port)/",
    "https://access.iap.localhost:\(port)@example.com/", "https://you@access.iap.localhost:\(port)/", "https://access.iap.localhost.example.com:\(port)/", "//access.iap.localhost:\(port)/", "\(page)\n", "\(page)\u{202E}", ""].allSatisfy { config.ownerPage("owner_choice", $0) == nil }
    && config.ownerPage(nil, page) == nil && config.ownerPage("owner_choice", nil) == nil)
try await control("allow=1")
check("and works once there is one, with the credential the refusal carried", try await up.sites().count == 1)
try await control("revoke=1")
check("revoked: signed out, and who it was is kept", await failure { _ = try await up.sites() } as? SendError == .access(.ended))
check("the credential is gone", try store.load()?.refresh == "" && store.load()?.email == "you@example.com")
try await signIn(iap)
check("signing in again picks up", try await up.send(third, site: "site_a") { _ in }.code == "CP-3")
try await iap.signOut()
check("signed out", try store.load() == nil)
check("then nothing is sent", await failure { _ = try await up.send(tiny, site: "site_a") { _ in } } as? SendError == .access(.signedOut))

try await testSender(walk)

print("against fakes/openapi.json, the catalog\u{2019}s own description")
let end = try await control()
check("all that the app sent, and all that the stand-in answered, is as it says", end.faults.isEmpty, end.faults.prefix(10).joined(separator: " | "))
check("and the app makes every call that is in it", end.unused.isEmpty, "\(end.unused)")

print(failures == 0 ? "all ok" : "\(failures) FAILED")
exit(failures == 0 ? 0 : 1)
