import ARKit
import AVKit
import SwiftUI

struct CameraView: UIViewRepresentable {
    let engine: Engine
    let on: Bool
    func makeUIView(context: Context) -> ARSCNView {
        let v = ARSCNView()
        v.session = engine.session
        v.accessibilityIdentifier = "camera"          // for uitest/
        engine.view = v
        engine.dots.session = engine.session
        v.automaticallyUpdatesLighting = false
        v.preferredFramesPerSecond = CaptureSettings.Heat.screenPerSecond
        v.delegate = engine.dots
        return v
    }
    func updateUIView(_ v: ARSCNView, context: Context) { v.rendersContinuously = on; engine.dots.scale = Float(v.contentScaleFactor) }
}

struct CaptureView: View {
    @EnvironmentObject var engine: Engine
    #if DEBUG
    @State private var showList = ProcessInfo.processInfo.environment["SHOW"] == "list"     // see Staged
    @State private var showHelp = ProcessInfo.processInfo.environment["SHOW"] == "help"
    #else
    @State private var showList = false
    @State private var showHelp = false
    #endif
    @State private var hint = false                 // during a walk, instead of the info page
    @State private var noSound = false              // the alert before the first walk without the microphone
    @AppStorage("toldNoMicrophone") private var toldNoSound = false
    @AppStorage(LengthUnit.key) private var unit = LengthUnit.atFirst
    @Environment(\.openURL) private var openURL

    var body: some View {
        VStack(spacing: 0) {
            ZStack {
                // All of the photo and no more: ARSCNView fills its frame, so in one of another shape it would cut the sides off. At the bottom, clear of the
                // camera cutout. What is measured is the middle of the photo, so the crosshair is in the middle of the picture.
                CameraView(engine: engine, on: engine.cameraOn)
                    .overlay { Crosshair(good: engine.tracking.state == "normal") }
                    .aspectRatio(3 / 4, contentMode: .fit)
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottom).ignoresSafeArea(edges: .top)
                VStack {
                    if engine.mode == .idle {
                        Button { showHelp = true } label: { Image(systemName: "info.circle").font(.title2).frame(width: 48, height: 48).background(.black.opacity(0.5), in: .circle) }
                            .foregroundStyle(.white).frame(maxWidth: .infinity, alignment: .trailing).accessibilityLabel("Help")
                    }
                    Status()
                    if engine.mode == .walk { WalkRow(hint: $hint) }
                    Spacer()
                    SendLine(walking: engine.mode == .walk)
                    if let c = engine.closeUp { CloseUp(picture: c) } else {
                        if let d = engine.distance { Text(unit.text(d)).font(.headline.monospacedDigit()).padding(.horizontal, 10).padding(.vertical, 4).background(.black.opacity(0.5), in: .capsule) }
                        if !engine.said.isEmpty { Text(engine.said).font(.callout).lineLimit(2).padding(8).background(.black.opacity(0.5), in: .rect(cornerRadius: 8)) }
                    }
                }
                .padding(12)
                // Larger than this, the lines would cover the aiming mark and push the word off the Stop button.
                .dynamicTypeSize(...DynamicTypeSize.xLarge)
            }
            controls
        }
        .allowsHitTesting(engine.map == nil && !engine.resting)
        .accessibilityHidden(engine.map != nil || engine.resting)
        .overlay(alignment: .bottom) {
            if let map = engine.map {
                ZStack {
                    Color.black.opacity(0.35).ignoresSafeArea().onTapGesture {}         // the camera and its buttons are out of reach
                    ScanMapSheet(map: map, goOn: engine.keepGoing, finish: engine.finishNow).padding(.top, 76)
                }
            }
        }
        .background(.black)
        .statusBarHidden()
        // The volume and Camera Control buttons do the same as the big one, for a thumb that cannot see.
        .onCameraCaptureEvent(isEnabled: !showList && !showHelp) { $0.phase == .began ? engine.bigButton() : engine.hold.release() }
        .onChange(of: showList || showHelp, initial: true) { engine.pageOpen = $1 }
        #if DEBUG && targetEnvironment(simulator)
        .overlay { if ProcessInfo.processInfo.environment["CAMERA"] != nil { Text(engine.cameraLog).font(.system(size: 10)).background(.black).allowsHitTesting(false) } }
        #endif
        .onChange(of: engine.mode) { hint = false }
        .alert("Microphone access is off", isPresented: $noSound) {
            Button("Start walk") { engine.startWalk() }
            Button("Open Settings") { openURL(URL(string: UIApplication.openSettingsURLString)!) }
            Button("Cancel", role: .cancel) {}
        } message: { Text("Walks won\u{2019}t have audio or a transcript.") }
        .sheet(isPresented: $showList) { SessionsView() }
        .sheet(isPresented: $showHelp) { HelpView() }
    }

    /// During a walk Capture lies over the other buttons, which keep their place unseen: were this part lower then, the camera's picture would jump as one starts.
    private var controls: some View {
        let walking = engine.mode == .walk
        return VStack(spacing: 12) {
            PhotoButton()
            HStack(spacing: 12) {
                Button { if engine.microphoneOff, !toldNoSound { (noSound, toldNoSound) = (true, true) } else { engine.startWalk() } } label: { Label("Start walk", systemImage: "record.circle").lineLimit(1).minimumScaleFactor(0.5).frame(maxWidth: .infinity).frame(height: 60) }
                    .buttonStyle(.borderedProminent).tint(.red).disabled(engine.cameraOff)
                FolderButton { showList = true }
            }
            .font(.title3.bold())
            .disabled(engine.mode == .photo)
        }
        .opacity(walking ? 0 : 1).disabled(walking).allowsHitTesting(!walking).accessibilityHidden(walking)
        .overlay {
            if walking {
                Button { engine.bigButton() } label: {
                    Text("Capture").font(.system(size: 30, weight: .heavy)).lineLimit(1).minimumScaleFactor(0.5)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .background(.orange, in: .rect(cornerRadius: 28))
                        .foregroundStyle(.black)
                }
                .buttonStyle(Pressed())
                .disabled(engine.cameraOff).opacity(engine.cameraOff ? 0.4 : 1)
            }
        }
        .sensoryFeedback(.selection, trigger: engine.mode)
        .padding(12)
    }
}

