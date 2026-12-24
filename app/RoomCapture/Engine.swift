// The AR session and the recording state. Main thread only; slow work goes to the session's writer queue.
import ARKit
import AVFoundation
import SwiftUI
import UIKit

/// The screen stays on while anything here needs it. One switch for both: a send that ends during a walk must not let the phone lock itself.
@MainActor enum Awake {
    private static var reasons: Set<String> = []
    static func keep(_ reason: String, _ on: Bool) {
        if on { reasons.insert(reason) } else { reasons.remove(reason) }
        again()
    }
    /// Also said again when the app comes back to the front.
    static func again() { UIApplication.shared.isIdleTimerDisabled = !reasons.isEmpty }
}

final class Engine: NSObject, ObservableObject, ARSessionDelegate, @unchecked Sendable {
    enum Mode: Equatable { case idle, photo, walk }

    @Published var mode = Mode.idle
    @Published var tracking = Tracking(state: "unavailable", reason: "initializing")
    @Published var storage = StorageLevel.ok
    @Published var distance: Float?
    @Published var marks = 0
    @Published var stills = 0
    @Published var startedAt: Date?
    @Published var said = ""
    @Published var notice = ""
    @Published var problem: String?                 // stays until the next start
    @Published var speech = "starting"              // "ready" or why not
    /// Shown first while iOS has not asked for the camera or the microphone yet: it says what they are for. Neither starts before.
    @Published private(set) var welcome = Engine.canAsk && (Engine.camera == .notDetermined || Engine.microphone == .undetermined)
    @Published private(set) var cameraOff = false   // refused: nothing can be recorded
    @Published private(set) var microphoneOff = false       // refused: walks are recorded without sound
    @Published private(set) var paused = false      // a call, or another app: ARKit gives no frames
    @Published private(set) var hint = ""
    @Published private(set) var map: ScanMap? { didSet { if oldValue != nil, map == nil { rest() } } }     // after Stop, while the walk still records
    @Published private(set) var closeUp: CGImage?   // of the photo just taken, for a moment
    @Published private(set) var resting = false     // the map has just closed: see `restSeconds`
    @Published var finishing: Set<String> = []      // sessions still being wrapped up
    /// Told before a walk begins, and once it is saved: nothing else may take the disk, the memory or the radio then.
    @MainActor var walking: ((Bool) -> Void)?

    /// A page covers the camera: info, files, or anything opened from them.
    @MainActor var pageOpen = false { didSet { settleCamera() } }
    @Published private(set) var cameraOn = false
    private var camera = CameraSwitch()
    #if DEBUG && targetEnvironment(simulator)
    @Published private(set) var cameraLog = "camera:"       // every start and stop, for uitest/
    #endif

