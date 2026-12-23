// Turns a recorded session, finished or cut short by a kill, into the layout of the format description. Safe to run again at any point:
// outputs are written atomically from work/, and work/ is only dropped once they all exist.
import AVFoundation
import Foundation

enum Finalizer {
    static func isPending(_ dir: URL) -> Bool { FileManager.default.fileExists(atPath: dir.appendingPathComponent("work").path) }

    /// The captures in a folder, the newest first.
    static func sessions(in root: URL) -> [URL] {
        let all = (try? FileManager.default.contentsOfDirectory(at: root, includingPropertiesForKeys: nil)) ?? []
        return all.filter { FileManager.default.fileExists(atPath: $0.appendingPathComponent("session.json").path) }
            .sorted { $0.lastPathComponent > $1.lastPathComponent }
    }

    static func run(_ dir: URL) throws {
        let fm = FileManager.default, work = dir.appendingPathComponent("work")
        try? fm.removeItem(at: dir.appendingPathComponent("work.done"))
        guard isPending(dir) else { return }
        func save<T: Encodable>(_ v: T, _ name: String) throws {
            try SessionWriter.encoder(pretty: true).encode(v).write(to: dir.appendingPathComponent(name), options: .atomic)
        }
        func load<T: Decodable>(_ type: T.Type, _ url: URL) -> T? {
            (try? Data(contentsOf: url)).flatMap { try? JSONDecoder().decode(type, from: $0) }
        }

        guard var info = load(SessionInfo.self, dir.appendingPathComponent("session.json")) else { throw CocoaError(.fileReadCorruptFile) }
        let events = rows(Event.self, dir.appendingPathComponent("events.jsonl"))
        var worlds: [SessionInfo.World] = []
        for e in events where e.type == "world_begin" {
            worlds.append(.init(index: worlds.count, id: e.world, t: e.t, reason: e.detail ?? ""))
        }
        let end = events.last { $0.type == "session_end" }?.t
        let lastSeen = max(events.last?.t ?? 0, rows(PathRow.self, dir.appendingPathComponent("poses.jsonl")).last?.t ?? 0)
        info.worlds = worlds
        info.ended_cleanly = end != nil
        info.ended_t = end ?? lastSeen
        if let start = ISO8601DateFormatter.parse(info.started_utc) {
            info.ended_utc = ISO8601DateFormatter.stamp(start.addingTimeInterval(info.ended_t ?? 0))
        }

        try mergeMesh(worlds: worlds, work: work, to: dir.appendingPathComponent("mesh.ply"))
        var planes: [PlaneRow] = []
        var pins = events.compactMap { e in e.type == "pin" ? e.T.map { PinRow(id: e.detail ?? "", t: e.t, world: e.world, T: $0) } : nil }
        for w in worlds {
            planes += load([PlaneRow].self, work.appendingPathComponent("planes-\(w.id).json")) ?? []
            for a in load([AnchorRow].self, work.appendingPathComponent("anchors-\(w.id).json")) ?? [] {
                if let i = pins.firstIndex(where: { $0.id == a.still }) { pins[i].T_refined = a.T; continue }
                let name = "stills/\(a.still).json"
                guard var still = load(Still.self, dir.appendingPathComponent(name)) else { continue }
                still.photo.T_refined = a.T
                try save(still, name)
            }
        }
        try save(planes, "planes.json")
        if !pins.isEmpty { try save(pins, "pins.json") }
        info.audio = try joinAudio(work: work, to: dir.appendingPathComponent("audio.m4a"))

        tidyVideo(dir.appendingPathComponent("video"))
        KeyFrame.make(dir)
        info.files = try files(in: dir).filter { $0.name != "session.json" }
        try save(info, "session.json")
        // Rename first: a half-deleted work/ must never be finalized again.
        let done = dir.appendingPathComponent("work.done")
        try fm.moveItem(at: work, to: done)
        try fm.removeItem(at: done)
    }

