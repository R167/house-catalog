// ARKit objects to the plain types in Core.
import ARKit
import CoreImage

extension PinholeCamera {
    init(_ c: ARCamera) {
        self.init(K: c.intrinsics, T: c.transform, width: Int(c.imageResolution.width), height: Int(c.imageResolution.height))
    }
}

extension Tracking {
    init(_ s: ARCamera.TrackingState) {
        switch s {
        case .normal: self.init(state: "normal")
        case .notAvailable: self.init(state: "unavailable")
        case .limited(let r):
            let reason = switch r {
            case .initializing: "initializing"
            case .relocalizing: "relocalizing"
            case .excessiveMotion: "excessive_motion"
            case .insufficientFeatures: "insufficient_features"
            @unknown default: "other"
            }
            self.init(state: "limited", reason: reason)
        }
    }
}

extension ARFrame.WorldMappingStatus {
    var name: String {
        switch self {
        case .notAvailable: "not_available"
        case .limited: "limited"
        case .extending: "extending"
        case .mapped: "mapped"
        @unknown default: "other"
        }
    }
}

extension ARPlaneAnchor {
    var surfaceName: String? {
        switch classification {
        case .wall: "wall"
        case .floor: "floor"
        case .ceiling: "ceiling"
        case .table: "table"
        case .seat: "seat"
        case .window: "window"
        case .door: "door"
        default: nil
        }
    }

    func row(world: String) -> PlaneRow {
        let place = { (p: SIMD3<Float>) in (self.transform * SIMD4(p, 1)).xyz.list }
        return PlaneRow(world: world, id: identifier.uuidString, alignment: alignment == .horizontal ? "horizontal" : "vertical", surface: surfaceName,
                        center: place(center), normal: transform.columns.1.xyz.list, width: planeExtent.width, height: planeExtent.height,
                        T: transform.rows, boundary: geometry.boundaryVertices.map(place))
    }
}

/// ARMeshClassification by raw value.
let meshSurfaces: [String?] = [nil, "wall", "floor", "ceiling", "table", "seat", "window", "door"]

extension ARMeshAnchor {
    /// Copies the Metal buffers out, in world coordinates.
    func chunk() -> MeshChunk {
        let g = geometry, v = g.vertices, f = g.faces
        var vertices: [SIMD3<Float>] = [], faces: [SIMD3<UInt32>] = [], classes: [UInt8] = []
        vertices.reserveCapacity(v.count); faces.reserveCapacity(f.count); classes.reserveCapacity(f.count)
        let vp = v.buffer.contents() + v.offset
        for i in 0..<v.count {
            let p = (vp + i * v.stride).assumingMemoryBound(to: (Float, Float, Float).self).pointee
            vertices.append((transform * SIMD4(p.0, p.1, p.2, 1)).xyz)
        }
        let fp = UnsafeRawPointer(f.buffer.contents()), step = f.bytesPerIndex
        func index(_ i: Int) -> UInt32 {
            step == 2 ? UInt32(fp.loadUnaligned(fromByteOffset: i * 2, as: UInt16.self)) : fp.loadUnaligned(fromByteOffset: i * 4, as: UInt32.self)
        }
        for i in 0..<f.count { faces.append([index(i * 3), index(i * 3 + 1), index(i * 3 + 2)]) }
        if let c = g.classification {
            let cp = UnsafeRawPointer(c.buffer.contents()) + c.offset
            for i in 0..<f.count { classes.append(i < c.count ? cp.load(fromByteOffset: i * c.stride, as: UInt8.self) : 0) }
        } else { classes = Array(repeating: 0, count: f.count) }
        return MeshChunk(vertices: vertices, faces: faces, classes: classes)
    }
}

/// Nearest mesh face along a ray.
func meshHit(_ anchors: [ARMeshAnchor], origin: SIMD3<Float>, direction: SIMD3<Float>, within reach: Float = 8) -> Hit? {
    var best: (t: Float, normal: SIMD3<Float>, cls: Int)?
    for a in anchors {
        // Chunks are about a metre across; skip those whose origin is nowhere near the ray.
        let to = a.transform.columns.3.xyz - origin, along = max(0, min(reach, simd_dot(to, direction)))
        guard simd_distance(to, direction * along) < 3 else { continue }
        let m = a.chunk()
        for (i, f) in m.faces.enumerated() {
            let p = m.vertices[Int(f.x)], q = m.vertices[Int(f.y)], r = m.vertices[Int(f.z)]
            if let t = Geometry.intersect(origin: origin, direction: direction, p, q, r), t < best?.t ?? reach {
                let n = simd_normalize(simd_cross(q - p, r - p))
                best = (t, simd_dot(n, direction) > 0 ? -n : n, Int(m.classes[i]))
            }
        }
    }
    guard let best else { return nil }
    return Hit(source: "mesh", position: (origin + direction * best.t).list, distance: best.t, normal: best.normal.list,
               surface: best.cls < meshSurfaces.count ? meshSurfaces[best.cls] : nil)
}

extension ARSession {
    /// ARKit's own raycasts through the middle of a frame: detected planes first, then an estimate.
    func centerHits(_ frame: ARFrame) -> [Hit] {
        let eye = frame.camera.transform.columns.3.xyz, look = -frame.camera.transform.columns.2.xyz
        return [(ARRaycastQuery.Target.existingPlaneGeometry, "plane"), (.estimatedPlane, "estimated_plane")].compactMap { target, name in
            let q = frame.raycastQuery(from: CGPoint(x: 0.5, y: 0.5), allowing: target, alignment: .any)
            guard let r = raycast(q).first else { return nil }
            let p = r.worldTransform.columns.3.xyz, n = r.worldTransform.columns.1.xyz, plane = r.anchor as? ARPlaneAnchor
            return Hit(source: name, position: p.list, distance: simd_distance(p, eye), normal: (simd_dot(n, look) > 0 ? -n : n).list,
                       surface: plane?.surfaceName, plane_id: plane?.identifier.uuidString)
        }
    }
}

extension CVPixelBuffer {
    /// Tightly packed copy of a one-plane buffer (depth Float32, confidence UInt8).
    func packed(bytesPerPixel: Int) -> Data {
        CVPixelBufferLockBaseAddress(self, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(self, .readOnly) }
        let w = CVPixelBufferGetWidth(self) * bytesPerPixel, h = CVPixelBufferGetHeight(self), stride = CVPixelBufferGetBytesPerRow(self)
        guard let base = CVPixelBufferGetBaseAddress(self) else { return Data() }
        var d = Data(capacity: w * h)
        for y in 0..<h { d.append((base + y * stride).assumingMemoryBound(to: UInt8.self), count: w) }
        return d
    }

    private static let jpegContext = CIContext(options: [.cacheIntermediates: false])

    /// Stored exactly as the sensor gave it, unrotated, so pixels match the intrinsics.
    func jpeg(quality: Double) -> Data? {
        let space = CGColorSpace(name: CGColorSpace.sRGB)!
        return Self.jpegContext.jpegRepresentation(of: CIImage(cvPixelBuffer: self), colorSpace: space,
                                                   options: [kCGImageDestinationLossyCompressionQuality as CIImageRepresentationOption: quality])
    }
}
