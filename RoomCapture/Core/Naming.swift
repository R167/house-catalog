// What a walk is called: a short title, as a person would give it. What the owner said it is, or the room and what the walk was about.
// Only words that were said and a room from a fixed list, only on this phone. The session's files stay as recorded; names are kept apart, in Names.
import Foundation

/// What was said in a walk, as far as its name goes.
struct Heard: Equatable, Sendable {
    var called: String?             // "call this one garage shelves", or "garage shelves" before the first capture
    var rooms: [String] = []        // only where somebody said to be in one
    var things: [String] = []       // one for each kind of thing that was captured, in order
    var shared: String?             // what most captures are: "outlets"
    var words: [String] = []        // everything said, without what was taken back
    var lines: [String] = []        // the same, capture by capture
}

/// A name the phone came up with. `guessed`: nobody said the room.
struct Title: Codable, Equatable, Sendable {
    var room: String?
    var topic: String?
    var guessed = false
    var things: [String] = []
    var rough: Bool?                // the language model could not be asked: worth another try later

    /// Without the question mark: what the owner accepts with one tap.
    var plain: String? { room.map { r in let t = topic.map { r + " " + $0 } ?? r; return t.prefix(1).uppercased() + t.dropFirst() } }
    var text: String? { plain.map { guessed ? $0 + "?" : $0 } }
    /// For the small line under the name.
    var captured: String? { things.isEmpty ? nil : Naming.capital(things.joined(separator: ", ")) }
}

enum Naming {
    static let limit = 50

    static func heard(_ dir: URL) -> Heard {
        let words = Finalizer.rows(Phrase.self, dir.appendingPathComponent("transcript.jsonl"))
            .flatMap { $0.words.isEmpty ? [Word(t0: $0.t0, t1: $0.t1, w: $0.text, conf: nil)] : $0.words }
        return heard(marks: Finalizer.rows(Event.self, dir.appendingPathComponent("events.jsonl")).filter { $0.type == "press" }.map(\.t), words: words)
    }

    static func heard(marks: [Double], words all: [Word]) -> Heard {
        let marks = marks.sorted()
        var out = Heard()
        var words = all.sorted { $0.t0 < $1.t0 }.flatMap { w in w.w.split(whereSeparator: \.isWhitespace).map { Word(t0: w.t0, t1: w.t1, w: String($0), conf: nil) } }
        // "Ignore that one" takes back the last thing captured before it was said.
        var ignored: Set<Int> = [], i = 0
        while i + 1 < words.count {
            if ["ignore", "disregard", "scratch", "forget"].contains(bare(words[i].w)), ["that", "this", "the"].contains(bare(words[i + 1].w)) {
                if let m = marks.lastIndex(where: { $0 <= words[i].t0 }) { ignored.insert(m) }
                var end = i + 2
                while end < words.count, ["last", "one"].contains(bare(words[end].w)) { end += 1 }
                words.removeSubrange(i..<end)
            } else { i += 1 }
        }
        // "Call this one garage shelves": the last time it is said counts.
        i = 0
        while i + 2 < words.count {
            guard ["call", "name", "title"].contains(bare(words[i].w)), ["this", "it"].contains(bare(words[i + 1].w)), !words[i].w.hasSuffix(",") else { i += 1; continue }
            var from = i + 2
            while from < words.count, ["one", "walk", "room", "the"].contains(bare(words[from].w)) { from += 1 }
            var end = from
            while end < words.count, end - from < 6, end == from || words[end].t0 - words[end - 1].t1 < 0.8 { end += 1; if let c = words[end - 1].w.last, ",.;:!?".contains(c) { break } }
            let name = words[from..<end].map { $0.w.trimmingCharacters(in: .punctuationCharacters) }.joined(separator: " ")
            guard name.contains(where: \.isLetter), name.count <= limit else { i += 1; continue }
            out.called = capital(name)
            words.removeSubrange(i..<end)
        }

        let first = marks.first ?? .infinity
        out.rooms = rooms(words, before: first)
        // "Entry porch area. Front door.": the place is said first, often in one breath with the first capture. Rooms named later as a thing do not count.
        if let (place, n) = place(words.map(\.w)) {
            out.rooms = [place] + out.rooms.filter { $0 != place }
            words.removeFirst(n)
        }
        if out.called == nil { out.called = opening(words.prefix { $0.t0 < first }.map(\.w)) }
        let said = share(words, among: marks)
        // "Garage shelves", "garage door", "garage light": what most captures begin with is where they are.
        if out.rooms.isEmpty {
            let kept = marks.indices.filter { !ignored.contains($0) && !said[$0].isEmpty }
            let begins = kept.compactMap { m -> String? in
                let w = said[m].map(bare).drop { filler.contains($0) }.map { $0 }
                return roomLength(w, at: 0).map { w[..<$0].joined(separator: " ") }
            }
            if let (room, n) = Dictionary(grouping: begins, by: { $0 }).mapValues(\.count).max(by: { $0.value < $1.value }), n >= 3, n * 2 >= kept.count { out.rooms = [room] }
        }
        var heads: [String: Int] = [:], forms: [String: String] = [:], captures = 0
        for m in marks.indices where !ignored.contains(m) {
            if !said[m].isEmpty { out.lines.append(said[m].joined(separator: " ")) }
            guard let new = item(said[m], notRooms: out.rooms) else { continue }
            captures += 1
            let last = new.split(separator: " ").last.map(String.init) ?? new, one = singular(last)
            heads[one, default: 0] += 1
            forms[one] = last.lowercased() == one ? forms[one] ?? plural(last) : last
            if !out.things.contains(where: { same($0, new) }) { out.things.append(new) }
        }
        if let (one, n) = heads.max(by: { ($0.value, $1.key) < ($1.value, $0.key) }), n >= 2, n * 2 > captures { out.shared = forms[one] }
        out.words = words.map { bare($0.w) }.filter { !$0.isEmpty }
        return out
    }

