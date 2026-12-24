// What a person can switch or pick in the app. A new switch: a case here with its default, and a `SettingSwitch` in SettingsView.swift. Kept over updates of the app.
import Foundation

/// The raw value is the key that it is kept under, so it never changes.
enum Setting: String, CaseIterable {
    case map = "mapAfterWalk"               // whether Stop shows the map
    case closeUp = "closeUpAfterPhoto"      // whether a photo is shown up close once it is taken
    case wifiOnly = "uploadOnWiFiOnly"      // the sender has to hear of a change: Sender.networkChanged

    var isOnAtFirst: Bool {
        switch self {
        case .map, .closeUp, .wifiOnly: false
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

/// In which lengths are shown. The files are always in meters.
enum LengthUnit: String, Choice {
    case feet, meters
    static let key = "lengthUnit"
    static var atFirst: Self { usual(in: .current) }
    /// What rooms are measured in there. Britain has miles on its roads and meters in its rooms.
    static func usual(in locale: Locale) -> Self { locale.measurementSystem == .us ? .feet : .meters }

    /// "7 ft 7 in" or "2.31 m".
    func text(_ meters: Float) -> String {
        guard self == .feet else { return String(format: "%.2f m", meters) }
        let inches = Int((meters / 0.0254).rounded())
        return inches < 12 ? "\(inches) in" : "\(inches / 12) ft \(inches % 12) in"
    }
}
