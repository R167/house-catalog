#if DEBUG
// A house that does not exist, for coretest/ and for the simulator, which has no LiDAR: boxes, and what a phone would measure in them.
import Foundation
import simd

struct InventedHouse {
    struct Box { var low: SIMD3<Float>, high: SIMD3<Float> }
    var boxes: [Box]
    var glass: [Box] = []                   // measured, but scattered

    /// 8 x 6 m. A large room on the left (x below 5); on the right a small one (z below 2.8) and one behind it, each with a door to the large one.
    static let house: InventedHouse = {
        func wall(_ x0: Float, _ z0: Float, _ x1: Float, _ z1: Float, _ y0: Float = 0, _ y1: Float = 2.4) -> Box { Box(low: [x0, y0, z0], high: [x1, y1, z1]) }
        return InventedHouse(boxes: [
            wall(-0.2, -0.2, 8.2, 6.2, -0.2, 0), wall(-0.2, -0.2, 8.2, 6.2, 2.4, 2.6),                                         // floor and ceiling
            wall(-0.1, 6, 8.1, 6.1), wall(-0.1, 0, 0, 6), wall(8, 0, 8.1, 6),
            wall(-0.1, -0.1, 1.5, 0), wall(3, -0.1, 8.1, 0), wall(1.5, -0.1, 3, 0, 0, 0.9), wall(1.5, -0.1, 3, 0, 2.1, 2.4),  // the window is in this one
            wall(5, 0, 5.1, 1), wall(5, 1.9, 5.1, 4), wall(5, 4.9, 5.1, 6), wall(5, 1, 5.1, 1.9, 2.05, 2.4), wall(5, 4, 5.1, 4.9, 2.05, 2.4),
            wall(5.1, 2.8, 8, 2.9),
            wall(0, 3.2, 0.9, 5.2, 0, 0.45), wall(0, 3.2, 0.25, 5.2, 0.45, 0.85), wall(1.7, 3.7, 2.4, 4.7, 0.36, 0.42),         // a sofa and a table
        ], glass: [wall(1.5, -0.05, 3, -0.04, 0.9, 2.1)])
    }()

    /// The first box on the way, in lengths of `d`.
    private static func hit(_ boxes: [Box], _ o: SIMD3<Float>, _ d: SIMD3<Float>) -> Float {
        var best = Float.infinity
        let inverse = 1 / d
        for b in boxes {
            let p = (b.low - o) * inverse, q = (b.high - o) * inverse, near = simd_min(p, q).max(), far = simd_max(p, q).min()
            if near <= far, near > 0.01, near < best { best = near }
        }
        return best
    }

    /// A phone held upright at `eye` that looks at `target`.
    static func camera(_ eye: SIMD3<Float>, _ target: SIMD3<Float>) -> simd_float4x4 {
        let back = simd_normalize(eye - target), right = simd_normalize(simd_cross([0, 1, 0], back)), up = simd_cross(back, right)
        return simd_float4x4(SIMD4(-up, 0), SIMD4(right, 0), SIMD4(back, 0), SIMD4(eye, 1))
    }
    static func lens(_ width: Int) -> simd_float3x3 {
        let f = Float(width) * 0.82
        return simd_float3x3(rows: [[f, 0, Float(width - 1) / 2], [0, f, Float(width * 3 / 4 - 1) / 2], [0, 0, 1]])
    }

    func depth(_ T: simd_float4x4, width: Int = 64) -> [Float] {
        let K = Self.lens(width), R = simd_float3x3(T.columns.0.xyz, T.columns.1.xyz, T.columns.2.xyz), o = T.columns.3.xyz
        return (0..<width * width * 3 / 4).map { i in
            let d = R * SIMD3((Float(i % width) - K[2][0]) / K[0][0], -(Float(i / width) - K[2][1]) / K[1][1], -1), wall = Self.hit(boxes, o, d), pane = Self.hit(glass, o, d)
            return pane < wall ? pane * (0.85 + 0.3 * abs(sin(Float(i) * 12.9898 + o.x * 78.233 + o.z * 37.719))) : wall
        }
    }

    func look(t: Double, _ eye: SIMD3<Float>, at target: SIMD3<Float>, turning: Float = 0.5) -> ScanReading {
        let T = Self.camera(eye, target)
        return ScanReading(t: t, T: T, K: Self.lens(64), width: 64, height: 48, depth: depth(T), confidence: .init(repeating: 2, count: 64 * 48), turning: turning, tracked: true)
    }

    /// Goes from place to place (x and z) at 0.8 m a second and looks about, up and down too.
    func walk(_ places: [SIMD2<Float>], from t0: Double = 0) -> [ScanReading] {
        var out: [ScanReading] = [], n = 0
        for (a, b) in zip(places, places.dropFirst()) {
            let steps = max(1, Int(simd_distance(a, b) / 0.16))
            for k in 0..<steps {
                let p = a + (b - a) * Float(k) / Float(steps), way = Float(n) * 0.13, down = 0.9 + 0.8 * sin(Float(n) * 0.45)
                out.append(look(t: t0 + Double(n) / 5, [p.x, 1.45, p.y], at: [p.x + 2 * cos(way), 1.45 - down, p.y + 2 * sin(way)]))
                n += 1
            }
        }
        return out
    }

    /// Stands at `eye` and looks from one place to another.
    func pan(_ eye: SIMD2<Float>, _ a: SIMD3<Float>, _ b: SIMD3<Float>, from t0: Double, looks: Int) -> [ScanReading] {
        (0..<looks).map { look(t: t0 + Double($0) / 5, [eye.x, 1.45, eye.y], at: a + (b - a) * Float($0) / Float(looks - 1) + [0, 0.5 * sin(Float($0)), 0]) }
    }

    /// All of the large room and the small one; the room behind is only looked into from its door, where it ends.
    func tour() -> [ScanReading] {
        let round: [SIMD2<Float>] = [[1, 1], [4, 1], [4, 5], [2.9, 5.2], [1.3, 5.4], [1.3, 2.6], [1, 1], [4.2, 1.4], [5.8, 1.4], [7.2, 0.8], [7.2, 2], [5.8, 1.6], [4.3, 1.5], [3.2, 2.6], [3.2, 4.4], [4.5, 4.4]]
        let all = walk(round) + pan([1.4, 4.2], [0, 0.9, 5.5], [0, 0.9, 2.5], from: 60, looks: 16)
        return all + pan([4.6, 4.4], [7, 0.9, 5.9], [7, 0.9, 3], from: 70, looks: 20)
    }
}
#endif
