// The live side of ScanCoverage: when it looks, when it rests, what it says, and what it cost. It never holds on to anything of ARKit, and
// whoever offers a look never waits: when the one before is still being worked on, this one is left out, and counted.
import Foundation
import simd

/// One hint at a time, then a pause, so that it does not nag. The time is passed in.
struct HintPolicy {
    enum Hint: String { case slow = "Slow down", dark = "Too dark. Turn on a light.", far = "Point at a wall or floor nearby"
        // Not from this policy: they stay for as long as the dots are gone.
        case hot = "Dots are off until your iPhone cools down. Still recording.", full = "Dots are off because storage is low. Still recording."
    }
    private typealias Set = CaptureSettings.Feedback
    private(set) var hint: Hint?
    private(set) var given = 0
    private var fastSince: Double?, darkSince: Double?, bareSince: Double?, until = -Double.infinity

    /// `light`: ARKit's estimate. `bare`: no dot is near, as outdoors. `quiet`: something else on the screen asks for attention.
    mutating func next(t: Double, turning: Float, light: Double?, bare: Bool = false, quiet: Bool) -> Hint? {
        fastSince = turning > Set.mostRadiansPerSecond ? fastSince ?? t : nil
        darkSince = light.map { $0 < Set.darkLumens } == true ? darkSince ?? t : nil
        bareSince = bare && !quiet && fastSince == nil && darkSince == nil ? bareSince ?? t : nil
        if hint != nil {
            if quiet || t >= until { hint = nil; until = t + Set.pauseSeconds }
        } else if !quiet, t >= until {
            hint = fastSince.map { t - $0 >= Set.fastSeconds } == true ? .slow : darkSince.map { t - $0 >= Set.darkSeconds } == true ? .dark
                : bareSince.map { t - $0 >= Set.bareSeconds } == true ? .far : nil
            if hint != nil { until = t + Set.hintSeconds; given += 1 }
        }
        return hint
    }
}

/// The dots are the first to go when the phone is hot or nearly full, and come back only after it was well for a while.
struct FeedbackPolicy {
    private(set) var on = true
    /// Why there are no dots, for as long as there are none.
    private(set) var why: HintPolicy.Hint?
    private var wellSince: Double?
    mutating func next(t: Double, heat: ProcessInfo.ThermalState, free: Int64) -> Bool {
        let hot = heat == .serious || heat == .critical
        if hot || free < CaptureSettings.Feedback.leastFreeBytes { (on, wellSince, why) = (false, nil, hot ? .hot : .full); return false }
        if !on {
            wellSince = wellSince ?? t
            on = t - wellSince! >= CaptureSettings.Limits.patienceSeconds
            if on { why = nil }
        }
        return on
    }
}

/// Everything but `work` is called on the main thread.
final class ScanGuide: @unchecked Sendable {
    private let queue = DispatchQueue(label: "session.guide", qos: .utility), lock = NSLock()
    private var busy = false, bare = false  // under the lock
    private var coverage = ScanCoverage(), milliseconds: [Float] = []       // on the queue
    private var policy = FeedbackPolicy(), last = -Double.infinity, offFrom: Double?
    private var hints = HintPolicy(), worlds = 1
    private var lights: [Float] = []
    private(set) var log = FeedbackLog()
    /// Dots for the screen, on the guide's queue; none when it rests.
    var onDots: (([SIMD4<Float>]) -> Void)?

    /// Whether a look is wanted now. Free space and heat decide first.
    func wants(t: Double, heat: ProcessInfo.ThermalState, free: Int64) -> Bool {
        guard t - last >= 1 / CaptureSettings.Feedback.looksPerSecond - 0.005 else { return false }
        let before = policy.on
        if !policy.next(t: t, heat: heat, free: free) {
            last = t
            if before { offFrom = t; queue.async { [self] in onDots?([]) } }
            return false
        }
        if let from = offFrom { log.off_s += t - from; offFrom = nil }
        last = t
        guard !lock.withLock({ busy }) else { log.left_out += 1; return false }
        return true
    }

    func take(_ r: ScanReading) {
        lock.withLock { busy = true }
        log.looks += 1
        queue.async { [self] in
            let begin = DispatchTime.now().uptimeNanoseconds
            coverage.take(r)
            let dots = coverage.drawn()
            onDots?(dots)
            if milliseconds.count < 40_000 { milliseconds.append(Float(DispatchTime.now().uptimeNanoseconds - begin) / 1e6) }       // two hours of them
            lock.withLock { (busy, bare) = (false, coverage.settled && dots.isEmpty) }
        }
    }

    func hint(t: Double, turning: Float, light: Double?, quiet: Bool) -> HintPolicy.Hint? {
        if let light, light.isFinite, t >= lightDue, lights.count < 40_000 { lights.append(Float(light)); lightDue = t + 1 }
        return hints.next(t: t, turning: turning, light: light, bare: policy.on && lock.withLock { bare }, quiet: quiet) ?? (quiet ? nil : policy.why)
    }
    private var lightDue = -Double.infinity

    /// Places in the old world mean nothing in the new one.
    func newWorld() {
        if log.looks > 0 { worlds += 1 }
        queue.async { [self] in coverage = ScanCoverage(); lock.withLock { bare = false }; onDots?([]) }
    }

    /// The map of the whole walk. nil if it would lack a part: the guide rested for a while, or what was scanned before lies in another world.
    func map(then: @escaping (ScanMap?) -> Void) {
        guard log.off_s == 0, offFrom == nil, worlds == 1 else { return then(nil) }
        queue.async { [self] in
            let r = coverage.map()
            DispatchQueue.main.async { then(r) }
        }
    }
    #if DEBUG
    /// Until all that was taken is worked on: the invented walk comes at once, where a phone has one look at a time.
    func settle() { queue.sync {} }
    #endif
    func answered(_ answer: String) { log.answer = answer }

    /// What it was and what it cost, for session.json.
    func finish(t: Double, then: @escaping (FeedbackLog) -> Void) {
        if let from = offFrom { log.off_s += t - from; offFrom = nil }
        log.hints = hints.given
        let l = lights.sorted()
        if !l.isEmpty { (log.light_median, log.light_least) = (l[l.count / 2], l[0]) }
        let log = log
        queue.async { [self] in
            var log = log
            let ms = milliseconds.sorted()
            if !ms.isEmpty { (log.look_ms_median, log.look_ms_most) = (ms[ms.count / 2], ms[ms.count - 1]) }
            (log.dots, log.bright) = coverage.counts
            onDots?([])
            then(log)
        }
    }
}
