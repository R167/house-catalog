//! Parts of the work on their own, for scripts that draw a walk or look for its walls.

use crate::camera::{Pose, ball};
use crate::depth::{DepthMap, NEAR};
use crate::fusion::{LUMP, Sums, around, column, company, look_through as judge};
use crate::grid::{Grid, Key};
use crate::threads::{each, number, sort};
use crate::{Error, V3, narrow, sub};

/// A coordinate that a cell's number has room for.
fn within(p: &V3, size: f64) -> bool {
    p.iter().all(|v| (v / size).abs() < f64::from((1 << 18) - 2))
}

fn check(points: &[V3], size: f64) -> Result<(), Error> {
    if !(size > 0.0 && size.is_finite()) {
        return Err(Error::Invalid("a cell of an impossible size"));
    }
    if points.iter().all(|p| within(p, size)) { Ok(()) } else { Err(Error::Invalid("a point beyond the grid, or one that is no number")) }
}

/// Weighted means of points in small cells. Memory follows the size of the place and not the number of points.
pub struct Cells {
    size: f64,
    most: usize,
    grid: Grid<Sums>,
    times: u32,
}

/// The means of [`Cells`], in the order of their cells.
#[derive(Debug, Default)]
pub struct Means {
    pub points: Vec<V3>,
    pub normals: Vec<[f32; 3]>,
    pub weights: Vec<f32>,
    /// How many times something was added to each.
    pub times: Vec<u32>,
}

impl Cells {
    /// `most`: how many cells there may be.
    pub fn new(size: f64, most: usize) -> Result<Self, Error> {
        check(&[], size)?;
        Ok(Self { size, most, grid: Grid::new(), times: 0 })
    }

    pub fn add(&mut self, points: &[V3], normals: &[V3], weights: &[f64]) -> Result<(), Error> {
        if points.len() != normals.len() || points.len() != weights.len() || u32::try_from(points.len()).is_err() {
            return Err(Error::Invalid("points, directions and weights are not as many"));
        }
        check(points, self.size)?;
        let good = weights.iter().all(|w| *w > 0.0 && w.is_finite()) && normals.iter().flatten().all(|v| v.is_finite());
        if !good {
            return Err(Error::Invalid("a weight or a direction that is none"));
        }
        let items: Vec<usize> = (0..points.len()).collect();
        let (size, time) = (self.size, self.times);
        self.grid.add(
            &[items],
            |&i| Key::facing(points[i], size, normals[i]),
            |key, _| Sums::new(key),
            |cell, &i| {
                let p = sub(points[i], cell.key.corner(size));
                cell.add(p, normals[i], weights[i], [0.0; 3], 0.0);
                cell.seen_by(time);
            },
        )?;
        self.times += 1;
        if self.grid.len() > self.most { Err(Error::TooMuch) } else { Ok(()) }
    }

    pub fn means(&self) -> Result<Means, Error> {
        let mut cells: Vec<&Sums> = self.grid.shards.iter().flat_map(|t| &t.cells).collect();
        sort(&mut cells, |c| c.key);
        let means = column(&cells, |c| c.mean(self.size))?;
        Ok(Means {
            points: means.iter().map(|m| m.p).collect(),
            normals: means.iter().map(|m| narrow(m.n)).collect(),
            weights: means.iter().map(|m| m.weight as f32).collect(),
            times: means.iter().map(|m| m.maps).collect(),
        })
    }
}

/// For each place how many points lie in the cells around it, where each place stands for `counts` of them.
pub fn crowd(points: &[V3], counts: &[u32], size: f64) -> Result<Vec<u64>, Error> {
    check(points, size)?;
    if points.len() != counts.len() {
        return Err(Error::Invalid("points and counts are not as many"));
    }
    let items: Vec<(V3, u32)> = points.iter().copied().zip(counts.iter().copied()).collect();
    let company = company(&[items], size)?;
    column(points, |p| around(&company, *p, size))
}

/// For each place how many maps show it, and how many show something well behind it.
pub fn seen_through(points: &[V3], maps: &[DepthMap]) -> Result<Vec<(u32, u32)>, Error> {
    const SIZE: f64 = 0.03;
    check(points, SIZE)?;
    // Lumps of what lies together: most maps see nothing of most of them.
    let mut order: Vec<(i64, u32)> = points.iter().enumerate().map(|(i, p)| (Key::facing(*p, SIZE, [1.0, 0.0, 0.0]).block(), i as u32)).collect();
    sort(&mut order, |o| *o);
    let votes = each(order.chunks(LUMP), |lump, _| {
        let mut votes = vec![(0, 0); lump.len()];
        let at = |i: u32| points[i as usize];
        let (middle, radius) = ball(lump.iter().map(|&(_, i)| at(i)));
        for m in maps.iter().filter(|m| m.camera.may_see(middle, radius, NEAR)) {
            for (&(_, i), (yes, no)) in lump.iter().zip(&mut votes) {
                judge(m, at(i), yes, no);
            }
        }
        Ok(votes)
    })?;
    let mut out = vec![(0, 0); points.len()];
    for ((_, i), v) in order.iter().zip(votes.into_iter().flatten()) {
        out[*i as usize] = v;
    }
    Ok(out)
}

