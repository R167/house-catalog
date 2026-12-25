//! Reads the LiDAR walk of a phone: hundreds or thousands of depth maps in, one clean point cloud out.
//!
//! [`Fusion`] takes the maps one after the other and folds them into a grid, so memory follows the size of the place
//! and not the length of the walk. The result is the same for any number of threads.
//!
//! Units are metres, y is up, and a camera looks along its own -z, as in ARKit.

mod around;
mod camera;
mod depth;
mod fusion;
mod grid;
mod picture;
pub mod threads;
mod tools;

pub use around::{Around, Beside, MOST_SHOTS, Shot, around};
pub use camera::{Camera, Lens, Pose};
pub use depth::{DepthMap, FAR, MAX_PIXELS, NEAR, sure_depth, unpack_depth};
pub use fusion::{Cloud, Fusion, Settings, View};
pub use picture::{Picture, sharpness};
pub use tools::{Cells, Face, Looks, Means, crowd, look_through, seen_through, splat};

/// Why something was refused. A capture may come from anybody, so everything that is read has a limit.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Error {
    /// A value that no phone writes.
    Invalid(&'static str),
    /// More cells than the grid may hold.
    TooMuch,
    /// Points farther apart than any house is long.
    TooFar,
    /// A fault in this library, with what it said.
    Panic(String),
}

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Error::Invalid(why) => f.write_str(why),
            Error::TooMuch => f.write_str("the capture has more surface than a house"),
            Error::TooFar => f.write_str("the capture reaches farther than a house"),
            Error::Panic(what) => write!(f, "a fault in house-capture: {what}"),
        }
    }
}

impl std::error::Error for Error {}

pub(crate) type V3 = [f64; 3];

pub(crate) fn dot(a: V3, b: V3) -> f64 {
    a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
}

pub(crate) fn sub(a: V3, b: V3) -> V3 {
    [a[0] - b[0], a[1] - b[1], a[2] - b[2]]
}

pub(crate) fn norm(a: V3) -> f64 {
    dot(a, a).sqrt()
}

pub(crate) fn narrow(a: V3) -> [f32; 3] {
    a.map(|v| v as f32)
}
