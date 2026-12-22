use crate::{Camera, Error, Lens, Pose, V3, dot, norm};

/// Metres. The LiDAR is not made for more.
pub const FAR: f64 = 5.0;
pub const NEAR: f64 = 0.2;
/// Most pixels of a depth map. The phone's has 256 x 192.
pub const MAX_PIXELS: usize = 640 * 480;
/// Cosine between surface and view: 75 degrees off square.
const GRAZING: f64 = 0.26;
/// Pixels to each side over which the direction of a surface is taken.
const STEP: usize = 2;
/// Millimetres that count as depth: beyond [`NEAR`] and short of 60 m.
const MEASURED: std::ops::Range<u16> = 201..60_000;

/// A block of `depth.bin`: width, height, millimetres (0 where there is none) and confidence.
///
/// It never unpacks more than the block's own size says, and that is at most [`MAX_PIXELS`].
pub fn unpack_depth(block: &[u8]) -> Result<(usize, usize, Vec<u16>, Vec<u8>), Error> {
    if block.len() < 12 || &block[..4] != b"RCD1" {
        return Err(Error::Invalid("not a depth block"));
    }
    let side = |i: usize| usize::from(u16::from_le_bytes([block[i], block[i + 1]]));
    let (w, h) = (side(4), side(6));
    let n = w * h;
    if n == 0 || n > MAX_PIXELS {
        return Err(Error::Invalid("a depth block of an impossible size"));
    }
    let wrong = Error::Invalid("a depth block of the wrong size");
    let mut raw = vec![0; 3 * n];
    let packed = std::iter::once(&block[12..]);
    match miniz_oxide::inflate::decompress_slice_iter_to_slice(&mut raw, packed, true, false) {
        Ok(size) if size == raw.len() => {}
        _ => return Err(wrong),
    }
    let (confidence, rest) = raw.split_at(n);
    let (low, high) = rest.split_at(n);
    let mut mm = vec![0_u16; n];
    for y in 0..h {
        let mut left = 0_u16;
        for x in 0..w {
            let i = y * w + x;
            let z = u16::from_le_bytes([low[i], high[i]]);
            // Zigzag, small numbers of either sign; then what is left of value - left - above + above left.
            left = left.wrapping_add((z >> 1) ^ 0_u16.wrapping_sub(z & 1));
            mm[i] = left.wrapping_add(if y > 0 { mm[i - w] } else { 0 });
        }
    }
    let confidence = confidence.to_vec();
    Ok((w, h, mm, confidence))
}

/// A block of `depth.bin` as width, height and millimetres: 0 where the phone was not sure (confidence below 2), and where it is
/// nearer than [`NEAR`] or beyond 60 m.
pub fn sure_depth(block: &[u8]) -> Result<(usize, usize, Vec<u16>), Error> {
    let (w, h, mut mm, confidence) = unpack_depth(block)?;
    for (v, c) in mm.iter_mut().zip(confidence) {
        if c < 2 || !MEASURED.contains(v) {
            *v = 0;
        }
    }
    Ok((w, h, mm))
}

/// One depth map with its camera: the sure depth in millimetres, 0 for the rest.
#[derive(Debug, Clone)]
pub struct DepthMap {
    pub camera: Camera,
    mm: Vec<u16>,
    /// How much it counts next to others, 1 for a phone held still.
    strong: f64,
}

/// A point that a map shows, in the axes of its camera.
pub(crate) struct Seen {
    pub p: V3,
    pub n: V3,
    pub weight: f64,
}

impl DepthMap {
    /// `mm` by rows. What is nearer than [`NEAR`] or beyond 60 m counts as no depth.
    pub fn new(width: usize, height: usize, mut mm: Vec<u16>, lens: Lens, pose: Pose, strong: f64) -> Result<Self, Error> {
        if width == 0 || height == 0 || width.checked_mul(height).is_none_or(|n| n > MAX_PIXELS || n != mm.len()) {
            return Err(Error::Invalid("a depth map of an impossible size"));
        }
        if !(strong > 0.0 && strong <= 1000.0) {
            return Err(Error::Invalid("a depth map of an impossible weight"));
        }
        for v in &mut mm {
            if !MEASURED.contains(v) {
                *v = 0;
            }
        }
        Ok(Self { camera: Camera { lens, pose, width, height }, mm, strong })
    }

    pub(crate) fn bytes(&self) -> usize {
        2 * self.mm.len()
    }

    /// Metres, nan where there is no sure depth.
    pub(crate) fn metres(&self, x: usize, y: usize) -> f64 {
        match self.mm[y * self.camera.width + x] {
            0 => f64::NAN,
            v => f64::from(v) / 1000.0,
        }
    }

