// Makes the title of a saved walk from what was said, on this phone. The room is the one that was said, or one the words plainly point to.
// The language model only adds what the walk was about, and Naming.topic checks it. It does not choose the room: on real walks it called two
// offices a bedroom. Nor are photos named from the picture: it called a bed a phone. Without Apple Intelligence only the topic is missing.
import Foundation
import FoundationModels

enum Titles {
    /// What stands in one kind of room, and how much it says. Two points make a guess, and signs of two rooms make none.
    private static let signs: [(room: String, points: Int, words: [String])] = [
        ("bedroom", 2, ["nightstand", "headboard"]), ("bedroom", 1, ["bed", "mattress", "dresser"]),
        ("office", 1, ["desk"]), ("office", 1, ["pc", "computer", "monitor", "printer"]),
        ("kitchen", 2, ["stove", "dishwasher"]), ("kitchen", 1, ["oven", "refrigerator", "fridge", "microwave"]),
        ("bathroom", 2, ["toilet", "bathtub"]), ("bathroom", 1, ["shower"]),
        ("laundry", 1, ["washer"]), ("laundry", 1, ["dryer"]),
        ("living room", 1, ["sofa", "couch"]), ("living room", 1, ["tv", "television", "fireplace"]),
        ("garage", 2, ["lawnmower", "workbench"]), ("garage", 1, ["car", "mower"]), ("garage", 1, ["garage"])]
    /// The same in the catalog's words: the `use` of an area.
    private static let uses = ["living room": "living"]

    static func guess(_ said: [String]) -> String? {
        let words = Set(said.map(Naming.singular))
        var points: [String: Int] = [:]
        for s in signs where !words.isDisjoint(with: s.words) { points[s.room, default: 0] += s.points }
        guard points.count == 1, let one = points.first, one.value >= 2 else { return nil }
        return one.key
    }

    /// "Robin Bedroom" if the house has one bedroom only; two of a kind cannot be told apart.
    static func name(_ room: String, house: [String: [String]]) -> String {
        guard let names = house[uses[room] ?? room], names.count == 1, !names[0].isEmpty, names[0].count <= 24 else { return room }
        return names[0]
    }

    /// The whole of it, for one saved walk. Cancelled when a recording begins.
    static func title(_ dir: URL, house: [String: [String]] = [:]) async throws -> Title {
        let heard = Naming.heard(dir)
        var t = plain(heard, house: house)
        if heard.called == nil, let room = t.room, heard.things.count > 1 {
            do { if let topic = try await topic(room, heard) { t.topic = topic } } catch { t.rough = true }
        }
        try Task.checkCancellation()
        return t
    }

    /// The same without the language model.
    static func plain(_ dir: URL, house: [String: [String]]) -> Title { plain(Naming.heard(dir), house: house) }
    private static func plain(_ h: Heard, house: [String: [String]]) -> Title { Naming.title(h, guess: guess(h.words).map { name($0, house: house) }) }

    private struct NoModel: Error {}

    /// What the walk was about, in the words for what was captured. nil: the room says it all, or the answer was not usable.
    private static func topic(_ room: String, _ h: Heard) async throws -> String? {
        let model = SystemLanguageModel(guardrails: .permissiveContentTransformations)
        guard model.availability == .available else { throw NoModel() }
        let object = DynamicGenerationSchema(name: "Title", properties: [
            .init(name: "room", schema: .init(name: "Room", anyOf: [room])),
            .init(name: "topic", description: "one to three words, or \"none\"", schema: .init(type: String.self))])
        let session = LanguageModelSession(model: model, instructions: """
            You give a short title to a recording of a person walking through a room and naming things. The title is the room and a topic. \
            The topic says in one to three words what the recording is mainly about: the one or two main things, like "piano and rug", or the kind of thing that comes up most, like "paintings". \
            Use only words the person said. Never make a list. If many unrelated things are named and none stands out, the topic is "none".
            """)
        let lines = h.lines.joined(separator: "\n").prefix(4000)
        let answer = try await session.respond(to: Prompt("Room: \(room)\nWhat the person said, one thing on each line:\n\(lines)"), schema: GenerationSchema(root: object, dependencies: []),
                                               options: GenerationOptions(temperature: 0)).content
        let t = try answer.value(String.self, forProperty: "topic")
        #if os(macOS)
        print("       the model's topic:", t)
        #endif
        guard try answer.value(String.self, forProperty: "room") == room else { return nil }
        return Naming.topic(t, room: room, h)
    }
}