    /// Without the language model: what was said, or the room and what most captures are.
    static func title(_ h: Heard, guess: String? = nil) -> Title {
        if let c = h.called { return Title(room: c, things: h.things) }
        guard let room = h.rooms.isEmpty ? guess : h.rooms.prefix(2).joined(separator: " and ") else { return Title(things: h.things) }
        return Title(room: capital(room), topic: h.shared.flatMap { topic($0, room: room, h) }, guessed: h.rooms.isEmpty, things: h.things)
    }

    /// What the language model may add to a room: one to three words that name what was captured, and no more. Anything else is nil.
    static func topic(_ answer: String, room: String, _ h: Heard) -> String? {
        var text = answer.trimmingCharacters(in: .whitespacesAndNewlines.union(.init(charactersIn: ".\"")))
        if text.lowercased().hasPrefix(room.lowercased() + " ") { text = String(text.dropFirst(room.count + 1)) }       // "garage shelves" in the garage
        let w = text.split(separator: " ").map { bare(String($0)) }
        guard !text.contains(where: { ",;:?!/\n".contains($0) }), let first = w.first, let last = w.last, first != "and", last != "and" else { return nil }
        let content = w.filter { $0 != "and" }, said = Set(h.things.flatMap { $0.split(separator: " ").map { singular(bare(String($0))) } } + (h.shared.map { [singular($0)] } ?? [])), joined = h.things.joined().lowercased().replacingOccurrences(of: " ", with: "")
        guard content.count <= 3, w.count <= 4, w.count + room.split(separator: " ").count <= 5, text.count + room.count + 1 <= limit else { return nil }
        guard content.allSatisfy({ c in c.count > 1 && !filler.contains(c) && !stops.contains(c) && !vague.contains(c) && (said.contains(singular(c)) || c.count > 5 && joined.contains(c)) }) else { return nil }
        // "Office office desk" says nothing more.
        let inRoom = Set(room.split(separator: " ").map { singular(bare(String($0))) })
        guard !content.contains(where: { inRoom.contains(singular($0)) || places.contains($0) }) else { return nil }
        // Several of one kind: "outlets".
        if w.count == 1, w[0] == singular(w[0]), h.words.count(where: { singular($0) == w[0] }) > 1 { return plural(w[0]) }
        return zip(text.split(separator: " "), w).map { $0.dropFirst().contains(where: \.isUppercase) ? String($0) : $1 }.joined(separator: " ")
    }

    /// The place a walk begins with, and how many words that took: "entry porch area", or just "garage".
    private static func place(_ words: [String]) -> (String, Int)? {
        var from = 0, end = 0
        while from < words.count, filler.contains(bare(words[from])) { from += 1 }
        end = from
        while end < words.count { end += 1; if let c = words[end - 1].last, ",.;:!?".contains(c) { break } }
        var w = words[from..<end].map(bare)
        let area = w.last == "area"
        if area { w.removeLast() }
        guard !w.isEmpty, w.count <= 3, !w.contains(where: { stops.contains($0) || filler.contains($0) || vague.contains($0) && $0 != "room" }), area || roomLength(w, at: 0) == w.count else { return nil }
        return (w.joined(separator: " "), end)
    }

    /// "Garage", or "garage shelves", said before anything is captured.
    private static func opening(_ words: [String]) -> String? {
        for clause in split(words) {
            let c = Array(clause.drop { filler.contains(bare($0)) }), w = c.map(bare)
            guard !c.isEmpty, let n = roomLength(w, at: 0), w.count > n, w.count - n <= 3, !w[n...].contains(where: { stops.contains($0) || filler.contains($0) || vague.contains($0) }) else { continue }
            return capital(c.map { $0.dropFirst().contains(where: \.isUppercase) ? $0 : $0.lowercased() }.joined(separator: " "))
        }
        return nil
    }

