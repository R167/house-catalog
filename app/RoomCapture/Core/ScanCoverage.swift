// What of a place a walk has scanned well, worked out from depth and path alone while it is recorded. No ARKit and no screen, so coretest/ can check it.
//
// A dot sits on every 20 cm of a surface. It is faint once it was seen, and bright when it was read often enough from close by, or read often enough AND
// the phone passed near most of the floor in sight around it, with walls in the way of both. So a room that was only looked into through its door stays
// faint, and in a large room it is enough to go up to things: nobody walks over most of its floor. Bright never goes back.
import Foundation
import simd

/// One look of the phone: every fourth point of a depth map, and where the phone was.
struct ScanReading {
    var t: Double
    var T: simd_float4x4
    var K: simd_float3x3                    // for these points, not for the whole map
    var width: Int
    var height: Int
    var depth: [Float]                      // metres; 0 or no number: none
    var confidence: [UInt8]
    var turning: Float                      // radians a second
    var tracked: Bool
    var windows: [ScanWindow] = []
}

extension ScanReading {
    /// From a depth map in memory (Float32 metres, and UInt8), of which it keeps nothing. `camera` is that of the map.
    init?(t: Double, camera: PinholeCamera, depth: UnsafeRawPointer, bytesPerRow: Int, confidence: UnsafeRawPointer, confidenceBytesPerRow: Int, turning: Float, tracked: Bool, windows: [ScanWindow] = []) {
        let n = CaptureSettings.Feedback.everyPoint, first = n / 2, w = camera.width / n, h = camera.height / n
        guard w > 2, h > 2 else { return nil }
        var K = camera.K
        K[0][0] /= Float(n); K[1][1] /= Float(n)
        K[2][0] = (K[2][0] - Float(first)) / Float(n); K[2][1] = (K[2][1] - Float(first)) / Float(n)
        var values: [Float] = [], sure: [UInt8] = []
        values.reserveCapacity(w * h); sure.reserveCapacity(w * h)
        for y in 0..<h {
            let a = depth + (first + y * n) * bytesPerRow, b = confidence + (first + y * n) * confidenceBytesPerRow
            for x in 0..<w { values.append(a.load(fromByteOffset: (first + x * n) * 4, as: Float.self)); sure.append(b.load(fromByteOffset: first + x * n, as: UInt8.self)) }
        }
        self.init(t: t, T: camera.T, K: K, width: w, height: h, depth: values, confidence: sure, turning: turning, tracked: tracked, windows: windows)
    }
}

/// A pane that ARKit took for a window: x and z of `T` lie in it, `T` is its middle.
struct ScanWindow {
    var T: simd_float4x4
    var width: Float
    var height: Float

    /// Whether the way from `a` to `b` ends on the pane or goes through it.
    func covers(_ a: SIMD3<Float>, _ b: SIMD3<Float>) -> Bool {
        let n = T.columns.1.xyz, c = T.columns.3.xyz, da = simd_dot(a - c, n), db = simd_dot(b - c, n)
        guard da * db < 0 || abs(db) < 0.1, abs(da - db) > 1e-4 else { return false }
        let p = a + (b - a) * min(1, max(0, da / (da - db))) - c
        return abs(simd_dot(p, T.columns.0.xyz)) < width / 2 && abs(simd_dot(p, T.columns.2.xyz)) < height / 2
    }
}

/// Use it from one queue only. Its memory has an upper limit: see `mostDots` and `levelMeters`.
final class ScanCoverage {
    private typealias Set = CaptureSettings.Feedback
    private static let cell = Set.dotMeters, fine = Set.dotMeters / 2        // of dots and floor; of walls

    /// In the frame of the grid: the world, turned about its vertical so that most walls lie along the axes.
    struct Dot {
        var at: SIMD3<Float>
        var out: SIMD3<Float>               // the way the surface faces
        var key: UInt64
        var readings: UInt8 = 0
        var close: UInt8 = 0                // of them, those from `closeMeters` or less
        var bright = false
        var gone = false                    // on a window
        var last: UInt32 = 0
        var shown: Bool { !gone && readings >= CaptureSettings.Feedback.faintReadings }
    }

    private let mostDots: Int
    init(mostDots: Int = CaptureSettings.Feedback.mostDots) { self.mostDots = mostDots }

