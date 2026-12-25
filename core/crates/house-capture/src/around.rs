//! Which moments of a walk show what lies just outside a photo.

use std::cmp::Reverse;
use std::collections::VecDeque;

use crate::threads::each;
use crate::{Camera, DepthMap, Error, V3, dot, norm, sub};

/// Degrees to each side of the photo's middle that are looked at, in cells of one degree.
const REACH: usize = 75;
const SIDE: usize = 2 * REACH;
/// Degrees from the photo's edge at which a place no longer counts. Close to the edge it counts most.
const OUTSIDE: f64 = 60.0;
/// Most moments that are compared: a phone writes 100 in the seconds around a photo.
pub const MOST_SHOTS: usize = 200;
/// Cells to the nearest one with a depth, within which that depth holds.
const BESIDE: u32 = 2;
/// Of what two moments both show, the share that may look moved. More is a door, a person or a chair.
const MOVED: f64 = 0.04;
/// Every how many moments one is kept to hold the later ones against, and how many at most.
const EVERY: usize = 5;
const MOST_HELD: usize = 20;
/// A moment that adds less than this, as a share of the photo, is not worth looking at.
const LITTLE: f64 = 0.03;
/// Pixels of smear, and degrees from the side, at which a view is worth clearly less: about half, and a third.
const SMEARED: f64 = 10.0;
const ASIDE: f64 = 45.0;

/// A moment of the walk: its depth map, which has the camera of its picture, and by how many pixels that picture is smeared.
#[derive(Debug, Clone)]
pub struct Shot {
    pub map: DepthMap,
    pub smear: f64,
}

/// A moment that shows something the photo does not.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Beside {
    /// Its number among the shots.
    pub shot: usize,
    /// How much it adds, where 1 is as much as the whole photo shows. What is unsharp, or far from the photo's edge, counts less.
    pub adds: f64,
    /// Where that lies from the photo's middle, right and down, as the photo is stored. Of length 1.
    pub way: [f64; 2],
}

/// What [`around`] finds.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Around {
    /// The moments, the one that adds most first.
    pub best: Vec<Beside>,
    /// Those left out because something had moved between them and the photo.
    pub moved: Vec<usize>,
}

/// One degree by one degree of what the photographer could see.
struct Cell {
    way: V3,
    /// How much it counts; 0 for what the photo shows, or what lies too far from it.
    counts: f64,
    /// Seen from the photo's middle.
    side: [f64; 2],
}

/// The up to `most` moments that together show the most around a photo. `now` is the number of the shot nearest to it in time.
pub fn around(photo: &Camera, shots: &[Shot], now: usize, most: usize) -> Result<Around, Error> {
    if now >= shots.len() || shots.len() > MOST_SHOTS || photo.width == 0 || photo.height == 0 || !shots.iter().all(|s| s.smear >= 0.0) {
        return Err(Error::Invalid("moments that no walk has"));
    }
    let still = still(shots, now)?;
    let (kept, moved): (Vec<usize>, Vec<usize>) = (0..shots.len()).partition(|&i| still[i]);
    let (cells, whole) = cells(photo);
    let eye = photo.pose.place;
    let far = distances(&each(&kept, |&i, _| Ok(nearest(photo, &shots[i].map)))?);
    // How well each moment shows each cell, 0 to 1.
    let views = each(&kept, |&i, _| Ok(cells.iter().zip(&far).map(|(c, far)| shows(&shots[i], eye, c, *far) as f32).collect::<Vec<_>>()))?;
    let mut picks = choose(&cells, &views, whole, most)?;
    picks.sort_by_key(|&(k, adds)| (Reverse(rank(adds / whole)), k));
    let best = picks.iter().map(|&(k, adds)| Beside { shot: kept[k], adds: adds / whole, way: way(&cells, &views, k) }).collect();
    Ok(Around { best, moved })
}

