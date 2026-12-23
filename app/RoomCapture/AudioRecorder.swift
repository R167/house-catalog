// Microphone to mono samples, each batch stamped with the device clock that ARKit's frames also use.
import AVFoundation

final class AudioRecorder: @unchecked Sendable {
    /// samples, uptime of the first one, whether it starts a new contiguous run. Called on an audio thread.
    var onSamples: (([Int16], Double, Bool) -> Void)?
    var onEvent: ((String, String) -> Void)?

    private var engine = AVAudioEngine()
    private var observers: [NSObjectProtocol] = []
    private var running = false
    private let lock = NSLock()
    private var expected: Double?

    static func requestPermission() async -> Bool { await AVAudioApplication.requestRecordPermission() }

    func start() throws {
        let session = AVAudioSession.sharedInstance()
        try session.setCategory(.record, mode: .default)
        // Without this iOS mutes every haptic while the microphone is on, and the big button would go dead under the thumb.
        try session.setAllowHapticsAndSystemSoundsDuringRecording(true)
        try session.setActive(true)
        running = true
        if observers.isEmpty { observe() }
        try startEngine()
    }

    func stop() {
        running = false
        observers.forEach(NotificationCenter.default.removeObserver)
        observers = []
        engine.inputNode.removeTap(onBus: 0)
        engine.stop()
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }

    private func startEngine() throws {
        engine = AVAudioEngine()
        let node = engine.inputNode, format = node.outputFormat(forBus: 0)
        guard format.sampleRate > 0, format.channelCount > 0, let converter = AVAudioConverter(from: format, to: Transcriber.pcm) else {
            throw NSError(domain: "audio", code: 1, userInfo: [NSLocalizedDescriptionKey: "No microphone available."])
        }
        node.installTap(onBus: 0, bufferSize: 4096, format: format) { [weak self] buffer, when in
            self?.take(buffer, at: AVAudioTime.seconds(forHostTime: when.hostTime), converter)
        }
        engine.prepare()
        try engine.start()
        lock.withLock { expected = nil }
    }

    private func take(_ buffer: AVAudioPCMBuffer, at t: Double, _ converter: AVAudioConverter) {
        guard let out = buffer.converted(by: converter), out.frameLength > 0 else { return }
        let samples = Array(UnsafeBufferPointer(start: out.int16ChannelData![0], count: Int(out.frameLength)))
        let fresh = lock.withLock {
            let gap = expected.map { abs(t - $0) > CaptureSettings.Sound.gapSeconds } ?? true
            expected = t + Double(buffer.frameLength) / buffer.format.sampleRate
            return gap
        }
        onSamples?(samples, t, fresh)
    }

    /// A phone call, another app or a new headset stops the engine; pick up again as soon as it is allowed.
    private func observe() {
        let center = NotificationCenter.default
        observers.append(center.addObserver(forName: AVAudioSession.interruptionNotification, object: nil, queue: .main) { [weak self] n in
            guard let raw = n.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt else { return }
            if AVAudioSession.InterruptionType(rawValue: raw) == .began { self?.onEvent?("audio_interrupted", "") } else { self?.resume("interruption") }
        })
        observers.append(center.addObserver(forName: .AVAudioEngineConfigurationChange, object: nil, queue: .main) { [weak self] n in
            guard let self, (n.object as? AVAudioEngine) === self.engine else { return }
            self.resume("configuration")
        })
    }

    func resume(_ why: String) {
        guard running else { return }
        engine.inputNode.removeTap(onBus: 0)
        engine.stop()
        do {
            try AVAudioSession.sharedInstance().setActive(true)
            try startEngine()
            onEvent?("audio_resumed", why)
        } catch { onEvent?("audio_failed", error.localizedDescription) }
    }
}
