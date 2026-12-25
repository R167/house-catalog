// The dots over the camera's picture: one instanced draw in the pass that SceneKit has open anyway. A dot behind something is hidden, by the depth of the
// latest frame, which is copied at once: nothing here holds on to a frame.
import ARKit
import Metal
import SceneKit

final class ScanDots: NSObject, ARSCNViewDelegate, @unchecked Sendable {
    /// What the shader gets; the same fields in the same order.
    private struct Uniforms {
        var view = matrix_identity_float4x4, projection = matrix_identity_float4x4, toDepth = matrix_identity_float4x4
        var lens = SIMD4<Float>()               // fx, fy, cx, cy of the depth map
        var screen = SIMD2<Float>()             // pixels
        var map = SIMD2<Float>()                // 0: no depth, nothing is hidden
        var size = SIMD3<Float>()               // width in metres, least and most pixels
        var hidden = SIMD2<Float>()
        var faint = SIMD2<Float>()              // of a faint dot: how much its white covers, and its rim
    }
    struct Depth { var camera: PinholeCamera; var copy: (MTLTexture) -> Void }

    private let lock = NSLock()
    private var buffer: MTLBuffer?, count = 0   // under the lock
    private let device = MTLCreateSystemDefaultDevice()
    private var pipeline: MTLRenderPipelineState?, asked = false       // `pipeline` under the lock
    private var maps: [MTLTexture] = [], turn = 0
    /// Pixels in a point of the screen.
    var scale: Float = 3
    /// The depth of what is on the screen now. Set before there is a dot; asked on the renderer's thread.
    var depth: () -> Depth? = { nil }
    /// Whose frames are on the screen.
    var session: ARSession? { get { lock.withLock { watched } } set { lock.withLock { watched = newValue } } }
    private var watched: ARSession?

    /// From any thread. x, y and z in the world; w is 1 for a bright dot, 0 for a faint one.
    func show(_ dots: [SIMD4<Float>]) {
        let made = dots.isEmpty ? nil : device?.makeBuffer(bytes: dots, length: dots.count * MemoryLayout<SIMD4<Float>>.stride)
        lock.withLock { (buffer, count) = (made, made == nil ? 0 : dots.count) }
    }

    func renderer(_ renderer: SCNSceneRenderer, didRenderScene scene: SCNScene, atTime time: TimeInterval) {
        let (dots, n, ready) = lock.withLock { (buffer, count, pipeline) }
        guard let dots, let encoder = renderer.currentRenderCommandEncoder, let eye = renderer.pointOfView, let camera = eye.camera else { return }
        let pass = renderer.currentRenderPassDescriptor
        guard let screen = pass.colorAttachments[0].texture else { return }
        guard let ready else { return make(for: pass, screen) }
        var u = Uniforms()
        u.view = eye.presentation.simdWorldTransform.inverse
        u.projection = simd_float4x4(camera.projectionTransform(withViewportSize: CGSize(width: screen.width, height: screen.height)))
        u.screen = [Float(screen.width), Float(screen.height)]
        typealias Set = CaptureSettings.Feedback
        u.size = [Set.dotWidth, Set.leastPoints * scale, Set.mostPoints * scale]
        u.hidden = [Set.hiddenMeters, Set.hiddenShare]
        u.faint = [Set.faintWhite, Set.faintRim]
        var map: MTLTexture?
        if let d = depth(), let t = texture(d.camera.width, d.camera.height) {
            d.copy(t)
            u.toDepth = d.camera.T.inverse
            u.lens = [d.camera.K[0][0], d.camera.K[1][1], d.camera.K[2][0], d.camera.K[2][1]]
            u.map = [Float(t.width), Float(t.height)]
            map = t
        }
        guard let map = map ?? texture(1, 1) else { return }
        encoder.setRenderPipelineState(ready)
        encoder.setCullMode(.none)
        encoder.setVertexBuffer(dots, offset: 0, index: 0)
        encoder.setVertexBytes(&u, length: MemoryLayout<Uniforms>.stride, index: 1)
        encoder.setVertexTexture(map, index: 0)
        encoder.drawPrimitives(type: .triangleStrip, vertexStart: 0, vertexCount: 4, instanceCount: n)
    }

