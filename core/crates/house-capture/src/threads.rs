//! The one place where work is split over threads. Nothing else in this library starts any, or waits for one.

use std::any::Any;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::sync::OnceLock;

use rayon::prelude::*;

use crate::Error;

/// Tells a piece of work that another one has failed, so that nobody needs its result any more.
pub struct Stop(OnceLock<Error>);

impl Stop {
    pub fn now(&self) -> bool {
        self.0.get().is_some()
    }
}

/// Does `work` for each item, several at a time, and gives the results in the order of the items.
///
/// The first error is returned, and a panic is one. What has not begun by then is left out, and work that takes long may ask
/// its [`Stop`]. A piece that fails has ended like any other, so there is never one to wait for in vain.
pub fn each<T: Send, R: Send>(items: impl IntoIterator<Item = T>, work: impl Fn(T, &Stop) -> Result<R, Error> + Sync) -> Result<Vec<R>, Error> {
    let stop = Stop(OnceLock::new());
    let items: Vec<T> = items.into_iter().collect();
    let done: Vec<Option<R>> = items
        .into_par_iter()
        .map(|item| {
            if stop.now() {
                return None;
            }
            let result = catch_unwind(AssertUnwindSafe(|| work(item, &stop))).unwrap_or_else(|panic| Err(Error::Panic(said(&*panic))));
            result.map_err(|e| stop.0.set(e)).ok()
        })
        .collect();
    match stop.0.into_inner() {
        Some(first) => Err(first),
        None => Ok(done.into_iter().flatten().collect()),
    }
}

/// How many pieces are worked on at a time, for work that needs memory for each.
pub fn number() -> usize {
    rayon::current_num_threads()
}

/// Sorts by what `key` gives, on all threads.
pub(crate) fn sort<T: Send, K: Ord>(items: &mut [T], key: impl Fn(&T) -> K + Sync) {
    items.par_sort_unstable_by_key(key);
}

fn said(panic: &(dyn Any + Send)) -> String {
    let text = panic.downcast_ref::<String>().map(String::as_str).or_else(|| panic.downcast_ref::<&str>().copied());
    text.unwrap_or("it did not say why").to_owned()
}

#[cfg(test)]
mod tests {
    use std::time::{Duration, Instant};

    use super::*;

    const WRONG: Error = Error::Invalid("wrong");

    #[test]
    fn results_keep_the_order_of_the_items() {
        assert_eq!(each(0..100, |i, _| Ok(2 * i)), Ok((0..100).map(|i| 2 * i).collect()));
    }

    #[test]
    fn one_that_fails_is_the_answer() {
        assert_eq!(each(0..100, |i, _| if i == 7 { Err(WRONG) } else { Ok(i) }), Err(WRONG));
    }

    #[test]
    fn one_that_panics_is_an_error() {
        assert_eq!(each(0..100, |i, _| if i == 7 { panic!("no {i}") } else { Ok(i) }), Err(Error::Panic("no 7".into())));
    }

    /// The first piece would go on until its limit if nobody told it to stop.
    #[test]
    fn the_others_are_told_to_stop() {
        let pool = rayon::ThreadPoolBuilder::new().num_threads(2).build().unwrap();
        let limit = Instant::now() + Duration::from_secs(5);
        let work = |i, stop: &Stop| {
            while i == 0 && !stop.now() {
                assert!(Instant::now() < limit, "nobody said stop");
                std::thread::yield_now();
            }
            Err::<(), _>(WRONG)
        };
        assert_eq!(pool.install(|| each(0..2, work)), Err(WRONG));
        assert!(Instant::now() < limit);
    }

    #[test]
    fn what_has_not_begun_is_left_out() {
        let pool = rayon::ThreadPoolBuilder::new().num_threads(1).build().unwrap();
        let begun = std::sync::atomic::AtomicUsize::new(0);
        let work = |_, _: &Stop| {
            begun.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
            Err::<(), _>(WRONG)
        };
        assert_eq!(pool.install(|| each(0..1000, work)), Err(WRONG));
        assert_eq!(begun.into_inner(), 1);
    }
}
