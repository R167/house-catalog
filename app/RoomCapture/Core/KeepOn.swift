// Something that others may switch off, such as the microphone in a phone call, and that comes back on by itself, but only while it is wanted.
import Foundation

final class KeepOn {
    private(set) var on = false
    private let open: () throws -> Void, close: () -> Void, watch: () -> [NSObjectProtocol]
    private var observers: [NSObjectProtocol] = []

    /// `watch` begins to listen for what calls `again`; `close` has to bear being called with nothing open.
    init(open: @escaping () throws -> Void, close: @escaping () -> Void, watch: @escaping () -> [NSObjectProtocol]) { (self.open, self.close, self.watch) = (open, close, watch) }

    /// A start that fails leaves nothing behind: what comes later must not switch on what nobody uses.
    func start() throws {
        guard !on else { return }
        (on, observers) = (true, watch())
        do { try open() } catch { stop(); throw error }
    }

    /// Whether it was wanted, and so is on again.
    func again() throws -> Bool {
        guard on else { return false }
        close()
        try open()
        return true
    }

    func stop() {
        on = false
        observers.forEach { NotificationCenter.default.removeObserver($0) }
        observers = []
        close()
    }

    deinit { observers.forEach { NotificationCenter.default.removeObserver($0) } }
}
