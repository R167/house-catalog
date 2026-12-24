// On-device speech to text (iOS/macOS 26 SpeechAnalyzer). The only network use is the system fetching Apple's speech
// model once; audio never leaves the device. If anything here fails the audio file is still complete.
import AVFoundation
import Speech

final class Transcriber: @unchecked Sendable {
    private let transcriber: SpeechTranscriber
    private let analyzer: SpeechAnalyzer
    private let input: AsyncStream<AnalyzerInput>.Continuation
    private let stream: AsyncStream<AnalyzerInput>
    private let format: AVAudioFormat
    private let converter: AVAudioConverter?
    private var results: Task<Void, Error>?
    private var heardUntil: Double?         // where the caller's audio has got to
    private var givenUntil = 0.0            // where the analyzer's audio has got to

    /// `live`: also what it takes a phrase for before that is finished.
    static func module(_ locale: Locale, live: Bool = false) -> SpeechTranscriber {
        SpeechTranscriber(locale: locale, transcriptionOptions: [], reportingOptions: live ? [.volatileResults] : [],
                          attributeOptions: [.audioTimeRange, .transcriptionConfidence])
    }

    /// The phone's language if it is supported, else US English.
    static func bestLocale() async -> Locale? {
        guard SpeechTranscriber.isAvailable else { return nil }
        if let l = await SpeechTranscriber.supportedLocale(equivalentTo: .current) { return l }
        return await SpeechTranscriber.supportedLocale(equivalentTo: Locale(identifier: "en-US"))
    }

    /// Claims the speech model for this process and installs it if the device does not have it yet. Needed on every launch:
    /// an installed model still reports `.supported`, not `.installed`, until it has been claimed. Call long before recording.
    static func prepare(_ locale: Locale) async throws {
        if let request = try await AssetInventory.assetInstallationRequest(supporting: [module(locale)]) {
            try await request.downloadAndInstall()
        }
    }

    static func isReady(_ locale: Locale) async -> Bool {
        await AssetInventory.status(forModules: [module(locale)]) == .installed
    }

    static let pcm = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: Double(SessionWriter.audioRate),
                                   channels: 1, interleaved: true)!

    init(locale: Locale, live: Bool = false) async throws {
        transcriber = Self.module(locale, live: live)
        analyzer = SpeechAnalyzer(modules: [transcriber])
        (stream, input) = AsyncStream.makeStream()
        format = await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith: [transcriber], considering: Self.pcm) ?? Self.pcm
        converter = format == Self.pcm ? nil : AVAudioConverter(from: Self.pcm, to: format)
    }

    /// `emit` gets finished phrases with times on the same clock as the `t` given to `feed`. `guess`, if `live`, gets the one being said, again and again.
    func start(guess: (@Sendable (String) -> Void)? = nil, emit: @escaping @Sendable (Phrase) -> Void) async throws {
        let transcriber = transcriber
        results = Task {
            for try await r in transcriber.results {
                if let p = Self.phrase(r) { if r.isFinal { emit(p) } else { guess?(p.text) } }
            }
        }
        try await analyzer.start(inputSequence: stream)
    }

    func feed(_ samples: [Int16], t: Double) {
        guard !samples.isEmpty,
              let buf = AVAudioPCMBuffer(pcmFormat: Self.pcm, frameCapacity: AVAudioFrameCount(samples.count)) else { return }
        buf.frameLength = AVAudioFrameCount(samples.count)
        samples.withUnsafeBufferPointer { buf.int16ChannelData![0].update(from: $0.baseAddress!, count: samples.count) }
        guard let out = convert(buf) else { return }
        // Resampled buffers are a few samples longer or shorter than their share of time, and the analyzer refuses any
        // overlap. So only the start of a run carries a time, and the buffers after it simply follow on.
        var start: CMTime?
        if heardUntil == nil || abs(t - heardUntil!) > 0.15 {
            givenUntil = max(t, givenUntil + 0.001)
            start = CMTime(seconds: givenUntil, preferredTimescale: Int32(SessionWriter.audioRate))
        }
        heardUntil = t + Double(samples.count) / Double(SessionWriter.audioRate)
        givenUntil += Double(out.frameLength) / out.format.sampleRate
        input.yield(AnalyzerInput(buffer: out, bufferStartTime: start))
    }

    func finish() async throws {
        input.finish()
        try await analyzer.finalizeAndFinishThroughEndOfInput()
        try await results?.value
    }

    /// Finishes, but gives up on the last words rather than hold the session open for long.
    func finish(limit seconds: Double) async {
        let giveUp = Task {
            try await Task.sleep(for: .seconds(seconds))
            await analyzer.cancelAndFinishNow()
        }
        try? await finish()
        giveUp.cancel()
    }

    private func convert(_ buf: AVAudioPCMBuffer) -> AVAudioPCMBuffer? {
        guard let converter else { return buf }
        return buf.converted(by: converter)
    }

    private static func phrase(_ r: SpeechTranscriber.Result) -> Phrase? {
        let text = String(r.text.characters).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return nil }
        let words: [Word] = r.text.runs.compactMap { run in
            let w = String(r.text[run.range].characters).trimmingCharacters(in: .whitespacesAndNewlines)
            guard !w.isEmpty, let range = run.audioTimeRange else { return nil }
            return Word(t0: range.start.seconds, t1: range.end.seconds, w: w, conf: run.transcriptionConfidence)
        }
        return Phrase(t0: words.first?.t0 ?? r.range.start.seconds, t1: words.last?.t1 ?? r.range.end.seconds, text: text, words: words)
    }
}

/// Holds the first seconds of speech until the transcriber is up, then passes everything straight on.
final class SpeechFeed: @unchecked Sendable {
    private let lock = NSLock()
    private var waiting: [([Int16], Double)] = []
    private var target: Transcriber?

    func add(_ samples: [Int16], _ t: Double) {
        lock.withLock {
            if let target { target.feed(samples, t: t) } else if waiting.count < 600 { waiting.append((samples, t)) }
        }
    }

    func connect(_ t: Transcriber) {
        lock.withLock {
            for (s, at) in waiting { t.feed(s, t: at) }
            waiting = []
            target = t
        }
    }
}

extension AVAudioPCMBuffer {
    /// One-shot resample that keeps the converter's state between buffers.
    func converted(by converter: AVAudioConverter) -> AVAudioPCMBuffer? {
        let ratio = converter.outputFormat.sampleRate / converter.inputFormat.sampleRate
        guard let out = AVAudioPCMBuffer(pcmFormat: converter.outputFormat,
                                         frameCapacity: AVAudioFrameCount(Double(frameLength) * ratio) + 64) else { return nil }
        var given = false, error: NSError?
        converter.convert(to: out, error: &error) { _, status in
            status.pointee = given ? .noDataNow : .haveData
            defer { given = true }
            return given ? nil : self
        }
        return error == nil ? out : nil
    }
}
