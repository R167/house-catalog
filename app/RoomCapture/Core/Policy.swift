// Decisions that do not need a phone to test.
import Foundation
import simd

/// When the walk takes a photo by itself. With video only once, if nothing was pressed before: in the first walk with video the others showed
/// nothing that the video did not. Without video the photos are all there is, and come by distance.
struct ContextPolicy {
    private typealias Set = CaptureSettings.AutomaticPhotos
    private(set) var last: (t: Double, T: simd_float4x4)?
    private var any = false, asked: Double?

    mutating func saved(t: Double, T: simd_float4x4) { last = (t, T); any = true }
    /// Places in the old world mean nothing in a new one.
    mutating func newWorld() { last = nil }

    /// How far the picture moves over the sensor while it is exposed, in pixels of the large photo.
    static func blur(turning: Float, moving: Float, distance: Float?, focal: Float, exposure: Double) -> Float {
        (turning + moving / max(distance ?? 2, 0.3)) * focal * Float(exposure)
    }

    /// `blur` is nil while there is no video.
    mutating func wants(t: Double, T: simd_float4x4, blur: Float?, angularSpeed: Float, trackingNormal: Bool) -> Bool {
        guard trackingNormal else { return false }
        if let blur {
            guard !any else { return false }
            asked = asked ?? t
            return blur <= Set.mostBlurPixels || (t - asked! > Set.patienceSeconds && angularSpeed < Set.steadyRadiansPerSecond)
        }
        guard let last else { return angularSpeed < Set.steadyRadiansPerSecond }
        let dt = t - last.t
        guard dt >= Set.leastSeconds else { return false }
        let moved = Geometry.distance(T, last.T), turned = Geometry.angle(T, last.T)
        let due = moved > Set.meters || turned > Set.radians || (dt > Set.mostSeconds && (moved > 0.15 || turned > 0.17))
        // After a while any picture beats none, even a slightly soft one.
        return due && angularSpeed < (dt > 2 * Set.leastSeconds ? 2 : 1) * Set.steadyRadiansPerSecond
    }
}

/// When a walk marks its place without a photo.
struct PinPolicy {
    private var last: (t: Double, T: simd_float4x4)?
    mutating func marked(t: Double, T: simd_float4x4) { last = (t, T) }
    mutating func newWorld() { last = nil }
    func wants(t: Double, T: simd_float4x4, trackingNormal: Bool) -> Bool {
        guard trackingNormal else { return false }
        guard let last else { return true }
        let dt = t - last.t, set = CaptureSettings.Pins.self
        return dt >= set.leastSeconds && (dt > set.mostSeconds || Geometry.distance(T, last.T) > set.meters || Geometry.angle(T, last.T) > set.radians)
    }
}

/// The one place that decides whether the camera and LiDAR run: always, except behind a page (info, files and what they open) and in the background.
/// Whatever is being recorded comes first: pausing in the middle would lose its place in the room.
struct CameraSwitch {
    var ready = false                               // the app has started up
    var pageOpen = false
    var away = false                                // in the background
    var recording = false                           // a walk, or a photo being taken
    var stillsWaiting = false                       // photos asked for just before Stop, not taken yet
    private(set) var isOn = false

    var wanted: Bool { ready && (!pageOpen && !away || recording || stillsWaiting) }
    /// A paused session keeps its mesh and frames, and iOS closes a large app in the background first. A pause behind a page is short.
    var mayForget: Bool { away && !isOn }

    enum Step { case start, stop }
    /// What has to be done now, once; nil if it already is as wanted.
    mutating func settle() -> Step? {
        guard wanted != isOn else { return nil }
        isOn = wanted
        return isOn ? .start : .stop
    }
}

enum StorageLevel: String {
    case ok, low, critical
    init(freeBytes: Int64) {
        self = freeBytes < CaptureSettings.Limits.stopBytes ? .critical : freeBytes < CaptureSettings.Limits.lowBytes ? .low : .ok
    }
}

/// A camera cannot really move this far between two frames: the world frame was corrected under it.
enum PoseJump {
    /// `tracking`: at `b`. While ARKit begins, its first place is a guess that it corrects at once; when it is lost or shaken, no place counts.
    static func isJump(_ a: simd_float4x4, _ b: simd_float4x4, dt: Double, tracking: Tracking) -> Bool {
        let set = CaptureSettings.Path.self
        guard dt > 0, dt < set.jumpGapSeconds, tracking.state == "normal" || tracking.reason == "initializing" else { return false }
        return Geometry.distance(a, b) > set.jumpMeters + set.jumpMetersPerSecond * Float(dt) || Geometry.angle(a, b) > set.jumpRadians + set.jumpRadiansPerSecond * Float(dt)
    }
}

/// How much of the sensors a walk keeps beside its photos.
enum StreamLevel: Int {
    case full, lessDepth, hot, veryHot, noVideo, off
    var video: Bool { picturesPerSecond != nil }
    var picturesPerSecond: Double? {
        switch self { case .full, .lessDepth: Double(CaptureSettings.Video.picturesPerSecond); case .hot: CaptureSettings.Heat.hotPerSecond; case .veryHot: CaptureSettings.Heat.veryHotPerSecond; case .noVideo, .off: nil }
    }
    /// Seconds.
    var depthEvery: Double? {
        switch self { case .full: 1 / CaptureSettings.Depth.mapsPerSecond; case .hot, .veryHot: picturesPerSecond.map { 1 / $0 }; case .lessDepth, .noVideo: 1 / CaptureSettings.Depth.fewerMapsPerSecond; case .off: nil }
    }
    var name: String { switch self { case .full: "everything"; case .lessDepth: "less depth"; case .hot: "less video, less depth"; case .veryHot: "little video, little depth"; case .noVideo: "no video, less depth"; case .off: "photos only" } }
}

/// Gives way to heat, a full phone, and the 4 GiB the catalog takes. For space: first the depth rate, then the video, then the rest. Heat only makes video
/// and depth slower and never ends them: without video the walk takes large photos by itself, which show less and did not cool a phone in ten minutes. Photos never go.
struct StreamPolicy {
    private(set) var level = StreamLevel.full
    private var betterSince: Double?
    private typealias Set = CaptureSettings.Limits

    /// The new level and why, if it changes.
    mutating func next(t: Double, heat: ProcessInfo.ThermalState, free: Int64, used: Int64) -> (StreamLevel, String)? {
        let hot: StreamLevel = heat == .critical ? .veryHot : heat == .serious ? .hot : .full
        let room: StreamLevel = free < Set.photosOnlyBytes ? .off : free < Set.noVideoBytes ? .noVideo : free < Set.lowBytes ? .lessDepth : .full
        let size: StreamLevel = used > Set.photosOnlyAboveBytes ? .off : used > Set.noVideoAboveBytes ? .noVideo : used > Set.largeBytes ? .lessDepth : .full
        let want = [(hot, "the phone is hot"), (room, "the phone is nearly full"), (size, "the capture is getting large")].max { $0.0.rawValue < $1.0.rawValue }!
        guard want.0 != level else { betterSince = nil; return nil }
        if want.0.rawValue < level.rawValue {
            if betterSince == nil { betterSince = t }
            guard t - betterSince! >= Set.patienceSeconds else { return nil }
            (level, betterSince) = (want.0, nil)
            return (level, level == .full ? "all is well again" : want.1)
        }
        (level, betterSince) = (want.0, nil)
        return (level, want.1)
    }
}