    static func capital(_ s: String) -> String { s.prefix(1).uppercased() + s.dropFirst() }
    private static let vague = Set("thing things stuff item items room walk photo photos capture captures house home area wall".split(separator: " ").map(String.init))

    static func singular(_ s: String) -> String {
        let s = s.lowercased()
        if s == "shelves" || s == "bookshelves" { return s.dropLast(3) + "f" }
        if s.count > 4, ["ches", "shes", "xes", "sses"].contains(where: s.hasSuffix) { return String(s.dropLast(2)) }
        return s.count > 3 && s.hasSuffix("s") && !s.hasSuffix("ss") ? String(s.dropLast()) : s
    }
    private static func plural(_ s: String) -> String {
        if s.hasSuffix("shelf") { return s.dropLast() + "ves" }
        return s + (["ch", "sh", "x", "ss"].contains(where: s.hasSuffix) ? "es" : "s")
    }

    /// The words of each mark: those said in one breath with it, or nearest to it. The catalog does the same.
    private static func share(_ words: [Word], among marks: [Double]) -> [[String]] {
        var out = [[String]](repeating: [], count: marks.count), rest = words[...]
        func nearest(_ a: Double, _ b: Double) -> Int? {
            marks.indices.compactMap { m -> (Int, Double)? in
                let d = marks[m] > b ? marks[m] - b : marks[m] < a ? a - marks[m] : 0
                return d <= (marks[m] > b ? 8 : 12) ? (m, d) : nil
            }.min { $0.1 < $1.1 }?.0
        }
        while let first = rest.first {
            var n = 1
            while n < rest.count, rest[rest.startIndex + n].t0 - rest[rest.startIndex + n - 1].t1 < 0.8 { n += 1 }
            let run = rest.prefix(n)
            rest = rest.dropFirst(n)
            if marks.count(where: { $0 >= first.t0 && $0 <= run.last!.t1 }) > 1 { for w in run { if let m = nearest(w.t0, w.t1) { out[m].append(w.w) } } }
            else if let m = nearest(first.t0, run.last!.t1) { out[m] += run.map(\.w) }
        }
        return out
    }

    private static let filler = Set("okay ok so um uh er hmm oh oops sorry wait and then also now next well yeah yes right alright just like note see look let let's me i i'm we we've we're have has got this that these those it it's here here's there there's that's is are was the a an my our your some another other one generally basically maybe up down over".split(separator: " ").map(String.init))
    /// Where a description goes on to say where the thing is, or what it does.
    private static let stops = Set("by on in at under behind near next above below beside beneath against along inside outside between across around through that which who where when with without for from to into over up down here there is are was has goes controls connects connected plugged and or but so because overall".split(separator: " ").map(String.init))
    /// As the speech recognition writes it, and as it is written.
    private static let spelling = ["air gradient": "AirGradient"]

    /// "There's the light switch by the door." is "light switch". nil if no thing is named.
    private static func item(_ words: [String], notRooms rooms: [String]) -> String? {
        for clause in split(words) {
            var w = clause.drop { filler.contains(bare($0)) }
            // "Under the desk is the gaming PC"
            if let f = w.first, stops.contains(bare(f)) {
                guard let verb = w.firstIndex(where: { ["is", "are", "there's"].contains(bare($0)) }) else { continue }
                w = w[(verb + 1)...].drop { filler.contains(bare($0)) }
            }
            w = w.prefix { !stops.contains(bare($0)) }.prefix(4)
            guard var first = w.first else { continue }
            // A capital at the start says nothing; one inside, as in PC or iPad, does.
            if !first.dropFirst().contains(where: \.isUppercase) { first = first.lowercased() }
            let text = ([first] + w.dropFirst()).joined(separator: " ")
            if text.contains(where: \.isLetter), !rooms.contains(text.lowercased()), text.count <= limit { return spelling[text.lowercased()] ?? text }
        }
        return nil
    }

    private static let places = Set("office kitchen garage bathroom bedroom hallway hall closet basement attic den pantry studio workshop nursery library entryway foyer porch patio balcony shed loft lounge".split(separator: " ").map(String.init))
    private static let placesOfTwo = Set("living dining laundry family guest utility server storage mud sun play media back front".split(separator: " ").map(String.init))     // ... room
    private static let kinds = Set("entry back front main master primary guest upstairs downstairs kids kid's spare second big small home".split(separator: " ").map(String.init))

