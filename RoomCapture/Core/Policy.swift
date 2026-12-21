// Decisions that do not need a phone to test.
import Foundation
import simd

/// When the walk takes a photo by itself. With video only once, if nothing was pressed before: in the first walk with video the others showed
/// nothing that the video did not. Without video the photos are all there is, and come by distance.
struct ContextPolicy {
    var minInterval = 2.0, maxInterval = 12.0
    var distance: Float = 0.8, angle: Float = 35 * .pi / 180
    var steady: Float = 0.5                         // rad/s: above this a photo would smear
    var maxBlur: Float = 2, patience = 5.0          // photo pixels for the one beside the video, and s to wait for such a moment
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
            return blur <= maxBlur || (t - asked! > patience && angularSpeed < steady)
        }
        guard let last else { return angularSpeed < steady }
        let dt = t - last.t
        guard dt >= minInterval else { return false }
        let moved = Geometry.distance(T, last.T), turned = Geometry.angle(T, last.T)
        let due = moved > distance || turned > angle || (dt > maxInterval && (moved > 0.15 || turned > 0.17))
        // After a while any picture beats none, even a slightly soft one.
        return due && angularSpeed < (dt > 2 * minInterval ? 2 * steady : steady)
    }
}

/// When a walk marks its place without a photo. ARKit corrects its map later, by up to 12 cm in one walk, and only marks tell by how much.
struct PinPolicy {
    private var last: (t: Double, T: simd_float4x4)?
    mutating func marked(t: Double, T: simd_float4x4) { last = (t, T) }
    mutating func newWorld() { last = nil }
    func wants(t: Double, T: simd_float4x4, trackingNormal: Bool) -> Bool {
        guard trackingNormal else { return false }
        guard let last else { return true }
        let dt = t - last.t
        return dt >= 2 && (dt > 10 || Geometry.distance(T, last.T) > 0.8 || Geometry.angle(T, last.T) > 35 * .pi / 180)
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
        self = freeBytes < 400_000_000 ? .critical : freeBytes < 3_000_000_000 ? .low : .ok
    }
}

/// A camera cannot really move this far between two frames: the world frame was corrected under it.
enum PoseJump {
    static func isJump(_ a: simd_float4x4, _ b: simd_float4x4, dt: Double) -> Bool {
        guard dt > 0, dt < 0.2 else { return false }
        return Geometry.distance(a, b) > 0.10 + 3 * Float(dt) || Geometry.angle(a, b) > 0.15 + 8 * Float(dt)
    }
}

/// How much of the sensors a walk keeps beside its photos.
enum StreamLevel: Int {
    case full, lessDepth, noVideo, off
    var video: Bool { self == .full || self == .lessDepth }
    /// Depth maps a second, 1.5 MB a minute for each. In the first real walk 5 a second showed 3 to 13 % less of the walls than 10.
    static let depthRate = 10.0
    var depthEvery: Double? { switch self { case .full: 1 / Self.depthRate; case .lessDepth, .noVideo: 1.0 / 3; case .off: nil } }
    var name: String { switch self { case .full: "everything"; case .lessDepth: "less depth"; case .noVideo: "no video, less depth"; case .off: "photos only" } }
}

/// Gives way to heat, a full phone, and the 4 GiB the catalog takes: first the depth rate, then the video, then the rest. Photos never.
struct StreamPolicy {
    private(set) var level = StreamLevel.full
    private var hotSince: Double?, betterSince: Double?
    static let patience = 60.0              // s: of heat before the video goes too, and of calm before anything comes back

    /// The new level and why, if it changes.
    mutating func next(t: Double, heat: ProcessInfo.ThermalState, free: Int64, used: Int64) -> (StreamLevel, String)? {
        hotSince = heat == .serious ? hotSince ?? t : nil
        let hot: StreamLevel = heat == .critical ? .off : heat == .serious ? (t - hotSince! >= Self.patience ? .noVideo : .lessDepth) : .full
        let room: StreamLevel = free < 1_500_000_000 ? .off : free < 2_200_000_000 ? .noVideo : free < 3_000_000_000 ? .lessDepth : .full
        let size: StreamLevel = used > 3_500_000_000 ? .off : used > 3_200_000_000 ? .noVideo : used > 2_800_000_000 ? .lessDepth : .full
        let want = [(hot, "the phone is hot"), (room, "the phone is nearly full"), (size, "the capture is getting large")].max { $0.0.rawValue < $1.0.rawValue }!
        guard want.0 != level else { betterSince = nil; return nil }
        if want.0.rawValue < level.rawValue {
            if betterSince == nil { betterSince = t }
            guard t - betterSince! >= Self.patience else { return nil }
            (level, betterSince) = (want.0, nil)
            return (level, level == .full ? "all is well again" : want.1)
        }
        (level, betterSince) = (want.0, nil)
        return (level, want.1)
    }
}
