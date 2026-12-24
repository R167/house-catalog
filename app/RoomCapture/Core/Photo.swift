// The photo file of a still: HEIC, or JPEG where the phone cannot make one.
import CoreImage
import Foundation
import ImageIO
import UniformTypeIdentifiers

enum Photo {
    private static let context = CIContext(options: [.cacheIntermediates: false])
    private static let space = CGColorSpace(name: CGColorSpace.sRGB)!
    private static let quality = kCGImageDestinationLossyCompressionQuality as CIImageRepresentationOption

    /// How large a photo of this size is saved, at most `most` pixels long. Everything in its row that is in pixels goes by it.
    static func size(_ w: Int, _ h: Int, most: Int) -> (width: Int, height: Int) {
        let long = max(w, h)
        func even(_ v: Int) -> Int { Int((Double(v * most) / Double(long) / 2).rounded()) * 2 }
        return long <= most ? (w, h) : (even(w), even(h))
    }

    /// At the size it is saved in. Lanczos keeps lettering sharp.
    static func picture(_ pixels: CVPixelBuffer, most: Int) -> CIImage {
        let whole = CIImage(cvPixelBuffer: pixels), (w, h) = (CVPixelBufferGetWidth(pixels), CVPixelBufferGetHeight(pixels)), to = size(w, h, most: most)
        guard to != (w, h) else { return whole }
        let sx = Double(to.width) / Double(w), sy = Double(to.height) / Double(h)
        return whole.clampedToExtent().applyingFilter("CILanczosScaleTransform", parameters: [kCIInputScaleKey: sy, kCIInputAspectRatioKey: sx / sy])
            .cropped(to: CGRect(x: 0, y: 0, width: to.width, height: to.height))
    }

    /// The middle of the photo at the size it is saved in, turned as the camera screen shows it: the sensor lies on its side, and the screen does not turn.
    static func closeUp(of pixels: CVPixelBuffer, most: Int) -> CGImage? {
        typealias Set = CaptureSettings.CloseUp
        let photo = picture(pixels, most: most), all = photo.extent
        let across = (all.height * Set.share).rounded(), down = (across / Set.shape).rounded()
        let part = photo.cropped(to: CGRect(x: (all.midX - down / 2).rounded(), y: (all.midY - across / 2).rounded(), width: down, height: across)).oriented(.right)
        return context.createCGImage(part, from: part.extent)
    }

    /// The file's name without its ending, and the picture as it goes to the disk. Unrotated, as the sensor gave it, so pixels match the
    /// intrinsics. No photo is lost for want of an encoder: iOS can take the one for HEIC away. nil only when neither format can be made.
    static func file(_ stem: String, of pixels: CVPixelBuffer, most: Int, heic: (CIImage) -> Data? = heic) -> (name: String, data: Data)? {
        let picture = picture(pixels, most: most)
        if let d = heic(picture), isWhole(d, (Int(picture.extent.width), Int(picture.extent.height))) { return (stem + ".heic", d) }
        return jpeg(picture).map { (stem + ".jpg", $0) }
    }

    /// By ImageIO, since Core Image embeds no thumbnail. It is the same encoder: as many bytes and the same picture at the same quality.
    static func heic(_ picture: CIImage) -> Data? {
        let d = NSMutableData()
        guard let image = context.createCGImage(picture, from: picture.extent, format: .RGBA8, colorSpace: space),
              let to = CGImageDestinationCreateWithData(d, UTType.heic.identifier as CFString, 1, nil) else { return nil }
        CGImageDestinationAddImage(to, image, [kCGImageDestinationLossyCompressionQuality: CaptureSettings.Photo.heicQuality,
                                               kCGImageDestinationEmbedThumbnail: CaptureSettings.Photo.embedsThumbnail] as CFDictionary)
        return CGImageDestinationFinalize(to) ? d as Data : nil
    }

    static func jpeg(_ picture: CIImage) -> Data? {
        context.jpegRepresentation(of: picture, colorSpace: space, options: [quality: CaptureSettings.Photo.jpegQuality])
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