    /// The points worth keeping: not far, not edge-on, and not at the edge of something, where the sensor puts points in the air.
    pub(crate) fn points(&self, mut each: impl FnMut(Seen)) {
        let Camera { lens, width: w, height: h, .. } = self.camera;
        if w <= 2 * STEP || h <= 2 * STEP {
            return;
        }
        let z: Vec<f64> = (0..w * h).map(|i| self.metres(i % w, i / w)).map(|z| if z < FAR { z } else { f64::NAN }).collect();
        let p: Vec<V3> = z
            .iter()
            .enumerate()
            .map(|(i, &z)| {
                let (x, y) = ((i % w) as f64, (i / w) as f64);
                [(x - lens.cx) / lens.fx * z, -(y - lens.cy) / lens.fy * z, -z]
            })
            .collect();

        // Mean of 3 x 3, nan where any is missing.
        let mut smooth = vec![[f64::NAN; 3]; w * h];
        for y in 1..h - 1 {
            for x in 1..w - 1 {
                let i = y * w + x;
                let mut sum = [0.0; 3];
                for row in [i - w, i, i + w] {
                    for q in &p[row - 1..=row + 1] {
                        for (s, v) in sum.iter_mut().zip(q) {
                            *s += v;
                        }
                    }
                }
                smooth[i] = sum.map(|v| v / 9.0);
            }
        }

        // A step in depth that no slant explains is an edge, and so are the pixels beside it.
        let mut step = vec![false; w * h];
        for y in 1..h {
            for x in 1..w {
                let i = y * w + x;
                let (across, down) = ((z[i] - z[i - 1]).abs(), (z[i] - z[i - w]).abs());
                let limit = 0.03 + 0.03 * z[i];
                // Where a neighbour has no depth nothing is known about a step.
                step[i] = !across.is_nan() && !down.is_nan() && (across > limit || down > limit);
            }
        }

        for y in STEP..h - STEP {
            for x in STEP..w - STEP {
                let i = y * w + x;
                if z[i].is_nan() || step[i] || step[i - w] || step[i + w] || step[i - 1] || step[i + 1] {
                    continue;
                }
                let (dx, dy) = (crate::sub(smooth[i + STEP], smooth[i - STEP]), crate::sub(smooth[i + STEP * w], smooth[i - STEP * w]));
                let n = [dy[1] * dx[2] - dy[2] * dx[1], dy[2] * dx[0] - dy[0] * dx[2], dy[0] * dx[1] - dy[1] * dx[0]];
                let long = norm(n);
                let n = n.map(|v| v / long);
                let cos = -dot(n, p[i]) / norm(p[i]);
                if cos > GRAZING && cos.is_finite() {
                    let noise = 0.004 + 0.002 * z[i] * z[i];
                    // Rounded as in the Python version, so that both put a point in the same cell.
                    let round = |v: V3| v.map(|v| f64::from(v as f32));
                    let weight = f64::from((self.strong * cos / (noise * noise) * 1e-4) as f32);
                    each(Seen { p: round(p[i]), n: round(n), weight });
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn pack(w: u16, h: u16, body: &[u8]) -> Vec<u8> {
        let mut b = b"RCD1".to_vec();
        b.extend(w.to_le_bytes());
        b.extend(h.to_le_bytes());
        b.extend((body.len() as u32).to_le_bytes());
        b.extend(body);
        b
    }

    fn zip(raw: &[u8]) -> Vec<u8> {
        miniz_oxide::deflate::compress_to_vec_zlib(raw, 6)
    }

    #[test]
    fn a_block_unpacks() {
        // 2 x 2 of 2000 mm: the first is 2000, zigzag 4000, and no other differs from what is beside it.
        let raw = [2, 2, 2, 1, 160, 0, 0, 0, 15, 0, 0, 0];
        let (w, h, mm, confidence) = unpack_depth(&pack(2, 2, &zip(&raw))).unwrap();
        assert_eq!((w, h, mm, confidence), (2, 2, vec![2000; 4], vec![2, 2, 2, 1]));
    }

    #[test]
    fn a_block_from_a_stranger_is_refused() {
        let good = pack(2, 2, &zip(&[0; 12]));
        for cut in 0..good.len() {
            assert!(unpack_depth(&good[..cut]).is_err(), "cut at {cut}");
        }
        assert!(unpack_depth(&pack(60_000, 60_000, &zip(&[0; 12]))).is_err());
        assert!(unpack_depth(&pack(0, 2, &zip(&[]))).is_err());
        assert!(unpack_depth(&pack(2, 2, &zip(&vec![0; 50_000_000]))).is_err());
        assert!(unpack_depth(&pack(2, 2, &zip(&[0; 11]))).is_err());
    }

    /// Whatever a damaged block says, it is refused or gives a map of the size that it names, and that map can be worked on.
    #[test]
    fn a_damaged_block_does_no_harm() {
        let raw: Vec<u8> = (0..3 * 64 * 48).map(|i| (i * 7 % 5) as u8).collect();
        let good = pack(64, 48, &zip(&raw));
        // Not packed at all: then the damage reaches the depth and not only the unpacking.
        let plain = pack(64, 48, &miniz_oxide::deflate::compress_to_vec_zlib(&raw, 0));
        let pose = Pose::new(&[[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]]).unwrap();
        let (mut random, mut read) = (1_u32, 0);
        for turn in 0..20_000 {
            let mut block = if turn % 2 == 0 { good.clone() } else { plain.clone() };
            for _ in 0..=turn % 4 {
                random = random.wrapping_mul(1_664_525).wrapping_add(1_013_904_223);
                let at = (random >> 8) as usize % if turn % 3 == 0 { 24 } else { block.len() };
                block[at] ^= 1 << (random >> 5 & 7);
            }
            if let Ok((w, h, mm, confidence)) = unpack_depth(&block) {
                assert!(mm.len() == w * h && confidence.len() == w * h && w * h <= MAX_PIXELS);
                let map = DepthMap::new(w, h, mm, Lens::new(0.01, 1e6, -1e6, 1e6).unwrap(), pose, 1.0).unwrap();
                map.points(|a| assert!(a.weight > 0.0 && a.p.iter().chain(&a.n).all(|v| v.is_finite())));
                read += 1;
            }
        }
        assert!(read > 0);
    }
}