/// Which moments show everything where it stood at `now`. A door may have moved that `now` does not see. So each is also held
/// against some of those between, from `now` outward.
fn still(shots: &[Shot], now: usize) -> Result<Vec<bool>, Error> {
    let mut out = vec![true; shots.len()];
    let (mut before, mut after) = (vec![now], vec![now]);
    for step in 1..shots.len() {
        for (i, with) in [(now.checked_sub(step), &mut before), (Some(now + step).filter(|&i| i < shots.len()), &mut after)] {
            let Some(i) = i else { continue };
            out[i] = !each(with.iter(), |&k, _| Ok(changed(&shots[k].map, &shots[i].map)))?.contains(&true);
            if out[i] && step % EVERY == 0 && with.len() < MOST_HELD {
                with.push(i);
            }
        }
    }
    Ok(out)
}

/// Whether something moved between two moments: one of them looks through what the other shows.
fn changed(a: &DepthMap, b: &DepthMap) -> bool {
    [(a, b), (b, a)].iter().any(|(from, to)| {
        let (mut through, mut same) = (0_u32, 0_u32);
        let Camera { lens, width, height, .. } = from.camera;
        for y in (0..height).step_by(2) {
            for x in (0..width).step_by(2) {
                let z = from.metres(x, y);
                let p = from.camera.pose.to_world([(x as f64 - lens.cx) / lens.fx * z, -(y as f64 - lens.cy) / lens.fy * z, -z]);
                // Not a number where there is no depth, and then nowhere in the picture.
                let (u, v, z) = to.camera.pixel(to.camera.pose.to_camera(p));
                if !(z > 0.2 && u >= 1.0 && v >= 1.0 && u < to.camera.width as f64 - 2.0 && v < to.camera.height as f64 - 2.0) {
                    continue;
                }
                let (u, v) = (u.round() as usize, v.round() as usize);
                // At an edge the two may be a pixel apart.
                let nearest = (v - 1..=v + 1)
                    .flat_map(|v| (u - 1..=u + 1).map(move |u| (u, v)))
                    .map(|(u, v)| to.metres(u, v))
                    .fold(f64::INFINITY, |a, b| if b.is_nan() { 0.0 } else { a.min(b) });
                if nearest > z + 0.15 + 0.05 * z {
                    through += 1;
                } else if nearest > z - 0.15 - 0.05 * z {
                    same += 1;
                }
            }
        }
        through > 30 && f64::from(through) > MOVED * f64::from(through + same)
    })
}

/// The cells, and what the photo itself would count.
fn cells(photo: &Camera) -> (Vec<Cell>, f64) {
    let lens = photo.lens;
    // The middle of the photo, and half of it, in degrees.
    let angle = |v: f64| v.atan().to_degrees();
    let (left, right) = (angle((-0.5 - lens.cx) / lens.fx), angle((photo.width as f64 - 0.5 - lens.cx) / lens.fx));
    let (top, bottom) = (angle((-0.5 - lens.cy) / lens.fy), angle((photo.height as f64 - 0.5 - lens.cy) / lens.fy));
    let mut whole = 0.0;
    let mut out = Vec::with_capacity(SIDE * SIDE);
    for j in 0..SIDE {
        for i in 0..SIDE {
            let (across, down) = ((i as f64 - REACH as f64 + 0.5).to_radians(), (j as f64 - REACH as f64 + 0.5).to_radians());
            let c = [across.sin() * down.cos(), -down.sin(), -across.cos() * down.cos()];
            let (x, y) = (across.to_degrees(), angle(-c[1] / -c[2]));
            let off = (left - x).max(x - right).max(top - y).max(y - bottom);
            let inside = off <= 0.0;
            if inside {
                whole += down.cos();
            }
            let counts = if inside { 0.0 } else { (1.0 - off / OUTSIDE).max(0.0) * down.cos() };
            out.push(Cell { way: photo.pose.rotate(c), counts, side: [c[0], -c[1]] });
        }
    }
    (out, whole)
}

