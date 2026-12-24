// The walk from above, made once after Stop, for the person to look at and say whether a room is missing. The app draws no conclusion from it.
import Foundation
import simd

/// In metres, x to the right and y down, turned so that the walls run straight. The long side is upright, and of the two ways that leaves, what the phone looks at is ahead.
struct ScanMap: Equatable {
    struct Line: Equatable { var a: SIMD2<Float>, b: SIMD2<Float> }
    struct Floor: Equatable {
        var done: [SIMD2<Float>] = [], seen: [SIMD2<Float>] = []        // middles of squares of `cell`: the phone passed near them, or saw them from farther away
        var walls: [Line] = []
        var path: [[SIMD2<Float>]] = []                                 // in pieces: it leaves the level and comes back
        /// The corners of all that is drawn.
        var bounds: (low: SIMD2<Float>, high: SIMD2<Float>) {
            let all = (done + seen).flatMap { [$0 - ScanMap.cell / 2, $0 + ScanMap.cell / 2] } + walls.flatMap { [$0.a, $0.b] } + path.joined()
            return all.reduce((all.first ?? .zero, all.first ?? .zero)) { (simd_min($0.0, $1), simd_max($0.1, $1)) }
        }
    }
    static let cell = Level.cell
    var floors: [Floor]                         // the lowest first
    var here: Int                               // the one the phone is on
    var at: SIMD2<Float>                        // and where
    var partial = false                         // the walk was too large to remember all of it
}

extension ScanCoverage {
    private typealias Set = CaptureSettings.Feedback

    /// nil after a short walk, or when no floor was found.
    func map() -> ScanMap? {
        guard let firstT, lastT - firstT >= Set.leastWalkSeconds else { return nil }
        // Each place of the path is on the highest floor well below the phone, also on stairs and where the ground falls away.
        let sorted = levels.sorted { $0.height < $1.height }
        func on(_ p: SIMD3<Float>) -> Int? { sorted.lastIndex { p.y > $0.height + 0.3 } }
        var paths = sorted.map { _ in [[SIMD2<Float>]]() }, before: Int?
        for p in path + [eye] {
            let n = on(p)
            if let n { if n != before { paths[n].append([]) }; paths[n][paths[n].count - 1].append([p.x, p.z]) }
            before = n
        }
        var floors: [ScanMap.Floor] = [], here: Int?
        for (n, l) in sorted.enumerated() {
            guard paths[n].contains(where: { p in zip(p, p.dropFirst()).reduce(0) { $0 + simd_distance($1.0, $1.1) } > Set.leastPathMeters }) else { continue }
            if on(eye) == n { here = floors.count }
            var f = ScanMap.Floor(walls: walls(l), path: paths[n])
            (f.done, f.seen) = l.floor()
            floors.append(f)
        }
        guard !floors.isEmpty else { return nil }

        let b = floors[here ?? 0].bounds, size = b.high - b.low, f = facing
        // Quarters: 0 leaves -z up, 1 puts +x up, 2 +z, 3 -x.
        let side = max(size.x, size.y) > 1.15 * min(size.x, size.y) ? size.x > size.y : abs(f.x) > abs(f.y)
        let k = side ? (f.x > 0 ? 1 : 3) : (f.y > 0 ? 2 : 0)
        func turned(_ p: SIMD2<Float>) -> SIMD2<Float> { switch k { case 1: [p.y, -p.x]; case 2: -p; case 3: [-p.y, p.x]; default: p } }
        for i in floors.indices {
            floors[i].done = floors[i].done.map(turned); floors[i].seen = floors[i].seen.map(turned)
            floors[i].walls = floors[i].walls.map { .init(a: turned($0.a), b: turned($0.b)) }
            floors[i].path = floors[i].path.map { $0.map(turned) }
        }
        return ScanMap(floors: floors, here: here ?? 0, at: turned([eye.x, eye.z]), partial: forgot)
    }

