// A streaming, store-only ZIP writer with ZIP64. Photos do not compress, and a long walk can pass 4 GB, so this
// copies 1 MB at a time and never holds a file. Interrupted exports leave only a .partial, which the next one replaces.
import Foundation
import zlib

enum Zip {
    /// Zips `dir` to `<name>.zip` in `folder`; it unpacks to one folder of the same name. `progress` gets 0...1.
    /// With `stamp`, the time every file in it gets, the same session always makes the same bytes.
    static func export(_ dir: URL, into folder: URL, stamp: DateComponents? = nil, progress: ((Double) -> Void)? = nil) throws -> URL {
        let fm = FileManager.default, name = dir.lastPathComponent
        let out = folder.appendingPathComponent(name + ".zip"), partial = folder.appendingPathComponent(name + ".zip.partial")
        try fm.createDirectory(at: folder, withIntermediateDirectories: true)
        try? fm.removeItem(at: partial)
        try? fm.removeItem(at: out)
        let files = try Finalizer.files(in: dir)
        let total = max(1, files.reduce(0) { $0 + $1.bytes })
        try Data().write(to: partial)
        let h = try FileHandle(forWritingTo: partial)
        defer { try? h.close() }

        let (date, time) = dosTime(stamp ?? Calendar(identifier: .gregorian).dateComponents([.year, .month, .day, .hour, .minute, .second], from: Date()))
        var central = Bytes(), offset: UInt64 = 0, copied: Int64 = 0
        for f in files {
            let path = Array("\(name)/\(f.name)".utf8), size = UInt64(f.bytes), start = offset
            let big = size >= 0xFFFF_FFFF, bigStart = start >= 0xFFFF_FFFF
            func local(_ crc: UInt32) -> Bytes {
                var b = Bytes()
                b.u32(0x0403_4b50); b.u16(big ? 45 : 20); b.u16(0x0800); b.u16(0); b.u16(time); b.u16(date); b.u32(crc)
                b.u32(big ? 0xFFFF_FFFF : UInt32(size)); b.u32(big ? 0xFFFF_FFFF : UInt32(size))
                b.u16(UInt16(path.count)); b.u16(big ? 20 : 0); b.data.append(contentsOf: path)
                if big { b.u16(1); b.u16(16); b.u64(size); b.u64(size) }
                return b
            }
            let head = local(0).data
            try h.write(contentsOf: head)
            let src = try FileHandle(forReadingFrom: dir.appendingPathComponent(f.name))
            defer { try? src.close() }
            var crc: uLong = 0, written: UInt64 = 0
            while try autoreleasepool(invoking: {
                try Task.checkCancellation()        // a send makes way for a walk at once
                guard let d = try src.read(upToCount: 1 << 20), !d.isEmpty else { return false }
                crc = d.withUnsafeBytes { crc32(crc, $0.bindMemory(to: Bytef.self).baseAddress, uInt(d.count)) }
                try h.write(contentsOf: d)
                written += UInt64(d.count)
                copied += Int64(d.count)
                progress?(min(1, Double(copied) / Double(total)))
                return true
            }) {}
            guard written == size else { throw CocoaError(.fileReadCorruptFile) }
            try h.seek(toOffset: start)
            try h.write(contentsOf: local(UInt32(crc)).data)
            try h.seekToEnd()
            offset = start + UInt64(head.count) + size

            central.u32(0x0201_4b50); central.u16(0x031E); central.u16(big || bigStart ? 45 : 20); central.u16(0x0800); central.u16(0)
            central.u16(time); central.u16(date); central.u32(UInt32(crc))
            central.u32(big ? 0xFFFF_FFFF : UInt32(size)); central.u32(big ? 0xFFFF_FFFF : UInt32(size))
            central.u16(UInt16(path.count)); central.u16(UInt16((big || bigStart ? 4 : 0) + (big ? 16 : 0) + (bigStart ? 8 : 0)))
            central.u16(0); central.u16(0); central.u16(0); central.u32(0o100644 << 16)
            central.u32(bigStart ? 0xFFFF_FFFF : UInt32(start)); central.data.append(contentsOf: path)
            if big || bigStart {
                central.u16(1); central.u16(UInt16((big ? 16 : 0) + (bigStart ? 8 : 0)))
                if big { central.u64(size); central.u64(size) }
                if bigStart { central.u64(start) }
            }
        }
        let n = UInt64(files.count), cdSize = UInt64(central.data.count), cdStart = offset
        var tail = Bytes()
        let zip64 = n >= 0xFFFF || cdStart >= 0xFFFF_FFFF || cdSize >= 0xFFFF_FFFF
        if zip64 {
            tail.u32(0x0606_4b50); tail.u64(44); tail.u16(0x031E); tail.u16(45); tail.u32(0); tail.u32(0)
            tail.u64(n); tail.u64(n); tail.u64(cdSize); tail.u64(cdStart)
            tail.u32(0x0706_4b50); tail.u32(0); tail.u64(cdStart + cdSize); tail.u32(1)
        }
        tail.u32(0x0605_4b50); tail.u16(0); tail.u16(0)
        tail.u16(UInt16(min(n, 0xFFFF))); tail.u16(UInt16(min(n, 0xFFFF)))
        tail.u32(UInt32(min(cdSize, 0xFFFF_FFFF))); tail.u32(UInt32(min(cdStart, 0xFFFF_FFFF))); tail.u16(0)
        try h.write(contentsOf: central.data + tail.data)
        try h.synchronize()
        try fm.moveItem(at: partial, to: out)
        return out
    }