/// For each cell, how far off the nearest point of a map is, from where the photo was taken. Infinite where it has none.
fn nearest(photo: &Camera, map: &DepthMap) -> Vec<f32> {
    let mut out = vec![f32::INFINITY; SIDE * SIDE];
    let Camera { lens, width, height, .. } = map.camera;
    for y in 0..height {
        for x in 0..width {
            let z = map.metres(x, y);
            if z.is_nan() {
                continue;
            }
            let c = photo.pose.to_camera(map.camera.pose.to_world([(x as f64 - lens.cx) / lens.fx * z, -(y as f64 - lens.cy) / lens.fy * z, -z]));
            let far = norm(c);
            let (i, j) = (c[0].atan2(-c[2]).to_degrees() + REACH as f64, (-c[1] / far.max(1e-9)).asin().to_degrees() + REACH as f64);
            if i >= 0.0 && j >= 0.0 && i < SIDE as f64 && j < SIDE as f64 {
                let cell = &mut out[j as usize * SIDE + i as usize];
                *cell = cell.min(far as f32);
            }
        }
    }
    out
}

/// How far off each cell is, and whether that was measured there or close by. A cell without any depth takes the next one's.
fn distances(maps: &[Vec<f32>]) -> Vec<(f64, bool)> {
    let mut out: Vec<(f64, bool)> = (0..SIDE * SIDE)
        .map(|i| {
            let mut seen: Vec<f32> = maps.iter().map(|m| m[i]).filter(|v| v.is_finite()).collect();
            seen.sort_unstable_by(f32::total_cmp);
            // Not the very nearest, which may be a stray point.
            seen.get(seen.len() / 4).map_or((f64::NAN, false), |v| (f64::from(*v), true))
        })
        .collect();
    let mut next: VecDeque<(usize, u32)> = out.iter().enumerate().filter(|(_, d)| d.1).map(|(i, _)| (i, 0)).collect();
    while let Some((i, steps)) = next.pop_front() {
        let (x, y) = (i % SIDE, i / SIDE);
        for (ok, j) in [(x > 0, i.wrapping_sub(1)), (x + 1 < SIDE, i + 1), (y > 0, i.wrapping_sub(SIDE)), (y + 1 < SIDE, i + SIDE)] {
            if ok && out[j].0.is_nan() {
                out[j] = (out[i].0, steps < BESIDE);
                next.push_back((j, steps + 1));
            }
        }
    }
    out
}

/// How well a moment shows a cell, from 0, not at all, to 1, as the photo would.
fn shows(shot: &Shot, eye: V3, cell: &Cell, (far, known): (f64, bool)) -> f64 {
    let camera = &shot.map.camera;
    let place = cell.way.map(|v| v * far);
    let p = [0, 1, 2].map(|i| eye[i] + place[i]);
    let (x, y, z) = camera.pixel(camera.pose.to_camera(p));
    let (w, h) = (camera.width as f64, camera.height as f64);
    if !(z > 0.1 && x >= 0.01 * w && y >= 0.01 * h && x < 0.99 * w - 1.0 && y < 0.99 * h - 1.0) {
        return 0.0;
    }
    if known {
        let there = shot.map.metres(x.round() as usize, y.round() as usize);
        if (there - z).abs() > 0.06 + 0.06 * z {
            return 0.0; // something else is in the way
        }
    } else if norm(sub(camera.pose.place, eye)) > 0.06 * far {
        return 0.0; // the distance is a guess, which only serves from almost the same place
    }
    let from = sub(p, camera.pose.place);
    let off = (dot(from, place) / (norm(from) * far)).clamp(-1.0, 1.0).acos().to_degrees();
    (-off / ASIDE).exp() * (far / norm(from)).min(1.0) / (1.0 + (shot.smear / SMEARED).powi(2))
}

/// What a view adds, in millionths of the photo. Sines and the like differ in their last digits from one machine to the next, up to a
/// billionth here, so views as good as each other are told apart by their number.
fn rank(share: f64) -> i64 {
    (share * 1e6).round() as i64
}

