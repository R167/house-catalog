// Deleted sessions that can still be brought back. Deleting moves the folder out of the sessions, so nothing lists, counts or sends it,
// whatever happens to the app; what is found here at the next start is removed.
import Foundation

struct Trash: Sendable {
    let sessions: URL
    let bin: URL                                    // on the same disk, so that a move is one step: never half a session on either side

    /// Moves them out of the sessions. Gives those that went.
    func take(_ ids: [String]) -> [String] {
        try? FileManager.default.createDirectory(at: bin, withIntermediateDirectories: true)
        return move(ids, from: sessions, to: bin)
    }

    /// Brings them back as they were. Gives those that are back.
    func restore(_ ids: [String]) -> [String] {
        try? FileManager.default.createDirectory(at: sessions, withIntermediateDirectories: true)
        return move(ids, from: bin, to: sessions)
    }

    /// Those not removed yet: after a start, what the last run left behind.
    var waiting: [String] { ((try? FileManager.default.contentsOfDirectory(atPath: bin.path)) ?? []).sorted() }

    /// For good.
    func remove(_ ids: [String]) { for id in ids { try? FileManager.default.removeItem(at: bin.appendingPathComponent(id)) } }

    private func move(_ ids: [String], from: URL, to: URL) -> [String] {
        ids.filter { (try? FileManager.default.moveItem(at: from.appendingPathComponent($0), to: to.appendingPathComponent($0))) != nil }
    }
}
