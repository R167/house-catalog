import SwiftUI

/// Help, short enough to read standing up.
struct HelpView: View {
    @Environment(\.dismiss) private var dismiss
    @AppStorage(LengthUnit.key) private var unit = LengthUnit.atFirst

    var body: some View {
        NavigationStack {
            List {
                Section { NavigationLink { SettingsView() } label: { Label("Settings", systemImage: "gearshape") } }
                Section("Walks") {
                    step("1.circle.fill", "Aim and tap Capture", "Stand \(unit == .feet ? "a few feet" : "about a meter") away and put the circle on the item. For a label with small print, go close, about \(unit == .feet ? "a foot" : "30 cm"). Hold still until the second vibration.")
                    step("2.circle.fill", "Say what it is", "For example, \u{201C}Outlet behind the nightstand, the lamp is plugged in here.\u{201D} Finish talking before the next capture.")
                    step("checklist", "Capture everything you mention", "Include windows and doors. Items you only talk about have no exact location.")
                    step("arrow.uturn.backward", "Undo a capture", "Say \u{201C}ignore that one.\u{201D}")
                    step("text.bubble", "Comments about the room", "Say them at any time. They don\u{2019}t need a capture.")
                    step("lightbulb", "Turn on the lights and walk slowly")
                    step("door.left.hand.open", "Open closets and look behind open doors", "What a door hides isn\u{2019}t recorded.")
                }
                Section("Several walks") {
                    step("square.split.2x2", "Scan a few rooms at a time", "Start each walk in a room that another walk has too, and end where you started.")
                    step("angle", "Begin with two walls that meet", "Slowly film about \(unit == .feet ? "8 ft" : "2.5 m") of each, floor to ceiling, with what hangs or stands there, then go through the door. Filming only the doorway isn\u{2019}t enough.")
                    step("stairs", "Give stairs a walk of their own", "Start on one floor and end in a room on the other.")
                    step("tree", "Keep an outdoor walk in one piece", "Outdoor walks are harder to join, so split one only if you have to.")
                    step("thermometer.medium", "Let your iPhone cool down", "After about 10 minutes of recording, wait a few minutes before the next walk.")
                }
                Section("Photos") {
                    step("camera.viewfinder", "Fit the whole item in the photo", "Include some floor and wall around it, so it can be measured.")
                    step("mic", "Hold the button to say what it is", "For example, \u{201C}The outlet left of the kitchen sink, it\u{2019}s dead.\u{201D} Let go when you\u{2019}re done. You can also add a note in Captures before you upload.")
                }
                Section("Volume buttons") {
                    step("button.vertical.right.press", "Press a volume button to capture or take a photo")
                }
                Section("Captures") {
                    step("folder", "View your walks and photos", "Keep the app open while one shows a spinner.")
                    step("arrow.up.circle", "Upload to the house catalog", "Uploaded captures stay on this iPhone until you delete them. The number on the folder shows how many to upload.")
                }
                Section { NavigationLink("Welcome screen") { WelcomeView().navigationBarTitleDisplayMode(.inline) } }
            }
            .navigationTitle("Help").navigationBarTitleDisplayMode(.inline)
            .toolbar { Button("Done") { dismiss() } }
        }
    }

    private func step(_ icon: String, _ title: String, _ text: String? = nil) -> some View {
        Label {
            VStack(alignment: .leading, spacing: 2) { Text(title).font(.headline); if let text { Text(text).font(.subheadline).foregroundStyle(.secondary) } }
        } icon: { Image(systemName: icon).foregroundStyle(.orange) }
    }
}
