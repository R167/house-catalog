// Everything the sensors see during a walk: a row for every frame, video, and raw depth. On a queue of its own, because the writer's
// queue also makes photos. Whoever hands over a frame never waits: when this falls behind, frames are left out, and counted.
import AVFoundation
import VideoToolbox
import CoreVideo
import Foundation
import simd
import zlib

/// One row of frames.jsonl. The format description explains it.
struct FrameRow: Codable {
    var t: Double
    var world: String
    var T: [[Float]]
    var tracking: String
    var exposure_s: Double?
    var K: [[Float]]?                       // only where it or the size differs from the row before
    var size: [Int]?
    var video: Int?                         // video/NNN.mov that has this frame
    var pts: Int64?                         // and when in it, in microseconds from its start
    var depth: Block?
    struct Block: Codable { var at: Int64; var bytes: Int }
}

/// One depth map as a block of depth.bin: "RCD1", width, height, size of the rest, then zlib. Inside it: confidence, then the millimetres as
/// what each differs from its neighbours, low bytes before high ones. Loses nothing but what is below a millimetre; a seventh of the size.
enum DepthBlock {
    static let head = 12

    static func pack(_ metres: UnsafeBufferPointer<Float>, _ confidence: UnsafeBufferPointer<UInt8>?, width w: Int, height h: Int) -> Data? {
        let n = w * h
        guard metres.count == n, w < 65536, h < 65536, confidence.map({ $0.count == n }) ?? true else { return nil }
        var raw = [UInt8](repeating: 2, count: 3 * n), mm = [UInt16](repeating: 0, count: n)
        if let confidence { for i in 0..<n { raw[i] = confidence[i] } }
        for i in 0..<n { let v = metres[i] * 1000; mm[i] = v > 0 && v < 65535 ? UInt16(v.rounded()) : 0 }      // not a number: 0, none
        for y in 0..<h {
            for x in 0..<w {
                let i = y * w + x, left = x > 0 ? mm[i - 1] : 0, up = y > 0 ? mm[i - w] : 0, corner = x > 0 && y > 0 ? mm[i - w - 1] : 0
                let d = Int16(bitPattern: mm[i] &- left &- up &+ corner), z = UInt16(bitPattern: (d << 1) ^ (d >> 15))
                raw[n + i] = UInt8(truncatingIfNeeded: z)
                raw[2 * n + i] = UInt8(z >> 8)
            }
        }
        var size = compressBound(uLong(raw.count)), out = Data(count: head + Int(size))
        let ok = out.withUnsafeMutableBytes { o in
            compress2(o.baseAddress!.assumingMemoryBound(to: Bytef.self) + head, &size, raw, uLong(raw.count), 1) == Z_OK
        }
        guard ok else { return nil }
        out.count = head + Int(size)
        out.replaceSubrange(0..<4, with: "RCD1".utf8)
        out.withUnsafeMutableBytes { o in
            o.storeBytes(of: UInt16(w).littleEndian, toByteOffset: 4, as: UInt16.self)
            o.storeBytes(of: UInt16(h).littleEndian, toByteOffset: 6, as: UInt16.self)
            o.storeBytes(of: UInt32(size).littleEndian, toByteOffset: 8, as: UInt32.self)
        }
        return out
    }
}

final class StreamRecorder: @unchecked Sendable {
    struct Frame {
        var t: Double
        var world: String
        var T: simd_float4x4
        var K: simd_float3x3
        var tracking: String
        var exposure: Double?
        var image: CVPixelBuffer
        var depth: CVPixelBuffer?           // Float32 metres
        var confidence: CVPixelBuffer?
    }

    /// For a still of any moment between the photos: 34 MB a minute. Few good pictures beat many poor ones. Tried on the first real walk, which had
    /// 30 a second at full size and 90 MB: smaller pictures blur a switch at 3 m, fewer bits smear lettering. So the bits rise and fall with the rate:
    /// 300,000 for a picture. Each depth map goes with a picture; at full rate two pictures of three have one.
    static let videoRate = 15, videoEvery = 1.0 / Double(videoRate), bitRate = 300_000 * videoRate, mostLines = 1080