    private(set) var dots: [Dot] = []
    private var index: [UInt64: Int32] = [:]
    private(set) var levels: [Level] = []
    private(set) var path: [SIMD3<Float>] = []
    private var pathEvery: Float = 0.15
    private var turn: Float = 0             // from the world to the grid, radians
    /// The first looks are worked through: before that there is no dot, whatever the phone looks at.
    private(set) var settled = false
    /// Part of the walk is gone from memory: a level, or what lies far away.
    private(set) var forgot = false
    private var held: [ScanReading] = [], walls = SIMD2<Float>()
    private var carried: Float = 1.5, newFloor: SIMD3<Float>?       // the height of the phone over the floor, and where another floor was first seen
    private var floor = FloorFinder(), stepped: UInt32 = 0, sweep = 0
    private var panes: [ScanWindow] = []
    private(set) var firstT: Double?, lastT = 0.0
    private(set) var eye = SIMD3<Float>(), facing = SIMD2<Float>(0, -1)

    // One look, kept to spare the memory allocator.
    private var points: [SIMD3<Float>] = [], normals: [SIMD3<Float>] = [], kinds: [UInt8] = []       // 0 none, 1 a point, 2 one that lies flat among its neighbours

    // MARK: every look

    func take(_ r: ScanReading) {
        // Nothing that is worked out from a look may end the app: no number that is none, or too large for an Int.
        guard r.tracked, r.T.isFinite, r.T.rows.joined().allSatisfy({ abs($0) < 10_000 }), simd_reduce_max(abs(r.T.columns.0) + abs(r.T.columns.1) + abs(r.T.columns.2)) < 4,
              r.K[0][0] > 0, r.K[1][1] > 0, r.width > 2, r.height > 2, r.depth.count == r.width * r.height, r.confidence.count == r.depth.count else { return }
        guard !settled else { return work(r) }
        // The first looks wait until it is known which way the walls run and where the floor is.
        held.append(r)
        if r.turning < Set.mostRadiansPerSecond {
            read(r)
            for i in points.indices where kinds[i] == 2 && abs(normals[i].y) < 0.2 {
                let a = 4 * atan2(normals[i].z, normals[i].x)
                walls += [cos(a), sin(a)]
            }
            floor.look(points, normals, kinds, eye: r.T.columns.3.y)
        }
        guard simd_length(walls) > 3000 && floor.found != nil || held.count >= 25 else { return }
        if simd_length(walls) > 1 { turn = atan2(walls.y, walls.x) / 4 }
        settled = true
        if let f = floor.found { carried = r.T.columns.3.y - f; levels.append(Level(height: f, around: grid(r.T.columns.3.xyz))) }
        for h in held { work(h) }
        held = []
    }

    private func work(_ r: ScanReading) {
        stepped += 1
        (firstT, lastT) = (firstT ?? r.t, r.t)
        eye = grid(r.T.columns.3.xyz)
        // Where the camera looks; straight down it is the top of the phone that points ahead.
        let look = grid(-r.T.columns.2.xyz), top = grid(-r.T.columns.0.xyz), ahead = abs(look.y) < 0.9 ? look : top
        if hypot(ahead.x, ahead.z) > 0.1 { facing = simd_normalize([ahead.x, ahead.z]) }
        walk()
        if r.turning < Set.mostRadiansPerSecond {
            read(r)
            floor.look(points, normals, kinds, eye: r.T.columns.3.y)
            findLevel()
            for w in r.windows where panes.count < 64 && !panes.contains(where: { simd_distance($0.T.columns.3.xyz, w.T.columns.3.xyz) < 0.1 && $0.width >= w.width - 0.05 && $0.height >= w.height - 0.05 }) { panes.append(w) }
            leaveOutWindows(r)
            for i in points.indices where kinds[i] != 0 { points[i] = grid(points[i]); if kinds[i] == 2 { normals[i] = grid(normals[i]) } }
            for l in levels where l.holds(eye: eye.y) { l.add(points, kinds, eye: eye) }
            place(r)
        }
        for l in levels where l.holds(eye: eye.y) { l.refresh(around: eye, most: 120) }
        for _ in 0..<min(400, dots.count) {
            sweep = (sweep + 1) % dots.count
            judge(sweep)
            if dots[sweep].shown, onWindow(dots[sweep]) { dots[sweep].gone = true }
        }
    }

