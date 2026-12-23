// Everything that touches the disk. Each file is complete before the row that names it is appended, so a killed
// app leaves a readable session that is only missing its last moments.
import Foundation
import simd

struct MeshChunk {
    var vertices: [SIMD3<Float>]            // world
    var faces: [SIMD3<UInt32>]
    var classes: [UInt8]                    // one per face

    /// Working form: counts, packed vertices, indices, classes. Finalizer joins the chunks into mesh.ply.
    var data: Data {
        var d = Data(capacity: 8 + vertices.count * 12 + faces.count * 13)
        withUnsafeBytes(of: (UInt32(vertices.count), UInt32(faces.count))) { d.append(contentsOf: $0) }
        vertices.flatMap(\.list).withUnsafeBytes { d.append(contentsOf: $0) }
        faces.flatMap { [$0.x, $0.y, $0.z] }.withUnsafeBytes { d.append(contentsOf: $0) }
        d.append(contentsOf: classes)
        return d
    }
}

final class SessionWriter: @unchecked Sendable {
    let dir: URL
    private let info: SessionInfo
    /// What this capture is made with, from its first moment to its last photo.
    var settings: RecordedSettings { info.settings ?? .init() }
    private let queue = DispatchQueue(label: "session.writer", qos: .userInitiated)
    private var handles: [String: FileHandle] = [:]
    private var wav: WavFile?
    /// Called on the writer's queue with the first failure of each kind, such as a full disk.
    var onError: ((String) -> Void)?

    init(root: URL, info: SessionInfo) throws {
        self.info = info
        dir = root.appendingPathComponent(info.id, isDirectory: true)
        for sub in ["stills", "work"] {
            try FileManager.default.createDirectory(at: dir.appendingPathComponent(sub), withIntermediateDirectories: true)
        }
        try Self.encoder(pretty: true).encode(info).write(to: dir.appendingPathComponent("session.json"), options: .atomic)
    }

    /// It refuses a value that is no number: no reader takes one.
    static func encoder(pretty: Bool = false) -> JSONEncoder {
        let e = JSONEncoder()
        e.outputFormatting = pretty ? [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes] : [.sortedKeys, .withoutEscapingSlashes]
        return e
    }

    /// Runs `body` in order with every other write. Use it for slow work too, such as encoding a photo.
    func perform(_ body: @escaping (SessionWriter) throws -> Void) {
        queue.async {
            do { try body(self) } catch { self.onError?("\(error.localizedDescription)") }
        }
    }

    func append<R: Encodable>(_ row: R, to name: String) { perform { try $0.appendNow(row, to: name) } }

    // MARK: inside perform { }

    func appendNow<R: Encodable>(_ row: R, to name: String) throws {
        // A row with a value that is no number is left out, and only that row.
        guard var line = try Self.line(row) else { return }
        line.append(0x0A)
        let h: FileHandle
        if let known = handles[name] { h = known } else {
            let url = dir.appendingPathComponent(name)
            if !FileManager.default.fileExists(atPath: url.path) { try Data().write(to: url) }
            h = try FileHandle(forWritingTo: url)
            try h.seekToEnd()
            handles[name] = h
        }
        try h.write(contentsOf: line)
    }

    /// nil for a row that has a value that is no number.
    static func line<R: Encodable>(_ row: R, _ encoder: JSONEncoder = encoder()) throws -> Data? {
        do { return try encoder.encode(row) } catch EncodingError.invalidValue { return nil }
    }

    func writeNow(_ data: Data, to name: String) throws {
        let url = dir.appendingPathComponent(name)
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try data.write(to: url, options: .atomic)
    }

    func writeNow<R: Encodable>(json: R, to name: String) throws { try writeNow(Self.encoder(pretty: true).encode(json), to: name) }

    func removeNow(_ name: String) { try? FileManager.default.removeItem(at: dir.appendingPathComponent(name)) }

    // MARK: audio

    static let audioRate = CaptureSettings.Sound.samplesPerSecond

    /// Appends mono samples. `t` is when the first one was heard; a gap starts a new file.
    func audio(_ samples: [Int16], t: Double, newSegment: Bool) {
        perform { w in
            if newSegment || w.wav == nil {
                try w.wav?.close()
                let n = (w.wav?.index ?? -1) + 1
                let name = String(format: "work/audio-%03d.wav", n)
                w.wav = try WavFile(url: w.dir.appendingPathComponent(name), index: n, rate: Self.audioRate)
                try w.appendNow(AudioRow(file: name, sample: 0, t: t, rate: Self.audioRate), to: "work/audio.jsonl")
            }
            try w.wav?.append(samples)
        }
    }

    // MARK: end

    /// Changes what session.json says.
    func update(_ change: @escaping (inout SessionInfo) -> Void) {
        perform { w in
            let url = w.dir.appendingPathComponent("session.json")
            var info = try JSONDecoder().decode(SessionInfo.self, from: Data(contentsOf: url))
            change(&info)
            try Self.encoder(pretty: true).encode(info).write(to: url, options: .atomic)
        }
    }

    /// Closes the files and turns the working files into the final layout.
    func finish(endedAt t: Double, world: String, then done: @escaping () -> Void) {
        perform { w in
            defer { done() }
            try w.appendNow(Event(t: t, type: "session_end", world: world), to: "events.jsonl")
            try w.wav?.close()
            for h in w.handles.values { try h.synchronize(); try h.close() }
            w.handles = [:]
            try Finalizer.run(w.dir)
        }
    }

    func sync() { queue.sync {} }
}

/// PCM WAV whose header is refreshed every few seconds, so a killed app loses at most those.
private final class WavFile {
    let index: Int
    private let handle: FileHandle
    private let rate: Int
    private var dataBytes = 0, patchedAt = 0

    init(url: URL, index: Int, rate: Int) throws {
        self.index = index
        self.rate = rate
        try Self.header(dataBytes: 0, rate: rate).write(to: url)
        handle = try FileHandle(forWritingTo: url)
        try handle.seekToEnd()
    }

    func append(_ s: [Int16]) throws {
        try s.withUnsafeBytes { try handle.write(contentsOf: Data($0)) }
        dataBytes += s.count * 2
        if dataBytes - patchedAt > rate * 2 * 3 { try patch() }
    }

    func close() throws { try patch(); try handle.close() }

    private func patch() throws {
        try handle.seek(toOffset: 0)
        try handle.write(contentsOf: Self.header(dataBytes: dataBytes, rate: rate))
        try handle.seekToEnd()
        patchedAt = dataBytes
    }

    private static func header(dataBytes: Int, rate: Int) -> Data {
        var d = Data()
        func u32(_ v: Int) { withUnsafeBytes(of: UInt32(v).littleEndian) { d.append(contentsOf: $0) } }
        func u16(_ v: Int) { withUnsafeBytes(of: UInt16(v).littleEndian) { d.append(contentsOf: $0) } }
        d.append(contentsOf: "RIFF".utf8); u32(36 + dataBytes); d.append(contentsOf: "WAVEfmt ".utf8)
        u32(16); u16(1); u16(1); u32(rate); u32(rate * 2); u16(2); u16(16)
        d.append(contentsOf: "data".utf8); u32(dataBytes)
        return d
    }
}
