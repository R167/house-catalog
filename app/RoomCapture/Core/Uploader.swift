// Sends a session to the house catalog: its zip, and its preview picture attached to that. Every request can be repeated. The zip of a
// session is always the same bytes and goes under the same key, so a retry goes on where the last one stopped and never makes a second copy.
import CryptoKit
import Foundation

struct Site: Codable, Equatable, Identifiable, Sendable { var id: String; var name: String }

/// What the catalog has of a session, as it said itself after the last byte.
struct Sent: Codable, Equatable, Sendable {
    var id: String
    var code: String
    var site: String?           // the house it is in there
    var house: String?          // that one's name
    var moved: Bool?            // it was there already, in another house than the one asked for
    var sha: String?            // of the zip
    var files: Int?             // what the session had then
    var bytes: Int64?
    var read: Reading?          // what the catalog last said of it; nil when it has not said
    var checked: Bool?          // the zip was read back before it went, so another one would be no better
    var attempt: Int?           // which zip of this session it was; nil is the first
    var why: String?            // why sending it again did not work
    var away: Bool?             // somebody moved it to a house that is not shared with the person

    /// What is there is of no use, or not all of it, and a fresh zip may be better. One that is out of the person's reach is not theirs to replace.
    var lost: Bool { away != true && (read == .nothing || read == .part && checked != true) }
}

/// What the catalog can make of a file it has.
enum Reading: String, Codable, Sendable { case whole, part, nothing }

/// What the catalog holds now.
struct Held: Equatable, Sendable { var id: String; var code: String; var site: String; var sha: String; var deleted: Bool }

enum SendStep: Equatable, Sendable { case packing(Double), sending(Double), filing }

enum SendError: Error, Equatable {
    case tryAgain(String)       // the connection, or a server that is down
    case refused(String)        // the same again would be refused again
    case access(IAPError)       // signed out, ended or not allowed: the person has to do something

    var text: String {
        switch self {
        case .tryAgain(let s), .refused(let s): s
        case .access(.signedOut): "Sign in to upload."
        case .access(.ended): "Your sign-in expired. Sign in again."
        case .access(.notAllowed): "This iPhone doesn\u{2019}t have access to the catalog yet."
        case .access(.keychain(errSecInteractionNotAllowed)): "The iPhone was locked."
        case .access(.keychain(let s)): "Couldn\u{2019}t use the Keychain (\(s))."
        case .access(.unreachable(let s)), .access(.refused(let s)): s
        }
    }
}