    /// The points of a look in the world, and how the surface lies there.
    private func read(_ r: ScanReading) {
        let n = r.width * r.height, w = r.width
        if points.count != n { points = .init(repeating: .zero, count: n); normals = points; kinds = .init(repeating: 0, count: n) }
        let R = simd_float3x3(r.T.columns.0.xyz, r.T.columns.1.xyz, r.T.columns.2.xyz), o = r.T.columns.3.xyz, fx = r.K[0][0], fy = r.K[1][1], cx = r.K[2][0], cy = r.K[2][1]
        for y in 0..<r.height {
            for x in 0..<w {
                let i = y * w + x, z = r.depth[i]
                kinds[i] = z.isFinite && z > 0.15 && z < Set.reachMeters && r.confidence[i] >= Set.leastConfidence ? 1 : 0
                if kinds[i] != 0 {
                    points[i] = R * SIMD3((Float(x) - cx) / fx * z, -(Float(y) - cy) / fy * z, -z) + o
                    if !(simd_distance(points[i], o) < 4 * Set.reachMeters) { kinds[i] = 0 }        // also when it is no number
                }
            }
        }
        for y in 1..<r.height - 1 {
            for x in 1..<w - 1 {
                let i = y * w + x
                guard kinds[i] != 0, kinds[i - 1] != 0, kinds[i + 1] != 0, kinds[i - w] != 0, kinds[i + w] != 0 else { continue }
                // Along a line of the picture, 1 / depth of a plane rises evenly.
                let z = r.depth[i], v = 2 / z, most = Set.flatMeters + Set.flatShare * z
                guard abs(1 / r.depth[i - 1] + 1 / r.depth[i + 1] - v) * z * z < most, abs(1 / r.depth[i - w] + 1 / r.depth[i + w] - v) * z * z < most else { continue }
                var m = simd_cross(points[i + w] - points[i - w], points[i + 1] - points[i - 1])
                let l = simd_length(m)
                guard l > 1e-8 else { continue }
                m /= l
                normals[i] = simd_dot(m, points[i] - o) > 0 ? -m : m
                kinds[i] = 2
            }
        }
    }

    /// What is seen through a window lies outside, and is no part of the walk.
    private func leaveOutWindows(_ r: ScanReading) {
        let o = r.T.columns.3.xyz
        for p in panes where simd_distance(p.T.columns.3.xyz, o) < Set.reachMeters + 2 {
            for i in points.indices where kinds[i] != 0 && p.covers(o, points[i]) { kinds[i] = 0 }
        }
    }

    private func onWindow(_ d: Dot) -> Bool {
        guard !panes.isEmpty else { return false }
        let p = world(d.at), out = world(d.out)
        return panes.contains { $0.covers(p + out * 0.3, p) }
    }

    // MARK: dots

    private func place(_ r: ScanReading) {
        let cell = Self.cell, focal = r.K[0][0]
        for i in points.indices where kinds[i] == 2 {
            let p = points[i], n = normals[i], a = abs(n)
            guard n.y > -0.7 else { continue }                              // a ceiling, or something from below
            let axis = a.y >= a.x && a.y >= a.z ? 1 : a.x >= a.z ? 0 : 2, (u, v) = axis == 0 ? (1, 2) : axis == 1 ? (0, 2) : (0, 1)
            let cu = (p[u] / cell).rounded(.down), cv = (p[v] / cell).rounded(.down), du = (cu + 0.5) * cell - p[u], dv = (cv + 0.5) * cell - p[v]
            let away = simd_distance(p, eye), near = min(0.1, max(0.05, away / focal / max(0.3, abs(simd_dot(n, (p - eye) / away)))))
            let w = p[axis] - (n[u] * du + n[v] * dv) / n[axis], k = (w / cell).rounded(.down), side = n[axis] > 0 ? 1 : 0
            guard abs(cu) < 30_000, abs(cv) < 30_000, abs(k) < 30_000 else { continue }
            func key(_ k: Float) -> UInt64 {
                UInt64(axis * 2 + side) << 48 | UInt64(Int(cu) + 32768) << 32 | UInt64(Int(cv) + 32768) << 16 | UInt64(Int(k) + 32768)
            }
            // A surface on the border between two layers of cells has one dot, not two.
            var at = index[key(k)]
            if at == nil, let j = index[key(w / cell - k < 0.5 ? k - 1 : k + 1)], abs(dots[Int(j)].at[axis] - w) < cell / 2 { at = j }
            if let at {
                let j = Int(at)
                guard dots[j].last != stepped else { continue }
                dots[j].last = stepped
                if dots[j].readings < 255 { dots[j].readings += 1 }
                if away < Set.closeMeters, dots[j].close < 255 { dots[j].close += 1 }
                if dots[j].readings <= Set.faintReadings { dots[j].at[axis] += (w - dots[j].at[axis]) / Float(dots[j].readings) }       // it stands still once it shows
                judge(j)
            } else if abs(du) < near, abs(dv) < near {      // only next to a point, else dots would float beside the edge of a table
                if dots.count >= mostDots { forget() }
                var q = p
                (q[u], q[v], q[axis]) = (p[u] + du, p[v] + dv, w)
                index[key(k)] = Int32(dots.count)
                dots.append(Dot(at: q, out: n, key: key(k), readings: 1, close: away < Set.closeMeters ? 1 : 0, last: stepped))
            }
        }
    }

