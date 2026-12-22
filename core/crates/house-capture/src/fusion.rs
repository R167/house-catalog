//! One clean point cloud out of every depth map of a walk.
//!
//! 1. Each depth map gives points with a direction. Unsure, far, edge-on and edge pixels are left out.
//! 2. Points are averaged in small cells, a near and square view counting for more than a far and slanted one.
//! 3. What other maps look straight through was not really there, or moved: it goes. So does what stands alone.

use std::sync::Arc;

use crate::camera::{FAR_AWAY, ball};
use crate::depth::{DepthMap, FAR, NEAR};
use crate::grid::{Cell, Grid, Key, SHARDS, Table};
use crate::picture::Picture;
use crate::threads::{each, sort};
use crate::{Error, V3, dot, narrow, norm, sub};

/// Maps that are worked on at once. The result does not depend on it.
const BATCH: usize = 32;
/// Most bytes of pictures and maps that wait to be worked on, and that are kept for the colours.
const MOST_WAITING: usize = 256 << 20;
const MOST_KEPT: usize = 2 << 30;
/// Maps that are asked what they see through.
const WITNESSES: usize = 500;
/// Metres from one end of the place to the other.
const EXTENT: f64 = 200.0;
/// Cells of the surface onto which points are drawn, pieces that are judged as one, and the space around that counts as company.
const SURFACE: f64 = 0.04;
const PIECE: f64 = 0.03;
const CROWD: f64 = 0.05;
/// Points that are worked on as one lump, small enough to be left out together where a camera does not see them.
pub(crate) const LUMP: usize = 512;

/// What a [`Fusion`] has to know before the first map.
#[derive(Debug, Clone, Copy)]
pub struct Settings {
    /// Side of a cell in metres.
    pub voxel: f64,
    /// How many maps are coming. Fewer is fine, more is refused.
    pub maps: usize,
    /// Time of the first and the last map, in seconds.
    pub span: (f64, f64),
    /// Whether the maps are a recording. Else each is a photo: every picture is used for colours, and what only one map saw stays.
    pub streamed: bool,
    /// Most cells the grid may hold.
    pub most_cells: usize,
}

impl Default for Settings {
    fn default() -> Self {
        Self { voxel: 0.01, maps: 4000, span: (0.0, 0.0), streamed: true, most_cells: 60_000_000 }
    }
}

/// One depth map of a walk, with the picture of that moment if there is one.
pub struct View {
    pub time: f64,
    pub map: DepthMap,
    pub picture: Option<Picture>,
}

impl View {
    fn bytes(&self) -> usize {
        self.map.bytes() + self.picture.as_ref().map_or(0, |p| p.rgb.len())
    }
}

/// The cloud, its points in the order of their cells.
#[derive(Debug, Default)]
pub struct Cloud {
    pub points: Vec<V3>,
    /// The way each point's surface looks.
    pub normals: Vec<[f32; 3]>,
    pub colours: Vec<[u8; 3]>,
    /// How many maps saw each point.
    pub maps: Vec<u16>,
    /// Cells before and after points were drawn onto the surface around them.
    pub cells: usize,
    pub drawn: usize,
    /// Points left out because maps look through them, because they stand alone, and because one map alone saw them.
    pub seen_through: usize,
    pub alone: usize,
    pub seen_once: usize,
}

/// What a map adds to a cell. The place is from the corner of the cell, so that rounding stays far below what the phone measures.
struct Sample {
    key: Key,
    weight: f64,
    p: [f64; 3],
    n: [f64; 3],
    shine: f64,
    colour: [u8; 3],
}

/// Weighted sums of one cell.
pub(crate) struct Sums {
    pub key: Key,
    weight: f64,
    p: [f64; 3],
    n: [f64; 3],
    colour: [f64; 3],
    /// Weight of the colour.
    shine: f64,
    /// How many maps, and the last of them.
    maps: u32,
    last: u32,
}

impl Cell for Sums {
    fn key(&self) -> Key {
        self.key
    }
}