    /// A kill can leave a video that has not begun, which nothing can open, and the system's own scraps beside it.
    private static func tidyVideo(_ dir: URL) {
        let fm = FileManager.default, names = (try? fm.contentsOfDirectory(atPath: dir.path)) ?? []
        for n in names {
            let url = dir.appendingPathComponent(n)
            if n.wholeMatch(of: #/\d{3}\.mov/#) == nil || !opens(url) { try? fm.removeItem(at: url) }
        }
        if ((try? fm.contentsOfDirectory(atPath: dir.path)) ?? ["x"]).isEmpty { try? fm.removeItem(at: dir) }
    }

    /// Whether a movie has its table of contents. Reads a few bytes per part of the file, never the pictures.
    private static func opens(_ url: URL) -> Bool {
        guard let f = try? FileHandle(forReadingFrom: url) else { return false }
        defer { try? f.close() }
        var at: UInt64 = 0
        while (try? f.seek(toOffset: at)) != nil, let h = try? f.read(upToCount: 16), h.count >= 8 {
            if h[4..<8] == Data("moov".utf8) { return true }
            var size = h[0..<4].reduce(UInt64(0)) { $0 << 8 | UInt64($1) }
            if size == 1, h.count == 16 { size = h[8..<16].reduce(0) { $0 << 8 | UInt64($1) } }
            guard size >= 8, at < .max - size else { return false }
            at += size
        }
        return false
    }

    /// Relative names and sizes, without working files.
    static func files(in dir: URL) throws -> [SessionInfo.FileEntry] {
        let base = dir.standardizedFileURL.resolvingSymlinksInPath().path + "/"
        var out: [SessionInfo.FileEntry] = []
        for case let url as URL in FileManager.default.enumerator(at: dir, includingPropertiesForKeys: [.isRegularFileKey, .fileSizeKey]) ?? .init() {
            let v = try url.resourceValues(forKeys: [.isRegularFileKey, .fileSizeKey])
            let name = String(url.standardizedFileURL.resolvingSymlinksInPath().path.dropFirst(base.count))
            guard v.isRegularFile == true, !name.hasPrefix("work"), !name.hasPrefix(".") else { continue }
            out.append(.init(name: name, bytes: Int64(v.fileSize ?? 0)))
        }
        return out.sorted { $0.name < $1.name }
    }

    /// Rows of a JSON-lines file; a line cut off by a kill is skipped.
    static func rows<T: Decodable>(_ type: T.Type, _ url: URL) -> [T] {
        guard let data = try? Data(contentsOf: url) else { return [] }
        let d = JSONDecoder()
        return data.split(separator: 0x0A).compactMap { try? d.decode(type, from: $0) }
    }

    /// Joins the chunks of every world into one binary PLY, holding one chunk in memory at a time.
    private static func mergeMesh(worlds: [SessionInfo.World], work: URL, to url: URL) throws {
        var chunks: [(url: URL, world: UInt8, nv: Int, nf: Int)] = []
        func count(_ d: Data, _ at: Int) -> Int { d.withUnsafeBytes { Int($0.loadUnaligned(fromByteOffset: at, as: UInt32.self)) } }
        for w in worlds {
            let dir = work.appendingPathComponent("mesh-\(w.id)")
            for f in (try? FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil)) ?? [] {
                let d = try Data(contentsOf: f, options: .alwaysMapped)
                guard d.count >= 8, d.count == 8 + count(d, 0) * 12 + count(d, 4) * 13 else { continue }
                chunks.append((f, UInt8(min(w.index, 255)), count(d, 0), count(d, 4)))
            }
        }
        let tmp = work.appendingPathComponent("mesh.ply.partial")
        try Data().write(to: tmp)
        let out = try FileHandle(forWritingTo: tmp)
        var head = "ply\nformat binary_little_endian 1.0\nelement vertex \(chunks.reduce(0) { $0 + $1.nv })\n"
        head += "property float x\nproperty float y\nproperty float z\nproperty uchar world\n"
        head += "element face \(chunks.reduce(0) { $0 + $1.nf })\n"
        head += "property list uchar int vertex_indices\nproperty uchar surface\nend_header\n"
        try out.write(contentsOf: Data(head.utf8))
        for c in chunks {
            try autoreleasepool {
                let d = try Data(contentsOf: c.url)
                var bytes = [UInt8](); bytes.reserveCapacity(c.nv * 13)
                d.withUnsafeBytes { raw in
                    for i in 0..<c.nv { bytes.append(contentsOf: raw[(8 + i * 12)..<(20 + i * 12)]); bytes.append(c.world) }
                }
                try out.write(contentsOf: Data(bytes))
            }
        }
        var base: UInt32 = 0
        for c in chunks {
            try autoreleasepool {
                let d = try Data(contentsOf: c.url)
                var bytes = [UInt8](); bytes.reserveCapacity(c.nf * 14)
                let faces = 8 + c.nv * 12, classes = faces + c.nf * 12
                d.withUnsafeBytes { raw in
                    for i in 0..<c.nf {
                        bytes.append(3)
                        for k in 0..<3 {
                            let v = raw.loadUnaligned(fromByteOffset: faces + i * 12 + k * 4, as: UInt32.self) + base
                            withUnsafeBytes(of: v) { bytes.append(contentsOf: $0) }
                        }
                        bytes.append(raw[classes + i])
                    }
                }
                try out.write(contentsOf: Data(bytes))
                base += UInt32(c.nv)
            }
        }
        try out.close()
        _ = try FileManager.default.replaceItemAt(url, withItemAt: tmp)
    }