    /// Lines along what stands as high as a head: walls, and also tall cupboards. A thick wall has two, one a side.
    private func walls(_ level: Level) -> [ScanMap.Line] {
        struct Column { var n: Float = 0, top: Float = 0, at = SIMD2<Float>(), out = SIMD2<Float>() }
        let cell = ScanMap.cell
        var columns: [SIMD3<Int32>: Column] = [:]           // place on the plan, and the axis and way it faces; 4 for a wall that runs aslant
        for d in dots where d.shown && abs(d.out.y) < 0.3 && d.at.y > level.height + 0.3 && d.at.y < level.height + 2.4 {
            let a = abs(d.out), side: Int32 = min(a.x, a.z) > 0.3 * max(a.x, a.z) ? 4 : a.z > a.x ? (d.out.z > 0 ? 0 : 1) : (d.out.x > 0 ? 2 : 3)
            let key = SIMD3(Int32((d.at.x / cell).rounded(.down)), Int32((d.at.z / cell).rounded(.down)), side)
            var c = columns[key] ?? Column()
            c.n += 1; c.top = max(c.top, d.at.y - level.height); c.at += [d.at.x, d.at.z]; c.out += [d.out.x, d.out.z]
            columns[key] = c
        }
        columns = columns.filter { $1.n >= 3 && $1.top > Set.wallMeters }.mapValues { var c = $0; c.at /= c.n; c.out /= max(simd_length(c.out), 1e-6); return c }
        var lines: [(along: Int, from: Float, to: Float, across: Float)] = [], aslant: [ScanMap.Line] = []
        var left = columns
        for first in columns.keys.sorted(by: { ($0.z, $0.x, $0.y) < ($1.z, $1.x, $1.y) }) where left[first] != nil {
            if first.z == 4 {
                let c = columns[first]!, way = SIMD2(-c.out.y, c.out.x) * cell * 0.7
                // Only in a row: leaves, curtains and corners face all ways.
                var row = 0
                for x in Int32(-1)...1 { for y in Int32(-1)...1 where (x, y) != (0, 0) { if let o = columns[first &+ [x, y, 0]], simd_dot(o.out, c.out) > 0.95 { row += 1 } } }
                if row >= 2 { aslant.append(.init(a: c.at - way, b: c.at + way)) }
                continue
            }
            // On along the wall, over gaps smaller than a door.
            let along = first.z < 2 ? 0 : 1
            var group: [SIMD2<Float>] = [], next = [first]
            while let k = next.popLast() {
                guard let c = left.removeValue(forKey: k) else { continue }
                group.append(c.at)
                for a in Int32(-3)...3 { for b in Int32(-1)...1 {
                    let n = along == 0 ? k &+ [a, b, 0] : k &+ [b, a, 0]
                    if let o = left[n], abs(o.at[1 - along] - c.at[1 - along]) < 0.1 { next.append(n) }
                } }
            }
            let at = group.map { $0[along] }.sorted(), across = group.map { $0[1 - along] }.sorted()
            if at.last! - at[0] + cell >= Set.lineMeters { lines.append((along, at[0] - cell / 2, at.last! + cell / 2, across[across.count / 2])) }
        }
        // Corners close.
        let reach: Float = 0.35, all = lines
        for i in lines.indices {
            for o in all where o.along != lines[i].along && lines[i].across > o.from - reach && lines[i].across < o.to + reach {
                if abs(o.across - all[i].from) < reach { lines[i].from = o.across }
                if abs(o.across - all[i].to) < reach { lines[i].to = o.across }
            }
        }
        return aslant + lines.map { $0.along == 0 ? .init(a: [$0.from, $0.across], b: [$0.to, $0.across]) : .init(a: [$0.across, $0.from], b: [$0.across, $0.to]) }
    }
}

extension Level {
    /// Floor that the phone passed near, with no wall between, and floor that it only saw. Not specks, as seen through a gap.
    func floor() -> (done: [SIMD2<Float>], seen: [SIMD2<Float>]) {
        let n = Self.half
        var left = [Bool](repeating: false, count: n * n)
        for c in left.indices { left[c] = isFree(c) }
        var done: [SIMD2<Float>] = [], seen = done
        for first in left.indices where left[first] {
            var piece: [Int] = [], next = [first]
            left[first] = false
            while let c = next.popLast() {
                piece.append(c)
                for (ok, o) in [(c % n > 0, c - 1), (c % n < n - 1, c + 1), (c >= n, c - n), (c < n * (n - 1), c + n)] where ok && left[o] { left[o] = false; next.append(o) }
            }
            guard Float(piece.count) * Self.cell * Self.cell > 1 else { continue }
            for c in piece { if passed(near: c, within: CaptureSettings.Feedback.doneMeters) { done.append(middle(c)) } else { seen.append(middle(c)) } }
        }
        return (done, seen)
    }
}
