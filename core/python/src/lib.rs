//! The Python module: numpy arrays in and out, and nothing that is not in the library.

use ::house_capture as hc;
use numpy::{
    AllowTypeChange, IntoPyArray, PyArray1, PyArray2, PyArrayLike1, PyArrayLike2, PyArrayLikeDyn, PyArrayMethods, PyReadonlyArray2, PyReadonlyArray3,
    PyReadwriteArray2, PyReadwriteArray3, PyUntypedArrayMethods,
};
use pyo3::exceptions::{PyRuntimeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::PyDict;

type Matrix<'py> = PyArrayLike2<'py, f64, AllowTypeChange>;

fn refused(e: hc::Error) -> PyErr {
    match e {
        hc::Error::Panic(_) => PyRuntimeError::new_err(e.to_string()),
        _ => PyValueError::new_err(e.to_string()),
    }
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

/// Makes one clean cloud out of the depth maps of a walk: `add` each in order, then `finish`.
///
/// `maps` is how many are coming at most, `first` and `last` their times in seconds. `streamed` is false for the maps of
/// single photos. All cores are used, or as many as RAYON_NUM_THREADS says; the result is the same.
#[pyclass(module = "house_capture")]
struct Fusion(Option<hc::Fusion>);

#[pymethods]
impl Fusion {
    #[new]
    #[pyo3(signature = (maps, first, last, *, voxel=0.01, streamed=true, most_cells=60_000_000))]
    fn new(maps: usize, first: f64, last: f64, voxel: f64, streamed: bool, most_cells: usize) -> PyResult<Self> {
        let settings = hc::Settings { voxel, maps, span: (first, last), streamed, most_cells };
        Ok(Self(Some(hc::Fusion::new(settings).map_err(refused)?)))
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
        let fusion = self.0.as_mut().ok_or_else(done)?;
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
        py.detach(|| fusion.add(hc::View { time, map, picture })).map_err(refused)
    }

    /// The cloud as a dict: `p` places (float64) and `n` directions (float32), N x 3, `c` colours (uint8) and `maps`, how many
    /// saw each point (uint16). Then numbers: `cells` before and `drawn` after points were drawn together, and the points left
    /// out as `seen_through`, `alone` and `seen_once`. The points are in the order of their cells.
    fn finish<'py>(&mut self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let fusion = self.0.take().ok_or_else(done)?;
        let cloud = py.detach(|| fusion.finish()).map_err(refused)?;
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
    let (w, h, mm) = py.detach(|| hc::sure_depth(block)).map_err(refused)?;
    mm.into_pyarray(py).reshape([h, w])
}

/// Share of fine detail in a picture (height x width x 3, uint8), for choosing between neighbours that show the same.
#[pyfunction]
fn sharpness(rgb: PyReadonlyArray3<'_, u8>) -> PyResult<f64> {
    let &[h, w, 3] = rgb.shape() else { return Err(PyValueError::new_err("a picture is height x width x 3")) };
    let rgb: Vec<u8> = rgb.as_array().iter().copied().collect();
    Ok(hc::sharpness(w, h, &rgb))
}

type Column<'py, T> = PyArrayLike1<'py, T, AllowTypeChange>;
type Map<'py> = (PyReadonlyArray2<'py, u16>, Matrix<'py>, Matrix<'py>);

fn triples(a: &Matrix<'_>) -> PyResult<Vec<[f64; 3]>> {
    let a = a.as_array();
    if a.ncols() != 3 {
        return Err(PyValueError::new_err("an array of N x 3 was expected"));
    }
    Ok(a.rows().into_iter().map(|r| [r[0], r[1], r[2]]).collect())
}

fn depth_maps(maps: &[Map<'_>]) -> PyResult<Vec<hc::DepthMap>> {
    maps.iter()
        .map(|(mm, k, t)| {
            let (h, w) = (mm.shape()[0], mm.shape()[1]);
            if w.saturating_mul(h) > hc::MAX_PIXELS {
                return Err(PyValueError::new_err("a depth map of an impossible size"));
            }
            hc::DepthMap::new(w, h, mm.as_array().iter().copied().collect(), lens(k)?, pose(t)?, 1.0).map_err(refused)
        })
        .collect()
}

/// Weighted means of points in small cells of `size` metres; the six ways a surface can face are kept apart.
#[pyclass(module = "house_capture")]
struct Cells(hc::Cells);

#[pymethods]
impl Cells {
    #[new]
    #[pyo3(signature = (size, most_cells=60_000_000))]
    fn new(size: f64, most_cells: usize) -> PyResult<Self> {
        hc::Cells::new(size, most_cells).map(Self).map_err(refused)
    }

    /// Adds points `p` that look along `n` (both N x 3) with weights `w`.
    fn add(&mut self, py: Python<'_>, p: Matrix<'_>, n: Matrix<'_>, w: Column<'_, f64>) -> PyResult<()> {
        let (p, n, w) = (triples(&p)?, triples(&n)?, w.as_array().to_vec());
        py.detach(|| self.0.add(&p, &n, &w)).map_err(refused)
    }

    /// Places (float64), directions (float32), weights (float32) and how many times something was added to each (uint32),
    /// in the order of the cells.
    #[expect(clippy::type_complexity, reason = "four arrays")]
    fn means<'py>(
        &self,
        py: Python<'py>,
    ) -> PyResult<(Bound<'py, PyArray2<f64>>, Bound<'py, PyArray2<f32>>, Bound<'py, PyArray1<f32>>, Bound<'py, PyArray1<u32>>)> {
        let m = py.detach(|| self.0.means()).map_err(refused)?;
        Ok((rows(py, m.points)?, rows(py, m.normals)?, m.weights.into_pyarray(py), m.times.into_pyarray(py)))
    }
}

/// For each of the places `p` (N x 3) how many points lie in the cells of `size` around it, where each stands for `count` of them.
#[pyfunction]
#[pyo3(signature = (p, count, size=0.05))]
fn crowd<'py>(py: Python<'py>, p: Matrix<'py>, count: Column<'py, u32>, size: f64) -> PyResult<Bound<'py, PyArray1<u64>>> {
    let (p, count) = (triples(&p)?, count.as_array().to_vec());
    Ok(py.detach(|| hc::crowd(&p, &count, size)).map_err(refused)?.into_pyarray(py))
}

