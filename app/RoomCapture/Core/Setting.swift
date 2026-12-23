// What a person can switch or pick in the app. A new switch: a case here with its default, and a `SettingSwitch` in SettingsView.swift. Kept over updates of the app.
import Foundation

/// The raw value is the key that it is kept under, so it never changes.
enum Setting: String, CaseIterable {
    case map = "mapAfterWalk"               // whether Stop shows the map

    var isOnAtFirst: Bool {
        switch self {
        case .map: false
        }
    }
    /// Read it at the moment it matters, so that a change needs no restart.
    var isOn: Bool { isOn(in: .standard) }
    func isOn(in defaults: UserDefaults) -> Bool { defaults.object(forKey: rawValue) as? Bool ?? isOnAtFirst }
}

/// One of a few that a person can pick. A stored one that an update took away counts as the default.
protocol Choice: RawRepresentable<String>, CaseIterable, Hashable, Sendable {
    static var key: String { get }              // that it is kept under, so it never changes, and neither do the raw values
    static var atFirst: Self { get }
}
extension Choice {
    static func chosen(in defaults: UserDefaults = .standard) -> Self { defaults.string(forKey: key).flatMap(Self.init) ?? atFirst }
}