    private func judge(_ j: Int) {
        let d = dots[j]
        guard !d.bright, !d.gone, Int(d.readings) >= Set.readings else { return }
        if Int(d.close) < Set.readings {
            guard let l = level(of: d.at), let s = l.share(near: d.at + d.out * 0.15, facing: d.out), s >= Set.passedShare else { return }
        }
        dots[j].bright = true
    }

    /// The farthest quarter.
    private func forget() {
        forgot = true
        let far = dots.map { simd_distance_squared($0.at, eye) }, limit = far.sorted()[dots.count * 3 / 4]
        dots = zip(dots, far).filter { $1 < limit }.map(\.0)
        index = Dictionary(dots.enumerated().map { ($1.key, Int32($0)) }, uniquingKeysWith: { a, _ in a })
        sweep = 0
    }

    /// For the screen: place in the world, and 1 for bright or 0 for faint.
    func drawn() -> [SIMD4<Float>] {
        var out: [SIMD4<Float>] = [], reach = Set.drawnMeters
        repeat {
            out.removeAll(keepingCapacity: true)
            for d in dots where d.shown && simd_distance_squared(d.at, eye) < reach * reach { out.append(SIMD4(world(d.at), d.bright ? 1 : 0)) }
            reach *= 0.85
        } while out.count > Set.mostDrawn
        return out
    }

    /// Every dot that shows, as in `drawn`.
    func all() -> [SIMD4<Float>] { dots.filter(\.shown).map { SIMD4(world($0.at), $0.bright ? 1 : 0) } }

    var counts: (shown: Int, bright: Int) { dots.reduce(into: (0, 0)) { if $1.shown { $0.0 += 1; $0.1 += $1.bright ? 1 : 0 } } }

    // MARK: path and levels

    private func walk() {
        if let last = path.last, simd_distance(last, eye) < pathEvery { return }
        path.append(eye)
        for l in levels where l.holds(eye: eye.y) { if l.move(to: eye) { forgot = true }; l.pass(eye) }
        // Only the map after Stop draws it: a very long one gets coarser.
        if path.count > 8000 { path = path.enumerated().filter { $0.offset % 2 == 0 }.map(\.element); pathEvery *= 2 }
    }

    private func findLevel() {
        guard let f = floor.found else { newFloor = nil; return }
        if let l = levels.first(where: { abs($0.height - f) < 0.7 }) {
            l.height = min(l.height, f)             // it was a bed that was taken for the floor
            carried += 0.05 * (eye.y - f - carried); newFloor = nil
            return
        }
        // Another one, and no table and no step of the stairs: the phone is carried as high above it as above the others, and walks on it.
        if !levels.isEmpty {
            if abs((newFloor?.y ?? .infinity) - f) > 0.1 { newFloor = [eye.x, f, eye.z] }
            guard abs(eye.y - f - carried) < 0.45, simd_distance(SIMD2(eye.x, eye.z), SIMD2(newFloor!.x, newFloor!.z)) > 1 else { return }
        } else { carried = eye.y - f }
        if levels.count >= Set.mostLevels { forgot = true; levels.remove(at: levels.indices.max { abs(levels[$0].height - f) < abs(levels[$1].height - f) }!) }
        let l = Level(height: f, around: eye)
        for p in path.suffix(100) where l.holds(eye: p.y) { l.pass(p) }
        levels.append(l)
    }

