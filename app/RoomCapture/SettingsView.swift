import SwiftUI

struct SettingsView: View {
    @AppStorage(PhotoSize.key) private var photo = PhotoSize.atFirst
    @AppStorage(VideoSize.key) private var video = VideoSize.atFirst
    @AppStorage(LengthUnit.key) private var unit = LengthUnit.atFirst

    var body: some View {
        Form {
            UploadSettings()
            Section {
                SettingSwitch("Show a map after each walk", .map)
            } header: { Text("Walks") } footer: { Text("See what you scanned, and go back for what you missed.") }
            Section {
                SettingSwitch("Show a close-up after each photo", .closeUp)
            } header: { Text("Photos and video") } footer: { Text("For two seconds, see up close what was under the crosshair. If you can\u{2019}t read a label, take it again.") }
            Section {
                Picker("Photo size", selection: $photo) {
                    Text("Standard, 8 MP").tag(PhotoSize.standard)
                    Text("Large, 12 MP").tag(PhotoSize.large)
                }
            } footer: { Text("About \(photo.megabytesPerPhoto.formatted()) MB per photo.") }
            Section {
                Picker("Video size", selection: $video) {
                    Text("Small, 960 \u{00D7} 720").tag(VideoSize.small)
                    Text("Standard, 1440 \u{00D7} 1080").tag(VideoSize.standard)
                    Text("Large, 1920 \u{00D7} 1440").tag(VideoSize.large)
                }
            } footer: { Text("About \(Int(video.megabytesPerMinute.rounded())) MB per minute of a walk. Larger video takes more space and battery. For small print, take a photo up close.") }
            Section("Display") {
                Picker("Units", selection: $unit) {
                    Text("Feet and inches").tag(LengthUnit.feet)
                    Text("Meters").tag(LengthUnit.meters)
                }
            }
        }
        .navigationTitle("Settings").navigationBarTitleDisplayMode(.inline)
    }
}

private struct SettingSwitch: View {
    let title: String
    @AppStorage private var on: Bool
    init(_ title: String, _ setting: Setting) { self.title = title; _on = AppStorage(wrappedValue: setting.isOnAtFirst, setting.rawValue) }
    var body: some View { Toggle(title, isOn: $on) }
}
