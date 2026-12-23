// The photo file of a still: HEIC, or JPEG where the phone cannot make one.
import CoreImage
import Foundation
import ImageIO
import UniformTypeIdentifiers

enum Photo {
    private static let context = CIContext(options: [.cacheIntermediates: false])
    private static let space = CGColorSpace(name: CGColorSpace.sRGB)!
    private static let quality = kCGImageDestinationLossyCompressionQuality as CIImageRepresentationOption

    /// The file's name without its ending, and the picture as it goes to the disk. Stored exactly as the sensor gave it, unrotated, so pixels match the
    /// intrinsics. No photo is lost for want of an encoder: iOS can take the one for HEIC away. nil only when neither format can be made.
    static func file(_ stem: String, of pixels: CVPixelBuffer, heic: (CVPixelBuffer) -> Data? = heic) -> (name: String, data: Data)? {
        let size = (CVPixelBufferGetWidth(pixels), CVPixelBufferGetHeight(pixels))
        if let d = heic(pixels), isWhole(d, size) { return (stem + ".heic", d) }
        return jpeg(pixels).map { (stem + ".jpg", $0) }
    }

    /// Tried on a Mac with 12 photos of a real walk, dark ones, labels and whole rooms: what can be read in the JPEG can be read at every quality down to 0.5,
    /// where fine print begins to look softer. 0.7 keeps clear of that, with less than half the bytes of the JPEG; 0.86 saved a quarter.
    static func heic(_ pixels: CVPixelBuffer) -> Data? {
        context.heifRepresentation(of: CIImage(cvPixelBuffer: pixels), format: .RGBA8, colorSpace: space, options: [quality: 0.7])
    }

    static func jpeg(_ pixels: CVPixelBuffer) -> Data? {
        context.jpegRepresentation(of: CIImage(cvPixelBuffer: pixels), colorSpace: space, options: [quality: 0.9])
    }

    /// Whether a file of the session, by its name in it, is a photo. Captures from before format 1.4 have only .jpg.
    static func isPhoto(_ name: String) -> Bool { name.hasPrefix("stills/") && (name.hasSuffix(".heic") || name.hasSuffix(".jpg")) }

    /// Reads the head of the file only.
    private static func isWhole(_ d: Data, _ size: (Int, Int)) -> Bool {
        guard let s = CGImageSourceCreateWithData(d as CFData, nil), CGImageSourceGetType(s) as String? == UTType.heic.identifier,
              let p = CGImageSourceCopyPropertiesAtIndex(s, 0, nil) as? [CFString: Any] else { return false }
        return p[kCGImagePropertyPixelWidth] as? Int == size.0 && p[kCGImagePropertyPixelHeight] as? Int == size.1
    }
}
