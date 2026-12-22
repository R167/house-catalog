//! A phone turns once around in an invented room of 4 x 2.5 x 5 m with a box in it. Somebody stands there at first and then leaves.

use house_capture::{Cloud, DepthMap, Error, Fusion, Lens, Picture, Pose, Settings, View};

const W: usize = 128;
const H: usize = 96;
const TURN: usize = 90;
type Solid = ([f64; 3], [f64; 3]);
const BOX: Solid = ([0.8, -1.4, -2.0], [1.6, -0.7, -1.2]);
const VISITOR: Solid = ([-1.2, -1.4, 0.8], [-0.8, 0.3, 1.2]);
const LOW: [f64; 3] = [-2.0, -1.4, -2.5];
const HIGH: [f64; 3] = [2.0, 1.1, 2.5];

fn settings() -> Settings {
    Settings { maps: 2 * TURN, span: (0.0, 18.0), ..Settings::default() }
}

/// Where a ray enters a box, or where it leaves the room.
fn far(eye: [f64; 3], way: [f64; 3], (low, high): Solid, inside: bool) -> f64 {
    let (mut near, mut out) = (f64::NEG_INFINITY, f64::INFINITY);
    for i in 0..3 {
        let (a, b) = ((low[i] - eye[i]) / way[i], (high[i] - eye[i]) / way[i]);
        near = near.max(a.min(b));
        out = out.min(a.max(b));
    }
    if inside {
        out
    } else if near < out && near > 0.0 {
        near
    } else {
        f64::INFINITY
    }
}

fn view(i: usize) -> View {
    let turn = i as f64 / TURN as f64 * std::f64::consts::TAU;
    let (s, c) = turn.sin_cos();
    let tilt = 0.5 * (turn * 3.0).sin();
    let (st, ct) = tilt.sin_cos();
    let eye = [0.3 * c, 0.0, 0.3 * s];
    // Turned about the upright, then nodding.
    let m = [[c, s * st, s * ct, eye[0]], [0.0, ct, -st, eye[1]], [-s, c * st, c * ct, eye[2]], [0.0, 0.0, 0.0, 1.0]];
    let (lens, pose) = (Lens::new(100.0, 100.0, 63.5, 47.5).unwrap(), Pose::new(&m).unwrap());
    let mut noise = i as u32 + 1;
    let mm = (0..W * H)
        .map(|k| {
            let c = [((k % W) as f64 - 63.5) / 100.0, -((k / W) as f64 - 47.5) / 100.0, -1.0];
            let way = [0, 1, 2].map(|r| m[r][0] * c[0] + m[r][1] * c[1] + m[r][2] * c[2]);
            let mut z = far(eye, way, (LOW, HIGH), true).min(far(eye, way, BOX, false));
            if i < 40 {
                z = z.min(far(eye, way, VISITOR, false));
            }
            noise = noise.wrapping_mul(1_664_525).wrapping_add(1_013_904_223);
            (z * 1000.0 + f64::from(noise >> 24) / 25.6 - 5.0) as u16
        })
        .collect();
    let rgb = (0..W * H).flat_map(|k| [200, 100 + (k % 7) as u8, i as u8]).collect();
    View {
        time: i as f64 / 10.0,
        map: DepthMap::new(W, H, mm, lens, pose, 1.0).unwrap(),
        picture: Some(Picture::new(W, H, rgb, lens, pose).unwrap()),
    }
}

fn cloud(settings: Settings, maps: usize) -> Result<Cloud, Error> {
    let mut fusion = Fusion::new(settings)?;
    for i in 0..maps {
        fusion.add(view(i))?;
    }
    fusion.finish()
}

/// How far a point is from the nearest surface that stays.
fn off(p: [f64; 3]) -> f64 {
    let walls = (0..3).flat_map(|i| [(p[i] - LOW[i]).abs(), (p[i] - HIGH[i]).abs()]).fold(f64::INFINITY, f64::min);
    let out = (0..3).map(|i| (BOX.0[i] - p[i]).max(p[i] - BOX.1[i]).max(0.0).powi(2)).sum::<f64>().sqrt();
    let within = (0..3).map(|i| (p[i] - BOX.0[i]).min(BOX.1[i] - p[i])).fold(f64::INFINITY, f64::min).max(0.0);
    walls.min(out.max(within))
}

