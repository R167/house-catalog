import SwiftUI

@main
struct RoomCaptureApp: App {
    @StateObject private var engine = Engine()
    @StateObject private var sender = Sender()

    var body: some Scene {
        WindowGroup {
            Group { if engine.welcome { WelcomeView { engine.askForPermissions() } } else { CaptureView() } }
                .environmentObject(engine).environmentObject(sender).preferredColorScheme(.dark)
                .onAppear {
                    let sender = sender
                    engine.walking = { [weak sender] in sender?.walk($0) }
                    engine.start()
                    #if DEBUG && targetEnvironment(simulator)
                    engine.showcase(ProcessInfo.processInfo.environment["SHOW"] ?? "")
                    #endif
                }
                .onChange(of: engine.finishing) { sender.refresh() }
                .onChange(of: engine.mode) { sender.refresh() }
        }
    }
}

#if DEBUG && targetEnvironment(simulator)
extension Engine {
    /// The simulator has no LiDAR: this only lets the screens be looked at.
    @MainActor func showcase(_ what: String) {
        problem = nil; tracking = Tracking(state: "normal"); distance = 2.31; speech = "ready"
        if what == "walk" { mode = .walk; startedAt = Date().addingTimeInterval(-83); marks = 4; stills = 19; said = microphoneOff ? "" : "So this here is the bed in the back bedroom." }
        // WALK=20,10: a walk that begins after 20 s and takes 10, to see what a send does meanwhile.
        let walk = (ProcessInfo.processInfo.environment["WALK"] ?? "").split(separator: ",").compactMap { Double($0) }
        if walk.count == 2 {
            DispatchQueue.main.asyncAfter(deadline: .now() + walk[0]) { self.walking?(true); self.mode = .walk; self.startedAt = Date(); self.marks = 4; self.stills = 19; self.said = "So this here is the bed in the back bedroom." }
            DispatchQueue.main.asyncAfter(deadline: .now() + walk[0] + walk[1]) { self.mode = .idle; self.startedAt = nil; self.said = ""; self.walking?(false) }
        }
        if what == "poor" { mode = .walk; startedAt = Date(); tracking = Tracking(state: "limited", reason: "insufficient_features"); storage = .low }
    }
}
#endif