/// The views that together show most, with what each adds to the others: one after the other, and then each is
/// exchanged while that helps.
fn choose(cells: &[Cell], views: &[Vec<f32>], whole: f64, most: usize) -> Result<Vec<(usize, f64)>, Error> {
    let adds = |others: &[usize], k: usize| -> f64 {
        cells
            .iter()
            .enumerate()
            .filter(|(_, c)| c.counts > 0.0)
            .map(|(i, c)| {
                let had = others.iter().map(|&o| views[o][i]).fold(0.0, f32::max);
                c.counts * f64::from((views[k][i] - had).max(0.0))
            })
            .sum()
    };
    let best = |others: &[usize]| -> Result<Option<usize>, Error> {
        let all = each(0..views.len(), |k, _| Ok(adds(others, k)))?;
        Ok(all.into_iter().map(|a| rank(a / whole)).enumerate().filter(|a| a.1 > rank(LITTLE)).max_by_key(|&(k, r)| (r, Reverse(k))).map(|a| a.0))
    };
    let mut picks: Vec<usize> = Vec::new();
    while picks.len() < most {
        let Some(k) = best(&picks)? else { break };
        picks.push(k);
    }
    for i in 0..picks.len() {
        let mut others = picks.clone();
        others.remove(i);
        if let Some(k) = best(&others)? {
            picks[i] = k;
        }
    }
    let alone = |i: usize| {
        let mut others = picks.clone();
        let k = others.remove(i);
        (k, adds(&others, k))
    };
    Ok((0..picks.len()).map(alone).collect())
}

