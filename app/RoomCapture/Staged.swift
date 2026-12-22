#if DEBUG && targetEnvironment(simulator)
import SwiftUI
import UIKit

/// How the tests in uitest/ and fakes.sh start the app, by its environment. A simulator has no LiDAR and no camera, so walks are only shown there.
///   FAKES=PORT     the stand-ins of fakes/ on that port of the Mac instead of the login page and the catalog; no animations, and iOS is not
///                  asked whether the app may notify: in a simulator it may take minutes to answer, or never does
///   FRESH=FOLDER   as after an installation, with three copies of the capture in that folder of the Mac
///   SHOW=list|help|walk|poor     what is open at the start
///   MAY=1          the camera and the microphone are allowed, whatever iOS says; ASK=1: neither was asked for yet, and Continue on
///                  the welcome screen allows both without iOS
///   CAMERA=1       shows every start and stop of the camera
enum Staged {
    static let env = ProcessInfo.processInfo.environment
    static let on = env["FAKES"] != nil

    @MainActor static var asked = false

    static func config() -> IAPConfig {
        var c = IAPConfig()
        if let port = env["FAKES"] {
            c.issuer = URL(string: "https://access.iap.localhost:\(port)")!
            c.catalog = URL(string: "https://catalog.iap.localhost:\(port)")!
        }
        return c
    }

    /// Before anything else looks at the files.
    static func begin() {
        guard on else { return }
        UIView.setAnimationsEnabled(false)
        guard let from = env["FRESH"] else { return }
        let fm = FileManager.default
        try? KeychainStore().delete()
        UserDefaults.standard.removePersistentDomain(forName: Bundle.main.bundleIdentifier!)
        for d in [Engine.root, .applicationSupportDirectory, Uploader.zips, SessionsView.exports] { try? fm.removeItem(at: d) }
        try! fm.createDirectory(at: Engine.root, withIntermediateDirectories: true)
        for id in ["2030-01-01_100000-photo", "2030-01-02_113000-walk", "2030-01-03_091500-photo"] { try! fm.copyItem(at: URL(fileURLWithPath: from), to: Engine.root.appendingPathComponent(id)) }
    }
}

extension Engine {
    /// The simulator has no LiDAR: this only lets the screens be looked at.
    @MainActor func showcase(_ what: String) {
        problem = nil; tracking = Tracking(state: "normal"); distance = 2.31; speech = "ready"
        if what == "walk" { mode = .walk; startedAt = Date().addingTimeInterval(-83); marks = 4; stills = 19; said = microphoneOff ? "" : "So this here is the bed in the back bedroom." }
        if what == "poor" { mode = .walk; startedAt = Date(); tracking = Tracking(state: "limited", reason: "insufficient_features"); storage = .low }
    }
}
#endif