impl Sums {
    pub fn new(key: Key) -> Self {
        Self { key, weight: 0.0, p: [0.0; 3], n: [0.0; 3], colour: [0.0; 3], shine: 0.0, maps: 0, last: u32::MAX }
    }

    /// Counts maps, not pixels.
    pub fn seen_by(&mut self, map: u32) {
        self.maps += u32::from(self.last != map);
        self.last = map;
    }

    pub fn add(&mut self, p: [f64; 3], n: [f64; 3], weight: f64, colour: [f64; 3], shine: f64) {
        self.weight += weight;
        self.shine += shine;
        for i in 0..3 {
            self.p[i] += p[i] * weight;
            self.n[i] += n[i] * weight;
            self.colour[i] += colour[i] * shine;
        }
    }

    pub fn mean(&self, size: f64) -> Point {
        let corner = self.key.corner(size);
        let n = self.n;
        let long = norm(n).max(1e-9);
        let shine = self.shine.max(1e-12);
        Point {
            p: [0, 1, 2].map(|i| corner[i] + self.p[i] / self.weight),
            n: n.map(|v| v / long),
            weight: self.weight,
            colour: self.colour.map(|v| v / shine),
            maps: self.maps,
        }
    }
}

#[derive(Clone, Copy)]
pub(crate) struct Point {
    pub p: V3,
    pub n: [f64; 3],
    pub weight: f64,
    colour: [f64; 3],
    pub maps: u32,
}

/// A little flat piece of the place.
struct Flat {
    key: Key,
    weight: f64,
    p: V3,
    n: V3,
}

impl Cell for Flat {
    fn key(&self) -> Key {
        self.key
    }
}

/// Points that are judged as one: a single pixel is too noisy a witness.
struct Piece {
    key: Key,
    p: V3,
    points: u32,
    maps: u64,
    verdict: Verdict,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Verdict {
    Keep,
    SeenThrough,
    Alone,
    Once,
}

impl Cell for Piece {
    fn key(&self) -> Key {
        self.key
    }
}

impl Piece {
    fn middle(&self) -> V3 {
        self.p.map(|v| v / f64::from(self.points))
    }
}

pub(crate) struct Company {
    key: Key,
    points: u64,
}

impl Cell for Company {
    fn key(&self) -> Key {
        self.key
    }
}

/// The sharpest picture of a while.
struct Best {
    when: f64,
    sharp: f64,
    map: Arc<DepthMap>,
    picture: Picture,
}

/// Takes the maps of a walk in order and makes the cloud of them.
pub struct Fusion {
    settings: Settings,
    waiting: Vec<View>,
    waiting_bytes: usize,
    taken: usize,
    grid: Grid<Sums>,
    witnesses: Vec<Arc<DepthMap>>,
    best: Vec<Best>,
}

impl Fusion {
    pub fn new(settings: Settings) -> Result<Self, Error> {
        // Smaller cells than this do not fit in a cell's number at the edge of where a phone may be.
        if !(settings.voxel >= FAR_AWAY * 1.01 / f64::from(1 << 18) && settings.voxel <= 1.0) {
            return Err(Error::Invalid("a cell of an impossible size"));
        }
        let ordered = settings.span.0.is_finite() && settings.span.1.is_finite() && settings.span.0 <= settings.span.1;
        if !ordered || settings.maps >= u32::MAX as usize {
            return Err(Error::Invalid("maps of an impossible time or number"));
        }
        Ok(Self { settings, waiting: Vec::new(), waiting_bytes: 0, taken: 0, grid: Grid::new(), witnesses: Vec::new(), best: Vec::new() })
    }