/// During a walk neither page opens: the list waits, and info gives two lines over the running camera, beside the buttons so that they cover nothing.
private struct WalkRow: View {
    @EnvironmentObject var engine: Engine
    @Binding var hint: Bool
    private var text: String { engine.microphoneOff ? "Aim at an item and tap Capture." : "Tap Capture, then say what it is.\nMistake? Say \u{201C}ignore that one.\u{201D}" }

    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            if hint {
                Text(text).font(.subheadline).padding(.horizontal, 10).padding(.vertical, 4).frame(minHeight: 48)
                    .background(.black.opacity(0.6), in: .rect(cornerRadius: 8)).allowsHitTesting(false)
            }
            Spacer(minLength: 0)
            Button {} label: { icon("folder").opacity(0.4) }.disabled(true).accessibilityLabel("Captures")
            Button { hint.toggle() } label: { icon(hint ? "info.circle.fill" : "info.circle") }
                .accessibilityLabel(hint ? "Hide help" : "Help")
        }
        .foregroundStyle(.white)
        .task(id: hint) {
            guard hint else { return }
            AccessibilityNotification.Announcement(text).post()
            #if DEBUG && targetEnvironment(simulator)
            let time = Staged.on ? 60.0 : 7         // the test looks at it first, however slow the Mac is
            #else
            let time = 7.0
            #endif
            try? await Task.sleep(for: .seconds(time))
            if !Task.isCancelled { hint = false }
        }
    }

    private func icon(_ name: String) -> some View { Image(systemName: name).font(.title2).frame(width: 48, height: 48).background(.black.opacity(0.5), in: .circle) }
}

private struct Pressed: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View { configuration.label.opacity(configuration.isPressed ? 0.6 : 1) }
}

/// The way to the list. It shows how many are not sent, a ring while one is on its way, and yellow when somebody should look.
private struct FolderButton: View {
    @EnvironmentObject var sender: Sender
    let open: () -> Void

    private var progress: Double { switch sender.step { case .packing: 0.02; case .sending(let p): max(0.02, p); case .filing: 1 } }
    private var trouble: Bool { switch sender.hold { case .catalog?, .access?, .house?: true; default: sender.stopped } }

    var body: some View {
        Button(action: open) {
            ZStack {
                Image(systemName: "folder")
                if sender.going {
                    Circle().stroke(.white.opacity(0.2), lineWidth: 4).frame(width: 46)
                    Circle().trim(from: 0, to: progress).stroke(.orange, style: .init(lineWidth: 4, lineCap: .round)).rotationEffect(.degrees(-90)).frame(width: 46)
                }
            }
            .frame(width: 50, height: 60)
        }
        .buttonStyle(.bordered)
        .overlay(alignment: .topTrailing) {
            if sender.notSent + sender.lost > 0 {
                Text("\(sender.notSent + sender.lost)").font(.system(size: 14, weight: .bold)).monospacedDigit().foregroundStyle(.black)
                    .padding(.horizontal, 6).frame(minWidth: 24, minHeight: 24).background(trouble ? .yellow : .orange, in: .capsule)
                    .allowsHitTesting(false).accessibilityHidden(true)
            }
        }
        .accessibilityLabel("Captures\(sender.notSent + sender.lost > 0 ? ", \(sender.left)" : "")\(sender.going ? ", uploading" : "")")
    }
}

/// One line over the picture when the sending does not go on. Nothing to tap, so it cannot take a press meant for the big button.
private struct SendLine: View {
    @EnvironmentObject var sender: Sender

    let walking: Bool