    private(set) var session = ARSession()
    private var hasRun = false                      // since it was made
    let dots = ScanDots()
    weak var view: ARSCNView?                       // told directly: in the background SwiftUI updates nothing
    static let supported = ARWorldTrackingConfiguration.isSupported
        && ARWorldTrackingConfiguration.supportsSceneReconstruction(.meshWithClassification)
        && ARWorldTrackingConfiguration.supportsFrameSemantics(.sceneDepth)
    #if targetEnvironment(simulator)
    static let canAsk = true                        // so that the first launch can be tested
    #else
    static let canAsk = supported                   // a phone that cannot record needs no permission
    #endif
    /// What iOS says.
    private static var camera: AVAuthorizationStatus {
        #if DEBUG && targetEnvironment(simulator)
        if Staged.env["MAY"] != nil { return .authorized }
        if Staged.env["ASK"] != nil { return MainActor.assumeIsolated { Staged.asked } ? .authorized : .notDetermined }
        #endif
        return AVCaptureDevice.authorizationStatus(for: .video)
    }
    private static var microphone: AVAudioApplication.recordPermission {
        #if DEBUG && targetEnvironment(simulator)
        if Staged.env["MAY"] ?? Staged.env["ASK"] != nil { return .granted }
        #endif
        return AVAudioApplication.shared.recordPermission
    }
    static let root = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0].appendingPathComponent("sessions")

    /// Names one world frame. Every pose in it is comparable; poses in different worlds are not.
    private var world = "w-none"
    private var worldReason = ""
    private var worldSince = 0.0                    // uptime
    private var worldBefore = "w-none"
    private var relocalizeBy: Double?

    private var writer: SessionWriter?
    private var t0 = 0.0                            // uptime at t = 0
    private var audio: AudioRecorder?
    private var compass: Compass?                   // walks only
    private var stream: StreamRecorder?             // walks only
    private(set) var guide: ScanGuide?                   // walks only
    /// From Stop on. Its calls come on the main thread.
    private lazy var stopping = StopQuestion(later: { s, run in
            #if DEBUG && targetEnvironment(simulator)
            let s = s * Staged.patience
            #endif
            DispatchQueue.main.asyncAfter(deadline: .now() + s, execute: run)
        },
        show: { [weak self] m in self?.map = m; self?.hint = ""; self?.guide?.answered("none") },
        finish: { [weak self] in MainActor.assumeIsolated { self?.finishWalk() } })
    private lazy var check = PhotoCheck(later: { s, run in
            #if DEBUG && targetEnvironment(simulator)
            let s = s * Staged.patience
            #endif
            DispatchQueue.main.asyncAfter(deadline: .now() + s, execute: run)
        },
        show: { [weak self] in self?.closeUp = $0 })
    /// A single photo: when it is over, and the sound while its button is held.
    @MainActor private(set) lazy var hold = HoldToTalk(later: { s, run in DispatchQueue.main.asyncAfter(deadline: .now() + s, execute: run) },
        record: { [weak self] in MainActor.assumeIsolated { self?.startTalk() ?? false } },
        quiet: { [weak self] in
            guard let self else { return }
            audio?.stop()
            (audio, talking) = (nil, nil)
            if stills > 0 { result.notificationOccurred(.success) }     // saved while it was held; else the photo tells it itself
            #if DEBUG && targetEnvironment(simulator)
            cameraLog += " quiet"
            #endif
        },
        over: { [weak self] full in self?.photoOver(full) })
    @Published var talking: Date?                   // a photo's sound is being recorded since then
    @Published var unheard = 0                      // photos whose button was held without access to the microphone
    private var phrases = "", photoSaved = false
    private var free = Int64.max, windows: [ScanWindow] = [], windowsDue = 0.0
    private var locale: Locale?
    private var policy = ContextPolicy(), pins = PinPolicy(), nextPin = 1
    private var nextID = 1
    private var photoDeadline: Double?

    /// A still that was asked for. It knows its own session, so one pressed just before Stop is still saved.
    private struct Pending { var id: String; var kind: String; var frame: ARFrame?; var press: Press?; var check: Int?; var writer: SessionWriter; var t0: Double }
    private var pending: [Pending] = []
    private var capturing: UUID?
    private var dirty: Set<UUID> = []               // mesh chunks changed since the last save
    private var lastFrame: (t: Double, T: simd_float4x4)?
    private var speed: (linear: Float, angular: Float) = (0, 0)
    private var lastPath = 0.0, lastFlush = 0.0, lastStorage = 0.0, lastDistance = 0.0
    private let press = UIImpactFeedbackGenerator(style: .heavy), result = UINotificationFeedbackGenerator()

    // MARK: start up

    private var started = false
    private var plainFormat = false                 // set after a failure: the large format may not go with depth on every phone

    @MainActor func start() {
        guard !started else { return }
        started = true
        try? FileManager.default.createDirectory(at: Self.root, withIntermediateDirectories: true)
        checkStorage()
        UIDevice.current.isBatteryMonitoringEnabled = true          // a walk notes what it took
        dots.depth = { [weak self] in ScanDots.depth(of: self?.dots.session) }
        recoverUnfinished()
        try? FileManager.default.removeItem(at: SessionsView.exports)
        if !welcome { begin() }
    }

    /// Continue on the welcome screen: iOS asks for the camera, then for the microphone. Then the camera starts.
    @MainActor func askForPermissions() {
        guard welcome else { return }
        #if DEBUG && targetEnvironment(simulator)
        if Staged.env["ASK"] != nil { (Staged.asked, welcome) = (true, false); return begin() }
        #endif
        Task { @MainActor in
            _ = await AVCaptureDevice.requestAccess(for: .video)
            _ = await AudioRecorder.requestPermission()
            welcome = false
            begin()
        }
    }

    /// Everything that needs the camera or the microphone.
    @MainActor private func begin() {
        cameraOff = Self.canAsk && Self.camera != .authorized
        microphoneOff = Self.canAsk && Self.microphone != .granted
        Task { @MainActor in
            guard let l = await Transcriber.bestLocale() else { speech = "not supported on this iPhone"; return }
            do { try await Transcriber.prepare(l); locale = l; speech = "ready" } catch { speech = error.localizedDescription }
        }
        camera.ready = !cameraOff
        NotificationCenter.default.addObserver(forName: UIApplication.didEnterBackgroundNotification, object: nil, queue: .main) { [weak self] _ in self?.stopping.end(); self?.flush(); self?.camera.away = true; self?.settleCamera() }
        NotificationCenter.default.addObserver(forName: UIApplication.willResignActiveNotification, object: nil, queue: .main) { [weak self] _ in MainActor.assumeIsolated { self?.hold.release() } }
        NotificationCenter.default.addObserver(forName: UIApplication.willEnterForegroundNotification, object: nil, queue: .main) { [weak self] _ in self?.camera.away = false; self?.settleCamera() }
        guard Self.supported else { problem = "Room Capture requires an iPhone Pro with LiDAR."; settleCamera(); return }
        session.delegate = self
        NotificationCenter.default.addObserver(forName: UIApplication.didBecomeActiveNotification, object: nil, queue: .main) { _ in MainActor.assumeIsolated { Awake.again() } }
        settleCamera()
        #if DEBUG
        // A check from the Mac: take one photo without anyone touching the phone.
        if CommandLine.arguments.contains("--photo-test") { DispatchQueue.main.asyncAfter(deadline: .now() + 5) { self.takePhoto(); self.hold.release() } }
        #endif
    }

    /// The only place that starts or pauses the camera. Called whenever something CameraSwitch looks at has changed.
    private func settleCamera() {
        defer { if camera.mayForget { forgetSession() } }
        camera.pageOpen = MainActor.assumeIsolated { pageOpen }
        camera.recording = mode != .idle
        camera.stillsWaiting = capturing != nil || !pending.isEmpty
        guard let step = camera.settle() else { return }
        cameraOn = camera.isOn
        MainActor.assumeIsolated { Awake.keep("camera", cameraOn) }      // between photos too, not only during a walk
        #if DEBUG && targetEnvironment(simulator)
        cameraLog += step == .start ? " on" : " off"
        #endif
        guard Self.supported else { return }
        if step == .stop { session.pause() }
        // The phone has moved by the time the page closes, so the old frame of reference is not waited for: that could take long, and fail.
        else if world == "w-none" { run(reset: false); beginWorld("app_start") } else { newWorld("camera_paused") }
        (tracking, distance, speed) = (Tracking(state: "limited", reason: "initializing"), nil, (0, 0))
    }

    /// Lets go of the mesh, the frames and the maps. The next start is a new world anyway.
    private func forgetSession() {
        guard hasRun else { return }                // never ran, or already done
        hasRun = false
        session.delegate = nil
        session = ARSession()
        session.delegate = self
        (dirty, lastFrame) = ([], nil)
        view?.session = session
        dots.session = session
        view?.scene = SCNScene()
    }

    /// The latest frame, unless it is from before the current world began or its camera is no number.
    private var currentFrame: ARFrame? { session.currentFrame.flatMap { $0.timestamp >= worldSince && Self.usable($0) ? $0 : nil } }
    private static func usable(_ f: ARFrame) -> Bool { PinholeCamera(f.camera).isUsable }

    private func run(reset: Bool) {
        hasRun = true
        let c = ARWorldTrackingConfiguration()
        c.worldAlignment = .gravity
        c.planeDetection = [.horizontal, .vertical]
        c.sceneReconstruction = .meshWithClassification
        c.frameSemantics = .sceneDepth
        // A 4:3 format that also serves the large stills; depth is aligned to the same field of view.
        if !plainFormat, let f = ARWorldTrackingConfiguration.recommendedVideoFormatForHighResolutionFrameCapturing { c.videoFormat = f }
        session.run(c, options: reset ? [.resetTracking, .removeExistingAnchors, .resetSceneReconstruction] : [])
    }

    private func now() -> Double { CACurrentMediaTime() - t0 }

    // MARK: buttons

    /// The big button: a photo when idle, Capture while walking.
    @MainActor func bigButton() { map != nil ? () : mode == .idle ? takePhoto() : mode == .walk ? mark() : () }

    /// `hold.release()` has to follow. `talk`: with sound from the start, for who cannot hold the button.
    @MainActor func takePhoto(talk: Bool = false) {
        guard mode == .idle, camera.isOn else { return }
        check.close()
        #if DEBUG && targetEnvironment(simulator)
        if Staged.on { return stagedPhoto(talk) }
        #endif
        guard begin("photo") else { return }
        press.impactOccurred()
        mode = .photo
        hold.press(talk: talk)
        photoDeadline = CACurrentMediaTime() + CaptureSettings.Photo.holdStillSeconds       // give tracking a moment to settle, then take it anyway
        notice = "Hold still"
    }

    @MainActor func startWalk() {
        guard mode == .idle, camera.isOn else { return }
        walking?(true)
        #if DEBUG && targetEnvironment(simulator)
        if Staged.on { return showcase("walk") }
        #endif
        guard begin("walk") else { walking?(false); return }
        press.impactOccurred()
        mode = .walk
        Awake.keep("walk", true)
        startStream()
        startGuide()
        startCompass()
        startAudio()
    }

    func mark() {
        press.impactOccurred(intensity: 1)
        #if DEBUG && targetEnvironment(simulator)
        if Staged.on { marks += 1; return stagedCloseUp() }
        #endif
        guard let frame = currentFrame, writer != nil else { result.notificationOccurred(.error); return }
        marks += 1
        request("mark", frame)
    }

    /// Stops at once. With the map turned on in Settings it shows that first and records on.
    @MainActor func stopWalk() {
        guard mode == .walk, !stopping.open else { return }
        press.impactOccurred()
        check.close()
        stopping.stop(find: Setting.map.isOn ? guide?.map : nil)
    }

    /// The two buttons of the sheet.
    @MainActor func keepGoing() {
        guard map != nil else { return }
        guide?.answered("keep_going")
        map = nil
        stopping.keepGoing()
    }
    @MainActor func finishNow() {
        guard map != nil else { return }
        press.impactOccurred()
        guide?.answered("done")
        stopping.end()
    }

    private func rest() {
        resting = true
        var s = CaptureSettings.Feedback.restSeconds
        #if DEBUG && targetEnvironment(simulator)
        if Staged.env["REST"] != nil { s = 600 }
        #endif
        DispatchQueue.main.asyncAfter(deadline: .now() + s) { self.resting = false }
    }

    @MainActor private func finishWalk() {
        guard mode == .walk else { return }
        stopping.close()
        check.close()
        (map, hint, paused) = (nil, "", false)
        Awake.keep("walk", false)
        mode = .idle
        audio?.stop()
        #if DEBUG && targetEnvironment(simulator)
        if writer == nil { startedAt = nil; guide = nil; walking?(false) }       // nothing to save, so nobody else says that it is over
        #endif
        end()
    }

    // MARK: session life

    private func begin(_ kind: String) -> Bool {
        checkStorage()
        guard Self.supported, storage != .critical else { result.notificationOccurred(.error); return false }
        let date = Date(), f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd_HHmmss"
        var id = "\(f.string(from: date))-\(kind)", n = 2
        while FileManager.default.fileExists(atPath: Self.root.appendingPathComponent(id).path) { id = "\(f.string(from: date))-\(kind)-\(n)"; n += 1 }
        var info = SessionInfo(id: id, mode: kind, started_utc: ISO8601DateFormatter.stamp(date), device: Self.model,
                               os: UIDevice.current.systemVersion, lidar: true, locale: locale?.identifier)
        info.settings = .chosen()
        t0 = CACurrentMediaTime()
        info.clock.started_uptime = t0
        if let v = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String,
           let b = Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String { info.app = .init(version: v, build: b) }
        if kind == "walk" { info.feedback = .init(battery_start: Self.battery, plugged_in: Self.pluggedIn, heat_start: ProcessInfo.processInfo.thermalState.name, map: Setting.map.isOn) }
        info.video_format = session.configuration.map { "\(Int($0.videoFormat.imageResolution.width))x\(Int($0.videoFormat.imageResolution.height))@\($0.videoFormat.framesPerSecond)" }
        do {
            let w = try SessionWriter(root: Self.root, info: info)
            w.onError = { [weak self] m in DispatchQueue.main.async { self?.problem = "Not saved: \(m)" } }
            writer = w
        } catch { problem = "Couldn\u{2019}t start: \(error.localizedDescription)"; result.notificationOccurred(.error); return false }
        (marks, stills, nextID, said, problem, startedAt) = (0, 0, 1, "", nil, date)
        (policy, pins, nextPin) = (ContextPolicy(), PinPolicy(), 1)
        (lastPath, lastFlush, lastFrame) = (0, CACurrentMediaTime(), nil)
        dirty = Set(currentFrame?.anchors.compactMap { ($0 as? ARMeshAnchor)?.identifier } ?? [])
        log("world_begin", worldReason)
        log("tracking", [tracking.state, tracking.reason].compactMap { $0 }.joined(separator: " "))
        return true
    }

    /// Waits for pictures still on their way, saves the surroundings, then puts the files in their final layout.
    private func end() {
        defer { settleCamera() }                    // after the last flush, which needs the camera's frame
        guard let w = writer else { return }
        let id = w.dir.lastPathComponent, t = now(), world = world, talk = transcriber, film = stream
        compass?.stop()
        compass = nil
        flush()
        finishing.insert(id)
        if let guide {
            // The writer's queue, and so before session.json is finished: it only waits for the look that is being worked on.
            let end = (Self.battery, Self.pluggedIn, ProcessInfo.processInfo.thermalState.name), shows = Setting.map.isOn, told = DispatchSemaphore(value: 0)
            var log: FeedbackLog?
            guide.finish(t: CACurrentMediaTime()) { log = $0; told.signal() }
            w.update { info in
                let start = info.feedback
                guard told.wait(timeout: .now() + 1) == .success, var l = log else { return }
                (l.battery_start, l.heat_start, l.battery_end, l.heat_end) = (start?.battery_start, start?.heat_start, end.0, end.2)
                l.plugged_in = start?.plugged_in == true || end.1
                l.map = shows
                info.feedback = l
            }
        }
        writer = nil; transcriber = nil; audio = nil; stream = nil; guide = nil; startedAt = nil
        Task { @MainActor in
            if let film { await withCheckedContinuation { c in film.finish { c.resume() } } }
            await talk?.finish(limit: CaptureSettings.Sound.lastWordsSeconds)
            for _ in 0..<Int(CaptureSettings.Limits.lastPhotosSeconds * 10) where self.late[id, default: 0] > 0 { try? await Task.sleep(for: .milliseconds(100)) }
            w.finish(endedAt: t, world: world) { DispatchQueue.main.async { self.finishing.remove(id); if self.mode != .walk, !self.finishing.contains(where: { $0.contains("-walk") }) { self.walking?(false) } } }
        }
    }

    /// Sessions cut short by a kill or crash, including any left by an older run.
    private func recoverUnfinished() {
        let found = Self.sessions().filter(Finalizer.isPending)
        finishing.formUnion(found.map(\.lastPathComponent))
        DispatchQueue.global(qos: .utility).async {
            for dir in found {
                let error = Result { try Finalizer.run(dir) }
                DispatchQueue.main.async {
                    self.finishing.remove(dir.lastPathComponent)
                    if case .failure(let e) = error { self.problem = "Couldn\u{2019}t finish saving \(SessionsView.title(dir.lastPathComponent)): \(e.localizedDescription)" }
                }
            }
        }
    }

    static func sessions() -> [URL] { Finalizer.sessions(in: root) }

    private func log(_ type: String, _ detail: String? = nil, still: String? = nil, T: simd_float4x4? = nil, before: simd_float4x4? = nil, hit: Hit? = nil, utc: Bool = false, uptime: Double? = nil) {
        writer?.append(Event(t: uptime.map { $0 - t0 } ?? now(), type: type, world: world, detail: detail, still: still, T: T?.rows, T_before: before?.rows, hit: hit,
                             utc: utc ? ISO8601DateFormatter.stamp(Date()) : nil), to: "events.jsonl")
    }

    // MARK: video and depth

    private func startStream() {
        guard let w = writer else { return }
        let s = StreamRecorder(dir: w.dir, video: w.settings.video)
        s.onEvent = { type, detail, t, world in w.append(Event(t: t, type: type, world: world, detail: detail), to: "events.jsonl") }
        s.onError = { [weak self] m in DispatchQueue.main.async { self?.problem = "Photos and audio are saved, but some video and depth is missing: \(m)" } }
        stream = s
    }

    // MARK: dots and hints

    private var heat: ProcessInfo.ThermalState?     // as last logged in this walk

    func startGuide() {
        let g = ScanGuide(), dots = dots
        g.onDots = { dots.show($0) }
        (guide, windows, windowsDue, heat) = (g, [], 0, nil)
    }

    /// Reads what it needs of the frame and returns; the work is done elsewhere, and left out when it falls behind.
    private func guide(_ frame: ARFrame) {
        guard let guide else { return }
        let t = frame.timestamp, normal = tracking.state == "normal"
        let said = guide.hint(t: t, turning: speed.angular, light: (frame.lightEstimate?.ambientIntensity).map(Double.init), quiet: !normal || map != nil)?.rawValue ?? ""
        if said != hint { hint = said }
        let now = ProcessInfo.processInfo.thermalState
        if now != heat { heat = now; log("heat", now.name) }
        guard guide.wants(t: t, heat: now, free: free) else { return }
        if t >= windowsDue { windowsDue = t + 1; windows = frame.anchors.compactMap { ($0 as? ARPlaneAnchor).flatMap(ScanWindow.init) } }
        if let r = ScanReading(frame, turning: speed.angular, tracked: normal, windows: windows) { guide.take(r) }
    }

    private static var battery: Float? { let b = UIDevice.current.batteryLevel; return b < 0 ? nil : b }
    private static var pluggedIn: Bool { [.charging, .full].contains(UIDevice.current.batteryState) }

    // MARK: compass

    private func startCompass() {
        guard let w = writer else { return }
        compass = Compass(start: t0, onReading: { w.append($0, to: "heading.jsonl") }, onEnd: { [weak self] in self?.log("compass_failed", $0) })
    }

    // MARK: audio and speech

    private var transcriber: Transcriber?

    /// The words appear as they are recognised, not only once a phrase is finished.
    @MainActor private func startTalk() -> Bool {
        phrases = ""
        if microphoneOff { unheard += 1 }
        #if DEBUG && targetEnvironment(simulator)
        if Staged.on { if !microphoneOff { talking = Date(); cameraLog += " sound" }; return !microphoneOff }
        #endif
        startAudio()
        return audio != nil
    }

    private func startAudio() {
        guard let w = writer else { return }
        let single = mode == .photo
        guard !microphoneOff else { log("audio_failed", "no access to the microphone"); return }
        let a = AudioRecorder(), start = t0
        let feed = SpeechFeed()
        a.onSamples = { [weak self, weak a] samples, uptime, fresh in
            // Only now does the screen say that it records, so that nobody speaks too early.
            if single, fresh { DispatchQueue.main.async { MainActor.assumeIsolated { if let self, let a, self.audio === a, self.talking == nil { self.talking = Date(); self.press.impactOccurred(intensity: 1) } } } }
            w.audio(samples, t: uptime - start, newSegment: fresh)
            feed.add(samples, uptime - start)
        }
        a.onEvent = { [weak self] type, detail in
            self?.log(type, detail)
            if type != "audio_resumed" { MainActor.assumeIsolated { self?.hold.release() } }     // a call ends the sound of a photo; a walk goes on after it
        }
        do { try a.start(); audio = a } catch {
            problem = "Audio isn\u{2019}t being recorded: \(error.localizedDescription)"
            log("audio_failed", error.localizedDescription)
            return
        }
        guard let locale else { log("transcript_unavailable", speech); return }
        let id = w.dir.lastPathComponent
        late[id, default: 0] += 1                   // the button may be let go before the recognition is up
        let show: @Sendable (String) -> Void = { text in DispatchQueue.main.async { if self.writer === w { self.said = single ? HoldToTalk.end(of: self.phrases + text) : text } } }
        Task { @MainActor in
            do {
                let t = try await Transcriber(locale: locale, live: single)
                try await t.start(guess: single ? show : nil) { p in
                    w.append(p, to: "transcript.jsonl")
                    show(p.text)
                    if single { DispatchQueue.main.async { self.phrases += p.text + " " } }
                }
                feed.connect(t)
                if self.writer === w { self.transcriber = t } else { await t.finish(limit: CaptureSettings.Sound.lastWordsSeconds) }
            } catch { self.log("transcript_unavailable", error.localizedDescription); self.speech = error.localizedDescription }
            self.late[id, default: 1] -= 1
        }
    }

    // MARK: stills

    private var late: [String: Int] = [:]           // stills and words that the writer still has to get, per session

    private func request(_ kind: String, _ frame: ARFrame) {
        guard let w = writer else { return }
        let id = String(format: "%04d", nextID)
        nextID += 1
        var p = Pending(id: id, kind: kind, frame: pending.count < CaptureSettings.Photo.mostFramesHeld ? frame : nil, writer: w, t0: t0)
        if kind != "context" {
            p.check = Setting.closeUp.isOn ? check.pressed() : nil
            // On disk before the photo is: even a kill in the next instant keeps where and when the button was pressed.
            let hits = (session.centerHits(frame) + depthHit(frame)).filter(\.isUsable)
            let hit = hits.first { $0.source == "depth" } ?? hits.first
            p.press = Press(t: frame.timestamp - t0, T: frame.camera.transform.rows, hit: hit)
            log("press", still: id, T: frame.camera.transform, hit: hit)
        }
        policy.saved(t: frame.timestamp, T: frame.camera.transform)
        pins.marked(t: frame.timestamp, T: frame.camera.transform)      // a photo is one
        pending.append(p)
        late[w.dir.lastPathComponent, default: 0] += 1
        pump()
    }

    /// ARKit takes one large photo at a time and refuses a second, so they queue here.
    private func pump() {
        guard capturing == nil, !pending.isEmpty else { return }
        let p = pending.removeFirst(), ticket = UUID()
        capturing = ticket
        let done: (ARFrame?, String?) -> Void = { [weak self] frame, error in
            guard let self, self.capturing == ticket else { return }
            self.capturing = nil
            if let error { self.log("highres_failed", error, still: p.id) }
            else if let frame, !Self.usable(frame) { self.log("highres_failed", "its camera is no number", still: p.id) }
            self.save(p, frame)
            self.late[p.writer.dir.lastPathComponent, default: 1] -= 1
            self.pump()
            self.settleCamera()
        }
        session.captureHighResolutionFrame { frame, error in
            DispatchQueue.main.async { done(frame, error?.localizedDescription) }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + CaptureSettings.Photo.largePhotoSeconds) { done(nil, "no answer in \(Int(CaptureSettings.Photo.largePhotoSeconds)) s") }
    }

    private func depthHit(_ frame: ARFrame) -> [Hit] {
        guard let d = frame.sceneDepth, let s = Self.grid(d, PinholeCamera(frame.camera)).surface else { return [] }
        return [Hit(source: "depth", position: s.position.list, distance: s.distance, normal: s.normal.list)]
    }

    private static func grid(_ d: ARDepthData, _ cam: PinholeCamera) -> (values: Data, confidence: Data?, camera: PinholeCamera, surface: DepthGrid.Surface?) {
        let values = d.depthMap.packed(bytesPerPixel: 4), conf = d.confidenceMap?.packed(bytesPerPixel: 1)
        let c = cam.resampled(width: CVPixelBufferGetWidth(d.depthMap), height: CVPixelBufferGetHeight(d.depthMap))
        let g = DepthGrid(values: values.withUnsafeBytes { Array($0.bindMemory(to: Float.self)) }, confidence: conf.map { [UInt8]($0) } ?? [], camera: c)
        return (values, conf, c, g.surface(at: c.center))
    }

    /// `large` is the high-resolution frame; without it the video frame from the moment of the press is used.
    private func save(_ p: Pending, _ large: ARFrame?) {
        // ARKit may give the large photo with a camera that is no number. The video frame then counts, as when there is no large one.
        let large = large.flatMap { Self.usable($0) ? $0 : nil }
        guard let photo = large ?? [p.frame, session.currentFrame].compactMap({ $0 }).first(where: Self.usable) else { saved(p.kind, ok: false); return }
        let w = p.writer, most = w.settings.photo.longest_px, t0 = p.t0, world = photo.timestamp >= worldSince ? world : worldBefore
        // The large frame may come without depth. Then the nearest video frame lends its own, with its own pose.
        let near = [session.currentFrame, p.frame].compactMap { $0 }.filter { $0.sceneDepth != nil && Self.usable($0) }
            .min { abs($0.timestamp - photo.timestamp) < abs($1.timestamp - photo.timestamp) }
        let source = photo.sceneDepth != nil ? photo : near
        let size = Photo.size(CVPixelBufferGetWidth(photo.capturedImage), CVPixelBufferGetHeight(photo.capturedImage), most: most)     // of the file, and of every pixel in the row
        let cam = PinholeCamera(photo.camera).resampled(width: size.width, height: size.height), id = p.id, kind = p.kind
        let track = Tracking(photo.camera.trackingState)
        var hits = session.centerHits(photo), depth: DepthRef?, blobs: (Data, Data?)?
        if let source, let d = source.sceneDepth {
            let g = Self.grid(d, PinholeCamera(source.camera))
            blobs = (g.values, g.confidence)
            depth = DepthRef(file: "stills/\(id).depth", confidence: g.confidence == nil ? nil : "stills/\(id).conf", shape: [g.camera.height, g.camera.width],
                             same_frame: source === photo, t: source.timestamp - t0, K: g.camera.K.rows, T: g.camera.T.rows)
            if let s = g.surface {
                hits.insert(Hit(source: "depth", position: s.position.list, distance: simd_distance(s.position, cam.origin), normal: s.normal.list), at: 0)
            }
        }
        // Ask ARKit to project a point off to one side: the reader compares it with its own maths and so proves the axes.
        let probe = cam.unproject([Float(cam.width) * 0.8, Float(cam.height) * 0.3], depth: 2)
        let theirs = photo.camera.projectPoint(probe, orientation: .landscapeRight, viewportSize: CGSize(width: cam.width, height: cam.height))
        let row = Still(id: id, kind: kind, trigger: kind == "context" ? "automatic" : "press", t: photo.timestamp - t0, world: world, tracking: track,
                        placement_trusted: track.state == "normal", mapping: photo.worldMappingStatus.name,
                        photo: PhotoRef(file: "stills/\(id).heic", width: cam.width, height: cam.height, source: large == nil ? "video" : "highres",
                                        t: photo.timestamp - t0, K: cam.K.rows, T: cam.T.rows, exposure_s: photo.camera.exposureDuration),
                        depth: depth, up_camera: cam.upInCamera.list, upright_cw_deg: cam.uprightClockwiseDegrees, hit: nil, hits: hits, press: p.press,
                        speed_mps: speed.linear, turn_rps: speed.angular, blur_px: blur(photo.camera, most),
                        check: ConventionCheck(world: probe.list, arkit_px: [Float(theirs.x), Float(theirs.y)], own_px: cam.project(probe)?.list ?? []))
        // ARKit moves this anchor when it corrects its map, which tells us afterwards where the camera really was.
        session.add(anchor: ARAnchor(name: "still-\(id)-\(w.dir.lastPathComponent)", transform: cam.T))

        let pixels = photo.capturedImage, check = p.check, meshes = (session.currentFrame ?? photo).anchors.compactMap { $0 as? ARMeshAnchor }
        w.perform { [weak self] w in
            var row = row
            do {
                if let m = meshHit(meshes, origin: cam.origin, direction: cam.ray(cam.center)) { row.hits.append(m) }
                row.dropNonNumbers()
                // Best position: depth, then mesh, then ARKit's planes. Best name: whichever close-by hit has one.
                // Work on copies: `row` is shared with closures, and Swift stops the app if it is read while being changed.
                let all = row.hits
                var best = ["depth", "mesh", "plane", "estimated_plane"].lazy.compactMap { s in all.first { $0.source == s } }.first
                if let at = best?.distance { best?.surface = all.first { $0.surface != nil && abs($0.distance - at) < 0.15 }?.surface }
                row.hit = best
                guard let picture = autoreleasepool(invoking: { Photo.file("stills/\(id)", of: pixels, most: most) }) else { throw CocoaError(.fileWriteUnknown) }
                row.photo.file = picture.name           // .jpg if it could not be made as HEIC
                try w.writeNow(picture.data, to: picture.name)
                if let d = row.depth, let blobs {
                    try w.writeNow(blobs.0, to: d.file)
                    if let c = blobs.1, let name = d.confidence { try w.writeNow(c, to: name) }
                }
                try w.writeNow(json: row, to: "stills/\(id).json")
                try w.appendNow(Event(t: row.t, type: "still", world: world, detail: kind, still: id), to: "events.jsonl")
                DispatchQueue.main.async { self?.saved(kind, ok: true) }
                // Last, when all of the photo is on disk. It takes some milliseconds, and without one nothing is shown.
                if let check, let c = autoreleasepool(invoking: { Photo.closeUp(of: pixels, most: most) }) { DispatchQueue.main.async { self?.check.taken(check, c) } }
            } catch {
                DispatchQueue.main.async { self?.saved(kind, ok: false) }
                throw error
            }
        }
    }

    private func saved(_ kind: String, ok: Bool) {
        if ok { stills += 1 } else { problem = problem ?? "A photo wasn\u{2019}t saved" }
        // While a photo's button is held, one tap means that the sound is on; that the photo is saved is told at the end.
        if (kind != "context" && !(kind == "photo" && MainActor.assumeIsolated { hold.sounding })) || !ok { result.notificationOccurred(ok ? .success : .error) }
        if mode == .photo, kind == "photo" {
            photoSaved = ok
            // One more second lets the mesh take in what the photo shows.
            DispatchQueue.main.asyncAfter(deadline: .now() + 1) {
                MainActor.assumeIsolated {
                    if self.hold.sounding { self.flush() }      // before the phone is somewhere else
                    self.hold.photoTaken()
                }
            }
        }
    }

    /// The photo is saved, and its button was let go.
    private func photoOver(_ full: Bool) {
        guard mode == .photo else { return }
        mode = .idle
        let text = !photoSaved ? "" : full ? "Saved. Recording stops after a minute." : "Saved"
        notice = text
        DispatchQueue.main.asyncAfter(deadline: .now() + (full ? 5 : 2)) { if self.mode == .idle, self.notice == text { (self.notice, self.said) = ("", "") } }
        end()
    }

    #if DEBUG && targetEnvironment(simulator)
    @MainActor private func stagedPhoto(_ talk: Bool) {
        (mode, stills, photoSaved) = (.photo, 1, true)
        cameraLog += " photo"
        hold.press(talk: talk)
        hold.photoTaken()
        stagedCloseUp()
    }
    /// As after a photo of an invented label.
    private func stagedCloseUp() {
        guard Setting.closeUp.isOn, let c = Photo.closeUp(of: Staged.label(), most: PhotoSize.chosen().longestPixels) else { return }
        check.taken(check.pressed(), c)
    }
    #endif

    // MARK: surroundings

    /// Saves what changed in the mesh, all planes, and the corrected still poses of the current world.
    private func flush() {
        lastFlush = CACurrentMediaTime()
        // Not a frame from before a reset: it still shows the old world's surfaces.
        guard let w = writer, let frame = currentFrame else { return }
        let eye = frame.camera.transform.columns.3.xyz, world = world, single = mode == .photo || w.dir.lastPathComponent.contains("-photo")
        let chunks = frame.anchors.compactMap { $0 as? ARMeshAnchor }.filter {
            // One photo needs the room it was taken in, not everything seen since the app was opened.
            dirty.contains($0.identifier) && $0.transform.isFinite && (!single || simd_distance($0.transform.columns.3.xyz, eye) < CaptureSettings.Mesh.photoReachMeters)
        }
        dirty = []
        let planes = frame.anchors.compactMap { $0.transform.isFinite ? ($0 as? ARPlaneAnchor)?.row(world: world) : nil }
        let suffix = "-" + w.dir.lastPathComponent
        let stills = frame.anchors.compactMap { a -> AnchorRow? in
            guard a.transform.isFinite, let n = a.name, n.hasSuffix(suffix), n.hasPrefix("still-") || n.hasPrefix("pin-") else { return nil }
            return AnchorRow(still: String(n.split(separator: "-")[1]), T: a.transform.rows)
        }
        w.perform { w in
            for c in chunks { try autoreleasepool { try w.writeNow(c.chunk().data, to: "work/mesh-\(world)/\(c.identifier).chunk") } }
            try w.writeNow(json: planes, to: "work/planes-\(world).json")
            try w.writeNow(json: stills, to: "work/anchors-\(world).json")
        }
    }

    // MARK: the world frame

    private func beginWorld(_ reason: String) {
        worldBefore = world
        worldSince = CACurrentMediaTime()
        world = "w-" + UUID().uuidString.prefix(8).lowercased()
        worldReason = reason
        relocalizeBy = nil
        lastFrame = nil
        policy.newWorld(); pins.newWorld(); guide?.newWorld()
        log("world_begin", reason)
    }

    private func newWorld(_ reason: String) {
        flush()                                     // the old world's last state, before ARKit forgets it
        run(reset: true)
        dirty = []
        beginWorld(reason)
    }

    func sessionWasInterrupted(_ session: ARSession) {
        log("interrupted", utc: true)
        if mode == .walk { (paused, hint) = (true, "") }
        MainActor.assumeIsolated { hold.release() }
        if mode == .photo, photoDeadline != nil, let frame = currentFrame { takeNow(frame) }     // afterwards the phone may show something else
        flush()
        stream?.cut()
    }

    /// Only a walk is worth finding the old place again for; otherwise start fresh at once.
    func sessionShouldAttemptRelocalization(_ session: ARSession) -> Bool { mode == .walk }

    func sessionInterruptionEnded(_ session: ARSession) {
        log("interruption_ended", utc: true)
        paused = false
        if mode == .walk {
            relocalizeBy = CACurrentMediaTime() + CaptureSettings.Path.findAgainSeconds
            audio?.resume("interruption")
        } else if camera.isOn { newWorld("interruption") }      // else it stays paused until the page is closed
    }

    func session(_ session: ARSession, cameraDidChangeTrackingState camera: ARCamera) {
        let before = tracking
        tracking = Tracking(camera.trackingState)
        log("tracking", [tracking.state, tracking.reason].compactMap { $0 }.joined(separator: " "), T: camera.transform)
        if before.reason == "relocalizing", tracking.state == "normal" {
            relocalizeBy = nil
            log("relocalized", "back in the same world")
        }
    }

    func session(_ session: ARSession, didFailWithError error: Error) {
        log("session_failed", error.localizedDescription)
        if (error as? ARError)?.code == .cameraUnauthorized { cameraOff = true; return }
        problem = error.localizedDescription
        if let c = (error as? ARError)?.code, [.unsupportedConfiguration, .invalidConfiguration, .sensorFailed].contains(c) { plainFormat = true }
        DispatchQueue.main.asyncAfter(deadline: .now() + 1) { if self.camera.isOn { self.newWorld("session_failed") } }
    }

    // MARK: every frame

    func session(_ session: ARSession, didUpdate frame: ARFrame) {
        guard camera.isOn, frame.timestamp >= worldSince, Self.usable(frame) else { return }      // not a late one, from before a pause or reset
        let t = frame.timestamp, T = frame.camera.transform, normal = tracking.state == "normal"
        if let last = lastFrame, t > last.t {
            let dt = Float(t - last.t)
            speed = (0.7 * speed.linear + 0.3 * Geometry.distance(T, last.T) / dt, 0.7 * speed.angular + 0.3 * Geometry.angle(T, last.T) / dt)
            if PoseJump.isJump(last.T, T, dt: t - last.t, tracking: tracking) { log("pose_jump", "the map was corrected", T: T, before: last.T, uptime: t) }      // the frame's time, as in the path: it may come late
        }
        lastFrame = (t, T)
        if let by = relocalizeBy, t > by, tracking.reason == "relocalizing" { newWorld("relocalization_failed"); return }
        if t - lastDistance > 0.2 {
            lastDistance = t
            distance = frame.sceneDepth.flatMap { Self.grid($0, PinholeCamera(frame.camera)).surface?.distance }
        }
        if t - lastStorage > CaptureSettings.Limits.checkEverySeconds { lastStorage = t; checkStorage() }
        guard let w = writer else { return }

        if t - lastPath >= 1 / CaptureSettings.Path.placesPerSecond {
            lastPath = t
            w.append(PathRow(t: t - t0, world: world, T: T.rows, tracking: tracking.reason ?? tracking.state), to: "poses.jsonl")
        }
        if mode == .photo, let by = photoDeadline, (normal && speed.angular < CaptureSettings.Photo.stillRadiansPerSecond) || t > by {
            takeNow(frame)
        }
        if mode == .walk {
            if storage == .critical { problem = "Storage full. The walk was stopped and saved."; MainActor.assumeIsolated { finishWalk() }; return }
            stream?.take(.init(t: t - t0, world: world, T: T, K: frame.camera.intrinsics, tracking: tracking.reason ?? tracking.state, exposure: frame.camera.exposureDuration,
                               image: frame.capturedImage, depth: frame.sceneDepth?.depthMap, confidence: frame.sceneDepth?.confidenceMap))
            if capturing == nil, pending.isEmpty, policy.wants(t: t, T: T, blur: stream?.hasVideo == true ? blur(frame.camera, w.settings.photo.longest_px) : nil, angularSpeed: speed.angular, trackingNormal: normal) {
                request("context", frame)
            }
            if pins.wants(t: t, T: T, trackingNormal: normal) { pin(T, t) }
            if t - lastFlush > CaptureSettings.Mesh.saveEverySeconds { flush() }
            guide(frame)
        }
    }

    private func takeNow(_ frame: ARFrame) {
        (photoDeadline, notice) = (nil, "")
        request("photo", frame)
    }

    /// In pixels of the large photo as it is saved, if it is taken now.
    private func blur(_ c: ARCamera, _ longest: Int) -> Float {
        ContextPolicy.blur(turning: speed.angular, moving: speed.linear, distance: distance, focal: c.intrinsics[0][0] * Float(longest) / Float(c.imageResolution.width), exposure: c.exposureDuration)
    }

    /// ARKit moves the anchor when it corrects its map; what is recorded between photos is put right by these.
    private func pin(_ T: simd_float4x4, _ t: Double) {
        guard let w = writer else { return }
        let id = String(format: "p%04d", nextPin)
        nextPin += 1
        pins.marked(t: t, T: T)
        w.append(Event(t: t - t0, type: "pin", world: world, detail: id, T: T.rows), to: "events.jsonl")
        session.add(anchor: ARAnchor(name: "pin-\(id)-\(w.dir.lastPathComponent)", transform: T))
    }

    func session(_ session: ARSession, didAdd anchors: [ARAnchor]) { changed(anchors) }
    func session(_ session: ARSession, didUpdate anchors: [ARAnchor]) { changed(anchors) }
    private func changed(_ anchors: [ARAnchor]) { for case let m as ARMeshAnchor in anchors { dirty.insert(m.identifier) } }

    func session(_ session: ARSession, didRemove anchors: [ARAnchor]) {
        let gone = anchors.compactMap { ($0 as? ARMeshAnchor)?.identifier }, world = world
        guard !gone.isEmpty else { return }
        dirty.subtract(gone)
        writer?.perform { w in for g in gone { w.removeNow("work/mesh-\(world)/\(g).chunk") } }
    }

    private func checkStorage() {
        let v = try? Self.root.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey])
        if let free = v?.volumeAvailableCapacityForImportantUsage { (storage, self.free) = (StorageLevel(freeBytes: free), free) }
    }

    private static let model: String = {
        var u = utsname(); uname(&u)
        return withUnsafeBytes(of: &u.machine) { String(decoding: $0.prefix { $0 != 0 }, as: UTF8.self) }
    }()
}