    /// Takes one more map. Every so many of them this does the work for all that wait.
    pub fn add(&mut self, view: View) -> Result<(), Error> {
        if self.taken + self.waiting.len() >= self.settings.maps {
            return Err(Error::Invalid("more maps than were announced"));
        }
        // Outside of what was announced there would be no end to the pictures that are kept.
        let (first, last) = self.settings.span;
        if !(first - 1.0..=last + 1.0).contains(&view.time) {
            return Err(Error::Invalid("a map of an impossible time"));
        }
        self.waiting_bytes += view.bytes();
        self.waiting.push(view);
        if self.waiting.len() >= BATCH || self.waiting_bytes >= MOST_WAITING { self.work() } else { Ok(()) }
    }

    fn work(&mut self) -> Result<(), Error> {
        let views = std::mem::take(&mut self.waiting);
        self.waiting_bytes = 0;
        let voxel = self.settings.voxel;
        let made = each(&views, |v, _| Ok((samples(v, voxel), v.picture.as_ref().map(Picture::sharpness))))?;
        let first = self.taken as u32;
        each(self.grid.shards.iter_mut().enumerate(), |(s, table), _| {
            for (i, ((samples, ends), _)) in made.iter().enumerate() {
                for a in &samples[ends[s]..ends[s + 1]] {
                    let cell = table.entry(a.key, || Sums::new(a.key));
                    cell.add(a.p, a.n, a.weight, a.colour.map(f64::from), a.shine);
                    cell.seen_by(first + i as u32);
                }
            }
            Ok(())
        })?;
        if self.grid.len() > self.settings.most_cells {
            return Err(Error::TooMuch);
        }

        let Settings { maps, span, streamed, .. } = self.settings;
        let apart = (maps / WITNESSES).max(1);
        let every = ((span.1 - span.0) / 600.0).max(0.5);
        for (View { time, map, picture }, (_, sharp)) in views.into_iter().zip(made) {
            let map = Arc::new(map);
            if self.taken.is_multiple_of(apart) {
                self.witnesses.push(map.clone());
            }
            self.taken += 1;
            let (Some(picture), Some(sharp)) = (picture, sharp) else { continue };
            let when = if streamed { (time / every).trunc() } else { time };
            // The maps come in order, so the while it belongs to is mostly the last one.
            match self.best.iter_mut().rev().find(|b| b.when == when) {
                Some(b) if sharp <= b.sharp => {}
                Some(b) => *b = Best { when, sharp, map, picture },
                None => self.best.push(Best { when, sharp, map, picture }),
            }
        }
        let kept: usize = self.best.iter().map(|b| b.map.bytes() + b.picture.rgb.len()).sum();
        if kept > MOST_KEPT { Err(Error::Invalid("more pictures than can be kept")) } else { Ok(()) }
    }

