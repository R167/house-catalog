// The rows written to disk. Field names are the file format; the format description explains them (references/capture-format.md of the skill house-capture).
import Foundation

let formatVersion = 1, formatMinor = 6

struct SessionInfo: Codable {
    var format = formatVersion
    var format_minor: Int? = formatMinor        // what was added since, see the format description; a reader of an older one finds all it knows
    var id: String                          // also the folder and zip name
    var mode: String                        // "photo" | "walk"
    var started_utc: String
    var ended_utc: String?
    var ended_t: Double?
    var ended_cleanly: Bool?                // false: the app was killed; everything up to ended_t is here
    var device: String
    var os: String
    var lidar: Bool
    var app: App?                           // the app that recorded it
    var settings: RecordedSettings? = .init()       // with which it was recorded; nil before format 1.4
    var feedback: FeedbackLog?              // walks: what the dots and hints cost; nil before format 1.5
    var note: String?                       // photos: what the person typed about it; nil before format 1.6
    var video_format: String?
    var locale: String?
    var clock = Clock()
    var conventions = Conventions()
    var worlds: [World]?                    // the last three are filled in when the session is finalized
    var audio: Audio?
    var files: [FileEntry]?

    struct App: Codable { var version: String; var build: String }
    struct Clock: Codable {
        var unit = "s"
        var zero = "started_utc"
        var started_uptime: Double = 0      // device seconds since boot at t = 0
        var note = "every t, t0 and t1 in every file is seconds since the session started, on the device's monotonic clock"
    }
    struct Conventions: Codable {
        var length = "metres"
        var world = "right-handed, +y up (against gravity); origin and heading arbitrary per world id"
        var camera = "+x right, +y up, -z forward, in the sensor-native landscape image"
        var matrices = "nested rows; T maps camera to world for column vectors"
        var pixels = "(0,0) is the centre of the upper-left pixel, x right, y down, in the stored unrotated image"
        var depth = "along the optical axis, not along the ray"
        var images = "stored unrotated with no EXIF rotation; turn clockwise by upright_cw_deg to view upright"
    }
    struct World: Codable { var index: Int; var id: String; var t: Double; var reason: String }
    struct Audio: Codable {
        var file: String
        var rate: Int
        var segments: [Segment]             // at_s: position in the file; t: the same moment on the session clock
        struct Segment: Codable { var at_s: Double; var t: Double; var duration_s: Double }
    }
    struct FileEntry: Codable { var name: String; var bytes: Int64 }
}

/// The live feedback of a walk. It changed nothing that was recorded; this is to learn what it costs.
struct FeedbackLog: Codable, Equatable {
    var battery_start: Float?               // 0 to 1
    var battery_end: Float?
    var plugged_in: Bool?                   // at the start or at the end
    var heat_start: String?                 // nominal, fair, serious, critical
    var heat_end: String?
    var looks = 0
    var left_out = 0                        // the look before was still being worked on
    var look_ms_median: Float?
    var look_ms_most: Float?
    var off_s = 0.0                         // the phone was hot or nearly full
    var dots = 0
    var bright = 0
    var light_median: Float?                // ARKit's estimate, lumens
    var light_least: Float?
    var hints = 0
    var map: Bool?                          // the setting to show one after Stop
    var answer: String?                     // to it: done, keep_going or none; nil: there was no map
}

struct Tracking: Codable, Equatable {
    var state: String                       // "normal" | "limited" | "unavailable"
    var reason: String?                     // initializing, relocalizing, excessive_motion, insufficient_features
}

struct Hit: Codable {
    var source: String                      // depth | mesh | plane | estimated_plane
    var position: [Float]
    var distance: Float
    var normal: [Float]
    var surface: String?                    // wall, floor, ceiling, table, seat, window, door
    var plane_id: String?
}

extension Hit {
    var isUsable: Bool { (position + normal + [distance]).allSatisfy(\.isFinite) }
}

struct PhotoRef: Codable {
    var file: String                        // .heic, or .jpg: captures before 1.4, and where HEIC could not be made
    var width: Int
    var height: Int
    var source: String                      // "highres" | "video"
    var t: Double
    var K: [[Float]]
    var T: [[Float]]                        // as tracked when the photo was taken
    var T_refined: [[Float]]?               // after later corrections of the world map; prefer it
    var exposure_s: Double?
}

struct DepthRef: Codable {
    var file: String
    var type = "float32_le"                 // metres
    var confidence: String?
    var confidence_type = "uint8"           // 0 low, 1 medium, 2 high
    var shape: [Int]                        // [height, width], row-major
    var same_frame: Bool                    // false: from the nearest video frame, with its own t and T
    var t: Double
    var K: [[Float]]
    var T: [[Float]]
}