final class Uploader: @unchecked Sendable {
    static let tag = "new-capture"
    #if FAULTS
    static let zips = FileManager.default.temporaryDirectory.appendingPathComponent("sending-\(ProcessInfo.processInfo.processIdentifier)")     // a Mac may run two tests at once
    #else
    static let zips = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0].appendingPathComponent("sending")
    #endif

    let iap: IAPClient
    private let config: IAPConfig
    private let http: URLSession
    private let waits: [Double]
    private let onlyWiFi: @Sendable () -> Bool

    /// `waits`: seconds before each new try after a lost connection; parts that arrived start it again.
    init(iap: IAPClient, config: IAPConfig, waits: [Double], onlyWiFi: @escaping @Sendable () -> Bool = { false }) {
        self.onlyWiFi = onlyWiFi
        self.iap = iap
        self.config = config
        self.waits = waits
        http = HTTP.session(config, delegate: HTTP.Guard(config), timeout: CaptureSettings.Upload.requestSeconds)
    }

    // MARK: requests

    private struct Refusal: Decodable {
        struct Conflict: Decodable { struct Entity: Decodable { var id: String; var code: String }; var code: String; var entity: Entity }
        var kind: String?
        var reason, allow_url: String?      // from the login in front of the catalog, see IAPConfig.ownerPage
        var message: String?
        var code: String?           // saved_elsewhere: it has the file, where the person does not see it
        var errors: [Problem]?      // what is wrong with it; the message then only counts them
        struct Problem: Decodable { var message: String }
        var conflicts: [Conflict]?
    }
    private struct Made: Decodable { var id: String; var code: String }
    private struct Result: Decodable { var entities: [Made] }
    private struct Detail: Decodable {
        struct Entity: Decodable { struct Attrs: Decodable { var sha256: String? }; var id: String; var code: String; var site_id: String; var deleted_at: String?; var attrs: Attrs }
        var entity: Entity
    }
    private struct Parts: Decodable { struct Part: Decodable { var part: Int; var size: Int }; var parts: [Part] }
    private struct Page: Decodable { var items: [Site] }

    private func url(_ path: String, _ query: [URLQueryItem] = []) -> URL {
        var c = URLComponents(url: config.catalog, resolvingAgainstBaseURL: false)!
        c.path = "/api/v1/" + path
        if !query.isEmpty { c.queryItems = query }
        return c.url!
    }

    /// One request, tried again after a lost connection. `sent` gets how many bytes of the body have gone.
    private func call(_ method: String, _ path: String, query: [URLQueryItem] = [], headers: [String: String] = [:], body: Data? = nil,
                      timeout: TimeInterval = CaptureSettings.Upload.requestSeconds, patient: Bool = true, sent: (@Sendable (Int64) -> Void)? = nil) async throws -> (Int, Data) {
        var tries = 0, fresh = false
        while true {
            do {
                var r = URLRequest(url: url(path, query), timeoutInterval: timeout)
                r.httpMethod = method
                // The sender stops as soon as the network changes; this is for the moment before it hears of it.
                if body != nil, onlyWiFi() { (r.allowsCellularAccess, r.allowsExpensiveNetworkAccess) = (false, false) }
                for (k, v) in headers { r.setValue(v, forHTTPHeaderField: k) }
                r = try await iap.authorize(r)
                let (data, resp) = body == nil ? try await http.data(for: r) : try await http.upload(for: r, from: body!, delegate: Progress(sent))
                let status = (resp as? HTTPURLResponse)?.statusCode ?? 0
                if status == 401, !fresh {          // a token can go bad early, when the registration is revoked
                    fresh = true
                    await iap.dropToken()
                    continue
                }
                if status == 401 || status / 100 == 3 { throw SendError.refused("Your sign-in wasn\u{2019}t accepted. Sign out, then sign in again.") }
                // The catalog's own words for somebody who may look at a house and not change it, or has none. The iPhone's access is fine then.
                let no = status == 403 ? try? JSONDecoder().decode(Refusal.self, from: data) : nil
                switch no?.kind {
                case "may_not_write": throw SendError.refused(Self.viewOnly)
                case "no_house": throw SendError.refused(Self.noHouse)
                default: break
                }
                if status == 403 { throw SendError.access(.notAllowed(principal: (try? await iap.registration())?.principal ?? "", page: config.ownerPage(no?.reason, no?.allow_url))) }
                if status == 429 || status >= 500 { throw SendError.tryAgain("The catalog isn\u{2019}t responding (\(status)).") }
                return (status, data)
            } catch {
                let e = Self.plain(error)
                guard patient, case SendError.tryAgain = e, tries < waits.count else { throw e }
                sent?(0)
                try await Task.sleep(for: .seconds(waits[tries]))
                tries += 1
            }
        }
    }

    private static func plain(_ e: Error) -> Error {
        switch e {
        case IAPError.unreachable(let s): SendError.tryAgain(s)
        case let e as IAPError: SendError.access(e)
        case let e as URLError where e.code == .cancelled: CancellationError()
        case let e as URLError: SendError.tryAgain(HTTP.why(e))
        default: e
        }
    }

    private final class Progress: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
        let sent: (@Sendable (Int64) -> Void)?
        init(_ s: (@Sendable (Int64) -> Void)?) { sent = s }
        func urlSession(_ s: URLSession, task: URLSessionTask, didSendBodyData: Int64, totalBytesSent: Int64, totalBytesExpectedToSend: Int64) { sent?(totalBytesSent) }
        func urlSession(_ s: URLSession, task: URLSessionTask, willPerformHTTPRedirection r: HTTPURLResponse, newRequest: URLRequest,
                        completionHandler: @escaping (URLRequest?) -> Void) { completionHandler(nil) }
    }

    /// The houses the catalog knows. Also the first use of a new sign-in: it says whether the catalog lets this phone in.
    func sites() async throws -> [Site] {
        let (status, data) = try await call("GET", "entities", query: [.init(name: "type", value: "site"), .init(name: "limit", value: "100")])
        guard status == 200, let p = try? JSONDecoder().decode(Page.self, from: data) else { throw SendError.refused("Unexpected response from the catalog (\(status)).") }
        return p.items
    }

    /// What the rooms of a house are called there, by what they are used for.
    func rooms(_ site: String) async throws -> [String: [String]] {
        struct Areas: Decodable { struct Area: Decodable { struct Attrs: Decodable { var use: String? }; var type: String; var name: String?; var attrs: Attrs? }; var items: [Area] }
        let (status, data) = try await call("GET", "entities", query: [.init(name: "type", value: "area"), .init(name: "site", value: site), .init(name: "limit", value: "500")])
        guard status == 200, let p = try? JSONDecoder().decode(Areas.self, from: data) else { return [:] }
        return Dictionary(grouping: p.items.filter { $0.type == "area" && $0.attrs?.use != nil }, by: { $0.attrs!.use! }).mapValues { $0.map { $0.name ?? "" } }
    }

    /// What the catalog says now of something it has. nil: it is in no house that is shared with the person. The catalog still shows what was deleted.
    func held(_ id: String, patient: Bool = true) async throws -> Held? {
        let (status, data) = try await call("GET", "entities/\(id)", patient: patient)
        if status == 404 { return nil }
        guard status == 200, let e = (try? JSONDecoder().decode(Detail.self, from: data))?.entity else { throw SendError.refused("Unexpected response from the catalog (\(status)).") }
        return Held(id: e.id, code: e.code, site: e.site_id, sha: e.attrs.sha256 ?? "", deleted: e.deleted_at != nil)
    }

    private struct Contents: Decodable {
        struct Of: Decodable { var id: String }
        struct Mark: Decodable { var id: String }
        var capture: Of
        var marks: [Mark]
        var marks_unknown: Bool?
        var complete: Bool?         // false: something in the file is missing, damaged or unreadable. An older catalog does not say it.
        var problems: [String]
    }

    /// Whether the catalog can read what it has. The hash only says that it has what was sent. This throws for every answer that does not
    /// say it, and never waits long: whoever asks takes no answer for a no.
    func reading(_ id: String, patient: Bool = false) async throws -> Reading {
        let (status, data) = try await call("GET", "attachments/\(id)/capture", patient: patient)
        guard status == 200, let c = try? JSONDecoder().decode(Contents.self, from: data), c.capture.id == id else {
            throw SendError.refused("The catalog couldn\u{2019}t check the capture (\(status)).")
        }
        if c.marks_unknown == true { return .nothing }
        if let complete = c.complete { return complete ? .whole : .part }
        if c.problems.contains(where: { $0.contains("not a whole zip") }) { return .nothing }
        return c.problems.allSatisfy(Self.harmless) ? .whole : .part
    }

    /// For a catalog that does not say `complete`. The only sentences of the catalog that do not say that something in the file is missing or broken:
    /// the recording itself was cut short, so the phone has no more either, or it shows less than it has. Any other one counts as bad.
    private static func harmless(_ s: String) -> Bool {
        s == "The app was stopped while it recorded, so the last moments may be missing."
            || s == "More was said between the marks than is shown."
            || s.wholeMatch(of: #/It has more than \d+ marks; the first \d+ are shown\./#) != nil
            || s.wholeMatch(of: #/It has \d+ photos; the first \d+ are looked at\./#) != nil
    }

    // MARK: sending

    /// `attempt`: 2 and up make another record, beside one that the catalog cannot read. `name`: what the person calls it.
    func send(_ dir: URL, site: String, name: String? = nil, attempt: Int = 1, step all: @escaping @Sendable (SendStep) -> Void) async throws -> Sent {
        let id = dir.lastPathComponent, step = Thin(all).step
        defer { try? FileManager.default.removeItem(at: Self.zips.appendingPathComponent(id)) }
        var packed = try await Self.pack(dir, name, step)
        if attempt > 1 { packed.key += ".\(attempt)" }
        let total = Double(packed.bytes) + Double(packed.preview.count), zipBytes = packed.bytes
        step(.sending(0))
        let meta: [String: Any] = ["type": "capture", "name": packed.title, "caption": packed.caption, "date": String(id.prefix(10)), "attached_to": [site],
                                   "tags": [Self.tag], "content_type": "application/zip", "attrs": ["session": id], "reason": "Sent from Room Capture"]
        let zip = try await store(packed.zip, bytes: packed.bytes, sha: packed.sha, name: id + ".zip", key: packed.key + ".zip", meta: meta,
                                  filing: { step(.filing) }) { step(.sending(min(1, Double($0) / total))) }
        // The answer to a repeat tells what was written the first time. Since then somebody may have moved or deleted it.
        let now = try await held(zip.id)
        var read: Reading?
        if now != nil {
            do { read = try await reading(zip.id) } catch { if Task.isCancelled || error is CancellationError { throw CancellationError() } }
        }
        // An earlier one under this key, and of no use: the list then offers to send it again.
        if let now, read == .nothing, now.deleted || now.sha != packed.sha {
            return Sent(id: now.id, code: now.code, site: now.site, sha: now.sha, read: read, attempt: attempt > 1 ? attempt : nil)
        }
        guard let now else { throw SendError.refused(Self.elsewhere) }
        guard !now.deleted else {
            throw SendError.refused("\(zip.code) was deleted in the catalog. Restore it there, or use Share instead.")
        }
        guard now.sha == packed.sha else { throw SendError.refused("The catalog has a different file as \(now.code).") }
        if !packed.preview.isEmpty {
            step(.sending(Double(zipBytes) / total))
            let meta: [String: Any] = ["type": "photo", "name": packed.title, "caption": "Preview of the capture", "date": String(id.prefix(10)), "attached_to": [zip.id],
                                       "content_type": "image/jpeg", "reason": "Sent from Room Capture"]
            _ = try await post(packed.preview, name: id + ".jpg", type: "image/jpeg", key: packed.key + ".jpg", meta: meta) { step(.sending(min(1, (Double(zipBytes) + Double($0)) / total))) }
        }
        return Sent(id: now.id, code: now.code, site: now.site, moved: now.site == site ? nil : true, sha: now.sha, files: packed.files, bytes: packed.content,
                    read: read, checked: true, attempt: attempt > 1 ? attempt : nil)
    }

    /// The progress bar moves in steps of a percent: a fast connection reports hundreds of times a second, and the camera needs the main thread.
    private final class Thin: @unchecked Sendable {
        private let lock = NSLock(), all: @Sendable (SendStep) -> Void
        private var last = ""
        init(_ f: @escaping @Sendable (SendStep) -> Void) { all = f }
        @Sendable func step(_ s: SendStep) {
            let now = switch s { case .packing(let p): "p\(Int(p * 100))"; case .sending(let p): "s\(Int(p * 100))"; case .filing: "f" }
            if lock.withLock({ defer { last = now }; return last != now }) { all(s) }
        }
    }

    private struct Packed: Sendable { var zip: URL; var bytes: Int64; var files: Int; var content: Int64; var sha: String; var key: String; var title: String; var caption: String; var preview: Data }

    #if FAULTS
    nonisolated(unsafe) static var fault: ((URL) -> Void)?      // sendtest breaks the zip before it is read back
    #endif

    /// Slow disk work, off the main thread and behind whatever a capture writes.
    private static func pack(_ dir: URL, _ name: String?, _ step: @escaping @Sendable (SendStep) -> Void) async throws -> Packed {
        let work = Task.detached(priority: .utility) { () throws -> Packed in
            let id = dir.lastPathComponent
            step(.packing(0))
            do {
                try Finalizer.run(dir)
                let preview = KeyFrame.make(dir).flatMap { try? Data(contentsOf: $0) } ?? Data()
                let all = try Finalizer.files(in: dir), content = all.reduce(0) { $0 + $1.bytes }
                if let free = try dir.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey]).volumeAvailableCapacityForImportantUsage, free < content + CaptureSettings.Upload.spareBytes { throw CocoaError(.fileWriteOutOfSpace) }
                let zip = try Zip.export(dir, into: zips.appendingPathComponent(id), stamp: stamp(id)) { step(.packing($0 * 0.6)) }
                #if FAULTS
                fault?(zip)
                #endif
                var h = SHA256(), bytes: Int64 = 0
                try Zip.check(zip, of: dir) { d in
                    h.update(data: d)
                    bytes += Int64(d.count)
                    step(.packing(0.6 + 0.4 * min(1, Double(bytes) / Double(max(1, content)))))
                }
                let info = try Data(contentsOf: dir.appendingPathComponent("session.json")), session = try? JSONDecoder().decode(SessionInfo.self, from: info)
                // Two phones can have a session of the same second; their session.json differs.
                let key = "room-capture.\(id).\(hex(SHA256.hash(data: info)).prefix(16))"
                let photos = all.count { Photo.isPhoto($0.name) }
                let length = id.contains("-walk") ? (session?.ended_t).map { String(format: ", %d:%02d min", Int($0) / 60, Int($0) % 60) } ?? "" : ""
                return Packed(zip: zip, bytes: bytes, files: all.count, content: content, sha: hex(h.finalize()), key: key, title: fit(name ?? Naming.title(Naming.heard(dir)).text ?? title(id)),
                              caption: "\(title(id).split(separator: ", ").last ?? ""), \(photos) photo\(photos == 1 ? "" : "s")\(length)\(session?.ended_cleanly == false ? ", was cut short" : "")", preview: preview)
            } catch let e as CocoaError where e.code == .fileWriteOutOfSpace {
                throw SendError.refused("Not enough storage. Uploading needs as much free space as the capture takes, plus 1 GB.")
            } catch is Zip.Broken {
                throw SendError.refused("The prepared file was damaged, so nothing was uploaded. The capture on this iPhone is fine. Try again.")
            } catch is CancellationError { throw CancellationError() } catch { throw SendError.refused("Couldn\u{2019}t prepare the upload: \(error.localizedDescription)") }
        }
        return try await withTaskCancellationHandler { try await work.value } onCancel: { work.cancel() }
    }

    /// The time in the session's name, as written: a retry in another time zone still makes the same zip.
    private static func stamp(_ id: String) -> DateComponents {
        let n = id.prefix(17).split(whereSeparator: { "-_".contains($0) }).compactMap { Int($0) }
        guard n.count == 4, n[0] >= 1980 else { return DateComponents(year: 1980, month: 1, day: 1, hour: 0, minute: 0, second: 0) }
        return DateComponents(year: n[0], month: n[1], day: n[2], hour: n[3] / 10000, minute: n[3] / 100 % 100, second: n[3] % 100)
    }

    /// The catalog takes a name of 200 bytes. An emoji or a Chinese character has several.
    private static func fit(_ name: String) -> String {
        var s = name
        while s.utf8.count > 200 { s.removeLast() }
        return s
    }

    /// "Walk, 2030-01-01 17:58"
    private static func title(_ id: String) -> String {
        let s = stamp(id)
        return (id.contains("-walk") ? "Walk" : "Photo") + String(format: ", %04d-%02d-%02d %02d:%02d", s.year!, s.month!, s.day!, s.hour!, s.minute!)
    }

    private static func hex(_ d: some Sequence<UInt8>) -> String { d.map { String(format: "%02x", $0) }.joined() }

    private func store(_ file: URL, bytes: Int64, sha: String, name: String, key: String, meta: [String: Any], filing: @escaping @Sendable () -> Void,
                       sent: @escaping @Sendable (Int64) -> Void) async throws -> Made {
        if bytes <= CaptureSettings.Upload.partBytes { return try await post(Data(contentsOf: file), name: name, type: "application/zip", key: key, meta: meta, sent: sent) }
        let count = Int((bytes + Int64(CaptureSettings.Upload.partBytes) - 1) / Int64(CaptureSettings.Upload.partBytes))
        guard count <= CaptureSettings.Upload.mostParts else { throw SendError.refused("This capture is over the catalog\u{2019}s 4 GB limit. Use Share instead.") }
        let f = try FileHandle(forReadingFrom: file)
        defer { try? f.close() }
        for round in 0..<2 {
            let (status, data) = try await call("GET", "uploads/\(key)")
            guard status == 200, let there = try? JSONDecoder().decode(Parts.self, from: data) else {
                throw SendError.refused(status == 404 ? "The catalog needs an update before it can accept a capture this large." : Self.refusal(status, data))
            }
            let arrived = Dictionary(there.parts.map { ($0.part, $0.size) }, uniquingKeysWith: { a, _ in a })
            for n in 0..<count {
                let start = Int64(n) * Int64(CaptureSettings.Upload.partBytes), size = Int(min(Int64(CaptureSettings.Upload.partBytes), bytes - start))
                if arrived[n] != size {
                    try f.seek(toOffset: UInt64(start))
                    guard let d = try f.read(upToCount: size), d.count == size else { throw SendError.refused("Couldn\u{2019}t read the prepared file. Try again.") }
                    let (status, data) = try await call("PUT", "uploads/\(key)/\(n)", headers: ["Content-Type": "application/octet-stream"], body: d) { sent(start + $0) }
                    guard status == 200 else { throw SendError.refused(Self.refusal(status, data)) }
                }
                sent(start + Int64(size))
            }
            filing()
            let body = try JSONSerialization.data(withJSONObject: ["parts": count, "sha256": sha, "filename": name, "meta": meta] as [String: Any], options: .sortedKeys)
            // The catalog puts the parts together before it answers.
            let (done, answer) = try await call("POST", "uploads/\(key)", headers: ["Content-Type": "application/json"], body: body, timeout: CaptureSettings.Upload.joinSeconds)
            if let s = Self.made(done, answer) { return s }
            // Parts that do not fit together are gone now: once more from the start.
            guard done == 400, round == 0 else { throw SendError.refused(Self.refusal(done, answer)) }
        }
        throw SendError.refused("The catalog didn\u{2019}t accept the upload.")
    }

    private func post(_ file: Data, name: String, type: String, key: String, meta: [String: Any], sent: @escaping @Sendable (Int64) -> Void) async throws -> Made {
        let edge = "room-capture-\(key.hashValue.magnitude)-edge"
        var b = Data("--\(edge)\r\nContent-Disposition: form-data; name=\"meta\"\r\n\r\n".utf8)
        b += try JSONSerialization.data(withJSONObject: meta, options: .sortedKeys)
        b += Data("\r\n--\(edge)\r\nContent-Disposition: form-data; name=\"file\"; filename=\"\(name)\"\r\nContent-Type: \(type)\r\n\r\n".utf8)
        b += file
        b += Data("\r\n--\(edge)--\r\n".utf8)
        let (status, data) = try await call("POST", "attachments", headers: ["Content-Type": "multipart/form-data; boundary=\(edge)", "Idempotency-Key": key], body: b, sent: sent)
        guard let s = Self.made(status, data) else { throw SendError.refused(Self.refusal(status, data)) }
        return s
    }

    /// Made now, or by an earlier try: the key holds a hash of the session, so "already saved" is this very session.
    private static func made(_ status: Int, _ data: Data) -> Made? {
        if status == 201 || status == 200 { return (try? JSONDecoder().decode(Result.self, from: data))?.entities.first }
        guard status == 409, let c = (try? JSONDecoder().decode(Refusal.self, from: data))?.conflicts?.first(where: { $0.code == "already_saved" }) else { return nil }
        return Made(id: c.entity.id, code: c.entity.code)
    }

    static let noHouse = "No house is shared with you yet. Ask the house owner for access."
    static let elsewhere = "The catalog has it already, in a house that isn\u{2019}t shared with you."
    static let viewOnly = "You can view this house, but not upload to it. Ask the house admin for edit access."

    private static func refusal(_ status: Int, _ data: Data) -> String {
        let r = try? JSONDecoder().decode(Refusal.self, from: data), why = r?.errors?.map(\.message).joined(separator: "; ") ?? ""
        // TODO(app): the sentence is for a catalog from before the code; without it once a build with the code is out.
        if status == 409, r?.code == "saved_elsewhere" || r?.conflicts?.isEmpty != false && r?.message == "this was already saved" { return elsewhere }
        if let m = why.isEmpty ? r?.message : why, !m.isEmpty { return "The catalog didn\u{2019}t accept the upload: \(m)" }
        return "The catalog didn\u{2019}t accept the upload (\(status))."
    }
}

/// What became of each session, kept outside the sessions. No secret in it.
struct SendLog {
    enum State: Codable, Equatable { case sent(Sent, at: Date), failed(String) }
    private let file: URL
    private(set) var states: [String: State]

    init(file: URL = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("sent.json")) {
        self.file = file
        states = (try? JSONDecoder().decode([String: State].self, from: Data(contentsOf: file))) ?? [:]
    }

    mutating func set(_ id: String, _ s: State?) {
        states[id] = s
        try? FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? JSONEncoder().encode(states).write(to: file, options: .atomic)
    }
}
