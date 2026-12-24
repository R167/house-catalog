#if DEBUG && targetEnvironment(simulator)
import SceneKit
import SwiftUI
import UIKit

/// How the tests in uitest/ and fakes.sh start the app, by its environment. A simulator has no LiDAR and no camera, so walks are only shown there.
///   FAKES=PORT     the stand-ins of fakes/ on that port of the Mac instead of the login page and the catalog; no animations, and iOS is not
///                  asked whether the app may notify: in a simulator it may take minutes to answer, or never does
///   FRESH=FOLDER   as after an installation, with three copies of the capture in that folder of the Mac
///   SHOW=list|help|walk|talk|poor     what is open at the start
///   MAY=1          the camera and the microphone are allowed, whatever iOS says; ASK=1: neither was asked for yet, and Continue on
///                  the welcome screen allows both without iOS
///   HOUSE=1        a walk is one through the invented house of Core/, with its dots; one room is only seen from its door
///   REST=1         after the map the buttons under it rest for as long as the test needs, however busy the Mac is
///   CELLULAR=1     as if there were no Wi-Fi
///   CAMERA=1       shows every start and stop of the camera
enum Staged {
    static let env = ProcessInfo.processInfo.environment
    static let on = env["FAKES"] != nil

    @MainActor static var asked = false
    /// The app's own limits that a test has to be quicker than, for a Mac that is busy: how much longer they are.
    static var patience: Double { on ? 30 : 1 }
    static let times = Sender.Times(undo: 180, kept: 180, answer: 60)

    static func config() -> IAPConfig {
        var c = IAPConfig()
        if let port = env["FAKES"] {
            c.issuer = URL(string: "https://access.iap.localhost:\(port)")!
            c.catalog = URL(string: "https://catalog.iap.localhost:\(port)")!
        }
        return c
    }

    /// What the sensor gives of a label in the middle of the picture, with the phone upright.
    static func label() -> CVPixelBuffer {
        var b: CVPixelBuffer?
        CVPixelBufferCreate(nil, 4032, 3024, kCVPixelFormatType_32BGRA, [kCVPixelBufferIOSurfacePropertiesKey: [:]] as CFDictionary, &b)
        CVPixelBufferLockBaseAddress(b!, [])
        defer { CVPixelBufferUnlockBaseAddress(b!, []) }
        let c = CGContext(data: CVPixelBufferGetBaseAddress(b!), width: 4032, height: 3024, bitsPerComponent: 8, bytesPerRow: CVPixelBufferGetBytesPerRow(b!), space: CGColorSpace(name: CGColorSpace.sRGB)!,
                          bitmapInfo: CGImageAlphaInfo.premultipliedFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue)!
        c.setFillColor(gray: 0.45, alpha: 1); c.fill(CGRect(x: 0, y: 0, width: 4032, height: 3024))
        c.concatenate(CGAffineTransform(a: 0, b: 1, c: -1, d: 0, tx: 4032, ty: 0))          // from here on as the screen shows it, 3024 wide, y up
        c.setFillColor(gray: 0.95, alpha: 1); c.fill(CGRect(x: 1062, y: 1806, width: 900, height: 420))
        for (n, line) in ["14  Kitchen outlets", "16  Dishwasher", "18  Spare"].enumerated() {
            c.textPosition = CGPoint(x: 1110, y: 2116 - 130 * CGFloat(n))
            CTLineDraw(CTLineCreateWithAttributedString(NSAttributedString(string: line, attributes: [.font: UIFont.systemFont(ofSize: 84), .foregroundColor: UIColor.black])), c)
        }
        return b!
    }

    /// Before anything else looks at the files.
    static func begin() {
        guard on else { return }
        UIView.setAnimationsEnabled(false)
        for key in Setting.allCases.map(\.rawValue) + [PhotoSize.key, VideoSize.key, LengthUnit.key] { UserDefaults.standard.removeObject(forKey: key) }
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
        if what == "talk" { mode = .photo; stills = 1; talking = Date().addingTimeInterval(-4); said = "The outlet left of the kitchen sink, it\u{2019}s dead." }
        if what == "walk", Staged.env["HOUSE"] != nil { inventedWalk() }
        if what == "poor" { mode = .walk; startedAt = Date(); tracking = Tracking(state: "limited", reason: "insufficient_features"); storage = .low }
    }

    /// What the phone would see of the invented house, drawn, and the app's own rule and dots on it.
    @MainActor private func inventedWalk() {
        let house = InventedHouse.house, eye = SIMD3<Float>(2.9, 1.5, 4.9), T = InventedHouse.camera(eye, [1.7, 0.95, 0]), scene = SCNScene()
        for (n, b) in (house.boxes + house.glass).enumerated() {
            let size = b.high - b.low, box = SCNBox(width: CGFloat(size.x), height: CGFloat(size.y), length: CGFloat(size.z), chamferRadius: 0), node = SCNNode(geometry: box)
            let glass = n >= house.boxes.count, color: UIColor = glass ? .init(red: 0.6, green: 0.8, blue: 0.95, alpha: 1) : n == 0 ? .init(red: 0.55, green: 0.38, blue: 0.25, alpha: 1)
                : n > house.boxes.count - 4 ? .init(red: 0.55, green: 0.24, blue: 0.2, alpha: 1) : .init(white: 0.72, alpha: 1)
            // Each side a little darker than the one before, in place of a lamp.
            box.materials = [1, 0.85, 0.95, 0.8, 1, 0.7].map { shade in
                let m = SCNMaterial()
                var (r, g, b, a) = (CGFloat(), CGFloat(), CGFloat(), CGFloat())
                color.getRed(&r, green: &g, blue: &b, alpha: &a)
                m.lightingModel = .constant; m.diffuse.contents = UIColor(red: r * shade, green: g * shade, blue: b * shade, alpha: 1)
                return m
            }
            node.simdPosition = (b.low + b.high) / 2
            scene.rootNode.addChildNode(node)
        }
        let phone = SCNNode()
        phone.camera = SCNCamera()
        phone.camera!.fieldOfView = 62
        phone.simdTransform = T * simd_float4x4(simd_quatf(angle: .pi / 2, axis: [0, 0, 1]))      // the picture is upright, the sensor lies on its side
        scene.rootNode.addChildNode(phone)
        view?.scene = scene; view?.pointOfView = phone
        let depth = house.depth(T, width: 128), camera = PinholeCamera(K: InventedHouse.lens(128), T: T, width: 128, height: 96)
        dots.depth = { .init(camera: camera) { t in depth.withUnsafeBytes { t.replace(region: MTLRegionMake2D(0, 0, 128, 96), mipmapLevel: 0, withBytes: $0.baseAddress!, bytesPerRow: 128 * 4) } } }
        startGuide()
        for r in house.tour() + [house.look(t: 80, eye, at: [1.7, 0.95, 0])] { guide?.take(r) }
        guide?.settle()
        view?.rendersContinuously = true
    }
}
#endif