    /// The size a picture is kept at: the whole view, scaled down.
    static func size(of image: CVPixelBuffer) -> [Int] {
        let w = CVPixelBufferGetWidth(image), h = CVPixelBufferGetHeight(image)
        return h <= mostLines ? [w, h] : [Int((Double(w * mostLines) / Double(h) / 2).rounded()) * 2, mostLines]
    }
    /// Intrinsics for the same view at another size; (0,0) is the middle of the first pixel.
    static func scaled(_ K: simd_float3x3, _ x: Float, _ y: Float) -> simd_float3x3 {
        var k = K
        k[0][0] *= x; k[1][1] *= y
        k[2][0] = (k[2][0] + 0.5) * x - 0.5; k[2][1] = (k[2][1] + 0.5) * y - 0.5
        return k
    }

    static let most = 3                     // frames whose pictures may wait here. ARKit has few of them and stops the camera when they run out.
    static let mostRows = 600               // rows are small: ten seconds of them

    /// On the recorder's queue: type, detail, time and world for events.jsonl.
    var onEvent: ((String, String, Double, String) -> Void)?
    /// Once, when a part of the recording has stopped for good.
    var onError: ((String) -> Void)?
    /// Heat, free bytes, bytes of this session. Asked every five seconds.
    var conditions: () -> (heat: ProcessInfo.ThermalState, free: Int64, used: Int64)

    private let dir: URL
    private let queue = DispatchQueue(label: "session.stream", qos: .userInitiated)
    private let lock = NSLock()

    // Under the lock: what the thread that brings frames decides by.
    private var waitingPictures = 0, waitingRows = 0
    private var level = StreamLevel.full
    private var lastVideo = -1.0, depthDue = 0.0
    private var lost = (video: 0, depth: 0, rows: 0), mostWaiting = 0, ended = false, gaveUp = false

    // On the queue only.
    private var policy = StreamPolicy()
    private var rows: FileHandle?, blocks: FileHandle?, blocksEnd: Int64 = 0
    private var video: Video?, videos = 0, failures = 0, retryAt = 0.0, videoOver = false
    private var told: Set<String> = []
    private var last: (K: simd_float3x3, size: [Int])?, lastCheck = -1.0
    private var done = (video: 0, depth: 0, rows: 0)
    private let encoder = SessionWriter.encoder()