    /// Makes the cloud of all maps.
    pub fn finish(mut self) -> Result<Cloud, Error> {
        self.work()?;
        let Settings { voxel, streamed, .. } = self.settings;
        let mut cloud = Cloud { cells: self.grid.len(), ..Cloud::default() };

        let grid = std::mem::replace(&mut self.grid, Grid::new());
        let mut lists: Vec<Vec<Point>> = each(grid.shards, |t, _| Ok(t.cells.into_iter().map(|c| c.mean(voxel)).collect()))?;
        in_a_house(&lists)?;
        draw_together(&mut lists)?;

        // Once more one point per cell: layers that now lie on each other become one.
        let again = Grid::gather(
            &lists,
            |a| Key::facing(a.p, voxel, a.n),
            |k, _| Sums::new(k),
            |cell, a| {
                let corner = cell.key.corner(voxel);
                cell.add(sub(a.p, corner), a.n, a.weight, a.colour, a.weight);
                cell.maps = cell.maps.saturating_add(a.maps);
            },
        )?;
        drop(lists);
        let mut lists = each(again.shards, |t, _| {
            let mut points: Vec<_> = t.cells.into_iter().map(|c| (c.key, c.mean(voxel))).collect();
            points.sort_unstable_by_key(|(k, _)| (k.block(), *k));
            Ok(points)
        })?;
        cloud.drawn = lists.iter().map(Vec::len).sum();

        let pieces = judge(&lists, &self.witnesses, streamed)?;
        each(&mut lists, |list, _| {
            list.retain_mut(|(_, a)| {
                let verdict = piece_of(&pieces, a).map(|p| p.verdict);
                verdict == Some(Verdict::Keep)
            });
            Ok(())
        })?;
        for p in pieces.shards.iter().flat_map(|t| &t.cells) {
            match p.verdict {
                Verdict::Keep => {}
                Verdict::SeenThrough => cloud.seen_through += p.points as usize,
                Verdict::Alone => cloud.alone += p.points as usize,
                Verdict::Once => cloud.seen_once += p.points as usize,
            }
        }
        drop(pieces);
        self.witnesses.clear();

        each(lists.iter_mut().flat_map(|l| l.chunks_mut(LUMP)), |lump, _| {
            recolour(lump, &self.best);
            Ok(())
        })?;
        self.best.clear();

        let mut order: Vec<(Key, u32, u32)> =
            lists.iter().enumerate().flat_map(|(s, l)| l.iter().enumerate().map(move |(i, (k, _))| (*k, s as u32, i as u32))).collect();
        sort(&mut order, |o| *o);
        let at = |&(_, s, i): &(Key, u32, u32)| &lists[s as usize][i as usize].1;
        cloud.points = column(&order, |o| at(o).p)?;
        cloud.normals = column(&order, |o| narrow(at(o).n))?;
        cloud.colours = column(&order, |o| at(o).colour.map(|v| v.round_ties_even().clamp(0.0, 255.0) as u8))?;
        cloud.maps = column(&order, |o| at(o).maps.min(65535) as u16)?;
        Ok(cloud)
    }
}

/// One value of every item, in their order.
pub(crate) fn column<I: Sync, T: Send>(items: &[I], value: impl Fn(&I) -> T + Sync) -> Result<Vec<T>, Error> {
    let parts = each(items.chunks(1 << 16), |part, _| Ok(part.iter().map(&value).collect::<Vec<T>>()))?;
    Ok(parts.into_iter().flatten().collect())
}

/// What a map shows, sorted by the part of the grid it goes to, and where each part begins.
fn samples(view: &View, voxel: f64) -> (Vec<Sample>, [usize; SHARDS + 1]) {
    let mut found = Vec::new();
    let pose = view.map.camera.pose;
    view.map.points(|a| {
        let (p, n) = (pose.to_world(a.p), pose.rotate(a.n));
        let key = Key::facing(p, voxel, n);
        let (colour, shine) = view.picture.as_ref().and_then(|c| c.paint(p)).unwrap_or_default();
        found.push(Sample { key, weight: a.weight, p: sub(p, key.corner(voxel)), n, shine, colour });
    });
    // Stable: within a part the pixels keep their order.
    found.sort_by_cached_key(|a| a.key.shard() as u8);
    let mut ends = [0; SHARDS + 1];
    for a in &found {
        ends[a.key.shard() + 1] += 1;
    }
    for s in 0..SHARDS {
        ends[s + 1] += ends[s];
    }
    (found, ends)
}

/// Whether the points can be a house: none farther apart than the largest one.
fn in_a_house(lists: &[Vec<Point>]) -> Result<(), Error> {
    let none = ([f64::INFINITY; 3], [f64::NEG_INFINITY; 3]);
    let join = |a: (V3, V3), b: (V3, V3)| ([0, 1, 2].map(|i| a.0[i].min(b.0[i])), [0, 1, 2].map(|i| a.1[i].max(b.1[i])));
    let (low, high) = each(lists, |l, _| Ok(l.iter().fold(none, |a, q| join(a, (q.p, q.p)))))?.into_iter().fold(none, join);
    if (0..3).all(|i| high[i] - low[i] < EXTENT || low[i] > high[i]) { Ok(()) } else { Err(Error::TooFar) }
}

/// The sensor's noise and what is left of the drift: draws each point along its direction onto the surface around it.
fn draw_together(lists: &mut [Vec<Point>]) -> Result<(), Error> {
    let surface = Grid::gather(
        lists,
        |a| Key::facing(a.p, SURFACE, a.n),
        |key, _| Flat { key, weight: 0.0, p: [0.0; 3], n: [0.0; 3] },
        |flat, a| {
            let w = a.weight;
            flat.weight += w;
            for i in 0..3 {
                flat.p[i] += a.p[i] * w;
                flat.n[i] += a.n[i] * w;
            }
        },
    )?;
    // Centre and direction of what all the cells around say. Half a cell each way: eight cells that together reach at least
    // half a cell in every direction.
    let near = |p: V3, n: V3| {
        let (mut w, mut c, mut m) = (0.0, [0.0; 3], [0.0; 3]);
        for a in [-0.5, 0.5] {
            for b in [-0.5, 0.5] {
                for d in [-0.5, 0.5] {
                    let q = [p[0] + a * SURFACE, p[1] + b * SURFACE, p[2] + d * SURFACE];
                    if let Some(flat) = surface.get(Key::facing(q, SURFACE, n)) {
                        w += flat.weight;
                        for i in 0..3 {
                            c[i] += flat.p[i];
                            m[i] += flat.n[i];
                        }
                    }
                }
            }
        }
        let long = norm(m).max(1e-12);
        (c.map(|v| v / f64::max(w, 1e-12)), m.map(|v| v / long), w)
    };
    each(lists.iter_mut().flat_map(|l| l.chunks_mut(LUMP)), |lump, _| {
        for a in lump {
            let n = a.n;
            for round in 0..2 {
                let (c, cn, w) = near(a.p, n);
                if dot(cn, n) > 0.85 && w > a.weight {
                    let step = dot(sub(c, a.p), cn).clamp(-0.03, 0.03);
                    for (v, d) in a.p.iter_mut().zip(cn) {
                        *v += step * d;
                    }
                    if round == 1 {
                        a.n = cn;
                    }
                }
            }
        }
        Ok(())
    })?;
    Ok(())
}

fn piece_of<'a>(pieces: &'a Grid<Piece>, a: &Point) -> Option<&'a Piece> {
    pieces.get(Key::facing(a.p, PIECE, a.n))
}

