// What a person can switch in the app. A new switch: a case here with its default, and a `SettingSwitch` in SettingsView.swift. Kept over updates of the app.
import Foundation

/// The raw value is the key that it is kept under, so it never changes.
enum Setting: String, CaseIterable {
    case map = "mapAfterWalk"               // whether Stop shows the map
    case wifiOnly = "uploadOnWiFiOnly"      // the sender has to hear of a change: Sender.networkChanged

    var isOnAtFirst: Bool {
        switch self {
        case .map, .wifiOnly: false
        }
    }
    /// Read it at the moment it matters, so that a change needs no restart.
    var isOn: Bool { isOn(in: .standard) }
    func isOn(in defaults: UserDefaults) -> Bool { defaults.object(forKey: rawValue) as? Bool ?? isOnAtFirst }
}
