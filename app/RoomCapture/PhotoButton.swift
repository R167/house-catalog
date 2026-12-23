import SwiftUI

/// Tap: a photo. Hold: a photo, and what is said until the button is let go. See HoldToTalk.
struct PhotoButton: View {
    @EnvironmentObject var engine: Engine
    @GestureState private var down = false          // goes back by itself, also when iOS takes the touch away and onEnded never comes
    @State private var pressed = false              // a tap can be over before `down` was ever seen to change
    @State private var noSound = false
    @AppStorage("toldNoMicrophoneForPhotos") private var told = false
    @Environment(\.openURL) private var openURL

    private var title: Text {
        guard engine.mode == .photo else { return Text("Take photo") }
        guard engine.stills > 0, let since = engine.talking else { return Text("Hold still") }
        return Text("Recording \(Text(since, style: .timer))")
    }
    private var line: String? {
        if engine.mode != .photo { return engine.microphoneOff ? nil : "Hold to say what it is" }
        return engine.talking == nil ? nil : engine.stills > 0 ? "Let go when you\u{2019}re done" : "Recording"
    }

    var body: some View {
        VStack(spacing: 6) {
            title.font(.system(size: 34, weight: .heavy)).monospacedDigit()
            if let line { Text(line).font(.system(size: 20, weight: .medium)) }
        }
        .lineLimit(1).minimumScaleFactor(0.5).padding(.horizontal, 12)
        .frame(maxWidth: .infinity).frame(height: 190)
        .background(engine.talking == nil ? .white : .red, in: .rect(cornerRadius: 28))
        .foregroundStyle(engine.talking == nil ? .black : .white)
        .opacity(engine.cameraOff ? 0.4 : down && engine.talking == nil ? 0.6 : 1)
        .contentShape(.rect(cornerRadius: 28))
        .gesture(DragGesture(minimumDistance: 0).updating($down) { _, down, _ in down = true }
            .onChanged { _ in if !pressed { pressed = true; engine.bigButton() } }
            .onEnded { _ in letGo() })
        .onChange(of: down) { if !down { letGo() } }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(title).accessibilityHint(engine.talking == nil ? "" : "Stops recording").accessibilityAddTraits(.isButton)
        .accessibilityAction { engine.bigButton(); engine.hold.release() }          // while it records, only the second does anything
        .accessibilityActions { if engine.mode == .idle, !engine.microphoneOff { Button("Take photo and record what you say") { engine.takePhoto(talk: true) } } }
        .disabled(engine.cameraOff)
        .sensoryFeedback(trigger: engine.talking == nil) { _, quiet in quiet ? .stop : .start }
        .onChange(of: engine.mode) { if engine.mode == .idle, engine.unheard > 0 { engine.unheard = 0; if !told { (noSound, told) = (true, true) } } }
        .alert("Microphone access is off", isPresented: $noSound) {
            Button("Open Settings") { openURL(URL(string: UIApplication.openSettingsURLString)!) }
            Button("OK", role: .cancel) {}
        } message: { Text("The photo was saved without sound. You can add a note in Captures.") }
    }

    private func letGo() { if pressed { pressed = false; engine.hold.release() } }
}