    init(dir: URL) {
        self.dir = dir
        conditions = {
            let free = (try? URL(fileURLWithPath: dir.path).resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey]))?.volumeAvailableCapacityForImportantUsage ?? .max
            return (ProcessInfo.processInfo.thermalState, free, ((try? Finalizer.files(in: dir)) ?? []).reduce(0) { $0 + $1.bytes })
        }
    }

    // MARK: from the thread that gets the frames

    /// Whether the walk has video now. Without it photos matter more.
    var hasVideo: Bool { lock.withLock { level.video && !gaveUp && !ended } }

    /// Takes what is due of a frame. Returns at once, whatever the disk and the encoder do.
    func take(_ f: Frame) {
        let due: (video: Bool, depth: Bool)? = lock.withLock {
            guard !ended else { return nil }
            guard waitingRows < Self.mostRows else { lost.rows += 1; return nil }
            // A little early counts as due: frames do not come to the microsecond.
            var v = level.video && f.t - lastVideo >= Self.videoEvery - 0.005
            // Depth goes by a timetable, not by the map before: its rate stays right though the pictures it waits for come at another.
            let every = level.depthEvery ?? 0
            var d = f.depth != nil && every > 0 && f.t >= depthDue - 0.008
            // A depth map goes with a picture of the same moment where there is video.
            if d, level.video, !v { d = false }
            if d { depthDue = f.t - depthDue < every ? depthDue + every : f.t + every }
            if v || d {
                if waitingPictures >= Self.most {
                    if v { lost.video += 1; lastVideo = f.t }
                    if d { lost.depth += 1 }
                    (v, d) = (false, false)
                } else {
                    waitingPictures += 1
                    mostWaiting = max(mostWaiting, waitingPictures)
                    if v { lastVideo = f.t }
                }
            }
            waitingRows += 1
            return (v, d)
        }
        guard let due else { return }
        let size = Self.size(of: f.image)           // rows tell of the picture as it is kept
        var row = FrameRow(t: f.t, world: f.world, T: [], tracking: f.tracking, exposure_s: f.exposure)
        let T = f.T, K = Self.scaled(f.K, Float(size[0]) / Float(CVPixelBufferGetWidth(f.image)), Float(size[1]) / Float(CVPixelBufferGetHeight(f.image)))
        guard due.video || due.depth else {
            queue.async { [self] in autoreleasepool { row.T = T.rows; write(&row, K, size) }; lock.withLock { waitingRows -= 1 } }
            return
        }
        let image = due.video ? f.image : nil, depth = due.depth ? f.depth : nil, confidence = due.depth ? f.confidence : nil
        let t = f.t, world = f.world                // not `f`: it holds the whole frame's pictures
        queue.async { [self] in
            autoreleasepool {
                row.T = T.rows
                if let image { (row.video, row.pts) = add(image, t, world) }
                if let depth { row.depth = add(depth, confidence) }
                write(&row, K, size)
            }
            // Copies were made, so ARKit gets its own back within milliseconds, however long the encoder takes.
            lock.withLock { waitingRows -= 1; waitingPictures -= 1 }
        }
    }

    /// The camera is about to stop: closes the video, which would not survive it. The next frame starts another file.
    func cut() { queue.async { [self] in closeVideo() } }

    /// Writes what is waiting, closes the files, then calls `then`.
    func finish(then: @escaping @Sendable () -> Void) {
        lock.withLock { ended = true }
        queue.async { [self] in
            closeVideo()
            for h in [rows, blocks] { try? h?.synchronize(); try? h?.close() }
            (rows, blocks) = (nil, nil)
            let (l, m) = lock.withLock { (lost, mostWaiting) }
            onEvent?("stream_end", "\(done.rows) frames, \(l.rows) left out; video \(done.video), \(l.video) left out; depth \(done.depth), \(l.depth) left out; at most \(m) waiting", lastT, lastWorld)
            then()
        }
    }

    /// For tests: waits until nothing is.
    func sync() { queue.sync {} }

    // MARK: on the queue

    private var lastT = 0.0, lastWorld = ""

    private func write(_ row: inout FrameRow, _ K: simd_float3x3, _ size: [Int]) {
        done.video += row.video == nil ? 0 : 1
        done.depth += row.depth == nil ? 0 : 1
        if last == nil || last!.K != K || last!.size != size { (row.K, row.size) = (K.rows, size) }
        do {
            if rows == nil { rows = try open("frames.jsonl") }
            guard var line = try SessionWriter.line(row, encoder) else { return }
            line.append(0x0A)
            try rows!.write(contentsOf: line)
            last = (K, size)
            done.rows += 1
        } catch { fail("frames", error) }
        (lastT, lastWorld) = (row.t, row.world)
        if row.t - lastCheck >= 5 { lastCheck = row.t; check(row.t) }
    }

    private func open(_ name: String) throws -> FileHandle {
        let url = dir.appendingPathComponent(name)
        if !FileManager.default.fileExists(atPath: url.path) { try Data().write(to: url) }
        let h = try FileHandle(forWritingTo: url)
        try h.seekToEnd()
        return h
    }

    private func check(_ t: Double) {
        let c = conditions()
        guard let (to, why) = policy.next(t: t, heat: c.heat, free: c.free, used: c.used) else { return }
        lock.withLock { level = to }
        if !to.video { closeVideo() }
        onEvent?("stream_level", "\(to.name): \(why)", t, lastWorld)
    }

    private func add(_ depth: CVPixelBuffer, _ confidence: CVPixelBuffer?) -> FrameRow.Block? {
        if told.contains("depth") { return nil }
        let w = CVPixelBufferGetWidth(depth), h = CVPixelBufferGetHeight(depth)
        let values = depth.tight(Float.self), conf = confidence.flatMap { CVPixelBufferGetWidth($0) == w && CVPixelBufferGetHeight($0) == h ? $0.tight(UInt8.self) : nil }
        let block = values.withUnsafeBufferPointer { v in conf.map { c in c.withUnsafeBufferPointer { DepthBlock.pack(v, $0, width: w, height: h) } } ?? DepthBlock.pack(v, nil, width: w, height: h) }
        guard let block else { return nil }
        do {
            if blocks == nil { blocks = try open("depth.bin"); blocksEnd = Int64(try blocks!.offset()) }
            try blocks!.write(contentsOf: block)
            defer { blocksEnd += Int64(block.count) }
            return .init(at: blocksEnd, bytes: block.count)
        } catch {
            fail("depth", error)
            return nil
        }
    }

    /// Each part says once that it has stopped; the others go on.
    private func fail(_ what: String, _ error: Error) {
        guard told.insert(what).inserted else { return }
        onEvent?("stream_failed", "\(what): \(error.localizedDescription)", lastT, lastWorld)
        onError?(error.localizedDescription)
    }

    // MARK: video

    private func add(_ image: CVPixelBuffer, _ t: Double, _ world: String) -> (Int?, Int64?) {
        guard !videoOver, t >= retryAt else { return (nil, nil) }
        do {
            let size = Self.size(of: image)
            if let v = video, v.size != size { closeVideo() }
            if video == nil {
                try FileManager.default.createDirectory(at: dir.appendingPathComponent("video"), withIntermediateDirectories: true)
                // Numbers go on where an earlier file left off, also one that failed.
                video = try Video(url: dir.appendingPathComponent(String(format: "video/%03d.mov", videos)), index: videos, start: t, like: image, bitRate: Self.bitRate)
                videos += 1
            }
            guard let pts = try video!.add(image, at: t) else { lock.withLock { lost.video += 1 }; return (nil, nil) }
            if t - video!.start > 10 { failures = 0 }
            return (video!.index, pts)
        } catch {
            // The encoder belongs to the system, which takes it away at times. Up to its last two seconds the file is good.
            video = nil
            failures += 1
            retryAt = t + 1
            if failures >= 3 { videoOver = true; lock.withLock { gaveUp = true }; fail("video", error) } else { onEvent?("video_restarted", error.localizedDescription, t, world) }
            return (nil, nil)
        }
    }

    private func closeVideo() {
        video?.close()
        video = nil
    }

    private final class Video {
        let index: Int, start: Double, size: [Int]
        private let writer: AVAssetWriter, input: AVAssetWriterInput, adaptor: AVAssetWriterInputPixelBufferAdaptor
        private var pool: CVPixelBufferPool?, scaler: VTPixelTransferSession?
        private static let mostBuffers = 8          // 4 MB each

        init(url: URL, index: Int, start: Double, like image: CVPixelBuffer, bitRate: Int) throws {
            (self.index, self.start, size) = (index, start, StreamRecorder.size(of: image))
            try? FileManager.default.removeItem(at: url)
            writer = try AVAssetWriter(outputURL: url, fileType: .mov)
            writer.movieFragmentInterval = CMTime(value: 2, timescale: 1)       // what a kill can cost
            input = AVAssetWriterInput(mediaType: .video, outputSettings: [
                AVVideoCodecKey: AVVideoCodecType.hevc, AVVideoWidthKey: size[0], AVVideoHeightKey: size[1],
                AVVideoCompressionPropertiesKey: [
                    AVVideoAverageBitRateKey: bitRate, AVVideoExpectedSourceFrameRateKey: StreamRecorder.videoRate,
                    AVVideoMaxKeyFrameIntervalDurationKey: 1, AVVideoAllowFrameReorderingKey: false,       // reordering would hold on to pictures
                ] as [String: Any],
            ])
            input.expectsMediaDataInRealTime = true
            input.mediaTimeScale = 1_000_000
            adaptor = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: input, sourcePixelBufferAttributes: nil)
            let attributes: [CFString: Any] = [kCVPixelBufferPixelFormatTypeKey: CVPixelBufferGetPixelFormatType(image), kCVPixelBufferWidthKey: size[0],
                                               kCVPixelBufferHeightKey: size[1], kCVPixelBufferIOSurfacePropertiesKey: [:] as CFDictionary]
            CVPixelBufferPoolCreate(nil, nil, attributes as CFDictionary, &pool)
            writer.add(input)
            VTPixelTransferSessionCreate(allocator: nil, pixelTransferSessionOut: &scaler)
            guard pool != nil, scaler != nil, writer.startWriting() else { throw writer.error ?? CocoaError(.fileWriteUnknown) }
            writer.startSession(atSourceTime: .zero)
        }

        /// When in the file it went, or nil if the encoder is behind.
        func add(_ image: CVPixelBuffer, at t: Double) throws -> Int64? {
            guard writer.status == .writing else { throw writer.error ?? CocoaError(.fileWriteUnknown) }
            guard input.isReadyForMoreMediaData else { return nil }
            var copy: CVPixelBuffer?
            CVPixelBufferPoolCreatePixelBufferWithAuxAttributes(nil, pool!, [kCVPixelBufferPoolAllocationThresholdKey: Self.mostBuffers] as CFDictionary, &copy)
            guard let copy else { return nil }
            if size == [CVPixelBufferGetWidth(image), CVPixelBufferGetHeight(image)] {
                guard image.copy(to: copy) else { throw CocoaError(.featureUnsupported) }
            } else {
                let e = VTPixelTransferSessionTransferImage(scaler!, from: image, to: copy)
                guard e == noErr else { throw NSError(domain: NSOSStatusErrorDomain, code: Int(e)) }
            }
            let pts = Int64(((t - start) * 1e6).rounded())
            guard adaptor.append(copy, withPresentationTime: CMTime(value: pts, timescale: 1_000_000)) else { throw writer.error ?? CocoaError(.fileWriteUnknown) }
            return pts
        }

        func close() {
            guard writer.status == .writing else { return }
            input.markAsFinished()
            let wait = DispatchSemaphore(value: 0)
            writer.finishWriting { wait.signal() }
            _ = wait.wait(timeout: .now() + 10)
        }
    }
}

