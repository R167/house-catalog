//! A grid of cells in space, kept as hash tables. It is split into [`SHARDS`] parts by where a cell lies, never by thread:
//! each part is filled by one thread at a time and in the order of the input, so the sums are the same for any number of threads.

use rayon::prelude::*;

use crate::V3;

pub(crate) const SHARDS: usize = 64;
const HALF: i64 = 1 << 18;
const MASK: i64 = (1 << 19) - 1;

/// A cell, as one number that orders cells by x, y and z.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Default)]
pub(crate) struct Key(i64);

impl Key {
    /// For a place within 2^18 cells of the origin.
    pub fn new(p: V3, size: f64) -> Self {
        let [x, y, z] = p.map(|v| (v / size).floor() as i64 + HALF);
        Self::of([x, y, z])
    }

    fn of([x, y, z]: [i64; 3]) -> Self {
        Self((x & MASK) << 38 | (y & MASK) << 19 | z & MASK)
    }

    /// The six ways a surface can face are kept apart, so that corners stay sharp.
    pub fn facing(p: V3, size: f64, n: V3) -> Self {
        let mut a = 0;
        for i in 1..3 {
            if n[i].abs() > n[a].abs() {
                a = i;
            }
        }
        Self(Self::new(p, size).0 * 6 + 2 * a as i64 + i64::from(n[a] > 0.0))
    }

    fn parts(self) -> [i64; 3] {
        [self.0 >> 38, self.0 >> 19 & MASK, self.0 & MASK]
    }

    /// Of a facing key, the lowest corner of its cell.
    pub fn corner(self, size: f64) -> V3 {
        Self(self.0 / 6).parts().map(|i| (i - HALF) as f64 * size)
    }

    /// The cell that lies so many cells away.
    pub fn beside(self, by: [i64; 3]) -> Self {
        let p = self.parts();
        Self::of([p[0] + by[0], p[1] + by[1], p[2] + by[2]])
    }

    /// Of a facing key, the block of 32 x 32 x 32 cells it lies in.
    pub fn block(self) -> i64 {
        (self.0 / 6) & !(31 << 38 | 31 << 19 | 31)
    }

    fn mixed(v: i64) -> u64 {
        let v = (v as u64).wrapping_mul(0x9E37_79B9_7F4A_7C15);
        (v ^ v >> 32).wrapping_mul(0xD6E8_FEB8_6659_FD93)
    }

    /// Neighbours share a part, so that what one map shows stays together in memory.
    pub fn shard(self) -> usize {
        (Self::mixed(self.block()) >> 58) as usize
    }
}

pub(crate) trait Cell {
    fn key(&self) -> Key;
}

/// A hash table from the key to the cell. Cells stay in the order in which they came.
pub(crate) struct Table<T> {
    slots: Vec<u32>,
    pub cells: Vec<T>,
}

impl<T> Default for Table<T> {
    fn default() -> Self {
        Self { slots: Vec::new(), cells: Vec::new() }
    }
}

impl<T: Cell> Table<T> {
    fn first(&self, key: Key) -> usize {
        (Key::mixed(key.0) >> 20) as usize & (self.slots.len() - 1)
    }

    pub fn get(&self, key: Key) -> Option<&T> {
        if self.slots.is_empty() {
            return None;
        }
        let mut i = self.first(key);
        loop {
            match self.slots[i] {
                0 => return None,
                at => {
                    let cell = &self.cells[at as usize - 1];
                    if cell.key() == key {
                        return Some(cell);
                    }
                }
            }
            i = (i + 1) & (self.slots.len() - 1);
        }
    }

    pub fn entry(&mut self, key: Key, new: impl FnOnce() -> T) -> &mut T {
        if self.cells.len() * 4 >= self.slots.len() * 3 {
            self.grow();
        }
        let mut i = self.first(key);
        loop {
            match self.slots[i] {
                0 => {
                    if self.cells.len() == self.cells.capacity() {
                        // By a quarter and not to twice the size: these are most of the memory.
                        self.cells.reserve_exact(self.cells.len() / 4 + 64);
                    }
                    self.cells.push(new());
                    self.slots[i] = u32::try_from(self.cells.len()).expect("a part of the grid has fewer than 2^32 cells");
                    return self.cells.last_mut().expect("just added");
                }
                at if self.cells[at as usize - 1].key() == key => return &mut self.cells[at as usize - 1],
                _ => i = (i + 1) & (self.slots.len() - 1),
            }
        }
    }

