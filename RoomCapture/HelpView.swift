import SwiftUI

/// How to use it, short enough to read standing up.
struct HelpView: View {
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            List {
                Section("Walk and talk") {
                    step("1.circle.fill", "Point at it and tap Capture", "Stand a few feet away and put the circle on it. Hold still until the phone buzzes a second time. That saves a photo and the exact spot.")
                    step("2.circle.fill", "Then say what it is", "For example, \u{201C}Outlet behind the nightstand, the lamp is plugged in here.\u{201D} Finish talking before you capture the next thing.")
                    step("checklist", "Capture everything you mention", "Windows and doors too. If you only talk about something, its exact spot isn\u{2019}t saved.")
                    step("arrow.uturn.backward", "Captured the wrong thing?", "Say \u{201C}ignore that one\u{201D} and keep going.")
                    step("text.bubble", "Something about the whole room?", "Just say it. You don\u{2019}t need to capture anything.")
                    step("lightbulb", "Turn the lights on and walk slowly", "If a yellow message shows up, do what it says.")
                }
                Section("One photo") {
                    step("camera.viewfinder", "Get the whole thing in view", "Include some of the floor and wall around it so it can be measured, then tap ONE PHOTO.")
                }
                Section("Either way") {
                    step("button.vertical.right.press", "The volume buttons also work", "They do the same thing as Capture, or as ONE PHOTO when you\u{2019}re not on a walk.")
                }
                Section("When you\u{2019}re done") {
                    step("folder", "Your walks and photos are in the folder", "If one still shows a spinner, keep the app open until it\u{2019}s gone.")
                    step("paperplane", "Send them to the house catalog", "Tap Send next to each one. The first time, you\u{2019}ll sign in. They also stay on this phone until you delete them. The number on the folder is how many still need to be sent.")
                }
            }
            .navigationTitle("How to use it").navigationBarTitleDisplayMode(.inline)
            .toolbar { Button("Done") { dismiss() } }
        }
    }

    private func step(_ icon: String, _ title: String, _ text: String) -> some View {
        Label {
            VStack(alignment: .leading, spacing: 2) { Text(title).font(.headline); Text(text).font(.subheadline).foregroundStyle(.secondary) }
        } icon: { Image(systemName: icon).foregroundStyle(.orange) }
    }
}