/// For each of the places `p` (N x 3): how many of `maps` show it, and how many show something well behind it.
/// A map is (mm, k, pose), as in `Fusion.add`.
#[pyfunction]
#[expect(clippy::type_complexity, reason = "two arrays")]
fn seen_through<'py>(py: Python<'py>, p: Matrix<'py>, maps: Vec<Map<'py>>) -> PyResult<(Bound<'py, PyArray1<u32>>, Bound<'py, PyArray1<u32>>)> {
    let (p, maps) = (triples(&p)?, depth_maps(&maps)?);
    let (yes, no): (Vec<u32>, Vec<u32>) = py.detach(|| hc::seen_through(&p, &maps)).map_err(refused)?.into_iter().unzip();
    Ok((yes.into_pyarray(py), no.into_pyarray(py)))
}

/// Where the camera looked through walls. `maps` as in `seen_through`, but with poses in the frame of the walls, z up.
/// A face is (axis, sign, at, low, (cells along, cells up)): it looks along x (0) or y (1), and its first cell begins at `low`.
/// Gives for each face three arrays of its cells: how often a map saw something behind it, had no depth there, and looked there at all.
#[pyfunction]
#[pyo3(signature = (maps, faces, cell=0.05))]
#[expect(clippy::type_complexity, reason = "three arrays for each face")]
fn look_through<'py>(
    py: Python<'py>,
    maps: Vec<Map<'py>>,
    faces: Vec<(usize, i32, f64, f64, (usize, usize))>,
    cell: f64,
) -> PyResult<Vec<(Bound<'py, PyArray2<u32>>, Bound<'py, PyArray2<u32>>, Bound<'py, PyArray2<u32>>)>> {
    let maps = depth_maps(&maps)?;
    let faces: Vec<hc::Face> = faces.into_iter().map(|(axis, sign, at, low, cells)| hc::Face { axis, ahead: sign > 0, at, low, cells }).collect();
    let looks = py.detach(|| hc::look_through(&maps, &faces, cell)).map_err(refused)?;
    looks
        .into_iter()
        .zip(&faces)
        .map(|(l, f)| {
            let grid = |v: Vec<u32>| v.into_pyarray(py).reshape([f.cells.0, f.cells.1]);
            Ok((grid(l.through)?, grid(l.blind)?, grid(l.seen)?))
        })
        .collect()
}

