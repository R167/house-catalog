import SwiftUI

@main
struct RoomCaptureApp: App {
    @StateObject private var engine = Engine()
    @StateObject private var sender: Sender

    init() {
        #if DEBUG && targetEnvironment(simulator)
        Staged.begin()
        let config = Staged.config()
        #else
        let config = IAPConfig()
        #endif
        _sender = StateObject(wrappedValue: Sender(phone: ThisPhone(), config: config))
    }

    var body: some Scene {
        WindowGroup {
            Group { if engine.welcome { WelcomeView { engine.askForPermissions() } } else { CaptureView() } }
                .environmentObject(engine).environmentObject(sender).preferredColorScheme(.dark)
                .onAppear {
                    let sender = sender
                    engine.walking = { [weak sender] in sender?.walk($0) }
                    engine.start()
                    #if DEBUG && targetEnvironment(simulator)
                    engine.showcase(Staged.env["SHOW"] ?? "")
                    #endif
                }
                .onChange(of: engine.finishing) { sender.refresh() }
                .onChange(of: engine.mode) { sender.refresh() }
        }
    }
}