extension CVPixelBuffer {
    /// A copy without the gaps at the ends of the lines.
    func tight<T>(_ type: T.Type) -> [T] {
        CVPixelBufferLockBaseAddress(self, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(self, .readOnly) }
        let w = CVPixelBufferGetWidth(self), h = CVPixelBufferGetHeight(self), step = CVPixelBufferGetBytesPerRow(self), line = w * MemoryLayout<T>.stride
        guard let base = CVPixelBufferGetBaseAddress(self), step >= line else { return [] }
        return [T](unsafeUninitializedCapacity: w * h) { to, n in
            for y in 0..<h { memcpy(to.baseAddress! + y * w, base + y * step, line) }
            n = w * h
        }
    }

    /// Same size and format. False if its bytes cannot be read.
    func copy(to other: CVPixelBuffer) -> Bool {
        guard CVPixelBufferGetPixelFormatType(self) == CVPixelBufferGetPixelFormatType(other), CVPixelBufferGetHeight(self) == CVPixelBufferGetHeight(other) else { return false }
        CVPixelBufferLockBaseAddress(self, .readOnly); CVPixelBufferLockBaseAddress(other, [])
        defer { CVPixelBufferUnlockBaseAddress(other, []); CVPixelBufferUnlockBaseAddress(self, .readOnly) }
        func lines(_ a: UnsafeMutableRawPointer?, _ b: UnsafeMutableRawPointer?, _ p: Int, _ q: Int, _ h: Int) -> Bool {
            guard let a, let b else { return false }
            if p == q { memcpy(b, a, p * h) } else { for y in 0..<h { memcpy(b + y * q, a + y * p, min(p, q)) } }
            return true
        }
        let planes = CVPixelBufferGetPlaneCount(self)
        guard planes == CVPixelBufferGetPlaneCount(other) else { return false }
        if planes == 0 { guard lines(CVPixelBufferGetBaseAddress(self), CVPixelBufferGetBaseAddress(other), CVPixelBufferGetBytesPerRow(self), CVPixelBufferGetBytesPerRow(other), CVPixelBufferGetHeight(self)) else { return false } }
        for i in 0..<planes {
            guard lines(CVPixelBufferGetBaseAddressOfPlane(self, i), CVPixelBufferGetBaseAddressOfPlane(other, i), CVPixelBufferGetBytesPerRowOfPlane(self, i),
                        CVPixelBufferGetBytesPerRowOfPlane(other, i), CVPixelBufferGetHeightOfPlane(self, i)) else { return false }
        }
        CVBufferPropagateAttachments(self, other)
        return true
    }
}
