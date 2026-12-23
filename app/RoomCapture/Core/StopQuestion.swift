// From Stop to the end of a walk. Whatever happens, one Stop ends it once: at once, or after an answer, after `answerSeconds`, or when the app is left.
import Foundation

/// Main thread only. `later` does something after so many seconds; it is passed in, so that the checks do not wait.
final class StopQuestion {
    typealias Found = (ScanReview?) -> Void
    private let later: (Double, @escaping () -> Void) -> Void, show: (ScanReview) -> Void, finish: () -> Void
    private(set) var review: ScanReview?
    private(set) var open = false           // Stop was tapped, and the walk goes on until there is an answer
    private var asked = 0

    init(later: @escaping (Double, @escaping () -> Void) -> Void, show: @escaping (ScanReview) -> Void, finish: @escaping () -> Void) { (self.later, self.show, self.finish) = (later, show, finish) }

    /// `find` looks for thin places, and may never answer. Without it the walk ends now.
    func stop(find: ((@escaping Found) -> Void)?) {
        guard !open else { return }
        guard let find else { return finish() }
        (open, asked) = (true, asked + 1)
        let n = asked
        find { [weak self] in self?.found($0, n) }
        later(CaptureSettings.Feedback.findSeconds) { [weak self] in self?.found(nil, n) }
    }

    private func found(_ r: ScanReview?, _ n: Int) {
        guard open, n == asked, review == nil else { return }
        guard let r else { return end() }
        review = r
        show(r)
        later(CaptureSettings.Feedback.answerSeconds) { [weak self] in if let self, n == asked { end() } }
    }

    func keepGoing() { close() }
    /// Finish was tapped, the time is up, or the app went to the background.
    func end() { if open { close(); finish() } }
    /// The walk ended another way.
    func close() { (open, review) = (false, nil) }
}
