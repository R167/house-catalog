// For a moment after Capture, a close-up of what was under the crosshair in the photo just taken: is the label readable, or is another photo needed?
// It only shows. Nothing waits for it, and it takes no tap.
import CoreGraphics
import Foundation

/// Main thread only. `later` does something after so many seconds; it is passed in, so that the checks do not wait.
final class PhotoCheck {
    private let later: (Double, @escaping () -> Void) -> Void, show: (CGImage?) -> Void
    private var last = 0                            // which press; only its photo is shown
    private var showing = false

    init(later: @escaping (Double, @escaping () -> Void) -> Void, show: @escaping (CGImage?) -> Void) { (self.later, self.show) = (later, show) }

    /// Capture was tapped. The close-up before goes, so that nobody takes it for the new one. Give what this returns to `taken`.
    func pressed() -> Int { close(); return last }

    /// The photo is on disk. Too late if another was taken meanwhile, or the walk has ended.
    func taken(_ press: Int, _ picture: CGImage) {
        guard press == last else { return }
        showing = true
        show(picture)
        later(CaptureSettings.CloseUp.seconds) { [weak self] in if let self, press == last { close() } }
    }

    func close() {
        last += 1
        if showing { showing = false; show(nil) }
    }
}
