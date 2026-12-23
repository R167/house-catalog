// Pure geometry: no ARKit, so it also compiles on macOS for coretest/.
// Conventions are in the format description. Camera: +x right, +y up, -z forward, in the sensor-native landscape image.
// Pixels: (0,0) is the CENTER of the upper-left pixel, x right, y down. Depth is along the optical axis.
import Foundation
import simd

struct PinholeCamera {
    var K: simd_float3x3          // column-major simd, as ARKit gives it
    var T: simd_float4x4          // camera to world
    var width: Int
    var height: Int

    var origin: SIMD3<Float> { T.columns.3.xyz }
    var forward: SIMD3<Float> { -T.columns.2.xyz }
    var center: SIMD2<Float> { [Float(width - 1) / 2, Float(height - 1) / 2] }

    /// ARKit now and then gives a camera whose lens or place is no number. Nothing can be measured with it.
    var isUsable: Bool {
        let lens = K.rows.joined(), place = T.rows.joined()
        return width > 0 && height > 0 && lens.allSatisfy(\.isFinite) && place.allSatisfy(\.isFinite) && K[0][0] > 0 && K[1][1] > 0 && abs(T.determinant - 1) < 0.01
    }

    /// World point at `depth` metres along the optical axis behind pixel `px`.
    func unproject(_ px: SIMD2<Float>, depth: Float) -> SIMD3<Float> {
        let x = (px.x - K.columns.2.x) / K.columns.0.x * depth
        let y = (px.y - K.columns.2.y) / K.columns.1.y * depth
        return (T * SIMD4(x, -y, -depth, 1)).xyz
    }

    /// Unit world direction through pixel `px`.
    func ray(_ px: SIMD2<Float>) -> SIMD3<Float> { simd_normalize(unproject(px, depth: 1) - origin) }

    /// Pixel of a world point, or nil when it is behind the camera.
    func project(_ p: SIMD3<Float>) -> SIMD2<Float>? {
        let c = T.inverse * SIMD4(p, 1)
        guard c.z < -1e-6 else { return nil }
        return [K.columns.0.x * c.x / -c.z + K.columns.2.x, K.columns.1.y * -c.y / -c.z + K.columns.2.y]
    }

    /// The same camera sampled on another grid with the same field of view (image to depth map).
    func resampled(width w: Int, height h: Int) -> PinholeCamera {
        let sx = Float(w) / Float(width), sy = Float(h) / Float(height)
        var k = K
        k.columns.0.x *= sx
        k.columns.1.y *= sy
        k.columns.2.x = (K.columns.2.x + 0.5) * sx - 0.5
        k.columns.2.y = (K.columns.2.y + 0.5) * sy - 0.5
        return PinholeCamera(K: k, T: T, width: w, height: h)
    }

    /// World up expressed in camera axes.
    var upInCamera: SIMD3<Float> { [T.columns.0.y, T.columns.1.y, T.columns.2.y] }

    /// Clockwise degrees to rotate the native image by so that up is up: 0, 90 (portrait), 180 or 270.
    var uprightClockwiseDegrees: Int {
        let up = upInCamera
        if abs(up.y) >= abs(up.x) { return up.y >= 0 ? 0 : 180 }
        return up.x < 0 ? 90 : 270
    }
}

struct DepthGrid {
    var values: [Float]           // metres, row-major, width * height
    var confidence: [UInt8]       // 0 low, 1 medium, 2 high; empty if absent
    var camera: PinholeCamera     // already on the depth grid

    func at(_ x: Int, _ y: Int) -> Float? {
        guard x >= 0, y >= 0, x < camera.width, y < camera.height else { return nil }
        let i = y * camera.width + x
        let d = values[i]
        guard d.isFinite, d > CaptureSettings.Depth.nearestMeters else { return nil }
        if !confidence.isEmpty, confidence[i] == 0 { return nil }
        return d
    }

    struct Surface { var position: SIMD3<Float>; var normal: SIMD3<Float>; var distance: Float }

