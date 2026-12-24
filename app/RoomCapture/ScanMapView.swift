// The map after Stop. What is on it is worked out in Core/.
import simd
import SwiftUI

extension ScanMap {
    /// The name of a level, for the switch between them.
    func name(_ n: Int) -> String { floors.count == 2 ? ["Lower floor", "Upper floor"][n] : "Level \(n + 1)" }
}

/// One level from above. White: walls. Full floor was passed near, faint floor only seen from farther away. Blue: the way that was walked.
struct ScanPlan: View {
    let map: ScanMap, floor: Int

    var body: some View {
        Canvas { g, size in
            let f = map.floors[floor], (low, high) = f.bounds, extent = simd_max(high - low, [2, 2]), margin: CGFloat = 16
            let s = min((size.width - 2 * margin) / CGFloat(extent.x), (size.height - 2 * margin) / CGFloat(extent.y)), middle = (low + high) / 2
            func at(_ p: SIMD2<Float>) -> CGPoint { CGPoint(x: size.width / 2 + s * CGFloat(p.x - middle.x), y: size.height / 2 + s * CGFloat(p.y - middle.y)) }
            func squares(_ all: [SIMD2<Float>]) -> Path {
                let side = s * CGFloat(ScanMap.cell) + 0.5          // no seams
                return Path { p in for q in all { let c = at(q); p.addRect(CGRect(x: c.x - side / 2, y: c.y - side / 2, width: side, height: side)) } }
            }
            g.fill(squares(f.seen), with: .color(Color(white: 0.25)))
            g.fill(squares(f.done), with: .color(Color(white: 0.5)))
            g.stroke(Path { p in for w in f.walls { p.move(to: at(w.a)); p.addLine(to: at(w.b)) } }, with: .color(.white), style: .init(lineWidth: 3, lineCap: .round))
            g.stroke(Path { p in for way in f.path { p.addLines(way.map(at)) } }, with: .color(.blue), style: .init(lineWidth: 2, lineCap: .round, lineJoin: .round))
            if floor == map.here {
                func dot(_ d: CGFloat) -> Path { let c = at(map.at); return Path(ellipseIn: CGRect(x: c.x - d / 2, y: c.y - d / 2, width: d, height: d)) }
                g.fill(dot(16), with: .color(.white)); g.fill(dot(11), with: .color(.blue))
            }
        }
    }
}

/// After Stop, while the walk still records. The person looks for what is missing; the app does not know.
struct ScanMapSheet: View {
    let map: ScanMap
    let goOn: () -> Void, finish: () -> Void
    @State private var floor: Int

    init(map: ScanMap, goOn: @escaping () -> Void, finish: @escaping () -> Void) { (self.map, self.goOn, self.finish) = (map, goOn, finish); _floor = State(initialValue: map.here) }

    var body: some View {
        VStack(spacing: 12) {
            Label { Text("Still recording") } icon: { Image(systemName: "record.circle.fill").foregroundStyle(.red) }
                .font(.subheadline.bold()).frame(maxWidth: .infinity, alignment: .leading)
            Text("Did you get everything here?").font(.title2.bold()).lineLimit(2).minimumScaleFactor(0.6).frame(maxWidth: .infinity, alignment: .leading).accessibilityAddTraits(.isHeader)
            if map.floors.count > 1 {
                Picker("Level", selection: $floor) { ForEach(map.floors.indices, id: \.self) { Text(map.name($0)).tag($0) } }.pickerStyle(.segmented)
            }
            ScanPlan(map: map, floor: min(floor, map.floors.count - 1)).frame(maxWidth: .infinity, maxHeight: .infinity).background(Color(white: 0.05), in: .rect(cornerRadius: 16))
                .accessibilityElement().accessibilityLabel("Map of this walk")
            Text(map.partial ? "This walk is too large for the map. Parts of it are missing here, but they are recorded." : "Dark areas were only seen from a distance.").fixedSize(horizontal: false, vertical: true).font(.subheadline).foregroundStyle(Color(white: 0.75)).frame(maxWidth: .infinity, alignment: .leading)
            HStack(spacing: 12) {
                button("Keep going", Color(white: 0.27), .white, goOn)
                button("Done", .orange, .black, finish)
            }
        }
        .buttonStyle(.plain).foregroundStyle(.white)
        .padding(.horizontal, 12).padding(.top, 20).padding(.bottom, 12)
        .background { UnevenRoundedRectangle(topLeadingRadius: 28, topTrailingRadius: 28).fill(Color(white: 0.11)).ignoresSafeArea(edges: .bottom) }
        .dynamicTypeSize(...DynamicTypeSize.accessibility1)
        .environment(\.colorScheme, .dark)
        .accessibilityElement(children: .contain).accessibilityAddTraits(.isModal)
        .onAppear { AccessibilityNotification.ScreenChanged().post() }
    }

    private func button(_ title: String, _ color: Color, _ text: Color, _ action: @escaping () -> Void) -> some View {
        Button(action: action) { Text(title).font(.title2.bold()).lineLimit(1).minimumScaleFactor(0.5).frame(maxWidth: .infinity).frame(height: 72).background(color, in: .rect(cornerRadius: 24)).foregroundStyle(text) }
    }
}