    private var text: String? {
        switch sender.hold {
        case _ where walking && sender.hold != .walk: nil
        case .walk?: "Upload paused during the walk"
        case .catalog?: "Waiting for the catalog. \(sender.left)"
        case .wifi?: "Waiting for Wi-Fi. \(sender.left)"
        case .access?, .house?: "Upload stopped. \(sender.left)"
        default: sender.stopped && sender.notSent + sender.lost > 0 ? "Upload stopped. \(sender.left)" : nil
        }
    }

    var body: some View {
        if let text {
            Text(text).font(.subheadline).foregroundStyle(sender.hold == .walk || sender.hold == .wifi ? .white : .yellow)
                .padding(.horizontal, 10).padding(.vertical, 4).background(.black.opacity(0.5), in: .rect(cornerRadius: 8)).allowsHitTesting(false)
        }
    }
}

/// Between the crosshair and the big button: it hides neither, and takes no tap.
private struct CloseUp: View {
    let picture: CGImage
    var body: some View {
        Image(picture, scale: 1, label: Text("Close-up of the photo")).resizable().scaledToFit()
            .overlay(alignment: .bottom) { Text("Blurry? Take it again.").font(.subheadline.bold()).padding(.horizontal, 10).padding(.vertical, 4).background(.black.opacity(0.6), in: .capsule).padding(6) }
            .clipShape(.rect(cornerRadius: 12)).overlay { RoundedRectangle(cornerRadius: 12).stroke(.white, lineWidth: 2) }
            .allowsHitTesting(false)
    }
}

private struct Crosshair: View {
    let good: Bool
    var body: some View {
        ZStack {
            Circle().stroke(lineWidth: 2).frame(width: 44)
            Rectangle().frame(width: 2, height: 16)
            Rectangle().frame(width: 16, height: 2)
        }
        .foregroundStyle(good ? .white : .yellow).shadow(radius: 2).accessibilityHidden(true)
    }
}

private struct Status: View {
    @EnvironmentObject var engine: Engine
    @Environment(\.openURL) private var openURL

    var body: some View {
        VStack(spacing: 6) {
            if let start = engine.startedAt, engine.mode == .walk {
                HStack {
                    Image(systemName: engine.paused ? "pause.circle.fill" : "record.circle.fill").foregroundStyle(engine.paused ? .yellow : .red)
                    if engine.paused { Text("Paused") } else { Text("Recording \(Text(start, style: .timer))").monospacedDigit().layoutPriority(1) }
                    Spacer(minLength: 4)
                    Text("\(engine.marks) captured").font(.subheadline)
                    if engine.map == nil {
                        // Far from the big button, so that a thumb working by feel cannot end the walk.
                        Button { engine.stopWalk() } label: { Label("Stop", systemImage: "stop.fill").padding(.vertical, 6) }
                            .buttonStyle(.borderedProminent).tint(.red).fixedSize()
                    }
                }
                .lineLimit(1).minimumScaleFactor(0.7).frame(minHeight: 46)
                .font(.headline).padding(8).background(.black.opacity(0.5), in: .rect(cornerRadius: 8))
            }
            HintLine(text: engine.hint).id(engine.hint)
            if engine.cameraOff {
                HStack {
                    Text("Camera access is off")
                    Spacer()
                    Button("Open Settings") { openURL(URL(string: UIApplication.openSettingsURLString)!) }.buttonStyle(.bordered).tint(.white)
                }
                .font(.headline).padding(8).background(.red, in: .rect(cornerRadius: 8)).foregroundStyle(.white)
            }
            if let p = engine.problem { banner(p, .red) }
            if !engine.cameraOff, let t = trackingText { banner(t, .yellow) }
            if engine.storage != .ok { banner(engine.storage == .low ? "Storage almost full" : "Storage full", engine.storage == .low ? .yellow : .red) }
            if engine.microphoneOff { if engine.mode == .walk { banner("Microphone off. No audio is recorded.", .gray) } }
            else if engine.speech != "ready", engine.mode != .photo, !engine.cameraOff { banner(engine.speech == "starting" ? "Preparing the transcript. Audio is still recorded." : "No transcript (\(engine.speech)). Audio is still recorded.", .gray) }
            if engine.mode == .walk, engine.marks < 2 { banner(engine.microphoneOff ? "Aim, then tap Capture" : "Aim, tap Capture, then say what it is", .green) }
            if !engine.notice.isEmpty { banner(engine.notice, .green) }
        }
    }

    private func banner(_ text: String, _ color: Color) -> some View {
        Text(text).font(.headline).frame(maxWidth: .infinity).padding(8).background(color, in: .rect(cornerRadius: 8)).foregroundStyle(color == .yellow || color == .green ? .black : .white)
    }

    private var trackingText: String? {
        guard Engine.supported || engine.tracking.state != "unavailable", engine.tracking.state != "normal" else { return nil }
        return switch engine.tracking.reason {
        case "initializing": "Move iPhone slowly to start"
        case "relocalizing": "Position lost. Point at something you already walked past."
        case "excessive_motion": "Slow down"
        case "insufficient_features": "Not enough detail. Turn on a light or step back."
        default: "Position unavailable"
        }
    }
}