    /// The highest floor that is not above it.
    private func level(of p: SIMD3<Float>) -> Level? {
        var best: Level?
        for l in levels where p.y > l.height - 0.4 && p.y < l.height + 2.8 && l.height > best?.height ?? -.infinity { best = l }
        return best
    }
    var level: Level? { levels.filter { $0.holds(eye: eye.y) }.max { $0.height < $1.height } }

    private func grid(_ p: SIMD3<Float>) -> SIMD3<Float> { let c = cos(turn), s = sin(turn); return [c * p.x + s * p.z, p.y, c * p.z - s * p.x] }
    private func world(_ p: SIMD3<Float>) -> SIMD3<Float> { let c = cos(turn), s = sin(turn); return [c * p.x - s * p.z, p.y, c * p.z + s * p.x] }
    var turned: Float { turn }
}

/// The height of the floor that somebody walks on: the lowest level surface that is seen again and again, at the height below the phone where a floor can be.
struct FloorFinder {
    private var bins = [Float](repeating: 0, count: 400), base: Int?      // 5 cm each
    private var same = 0, last: Float = 0
    /// The world's y, once it was the same for two seconds; on stairs there is none.
    private(set) var found: Float?

    mutating func look(_ points: [SIMD3<Float>], _ normals: [SIMD3<Float>], _ kinds: [UInt8], eye: Float) {
        // The bins lie around the phone. Upstairs, or up a hill, they start again.
        let here = Int((eye / 0.05).rounded()) - 200, b = base.map { abs($0 - here) <= 80 ? $0 : here } ?? here
        if b != base { bins = .init(repeating: 0, count: bins.count); (base, same, found) = (b, 0, nil) }
        for i in bins.indices { bins[i] *= 0.9 }
        for i in points.indices where kinds[i] == 2 && normals[i].y > 0.95 && points[i].y < eye - 0.8 && points[i].y > eye - 2.35 {
            let j = Int((points[i].y / 0.05).rounded()) - b
            if bins.indices.contains(j) { bins[j] += 1 }
        }
        let reach = (Int((eye - 2.4) / 0.05) - b..<Int((eye - 0.7) / 0.05) - b).clamped(to: 1..<bins.count - 1)
        guard let most = reach.map({ bins[$0 - 1] + bins[$0] + bins[$0 + 1] }).max(), most > 100,
              var j = reach.first(where: { bins[$0 - 1] + bins[$0] + bins[$0 + 1] > max(100, most / 4) }) else { (same, found) = (0, nil); return }
        while j + 1 < reach.upperBound, bins[j + 1] > bins[j] { j += 1 }
        let sum = bins[j - 1] + bins[j] + bins[j + 1], y = (Float(j + b) + (bins[j + 1] - bins[j - 1]) / sum) * 0.05
        same = abs(y - last) < 0.08 ? same + 1 : 0
        if same == 0 { last = y }
        found = same >= 8 ? y : nil
    }
}

/// The plan of one level: where walls stand, which floor can be seen, and where the phone passed. x and y of a cell are x and z of the grid.
final class Level {
    private typealias Set = CaptureSettings.Feedback
    static let fine = Set.dotMeters / 2, cell = Set.dotMeters
    static let half = Int((Set.levelMeters / Set.dotMeters).rounded()), side = half * 2        // cells of 20 cm, and of 10

    var height: Float
    private(set) var lo: SIMD2<Int>                                 // the first cell of 20 cm
    private var bands: [[UInt8]]                                    // points between 1.2 and 1.95 m, where few pieces of furniture are
    private var free: [UInt8]                                       // looks that went over it
    private(set) var wall: [Bool]
    private var passed: [Int32], passes: [SIMD2<Float>] = []        // where in a cell the phone came by first
    private var walked: [Bool], shares: [UInt8]    // 255: no floor in sight
    private var cursor = 0

    init(height: Float, around p: SIMD3<Float>) {
        self.height = height
        lo = Self.corner(p)
        bands = .init(repeating: .init(repeating: 0, count: Self.side * Self.side), count: 3)
        free = bands[0]
        wall = .init(repeating: false, count: Self.side * Self.side)
        passed = .init(repeating: -1, count: Self.half * Self.half)
        walked = .init(repeating: false, count: Self.half * Self.half)
        shares = .init(repeating: 255, count: Self.half * Self.half)
    }