    struct Broken: Error {}

    /// Reads a zip that `export` made from `dir` back from the start to the end, and throws unless every file of the session is in it, whole.
    /// `read` gets all its bytes, in order, so that they need not be read a second time.
    static func check(_ zip: URL, of dir: URL, read: ((Data) -> Void)? = nil) throws {
        let f = try FileHandle(forReadingFrom: zip)
        defer { try? f.close() }
        _ = fcntl(f.fileDescriptor, F_NOCACHE, 1)           // what is stored, and not what is still in memory
        let size = try f.seekToEnd()
        func part(_ at: UInt64, _ n: Int) throws -> Cut {
            guard n >= 0, at <= size, UInt64(n) <= size - at else { throw Broken() }
            try f.seek(toOffset: at)
            return Cut(try f.exactly(n))
        }
        guard size >= 22 else { throw Broken() }
        var end = try part(size - 22, 22)
        guard end.u32() == 0x0605_4b50 else { throw Broken() }
        let disks = end.u32(), here = end.u16()
        var n = UInt64(end.u16()), listSize = UInt64(end.u32()), listAt = UInt64(end.u32()), tail: UInt64 = 22
        guard disks == 0, UInt64(here) == n, end.u16() == 0 else { throw Broken() }
        if n == 0xFFFF || listSize == 0xFFFF_FFFF || listAt == 0xFFFF_FFFF {
            tail = 98
            guard size >= tail else { throw Broken() }
            var big = try part(size - tail, 76)
            guard big.u32() == 0x0606_4b50 else { throw Broken() }
            guard big.u64() == 44, big.u32() == 0x002D_031E, big.u64() == 0 else { throw Broken() }
            n = big.u64()
            guard big.u64() == n else { throw Broken() }
            (listSize, listAt) = (big.u64(), big.u64())
            guard big.u32() == 0x0706_4b50, big.u32() == 0, big.u64() == size - tail, big.u32() == 1 else { throw Broken() }
        }
        guard listSize < 1 << 28, listAt <= size, listAt + listSize + tail == size else { throw Broken() }

        // The list at the end has to be the session, file by file.
        struct Entry { var path: Data; var crc: UInt32; var size: UInt64; var made: UInt32 }
        let files = try Finalizer.files(in: dir)
        guard n == UInt64(files.count) else { throw Broken() }
        var list = try part(listAt, Int(listSize)), entries: [Entry] = [], next: UInt64 = 0
        for want in files {
            guard list.left >= 46, list.u32() == 0x0201_4b50 else { throw Broken() }
            guard list.u16() == 0x031E else { throw Broken() }
            let needs = list.u16()
            guard list.u16() == 0x0800, list.u16() == 0 else { throw Broken() }
            let made = list.u32()
            let crc = list.u32(), small = list.u32(), sizeHere = list.u32(), name = Int(list.u16()), extra = Int(list.u16())
            guard list.u32() == 0, list.u16() == 0, list.u32() == 0o100644 << 16 else { throw Broken() }
            let at = list.u32()
            guard needs == (sizeHere == .max || at == .max ? 45 : 20), made == entries.first?.made ?? made else { throw Broken() }
            guard list.left >= name + extra else { throw Broken() }
            let path = list.take(name)
            var more = Cut(list.take(extra)), real = UInt64(sizeHere), start = UInt64(at)
            if extra > 0 {
                guard extra >= 4, more.u16() == 1, Int(more.u16()) == extra - 4, more.left == (sizeHere == .max ? 16 : 0) + (at == .max ? 8 : 0) else { throw Broken() }
                if sizeHere == .max { real = more.u64(); guard more.u64() == real else { throw Broken() } }
                if at == .max { start = more.u64() }
            }
            guard small == sizeHere, path == Data("\(dir.lastPathComponent)/\(want.name)".utf8), real == UInt64(want.bytes), start == next else { throw Broken() }
            entries.append(Entry(path: path, crc: crc, size: real, made: made))
            next += 30 + UInt64(name) + (sizeHere == .max ? 20 : 0) + real
        }
        guard list.left == 0, next == listAt else { throw Broken() }

        try f.seek(toOffset: 0)
        func take(_ n: Int) throws -> Data { let d = try f.exactly(n); read?(d); return d }
        for e in entries {
            let big = e.size >= 0xFFFF_FFFF
            var h = Cut(try take(30 + e.path.count + (big ? 20 : 0)))
            guard h.u32() == 0x0403_4b50 else { throw Broken() }
            guard h.u16() == (big ? 45 : 20), h.u16() == 0x0800, h.u16() == 0, h.u32() == e.made else { throw Broken() }
            let crc = h.u32(), a = h.u32(), b = h.u32(), name = h.u16(), extra = h.u16()
            guard crc == e.crc, a == (big ? .max : UInt32(e.size)), b == a, Int(name) == e.path.count, extra == (big ? 20 : 0), h.take(e.path.count) == e.path else { throw Broken() }
            if big { guard h.u16() == 1, h.u16() == 16, h.u64() == e.size, h.u64() == e.size else { throw Broken() } }
            var sum: uLong = 0, left = e.size
            while left > 0 {
                try Task.checkCancellation()
                try autoreleasepool {
                    let d = try take(Int(min(left, 1 << 20)))
                    sum = d.withUnsafeBytes { crc32(sum, $0.bindMemory(to: Bytef.self).baseAddress, uInt(d.count)) }
                    left -= UInt64(d.count)
                }
            }
            guard UInt32(sum) == e.crc else { throw Broken() }
        }
        _ = try take(Int(listSize + tail))
    }