    /// One of four, so that none is written while the screen is still being drawn from it.
    private func texture(_ w: Int, _ h: Int) -> MTLTexture? {
        if maps.first?.width != w || maps.first?.height != h {
            let d = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: .r32Float, width: w, height: h, mipmapped: false)
            d.usage = .shaderRead
            maps = (0..<4).compactMap { _ in device?.makeTexture(descriptor: d) }
        }
        guard !maps.isEmpty else { return nil }
        turn = (turn + 1) % maps.count
        return maps[turn]
    }

    /// Once, and not while a picture waits for it: until then there are no dots.
    private func make(for pass: MTLRenderPassDescriptor, _ screen: MTLTexture) {
        guard !asked, let device else { return }
        asked = true
        let d = MTLRenderPipelineDescriptor(), c = d.colorAttachments[0]!
        c.pixelFormat = screen.pixelFormat
        c.isBlendingEnabled = true
        (c.sourceRGBBlendFactor, c.destinationRGBBlendFactor) = (.sourceAlpha, .oneMinusSourceAlpha)
        (c.sourceAlphaBlendFactor, c.destinationAlphaBlendFactor) = (.zero, .one)
        d.depthAttachmentPixelFormat = pass.depthAttachment.texture?.pixelFormat ?? .invalid
        d.stencilAttachmentPixelFormat = pass.stencilAttachment.texture?.pixelFormat ?? .invalid
        d.rasterSampleCount = screen.sampleCount
        DispatchQueue.global(qos: .utility).async { [self] in
            guard let library = try? device.makeLibrary(source: Self.shader, options: nil) else { return }
            d.vertexFunction = library.makeFunction(name: "dot_vertex"); d.fragmentFunction = library.makeFunction(name: "dot_fragment")
            let made = try? device.makeRenderPipelineState(descriptor: d)
            lock.withLock { pipeline = made }
        }
    }

    // Built on the phone: a .metal file would need Xcode's separate Metal toolchain.
    private static let shader = """
    #include <metal_stdlib>
    using namespace metal;
    struct Uniforms { float4x4 view, projection, toDepth; float4 lens; float2 screen, map; float3 size; float2 hidden, faint; };
    struct Out { float4 position [[position]]; float2 at; float bright [[flat]]; float pixels [[flat]]; float2 faint [[flat]]; };

    vertex Out dot_vertex(uint corner [[vertex_id]], uint n [[instance_id]], constant float4 *dots [[buffer(0)]], constant Uniforms &u [[buffer(1)]],
                          texture2d<float> map [[texture(0)]]) {
        Out o;
        float4 p = float4(dots[n].xyz, 1), eye = u.view * p, clip = u.projection * eye;
        o.bright = dots[n].w;
        o.faint = u.faint;
        o.at = float2(corner & 1, corner >> 1) * 2 - 1;
        o.pixels = 0;
        o.position = float4(2, 2, 0, 1);                 // outside of the screen
        if (eye.z > -0.1) return o;
        if (u.map.x > 0) {
            float4 c = u.toDepth * p;
            float z = -c.z;
            if (z > 0) {
                int2 at = int2(round(float2(u.lens.x * c.x, -u.lens.y * c.y) / z + u.lens.zw)), most = int2(u.map) - 1;
                if (all(at >= 0) && all(at <= most)) {
                    // The farthest of five, so that a dot at an edge does not come and go.
                    float d = 0;
                    const int2 by[5] = { int2(0, 0), int2(1, 0), int2(-1, 0), int2(0, 1), int2(0, -1) };
                    for (int i = 0; i < 5; i++) { float v = map.read(uint2(clamp(at + by[i], int2(0), most))).r; if (isfinite(v)) d = max(d, v); }
                    if (d > 0 && z > d + u.hidden.x + u.hidden.y * z) return o;
                }
            }
        }
        float wide = clamp(u.size.x * abs(u.projection[1][1]) * u.screen.y / 2 / -eye.z, u.size.y, u.size.z) * (o.bright > 0.5 ? 1.0 : 0.8);
        o.pixels = wide + 2;
        o.position = float4(clip.xy + o.at * o.pixels / u.screen * clip.w, 0.5 * clip.w, clip.w);
        return o;
    }

    fragment float4 dot_fragment(Out in [[stage_in]]) {
        float r = length(in.at) * in.pixels / 2, edge = in.pixels / 2 - 1, inside = saturate(edge - r + 0.5);
        // A dark rim, for white walls.
        float white = saturate(edge * 0.8 - r + 0.5);
        return float4(float3(white), inside * (in.bright > 0.5 ? mix(0.6, 1.0, white) : mix(in.faint.y, in.faint.x, white)));
    }
    """
}
