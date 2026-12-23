// What is known of a single photo beside the picture: what was said while it was taken, and a note typed later.
import Foundation

struct PhotoWords: Equatable, Sendable {
    var said = "", note = ""

    /// nil for a walk.
    static func read(_ dir: URL, _ info: SessionInfo?) -> PhotoWords? {
        guard dir.lastPathComponent.contains("-photo") else { return nil }
        return PhotoWords(said: Finalizer.rows(Phrase.self, dir.appendingPathComponent("transcript.jsonl")).map(\.text).joined(separator: " "), note: info?.note ?? "")
    }

    /// Only for a capture that is finished and not uploaded. The note goes in session.json and not in a file of its own, because the key of an upload is
    /// a hash of that: after an upload whose answer was lost, the changed capture is a new one for the catalog, and not another file under the old key.
    static func save(note typed: String, in dir: URL) throws {
        guard !Finalizer.isPending(dir) else { throw CocoaError(.fileWriteNoPermission) }
        let url = dir.appendingPathComponent("session.json"), note = String(typed.trimmingCharacters(in: .whitespacesAndNewlines).prefix(CaptureSettings.Words.mostCharacters))
        var info = try JSONDecoder().decode(SessionInfo.self, from: Data(contentsOf: url))
        guard note != info.note ?? "" else { return }
        info.note = note.isEmpty ? nil : note
        try SessionWriter.encoder(pretty: true).encode(info).write(to: url, options: .atomic)
    }
}
