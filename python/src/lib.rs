//! The Python module: numpy arrays in and out, and nothing that is not in the library.

use ::house_capture as hc;
use numpy::{AllowTypeChange, IntoPyArray, PyArray2, PyArrayLike2, PyArrayMethods, PyReadonlyArray2, PyReadonlyArray3, PyUntypedArrayMethods};
use pyo3::exceptions::{PyRuntimeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::PyDict;

type Matrix<'py> = PyArrayLike2<'py, f64, AllowTypeChange>;

fn refused(e: hc::Error) -> PyErr {
    PyValueError::new_err(e.to_string())
}

fn matrix<const N: usize>(m: &Matrix<'_>) -> PyResult<[[f64; N]; N]> {
    let m = m.as_array();
    if m.shape() != [N, N] {
        return Err(PyValueError::new_err(format!("a matrix of {N} x {N} was expected")));
    }
    Ok(std::array::from_fn(|i| std::array::from_fn(|j| m[[i, j]])))
}

fn lens(k: &Matrix<'_>) -> PyResult<hc::Lens> {
    let k = matrix::<3>(k)?;
    hc::Lens::new(k[0][0], k[1][1], k[0][2], k[1][2]).map_err(refused)
}

fn pose(t: &Matrix<'_>) -> PyResult<hc::Pose> {
    hc::Pose::new(&matrix::<4>(t)?).map_err(refused)
}

/// Work on threads of our own if a number was asked for, else on those that all share.
fn on<T: Send>(pool: Option<&rayon::ThreadPool>, work: impl FnOnce() -> T + Send) -> T {
    match pool {
        Some(pool) => pool.install(work),
        None => work(),
    }
}

/// Makes one clean cloud out of the depth maps of a walk: `add` each in order, then `finish`.
///
/// `maps` is how many are coming at most, `first` and `last` their times in seconds. `streamed` is false for the maps of
/// single photos. The result is the same for any number of `threads`; without it all cores are used.
#[pyclass(module = "house_capture")]
struct Fusion {
    fusion: Option<hc::Fusion>,
    pool: Option<rayon::ThreadPool>,
}

#[pymethods]
impl Fusion {
    #[new]
    #[pyo3(signature = (maps, first, last, *, voxel=0.01, streamed=true, most_cells=60_000_000, threads=None))]
    fn new(maps: usize, first: f64, last: f64, voxel: f64, streamed: bool, most_cells: usize, threads: Option<usize>) -> PyResult<Self> {
        let settings = hc::Settings { voxel, maps, span: (first, last), streamed, most_cells };
        let pool = match threads {
            Some(n @ 1..=1024) => Some(rayon::ThreadPoolBuilder::new().num_threads(n).build().map_err(|e| PyRuntimeError::new_err(e.to_string()))?),
            Some(_) => return Err(PyValueError::new_err("threads is 1 to 1024")),
            None => None,
        };
        Ok(Self { fusion: Some(hc::Fusion::new(settings).map_err(refused)?), pool })
    }

    /// One more map. `mm` is height x width in millimetres, 0 where the depth is not sure; `k` the lens and `pose` the camera's
    /// place, as matrices; `strong` how much it counts. `picture` is None or (rgb, k, pose) of a picture of that moment.
    /// Raises ValueError for what no phone writes, and when there is more surface than a house has.
    #[pyo3(signature = (time, mm, k, pose, strong=1.0, picture=None))]
    #[expect(clippy::too_many_arguments, reason = "what makes up one map")]
    fn add(
        &mut self,
        py: Python<'_>,
        time: f64,
        mm: PyReadonlyArray2<'_, u16>,
        k: Matrix<'_>,
        pose: Matrix<'_>,
        strong: f64,
        picture: Option<(PyReadonlyArray3<'_, u8>, Matrix<'_>, Matrix<'_>)>,
    ) -> PyResult<()> {
        let fusion = self.fusion.as_mut().ok_or_else(done)?;
        let (h, w) = (mm.shape()[0], mm.shape()[1]);
        if w.saturating_mul(h) > hc::MAX_PIXELS {
            return Err(PyValueError::new_err("a depth map of an impossible size"));
        }
        let map = hc::DepthMap::new(w, h, mm.as_array().iter().copied().collect(), lens(&k)?, self::pose(&pose)?, strong).map_err(refused)?;
        let picture = match picture {
            Some((rgb, k, t)) => {
                let &[h, w, 3] = rgb.shape() else { return Err(PyValueError::new_err("a picture is height x width x 3")) };
                let rgb = rgb.as_slice().map_or_else(|_| rgb.as_array().iter().copied().collect(), <[u8]>::to_vec);
                Some(hc::Picture::new(w, h, rgb, lens(&k)?, self::pose(&t)?).map_err(refused)?)
            }
            None => None,
        };
        let pool = self.pool.as_ref();
        py.detach(|| on(pool, || fusion.add(hc::View { time, map, picture }))).map_err(refused)
    }

    /// The cloud as a dict: `p` places (float64) and `n` directions (float32), N x 3, `c` colours (uint8) and `maps`, how many
    /// saw each point (uint16). Then numbers: `cells` before and `drawn` after points were drawn together, and the points left
    /// out as `seen_through`, `alone` and `seen_once`. The points are in the order of their cells.
    fn finish<'py>(&mut self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let fusion = self.fusion.take().ok_or_else(done)?;
        let pool = self.pool.as_ref();
        let cloud = py.detach(|| on(pool, || fusion.finish())).map_err(refused)?;
        let out = PyDict::new(py);
        out.set_item("p", rows(py, cloud.points)?)?;
        out.set_item("n", rows(py, cloud.normals)?)?;
        out.set_item("c", rows(py, cloud.colours)?)?;
        out.set_item("maps", cloud.maps.into_pyarray(py))?;
        for (name, n) in [
            ("cells", cloud.cells),
            ("drawn", cloud.drawn),
            ("seen_through", cloud.seen_through),
            ("alone", cloud.alone),
            ("seen_once", cloud.seen_once),
        ] {
            out.set_item(name, n)?;
        }
        Ok(out)
    }
}

fn done() -> PyErr {
    PyValueError::new_err("this cloud is finished")
}

/// N x 3, without a copy.
fn rows<T: numpy::Element>(py: Python<'_>, v: Vec<[T; 3]>) -> PyResult<Bound<'_, PyArray2<T>>> {
    let n = v.len();
    v.into_flattened().into_pyarray(py).reshape([n, 3])
}

/// A block of depth.bin as millimetres, height x width: 0 where the phone was not sure (confidence below 2) and where it is
/// nearer than 0.2 m or beyond 60 m. Raises ValueError for a block that is cut off, broken or too large.
#[pyfunction]
fn sure_depth<'py>(py: Python<'py>, block: &[u8]) -> PyResult<Bound<'py, PyArray2<u16>>> {
    let (w, h, mm) = py
        .detach(|| {
            let (w, h, mut mm, confidence) = hc::unpack_depth(block)?;
            for (v, c) in mm.iter_mut().zip(confidence) {
                if c < 2 || *v <= 200 || *v >= 60_000 {
                    *v = 0;
                }
            }
            Ok((w, h, mm))
        })
        .map_err(refused)?;
    mm.into_pyarray(py).reshape([h, w])
}

/// Share of fine detail in a picture (height x width x 3, uint8), for choosing between neighbours that show the same.
#[pyfunction]
fn sharpness(rgb: PyReadonlyArray3<'_, u8>) -> PyResult<f64> {
    let &[h, w, 3] = rgb.shape() else { return Err(PyValueError::new_err("a picture is height x width x 3")) };
    let rgb: Vec<u8> = rgb.as_array().iter().copied().collect();
    Ok(hc::sharpness(w, h, &rgb))
}

/// Reads the LiDAR walk of a phone: many depth maps in, one clean point cloud out.
#[pymodule]
fn house_capture(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("__version__", env!("CARGO_PKG_VERSION"))?;
    m.add_class::<Fusion>()?;
    m.add_function(wrap_pyfunction!(sure_depth, m)?)?;
    m.add_function(wrap_pyfunction!(sharpness, m)?)
}