/// An upright face of a wall, z up. It looks along x (axis 0) or y (axis 1).
#[derive(Debug, Clone, Copy)]
pub struct Face {
    pub axis: usize,
    /// Whether it looks toward larger numbers.
    pub ahead: bool,
    pub at: f64,
    /// Where along the wall its first cell begins.
    pub low: f64,
    /// Cells along the wall and up it.
    pub cells: (usize, usize),
}

/// How often maps looked at each cell of a face: at all, through it, and without any depth. By column along the wall.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Looks {
    pub through: Vec<u32>,
    pub blind: Vec<u32>,
    pub seen: Vec<u32>,
}

/// Most cells of all faces: a wall of 200 x 200 m has 16 million.
const MOST_CELLS: usize = 1 << 25;

/// Where the camera looked through walls. The poses of the maps are in the frame of the walls, z up.
pub fn look_through(maps: &[DepthMap], faces: &[Face], cell: f64) -> Result<Vec<Looks>, Error> {
    check(&[], cell)?;
    let mut size = 0_usize;
    for f in faces {
        size = size.saturating_add(f.cells.0.saturating_mul(f.cells.1));
        if f.axis > 1 || !f.at.is_finite() || !f.low.is_finite() {
            return Err(Error::Invalid("a face that is no wall"));
        }
    }
    if size > MOST_CELLS {
        return Err(Error::TooMuch);
    }
    let none = || -> Vec<Looks> {
        faces.iter().map(|f| f.cells.0 * f.cells.1).map(|n| Looks { through: vec![0; n], blind: vec![0; n], seen: vec![0; n] }).collect()
    };
    // No more pieces than are worked on at a time, since each has counts of its own.
    let parts = each(maps.chunks(maps.len().div_ceil(number()).max(1)), |maps, _| {
        let mut looks = none();
        for m in maps {
            look(m, faces, cell, &mut looks);
        }
        Ok(looks)
    })?;
    Ok(parts.into_iter().fold(none(), |mut all, part| {
        for (a, b) in all.iter_mut().zip(part) {
            for (a, b) in [(&mut a.through, b.through), (&mut a.blind, b.blind), (&mut a.seen, b.seen)] {
                for (a, b) in a.iter_mut().zip(b) {
                    *a += b;
                }
            }
        }
        all
    }))
}

fn look(m: &DepthMap, faces: &[Face], cell: f64, looks: &mut [Looks]) {
    let Pose { place: eye, .. } = m.camera.pose;
    let (w, h, lens) = (m.camera.width, m.camera.height, m.camera.lens);
    let mut rays = Vec::new();
    // Every second pixel is enough.
    for y in (2..h.saturating_sub(2)).step_by(2) {
        for x in (2..w.saturating_sub(2)).step_by(2) {
            let ray = m.camera.pose.rotate([(x as f64 - lens.cx) / lens.fx, -(y as f64 - lens.cy) / lens.fy, -1.0]);
            rays.push((ray, crate::norm(ray), m.metres(x, y)));
        }
    }
    // No ray is followed farther than this, so most faces of a house need no look at the rays.
    let far = 4.0 * rays.iter().map(|r| r.1).fold(0.0, f64::max);
    for (f, looks) in faces.iter().zip(looks) {
        let (k, o) = (f.axis, 1 - f.axis);
        let front = (eye[k] - f.at) * if f.ahead { 1.0 } else { -1.0 };
        let along = eye[o] - f.low;
        if front < 0.25 || front > far || along < -far || along > f.cells.0 as f64 * cell + far {
            continue;
        }
        for &(ray, long, depth) in &rays {
            let t = (f.at - eye[k]) / ray[k];
            if !(t > 0.2 && t < 4.0 && ray[k].abs() > 0.45 * long) {
                continue;
            }
            let (i, j) = (((eye[o] + t * ray[o] - f.low) / cell).floor(), ((eye[2] + t * ray[2]) / cell).floor());
            if !(i >= 0.0 && j >= 0.0 && i < f.cells.0 as f64 && j < f.cells.1 as f64) {
                continue;
            }
            let c = i as usize * f.cells.1 + j as usize;
            looks.seen[c] += 1;
            looks.blind[c] += u32::from(depth.is_nan());
            looks.through[c] += u32::from(depth > t + 0.12 + 0.03 * t);
        }
    }
}

/// Paints points as squares of `2 * reach + 1` pixels into an image by rows; the last point lies on top.
///
/// `image` has `width` pixels in a row. Points outside of it are left out as far as they are.
pub fn splat<T: Copy>(image: &mut [T], width: usize, x: &[i64], y: &[i64], colour: impl Fn(usize) -> T, reach: i64) -> Result<(), Error> {
    if x.len() != y.len() || !(0..=1000).contains(&reach) || width == 0 || !image.len().is_multiple_of(width) {
        return Err(Error::Invalid("points or an image of an impossible size"));
    }
    let (w, h) = (width as i64, (image.len() / width) as i64);
    for a in -reach..=reach {
        for b in -reach..=reach {
            for (i, (x, y)) in x.iter().zip(y).enumerate() {
                let (u, v) = (x.saturating_add(a), y.saturating_add(b));
                if u >= 0 && v >= 0 && u < w && v < h {
                    image[(v * w + u) as usize] = colour(i);
                }
            }
        }
    }
    Ok(())
}