/// Puts the points together to pieces and says which of them were not really there.
fn judge(lists: &[Vec<(Key, Point)>], witnesses: &[Arc<DepthMap>], streamed: bool) -> Result<Grid<Piece>, Error> {
    let mut pieces = Grid::gather(
        lists,
        |(_, a)| Key::facing(a.p, PIECE, a.n),
        |key, _| Piece { key, p: [0.0; 3], points: 0, maps: 0, verdict: Verdict::Keep },
        |piece, (_, a)| {
            for i in 0..3 {
                piece.p[i] += a.p[i];
            }
            piece.points += 1;
            piece.maps += u64::from(a.maps);
        },
    )?;
    let middles: Vec<Vec<(V3, u32)>> = each(&pieces.shards, |t, _| Ok(t.cells.iter().map(|p| (p.middle(), p.points)).collect()))?;
    let company = company(&middles, CROWD)?;
    each(pieces.shards.iter_mut().zip(&middles), |(Table { cells, .. }, middles), _| {
        // Lumps of what lies together, whatever the order in the table.
        let mut order: Vec<u32> = (0..cells.len() as u32).collect();
        order.sort_unstable_by_key(|&i| (cells[i as usize].key.block(), cells[i as usize].key));
        for lump in order.chunks(LUMP) {
            let mut votes = vec![(0_u32, 0_u32); lump.len()];
            let (middle, radius) = ball(lump.iter().map(|&i| middles[i as usize].0));
            for m in witnesses.iter().filter(|m| m.camera.may_see(middle, radius, NEAR)) {
                for (&i, (yes, no)) in lump.iter().zip(&mut votes) {
                    look_through(m, middles[i as usize].0, yes, no);
                }
            }
            for (&i, (yes, no)) in lump.iter().zip(votes) {
                let cell = &mut cells[i as usize];
                cell.verdict = if f64::from(no) > f64::max(1.0, 0.5 * f64::from(yes)) {
                    Verdict::SeenThrough
                } else if around(&company, middles[i as usize].0, CROWD) < 12 {
                    Verdict::Alone
                } else if streamed && (cell.maps as f64) / f64::from(cell.points) < 1.5 {
                    Verdict::Once
                } else {
                    Verdict::Keep
                };
            }
        }
        Ok(())
    })?;
    Ok(pieces)
}

