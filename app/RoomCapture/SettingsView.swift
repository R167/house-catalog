import SwiftUI

struct SettingsView: View {
    var body: some View {
        Form {
            UploadSettings()
            Section { SettingSwitch("Show a map after each walk", .map) } footer: { Text("See what you scanned, and go back for what you missed.") }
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
