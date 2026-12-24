// A single photo and the words about it. The photo comes first: it is taken at the press, or as soon as the phone is steady, and never waits for the
// words. The sound runs beside it while the button is held. The capture is over once the photo is saved and the button was let go.
import Foundation

/// Main thread only. `later` does something after so many seconds; it is passed in, so that the checks do not wait.
final class HoldToTalk {
    private typealias Set = CaptureSettings.Words
    private let later: (Double, @escaping () -> Void) -> Void, record: () -> Bool, quiet: () -> Void, over: (Bool) -> Void
    private var photo = 0                           // which one, so that the clock of an earlier one does nothing
    private var open = false, undecided = false, taken = false, full = false
    private(set) var sounding = false

    /// `record` switches the microphone on and says whether that worked, `quiet` switches it off. `over`: true if the sound took all the time there is.
    init(later: @escaping (Double, @escaping () -> Void) -> Void, record: @escaping () -> Bool, quiet: @escaping () -> Void, over: @escaping (Bool) -> Void) {
        (self.later, self.record, self.quiet, self.over) = (later, record, quiet, over)
    }

    /// `talk`: with sound at once.
    func press(talk: Bool = false) {
        guard !open else { return }
        (open, undecided, taken, full, photo) = (true, true, false, false, photo + 1)
        if talk { return speak() }
        let n = photo
        later(Set.holdSeconds) { [weak self] in if let self, n == photo, undecided { speak() } }
    }

    /// The button was let go, a call came in, or the app was left. The words so far are kept.
    func release() {
        undecided = false
        if sounding { sounding = false; quiet() }
        settle()
    }

    /// The photo is saved, or could not be.
    func photoTaken() { taken = true; settle() }

    private func speak() {
        undecided = false
        sounding = record()
        guard sounding else { return settle() }
        let n = photo
        later(Set.mostSeconds) { [weak self] in if let self, n == photo, sounding { full = true; release() } }
    }

    private func settle() {
        guard open, taken, !undecided, !sounding else { return }
        open = false
        over(full)
    }

    /// The last words of a long text, for two lines on the screen.
    static func end(of text: String, _ most: Int = 80) -> String {
        guard text.count > most else { return text }
        let last = text.suffix(most)
        return "\u{2026} " + (last.firstIndex(of: " ").map { last[last.index(after: $0)...] } ?? last)
    }
}