    /// Numbers out of bytes, in order. Whoever uses it sees to it that there are enough.
    private struct Cut {
        private var rest: Data
        init(_ d: Data) { rest = d }
        var left: Int { rest.count }
        mutating func take(_ n: Int) -> Data { defer { rest = rest.dropFirst(n) }; return Data(rest.prefix(n)) }
        private mutating func number(_ n: Int) -> UInt64 { take(n).reversed().reduce(0) { $0 << 8 | UInt64($1) } }
        mutating func u16() -> UInt16 { UInt16(number(2)) }
        mutating func u32() -> UInt32 { UInt32(number(4)) }
        mutating func u64() -> UInt64 { number(8) }
    }

    private struct Bytes {
        var data = Data()
        mutating func u16(_ v: UInt16) { withUnsafeBytes(of: v.littleEndian) { data.append(contentsOf: $0) } }
        mutating func u32(_ v: UInt32) { withUnsafeBytes(of: v.littleEndian) { data.append(contentsOf: $0) } }
        mutating func u64(_ v: UInt64) { withUnsafeBytes(of: v.littleEndian) { data.append(contentsOf: $0) } }
    }

    private static func dosTime(_ c: DateComponents) -> (UInt16, UInt16) {
        return (UInt16(((c.year! - 1980) << 9) | (c.month! << 5) | c.day!), UInt16((c.hour! << 11) | (c.minute! << 5) | (c.second! / 2)))
    }
}

private extension FileHandle {
    func exactly(_ n: Int) throws -> Data {
        guard n > 0 else { return Data() }
        guard let d = try read(upToCount: n), d.count == n else { throw Zip.Broken() }
        return d
    }
}