struct Press: Codable {
    var t: Double
    var T: [[Float]]
    var hit: Hit?
}

struct ConventionCheck: Codable {           // the same world point projected by ARKit and by us
    var world: [Float]
    var arkit_px: [Float]
    var own_px: [Float]
}

struct Still: Codable {
    var id: String
    var kind: String                        // "photo" | "mark" | "context"
    var trigger: String                     // "press" | "automatic"
    var t: Double
    var world: String
    var tracking: Tracking
    var placement_trusted: Bool             // tracking was normal: the pose can be compared with the rest of `world`
    var mapping: String?
    var photo: PhotoRef
    var depth: DepthRef?
    var up_camera: [Float]
    var upright_cw_deg: Int
    var hit: Hit?
    var hits: [Hit]
    var press: Press?
    var speed_mps: Float
    var turn_rps: Float
    var blur_px: Float?                     // expected from that, the exposure and the distance, in pixels of a photo `settings.photo.longest_px` wide, before 1.4 one 4032 wide
    var check: ConventionCheck?
}

extension Still {
    /// Leaves out what is no number. A reader refuses it, and with it the photo or the whole capture.
    mutating func dropNonNumbers() {
        hits.removeAll { !$0.isUsable }
        if hit?.isUsable == false { hit = nil }
        if press?.hit?.isUsable == false { press?.hit = nil }
        if !speed_mps.isFinite { speed_mps = 0 }
        if !turn_rps.isFinite { turn_rps = 0 }
        if blur_px?.isFinite == false { blur_px = nil }
        if photo.exposure_s?.isFinite == false { photo.exposure_s = nil }
        if let c = check, !(c.world + c.arkit_px + c.own_px).allSatisfy(\.isFinite) { check = nil }
    }
}

struct PathRow: Codable { var t: Double; var world: String; var T: [[Float]]; var tracking: String }

struct Event: Codable {
    var t: Double
    var type: String
    var world: String
    var detail: String?
    var still: String?
    var T: [[Float]]?
    var T_before: [[Float]]?
    var hit: Hit?
    var utc: String?
}

struct PlaneRow: Codable {
    var world: String
    var id: String
    var alignment: String                   // horizontal | vertical
    var surface: String?
    var center: [Float]
    var normal: [Float]
    var width: Float
    var height: Float
    var T: [[Float]]
    var boundary: [[Float]]                 // world points
}

struct AnchorRow: Codable { var still: String; var T: [[Float]] }      // `still` may name a pin

/// One row of pins.json.
struct PinRow: Codable { var id: String; var t: Double; var world: String; var T: [[Float]]; var T_refined: [[Float]]? }

/// One line of heading.jsonl: a hint, since metal and wiring indoors turn a compass.
struct HeadingRow: Codable, Equatable {
    var t: Double
    var magnetic_deg: Double                // of the top of the phone, clockwise from magnetic north
    var accuracy_deg: Double                // how far off it may be, by the phone's own account; negative: not valid
    var valid: Bool
    var field_ut: [Double]                  // microtesla, on the axes of the phone held upright: x right, y to its top, z out of the screen

    init(t: Double, magnetic: Double, accuracy: Double, field: [Double]) {
        (self.t, magnetic_deg, accuracy_deg, valid, field_ut) = (t, magnetic, accuracy, accuracy >= 0, field)
    }

    /// The compass stamps with the time of day, everything else goes by the clock since the start of the phone. An impossible stamp counts as now.
    static func time(of stamp: Date, now: Date, uptime: Double, start: Double) -> Double {
        let age = now.timeIntervalSince(stamp)
        return uptime - (0...5 ~= age ? age : 0) - start
    }

    /// Lets through as many as the settings say. They come faster while the phone turns.
    struct Pace {
        private var due = -Double.infinity
        mutating func takes(_ t: Double) -> Bool {
            let every = 1 / CaptureSettings.Compass.readingsPerSecond
            guard t >= due - 0.01 else { return false }
            due = t - due < every ? due + every : t + every
            return true
        }
    }
}

struct Word: Codable { var t0: Double; var t1: Double; var w: String; var conf: Double? }
struct Phrase: Codable { var t0: Double; var t1: Double; var text: String; var words: [Word] }
struct AudioRow: Codable { var file: String; var sample: Int; var t: Double; var rate: Int }

extension ISO8601DateFormatter {
    static func stamp(_ d: Date) -> String {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f.string(from: d)
    }
}
