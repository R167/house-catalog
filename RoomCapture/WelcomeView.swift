import SwiftUI

/// Shown before iOS asks for the camera and the microphone, so that people know why. Its only button leads to those questions.
struct WelcomeView: View {
    var next: (() -> Void)?                 // nil when it is opened from Help
    @State private var asked = false
    @Environment(\.dynamicTypeSize) private var size

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 28) {
                Text("Welcome to Room Capture").font(.largeTitle.bold()).multilineTextAlignment(.center).frame(maxWidth: .infinity).padding(.top, next == nil ? 8 : 48).padding(.bottom, 12)
                    .accessibilityAddTraits(.isHeader)
                row("viewfinder", "Walk and capture", "Walk around the room. Tap Capture at each item, then say what it is.")
                row("camera", "Camera and LiDAR", "Used to take photos and video, and to measure the room.")
                row("mic", "Microphone", "Used to record what you say about each item. It\u{2019}s turned into text on your iPhone.")
                row("iphone", "On your iPhone", "Captures stay on this iPhone until you upload or share them.")
            }
            .padding(.horizontal, 28).padding(.bottom, 24)
        }
        .scrollBounceBehavior(.basedOnSize)
        .safeAreaInset(edge: .bottom) {
            if let next {
                Button { asked = true; next() } label: { Text("Continue").font(.headline).frame(maxWidth: .infinity, minHeight: 36) }
                    .buttonStyle(.borderedProminent).buttonBorderShape(.roundedRectangle(radius: 18)).tint(.orange).foregroundStyle(.black)
                    .dynamicTypeSize(...DynamicTypeSize.accessibility2)
                    .disabled(asked).padding(.horizontal, 28).padding(.vertical, 12).background(.background)
            }
        }
    }

    private func row(_ icon: String, _ title: String, _ text: String) -> some View {
        // The largest texts need the whole width.
        let layout = size.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: 8)) : AnyLayout(HStackLayout(alignment: .center, spacing: 16))
        return layout {
            Image(systemName: icon).font(.title).foregroundStyle(.orange).frame(width: size.isAccessibilitySize ? nil : 44).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) { Text(title).font(.headline); Text(text).font(.subheadline).foregroundStyle(.secondary) }
        }
        .accessibilityElement(children: .combine)
    }
}
