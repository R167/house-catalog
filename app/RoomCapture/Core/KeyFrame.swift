// The picture a session is recognised by: `preview.jpg`, upright and small. A photo session's photo; for a walk, the first thing marked.
import CoreImage
import Foundation

enum KeyFrame {
    static let name = "preview.jpg"
    private static let context = CIContext(options: [.cacheIntermediates: false])

    /// Makes it if it is not there yet. nil when the session has no readable photo.
    @discardableResult
    static func make(_ dir: URL) -> URL? {
        let out = dir.appendingPathComponent(name)
        if FileManager.default.fileExists(atPath: out.path) { return out }
        let names = (try? FileManager.default.contentsOfDirectory(atPath: dir.appendingPathComponent("stills").path)) ?? []
        let stills = names.filter { $0.hasSuffix(".json") }.sorted().compactMap { n in
            (try? Data(contentsOf: dir.appendingPathComponent("stills/\(n)"))).flatMap { try? JSONDecoder().decode(Still.self, from: $0) }
        }
        guard let s = stills.first(where: { $0.kind != "context" }) ?? (stills.isEmpty ? nil : stills[stills.count / 2]),
              var image = CIImage(contentsOf: dir.appendingPathComponent(s.photo.file)) else { return nil }
        let turn: [Int: CGImagePropertyOrientation] = [90: .right, 180: .down, 270: .left]
        image = image.oriented(turn[s.upright_cw_deg] ?? .up)
        let k = min(1, CGFloat(CaptureSettings.Photo.previewPixels) / max(image.extent.width, image.extent.height))
        image = image.transformed(by: .init(scaleX: k, y: k))
        guard let jpeg = context.jpegRepresentation(of: image, colorSpace: CGColorSpace(name: CGColorSpace.sRGB)!, options: [:]),
              (try? jpeg.write(to: out, options: .atomic)) != nil else { return nil }
        return out
    }
}