    /// Where the ray through `px` meets the surface the depth map shows there.
    func surface(at px: SIMD2<Float>, radius: Int = 4) -> Surface? {
        let cx = Int(px.x.rounded()), cy = Int(px.y.rounded())
        var near: [Float] = []
        for y in cy - 1...cy + 1 { for x in cx - 1...cx + 1 { if let d = at(x, y) { near.append(d) } } }
        guard near.count >= 3 else { return nil }
        let mid = near.sorted()[near.count / 2]
        let band = max(CaptureSettings.Depth.surfaceMeters, CaptureSettings.Depth.surfaceShare * mid)
        func point(_ x: Int, _ y: Int) -> SIMD3<Float>? {
            guard let d = at(x, y), abs(d - mid) < band else { return nil }
            return camera.unproject([Float(x), Float(y)], depth: d)
        }
        var normal = SIMD3<Float>(), sum = SIMD3<Float>(), n: Float = 0, seen: Float = 0
        for y in cy - radius...cy + radius {
            for x in cx - radius...cx + radius {
                if at(x, y) != nil { seen += 1 }
                guard let p = point(x, y) else { continue }
                sum += p; n += 1
                if let r = point(x + 3, y), let b = point(x, y + 3) { normal += simd_cross(b - p, r - p) }
            }
        }
        // Depth on glass and mirrors is scattered: better no hit here, and let the mesh or a plane answer.
        guard n >= 3, n > CaptureSettings.Depth.agreeingShare * seen else { return nil }
        let origin = camera.origin, dir = camera.ray(px)
        guard simd_length(normal) > 1e-9 else {
            let p = camera.unproject(px, depth: mid)
            return Surface(position: p, normal: -dir, distance: simd_distance(p, origin))
        }
        normal = simd_normalize(normal)
        if simd_dot(normal, dir) > 0 { normal = -normal }
        let denom = simd_dot(normal, dir)
        var distance = simd_dot(normal, sum / n - origin) / denom
        // A grazing surface makes the intersection unstable: use the measured depth there.
        if abs(denom) < 0.1 || !distance.isFinite || abs(distance - mid) > 2 * band + 0.3 * mid {
            distance = simd_distance(camera.unproject(px, depth: mid), origin)
        }
        return Surface(position: origin + dir * distance, normal: normal, distance: distance)
    }
}

enum Geometry {
    /// Distance along a ray to a triangle, either side.
    static func intersect(origin o: SIMD3<Float>, direction d: SIMD3<Float>,
                          _ a: SIMD3<Float>, _ b: SIMD3<Float>, _ c: SIMD3<Float>) -> Float? {
        let e1 = b - a, e2 = c - a, p = simd_cross(d, e2), det = simd_dot(e1, p)
        guard abs(det) > 1e-12 else { return nil }
        let s = o - a, u = simd_dot(s, p) / det
        guard u >= 0, u <= 1 else { return nil }
        let q = simd_cross(s, e1), v = simd_dot(d, q) / det
        guard v >= 0, u + v <= 1 else { return nil }
        let t = simd_dot(e2, q) / det
        return t > 1e-4 ? t : nil
    }

    static func angle(_ a: simd_float4x4, _ b: simd_float4x4) -> Float {
        let trace = simd_dot(a.columns.0.xyz, b.columns.0.xyz) + simd_dot(a.columns.1.xyz, b.columns.1.xyz)
            + simd_dot(a.columns.2.xyz, b.columns.2.xyz)
        return acos(min(1, max(-1, (trace - 1) / 2)))
    }

    static func distance(_ a: simd_float4x4, _ b: simd_float4x4) -> Float {
        simd_distance(a.columns.3.xyz, b.columns.3.xyz)
    }
}

extension SIMD4 where Scalar == Float { var xyz: SIMD3<Float> { [x, y, z] } }
extension SIMD3 where Scalar == Float { var list: [Float] { [x, y, z] } }
extension SIMD2 where Scalar == Float { var list: [Float] { [x, y] } }
// Written as nested ROWS, so numpy's array(T) @ p works without a transpose.
extension simd_float4x4 { var isFinite: Bool { rows.joined().allSatisfy(\.isFinite) } }
extension simd_float4x4 { var rows: [[Float]] { (0..<4).map { r in (0..<4).map { c in self[c][r] } } } }
extension simd_float3x3 { var rows: [[Float]] { (0..<3).map { r in (0..<3).map { c in self[c][r] } } } }