/// The moments of a walk that together show the most around a photo.
///
/// `photo` is (width, height, k, pose) of the photo as it is stored. `maps` are the depth maps of the moments, as in `seen_through`,
/// at most 200, and `smear` by how many pixels the picture of each is unsharp. `now` is the number of the map nearest to the photo in time.
/// Gives a list of (number of the map, how much it adds, right, down), the best first, and the numbers of those left out as something
/// moved between them and `now`. What one adds is 1 where it is as much as the photo shows; right and down say where that lies,
/// as the photo is stored.
#[pyfunction]
#[pyo3(signature = (photo, maps, smear, now, most=3))]
#[expect(clippy::type_complexity, reason = "two lists")]
fn around<'py>(
    py: Python<'py>,
    photo: (usize, usize, Matrix<'py>, Matrix<'py>),
    maps: Vec<Map<'py>>,
    smear: Vec<f64>,
    now: usize,
    most: usize,
) -> PyResult<(Vec<(usize, f64, f64, f64)>, Vec<usize>)> {
    if maps.len() != smear.len() {
        return Err(PyValueError::new_err("maps and smear are not as many"));
    }
    // Before any map is copied.
    if maps.len() > hc::MOST_SHOTS {
        return Err(PyValueError::new_err("more maps than are compared"));
    }
    let (width, height, k, t) = photo;
    let camera = hc::Camera { lens: lens(&k)?, pose: pose(&t)?, width, height };
    let shots: Vec<hc::Shot> = depth_maps(&maps)?.into_iter().zip(smear).map(|(map, smear)| hc::Shot { map, smear }).collect();
    let found = py.detach(|| hc::around(&camera, &shots, now, most)).map_err(refused)?;
    Ok((found.best.iter().map(|b| (b.shot, b.adds, b.way[0], b.way[1])).collect(), found.moved))
}

#[derive(FromPyObject)]
enum Image<'py> {
    Colours(PyReadwriteArray3<'py, u8>),
    Kinds(PyReadwriteArray2<'py, u8>),
    Heights(PyReadwriteArray2<'py, f64>),
}

/// Paints points into an image as squares of 2 r + 1 pixels; the last point lies on top. `im` is height x width x 3 (uint8) with
/// `colour` N x 3, or height x width (uint8 or float64) with `colour` N.
#[pyfunction]
fn splat(im: Image<'_>, x: Column<'_, i64>, y: Column<'_, i64>, colour: PyArrayLikeDyn<'_, f64, AllowTypeChange>, r: i64) -> PyResult<()> {
    let (x, y, colour) = (x.as_array().to_vec(), y.as_array().to_vec(), colour.as_array());
    let solid = || PyValueError::new_err("the image has to be one piece of memory, by rows");
    let deep = if matches!(im, Image::Colours(_)) { vec![x.len(), 3] } else { vec![x.len()] };
    if colour.shape() != deep {
        return Err(PyValueError::new_err("as many colours as points were expected"));
    }
    let colour: Vec<f64> = colour.iter().copied().collect();
    match im {
        Image::Colours(mut im) => {
            let &[_, w, 3] = im.shape() else { return Err(PyValueError::new_err("a picture is height x width x 3")) };
            let (pixels, _) = im.as_slice_mut().map_err(|_| solid())?.as_chunks_mut::<3>();
            let colour: Vec<[u8; 3]> = colour.as_chunks::<3>().0.iter().map(|c| c.map(|v| v as u8)).collect();
            hc::splat(pixels, w, &x, &y, |i| colour[i], r)
        }
        Image::Kinds(mut im) => {
            let w = im.shape()[1];
            hc::splat(im.as_slice_mut().map_err(|_| solid())?, w, &x, &y, |i| colour[i] as u8, r)
        }
        Image::Heights(mut im) => {
            let w = im.shape()[1];
            hc::splat(im.as_slice_mut().map_err(|_| solid())?, w, &x, &y, |i| colour[i], r)
        }
    }
    .map_err(refused)
}

/// Reads the LiDAR walk of a phone: many depth maps in, one clean point cloud out.
#[pymodule]
fn house_capture(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("__version__", env!("CARGO_PKG_VERSION"))?;
    m.add_class::<Fusion>()?;
    m.add_class::<Cells>()?;
    m.add_function(wrap_pyfunction!(crowd, m)?)?;
    m.add_function(wrap_pyfunction!(seen_through, m)?)?;
    m.add_function(wrap_pyfunction!(look_through, m)?)?;
    m.add_function(wrap_pyfunction!(around, m)?)?;
    m.add_function(wrap_pyfunction!(splat, m)?)?;
    m.add_function(wrap_pyfunction!(sure_depth, m)?)?;
    m.add_function(wrap_pyfunction!(sharpness, m)?)
}