    fn grow(&mut self) {
        let size = (self.slots.len() * 2).max(64);
        self.slots = Vec::new();
        self.slots = vec![0; size];
        for at in 0..self.cells.len() {
            let mut i = self.first(self.cells[at].key());
            while self.slots[i] != 0 {
                i = (i + 1) & (size - 1);
            }
            self.slots[i] = at as u32 + 1;
        }
    }
}

/// The tables of all parts.
pub(crate) struct Grid<T> {
    pub shards: Vec<Table<T>>,
}

impl<T: Cell + Send + Sync> Grid<T> {
    pub fn new() -> Self {
        Self { shards: (0..SHARDS).map(|_| Table::default()).collect() }
    }

    pub fn get(&self, key: Key) -> Option<&T> {
        self.shards[key.shard()].get(key)
    }

    pub fn len(&self) -> usize {
        self.shards.iter().map(|t| t.cells.len()).sum()
    }

    /// A grid of every item of all lists.
    pub fn gather<I: Sync>(
        lists: &[Vec<I>],
        key: impl Fn(&I) -> Key + Sync,
        new: impl Fn(Key, &I) -> T + Sync,
        add: impl Fn(&mut T, &I) + Sync,
    ) -> Self {
        let mut grid = Self::new();
        grid.add(lists, key, new, add);
        grid
    }

    /// Adds every item of all lists, in their order, to the cell of its key.
    pub fn add<I: Sync>(
        &mut self,
        lists: &[Vec<I>],
        key: impl Fn(&I) -> Key + Sync,
        new: impl Fn(Key, &I) -> T + Sync,
        add: impl Fn(&mut T, &I) + Sync,
    ) {
        let routes: Vec<Vec<Vec<u32>>> = lists
            .par_iter()
            .map(|items| {
                let mut to = vec![Vec::new(); SHARDS];
                for (i, item) in items.iter().enumerate() {
                    to[key(item).shard()].push(i as u32);
                }
                to
            })
            .collect();
        self.shards.par_iter_mut().enumerate().for_each(|(s, table)| {
            for (items, route) in lists.iter().zip(&routes) {
                for &i in &route[s] {
                    let item = &items[i as usize];
                    let k = key(item);
                    add(table.entry(k, || new(k, item)), item);
                }
            }
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Count(Key, u32);

    impl Cell for Count {
        fn key(&self) -> Key {
            self.0
        }
    }

    #[test]
    fn a_table_finds_what_was_put_in() {
        let mut table = Table::default();
        let key = |i: i64| Key::new([(i % 50) as f64 * 0.01 + 0.005, -((i / 50) as f64) * 0.01 - 0.005, -0.005], 0.01);
        for round in 0..3 {
            for i in 0..10_000 {
                table.entry(key(i), || Count(key(i), 0)).1 += 1;
            }
            assert_eq!(table.cells.len(), 10_000);
            assert!(table.cells.iter().all(|c| c.1 == round + 1));
        }
        assert!(table.get(key(9_999)).is_some());
        assert!(table.get(key(10_000)).is_none());
    }

    #[test]
    fn a_key_knows_its_cell() {
        for p in [[0.014, -0.026, 3.0001], [-1999.0, 1999.0, 0.0]] {
            for n in [[0.0, 0.0, 1.0], [-1.0, 0.2, 0.3]] {
                let corner = Key::facing(p, 0.01, n).corner(0.01);
                for i in 0..3 {
                    assert!((-1e-9..0.01 + 1e-9).contains(&(p[i] - corner[i])));
                }
            }
        }
        let k = Key::new([0.0; 3], 0.05);
        assert_eq!(k.beside([1, -1, 0]), Key::new([0.07, -0.02, 0.01], 0.05));
        assert_ne!(Key::facing([0.0; 3], 0.01, [1.0, 0.0, 0.0]), Key::facing([0.0; 3], 0.01, [-1.0, 0.0, 0.0]));
    }
}
