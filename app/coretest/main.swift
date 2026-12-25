// Runs on the Mac. Checks the app's geometry on the synthetic session, then writes that session again with the app's own
// writer, finalizer and zip, once ended normally and once "killed", for the Python tests to read.
//   coretest SYNTH_DIR OUT_DIR
import AVFoundation
import CoreVideo
import Foundation
import CoreImage
import ImageIO
@testable import Core
import simd

var failures = 0
func check(_ name: String, _ ok: Bool, _ detail: String = "") {
    if !ok { failures += 1 }
    print("  \(ok ? "ok  " : "FAIL") \(name) \(detail)")
}
func matrix(_ r: [[Float]]) -> simd_float4x4 { simd_float4x4(rows: r.map { SIMD4($0[0], $0[1], $0[2], $0[3]) }) }
func matrix3(_ r: [[Float]]) -> simd_float3x3 { simd_float3x3(rows: r.map { SIMD3($0[0], $0[1], $0[2]) }) }
func near(_ a: SIMD3<Float>, _ b: SIMD3<Float>, _ tol: Float) -> Bool { simd_distance(a, b) < tol }

/// Plays the generator's frames to the app's recorder at the pace of the phone, 60 a second; every second one is a repeat. `speed`: how much faster.
func play(_ from: URL, to r: StreamRecorder, speed: Double, until: Int = .max) throws {
    struct Film: Decodable { struct F: Decodable { var t: Double; var T: [[Float]] }; var K: [[Float]]; var size: [Int]; var depth: [Int]; var frames: [F] }
    let film = try JSONDecoder().decode(Film.self, from: Data(contentsOf: from.appendingPathComponent("frames.json")))
    let rgb = try Data(contentsOf: from.appendingPathComponent("rgb")), depth = try Data(contentsOf: from.appendingPathComponent("depth")), conf = try Data(contentsOf: from.appendingPathComponent("conf"))
    let (w, h, dw, dh) = (film.size[0], film.size[1], film.depth[0], film.depth[1]), begin = ProcessInfo.processInfo.systemUptime
    func buffer(_ w: Int, _ h: Int, _ f: OSType) -> CVPixelBuffer {
        var b: CVPixelBuffer?
        CVPixelBufferCreate(nil, w, h, f, [kCVPixelBufferIOSurfacePropertiesKey: [:]] as CFDictionary, &b)
        return b!
    }
    for i in 0..<min(until, film.frames.count * 2) {
        let n = i / 2, f = film.frames[n], image = buffer(w, h, kCVPixelFormatType_420YpCbCr8BiPlanarFullRange)
        CVPixelBufferLockBaseAddress(image, [])
        let Y = CVPixelBufferGetBaseAddressOfPlane(image, 0)!.assumingMemoryBound(to: UInt8.self), C = CVPixelBufferGetBaseAddressOfPlane(image, 1)!.assumingMemoryBound(to: UInt8.self)
        let ys = CVPixelBufferGetBytesPerRowOfPlane(image, 0), cs = CVPixelBufferGetBytesPerRowOfPlane(image, 1)
        rgb.withUnsafeBytes { p in
            let p = p.bindMemory(to: UInt8.self)
            for y in 0..<h { for x in 0..<w {
                let o = ((n * h + y) * w + x) * 3, (r, g, b) = (Float(p[o]), Float(p[o + 1]), Float(p[o + 2])), l = 0.2126 * r + 0.7152 * g + 0.0722 * b
                Y[y * ys + x] = UInt8(max(0, min(255, l.rounded())))
                if x % 2 == 0, y % 2 == 0 {
                    C[y / 2 * cs + x] = UInt8(max(0, min(255, (128 + (b - l) / 1.8556).rounded())))
                    C[y / 2 * cs + x + 1] = UInt8(max(0, min(255, (128 + (r - l) / 1.5748).rounded())))
                }
            } }
        }
        CVPixelBufferUnlockBaseAddress(image, [])
        for (k, v) in [(kCVImageBufferYCbCrMatrixKey, kCVImageBufferYCbCrMatrix_ITU_R_709_2), (kCVImageBufferColorPrimariesKey, kCVImageBufferColorPrimaries_ITU_R_709_2), (kCVImageBufferTransferFunctionKey, kCVImageBufferTransferFunction_ITU_R_709_2)] { CVBufferSetAttachment(image, k, v, .shouldPropagate) }
        let d = buffer(dw, dh, kCVPixelFormatType_DepthFloat32), c = buffer(dw, dh, kCVPixelFormatType_OneComponent8), m = min(n / 2, depth.count / (dw * dh * 4) - 1)
        for (b, from, size) in [(d, depth, 4), (c, conf, 1)] {
            CVPixelBufferLockBaseAddress(b, [])
            from.withUnsafeBytes { p in for y in 0..<dh { memcpy(CVPixelBufferGetBaseAddress(b)! + y * CVPixelBufferGetBytesPerRow(b), p.baseAddress! + (m * dh + y) * dw * size, dw * size) } }
            CVPixelBufferUnlockBaseAddress(b, [])
        }
        let wait = begin + Double(i) / 60 / speed - ProcessInfo.processInfo.systemUptime
        if wait > 0 { Thread.sleep(forTimeInterval: wait) }
        r.take(.init(t: f.t + Double(i % 2) / 60, world: "w-a", T: matrix(f.T), K: matrix3(film.K), tracking: "normal", exposure: 0.008, image: image, depth: d, confidence: c))
    }
}
/// Waits for the signal, and fails the check `what` when it does not come.
func wait(_ s: DispatchSemaphore, for what: String, _ seconds: Int = 30) {
    if s.wait(timeout: .now() + .seconds(seconds)) != .success { check(what, false, "not within \(seconds) s") }
}
// Started by the test below, to be killed in the middle.
if CommandLine.arguments[1] == "--play" {
    try play(URL(fileURLWithPath: CommandLine.arguments[2]), to: StreamRecorder(dir: URL(fileURLWithPath: CommandLine.arguments[3]), video: .init()), speed: 2)
    Thread.sleep(forTimeInterval: 60)
}

let src = URL(fileURLWithPath: CommandLine.arguments[1]), out = URL(fileURLWithPath: CommandLine.arguments[2])
let json = JSONDecoder()
func text(_ n: String) throws -> Data { try Data(contentsOf: src.appendingPathComponent(n)) }

print("conventions, worked by hand")
let K = simd_float3x3(rows: [[100, 0, 50], [0, 100, 40], [0, 0, 1]])
let cam = PinholeCamera(K: K, T: matrix_identity_float4x4, width: 101, height: 81)
check("right of centre is +x, below is -y, depth is -z", near(cam.unproject([150, 140], depth: 2), [2, -2, -2], 1e-5))
check("projection inverts it", simd_distance(cam.project([2, -2, -2])!, [150, 140]) < 1e-3)
check("identity pose is upright landscape", cam.uprightClockwiseDegrees == 0)
// Portrait: the device is turned so that the stored image's left edge is up, i.e. camera x points down.
let portrait = simd_float4x4(rows: [[0, 1, 0, 0], [-1, 0, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]])
check("camera x down is portrait: turn 90 clockwise", PinholeCamera(K: K, T: portrait, width: 101, height: 81).uprightClockwiseDegrees == 90)
check("ray meets triangle", abs((Geometry.intersect(origin: .zero, direction: [0, 0, -1], [-1, -1, -3], [1, -1, -3], [0, 1, -3]) ?? 0) - 3) < 1e-5)

print("app geometry on the synthetic stills")
var stills: [(Still, Data, Data, Data)] = []
for id in 1...7 {
    let s = try json.decode(Still.self, from: text(String(format: "stills/%04d.json", id)))
    let depth = try text(s.depth!.file), conf = try text(s.depth!.confidence!)
    stills.append((s, try text(s.photo.file), depth, conf))
    let h = s.depth!.shape[0], w = s.depth!.shape[1]
    let photo = PinholeCamera(K: matrix3(s.photo.K), T: matrix(s.photo.T), width: s.photo.width, height: s.photo.height)
    let grid = PinholeCamera(K: matrix3(s.depth!.K), T: matrix(s.depth!.T), width: w, height: h)
    let r = photo.resampled(width: w, height: h)
    check("\(s.id) depth intrinsics", simd_distance(r.K.columns.2, grid.K.columns.2) < 0.01 && abs(r.K.columns.0.x - grid.K.columns.0.x) < 0.01)
    check("\(s.id) upright", photo.uprightClockwiseDegrees == s.upright_cw_deg, "\(s.upright_cw_deg)")
    let g = DepthGrid(values: depth.withUnsafeBytes { Array($0.bindMemory(to: Float.self)) }, confidence: [UInt8](conf), camera: grid)
    // The true centre hit, in the live frame, seen from the depth camera.
    let truth = SIMD3<Float>(s.hit!.position[0], s.hit!.position[1], s.hit!.position[2])
    if let hit = g.surface(at: grid.project(truth)!) {
        let d = simd_distance(truth, grid.origin)
        check("\(s.id) centre surface", near(hit.position, truth, 0.03) && abs(hit.distance - d) < 0.03,
              String(format: "off by %.3f m at %.2f m, normal y %.2f", simd_distance(hit.position, truth), d, hit.normal.y))
    } else { check("\(s.id) centre surface", id == 3 || id == 4, "none (glass has no sure depth)") }
}

