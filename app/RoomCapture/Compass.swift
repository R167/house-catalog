// The compass during a walk: which way the phone's magnetometer points, a few times a second. It asks for no permission, and takes no place on the map:
// location updates are never started. ARKit knows nothing of it.
import CoreLocation
import QuartzCore

final class Compass: NSObject, CLLocationManagerDelegate {
    private let manager = CLLocationManager()
    private let onReading: (HeadingRow) -> Void, onEnd: (String) -> Void
    private let start: Double
    private var pace = HeadingRow.Pace()

    /// `start` is the uptime at t = 0. nil for a phone without a compass. Call it on the main thread, where the readings arrive too.
    init?(start: Double, onReading: @escaping (HeadingRow) -> Void, onEnd: @escaping (String) -> Void) {
        guard CLLocationManager.headingAvailable() else { return nil }
        (self.start, self.onReading, self.onEnd) = (start, onReading, onEnd)
        super.init()
        manager.delegate = self
        manager.headingOrientation = .portrait          // the top of the phone, however it is held: the format says so
        manager.headingFilter = kCLHeadingFilterNone
        manager.startUpdatingHeading()
    }

    func stop() { manager.stopUpdatingHeading(); manager.delegate = nil }

    func locationManager(_ manager: CLLocationManager, didUpdateHeading h: CLHeading) {
        let t = HeadingRow.time(of: h.timestamp, now: Date(), uptime: CACurrentMediaTime(), start: start)
        guard pace.takes(t) else { return }
        onReading(HeadingRow(t: t, magnetic: h.magneticHeading, accuracy: h.headingAccuracy, field: [h.x, h.y, h.z]))
    }

    /// Never the system's screen that asks to wave the phone about. Without it the readings only say that they are poor.
    func locationManagerShouldDisplayHeadingCalibration(_ manager: CLLocationManager) -> Bool { false }

    /// `headingFailure` is a strong magnet nearby, and passes. After `denied` nothing would come any more.
    func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {
        guard (error as? CLError)?.code == .denied else { return }
        stop()
        onEnd(error.localizedDescription)
    }
}