    /// Rooms only where somebody says to be in one: "we're in the garage", or before the first mark "this is the office" or just "office".
    private static func rooms(_ words: [Word], before: Double) -> [String] {
        var out: [String] = []
        for (n, clause) in split(words.map(\.w)).enumerated() {
            let w = clause.map(bare), intro = n < split(words.prefix { $0.t0 < before }.map(\.w)).count
            for i in w.indices {
                let left = w[..<i], open = left.drop { filler.contains($0) && !["we're", "i'm", "we", "i", "this", "here"].contains($0) }
                guard let n = roomLength(w, at: i) else { continue }
                let end = i + n
                // "This is the closet door" is not a room.
                guard end == w.count || ["and", "so", "with", "where", "here", "now", "again"].contains(w[end]) else { continue }
                let lead = open.joined(separator: " "), article = "(the |my |our |a )?"
                let there = (lead + (lead.isEmpty ? "" : " ")).range(of: "(^| )(we're|we are|i'm|i am|now|here) (now |here |back )?in \(article)$", options: .regularExpression) != nil
                let named = intro && (lead + (lead.isEmpty ? "" : " ")).range(of: "^((this|here) is |we're starting in |starting in |in )?\(article)$", options: .regularExpression) != nil
                if there || named {
                    let room = w[i..<end].joined(separator: " ")
                    if !out.contains(room) { out.append(room) }
                    break
                }
            }
        }
        return out
    }

    /// How many words from here name a room: "back bedroom" is two.
    private static func roomLength(_ w: [String], at i: Int) -> Int? {
        var end = i
        while end < w.count, end - i < 2, kinds.contains(w[end]), !(end + 1 < w.count && w[end + 1] == "room" && placesOfTwo.contains(w[end])) { end += 1 }
        if end + 1 < w.count, placesOfTwo.contains(w[end]), w[end + 1] == "room" { return end + 2 - i }
        return end < w.count && places.contains(w[end]) ? end + 1 - i : nil
    }

    private static func bare(_ s: String) -> String { s.lowercased().replacingOccurrences(of: "\u{2019}", with: "'").trimmingCharacters(in: .punctuationCharacters) }

    /// At every comma and stop.
    private static func split(_ words: [String]) -> [[String]] {
        var out: [[String]] = [[]]
        for w in words {
            let t = w.trimmingCharacters(in: .punctuationCharacters)
            if !t.isEmpty { out[out.count - 1].append(t) }
            if let c = w.last, ",.;:!?".contains(c) { out.append([]) }
        }
        return out.filter { !$0.isEmpty }
    }

    /// "Outlet", "outlets" and "power outlet" are one kind of thing: the first is enough.
    private static func same(_ a: String, _ b: String) -> Bool {
        func key(_ s: String) -> [String] { s.split(separator: " ").map { singular(String($0)) } }
        let x = key(a), y = key(b)
        return x.suffix(y.count) == y[...] || y.suffix(x.count) == x[...]
    }
}

/// The names the person gave, which nothing overwrites, and those the phone came up with. Kept outside the sessions, like SendLog:
/// a session stays byte for byte what was recorded and sent.
struct Names {
    /// Goes up when names are made in another way, so that old ones are made again.
    static let version = 1
    private struct Made: Codable { var version: Int; var titles: [String: Title] }

    private let file: URL, madeFile: URL
    private(set) var given: [String: String]
    private(set) var made: [String: Title]

    init(file: URL = URL.applicationSupportDirectory.appendingPathComponent("names.json")) {
        self.file = file
        madeFile = file.deletingPathExtension().appendingPathExtension("made.json")
        given = (try? Data(contentsOf: file)).flatMap { try? JSONDecoder().decode([String: String].self, from: $0) } ?? [:]
        let m = (try? Data(contentsOf: madeFile)).flatMap { try? JSONDecoder().decode(Made.self, from: $0) }
        made = m?.version == Self.version ? m!.titles : [:]
    }

    /// As it is shown and sent: a guess ends in a question mark until the person has accepted it.
    func name(_ id: String) -> String? { given[id] ?? made[id]?.text }

    /// The walks to name next, in order. `tried`: since the app was started, so one that cannot be named is not tried for ever.
    func waiting(_ ids: [String], tried: Set<String>) -> [String] {
        ids.filter { $0.contains("-walk") && !tried.contains($0) && given[$0] == nil && (made[$0] == nil || made[$0]!.rough == true) }
    }

    /// Nothing typed: back to the phone's own name.
    mutating func set(_ id: String, _ name: String?) {
        let n = name?.split(whereSeparator: \.isWhitespace).joined(separator: " ").prefix(80) ?? ""
        given[id] = n.isEmpty ? nil : String(n)
        write(given, file)
    }

    mutating func make(_ id: String, _ title: Title?) {
        made[id] = title
        write(Made(version: Self.version, titles: made), madeFile)
    }

    private func write(_ v: some Encodable, _ to: URL) {
        try? FileManager.default.createDirectory(at: to.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? JSONEncoder().encode(v).write(to: to, options: .atomic)
    }
}
