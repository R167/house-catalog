// What to go back to, found once after Stop: at most three places, and the plan to show them on. Nothing here ends or delays a walk.
import Foundation
import simd

/// There is no "Step into this room": floor in sight through a door may be a room that somebody left out on purpose, the garden, or a mirror, and the
/// phone cannot tell. The walls of a room that was only half entered are named instead. All in metres on the plan, x to the right and y down, with what the phone looks at towards the top.
struct ScanReview: Equatable {
    struct Place: Equatable, Identifiable {
        enum Kind: Equatable { case wall, start }
        var id: Int                         // 1, 2, 3, the worst first and the start last
        var kind: Kind
        var at: SIMD2<Float>
        var cells: [SIMD2<Float>] = []      // along the wall, `cell` wide
        var text: String {
            switch kind { case .wall: "Walk along this wall"; case .start: "Return to where you started" }
        }
    }
    static let cell = Level.cell, wallCell = Level.fine
    var places: [Place]
    var floor: [SIMD2<Float>], walls: [SIMD2<Float>], path: [SIMD2<Float>]

    var title: String { places.count == 1 ? "1 place to go back to" : "\(places.count) places to go back to" }
    /// The corners of all that is drawn.
    var bounds: (low: SIMD2<Float>, high: SIMD2<Float>) {
        let all = floor + walls + path + places.flatMap(\.cells)
        return all.reduce((all.first ?? .zero, all.first ?? .zero)) { (simd_min($0.0, $1), simd_max($0.1, $1)) }
    }
}

extension ScanCoverage {
    private typealias Set = CaptureSettings.Feedback

    /// nil when nothing is thin: then Stop stops.
    func review() -> ScanReview? {
        guard let firstT, lastT - firstT >= Set.leastWalkSeconds, let level else { return nil }
        level.refreshAll()
        var places = thinWalls(level)
        guard !places.isEmpty else { return nil }
        let start = path[0]
        let far = level.holds(eye: start.y) && simd_distance(SIMD2(start.x, start.z), SIMD2(eye.x, eye.z)) > Set.awayMeters
        places = Array(places.prefix(Set.mostPlaces - (far ? 1 : 0)))
        if far { places.append(.init(id: 0, kind: .start, at: [start.x, start.z])) }

        // The plan, turned by quarters, so that ahead is up and the walls stay straight.
        let f = facing, k = abs(f.x) > abs(f.y) ? (f.x > 0 ? 1 : 3) : (f.y > 0 ? 2 : 0)
        func turned(_ p: SIMD2<Float>) -> SIMD2<Float> { switch k { case 1: [p.y, -p.x]; case 2: -p; case 3: [-p.y, p.x]; default: p } }
        for i in places.indices { places[i].id = i + 1; places[i].at = turned(places[i].at); places[i].cells = places[i].cells.map(turned) }
        return ScanReview(places: places, floor: level.floorCells.filter { level.share($0)! >= Set.passedShare }.map { turned(level.middle($0)) },
                          walls: level.wallCells.map { turned(level.middleOfWall($0)) },
                          path: path.filter { level.holds(eye: $0.y) }.map { turned([$0.x, $0.z]) } + [turned([eye.x, eye.z])])
    }

    /// Walls that stayed faint over a good length, though one can walk up to them: not those behind a sofa or a counter. The longest first.
    private func thinWalls(_ level: Level) -> [ScanReview.Place] {
        let cell = ScanReview.cell, open = level.reachable(within: 3)
        struct Column {
            var all = 0, thin = 0, at = SIMD2<Float>(), out = SIMD2<Float>()
            var middle: SIMD2<Float> { at / Float(all) }
            func before(_ meters: Float) -> SIMD2<Float> { middle + simd_normalize(out) * meters }
        }
        var columns: [SIMD3<Int32>: Column] = [:]           // along the wall, across it, and which way it faces
        for d in dots where d.shown && abs(d.out.y) < 0.3 && d.at.y > level.height + 0.3 && d.at.y < level.height + 2 {
            let alongX = abs(d.out.z) > abs(d.out.x), side: Int32 = alongX ? (d.out.z > 0 ? 0 : 1) : (d.out.x > 0 ? 2 : 3)
            let key = SIMD3(Int32((d.at.x / cell).rounded(.down)), Int32((d.at.z / cell).rounded(.down)), side)
            var c = columns[key] ?? Column()
            c.all += 1; c.thin += d.bright || d.close >= Set.closeReadings ? 0 : 1; c.at += [d.at.x, d.at.z]; c.out += [d.out.x, d.out.z]
            columns[key] = c
        }
        var left = columns.filter { _, c in
            guard c.all >= 3, c.thin * 10 >= c.all * 8 else { return false }
            return [Float(0.2), 0.4, 0.6].contains { open.contains(level.cell(at: c.before($0))) }
        }
        var out: [(length: Float, place: ScanReview.Place)] = []
        while let first = left.min(by: { ($0.key.z, $0.key.x, $0.key.y) < ($1.key.z, $1.key.x, $1.key.y) })?.key {
            var group: [(SIMD3<Int32>, Column)] = [], next = [first]
            while let k = next.popLast() {
                guard let c = left.removeValue(forKey: k) else { continue }
                group.append((k, c))
                // Two cells on along the wall, one across.
                let alongX = k.z < 2
                for a in Int32(-2)...2 { for b in Int32(-1)...1 { next.append(alongX ? k &+ [a, b, 0] : k &+ [b, a, 0]) } }
            }
            let at = group.map { $0.1.middle }, along: [Float] = first.z < 2 ? at.map(\.x) : at.map(\.y)
            let length = along.max()! - along.min()! + cell, middle = (along.max()! + along.min()!) / 2
            guard length >= Set.thinWallMeters, Float(group.count) * cell > 0.6 * length else { continue }
            let n = along.indices.min { a, b in abs(along[a] - middle) < abs(along[b] - middle) }!
            out.append((length, .init(id: 0, kind: .wall, at: group[n].1.before(0.35), cells: at)))
        }
        return out.sorted { $0.length > $1.length }.map(\.place)
    }
}

extension Level {
    func cell(at p: SIMD2<Float>) -> SIMD2<Int32> { [Int32((p.x / Self.cell).rounded(.down)), Int32((p.y / Self.cell).rounded(.down))] }

    /// Floor that was seen itself, so many metres at most from where the phone passed and with no wall and no gap on the way. What a mirror shows behind a basin is none.
    func reachable(within meters: Float) -> Swift.Set<SIMD2<Int32>> {
        var found = Swift.Set<SIMD2<Int32>>(), ground = found, edge: [SIMD2<Int32>] = []
        for c in floorCells {
            let k = cell(at: middle(c))
            if isGround(c) { ground.insert(k) }
            if isWalked(c) { found.insert(k); edge.append(k) }
        }
        for _ in 0..<Int(meters / Self.cell) {
            var next: [SIMD2<Int32>] = []
            for k in edge { for by in [SIMD2<Int32>(1, 0), [-1, 0], [0, 1], [0, -1]] { let n = k &+ by; if ground.contains(n), found.insert(n).inserted { next.append(n) } } }
            edge = next
        }
        return found.intersection(ground)           // near the path may also be a sofa
    }
}