    private static func corner(_ p: SIMD3<Float>) -> SIMD2<Int> { [Int((p.x / cell).rounded(.down)) - half / 2, Int((p.z / cell).rounded(.down)) - half / 2] }
    func holds(eye y: Float) -> Bool { y > height + 0.3 && y < height + 2.4 }

    /// Keeps the phone well inside of what is remembered; what then lies outside is forgotten. Whether the phone had been there.
    func move(to p: SIMD3<Float>) -> Bool {
        let c = Self.corner(p) &- lo
        guard max(abs(c.x), abs(c.y)) > Self.half / 2 - Int(8 / Self.cell) else { return false }
        func moved<T>(_ a: [T], _ n: Int, _ by: SIMD2<Int>, _ none: T) -> [T] {
            var out = [T](repeating: none, count: n * n)
            for y in max(0, -by.y)..<max(max(0, -by.y), min(n, n - by.y)) { for x in max(0, -by.x)..<max(max(0, -by.x), min(n, n - by.x)) { out[y * n + x] = a[(y + by.y) * n + x + by.x] } }
            return out
        }
        for i in 0..<3 { bands[i] = moved(bands[i], Self.side, c &* 2, 0) }
        free = moved(free, Self.side, c &* 2, 0); wall = moved(wall, Self.side, c &* 2, false)
        passed = moved(passed, Self.half, c, -1); walked = moved(walked, Self.half, c, false); shares = moved(shares, Self.half, c, 255)
        lo = lo &+ c
        let old = passes
        passes = []
        for i in passed.indices where passed[i] >= 0 { passes.append(old[Int(passed[i])]); passed[i] = Int32(passes.count - 1) }
        return passes.count < old.count
    }

    private func fine(_ x: Float, _ z: Float) -> Int? {
        let i = Int((x / Self.fine).rounded(.down)) - 2 * lo.x, j = Int((z / Self.fine).rounded(.down)) - 2 * lo.y
        return i >= 0 && j >= 0 && i < Self.side && j < Self.side ? j * Self.side + i : nil
    }
    private func coarse(_ x: Float, _ z: Float) -> Int? {
        let i = Int((x / Self.cell).rounded(.down)) - lo.x, j = Int((z / Self.cell).rounded(.down)) - lo.y
        return i >= 0 && j >= 0 && i < Self.half && j < Self.half ? j * Self.half + i : nil
    }
    func middle(_ c: Int) -> SIMD2<Float> { [(Float(c % Self.half + lo.x) + 0.5) * Self.cell, (Float(c / Self.half + lo.y) + 0.5) * Self.cell] }

    func pass(_ p: SIMD3<Float>) {
        guard let c = coarse(p.x, p.z), passed[c] < 0 else { return }
        passed[c] = Int32(passes.count)
        passes.append([p.x, p.z])
    }

    func add(_ points: [SIMD3<Float>], _ kinds: [UInt8], eye: SIMD3<Float>) {
        for i in points.indices where kinds[i] != 0 {
            let p = points[i], h = p.y - height
            guard h > 1.2, h < 1.95, let c = fine(p.x, p.z) else { continue }
            let b = min(2, Int((h - 1.2) / 0.25))
            guard bands[b][c] < 3 else { continue }
            bands[b][c] += 1
            // Lettering, lamps and leaves are seldom as tall as two of the three.
            if !wall[c], (bands[0][c] >= 3 ? 1 : 0) + (bands[1][c] >= 3 ? 1 : 0) + (bands[2][c] >= 3 ? 1 : 0) >= 2 { wall[c] = true }
        }
        for i in stride(from: 0, to: points.count, by: 5) where kinds[i] != 0 {
            let d = SIMD2(points[i].x - eye.x, points[i].z - eye.z), l = simd_length(d)
            guard l > 0.15 else { continue }
            let step = d / l * Self.fine
            var p = SIMD2(eye.x, eye.z)
            for _ in 0..<Int(((l - 0.15) / Self.fine).rounded(.up)) {
                if let c = fine(p.x, p.y), free[c] < 3 { free[c] += 1 }
                p += step
            }
        }
    }