#[test]
fn the_cloud_is_the_room() {
    let cloud = cloud(settings(), 2 * TURN).unwrap();
    let n = cloud.points.len();
    assert!(n > 100_000, "{n} points");
    assert_eq!((cloud.normals.len(), cloud.colours.len(), cloud.maps.len()), (n, n, n));
    assert_eq!(n + cloud.seen_through + cloud.alone + cloud.seen_once, cloud.drawn);
    let wrong = cloud.points.iter().filter(|p| off(**p) > 0.01).count();
    assert!(wrong * 1000 < n, "{wrong} of {n} points are more than 1 cm off");
    assert!(cloud.seen_through > 100, "the visitor has to go, and only {} points did", cloud.seen_through);
    assert!(cloud.colours.iter().filter(|c| c[0] == 200).count() * 100 > 99 * n);
    // The way a surface looks is toward the inside of the room.
    let up = cloud.points.iter().zip(&cloud.normals).filter(|(p, _)| p[1] < -1.39);
    assert!(up.clone().count() > 10_000 && up.filter(|(_, n)| n[1] < 0.9).count() * 100 < n);
}

#[test]
fn the_number_of_threads_changes_nothing() {
    let on = |threads| {
        let pool = rayon::ThreadPoolBuilder::new().num_threads(threads).build().unwrap();
        pool.install(|| cloud(settings(), 2 * TURN)).unwrap()
    };
    let one = on(1);
    for threads in [2, 7, 16] {
        let more = on(threads);
        let bits = |c: &Cloud| -> Vec<u64> { c.points.iter().flatten().map(|v| v.to_bits()).collect() };
        assert!(bits(&one) == bits(&more), "{threads} threads");
        assert!(one.normals == more.normals && one.colours == more.colours && one.maps == more.maps, "{threads} threads");
    }
}

#[test]
fn a_capture_from_a_stranger_has_limits() {
    assert_eq!(cloud(Settings { most_cells: 10_000, ..settings() }, TURN).unwrap_err(), Error::TooMuch);
    assert!(matches!(cloud(Settings { maps: 10, ..settings() }, 11), Err(Error::Invalid(_))));
    for voxel in [0.0, -1.0, f64::NAN, 1e-9, 2.0] {
        assert!(Fusion::new(Settings { voxel, ..settings() }).is_err(), "{voxel}");
    }
    assert!(Fusion::new(Settings { span: (0.0, f64::NAN), ..settings() }).is_err());

    assert!(Fusion::new(Settings { span: (5.0, 4.0), ..settings() }).is_err());

    // Pictures are kept by the time they are of, so a time that was not announced is refused.
    let mut fusion = Fusion::new(settings()).unwrap();
    for time in [-9.0, 30.0, f64::NAN, f64::INFINITY] {
        assert!(fusion.add(View { time, ..view(0) }).is_err(), "{time}");
    }
    fusion.add(view(0)).unwrap();
    let mut other = view(1);
    other.map.camera.pose.place[0] += 300.0;
    fusion.add(other).unwrap();
    assert_eq!(fusion.finish().unwrap_err(), Error::TooFar);
}

#[test]
fn little_or_nothing_is_no_error() {
    assert!(cloud(settings(), 0).unwrap().points.is_empty());
    let (lens, pose) = (view(0).map.camera.lens, view(0).map.camera.pose);
    let mut fusion = Fusion::new(settings()).unwrap();
    for (i, (w, h)) in [(1, 1), (5, 5), (300, 2), (64, 48)].into_iter().enumerate() {
        for v in [0, 201, 5000, u16::MAX] {
            let map = DepthMap::new(w, h, vec![v; w * h], lens, pose, 1.0).unwrap();
            fusion.add(View { time: i as f64, map, picture: None }).unwrap();
        }
    }
    fusion.finish().unwrap();
}

#[test]
fn photos_have_a_limit_in_all() {
    let mut fusion = Fusion::new(Settings { maps: 100, streamed: false, ..settings() }).unwrap();
    let (lens, pose) = (view(0).map.camera.lens, view(0).map.camera.pose);
    let refused = (0..100).any(|i| {
        let map = DepthMap::new(8, 8, vec![0; 64], lens, pose, 1.0).unwrap();
        let picture = Picture::new(10_000, 2_000, vec![0; 60_000_000], lens, pose).unwrap();
        fusion.add(View { time: f64::from(i) / 10.0, map, picture: Some(picture) }).is_err()
    });
    assert!(refused);
}