fn way(cells: &[Cell], views: &[Vec<f32>], k: usize) -> [f64; 2] {
    let mut sum = [0.0; 2];
    for (c, v) in cells.iter().zip(&views[k]) {
        for (s, side) in sum.iter_mut().zip(c.side) {
            *s += c.counts * f64::from(*v) * side;
        }
    }
    let long = sum[0].hypot(sum[1]).max(1e-9);
    sum.map(|v| v / long)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{Lens, Pose};

    const WIDE: usize = 64;

    /// A camera at `place`, turned to the right by so many degrees. Its picture is 64 x 64 pixels and 53 degrees wide.
    fn camera(place: V3, right: f64) -> Camera {
        let (s, c) = right.to_radians().sin_cos();
        let pose = Pose::new(&[[c, 0.0, -s, place[0]], [0.0, 1.0, 0.0, place[1]], [s, 0.0, c, place[2]], [0.0, 0.0, 0.0, 1.0]]).unwrap();
        Camera { lens: Lens::new(64.0, 64.0, 31.5, 31.5).unwrap(), pose, width: WIDE, height: WIDE }
    }

    /// What it sees in the middle of a room of 4 x 4 x 4 m, `door` metres in front of the wall ahead for what lies 0.5 m around the middle.
    fn shot(place: V3, right: f64, smear: f64, door: f64) -> Shot {
        let camera = camera(place, right);
        let Lens { fx, fy, cx, cy } = camera.lens;
        let mm = (0..WIDE * WIDE).map(|i| {
            let way = camera.pose.rotate([((i % WIDE) as f64 - cx) / fx, -((i / WIDE) as f64 - cy) / fy, -1.0]);
            let wall = (0..3).map(|k| ((2.0 * way[k].signum() - place[k]) / way[k]).abs()).fold(f64::INFINITY, f64::min);
            let near = (door - 2.0 - place[2]) / way[2];
            let there = near > 0.0 && (0..2).all(|k| (place[k] + near * way[k]).abs() < 0.5);
            (if there { wall.min(near) } else { wall } * 1000.0) as u16
        });
        Shot { map: DepthMap::new(WIDE, WIDE, mm.collect(), camera.lens, camera.pose, 1.0).unwrap(), smear }
    }

    const HERE: V3 = [0.0; 3];

    fn found(shots: &[Shot], most: usize) -> Around {
        around(&camera(HERE, 0.0), shots, 0, most).unwrap()
    }

    #[test]
    fn one_to_each_side_says_more_than_two_to_one() {
        let a = found(&[shot(HERE, 0.0, 0.0, 0.0), shot(HERE, 30.0, 0.0, 0.0), shot(HERE, 33.0, 0.0, 0.0), shot(HERE, -25.0, 0.0, 0.0)], 2);
        assert_eq!(a.best.iter().map(|b| b.shot).collect::<Vec<_>>(), [2, 3]);
        assert!(a.best[0].way[0] > 0.95 && a.best[1].way[0] < -0.95, "{a:?}");
        assert!(a.best[0].adds > a.best[1].adds && a.moved.is_empty());
    }

    #[test]
    fn one_that_shows_nothing_new_is_none() {
        assert_eq!(found(&[shot(HERE, 0.0, 0.0, 0.0), shot(HERE, 1.0, 0.0, 0.0)], 3), Around::default());
    }

    #[test]
    fn the_sharper_of_two_is_taken() {
        let a = found(&[shot(HERE, 0.0, 0.0, 0.0), shot(HERE, 32.0, 6.0, 0.0), shot(HERE, 30.0, 0.0, 0.0)], 1);
        assert_eq!(a.best[0].shot, 2);
        let b = found(&[shot(HERE, 0.0, 0.0, 0.0), shot(HERE, 32.0, 0.0, 0.0), shot(HERE, 30.0, 0.0, 0.0)], 1);
        assert_eq!(b.best[0].shot, 1);
    }

    /// To the left and to the right there is as much to see. Rounding, which differs between machines, must not decide.
    #[test]
    fn of_two_as_good_the_earlier_is_taken() {
        for side in [30.0, -30.0] {
            let shots = [shot(HERE, 0.0, 0.0, 0.0), shot(HERE, side, 0.0, 0.0), shot(HERE, -side, 0.0, 0.0)];
            assert_eq!(found(&shots, 1).best[0].shot, 1);
            assert_eq!(found(&shots, 2).best.iter().map(|b| b.shot).collect::<Vec<_>>(), [1, 2]);
        }
    }

    #[test]
    fn one_from_before_something_moved_is_left_out() {
        for (then, now) in [(1.0, 0.0), (0.0, 1.0)] {
            let a = found(&[shot(HERE, 0.0, 0.0, now), shot(HERE, 20.0, 0.0, then), shot(HERE, -20.0, 0.0, now)], 3);
            assert_eq!((a.moved, a.best.len(), a.best[0].shot), (vec![1], 1, 2));
        }
    }

    /// The last sees nothing of what the first does, but the one between them saw the door elsewhere.
    #[test]
    fn a_door_beside_the_photo_is_found_by_those_between() {
        let mut shots = vec![shot(HERE, -50.0, 0.0, 1.0); EVERY];
        shots.extend([shot(HERE, -22.0, 0.0, 1.0), shot(HERE, 10.0, 0.0, 0.0)]);
        assert_eq!(still(&shots, 0).unwrap(), [true, true, true, true, true, true, false]);
        shots.remove(EVERY);
        assert_eq!(still(&shots, 0).unwrap(), [true; 6]);
    }

    /// From half a metre aside the same things stand elsewhere in the picture: that is no movement.
    #[test]
    fn a_step_aside_is_no_movement() {
        let a = found(&[shot(HERE, 0.0, 0.0, 1.0), shot([0.5, 0.0, 0.3], 25.0, 0.0, 1.0)], 3);
        assert!(a.moved.is_empty() && a.best[0].shot == 1, "{a:?}");
    }

    /// The whole picture lies 27 to 80 degrees to the right, and all of it is a wall 2 to 2.8 m off.
    #[test]
    fn a_cell_is_as_far_as_the_maps_show_it() {
        let far = distances(&[nearest(&camera(HERE, 0.0), &shot(HERE, 53.0, 0.0, 0.0).map)]);
        let at = |right: usize| far[REACH * SIDE + REACH + right];
        assert!((at(60).0 - 2.0 / 60.5_f64.to_radians().sin()).abs() < 0.04 && at(60).1);
        assert!(!at(10).1 && !at(10).0.is_nan());
    }

    #[test]
    fn what_no_walk_has_is_refused() {
        let one = shot(HERE, 0.0, 0.0, 0.0);
        assert!(around(&camera(HERE, 0.0), &[], 0, 3).is_err());
        assert!(around(&camera(HERE, 0.0), std::slice::from_ref(&one), 1, 3).is_err());
        assert!(around(&camera(HERE, 0.0), &vec![one.clone(); MOST_SHOTS + 1], 0, 3).is_err());
        assert!(around(&camera(HERE, 0.0), &[Shot { smear: f64::NAN, ..one }], 0, 3).is_err());
    }
}