    /// Whether no wall is between two places of the plan.
    func clear(_ a: SIMD2<Float>, _ b: SIMD2<Float>) -> Bool {
        // In cells of the plan. This runs a hundred thousand times a second.
        let low = SIMD2(Float(2 * lo.x), Float(2 * lo.y)), from = a / Self.fine - low, way = (b - a) / Self.fine
        let n = max(1, Int(simd_length(way).rounded(.up))), step = way / Float(n), side = Self.side, most = Float(Self.side)
        var p = from + step / 2
        for _ in 0..<n {
            if p.x >= 0, p.y >= 0, p.x < most, p.y < most, wall[Int(p.y) * side + Int(p.x)] { return false }
            p += step
        }
        return true
    }

    /// Whether the middle of this cell is floor that a look went over.
    func isFree(_ c: Int) -> Bool {
        let x = c % Self.half * 2, y = c / Self.half * 2, i = y * Self.side + x
        var n = 0
        for k in [i, i + 1, i + Self.side, i + Self.side + 1] where free[k] >= 3 && !wall[k] { n += 1 }
        return n >= 3
    }
    func passed(near c: Int, within meters: Float) -> Bool {
        let m = middle(c)
        return Self.wide.contains { by, _ in other(c, by).map { passed[$0] >= 0 && simd_distance(passes[Int(passed[$0])], m) < meters && clear(m, passes[Int(passed[$0])]) } == true }
    }

    private static func ring(_ r: Float) -> [(SIMD2<Int>, Float)] {
        let n = Int((r / cell).rounded(.up))
        return (-n...n).flatMap { y in (-n...n).map { x in (SIMD2(x, y), hypot(Float(x), Float(y)) * cell) } }.filter { $0.1 <= r }.sorted { $0.1 < $1.1 }
    }
    /// Of the floor around, every other cell is enough.
    private static let near = ring(Set.passedMeters + cell), wide = ring(Set.doneMeters + cell), around = ring(Set.aroundMeters).filter { ($0.0.x + $0.0.y) % 2 == 0 }, beside = ring(2.5 * cell)
    private func other(_ c: Int, _ by: SIMD2<Int>) -> Int? {
        let x = c % Self.half + by.x, y = c / Self.half + by.y
        return x >= 0 && y >= 0 && x < Self.half && y < Self.half ? y * Self.half + x : nil
    }

    private func findWalked(_ c: Int) {
        let m = middle(c)
        walked[c] = Self.near.contains { by, _ in
            guard let o = other(c, by), passed[o] >= 0 else { return false }
            let p = passes[Int(passed[o])]
            return simd_distance(p, m) < Set.passedMeters && clear(m, p)
        }
    }
    private func findShare(_ c: Int) {
        let m = middle(c)
        var all = 0, yes = 0
        for (by, _) in Self.around {
            guard let o = other(c, by), isFree(o), clear(m, middle(o)) else { continue }
            all += 1
            if walked[o] { yes += 1 }
        }
        shares[c] = all == 0 ? 255 : UInt8(yes * 100 / all)
    }

    /// Goes round the floor near the phone, some of it each time.
    func refresh(around p: SIMD3<Float>, most: Int) {
        let n = Int(6 / Self.cell), side = 2 * n
        guard let here = coarse(p.x, p.z) else { return }
        var left = most
        for _ in 0..<side * side {
            cursor = (cursor + 1) % (side * side)
            guard let c = other(here, [cursor % side - n, cursor / side - n]) else { continue }
            guard isFree(c) else { shares[c] = 255; continue }
            findWalked(c); findShare(c)
            left -= 1
            if left == 0 { return }
        }
    }

    /// How much of the floor around here the phone passed, 0 to 1. nil where no floor is in sight.
    func share(near p: SIMD3<Float>, facing out: SIMD3<Float>) -> Float? {
        guard let c = coarse(p.x, p.z) else { return nil }
        let at = SIMD2(p.x, p.z), front = SIMD2(out.x, out.z), upright = simd_length(front) > 0.5
        for (by, _) in Self.beside {
            guard let o = other(c, by), shares[o] != 255 else { continue }
            // Not the floor of the next room, behind the wall.
            if upright ? simd_dot(middle(o) - at, front) > -0.05 : clear(at, middle(o)) { return Float(shares[o]) / 100 }
        }
        return nil
    }
}
