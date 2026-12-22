use crate::{Camera, Error, Lens, Pose};

/// Most pixels of a picture that is used for colours.
const MAX_PICTURE: usize = 60_000_000;
/// Longest side of one. What a strip is resized to on the way to its sharpness follows the long side alone.
const MAX_SIDE: usize = 20_000;

fn possible(width: usize, height: usize, bytes: usize) -> bool {
    let side = 1..=MAX_SIDE;
    side.contains(&width) && side.contains(&height) && width * height <= MAX_PICTURE && 3 * width * height == bytes
}

/// A picture with its camera, red, green and blue by rows.
#[derive(Debug, Clone)]
pub struct Picture {
    pub camera: Camera,
    pub(crate) rgb: Vec<u8>,
}

impl Picture {
    pub fn new(width: usize, height: usize, rgb: Vec<u8>, lens: Lens, pose: Pose) -> Result<Self, Error> {
        let good = possible(width, height, rgb.len());
        if good { Ok(Self { camera: Camera { lens, pose, width, height }, rgb }) } else { Err(Error::Invalid("a picture of an impossible size")) }
    }

    /// Colour of a point of the world, and how well it shows there: more from near. None outside the picture.
    pub(crate) fn paint(&self, p: crate::V3) -> Option<([u8; 3], f64)> {
        let (x, y, z) = self.camera.pixel(self.camera.pose.to_camera(p));
        let (w, h) = (self.camera.width, self.camera.height);
        if z > 1e-6 && x >= 0.0 && y >= 0.0 && x <= (w - 1) as f64 && y <= (h - 1) as f64 {
            let i = 3 * (y.round_ties_even() as usize * w + x.round_ties_even() as usize);
            let near = 0.2 + z;
            Some(([self.rgb[i], self.rgb[i + 1], self.rgb[i + 2]], 1.0 / (near * near)))
        } else {
            None
        }
    }

    pub(crate) fn sharpness(&self) -> f64 {
        sharpness(self.camera.width, self.camera.height, &self.rgb)
    }
}

const FINE: (usize, usize) = (640, 480);
const BITS: u32 = 22;

/// For each pixel of a side that is resized: the first pixel it is made of, and their shares. As Pillow's bicubic does it.
fn shares(from: usize, to: usize) -> Vec<(usize, Vec<i64>)> {
    let cubic = |x: f64| {
        let x = x.abs();
        if x < 1.0 {
            ((-0.5 + 2.0) * x - (-0.5 + 3.0)) * x * x + 1.0
        } else if x < 2.0 {
            (((x - 5.0) * x + 8.0) * x - 4.0) * -0.5
        } else {
            0.0
        }
    };
    let scale = from as f64 / to as f64;
    let wide = scale.max(1.0);
    (0..to)
        .map(|i| {
            let middle = (i as f64 + 0.5) * scale;
            let first = ((middle - 2.0 * wide + 0.5) as i64).max(0) as usize;
            let end = ((middle + 2.0 * wide + 0.5) as i64).min(from as i64) as usize;
            let k: Vec<f64> = (first..end).map(|x| cubic((x as f64 - middle + 0.5) * (1.0 / wide))).collect();
            let sum: f64 = k.iter().sum();
            let whole = |v: f64| (v * f64::from(1 << BITS) + 0.5_f64.copysign(v)) as i64;
            (first, k.iter().map(|&v| whole(if sum == 0.0 { v } else { v / sum })).collect())
        })
        .collect()
}

fn mix(values: impl Iterator<Item = u8>, shares: &[i64]) -> u8 {
    let sum: i64 = values.zip(shares).map(|(v, k)| i64::from(v) * k).sum();
    ((sum + (1 << (BITS - 1))) >> BITS).clamp(0, 255) as u8
}

/// Share of fine detail in a picture, for choosing between neighbours that show the same.
///
/// `rgb` by rows. 0 for a picture of an impossible size.
pub fn sharpness(width: usize, height: usize, rgb: &[u8]) -> f64 {
    if !possible(width, height, rgb.len()) {
        return 0.0;
    }
    let mut g: Vec<u8> =
        rgb.chunks_exact(3).map(|c| ((u32::from(c[0]) * 19595 + u32::from(c[1]) * 38470 + u32::from(c[2]) * 7471 + 0x8000) >> 16) as u8).collect();
    let (w, h) = FINE;
    if width != w {
        let k = shares(width, w);
        g = g.chunks_exact(width).flat_map(|row| k.iter().map(|(a, k)| mix(row[*a..].iter().copied(), k))).collect();
    }
    if height != h {
        let k = shares(height, h);
        g = k.iter().flat_map(|(a, k)| (0..w).map(|x| mix(g[a * w + x..].iter().step_by(w).copied(), k)).collect::<Vec<_>>()).collect();
    }
    // The spread of what differs from the four pixels around: whole numbers, so the sums are exact.
    let (mut sum, mut squares, n) = (0_i64, 0_i64, ((w - 2) * (h - 2)) as f64);
    for y in 1..h - 1 {
        for x in 1..w - 1 {
            let at = |i: usize| i64::from(g[i]);
            let i = y * w + x;
            let d = 4 * at(i) - at(i - w) - at(i + w) - at(i - 1) - at(i + 1);
            sum += d;
            squares += d * d;
        }
    }
    let mean = sum as f64 / n;
    squares as f64 / n - mean * mean
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn detail_counts_as_sharp() {
        let flat = vec![90; 3 * 320 * 240];
        let lines: Vec<u8> = (0..3 * 320 * 240).map(|i| if (i / 3) % 320 / 4 % 2 == 0 { 200 } else { 40 }).collect();
        assert_eq!(sharpness(320, 240, &flat), 0.0);
        assert!(sharpness(320, 240, &lines) > 10.0);
        assert_eq!(sharpness(320, 241, &lines), 0.0);
        assert!(sharpness(1, 1, &[1, 2, 3]) == 0.0);
        assert_eq!(sharpness(1, MAX_SIDE + 1, &vec![9; 3 * (MAX_SIDE + 1)]), 0.0);
    }
}