print("a camera that is no number")
do {
    var lens = cam; lens.K = simd_float3x3(rows: [[.nan, 0, .nan], [0, .nan, .nan], [0, 0, 1]])
    var place = cam; place.T.columns.3.x = .nan
    var far = cam; far.T.columns.3.y = .infinity
    var none = cam; none.K = simd_float3x3(0)
    check("is seen, and a good one is used", cam.isUsable && PinholeCamera(K: K, T: portrait, width: 101, height: 81).isUsable && ![lens, place, far, none].contains { $0.isUsable })
    let bad = Hit(source: "mesh", position: [1, 2, 3], distance: 1, normal: [.nan, .nan, .nan]), good = Hit(source: "depth", position: [1, 2, 3], distance: 1, normal: [0, 1, 0])
    var s = stills[0].0
    s.hits = [bad, good]; s.hit = bad; s.press = Press(t: 1, T: matrix_identity_float4x4.rows, hit: bad)
    s.speed_mps = .nan; s.turn_rps = .infinity; s.blur_px = .nan; s.photo.exposure_s = .nan; s.check = ConventionCheck(world: [.nan, 0, 0], arkit_px: [0, 0], own_px: [])
    s.dropNonNumbers()
    check("what is no number leaves the photo's row, the rest stays", s.hits.count == 1 && s.hits[0].source == "depth" && s.hit == nil && s.press != nil && s.press?.hit == nil && s.blur_px == nil && s.check == nil && (try? SessionWriter.encoder().encode(s)) != nil)
    let base = FileManager.default.temporaryDirectory.appendingPathComponent("nan-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: base) }
    let w = try SessionWriter(root: base, info: SessionInfo(id: "x-walk", mode: "walk", started_utc: "2030-01-01T10:00:00.000Z", device: "synthetic", os: "0", lidar: true))
    var said = 0
    w.onError = { _ in said += 1 }
    for (t, T) in [(1.0, cam.T), (2.0, place.T), (3.0, far.T), (4.0, cam.T)] { w.append(PathRow(t: t, world: "w", T: T.rows, tracking: "normal"), to: "poses.jsonl") }
    w.sync()
    let text = try String(contentsOf: w.dir.appendingPathComponent("poses.jsonl"), encoding: .utf8)
    check("a row with one is not written, the others are", Finalizer.rows(PathRow.self, w.dir.appendingPathComponent("poses.jsonl")).map(\.t) == [1, 4] && !text.contains("nan") && !text.contains("inf") && said == 0, text.count.description)
}

print("the session's row")
do {
    var info = SessionInfo(id: "x-walk", mode: "walk", started_utc: "2030-01-01T10:00:00.000Z", device: "synthetic", os: "0", lidar: true)
    info.app = .init(version: "1.0", build: "7")
    let row = try JSONSerialization.jsonObject(with: SessionWriter.encoder().encode(info)) as? [String: Any]
    check("says which app wrote it", row?["app"] as? [String: String] == ["version": "1.0", "build": "7"])
}

print("the settings")
do {
    let row = try JSONSerialization.jsonObject(with: SessionWriter.encoder().encode(SessionInfo(id: "x-walk", mode: "walk", started_utc: "", device: "", os: "", lidar: true))) as! [String: Any]
    let said = row["settings"] as? [String: [String: Any]] ?? [:]
    func says(_ group: String, _ name: String, _ want: Double) -> Bool { (said[group]?[name] as? Double).map { abs($0 - want) < 1e-6 } ?? false }
    check("a capture says with which it was made", says("video", "pictures_per_s", Double(CaptureSettings.Video.picturesPerSecond)) && says("video", "bits_per_s", 4_500_000)
          && says("photo", "quality", CaptureSettings.Photo.heicQuality) && says("depth", "maps_per_s", CaptureSettings.Depth.mapsPerSecond) && says("sound", "bits_per_s", Double(CaptureSettings.Sound.bitsPerSecond))
          && said["video"]?["codec"] as? String == "hvc1" && said["photo"]?["format"] as? String == "heic", "\(said)")
    let old = try json.decode(SessionInfo.self, from: text("session.json"))
    check("one from before says nothing, and is not given today's", old.settings == nil)
    let film = StreamRecorder.videoSettings([1440, 1080], bitsPerSecond: 4_500_000), inner = film[AVVideoCompressionPropertiesKey] as? [String: Any]
    check("the video's encoder gets them", film[AVVideoCodecKey] as? AVVideoCodecType == CaptureSettings.Video.codec && inner?[AVVideoAverageBitRateKey] as? Int == 4_500_000
          && inner?[AVVideoExpectedSourceFrameRateKey] as? Int == CaptureSettings.Video.picturesPerSecond && inner?[AVVideoMaxKeyFrameIntervalDurationKey] as? Int == CaptureSettings.Video.keyPictureSeconds)
    // Noise, whose size tells the quality.
    var b: CVPixelBuffer?, seed: UInt32 = 7
    CVPixelBufferCreate(nil, 640, 480, kCVPixelFormatType_420YpCbCr8BiPlanarFullRange, [kCVPixelBufferIOSurfacePropertiesKey: [:]] as CFDictionary, &b)
    CVPixelBufferLockBaseAddress(b!, [])
    let Y = CVPixelBufferGetBaseAddressOfPlane(b!, 0)!.assumingMemoryBound(to: UInt8.self)
    for i in 0..<CVPixelBufferGetBytesPerRowOfPlane(b!, 0) * 480 { seed = seed &* 1_664_525 &+ 1_013_904_223; Y[i] = UInt8(seed >> 24) }
    memset(CVPixelBufferGetBaseAddressOfPlane(b!, 1)!, 128, CVPixelBufferGetBytesPerRowOfPlane(b!, 1) * 240)
    CVPixelBufferUnlockBaseAddress(b!, [])
    let noise = CIImage(cvPixelBuffer: b!), draw = CIContext(), space = CGColorSpace(name: CGColorSpace.sRGB)!, key = kCGImageDestinationLossyCompressionQuality as CIImageRepresentationOption
    func heic(_ q: Double) -> Int {
        let d = NSMutableData(), to = CGImageDestinationCreateWithData(d, "public.heic" as CFString, 1, nil)!
        CGImageDestinationAddImage(to, draw.createCGImage(noise, from: noise.extent, format: .RGBA8, colorSpace: space)!,
                                   [kCGImageDestinationLossyCompressionQuality: q, kCGImageDestinationEmbedThumbnail: CaptureSettings.Photo.embedsThumbnail] as CFDictionary)
        return CGImageDestinationFinalize(to) ? d.length : 0
    }
    for (name, made, quality, size) in [
        ("HEIC", Photo.heic(noise), CaptureSettings.Photo.heicQuality, heic),
        ("JPEG", Photo.jpeg(noise), CaptureSettings.Photo.jpegQuality, { draw.jpegRepresentation(of: noise, colorSpace: space, options: [key: $0])?.count ?? 0 }),
    ] as [(String, Data?, Double, (Double) -> Int)] {
        let got = made?.count ?? 0, near = [quality - 0.3, quality, 1].map { abs(size($0) - got) }
        check("the \(name) encoder gets its quality", near[1] < near[0] && near[1] < near[2], "\(got), off by \(near)")
    }
}

print("what a person can switch")
do {
    let name = "coretest.settings", d = UserDefaults(suiteName: name)!
    d.removePersistentDomain(forName: name); defer { d.removePersistentDomain(forName: name) }
    check("a switch that nobody touched has its default", Setting.allCases.allSatisfy { $0.isOn(in: d) == $0.isOnAtFirst } && !Setting.map.isOnAtFirst)
    d.set(true, forKey: Setting.map.rawValue)
    check("then what was chosen", Setting.map.isOn(in: d))
}

print("what a person can pick")
do {
    let name = "coretest.picks", d = UserDefaults(suiteName: name)!
    d.removePersistentDomain(forName: name); defer { d.removePersistentDomain(forName: name) }
    func made(_ photo: String?, _ video: String?) -> [Int] {
        d.set(photo, forKey: "photoSize"); d.set(video, forKey: "videoSize")
        let s = RecordedSettings.chosen(in: d)
        return [s.photo.longest_px, s.video.tallest_px, s.video.bits_per_s]
    }
    check("untouched, and with one that an update took away: 8 MP and 1440 x 1080", made(nil, nil) == [3264, 1080, 4_500_000] && made("huge", "8k") == [3264, 1080, 4_500_000] && RecordedSettings() == .chosen(in: d))
    check("the others", made("large", "small") == [4032, 720, 2_475_000] && made("standard", "large") == [3264, 1440, 6_900_000])
    d.set(true, forKey: "closeUpAfterPhoto")
    let on = RecordedSettings.chosen(in: d).photo.close_up, before17 = try? json.decode(RecordedSettings.Photo.self, from: Data(#"{"format":"heic","longest_px":3264,"quality":0.7,"jpeg_quality":0.9,"thumbnail":true}"#.utf8))
    d.removeObject(forKey: "closeUpAfterPhoto")
    check("whether close-ups are on, off at first; a capture from before says nothing of it, and is read", on == true && RecordedSettings.chosen(in: d).photo.close_up == false && before17 != nil && before17?.close_up == nil)
    // The recorder uses what session.json says, though somebody picks another meanwhile.
    let base = FileManager.default.temporaryDirectory.appendingPathComponent("picks-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: base) }
    var info = SessionInfo(id: "x-walk", mode: "walk", started_utc: "", device: "", os: "", lidar: true)
    _ = made("large", "small"); info.settings = .chosen(in: d)
    let w = try SessionWriter(root: base, info: info)
    _ = made("standard", "large")
    check("a walk keeps what it began with", try w.settings == json.decode(SessionInfo.self, from: Data(contentsOf: w.dir.appendingPathComponent("session.json"))).settings && w.settings == .init(photo: .large, video: .small))
    var b: CVPixelBuffer?
    CVPixelBufferCreate(nil, 1920, 1440, kCVPixelFormatType_420YpCbCr8BiPlanarFullRange, [kCVPixelBufferIOSurfacePropertiesKey: [:]] as CFDictionary, &b)
    for (size, want) in [(VideoSize.small, [960, 720]), (.large, [1920, 1440])] {
        let dir = base.appendingPathComponent(size.rawValue)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let r = StreamRecorder(dir: dir, video: RecordedSettings(video: size).video), over = DispatchSemaphore(value: 0)
        for i in 0..<3 { r.take(.init(t: Double(i) / 15, world: "w", T: matrix_identity_float4x4, K: simd_float3x3([1300, 0, 0], [0, 1300, 0], [959.5, 719.5, 1]), tracking: "normal", exposure: nil, image: b!, depth: nil, confidence: nil)); r.sync() }
        r.finish { over.signal() }; wait(over, for: "the \(size) video is finished")
        let row = Finalizer.rows(FrameRow.self, dir.appendingPathComponent("frames.jsonl")).first, k = Float(want[1]) / 1440
        let seen = try await AVURLAsset(url: dir.appendingPathComponent("video/000.mov")).loadTracks(withMediaType: .video).first?.load(.naturalSize)
        check("\(size) video is \(want[0]) x \(want[1]), and its camera fits", seen == CGSize(width: want[0], height: want[1]) && row?.size == want && abs((row?.K?[0][0] ?? 0) - 1300 * k) < 0.01, "\(String(describing: seen)) \(String(describing: row))")
    }
}

print("units")
do {
    let feet = [0, 0.2, 0.3, 1.8, 1.83, 2.31].map { LengthUnit.feet.text($0) }
    check("feet and inches, never 12 of them", feet == ["0 in", "8 in", "1 ft 0 in", "5 ft 11 in", "6 ft 0 in", "7 ft 7 in"], "\(feet)")
    check("meters", LengthUnit.meters.text(2.31) == "2.31 m")
    let at = ["en_US", "en_GB", "de_DE", "en_US@measure=metric"].map { LengthUnit.usual(in: Locale(identifier: $0)) }
    check("at first what the region uses, or what the phone is set to", at == [.feet, .meters, .meters, .meters], "\(at)")
    let name = "coretest.units", d = UserDefaults(suiteName: name)!
    defer { d.removePersistentDomain(forName: name) }
    d.set("meters", forKey: "lengthUnit")
    let picked = LengthUnit.chosen(in: d)
    d.set("cubits", forKey: "lengthUnit")
    check("then what was picked, if there is still such a one", picked == .meters && LengthUnit.chosen(in: d) == .atFirst)
}

print("the compass")
do {
    let good = HeadingRow(t: 1.5, magnetic: 271.25, accuracy: 12, field: [3.5, -20, -41.25]), bad = HeadingRow(t: 1.75, magnetic: 10, accuracy: -1, field: [0, 0, 90])
    let line = String(decoding: try SessionWriter.line(good)!, as: UTF8.self)
    check("its line", line == #"{"accuracy_deg":12,"field_ut":[3.5,-20,-41.25],"magnetic_deg":271.25,"t":1.5,"valid":true}"#, line)
    check("one that the phone calls invalid is kept, and marked", !bad.valid && bad.accuracy_deg == -1 && (try? SessionWriter.line(bad)) != nil)
    let now = Date(timeIntervalSince1970: 1_900_000_000)
    func time(_ ago: Double) -> Double { HeadingRow.time(of: now.addingTimeInterval(-ago), now: now, uptime: 1010, start: 1000) }
    check("on the capture's own clock; a stamp that cannot be counts as now", abs(time(0.25) - 9.75) < 1e-6 && time(-3) == 10 && time(9000) == 10)
    var pace = HeadingRow.Pace()
    let taken = (0..<600).count { pace.takes(Double($0) / 60) }
    check("as often as the settings say", abs(Double(taken) - 10 * CaptureSettings.Compass.readingsPerSecond) <= 1, "\(taken) in 10 s")
}

print("the photo files")
do {
    let fm = FileManager.default, dir = fm.temporaryDirectory.appendingPathComponent("photo-\(UUID().uuidString)")
    try fm.createDirectory(at: dir.appendingPathComponent("stills"), withIntermediateDirectories: true)
    defer { try? fm.removeItem(at: dir) }
    // As large as the phone's: black, but for the upper left quarter and a soft spot on the right.
    let (w, h) = (4032, 3024)
    var b: CVPixelBuffer?
    CVPixelBufferCreate(nil, w, h, kCVPixelFormatType_420YpCbCr8BiPlanarFullRange, [kCVPixelBufferIOSurfacePropertiesKey: [:]] as CFDictionary, &b)
    let pixels = b!
    CVPixelBufferLockBaseAddress(pixels, [])
    for (plane, rows) in [(0, h), (1, h / 2)] {
        let at = CVPixelBufferGetBaseAddressOfPlane(pixels, plane)!, step = CVPixelBufferGetBytesPerRowOfPlane(pixels, plane)
        for y in 0..<rows { memset(at + y * step, plane == 0 ? 0 : 128, w); if plane == 0, y < h / 2 { memset(at + y * step, 220, w / 2) } }
        if plane == 0 { for y in 580..<660 { for x in 2980..<3060 { (at + y * step + x).storeBytes(of: UInt8(220 * exp(-(pow(Double(x) - 3019.5, 2) + pow(Double(y) - 619.5, 2)) / 200)), as: UInt8.self) } } }
    }
    CVPixelBufferUnlockBaseAddress(pixels, [])
    func look(_ d: Data) -> (type: String, size: [Int], turned: Bool, corners: [Bool]) {
        guard let s = CGImageSourceCreateWithData(d as CFData, nil), let p = CGImageSourceCopyPropertiesAtIndex(s, 0, nil) as? [CFString: Any], let i = CGImageSourceCreateImageAtIndex(s, 0, nil) else { return ("no picture", [], false, []) }
        var small = [UInt8](repeating: 0, count: 16)
        small.withUnsafeMutableBytes { CGContext(data: $0.baseAddress, width: 4, height: 4, bitsPerComponent: 8, bytesPerRow: 4, space: CGColorSpaceCreateDeviceGray(), bitmapInfo: 0)!.draw(i, in: CGRect(x: 0, y: 0, width: 4, height: 4)) }
        return (CGImageSourceGetType(s)! as String, [i.width, i.height], (p[kCGImagePropertyOrientation] as? Int ?? 1) != 1, [0, 3, 12, 15].map { small[$0] > 128 })
    }
    let (sw, sh) = Photo.size(w, h, most: 3264), made = Photo.file("stills/0001", of: pixels, most: 3264)!, seen = look(made.data)
    check("HEIC, whole, and unturned", made.name == "stills/0001.heic" && seen == ("public.heic", [sw, sh], false, [true, false, false, false]), "\(made.name) \(seen)")
    // Without options ImageIO gives only one that is in the file.
    let small320 = CGImageSourceCreateThumbnailAtIndex(CGImageSourceCreateWithData(made.data as CFData, nil)!, 0, nil)
    var corner = [UInt8](repeating: 0, count: 16)
    if let small320 { corner.withUnsafeMutableBytes { CGContext(data: $0.baseAddress, width: 4, height: 4, bitsPerComponent: 8, bytesPerRow: 4, space: CGColorSpaceCreateDeviceGray(), bitmapInfo: 0)!.draw(small320, in: CGRect(x: 0, y: 0, width: 4, height: 4)) } }
    check("a thumbnail is in it, turned as the photo is", small320?.width == 320 && small320?.height == 240 && [0, 3, 12, 15].map { corner[$0] > 128 } == [true, false, false, false], "\(String(describing: small320))")
    for (what, broken) in [("nothing", nil), ("no picture", Data([1, 2, 3])), ("one of another size", Photo.heic(CIImage(cvPixelBuffer: small())))] as [(String, Data?)] {
        let f = Photo.file("stills/0002", of: pixels, most: 3264, heic: { _ in broken })!, seen = look(f.data)
        check("the encoder gives \(what): the photo is kept as JPEG", f.name == "stills/0002.jpg" && seen == ("public.jpeg", [sw, sh], false, [true, false, false, false]), "\(f.name) \(seen)")
    }
    check("8 MP, a smaller one as it is, and one of another shape", (sw, sh) == (3264, 2448) && Photo.size(1920, 1440, most: 3264) == (1920, 1440) && Photo.size(3024, 4032, most: 3264) == (2448, 3264) && Photo.size(4224, 2376, most: 3264) == (3264, 1836)
          && Photo.picture(small(), most: 3264).extent.size == CGSize(width: 640, height: 480))
    // Upright on the screen, the light quarter is at the upper right, and the middle of the photo is where it ends. A third of 2448, and 7/12 of that.
    let close = Photo.closeUp(of: pixels, most: 3264).flatMap { Photo.jpeg(CIImage(cgImage: $0)) }.map(look)
    check("the close-up is the middle of the photo as it is saved, as the screen shows it", close.map { $0.size == [816, 476] && $0.corners == [false, true, false, false] } ?? false, "\(String(describing: close))")
    let whole = Photo.file("stills/0003", of: pixels, most: PhotoSize.large.longestPixels)!
    check("12 MP as the camera gave it", look(whole.data).size == [4032, 3024], "\(look(whole.data))")
    // The spot is where the camera of the saved size sees it: to a fraction of a pixel, in either format.
    let full = PinholeCamera(K: simd_float3x3([2900, 0, 0], [0, 2900, 0], [2011.3, 1507.8, 1]), T: matrix_identity_float4x4, width: w, height: h), saved = full.resampled(width: sw, height: sh)
    let want = saved.project(full.unproject([3019.5, 619.5], depth: 2))!
    for (name, data) in [made, ("stills/0001.jpg", Photo.jpeg(Photo.picture(pixels, most: 3264))!)] {
        let i = CGImageSourceCreateImageAtIndex(CGImageSourceCreateWithData(data as CFData, nil)!, 0, nil)!
        var g = [UInt8](repeating: 0, count: sw * sh), sum = 0.0, at = SIMD2<Double>(0, 0)
        g.withUnsafeMutableBytes { CGContext(data: $0.baseAddress, width: sw, height: sh, bitsPerComponent: 8, bytesPerRow: sw, space: CGColorSpaceCreateDeviceGray(), bitmapInfo: 0)!.draw(i, in: CGRect(x: 0, y: 0, width: sw, height: sh)) }
        for y in Int(want.y) - 40...Int(want.y) + 40 { for x in Int(want.x) - 40...Int(want.x) + 40 { let v = Double(g[y * sw + x]); if v > 20 { sum += v; at += v * SIMD2(Double(x), Double(y)) } } }
        at /= sum
        check("what is seen in \(name) is where its camera says", abs(at.x - Double(want.x)) < 0.1 && abs(at.y - Double(want.y)) < 0.1, "\(at) \(want)")
    }
    func small() -> CVPixelBuffer { var s: CVPixelBuffer?; CVPixelBufferCreate(nil, 640, 480, kCVPixelFormatType_420YpCbCr8BiPlanarFullRange, [kCVPixelBufferIOSurfacePropertiesKey: [:]] as CFDictionary, &s); return s! }
    check("both count as photos, what is beside them does not", ["stills/0001.heic", "stills/0001.jpg"].allSatisfy(Photo.isPhoto) && !["preview.jpg", "stills/0001.json", "stills/0001.depth", "video/000.mov"].contains(where: Photo.isPhoto))
    // The picture in the list, from either kind of photo. The phone was held upright: the light quarter moves to the upper right.
    for (name, data) in [made, ("stills/0001.jpg", Photo.jpeg(Photo.picture(pixels, most: 3264))!)] {
        var s = stills[0].0
        s.photo.file = name; s.upright_cw_deg = 90
        try SessionWriter.encoder().encode(s).write(to: dir.appendingPathComponent("stills/0001.json"))
        try data.write(to: dir.appendingPathComponent(name))
        try? fm.removeItem(at: dir.appendingPathComponent(KeyFrame.name))
        let seen = try KeyFrame.make(dir).map { look(try Data(contentsOf: $0)) }
        check("the preview of \(name)", seen.map { $0 == ("public.jpeg", [1200, 1600], false, [false, true, false, false]) } ?? false, "\(String(describing: seen))")
        try fm.removeItem(at: dir.appendingPathComponent(name))
    }
}

print("deleting, with a way back")
do {
    let fm = FileManager.default, base = fm.temporaryDirectory.appendingPathComponent("trash-\(UUID().uuidString)")
    defer { try? fm.removeItem(at: base) }
    let trash = Trash(sessions: base.appendingPathComponent("sessions"), bin: base.appendingPathComponent("support/deleted"))
    for id in ["a-walk", "b-photo", "c-walk"] {
        let d = trash.sessions.appendingPathComponent(id + "/stills")
        try fm.createDirectory(at: d, withIntermediateDirectories: true)
        try Data(id.utf8).write(to: d.appendingPathComponent("0001.jpg"))
    }
    func here() -> [String] { (try? fm.contentsOfDirectory(atPath: trash.sessions.path).sorted()) ?? [] }
    check("it leaves the sessions at once", trash.take(["a-walk", "b-photo"]) == ["a-walk", "b-photo"] && here() == ["c-walk"])
    check("a restart finds what was left", trash.waiting == ["a-walk", "b-photo"])
    check("it comes back whole", trash.restore(["a-walk"]) == ["a-walk"] && here() == ["a-walk", "c-walk"]
          && (try? Data(contentsOf: trash.sessions.appendingPathComponent("a-walk/stills/0001.jpg"))) == Data("a-walk".utf8))
    trash.remove(["b-photo"])
    check("and the other one is gone for good", trash.waiting.isEmpty && trash.restore(["b-photo"]).isEmpty && here() == ["a-walk", "c-walk"])
    check("one that is not there is not deleted", trash.take(["x"]).isEmpty)
}

print("names: a title, not a list")
do {
    /// "* Light switch." is said right after a capture; a line without a star is said between them.
    func hear(_ lines: String...) -> Heard {
        var t = 0.0, marks: [Double] = [], words: [Word] = []
        for line in lines {
            var said = line.split(separator: " ").map(String.init)
            t += 3
            if said.first == "*" { said.removeFirst(); marks.append(t); t += 1 }
            for w in said { words.append(Word(t0: t, t1: t + 0.3, w: w, conf: nil)); t += 0.35 }
        }
        return Naming.heard(marks: marks, words: words)
    }
    func expect(_ what: String, _ got: String?, _ want: String?) { check(what, got == want, "\(got ?? "nil")") }
    func name(_ h: Heard, _ guess: String? = nil) -> String? { Naming.title(h, guess: guess).text }
    let office = hear("* Light switch by the door.", "* Air gradient on the shelf.", "* Bookshelf.", "* Bookshelf, top right corner.", "* Gaming PC under the desk.")
    expect("no room: no name", name(office), nil)
    expect("a guess has its question mark", name(office, "office"), "Office?")
    expect("and loses it when accepted", Naming.title(office, guess: "office").plain, "Office")
    expect("what was captured is for the small line", Naming.title(office).captured, "Light switch, AirGradient, bookshelf, gaming PC")
    expect("this is the garage", name(hear("Okay, this is the garage.", "* Window.", "* Door."), "office"), "Garage")
    expect("garage shelves", name(hear("Garage shelves.", "* Paint.", "* Tools.")), "Garage shelves")
    expect("call this one", name(hear("This is the garage.", "* Paint.", "Call this one workshop corner.", "* Tools."), "office"), "Workshop corner")
    expect("we're in", name(hear("* Window.", "We're in the guest bedroom now.", "* Door.")), "Guest bedroom")
    expect("the one kind of thing that most are", name(hear("This is the garage.", "* Top shelf.", "* Bottom shelf.", "* Shelf on the left.", "* Door.")), "Garage shelves")
    expect("no room is made up from a thing", name(hear("* This is the closet door.", "* Bathroom light switch.", "* Outlet, the breaker is in the garage.")), nil)
    let ignored = hear("This is the office.", "* Outlet.", "* Outlet.", "* Window.", "Ignore that one.", "* Outlet, oh ignore that one.", "* Desk.")
    check("ignore that one", ignored.things == ["outlet", "desk"], "\(ignored.things)")
    expect("no speech", name(hear("*", "*")), nil)
    expect("only noises", name(hear("* Um, okay.", "* So this.")), nil)
    let long = hear("This is the office.", "* Enormous refurbished industrial bookshelf assembly thing with lamps and a great many other words that go on and on.", "* Desk.")
    expect("a long description", name(long), "Office")

    expect("the place first, then the first capture", name(hear("Side porch area.", "* Back gate.", "* Doorbell.", "* Garage entry.")), "Side porch")
    expect("in one breath with it", name(hear("* Landing area, window, lamp, smoke alarm.", "* Stairwell.", "* Bathroom door.")), "Landing")
    expect("a room on its own at the start", name(hear("* Kitchen. Stove.", "* Garage door.")), "Kitchen")
    let begins = hear("* Ladder.", "* Garage cabinet left.", "* Garage, bench.", "* Garage cabinet right.", "* Garage door.", "* Outlet.")
    expect("what most captures begin with", name(begins), "Garage")
    expect("the model's topic without the room", Naming.topic("Garage cabinet and ladder", room: "Garage", begins), "cabinet and ladder")
    expect("two bathroom things are no bathroom", name(hear("* Bathroom door.", "* Bathroom light.", "* Window.")), nil)

    let h = hear("* Light switch on the network.", "* Desk.", "* Bookshelf.", "* Gaming PC under the desk.", "* Air gradient.")
    func topic(_ s: String) -> String? { Naming.topic(s, room: "office", h) }
    expect("the model's topic, from words that were said", topic("Desk and bookshelf"), "desk and bookshelf")
    expect("one form or the other", topic("bookshelves."), "bookshelves")
    expect("an abbreviation stays", topic("gaming PC"), "gaming PC")
    for bad in ["none", "", "printer", "network", "desk, bookshelf", "desk office", "desk and bookshelf and light switch", "things", "and", "garage desk", "light switch\ndesk"] { check("thrown away: \(bad.debugDescription)", topic(bad) == nil, topic(bad) ?? "") }

    expect("the words point to a room", Titles.guess(h.words), "office")
    expect("a nightstand is enough", Titles.guess(["nightstand", "outlet"]), "bedroom")
    expect("a desk alone is not", Titles.guess(["desk", "outlet"]), nil)
    expect("signs of two rooms", Titles.guess(["bed", "nightstand", "desk"]), nil)
    expect("things of any room", Titles.guess(["outlet", "window", "shelf", "light", "switch"]), nil)
    expect("the house's own name", Titles.name("bedroom", house: ["bedroom": ["Robin Bedroom"]]), "Robin Bedroom")
    expect("two of a kind cannot be told apart", Titles.name("bedroom", house: ["bedroom": ["Robin Bedroom", "Guest Bedroom"]]), "bedroom")

    print("       the synthetic walk: \(Naming.heard(URL(fileURLWithPath: src.path)))")
    let file = FileManager.default.temporaryDirectory.appendingPathComponent("names-\(UUID().uuidString).json")
    defer { try? FileManager.default.removeItem(at: file); try? FileManager.default.removeItem(at: file.deletingPathExtension().appendingPathExtension("made.json")) }
    var n = Names(file: file)
    n.make("a", Title(room: "Office", guessed: true)); n.make("b", Title(room: "Office", guessed: true))
    n.set("a", "  Garage   shelves "); n.set("c", "x"); n.set("c", "  ")
    n.make("3-walk", Title()); n.make("4-walk", Title(rough: true)); n.set("5-walk", "Mine")
    let ids = ["1-walk", "2-photo", "3-walk", "4-walk", "5-walk", "6-walk"]
    check("to be named: not a photo, one that keeps \"Walk\", or one with a given name", n.waiting(ids, tried: []) == ["1-walk", "4-walk", "6-walk"], "\(n.waiting(ids, tried: []))")
    check("and each once only", n.waiting(ids, tried: ["1-walk", "4-walk"]) == ["6-walk"])
    n = Names(file: file)
    n.make("a", Title(room: "Kitchen"))
    check("a given name is never overwritten, also after a restart", n.name("a") == "Garage shelves" && n.name("b") == "Office?" && n.name("c") == nil)
}

print("when the camera runs")
do {
    var c = CameraSwitch()
    check("not before the app has started", c.settle() == nil && !c.isOn)
    c.ready = true
    check("then it starts, once", c.settle() == .start && c.settle() == nil && c.isOn)
    c.pageOpen = true
    check("a page stops it, once", c.settle() == .stop && c.settle() == nil && !c.isOn)
    c.pageOpen = false
    check("closing the page starts it", c.settle() == .start && c.isOn)
    c.pageOpen = true; c.pageOpen = false
    check("one page straight to the next, or open and closed at once, changes nothing", c.settle() == nil && c.isOn)
    c.recording = true; c.pageOpen = true
    check("a recording is never paused", c.settle() == nil && c.isOn)
    c.recording = false; c.stillsWaiting = true
    check("nor the photos it still waits for", c.settle() == nil && c.isOn)
    c.stillsWaiting = false
    check("then the page stops it", c.settle() == .stop && !c.isOn)
    c.pageOpen = false; _ = c.settle()
    c.away = true
    check("in the background it stops, and may be forgotten only then", !c.mayForget && c.settle() == .stop && c.mayForget)
    c.away = false
    check("back in the app it starts again", c.settle() == .start && !c.mayForget)
    c.recording = true; c.away = true
    check("a walk goes on in the background, and nothing is forgotten", c.settle() == nil && c.isOn && !c.mayForget)
    c.recording = false
    check("until it ends there", c.settle() == .stop && c.mayForget)
    c.away = false; _ = c.settle(); c.pageOpen = true; _ = c.settle()
    check("behind a page it only pauses", !c.isOn && !c.mayForget)
    c.away = true
    check("a page left open in the background: forgotten too", c.settle() == nil && c.mayForget)
    c.away = false
    check("and off until the page closes", c.settle() == nil && !c.isOn && !c.mayForget)
    var early = CameraSwitch(); early.pageOpen = true; early.ready = true
    check("a page open from the start keeps it off until it closes", early.settle() == nil)
    early.pageOpen = false
    check("and then it starts", early.settle() == .start)
}

print("policies")
var p = ContextPolicy()
func at(_ x: Float, _ deg: Float = 0) -> simd_float4x4 {
    var m = simd_float4x4(simd_quatf(angle: deg * .pi / 180, axis: [0, 1, 0])); m.columns.3.x = x; return m
}
do {
    func blur(_ turn: Float, _ move: Float) -> Float { ContextPolicy.blur(turning: turn, moving: move, distance: 2, focal: 2900, exposure: 1 / 60) }
    check("blur: turning 6 degrees a second is 5 px, walking slowly at 2 m is 7", abs(blur(0.105, 0) - 5) < 0.2 && abs(blur(0, 0.3) - 7.25) < 0.1)
    var q = ContextPolicy()
    func wants(_ t: Double, _ T: simd_float4x4, _ b: Float? = 1, _ ok: Bool = true, turning: Float = 0.1) -> Bool { q.wants(t: t, T: T, blur: b, angularSpeed: turning, trackingNormal: ok) }
    check("with video: the first photo waits until it is sharp", !wants(0, at(0), 1, false) && !wants(0, at(0), 3) && wants(1, at(0)))
    check("but not for ever", !wants(4.9, at(0), 3) && wants(5.1, at(0), 3) && !wants(5.1, at(0), 9, turning: 0.9))
    q.saved(t: 6, T: at(0))
    check("after it none, wherever the walk goes", !wants(20, at(5)) && !wants(500, at(9, 90)))
    check("the video is gone: they come by distance again, at once", wants(20, at(5), nil) && !wants(20, at(0.1), nil))
    q.saved(t: 20, T: at(5))
    check("the video is back: none again", !wants(40, at(9)))
    q.newWorld()
    check("nor in a new world, but without video there", !wants(41, at(0)) && wants(41, at(0), nil))
    q = ContextPolicy(); q.saved(t: 1, T: at(0))
    check("none at all when something was pressed first", !wants(9, at(4)))
    var n = PinPolicy()
    check("places are marked at the start, then by distance, turn or time", n.wants(t: 0, T: at(0), trackingNormal: true) && !n.wants(t: 0, T: at(0), trackingNormal: false))
    n.marked(t: 0, T: at(0))
    check("and not more often than that", !n.wants(t: 1, T: at(5), trackingNormal: true) && !n.wants(t: 5, T: at(0.5), trackingNormal: true) && n.wants(t: 3, T: at(1), trackingNormal: true)
          && n.wants(t: 3, T: at(0, 40), trackingNormal: true) && n.wants(t: 11, T: at(0), trackingNormal: true))
}
print("photos of a walk without video")
check("first context still at once", p.wants(t: 0, T: at(0), blur: nil, angularSpeed: 0.1, trackingNormal: true))
check("not while tracking is poor", !p.wants(t: 0, T: at(0), blur: nil, angularSpeed: 0.1, trackingNormal: false))
p.saved(t: 0, T: at(0))
check("not too soon", !p.wants(t: 1, T: at(3), blur: nil, angularSpeed: 0.1, trackingNormal: true))
check("after moving", p.wants(t: 2.5, T: at(1), blur: nil, angularSpeed: 0.1, trackingNormal: true))
check("after turning", p.wants(t: 2.5, T: at(0, 40), blur: nil, angularSpeed: 0.1, trackingNormal: true))
check("not while swinging", !p.wants(t: 2.5, T: at(1), blur: nil, angularSpeed: 0.9, trackingNormal: true))
check("swinging is accepted when overdue", p.wants(t: 5, T: at(1), blur: nil, angularSpeed: 0.9, trackingNormal: true))
check("not while standing still", !p.wants(t: 60, T: at(0.02), blur: nil, angularSpeed: 0, trackingNormal: true))
check("storage levels", StorageLevel(freeBytes: 1_000_000_000) == .low && StorageLevel(freeBytes: 1) == .critical && StorageLevel(freeBytes: 9_000_000_000) == .ok)
do {
    func jumps(_ meters: Float, _ dt: Double, _ reason: String? = nil) -> Bool { PoseJump.isJump(at(0), at(meters), dt: dt, tracking: Tracking(state: reason == nil ? "normal" : "limited", reason: reason)) }
    check("walking is no pose jump, a correction is", !jumps(0.03, 1 / 60) && jumps(0.3, 1 / 60))
    check("nor is it in the pause of the camera as a walk starts, and a correction then is one", !jumps(0.5, 0.33) && jumps(1.8, 0.33))
    check("also while ARKit begins, but not when it is lost, nor after a long gap", jumps(1.8, 0.33, "initializing") && !jumps(1.8, 0.33, "relocalizing") && !jumps(1.8, 1 / 60, "excessive_motion") && !jumps(9, 1.5))
}

print("what gives way, and when")
do {
    var s = StreamPolicy()
    func at(_ t: Double, _ heat: ProcessInfo.ThermalState = .nominal, free: Int64 = 50_000_000_000, used: Int64 = 0) -> StreamLevel? { s.next(t: t, heat: heat, free: free, used: used)?.0 }
    check("nothing without a reason", at(0) == nil && at(5, .fair) == nil)
    check("heat: less video and depth at once, and no less after ten minutes of it", at(10, .serious) == .hot && (2...120).allSatisfy { at(Double($0) * 5 + 5, .serious) == nil })
    check("back only after a calm minute", at(610, .fair) == nil && at(660) == nil && at(670) == .full)
    check("very hot: little at once, and more only after a minute without", at(680, .critical) == .veryHot && at(690, .serious) == nil && at(749, .serious) == nil && at(750, .serious) == .hot)
    s = StreamPolicy()
    check("hot at the start: still video, each picture with depth", at(0, .serious) == .hot && StreamLevel.hot.picturesPerSecond == 5 && StreamLevel.hot.depthEvery == 0.2 && StreamLevel.veryHot.video)
    check("a full phone still ends the video, hot or not", at(5, .serious, free: 2_100_000_000) == .noVideo && at(10, .critical, free: 1_400_000_000) == .off)
    s = StreamPolicy()
    check("a phone that fills up", at(0, free: 3_100_000_000) == nil && at(1, free: 2_900_000_000) == .lessDepth && at(5, free: 2_100_000_000) == .noVideo && at(10, free: 1_400_000_000) == .off)
    s = StreamPolicy()
    check("a capture that gets large stops well before the 4 GiB the catalog takes", at(0, used: 2_700_000_000) == nil && at(1, used: 2_900_000_000) == .lessDepth && at(5, used: 3_300_000_000) == .noVideo && at(10, used: 3_600_000_000) == .off)
}

print("the recorder keeps up, or leaves out")
do {
    let fm = FileManager.default, dir = fm.temporaryDirectory.appendingPathComponent("stream-\(UUID().uuidString)")
    try fm.createDirectory(at: dir, withIntermediateDirectories: true)
    defer { try? fm.removeItem(at: dir) }
    // As large as the phone's, and all at once: it must neither wait nor pile up pictures.
    var b: CVPixelBuffer?, d: CVPixelBuffer?
    CVPixelBufferCreate(nil, 1920, 1440, kCVPixelFormatType_420YpCbCr8BiPlanarFullRange, [kCVPixelBufferIOSurfacePropertiesKey: [:]] as CFDictionary, &b)
    CVPixelBufferCreate(nil, 256, 192, kCVPixelFormatType_DepthFloat32, nil, &d)
    let r = StreamRecorder(dir: dir, video: .init())
    var end = "", events: [String] = []
    r.onEvent = { type, detail, _, _ in if type == "stream_end" { end = detail } else { events.append(type + " " + detail) } }
    func push(_ t: Double) { r.take(.init(t: t, world: "w", T: matrix_identity_float4x4, K: K, tracking: "normal", exposure: nil, image: b!, depth: d, confidence: nil)) }
    // The one in the middle, because a busy Mac may stop this thread at some of them.
    let took = (0..<300).map { i in let t = DispatchTime.now().uptimeNanoseconds; push(Double(i) / 30); return Double(DispatchTime.now().uptimeNanoseconds - t) / 1e6 }.sorted()[150]
    check("handing over a frame takes no time", took < 0.5, String(format: "%.3f ms each", took))
    r.sync()
    check("it has video", r.hasVideo)
    // What is due: 15 pictures and 10 depth maps a second, each map with a picture. How many the encoder then takes depends on how busy the Mac is.
    do {
        let d2 = dir.appendingPathComponent("pace"); try fm.createDirectory(at: d2, withIntermediateDirectories: true)
        let p = StreamRecorder(dir: d2, video: .init())
        var said = ""
        p.onEvent = { type, detail, _, _ in if type == "stream_end" { said = detail } }
        for i in 0..<180 { p.take(.init(t: Double(i) / 60, world: "w", T: matrix_identity_float4x4, K: K, tracking: "normal", exposure: nil, image: b!, depth: d, confidence: nil)); p.sync() }
        let over = DispatchSemaphore(value: 0); p.finish { over.signal() }; wait(over, for: "the recording of three seconds is finished")
        let all = Finalizer.rows(FrameRow.self, d2.appendingPathComponent("frames.jsonl")), film = all.count { $0.video != nil }
        let maps = all.filter { $0.depth != nil }
        let k = all[0].K!, v = AVURLAsset(url: d2.appendingPathComponent("video/000.mov"))
        let s = try await v.loadTracks(withMediaType: .video)[0].load(.naturalSize)
        check("the whole view at 1440x1080, and K to fit", s == CGSize(width: 1440, height: 1080) && all[0].size == [1440, 1080] && abs(k[0][0] - K[0][0] * 0.75) < 0.01 && abs((k[0][2] + 0.5) / 0.75 - 0.5 - K[2][0]) < 0.01 && abs((k[1][2] + 0.5) / 0.75 - 0.5 - K[2][1]) < 0.01, "\(s) \(k)")
        let n = said.split { !$0.isNumber }.compactMap { Int($0) }, left = n.count == 7 ? (n[3], n[5]) : (-99, -99)         // see "stream_end" in StreamRecorder
        check("15 pictures and 10 depth maps a second are due, each map with a picture", abs(film + left.0 - 45) <= 2 && abs(maps.count + left.1 - 30) <= 1 && maps.allSatisfy { abs(($0.t * 15).rounded() - $0.t * 15) < 0.01 }, said)
    }
    // A minute and a half on a phone that is hot from the start, at the 30 frames a second that iOS then gives. The recorder has to ask the policy and go by it.
    // It asks first after 4 s: 4 x 15 pictures and 4 x 10 maps, then 86 x 5 of each. What the encoder leaves out counts too, as the test does not wait for it.
    do {
        let d3 = dir.appendingPathComponent("hot"); try fm.createDirectory(at: d3, withIntermediateDirectories: true)
        let p = StreamRecorder(dir: d3, video: .init()), over = DispatchSemaphore(value: 0)
        p.conditions = { (.serious, .max, 0) }
        var said = "", small: CVPixelBuffer?, near: CVPixelBuffer?
        CVPixelBufferCreate(nil, 64, 48, kCVPixelFormatType_420YpCbCr8BiPlanarFullRange, [kCVPixelBufferIOSurfacePropertiesKey: [:]] as CFDictionary, &small)
        CVPixelBufferCreate(nil, 16, 12, kCVPixelFormatType_DepthFloat32, nil, &near)
        p.onEvent = { type, detail, _, _ in if type == "stream_end" { said = detail } }
        for i in 0..<2700 { p.take(.init(t: Double(i) / 30, world: "w", T: matrix_identity_float4x4, K: K, tracking: "normal", exposure: nil, image: small!, depth: near, confidence: nil)); p.sync() }
        let video = p.hasVideo
        p.finish { over.signal() }; wait(over, for: "the hot walk is finished")
        let n = said.split { !$0.isNumber }.compactMap { Int($0) }
        check("a hot walk has video to its end, 5 pictures a second, each with depth", video && n.count == 7 && abs(n[2] + n[3] - 490) <= 3 && abs(n[4] + n[5] - 470) <= 3, said)
    }
    // Then an interruption, a phone that is nearly full, and space again.
    r.cut(); push(11); r.sync()
    let files = { (try? fm.contentsOfDirectory(atPath: dir.appendingPathComponent("video").path).sorted()) ?? [] }
    check("after an interruption another file", files() == ["000.mov", "001.mov"], "\(files())")
    r.conditions = { (.nominal, 1_000_000_000, 0) }
    push(20); r.sync(); push(20.5); push(21); r.sync()
    check("and says when it has none", !r.hasVideo)
    r.conditions = { (.nominal, .max, 0) }
    push(26); r.sync(); push(90); r.sync(); push(90.5); r.sync()
    check("a full phone stops it and space brings it back", events.count == 2 && events[0].hasPrefix("stream_level photos only") && events[1].hasPrefix("stream_level everything") && files().count == 3, "\(events)")
    let gone = DispatchSemaphore(value: 0)
    r.finish { gone.signal() }
    wait(gone, for: "the recording after the interruption is finished")
    let rows = Finalizer.rows(FrameRow.self, dir.appendingPathComponent("frames.jsonl")), film = rows.count { $0.video != nil }
    check("no row is lost, pictures are, at most 3 wait", rows.count == 307 && film < 303 && end.contains("at most 3 waiting"), end)
    check("none while it was full", rows.filter { $0.t > 20.2 && $0.t < 80 }.allSatisfy { $0.video == nil && $0.depth == nil })
    let again = dir.appendingPathComponent("frames.jsonl/in-a-file")
    let broken = StreamRecorder(dir: again, video: .init())
    var errors = 0
    broken.onError = { _ in errors += 1 }
    for i in 0..<300 { broken.take(.init(t: Double(i) / 30, world: "w", T: matrix_identity_float4x4, K: K, tracking: "normal", exposure: nil, image: b!, depth: d, confidence: nil)); if i % 30 == 29 { broken.sync() } }
    check("a disk that takes nothing is told, once for each part", errors >= 1 && errors <= 3, "\(errors)")
}

print("writing it again with the app's writer")
// The generator's mesh, cut into two chunks per world as ARKit would deliver it.
let ply = try text("mesh.ply"), cut = ply.range(of: Data("end_header\n".utf8))!.upperBound
let header = String(decoding: ply[..<cut], as: UTF8.self).split(separator: "\n")
func count(_ e: String) -> Int { Int(header.first { $0.hasPrefix("element \(e)") }!.split(separator: " ")[2])! }
let body = Data(ply[cut...]), nv = count("vertex"), nf = count("face")
var V: [SIMD3<Float>] = [], F: [SIMD3<UInt32>] = [], S: [UInt8] = []
body.withUnsafeBytes { b in
    func f(_ o: Int) -> Float { b.loadUnaligned(fromByteOffset: o, as: Float.self) }
    func u(_ o: Int) -> UInt32 { b.loadUnaligned(fromByteOffset: o, as: UInt32.self) }
    for i in 0..<nv { V.append([f(i * 13), f(i * 13 + 4), f(i * 13 + 8)]) }
    for i in 0..<nf { let o = nv * 13 + i * 14; F.append([u(o + 1), u(o + 5), u(o + 9)]); S.append(b[o + 13]) }
}
let lines = { (n: String) in try text(n).split(separator: 0x0A).map { Data($0) } }

let film = src.deletingLastPathComponent().appendingPathComponent("stream")
// The recording that a kill cuts off is made by another process, which is shot once it has written the rows of six of its nine seconds. It plays while this one writes the walk that ends well.
let shot = Process(), shotDir = out.appendingPathComponent("shot"), dead = DispatchSemaphore(value: 0)
try? FileManager.default.removeItem(at: shotDir)
try FileManager.default.createDirectory(at: shotDir, withIntermediateDirectories: true)
shot.executableURL = URL(fileURLWithPath: CommandLine.arguments[0])
shot.arguments = ["--play", film.path, shotDir.path]
shot.terminationHandler = { _ in dead.signal() }
try shot.run()
let enough = 360
var written = 0             // read after `dead`, which the kill comes before
DispatchQueue.global().async {
    let end = Date().addingTimeInterval(30)
    while shot.isRunning, written < enough, Date() < end {
        Thread.sleep(forTimeInterval: 0.05)
        written = (try? Data(contentsOf: shotDir.appendingPathComponent("frames.jsonl")))?.count { $0 == 0x0A } ?? 0
    }
    kill(shot.processIdentifier, SIGKILL)
}

print("what a walk has scanned well")
do {
    let house = InventedHouse.house, start = Date()
    /// Dots of the walls in a box of the plan, that show: how many, and the share that is bright.
    func dots(_ c: ScanCoverage, _ x: ClosedRange<Float>, _ z: ClosedRange<Float>, _ y: ClosedRange<Float> = 0.1...2.3) -> (n: Int, bright: Float) {
        let d = c.all().filter { x.contains($0.x) && z.contains($0.z) && y.contains($0.y) }
        return (d.count, d.isEmpty ? 0 : d.reduce(0) { $0 + $1.w } / Float(d.count))
    }
    func percent(_ d: (n: Int, bright: Float)) -> String { "\(d.n) dots, \(Int(d.bright * 100)) % bright" }

    // From the door the room behind is seen for a long time, and never walked.
    let door = ScanCoverage()
    for n in 0..<45 { door.take(house.look(t: Double(n) / 5, [4.7, 1.45, 4.5], at: [7, 0.6 + 0.8 * sin(Float(n) * 0.5), 4.5 + 1.3 * sin(Float(n) * 0.11)])) }
    let seen = dots(door, 5.8...8.1, 2.8...6.1)
    check("a room seen from its door stays faint", seen.n > 60 && seen.bright < 0.05, percent(seen))

    // Somebody who stands in the middle of a large room and looks at its wall has passed near little of the floor.
    func stands(_ z: Float) -> (n: Int, bright: Float) {
        let c = ScanCoverage()
        for n in 0..<40 { c.take(house.look(t: Double(n) / 5, [1.2, 1.45, z], at: [1.2, 1.2, 0])) }
        return dots(c, 0.7...1.7, -0.1...0.1, 0.9...1.7)
    }
    let nigh = stands(1.7), far = stands(3.4)
    check("a wall is done from close by, also in a large room", nigh.n > 10 && nigh.bright == 1, percent(nigh))
    check("and not from far away", far.n > 10 && far.bright == 0, percent(far))

    let c = ScanCoverage(), tour = house.tour()
    var bright = 0, back = false
    for r in tour { c.take(r); let b = c.counts.bright; back = back || b < bright; bright = b }
    let large = dots(c, -0.1...4.9, -0.1...6.1), small = dots(c, 5.3...8.1, -0.1...2.8), behind = dots(c, 5.8...8.1, 2.95...6.1)
    check("a room walked through turns bright", large.n > 500 && large.bright > 0.6 && small.bright > 0.6, "large \(percent(large)); small \(percent(small))")
    check("and the one behind it does not", behind.n > 30 && behind.bright < 0.1, percent(behind))
    check("bright never goes back", !back && bright > 500)
    let pane = dots(c, 1.7...2.8, -0.3...0.3, 1.1...1.9), beside = dots(c, 0.2...1.4, -0.1...0.1, 0.9...2.1)
    check("scattered glass has no dots, the wall beside it has", pane.n == 0 && beside.n > 15, "\(pane.n) and \(beside.n)")
    check("nor has the ceiling", dots(c, -1...9, -1...7, 2.35...2.5).n == 0)
    let floor = c.all().filter { abs($0.y) < 0.02 }, apart = floor.map { p in floor.filter { $0 != p }.map { simd_distance($0, p) }.min() ?? 9 }.min()!
    check("one every 20 cm", floor.count > 300 && abs(apart - 0.2) < 0.03, "\(apart)")

    // Smooth glass that ARKit names a window.
    var clear = house; clear.boxes.append(clear.glass[0]); clear.glass = []
    let named = ScanCoverage(), w = ScanWindow(T: simd_float4x4(rows: [[1, 0, 0, 2.25], [0, 0, 1, 1.5], [0, -1, 0, -0.05], [0, 0, 0, 1]]).inverse.inverse, width: 1.5, height: 1.2)
    for n in 0..<40 { var r = clear.look(t: Double(n) / 5, [2.2, 1.45, 2], at: [2.2 + sin(Float(n) * 0.3), 1.2, 0]); if n >= 20 { r.windows = [w] }; named.take(r) }
    check("a window takes its dots away, also late", dots(named, 1.7...2.8, -0.3...0.02, 1.1...1.9).n == 0 && dots(named, 1.6...2.9, -0.3...0.02, 0.3...0.8).n > 10)

    let fast = ScanCoverage()
    for n in 0..<30 { fast.take(house.look(t: Double(n) / 5, [2, 1.45, 2], at: [2, 0.8, 0], turning: 2)) }
    check("a phone that turns fast reads nothing", fast.counts.shown == 0)

    do {
        // The map of the same walk, where the large room and the small one are walked and the third is only seen from its door.
        let map = c.map(), f = map?.floors.first ?? .init(), at = map?.at ?? .zero
        /// The map lies turned by quarters: here every place goes back into the plan of the house, by the place where the walk ended.
        let ways: [(SIMD2<Float>) -> SIMD2<Float>] = [{ $0 }, { [-$0.y, $0.x] }, { -$0 }, { [$0.y, -$0.x] }], end = SIMD2(tour.last!.T.columns.3.x, tour.last!.T.columns.3.z)
        let back4 = ways.map { w in f.path.joined().filter { p in tour.contains { simd_distance(SIMD2($0.T.columns.3.x, $0.T.columns.3.z), w(p) - w(at) + end) < 0.2 } }.count }, w = ways[back4.firstIndex(of: back4.max()!)!]
        func plan(_ p: SIMD2<Float>) -> SIMD2<Float> { w(p) - w(at) + end }
        func area(_ all: [SIMD2<Float>], _ x: ClosedRange<Float>, _ z: ClosedRange<Float>) -> Float { Float(all.map(plan).filter { x.contains($0.x) && z.contains($0.y) }.count) * ScanMap.cell * ScanMap.cell }
        check("the map has one level, and the phone on it", map?.partial == false && map?.floors.count == 1 && map?.here == 0 && back4.max()! > f.path.joined().count * 9 / 10)
        // 30 m2 and 8 m2, less what no look went over; the third has 9.
        let done = (area(f.done, 0...5, 0...6), area(f.done, 5.1...8, 0...2.8), area(f.done, 5.3...8, 2.9...6)), seen = area(f.seen, 5.3...8, 2.9...6)
        check("rooms that were walked are full", done.0 > 20 && done.1 > 5, "\(done)")
        check("one seen from its door is faint", seen > 2 && done.2 < 1, "faint \(seen) m2, full \(done.2)")
        let walls = f.walls.map { (plan($0.a), plan($0.b)) }
        func wall(_ axis: Int, _ where_: Float) -> Float { walls.filter { abs($0.0[axis] - where_) < 0.08 && abs($0.1[axis] - where_) < 0.08 }.reduce(0) { $0 + simd_distance($1.0, $1.1) } }
        check("walls are straight lines where they stand", wall(0, 0) > 4 && wall(1, 6) > 3 && wall(0, 5) > 2 && f.walls.allSatisfy { min(abs($0.a.x - $0.b.x), abs($0.a.y - $0.b.y)) < 0.01 }, "\(wall(0, 0)) \(wall(1, 6)) \(wall(0, 5)), \(walls.count) lines")
        let b = f.bounds, size = b.high - b.low
        check("its long side is upright", size.y > size.x)
        // Up a flight of stairs: a landing is a level of its own.
        let stairs = ScanCoverage()
        for (n, r) in tour.prefix(180).enumerated() where n % 2 == 0 { var r = r; r.t = Double(n) / 5; stairs.take(r) }
        for (n, r) in tour.prefix(80).enumerated() where n % 2 == 0 { var r = r; r.t = 36 + Double(n) / 5; r.T.columns.3.y += 2.7; stairs.take(r) }
        let two = stairs.map()
        check("a walk over stairs has both levels, and opens on the upper one", two?.floors.count == 2 && two?.here == 1 && two!.floors.allSatisfy { $0.done.count > 40 && !$0.walls.isEmpty }, "\(two?.floors.map(\.done.count) ?? [])")
    }
    var past = house.look(t: 0, [1.4, 1.45, 4.2], at: [0, 0.9, 5.5]); past.K[0][0] = 0
    check("a look without a lens reads nothing", { let c = ScanCoverage(); for _ in 0..<5 { c.take(past) }; return c.counts.shown == 0 }())
    let brief = ScanCoverage()
    for r in tour.prefix(40) { brief.take(r) }
    check("a short walk has no map", brief.map() == nil)
    let stood = ScanCoverage()
    for n in 0..<12 { var r = tour[0]; r.t = Double(n) * 4; stood.take(r) }
    check("nor has one that stood still", stood.levels.count == 1 && stood.map() == nil)

    // Up and down a hill, 15 m, 1 m a look: nothing may end the app, and at each end the floor is found again.
    let good = house.look(t: 0, [2.5, 1.45, 3], at: [0.5, 0.7, 5.5])
    for way in [Float(1), -1] {
        let hill = ScanCoverage()
        for n in 0..<58 { var r = good; r.t = Double(n) / 5; r.T.columns.3.y += way * Float(min(max(0, n - 10), 15)); r.T.columns.3.x += Float(n) * 0.1; hill.take(r) }
        check("a walk \(way > 0 ? "up" : "down") 15 m finds the floor there", hill.level.map { abs($0.height - way * 15) < 0.1 } == true, "\(hill.levels.map(\.height))")
    }
    // Five storeys, with a few steps on each.
    let tower = ScanCoverage()
    for n in 0..<130 { var r = good; r.t = Double(n) / 2; r.T.columns.3.y += Float(n / 26) * 2.7; r.T.columns.3.x += Float(n % 26) * 0.1; tower.take(r) }
    check("a map that lacks a level says so", tower.map()?.floors.count == 4 && tower.map()?.partial == true, "\(tower.map()?.floors.count ?? 0) levels")
    // Numbers that are none, or far too large, in every place of a look, before and after the floor is known.
    let odd = ScanCoverage(), bad: [Float] = [.nan, .infinity, -1e30]
    for n in 0..<28 {
        for v in bad where n % 26 == 0 {
            for c in 0..<4 { for i in 0..<3 { var r = good; r.T[c][i] = v; odd.take(r) } }
            for (c, i) in [(0, 0), (1, 1), (2, 0), (2, 1)] { var r = good; r.K[c][i] = v; odd.take(r) }
            var r = good; r.depth = r.depth.indices.map { $0 % 3 == 0 ? v : good.depth[$0] }; odd.take(r)
            r = good; r.turning = v; odd.take(r)
            r = good; r.windows = [ScanWindow(T: simd_float4x4(diagonal: .one * v), width: v, height: v)]; odd.take(r)
        }
        var r = good; r.t = Double(n); r.T.columns.3.x += Float(n) * 0.02; odd.take(r)
    }
    _ = odd.map()
    check("numbers that are none do no harm", odd.counts.shown > 50 && odd.all().allSatisfy { simd_length($0.xyz) < 30 }, "\(odd.counts)")

    // Past walls that go on for ever.
    let long = ScanCoverage(mostDots: 2000), near = house.look(t: 0, [2.5, 1.45, 3], at: [0.5, 0.7, 5.5])
    for n in 0..<80 { var r = near; r.t = Double(n); r.T.columns.3.x += Float(n / 2) * 4; long.take(r) }
    let distant = ScanCoverage(), full = ScanCoverage(mostDots: 200)
    for n in 0..<40 { var r = near; r.t = Double(n); r.T.columns.3.x += Float(n) * 2; distant.take(r); full.take(near) }
    check("what is left behind, or is one dot too many, is missing on the map", distant.forgot && full.forgot && distant.dots.count < 40_000, "\(distant.dots.count) and \(full.dots.count) dots")
    let level = long.levels[0], reach = { $0.done + $0.seen }(level.floor()).map(\.x)
    check("the memory of a long walk has a limit, and holds what is near", long.map()?.partial == true && long.dots.count <= 2000 && long.dots.count > 1000 && long.levels.count == 1 && reach.max()! - reach.min()! < CaptureSettings.Feedback.levelMeters && long.drawn().count > 50, "\(long.dots.count) dots after 160 m, \(long.drawn().count) near, \(reach.max()! - reach.min()!) m of floor on \(long.levels.map(\.height))")
    print(String(format: "       %.2f s for all of these", Date().timeIntervalSince(start)))

    // The time of a look, on the depth of the invented walk that the recorder's tests use too.
    struct Film: Decodable { struct F: Decodable { var t: Double; var T: [[Float]] }; var K: [[Float]]; var size: [Int]; var depth: [Int]; var frames: [F] }
    let film = src.deletingLastPathComponent().appendingPathComponent("stream"), f = try json.decode(Film.self, from: Data(contentsOf: film.appendingPathComponent("frames.json")))
    let depth = try Data(contentsOf: film.appendingPathComponent("depth")), sure = try Data(contentsOf: film.appendingPathComponent("conf")), (dw, dh) = (f.depth[0], f.depth[1])
    let lens = PinholeCamera(K: matrix3(f.K), T: matrix_identity_float4x4, width: f.size[0], height: f.size[1]).resampled(width: dw, height: dh)
    let timed = ScanCoverage()
    var ms: [Double] = []
    for n in stride(from: 0, to: f.frames.count, by: 6) {
        let m = min(n / 2, depth.count / (dw * dh * 4) - 1)
        guard let r = depth.withUnsafeBytes({ d in sure.withUnsafeBytes { c in
            ScanReading(t: f.frames[n].t, camera: PinholeCamera(K: lens.K, T: matrix(f.frames[n].T), width: dw, height: dh), depth: d.baseAddress! + m * dw * dh * 4, bytesPerRow: dw * 4,
                        confidence: c.baseAddress! + m * dw * dh, confidenceBytesPerRow: dw, turning: 0, tracked: true) } }) else { continue }
        let t = DispatchTime.now().uptimeNanoseconds
        timed.take(r); _ = timed.drawn()
        ms.append(Double(DispatchTime.now().uptimeNanoseconds - t) / 1e6)
    }
    ms.sort()
    check("looks at recorded depth", ms.count > 20 && timed.counts.shown > 50, String(format: "%d looks, %.2f ms each, %.2f at most; %d dots", ms.count, ms[ms.count / 2], ms.last!, timed.counts.shown))
}

print("hints")
do {
    var h = HintPolicy(), said: [(Double, String)] = [], before: HintPolicy.Hint?
    func run(_ from: Double, _ to: Double, turning: Float = 0, light: Double? = 800, quiet: Bool = false) {
        for n in Int(from * 10)..<Int(to * 10) { let t = Double(n) / 10, x = h.next(t: t, turning: turning, light: light, quiet: quiet); if x != before { said.append((t, x?.rawValue ?? "-")); before = x } }
    }
    run(0, 0.4, turning: 2); run(0.4, 1)
    check("a quick turn says nothing", said.isEmpty)
    run(1, 40, turning: 2)
    check("half a second of it says so for 4 s, and again 20 s later", said.map(\.0) == [1.5, 5.5, 25.5, 29.5] && said[0].1 == "Slow down", "\(said)")
    said = []; run(40, 60); run(60, 61.9, light: 50); run(61.9, 62)
    check("a dark corner says nothing", said.isEmpty)
    run(62, 65, light: 50); run(65, 70)
    check("a dark room does, once at a time", said.map(\.0) == [64, 68] && said[0].1.hasPrefix("Too dark"), "\(said)")
    said = []; run(100, 110, turning: 2, quiet: true); run(110, 111, light: nil)
    check("nothing beside another message", said.isEmpty)
    func bare(_ turning: Float = 0, _ light: Double = 800, from: Double = 0) -> [String] {
        var h = HintPolicy(), out: [String] = []
        for n in 0..<120 { let t = Double(n) / 10; if let x = h.next(t: t, turning: turning, light: light, bare: t >= from, quiet: false), out.isEmpty { out = ["\(t)", x.rawValue] } }
        return out
    }
    check("seven seconds with nothing near say to point at something", bare(from: 2) == ["9.0", "Point at a wall or floor nearby"] && bare(from: 6) == [], "\(bare(from: 2))")
    check("but not in the dark or while turning fast, which have hints of their own", bare(2)[1] == "Slow down" && bare(0, 50)[1].hasPrefix("Too dark"))
    var after = HintPolicy(), first: Double?
    for n in 0..<150 { let t = Double(n) / 10; if after.next(t: t, turning: 0, light: 800, bare: true, quiet: t < 5) != nil, first == nil { first = t } }
    check("the seven seconds begin after another message", first == 12, "\(first ?? 0)")
    /// Looks at half the usual rate, as on a phone that is slow. When the hint to point at something comes.
    func slow(_ look: ScanReading) -> Double? {
        let g = ScanGuide()
        for n in 0..<50 {
            let t = Double(n) * 0.4
            if g.hint(t: t, turning: 0, light: 800, quiet: false) == .far { return t }
            var r = look; r.t = t; g.take(r); g.settle()
        }
        return nil
    }
    var nothing = InventedHouse.house.look(t: 0, [2, 1.45, 2], at: [2, 0.8, 0]), room = nothing
    nothing.depth = nothing.depth.map { _ in 0 }
    check("a room near by needs no hint", slow(room) == nil)
    // Flat, but too little to tell which way the walls run before the 25th look.
    for i in room.depth.indices where i % 64 > 12 { room.depth[i] = 0 }
    check("nor one that takes long to make out", slow(room) == nil)
    let late = slow(nothing) ?? 0
    check("nothing near is told seven seconds after the first 25 looks", late > 16.5 && late < 17.5, "\(late)")
    var p = FeedbackPolicy()
    let much = Int64(20_000_000_000)
    check("heat and little space end the dots before anything recorded", p.next(t: 0, heat: .fair, free: much) && !p.next(t: 5, heat: .serious, free: much) && !p.next(t: 10, heat: .fair, free: much) && !p.next(t: 69, heat: .nominal, free: much) && p.next(t: 70, heat: .nominal, free: much)
          && !p.next(t: 71, heat: .nominal, free: CaptureSettings.Feedback.leastFreeBytes - 1) && CaptureSettings.Feedback.leastFreeBytes > CaptureSettings.Limits.lowBytes)
    // What the screen says while there are no dots, and that the reason goes when they come back.
    let told = ScanGuide(), off: [(Double, ProcessInfo.ThermalState, Int64, HintPolicy.Hint?)] = [(0, .fair, much, nil), (5, .serious, much, .hot), (10, .fair, much, .hot), (69, .fair, much, .hot), (70, .fair, much, nil), (80, .fair, 3_000_000_000, .full)]
    let saysSo = off.map { t, heat, free, want in _ = told.wants(t: t, heat: heat, free: free); return told.hint(t: t, turning: 0, light: 800, quiet: false) == want && told.hint(t: t, turning: 0, light: 800, quiet: true) == nil }
    check("the screen says why the dots are off, for as long as they are", saysSo.allSatisfy { $0 }, "\(saysSo)")
    let g = ScanGuide()
    check("a guide wants five looks a second", (0..<60).filter { g.wants(t: Double($0) / 60, heat: .nominal, free: much) }.count == 5)
    // One look at a time, and the next one after it. The first is held up by whoever draws its dots.
    let one = ScanGuide(), begun = DispatchSemaphore(value: 0), go = DispatchSemaphore(value: 0), over = DispatchSemaphore(value: 0), look = InventedHouse.house.look(t: 0, [2, 1.45, 2], at: [2, 0.8, 0])
    one.onDots = { _ in begun.signal(); go.wait() }
    one.take(look)
    wait(begun, for: "a look is worked on")
    check("a look is left out while one is worked on", !one.wants(t: 1, heat: .nominal, free: much) && one.log.left_out == 1)
    go.signal(); go.signal()
    one.finish(t: 2) { _ in over.signal() }
    wait(over, for: "the look is done")
    check("and wanted again after it", one.wants(t: 3, heat: .nominal, free: much))
    var other: ScanMap??
    one.newWorld(); go.signal()
    one.map { other = .some($0) }
    check("no map after a change of world: what was scanned before would be missing", other == .some(nil))
    var asked: ScanMap??
    _ = g.wants(t: 2, heat: .serious, free: much)
    g.map { asked = .some($0) }
    check("nor after a rest", asked == .some(nil))
}

print("after Stop")
do {
    let drawn = ScanMap(floors: [.init()], here: 0, at: .zero), Set = CaptureSettings.Feedback.self
    /// Taps at a time of its own: what is due runs when the clock gets there.
    final class Stopped {
        var t = 0.0, due: [(Double, () -> Void)] = [], shown = 0, ended: [Double] = [], answer: StopQuestion.Found = { _ in }
        lazy var q = StopQuestion(later: { s, run in self.due.append((self.t + s, run)) }, show: { _ in self.shown += 1 }, finish: { self.ended.append(self.t) })
        func stop() { q.stop { self.answer = $0 } }
        func clock(_ to: Double) { while let n = due.indices.filter({ due[$0].0 <= to }).min(by: { due[$0].0 < due[$1].0 }) { let d = due.remove(at: n); t = d.0; d.1() }; t = to }
    }
    var s = Stopped(); s.q.stop(find: nil)
    check("without the map Stop stops at once", s.ended == [0] && !s.q.open)
    s = Stopped(); s.stop(); s.answer(nil)
    check("nor does it wait when there is none", s.ended == [0] && s.shown == 0)
    s = Stopped(); s.stop(); s.clock(10); s.answer(drawn); s.clock(500)
    check("it does not wait for an answer that is late", s.ended == [Set.findSeconds] && s.shown == 0, "\(s.ended)")
    s = Stopped(); s.stop(); s.answer(drawn); s.stop(); s.clock(Set.answerSeconds - 1)
    let still = s.ended.isEmpty && s.q.map == drawn
    s.clock(500)
    check("without an answer the walk goes on for two minutes, then ends once", still && s.shown == 1 && s.ended == [120], "\(s.ended)")
    s = Stopped(); s.stop(); s.answer(drawn); s.clock(5); s.q.end(); s.clock(500)
    check("Done, or leaving the app, ends it once", s.ended == [5] && s.q.map == nil, "\(s.ended)")
    s = Stopped(); s.q.end(); s.stop(); s.q.end(); s.answer(drawn)
    check("leaving the app while the map is made too, and without Stop it does nothing", s.ended == [0] && s.shown == 0)
    s = Stopped(); s.stop(); s.answer(drawn); s.clock(60); s.q.keepGoing(); s.clock(100); s.stop(); s.answer(drawn); s.clock(150)
    let on = s.ended.isEmpty && s.shown == 2
    s.clock(500)
    check("Keep going goes on, and the next Stop has two minutes of its own", on && s.ended == [220], "\(s.ended)")
}

print("a photo whose button is held")
do {
    final class Held {
        var t = 0.0, due: [(Double, () -> Void)] = [], log: [String] = [], works = true
        lazy var h = HoldToTalk(later: { s, run in self.due.append((self.t + s, run)) }, record: { self.log.append("on \(self.t)"); return self.works }, quiet: { self.log.append("off \(self.t)") }, over: { self.log.append("over \(self.t)\($0 ? " full" : "")") })
        func clock(_ to: Double) { while let n = due.indices.filter({ due[$0].0 <= to }).min(by: { due[$0].0 < due[$1].0 }) { let d = due.remove(at: n); t = d.0; d.1() }; t = to }
    }
    var p = Held(); p.h.press(); p.clock(0.2); p.h.release(); p.clock(1.5); p.h.photoTaken(); p.clock(100)
    check("a tap makes no sound, and is over with the photo", p.log == ["over 1.5"], "\(p.log)")
    p = Held(); p.h.press(); p.clock(1.5); p.h.photoTaken(); p.clock(9); p.h.release(); p.clock(100)
    check("held: the sound ends with the finger, long after the photo", p.log == ["on 0.3", "off 9.0", "over 9.0"], "\(p.log)")
    p = Held(); p.h.press(); p.clock(2); p.h.release(); p.clock(3); p.h.photoTaken()
    check("let go before the photo: it is still waited for", p.log == ["on 0.3", "off 2.0", "over 3.0"], "\(p.log)")
    p = Held(); p.h.press(); p.clock(1); p.h.photoTaken(); p.clock(100); p.h.release()
    check("after a minute it ends by itself, once", p.log == ["on 0.3", "off 60.3", "over 60.3 full"], "\(p.log)")
    p = Held(); p.works = false; p.h.press(); p.clock(1); p.h.photoTaken(); p.clock(5); p.h.release()
    check("without a microphone it is over with the photo", p.log == ["on 0.3", "over 1.0"], "\(p.log)")
    p = Held(); p.h.press(); p.h.photoTaken(); p.clock(0.1); let early = p.log; p.h.release()
    check("a photo that is quick does not end it before it is known whether the button is held", early == [] && p.log == ["over 0.1"], "\(p.log)")
    p = Held(); p.h.press(); p.clock(0.1); p.h.release(); p.h.photoTaken(); p.h.press(); p.clock(0.35)
    check("the clock of the photo before starts nothing in the next one", p.log == ["over 0.1"], "\(p.log)")
    p.clock(1); p.h.press(talk: true); p.h.photoTaken(); p.clock(3); p.h.release(); p.h.release()
    check("a press meanwhile does nothing, and letting go twice ends it once", p.log == ["over 0.1", "on 0.4", "off 3.0", "over 3.0"], "\(p.log)")
    p = Held(); p.h.press(talk: true); check("for who cannot hold it, the sound begins at once", p.log == ["on 0.0"])
    check("of many words the last ones show", HoldToTalk.end(of: "one two three four", 9) == "\u{2026} four" && HoldToTalk.end(of: "one two", 9) == "one two")
}

print("the close-up after a photo")
do {
    func picture(_ width: Int) -> CGImage { CGContext(data: nil, width: width, height: 1, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpaceCreateDeviceGray(), bitmapInfo: 0)!.makeImage()! }
    /// Pictures are told apart by their width; 0 is none.
    final class Shown {
        var t = 0.0, due: [(Double, () -> Void)] = [], log: [String] = []
        lazy var c = PhotoCheck(later: { s, run in self.due.append((self.t + s, run)) }, show: { self.log.append("\($0?.width ?? 0) at \(self.t)") })
        func clock(_ to: Double) { while let n = due.indices.filter({ due[$0].0 <= to }).min(by: { due[$0].0 < due[$1].0 }) { let d = due.remove(at: n); t = d.0; d.1() }; t = to }
    }
    var s = Shown(), a = s.c.pressed(); s.clock(1); s.c.taken(a, picture(1)); s.clock(60)
    check("it shows once the photo is there, for two seconds", s.log == ["1 at 1.0", "0 at 3.0"], "\(s.log)")
    s = Shown(); a = s.c.pressed(); s.c.taken(a, picture(1)); s.clock(1.5); var b = s.c.pressed(); s.clock(1.75); s.c.taken(b, picture(2)); s.clock(60)
    check("the next tap takes it away, and the next one has its full time", s.log == ["1 at 0.0", "0 at 1.5", "2 at 1.75", "0 at 3.75"], "\(s.log)")
    s = Shown(); a = s.c.pressed(); b = s.c.pressed(); s.c.taken(a, picture(1)); s.c.taken(b, picture(2)); s.clock(60)
    check("of two quick taps only the last one shows", s.log == ["2 at 0.0", "0 at 2.0"], "\(s.log)")
    s = Shown(); a = s.c.pressed(); s.c.close(); s.c.taken(a, picture(1)); s.clock(60)
    check("nor one that comes after Stop", s.log.isEmpty, "\(s.log)")
}

print("a microphone that fails or is taken away")
do {
    struct Taken: Error {}
    let ended = Notification.Name("a call has ended")
    final class Mic { var fails = false, opened = 0, isOpen = false
        lazy var keep: KeepOn = KeepOn(open: { [unowned self] in opened += 1; if fails { throw Taken() }; isOpen = true }, close: { [unowned self] in isOpen = false },
                               watch: { [unowned self] in [NotificationCenter.default.addObserver(forName: Notification.Name("a call has ended"), object: nil, queue: nil) { [weak self] _ in _ = try? self?.keep.again() }] })
    }
    var m = Mic(); m.fails = true
    var told = false; do { try m.keep.start() } catch { told = true }
    check("a failed start is told", told && !m.keep.on)
    m.fails = false; NotificationCenter.default.post(name: ended, object: nil)
    check("after a failed start, the end of a call leaves it off", !m.isOpen && m.opened == 1, "\(m.opened)")
    m = Mic(); try? m.keep.start(); m.isOpen = false; NotificationCenter.default.post(name: ended, object: nil)
    check("while it is wanted, the end of a call puts it on again", m.isOpen && m.opened == 2, "\(m.opened)")
    m.keep.stop(); NotificationCenter.default.post(name: ended, object: nil)
    check("after a stop it stays off", !m.isOpen && m.opened == 2, "\(m.opened)")
}

print("the words of a photo")
do {        // files, because what is checked is what the app leaves in the folder
    let base = FileManager.default.temporaryDirectory.appendingPathComponent("words-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: base) }
    let w = try SessionWriter(root: base, info: SessionInfo(id: "2030-01-01_100000-photo", mode: "photo", started_utc: "2030-01-01T10:00:00.000Z", device: "synthetic", os: "0", lidar: true))
    w.onError = { check("writer error: \($0)", false) }
    w.append(Event(t: 0, type: "world_begin", world: "w-a"), to: "events.jsonl")
    w.audio(.init(repeating: 99, count: 48_000), t: 0.5, newSegment: true)
    for (t, x) in [(0.5, "The outlet left of the sink,"), (2, "it's dead.")] { w.append(Phrase(t0: t, t1: t + 1, text: x, words: []), to: "transcript.jsonl") }
    w.sync()
    func info() throws -> SessionInfo { try json.decode(SessionInfo.self, from: Data(contentsOf: w.dir.appendingPathComponent("session.json"))) }
    check("no note while it is being saved", (try? PhotoWords.save(note: "x", in: w.dir)) == nil)
    w.finish(endedAt: 3, world: "w-a") {}; w.sync()
    let before = try info(), rest = try Finalizer.files(in: w.dir).filter { $0.name != "session.json" }.map { "\($0.name) \($0.bytes)" }
    check("its sound and words are in the files of a walk", before.audio?.segments.first?.t == 0.5 && ["audio.m4a", "transcript.jsonl"].allSatisfy { n in before.files!.contains { $0.name == n } })
    check("what was said, and no note", PhotoWords.read(w.dir, before) == PhotoWords(said: "The outlet left of the sink, it's dead.", note: ""))
    try PhotoWords.save(note: "  \u{201C}left\u{201D} \u{1F50C}\n", in: w.dir)
    var noted = try info()
    check("a note is kept", PhotoWords.read(w.dir, noted)?.note == "\u{201C}left\u{201D} \u{1F50C}" && noted.format_minor == formatMinor)
    noted.note = nil
    let a = try SessionWriter.encoder().encode(noted), b = try SessionWriter.encoder().encode(before)
    check("and nothing else changed", try a == b && (Finalizer.files(in: w.dir).filter { $0.name != "session.json" }.map { "\($0.name) \($0.bytes)" }) == rest)
    try PhotoWords.save(note: String(repeating: "a", count: 5000), in: w.dir)
    check("a long one is cut", try info().note?.count == CaptureSettings.Words.mostCharacters)
    try PhotoWords.save(note: " ", in: w.dir)
    check("an empty one goes away", try info().note == nil)
    check("a walk has none of this", PhotoWords.read(base.appendingPathComponent("2030-01-01_100000-walk"), before) == nil)
}

for killed in [false, true] {
    let id = killed ? "2030-01-01_100000-killed" : "2030-01-01_100000-walk"
    try? FileManager.default.removeItem(at: out.appendingPathComponent(id))
    var info = SessionInfo(id: id, mode: "walk", started_utc: "2030-01-01T10:00:00.000Z", device: "synthetic", os: "0", lidar: true)
    info.clock.started_uptime = 1000
    let w = try SessionWriter(root: out, info: info)
    w.onError = { check("writer error: \($0)", false) }
    w.update { $0.feedback = FeedbackLog(battery_start: 0.8, battery_end: 0.75, looks: 5) }
    for l in try lines("events.jsonl") { w.append(try json.decode(Event.self, from: l), to: "events.jsonl") }
    for l in try lines("poses.jsonl") { w.append(try json.decode(PathRow.self, from: l), to: "poses.jsonl") }
    for l in try lines("transcript.jsonl") { w.append(try json.decode(Phrase.self, from: l), to: "transcript.jsonl") }
    for n in 0..<20 { w.append(HeadingRow(t: Double(n) / 4, magnetic: 90, accuracy: n == 3 ? -1 : 15, field: [1, 20, -40]), to: "heading.jsonl") }
    var anchors: [String: [AnchorRow]] = [:]
    for (s, jpg, depth, conf) in stills {
        var s = s
        anchors[s.world, default: []].append(AnchorRow(still: s.id, T: s.photo.T_refined!))
        s.photo.T_refined = nil
        w.perform { [s] w in
            try w.writeNow(jpg, to: s.photo.file); try w.writeNow(depth, to: s.depth!.file); try w.writeNow(conf, to: s.depth!.confidence!)
            try w.writeNow(json: s, to: "stills/\(s.id).json")
        }
    }
    // A pin in the middle of it, which tells the same correction as the photos.
    if let s = stills.map(\.0).first(where: { $0.id == "0003" }), let frames = try JSONSerialization.jsonObject(with: Data(contentsOf: film.appendingPathComponent("frames.json"))) as? [String: Any],
       let f = (frames["frames"] as? [[String: Any]])?[60], let T = f["T"] as? [[Double]] {
        let live = simd_float4x4(rows: T.map { SIMD4($0.map(Float.init)) }), fix = simd_float4x4(rows: s.photo.T_refined!.map { SIMD4($0) }) * simd_float4x4(rows: s.photo.T.map { SIMD4($0) }).inverse
        w.append(Event(t: f["t"] as! Double, type: "pin", world: "w-a", detail: "p0001", T: live.rows), to: "events.jsonl")
        w.append(Event(t: 40, type: "pin", world: "w-a", detail: "p0002", T: live.rows), to: "events.jsonl")       // ARKit lost this one
        anchors["w-a"]!.append(AnchorRow(still: "p0001", T: (fix * live).rows))
    }
    // The recording of every frame.
    if killed {
        wait(dead, for: "the recorder that is to be killed ends", 40)
        check("it was killed with enough frames written", written >= enough, "\(written) of \(enough)")
        for n in try FileManager.default.contentsOfDirectory(atPath: shotDir.path) {
            try? FileManager.default.removeItem(at: w.dir.appendingPathComponent(n))
            try FileManager.default.moveItem(at: shotDir.appendingPathComponent(n), to: w.dir.appendingPathComponent(n))
        }
        try FileManager.default.removeItem(at: shotDir)
        try Data([0, 0, 0, 8]).write(to: w.dir.appendingPathComponent("video/001.mov"))       // one that had not begun
    } else {
        let r = StreamRecorder(dir: w.dir, video: .init()), gone = DispatchSemaphore(value: 0)
        r.onEvent = { type, detail, t, world in print("       \(type): \(detail)"); w.append(Event(t: t, type: type, world: world, detail: detail), to: "events.jsonl") }
        r.onError = { check("recorder error: \($0)", false) }
        try play(film, to: r, speed: 2)
        r.finish { gone.signal() }
        wait(gone, for: "the walk that ends well is finished")
    }
    let half = nf / 2
    for (n, r) in [0..<half, half..<nf].enumerated() {
        let chunk = MeshChunk(vertices: V, faces: Array(F[r]), classes: Array(S[r]))
        w.perform { try $0.writeNow(chunk.data, to: "work/mesh-w-a/\(n).chunk") }
    }
    let planes = try json.decode([PlaneRow].self, from: text("planes.json"))
    w.perform { w in
        try w.writeNow(json: planes, to: "work/planes-w-a.json")
        for (world, rows) in anchors { try w.writeNow(json: rows, to: "work/anchors-\(world).json") }
    }
    // Ten seconds of tone, a gap, five more: two files that must come out as one with a map of the times.
    for (t0, secs) in [(1.0, 10), (30.0, 5)] {
        for s in 0..<(secs * 10) {
            let tone = (0..<4800).map { Int16(8000 * sin(Double($0 + s * 4800) * 440 * 2 * .pi / 48000)) }
            w.audio(tone, t: t0 + Double(s) / 10, newSegment: s == 0)
        }
    }
    let dir = out.appendingPathComponent(id)
    if killed {
        w.sync()
        let h = try FileHandle(forWritingTo: dir.appendingPathComponent("events.jsonl"))
        try h.seekToEnd(); try h.write(contentsOf: Data("{\"t\": 75.1, \"type\": \"pre".utf8)); try h.close()
        check("a killed session is seen as unfinished", Finalizer.isPending(dir))
        // Left as the kill left it, for trying the app's own recovery in the simulator.
        let raw = out.appendingPathComponent("unfinished")
        try? FileManager.default.removeItem(at: raw)
        try FileManager.default.createDirectory(at: raw, withIntermediateDirectories: true)
        try FileManager.default.copyItem(at: dir, to: raw.appendingPathComponent(id))
        try Finalizer.run(dir)
    } else {
        w.finish(endedAt: 75, world: "w-b") {}
        w.sync()
    }
    check("finalized", !Finalizer.isPending(dir))
    check("its video is there, and no scraps", (try? FileManager.default.contentsOfDirectory(atPath: dir.appendingPathComponent("video").path)) == ["000.mov"])
    let pins = try json.decode([PinRow].self, from: Data(contentsOf: dir.appendingPathComponent("pins.json")))
    check("pins are kept with their correction", pins.map(\.id) == ["p0001", "p0002"] && pins[0].T_refined != nil && pins[0].T_refined! != pins[0].T && pins[1].T_refined == nil)
    let done = try json.decode(SessionInfo.self, from: Data(contentsOf: dir.appendingPathComponent("session.json")))
    check("what the feedback cost is kept", done.feedback?.battery_end == 0.75 && done.feedback?.looks == 5 && done.device == "synthetic")
    check("end is known", done.ended_cleanly == !killed && abs((done.ended_t ?? 0) - 75) < 5.2, "\(done.ended_t ?? -1) \(done.ended_utc ?? "")")
    let seg = done.audio?.segments ?? []
    check("audio joined", seg.count == 2 && abs(seg[0].duration_s - 10) < 0.01 && seg[1].t == 30 && abs(seg[1].at_s - 10) < 0.01)
    try Finalizer.run(dir)                                          // a second run changes nothing
    let zip = try Zip.export(dir, into: out)
    check("zipped", FileManager.default.fileExists(atPath: zip.path), zip.lastPathComponent)
    let bytes = try Data(contentsOf: zip)
    var back = Data()
    try Zip.check(zip, of: dir) { back.append($0) }
    check("read back, every byte once", back == bytes)
    func bad(_ d: Data) -> Bool {
        let u = out.appendingPathComponent("bad.zip")
        try! d.write(to: u)
        defer { try? FileManager.default.removeItem(at: u) }
        do { try Zip.check(u, of: dir); return false } catch { return error is Zip.Broken }
    }
    check("cut anywhere is seen", (0..<40).allSatisfy { bad(bytes.prefix(bytes.count * $0 / 40)) } && bad(bytes.dropLast()) && bad(bytes + Data([0])))
    var rng = SystemRandomNumberGenerator(), missed = 0
    for n in 0..<400 {
        var d = bytes
        let at = n < 200 ? Int.random(in: 0..<d.count, using: &rng) : d.count - Int.random(in: 1...2000, using: &rng)
        d[at] ^= 1 << UInt8.random(in: 0..<8, using: &rng)
        if !bad(d) { missed += 1 }
    }
    check("and any single wrong bit", missed == 0, "\(missed) of 400 passed")
    let extra = dir.appendingPathComponent("stills/extra.jpg")
    try Data([1]).write(to: extra)
    check("a file of the session that is not in it is seen", bad(bytes))
    try FileManager.default.removeItem(at: extra)
    try FileManager.default.removeItem(at: dir)
}
print(failures == 0 ? "all ok" : "FAILED \(failures)")
exit(failures == 0 ? 0 : 1)