    /// Encodes the crash-safe WAV pieces into one AAC file. Pieces are joined without the gaps; `segments` maps the times.
    private static func joinAudio(work: URL, to url: URL) throws -> SessionInfo.Audio? {
        let pieces = rows(AudioRow.self, work.appendingPathComponent("audio.jsonl"))
        guard let rate = pieces.first?.rate else { return nil }
        let tmp = work.appendingPathComponent("audio-joined.m4a")
        try? FileManager.default.removeItem(at: tmp)
        var segments: [SessionInfo.Audio.Segment] = [], frames = 0
        do {
            let out = try AVAudioFile(forWriting: tmp, settings: [
                AVFormatIDKey: kAudioFormatMPEG4AAC, AVSampleRateKey: rate, AVNumberOfChannelsKey: 1, AVEncoderBitRateKey: CaptureSettings.Sound.bitsPerSecond,
            ], commonFormat: .pcmFormatInt16, interleaved: true)
            defer { out.close() }
            for p in pieces {
                // Read by size, not by header: the header is stale after a kill.
                guard let h = try? FileHandle(forReadingFrom: work.deletingLastPathComponent().appendingPathComponent(p.file)) else { continue }
                defer { try? h.close() }
                try h.seek(toOffset: 44)
                let start = frames
                while let data = try h.read(upToCount: 1 << 18), data.count >= 2 {
                    let n = data.count / 2
                    guard let buf = AVAudioPCMBuffer(pcmFormat: out.processingFormat, frameCapacity: AVAudioFrameCount(n)) else { break }
                    buf.frameLength = AVAudioFrameCount(n)
                    data.withUnsafeBytes { raw in UnsafeMutableRawPointer(buf.int16ChannelData![0]).copyMemory(from: raw.baseAddress!, byteCount: n * 2) }
                    try out.write(from: buf)
                    frames += n
                }
                if frames > start {
                    segments.append(.init(at_s: Double(start) / Double(rate), t: p.t, duration_s: Double(frames - start) / Double(rate)))
                }
            }
        }
        guard frames > 0 else { return nil }
        _ = try FileManager.default.replaceItemAt(url, withItemAt: tmp)
        return .init(file: url.lastPathComponent, rate: rate, segments: segments)
    }
}

extension ISO8601DateFormatter {
    static func parse(_ s: String) -> Date? {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f.date(from: s)
    }
}
