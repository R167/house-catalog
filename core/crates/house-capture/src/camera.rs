use crate::{Error, V3, dot, norm, sub};

/// How far from its start a phone may be, in metres. A cell's number has room for a little more than that.
pub(crate) const FAR_AWAY: f64 = 2000.0;

/// A turn and a place: from the axes of a camera to those of the world.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Pose {
    /// The turn, by rows.
    pub turn: [V3; 3],
    pub place: V3,
}

impl Pose {
    /// From a 4 x 4 matrix by rows. Refuses what is no turn and place.
    pub fn new(m: &[[f64; 4]; 4]) -> Result<Self, Error> {
        let bad = Error::Invalid("a pose that is no turn and place");
        let turn = [0, 1, 2].map(|i| [m[i][0], m[i][1], m[i][2]]);
        let place = [m[0][3], m[1][3], m[2][3]];
        // Written so that a value that is no number is refused too.
        let square = (0..3).all(|i| (0..3).all(|j| (dot(turn[i], turn[j]) - f64::from(u8::from(i == j))).abs() < 0.03));
        let last = m[3].iter().zip([0.0, 0.0, 0.0, 1.0]).all(|(a, b)| (a - b).abs() < 1e-5);
        let near = place.iter().all(|v| v.abs() <= FAR_AWAY);
        if square && last && near { Ok(Self { turn, place }) } else { Err(bad) }
    }

    pub(crate) fn rotate(&self, v: V3) -> V3 {
        self.turn.map(|row| dot(row, v))
    }

    pub(crate) fn to_world(self, p: V3) -> V3 {
        let q = self.rotate(p);
        [q[0] + self.place[0], q[1] + self.place[1], q[2] + self.place[2]]
    }

    pub(crate) fn to_camera(self, p: V3) -> V3 {
        let d = sub(p, self.place);
        [0, 1, 2].map(|j| d[0] * self.turn[0][j] + d[1] * self.turn[1][j] + d[2] * self.turn[2][j])
    }
}

/// Focal lengths and centre, in pixels. Pixel (0, 0) is the centre of the upper left one.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Lens {
    pub fx: f64,
    pub fy: f64,
    pub cx: f64,
    pub cy: f64,
}

impl Lens {
    pub fn new(fx: f64, fy: f64, cx: f64, cy: f64) -> Result<Self, Error> {
        let good = [fx, fy].iter().all(|f| (0.01..=1e6).contains(f)) && [cx, cy].iter().all(|c| c.abs() <= 1e6);
        if good { Ok(Self { fx, fy, cx, cy }) } else { Err(Error::Invalid("a lens that is none")) }
    }
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Camera {
    pub lens: Lens,
    pub pose: Pose,
    pub width: usize,
    pub height: usize,
}

impl Camera {
    /// Pixel of a point in the camera's own axes, and its depth. Only of use where the depth is above 0.
    pub(crate) fn pixel(&self, c: V3) -> (f64, f64, f64) {
        let z = -c[2];
        (self.lens.fx * c[0] / z + self.lens.cx, -self.lens.fy * c[1] / z + self.lens.cy, z)
    }

    /// Whether any point of a ball can be in the picture, from `near` on. May say yes too often, never no.
    pub(crate) fn may_see(&self, middle: V3, radius: f64, near: f64) -> bool {
        let r = radius + 1e-6;
        let c = self.pose.to_camera(middle);
        let (x, y, z) = (c[0], -c[1], -c[2]);
        if z + r <= near {
            return false;
        }
        let Lens { fx, fy, cx, cy } = self.lens;
        // Each side of the picture is a plane through the eye; a ball wholly beyond one is not seen.
        let inside = |f: f64, v: f64, k: f64| f * v + k * z >= -r * f.hypot(k);
        let (right, low) = (self.width as f64 - 1.0 - cx, self.height as f64 - 1.0 - cy);
        inside(fx, x, cx) && inside(-fx, x, right) && inside(fy, y, cy) && inside(-fy, y, low)
    }
}

/// Middle and radius of a ball around some points.
pub(crate) fn ball(points: impl Iterator<Item = V3> + Clone) -> (V3, f64) {
    let (mut low, mut high) = ([f64::INFINITY; 3], [f64::NEG_INFINITY; 3]);
    for p in points.clone() {
        for i in 0..3 {
            low[i] = low[i].min(p[i]);
            high[i] = high[i].max(p[i]);
        }
    }
    let middle = [0, 1, 2].map(|i| (low[i] + high[i]) / 2.0);
    (middle, points.map(|p| norm(sub(p, middle))).fold(0.0, f64::max))
}

#[cfg(test)]
mod tests {
    use super::*;

    const EYE: [[f64; 4]; 4] = [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]];

    #[test]
    fn a_pose_is_a_turn_and_a_place() {
        assert!(Pose::new(&EYE).is_ok());
        for v in [f64::NAN, f64::INFINITY, 1e9, 3.0] {
            for (i, j) in [(0, 0), (1, 2), (3, 0)] {
                let mut m = EYE;
                m[i][j] = v;
                assert!(Pose::new(&m).is_err(), "{v} at {i} {j}");
            }
        }
        let mut m = EYE;
        m[0][3] = f64::NAN;
        assert!(Pose::new(&m).is_err());
    }

    #[test]
    fn a_ball_is_left_out_only_where_none_of_it_shows() {
        let camera = Camera { lens: Lens::new(200.0, 210.0, 127.0, 90.0).unwrap(), pose: Pose::new(&EYE).unwrap(), width: 256, height: 192 };
        let mut seen = 0;
        for i in 0..40_000_u32 {
            let at = |k: u32| f64::from((i.wrapping_mul(2_654_435_761) >> k) % 1000) / 100.0 - 5.0;
            let (p, r) = ([at(3), at(9), at(17)], 0.3);
            let middle = [p[0] + r * 0.57, p[1] - r * 0.57, p[2] + r * 0.57];
            let (x, y, z) = camera.pixel(camera.pose.to_camera(p));
            if z > 0.2 && x >= 0.0 && y >= 0.0 && x <= 255.0 && y <= 191.0 {
                seen += 1;
                assert!(camera.may_see(middle, r, 0.2));
            }
        }
        assert!(seen > 500);
        assert!(!camera.may_see([0.0, 0.0, 2.0], 0.5, 0.2));
        assert!(!camera.may_see([9.0, 0.0, -2.0], 0.5, 0.2));
    }
}
