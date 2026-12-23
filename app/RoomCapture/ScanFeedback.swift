// What a walk shows of how well it scans: the hint under the bar, and the sheet after Stop. What it says is decided in Core/.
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

/// After Stop, while the walk still records: where it is thin. Both buttons are always there.
struct ScanReviewSheet: View {
    let review: ScanReview
    let goOn: () -> Void, finish: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(review.title).font(.title2.bold()).lineLimit(2).minimumScaleFactor(0.6).accessibilityAddTraits(.isHeader)
            ScanPlan(review: review).frame(maxWidth: .infinity, minHeight: 90, maxHeight: .infinity).background(Color(white: 0.17), in: .rect(cornerRadius: 16)).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 0) {
                ForEach(review.places) { p in
                    HStack(spacing: 12) {
                        Number(p.id)
                        Text(p.text).font(.body).fixedSize(horizontal: false, vertical: true)
                    }
                    .padding(.vertical, 8).accessibilityElement(children: .combine)
                    if p.id < review.places.count { Divider() }
                }
            }
            Button(action: finish) { Text("Finish").font(.title3.bold()).frame(maxWidth: .infinity).frame(height: 54).background(Color(white: 0.23), in: .rect(cornerRadius: 27)) }
            Button(action: goOn) { Text("Keep going").font(.system(size: 30, weight: .heavy)).minimumScaleFactor(0.5).lineLimit(1).frame(maxWidth: .infinity).frame(height: 92).background(.orange, in: .rect(cornerRadius: 28)).foregroundStyle(.black) }
        }
        .buttonStyle(.plain).foregroundStyle(.white)
        .padding(.horizontal, 12).padding(.top, 20).padding(.bottom, 12)
        .background { UnevenRoundedRectangle(topLeadingRadius: 28, topTrailingRadius: 28).fill(Color(white: 0.11)).ignoresSafeArea(edges: .bottom) }
        .dynamicTypeSize(...DynamicTypeSize.accessibility1)
        .accessibilityElement(children: .contain).accessibilityAddTraits(.isModal)
        .onAppear { AccessibilityNotification.ScreenChanged().post() }
    }

    struct Number: View {
        let n: Int
        init(_ n: Int) { self.n = n }
        var body: some View { Text("\(n)").font(.system(size: 15, weight: .bold)).foregroundStyle(.black).frame(width: 26, height: 26).background(.yellow, in: .circle) }
    }
}

/// The level from above: walls, floor that is done, the way that was walked, and the places by number. Ahead is up.
private struct ScanPlan: View {
    let review: ScanReview

    var body: some View {
        Canvas { g, size in
            let (low, high) = review.bounds, extent = simd_max(high - low, [1, 1]), room = CGSize(width: size.width - 44, height: size.height - 44)
            let s = min(room.width / CGFloat(extent.x), room.height / CGFloat(extent.y))
            let left = (size.width - s * CGFloat(extent.x)) / 2, top = (size.height - s * CGFloat(extent.y)) / 2
            func at(_ p: SIMD2<Float>) -> CGPoint { CGPoint(x: left + s * CGFloat(p.x - low.x), y: top + s * CGFloat(p.y - low.y)) }
            func square(_ p: SIMD2<Float>, _ side: CGFloat) -> CGRect { CGRect(x: at(p).x - side / 2, y: at(p).y - side / 2, width: side, height: side) }
            var floor = Path(), walls = Path(), way = Path(), thin = Path()
            for p in review.floor { floor.addEllipse(in: square(p, max(1, min(2.5, s * 0.05)))) }
            for p in review.walls { walls.addRect(square(p, max(1.5, s * CGFloat(ScanReview.wallCell) * 1.1))) }
            for p in review.places.flatMap(\.cells) { thin.addEllipse(in: square(p, max(4, s * CGFloat(ScanReview.cell) * 0.8))) }
            way.addLines(review.path.map(at))
            g.fill(floor, with: .color(Color(white: 0.6)))
            g.fill(walls, with: .color(.white))
            g.stroke(way, with: .color(.blue), style: .init(lineWidth: 2.5, lineCap: .round, lineJoin: .round))
            g.fill(thin, with: .color(.yellow))
            if let here = review.path.last {
                g.fill(Path(ellipseIn: square(here, 16)), with: .color(.white))
                g.fill(Path(ellipseIn: square(here, 11)), with: .color(.blue))
            }
            for p in review.places {
                g.fill(Path(ellipseIn: square(p.at, 24)), with: .color(.yellow))
                g.draw(Text("\(p.id)").font(.system(size: 14, weight: .bold)).foregroundStyle(.black), at: at(p.at))
            }
        }
    }
}