/// Whether a map shows a point, or something well behind it.
pub(crate) fn look_through(m: &DepthMap, p: V3, yes: &mut u32, no: &mut u32) {
    let (x, y, z) = m.camera.pixel(m.camera.pose.to_camera(p));
    if !(z > NEAR && z < FAR) {
        return;
    }
    let (x, y) = (x.round_ties_even(), y.round_ties_even());
    if !(x >= 2.0 && y >= 2.0 && x < m.camera.width as f64 - 2.0 && y < m.camera.height as f64 - 2.0) {
        return;
    }
    let (x, y) = (x as usize, y as usize);
    let band = 0.05 + 0.02 * z;
    let behind = |d: f64| d > z + 1.6 * band;
    let here = m.metres(x, y);
    *yes += u32::from((here - z).abs() < band);
    // All around has to be farther: next to an edge one pixel says little.
    *no += u32::from(
        behind(here) && behind(m.metres(x, y - 2)) && behind(m.metres(x, y + 2)) && behind(m.metres(x - 2, y)) && behind(m.metres(x + 2, y)),
    );
}

/// Places, each with how many points it stands for, by cell.
pub(crate) fn company(places: &[Vec<(V3, u32)>], size: f64) -> Result<Grid<Company>, Error> {
    // A key without a direction goes to some part of the grid like one with: which part it is has no meaning.
    Grid::gather(places, |(p, _)| Key::new(*p, size), |key, _| Company { key, points: 0 }, |c, (_, n)| c.points += u64::from(*n))
}

/// Points in the cells around a place: a surface has many, a stray has not.
pub(crate) fn around(company: &Grid<Company>, p: V3, size: f64) -> u64 {
    let key = Key::new(p, size);
    let mut total = 0;
    for a in -1..=1 {
        for b in -1..=1 {
            for c in -1..=1 {
                total += company.get(key.beside([a, b, c])).map_or(0, |c| c.points);
            }
        }
    }
    total
}

/// The mean of hundreds of pictures, each off by a few millimetres, is a blur. So every point takes its colour from the one
/// that shows it best.
fn recolour(lump: &mut [(Key, Point)], best: &[Best]) {
    let mut top = [0.0; LUMP];
    let (middle, radius) = ball(lump.iter().map(|a| a.1.p));
    for b in best {
        let camera = &b.map.camera;
        if norm(sub(middle, camera.pose.place)) - radius >= FAR || !camera.may_see(middle, radius, NEAR) {
            continue;
        }
        let root = b.sharp.sqrt();
        for ((_, a), top) in lump.iter_mut().zip(&mut top) {
            let eye = sub(camera.pose.place, a.p);
            let far = norm(eye);
            let cos = dot(eye, a.n) / far;
            if !(far < FAR && cos > 0.2) {
                continue;
            }
            let (x, y, z) = camera.pixel(camera.pose.to_camera(a.p));
            if !(z > NEAR && x >= 0.0 && y >= 0.0 && x < camera.width as f64 - 1.0 && y < camera.height as f64 - 1.0) {
                continue;
            }
            // Not hidden behind something.
            let there = b.map.metres(x.round_ties_even() as usize, y.round_ties_even() as usize);
            let shown = (there - z).abs() < 0.03 + 0.02 * z;
            if !shown {
                continue;
            }
            if let Some((colour, shine)) = b.picture.paint(a.p) {
                let shows = shine * cos * root;
                if shows > *top {
                    *top = shows;
                    a.colour = colour.map(f64::from);
                }
            }
        }
    }
}
