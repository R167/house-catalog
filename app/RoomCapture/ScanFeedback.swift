// What a walk shows of how well it scans: the hint under the bar, and what the dots need of ARKit. What a hint says is decided in Core/.
import ARKit
import SwiftUI

extension ScanReading {
    /// Copies the few points it needs out of the frame, and holds on to nothing of it.
    init?(_ frame: ARFrame, turning: Float, tracked: Bool, windows: [ScanWindow]) {
        guard let d = frame.sceneDepth, let c = d.confidenceMap else { return nil }
        let w = CVPixelBufferGetWidth(d.depthMap), h = CVPixelBufferGetHeight(d.depthMap)
        guard CVPixelBufferGetWidth(c) == w, CVPixelBufferGetHeight(c) == h else { return nil }
        CVPixelBufferLockBaseAddress(d.depthMap, .readOnly); CVPixelBufferLockBaseAddress(c, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(c, .readOnly); CVPixelBufferUnlockBaseAddress(d.depthMap, .readOnly) }
        guard let a = CVPixelBufferGetBaseAddress(d.depthMap), let b = CVPixelBufferGetBaseAddress(c) else { return nil }
        self.init(t: frame.timestamp, camera: PinholeCamera(frame.camera).resampled(width: w, height: h), depth: a, bytesPerRow: CVPixelBufferGetBytesPerRow(d.depthMap),
                  confidence: b, confidenceBytesPerRow: CVPixelBufferGetBytesPerRow(c), turning: turning, tracked: tracked, windows: windows)
    }
}

extension ScanWindow {
    init?(_ a: ARPlaneAnchor) {
        guard a.classification == .window, a.transform.isFinite else { return nil }
        let e = a.planeExtent, r = simd_float4x4(simd_quatf(angle: e.rotationOnYAxis, axis: [0, 1, 0]))
        var middle = matrix_identity_float4x4
        middle.columns.3 = SIMD4(a.center, 1)
        self.init(T: a.transform * middle * r, width: e.width, height: e.height)
    }
}

extension ScanDots {
    /// The depth of the frame that this session has now.
    static func depth(of session: ARSession?) -> Depth? {
        guard let f = session?.currentFrame, let map = f.sceneDepth?.depthMap else { return nil }
        let camera = PinholeCamera(f.camera).resampled(width: CVPixelBufferGetWidth(map), height: CVPixelBufferGetHeight(map))
        guard camera.isUsable else { return nil }
        return Depth(camera: camera) { t in
            CVPixelBufferLockBaseAddress(map, .readOnly)
            defer { CVPixelBufferUnlockBaseAddress(map, .readOnly) }
            if let p = CVPixelBufferGetBaseAddress(map) { t.replace(region: MTLRegionMake2D(0, 0, t.width, t.height), mipmapLevel: 0, withBytes: p, bytesPerRow: CVPixelBufferGetBytesPerRow(map)) }
        }
    }
}

extension ProcessInfo.ThermalState {
    var name: String { switch self { case .nominal: "nominal"; case .fair: "fair"; case .serious: "serious"; case .critical: "critical"; @unknown default: "other" } }
}

/// One line under the bar. VoiceOver says it.
struct HintLine: View {
    let text: String
    var body: some View {
        if !text.isEmpty {
            Text(text).font(.headline).frame(maxWidth: .infinity).padding(8).background(.yellow, in: .rect(cornerRadius: 8)).foregroundStyle(.black)
                .onAppear { AccessibilityNotification.Announcement(text).post() }
        }
    }
}
